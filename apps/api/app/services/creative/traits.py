"""Song traits used by the deterministic generators.

`SongContext` condenses a brief + music analysis into canonical, sanitized values (moods mapped to a
fixed vocabulary, tempo/energy words, lyric themes, a memorable phrase) plus a stable seed. Nothing
here is a measurement of audiences: it only describes the song.
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field

from soundseed_contracts.models import (
    CampaignBrief,
    MusicAnalysisResult,
    SegmentCandidate,
)

from .palette import Affect, UserCue, affect_from_analysis, parse_user_cue
from .text import clean

CANONICAL_MOODS = (
    "energetic", "uplifting", "happy", "euphoric", "melancholic", "sad", "nostalgic", "romantic",
    "dreamy", "chill", "calm", "dark", "intense", "confident", "playful", "mysterious", "epic",
    "emotional", "aggressive", "empowering",
)

# substring (lower-case) -> canonical moods
MOOD_SYNONYMS: dict[str, tuple[str, ...]] = {
    "energ": ("energetic",), "upbeat": ("happy", "energetic"), "danc": ("energetic", "playful"),
    "driving": ("energetic", "intense"), "joy": ("happy",), "cheer": ("happy",), "bright": ("happy", "uplifting"),
    "hope": ("uplifting",), "inspir": ("uplifting", "empowering"), "anthem": ("epic", "empowering"),
    "triumph": ("epic", "confident"), "power": ("confident", "epic"), "bold": ("confident",),
    "swag": ("confident",), "euphor": ("euphoric",), "ecsta": ("euphoric",), "melan": ("melancholic",),
    "somber": ("melancholic",), "sombre": ("melancholic",), "gloom": ("melancholic", "dark"),
    "bittersweet": ("nostalgic", "melancholic"), "wistful": ("nostalgic",), "longing": ("nostalgic", "romantic"),
    "sad": ("sad",), "heartbr": ("sad", "emotional"), "lonel": ("sad", "melancholic"), "nostalg": ("nostalgic",),
    "retro": ("nostalgic",), "romant": ("romantic",), "love": ("romantic",), "sensual": ("romantic",),
    "tender": ("romantic", "emotional"), "dream": ("dreamy",), "ethereal": ("dreamy",), "atmospher": ("dreamy",),
    "ambient": ("calm", "dreamy"), "chill": ("chill",), "relax": ("chill",), "mellow": ("chill",),
    "laid": ("chill",), "calm": ("calm",), "peace": ("calm",), "serene": ("calm",), "soft": ("calm",),
    "dark": ("dark",), "moody": ("dark", "mysterious"), "brood": ("dark",), "ominous": ("dark", "mysterious"),
    "intens": ("intense",), "tense": ("intense",), "aggress": ("aggressive", "intense"), "angry": ("aggressive",),
    "fierce": ("aggressive", "confident"), "heavy": ("intense",), "playful": ("playful",), "fun": ("playful", "happy"),
    "groov": ("playful",), "quirky": ("playful",), "myster": ("mysterious",), "eerie": ("mysterious",),
    "epic": ("epic",), "cinematic": ("epic",), "emotion": ("emotional",), "vulnerab": ("emotional",),
    "empower": ("empowering",), "defiant": ("empowering", "confident"),
}

ENERGY_DEFAULT_MOOD = {"low": "calm", "medium": "uplifting", "high": "energetic"}

MOOD_THEMES = {
    "energetic": "living loud", "uplifting": "starting over", "happy": "the good days", "euphoric": "the best night ever",
    "melancholic": "letting go", "sad": "a love that ended", "nostalgic": "the summers we miss",
    "romantic": "falling for someone", "dreamy": "running away together", "chill": "slow Sundays",
    "calm": "finding quiet", "dark": "the side nobody sees", "intense": "pushing past the limit",
    "confident": "owning the room", "playful": "not taking life too seriously", "mysterious": "secrets at midnight",
    "epic": "the moment everything changes", "emotional": "feeling everything at once",
    "aggressive": "proving them wrong", "empowering": "choosing yourself",
}

# mood -> (palette options, words describing the palette for visual prompts)
PALETTES: dict[str, tuple[tuple[tuple[str, ...], ...], str]] = {
    "energetic": ((("#FF3D7F", "#FFB800", "#1A1A2E", "#00E0FF"), ("#FF5E1A", "#FFE14D", "#111111")), "hot pink and electric yellow"),
    "uplifting": ((("#FFC857", "#4ECDC4", "#F7FFF7", "#1A535C"), ("#FFD166", "#06D6A0", "#118AB2")), "sunny gold and teal"),
    "happy": ((("#FFD23F", "#FF8C42", "#3BCEAC", "#FFFFFF"), ("#FFE066", "#F25F5C", "#70C1B3")), "warm yellow and coral"),
    "euphoric": ((("#9D4EDD", "#FF4ECD", "#00F5D4", "#10002B"), ("#F72585", "#7209B7", "#4CC9F0")), "neon magenta and cyan"),
    "melancholic": ((("#2E4057", "#8D99AE", "#D9D9D9", "#1B263B"), ("#3D5A80", "#98C1D9", "#293241")), "slate blue and grey"),
    "sad": ((("#22333B", "#5E6472", "#A9B4C2", "#EAE0D5"), ("#1D3557", "#457B9D", "#A8DADC")), "cold navy and pale blue"),
    "nostalgic": ((("#E09F3E", "#9E2A2B", "#FFF3B0", "#335C67"), ("#D4A373", "#FAEDCD", "#6B705C")), "faded amber and film red"),
    "romantic": ((("#E5989B", "#B5838D", "#FFCDB2", "#6D6875"), ("#FF8FAB", "#FFC2D1", "#590D22")), "blush pink and rose"),
    "dreamy": ((("#CDB4DB", "#FFC8DD", "#BDE0FE", "#A2D2FF"), ("#B8C0FF", "#E7C6FF", "#FFD6FF")), "lavender and soft sky blue"),
    "chill": ((("#7FB7BE", "#D3F3EE", "#BC9EC1", "#2F3E46"), ("#84A98C", "#CAD2C5", "#354F52")), "sage green and soft teal"),
    "calm": ((("#A3C4BC", "#E7EFC5", "#BFD7B5", "#413C58"), ("#E0FBFC", "#C2DFE3", "#5C6B73")), "misty green and pale aqua"),
    "dark": ((("#0B090A", "#660708", "#A4161A", "#D3D3D3"), ("#111111", "#3A0CA3", "#4361EE")), "deep black and blood red"),
    "intense": ((("#D00000", "#FFBA08", "#03071E", "#F48C06"), ("#E63946", "#1D3557", "#F1FAEE")), "fire red and black"),
    "confident": ((("#000000", "#FFD700", "#FFFFFF", "#C0C0C0"), ("#14213D", "#FCA311", "#E5E5E5")), "black and gold"),
    "playful": ((("#FF6B6B", "#4ECDC4", "#FFE66D", "#1A535C"), ("#F15BB5", "#FEE440", "#00BBF9")), "candy red and mint"),
    "mysterious": ((("#240046", "#5A189A", "#9D4EDD", "#E0AAFF"), ("#0D1B2A", "#415A77", "#778DA9")), "deep violet and midnight blue"),
    "epic": ((("#03045E", "#0077B6", "#FFB703", "#FB8500"), ("#2B2D42", "#EF233C", "#EDF2F4")), "deep blue and blazing orange"),
    "emotional": ((("#6D597A", "#B56576", "#E56B6F", "#EAAC8B"), ("#355070", "#6D597A", "#EAAC8B")), "dusky plum and peach"),
    "aggressive": ((("#000000", "#FF0000", "#FFFFFF"), ("#1B1B1E", "#D7263D", "#F46036")), "black, white and red"),
    "empowering": ((("#7209B7", "#F72585", "#FFD60A", "#FFFFFF"), ("#3A0CA3", "#FF006E", "#FFBE0B")), "royal purple and bright gold"),
}


# Romanian values for the `ro` templates (see library.RoTemplate): moods are nouns, themes noun phrases.
MOOD_RO = {
    "energetic": "energie", "uplifting": "optimism", "happy": "bucurie", "euphoric": "euforie",
    "melancholic": "melancolie", "sad": "tristețe", "nostalgic": "nostalgie", "romantic": "romantism",
    "dreamy": "visare", "chill": "relaxare", "calm": "liniște", "dark": "întuneric", "intense": "intensitate",
    "confident": "încredere", "playful": "joacă", "mysterious": "mister", "epic": "grandoare",
    "emotional": "emoție", "aggressive": "furie", "empowering": "putere",
}
MOOD_THEMES_RO = {
    "energetic": "viața trăită la maximum", "uplifting": "un nou început", "happy": "zilele bune",
    "euphoric": "cea mai tare noapte", "melancholic": "despărțirea de cineva drag", "sad": "o iubire care s-a terminat",
    "nostalgic": "verile care ne lipsesc", "romantic": "o iubire nouă", "dreamy": "o fugă împreună, departe de tot",
    "chill": "duminicile lente", "calm": "liniștea regăsită", "dark": "partea pe care n-o vede nimeni",
    "intense": "depășirea limitelor", "confident": "încrederea în sine", "playful": "viața luată ușor",
    "mysterious": "secretele de la miezul nopții", "epic": "momentul în care totul se schimbă",
    "emotional": "toate emoțiile deodată", "aggressive": "dovada că s-au înșelat",
    "empowering": "alegerea de a fi tu însuți",
}
# Romanian copy for the lyric-theme labels the local lyric heuristics emit (`app.services.music.lyrics.THEMES`,
# English labels). Romanian copy only ever uses these translations: a theme label not in this table (an
# unknown heuristic label, or free text from another lyric source) is never inserted raw into Romanian text
# (Q-204). Articulated noun phrases, like MOOD_THEMES_RO, so they read naturally after "despre", "e", "cu";
# none repeats an English label verbatim (Romanian "nostalgia" would be indistinguishable from the label).
LYRIC_THEMES_RO = {
    "love": "iubirea", "heartbreak": "o inimă frântă", "party & nightlife": "petrecerile și viața de noapte",
    "freedom": "libertatea", "ambition & success": "ambiția și succesul", "nostalgia": "dorul de vremurile trecute",
    "resilience": "puterea de a merge mai departe", "city life": "viața de oraș",
    "self-confidence": "încrederea în sine", "friendship & togetherness": "prietenia și apropierea",
}


def lyric_themes_ro(themes: list[str]) -> list[str]:
    """Romanian versions of known lyric-theme labels, in order; unknown labels are dropped."""
    out: list[str] = []
    for t in themes:
        ro = LYRIC_THEMES_RO.get(t.strip().lower())
        if ro and ro not in out:
            out.append(ro)
    return out


TEMPO_RO = {"steady": "constant", "slow": "lent", "mid-tempo": "moderat", "driving": "alert", "fast": "rapid"}
ENERGY_RO = {"low": "energie scăzută", "medium": "energie medie", "high": "energie ridicată"}


def canonical_moods(raw_moods: list[str], energy_level: str) -> list[str]:
    found: list[str] = []
    for raw in raw_moods:
        low = clean(raw).lower()
        if low in CANONICAL_MOODS and low not in found:
            found.append(low)
            continue
        for key, targets in MOOD_SYNONYMS.items():
            if key in low:
                for t in targets:
                    if t not in found:
                        found.append(t)
    if not found:
        found.append(ENERGY_DEFAULT_MOOD.get(energy_level, "uplifting"))
    return found[:6]


def tempo_word(bpm: float) -> str:
    if bpm <= 0:
        return "steady"
    if bpm < 80:
        return "slow"
    if bpm < 105:
        return "mid-tempo"
    if bpm < 130:
        return "driving"
    return "fast"


@dataclass(frozen=True)
class SongContext:
    title: str
    artist: str
    genre: str
    moods: list[str]
    energy_level: str
    tempo: str
    themes: list[str]
    phrases: list[str]
    has_lyrics: bool
    objective: str
    platforms: list[str]
    notes: str  # audience notes + creative preferences, lower-cased, for keyword matching
    seed_material: str = field(repr=False)
    language: str = "en"  # "ro" selects the Romanian templates; every other language gets English copy
    affect: Affect = field(default_factory=lambda: Affect(0.5, 0.0, False))
    user_cue: UserCue | None = None
    themes_ro: list[str] = field(default_factory=list)

    @property
    def is_ro(self) -> bool:
        return self.language == "ro"

    @property
    def primary_mood(self) -> str:
        return self.moods[0]

    @property
    def theme(self) -> str:
        return self.themes[0]

    def values(self, theme: str | None = None, phrase: str | None = None, mood: str | None = None) -> dict[str, str]:
        m = mood or self.primary_mood
        return {
            "title": self.title,
            "artist": self.artist,
            "genre": self.genre,
            "mood": m,
            "theme": theme or self.theme,
            "phrase": phrase if phrase is not None else (self.phrases[0] if self.phrases else ""),
            "palette_word": PALETTES.get(m, PALETTES["uplifting"])[1],
        }

    def values_ro(self, theme: str | None = None, phrase: str | None = None, mood: str | None = None) -> dict[str, str]:
        """Values for Romanian templates (`theme` must already be the Romanian theme)."""
        m = mood or self.primary_mood
        return {
            "title": self.title,
            "artist": self.artist,
            "genre": self.genre,
            "mood": MOOD_RO.get(m, m),
            "theme": theme or (self.themes_ro[0] if self.themes_ro else ""),
            "phrase": phrase if phrase is not None else (self.phrases[0] if self.phrases else ""),
            "palette_word": "",
        }


def build_context(brief: CampaignBrief, analysis: MusicAnalysisResult) -> SongContext:
    moods = canonical_moods(list(analysis.moods), analysis.energy_level)
    themes: list[str] = []
    phrases: list[str] = []
    if analysis.lyrics is not None:
        themes = [t for t in (clean(x, 40).lower() for x in analysis.lyrics.themes) if t]
        phrases = [p for p in (clean(x, 60) for x in analysis.lyrics.memorable_phrases) if p]
    # Romanian copy gets lyric themes only through the fixed translation table (never a raw label, Q-204)
    themes_ro = lyric_themes_ro(themes)
    for m in moods:
        t = MOOD_THEMES.get(m)
        if t and t not in themes:
            themes.append(t)
        t_ro = MOOD_THEMES_RO.get(m)
        if t_ro and t_ro not in themes_ro:
            themes_ro.append(t_ro)
    notes = " ".join(clean(x).lower() for x in (brief.audience_notes, brief.creative_preferences) if x)
    seed_material = json.dumps(
        {
            "title": brief.song_title, "artist": brief.artist_name, "genre": brief.genre,
            "objective": brief.objective, "platforms": [str(p) for p in brief.target_platforms],
            "notes": brief.audience_notes, "prefs": brief.creative_preferences, "lyrics": brief.lyrics,
            "bpm": round(analysis.bpm, 1), "moods": list(analysis.moods), "energy": analysis.energy_level,
            # segment content, not the random `id`: the seed must be a function of the inputs (round 9)
            "segments": [segment_key(s) for s in analysis.segments],
        },
        sort_keys=True,
        ensure_ascii=True,
    )
    return SongContext(
        title=clean(brief.song_title, 60),
        artist=clean(brief.artist_name, 60),
        genre=clean(brief.genre, 40) if brief.genre else "",
        moods=moods,
        energy_level=analysis.energy_level,
        tempo=tempo_word(analysis.bpm),
        themes=themes,
        phrases=phrases,
        has_lyrics=bool(phrases or (brief.lyrics and brief.lyrics.strip())),
        objective=clean(brief.objective, 300) if brief.objective else "",
        platforms=[str(p) for p in brief.target_platforms],
        notes=notes,
        seed_material=seed_material,
        language="ro" if brief.language == "ro" else "en",
        affect=affect_from_analysis(analysis, moods),
        user_cue=parse_user_cue(brief.creative_preferences, brief.audience_notes),
        themes_ro=themes_ro,
    )


def segment_key(segment: SegmentCandidate) -> str:
    """Content key for a segment (type and bounds). Entity ids are random UUIDs and must never feed a seed."""
    return f"{segment.segment_type.value}:{segment.start_s:.3f}-{segment.end_s:.3f}"


def stable_seed(*parts: str) -> int:
    h = hashlib.sha256("\x1f".join(parts).encode("utf-8")).digest()
    return int.from_bytes(h[:8], "big")


def palette_for(moods: list[str], pick: int) -> list[str]:
    """2-4 hex colours matched to the primary mood (pick selects among the options)."""
    options, _ = PALETTES.get(moods[0], PALETTES["uplifting"])
    return list(options[pick % len(options)])[:4]
