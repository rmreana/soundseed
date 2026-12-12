"""Audience archetypes: curated hypotheses about who a song *might* resonate with.

These are creative starting points written by the Soundseed team, not segments derived from analytics.
They contain no sizes, percentages or measured data, and every generated `AudienceHypothesis` is
flagged `is_hypothesis=True`.
"""
from __future__ import annotations

from dataclasses import dataclass

from soundseed_contracts.enums import Platform


@dataclass(frozen=True)
class Archetype:
    key: str
    label: str
    moods: tuple[str, ...]
    energy: tuple[str, ...]
    genre_words: tuple[str, ...]
    note_words: tuple[str, ...]  # words in the brief's audience notes that point at this group
    interests: tuple[str, ...]
    motivations: tuple[str, ...]
    format_traits: tuple[str, ...]  # matched against ContentFormat.audience_traits
    platforms: tuple[Platform, ...]
    why: str  # how this group tends to use music (completes "...line up with how this group ...")
    needs_lyrics: bool = False


T, R, Y = Platform.TIKTOK, Platform.INSTAGRAM_REELS, Platform.YOUTUBE_SHORTS

ARCHETYPES: tuple[Archetype, ...] = (
    Archetype("overthinkers", "Late-night overthinkers", ("melancholic", "sad", "emotional", "dreamy", "nostalgic"),
              ("low", "medium"), ("indie", "pop", "r&b", "rnb", "alt", "singer", "acoustic", "emo", "bedroom"),
              ("student", "lonely", "heartbreak", "night", "sad", "gen z", "teen"),
              ("late-night playlists", "relatable memes", "journaling", "comfort shows"),
              ("feeling understood", "catharsis", "putting feelings into words"),
              ("relatable", "emotional", "storytelling", "lyrics"), (T, R),
              "uses songs to name feelings they have not said out loud"),
    Archetype("romantics", "Hopeless romantics", ("romantic", "dreamy", "happy", "emotional", "nostalgic"),
              ("low", "medium"), ("r&b", "rnb", "soul", "pop", "indie", "latin", "ballad"),
              ("couple", "love", "dating", "wedding", "partner"),
              ("couple content", "date ideas", "love stories", "slow dances"),
              ("sharing a song with someone special", "reliving first love"),
              ("romantic", "relationship", "aesthetic"), (R, T),
              "sends songs to the person they are thinking about"),
    Archetype("training", "Training-session regulars", ("energetic", "intense", "aggressive", "confident", "empowering", "epic"),
              ("high", "medium"), ("hip hop", "hip-hop", "rap", "trap", "edm", "rock", "metal", "drill", "phonk", "electronic"),
              ("gym", "fitness", "athlete", "sport", "running", "workout"),
              ("strength training", "running", "sports highlights", "self-improvement"),
              ("motivation to push harder", "feeling unstoppable"),
              ("motivation", "high-energy", "transformation"), (T, Y),
              "picks songs that make the last set feel possible"),
    Archetype("nightlife", "Festival and nightlife fans", ("euphoric", "energetic", "happy", "intense"),
              ("high",), ("house", "techno", "edm", "dance", "electronic", "afro", "reggaeton", "disco", "dnb", "garage"),
              ("festival", "club", "party", "rave", "dj", "nightlife"),
              ("festivals", "DJ sets", "nights out", "concert vlogs"),
              ("reliving the best nights", "the build-up before going out"),
              ("party", "beat-synced", "high-energy", "music-fans"), (T, R, Y),
              "chases the moment a drop hits a crowd"),
    Archetype("friends", "Nostalgic friend groups", ("nostalgic", "happy", "uplifting", "playful", "emotional"),
              ("low", "medium", "high"), ("pop", "indie", "rock", "pop punk", "country", "folk"),
              ("friends", "college", "school", "group", "summer"),
              ("group trips", "throwback photos", "group chats", "summer memories"),
              ("celebrating friendship", "remembering a shared era"),
              ("friendship", "nostalgia", "relatable"), (R, T),
              "turns songs into shared memories with their people"),
    Archetype("aesthetes", "Aesthetic curators", ("dreamy", "chill", "calm", "romantic", "melancholic"),
              ("low", "medium"), ("lo-fi", "lofi", "ambient", "indie", "dream pop", "jazz", "neo soul", "chill"),
              ("aesthetic", "design", "fashion", "photography", "art", "creative"),
              ("film photography", "slow living", "room styling", "moodboards"),
              ("setting a mood", "self-expression through visuals"),
              ("aesthetic", "visual", "chill", "lifestyle"), (R, T),
              "saves songs that match the visual world they curate"),
    Archetype("travellers", "Travel daydreamers", ("uplifting", "dreamy", "chill", "epic", "happy"),
              ("low", "medium", "high"), ("indie", "folk", "pop", "afro", "latin", "house", "acoustic"),
              ("travel", "adventure", "road trip", "summer", "backpack"),
              ("travel vlogs", "road trips", "hidden places", "sunsets"),
              ("escape from routine", "wanderlust"),
              ("travel", "aesthetic", "lifestyle"), (R, Y, T),
              "soundtracks the trips they took and the ones they are planning"),
    Archetype("comedy", "Meme and comedy scrollers", ("playful", "happy", "energetic", "confident"),
              ("medium", "high"), ("pop", "hip hop", "rap", "dance", "hyperpop", "funk"),
              ("funny", "meme", "comedy", "humor", "humour", "gen z"),
              ("skits", "memes", "reaction videos", "group chats"),
              ("laughing at shared experiences", "sending something funny to friends"),
              ("humor", "relatable"), (T, Y),
              "spreads songs through jokes they can send to friends"),
    Archetype("lyric_lovers", "Lyric lovers", ("emotional", "melancholic", "romantic", "nostalgic", "sad"),
              ("low", "medium"), ("singer", "folk", "indie", "r&b", "rap", "country", "acoustic"),
              ("lyrics", "writer", "poetry", "storytelling", "words"),
              ("songwriting", "lyric edits", "poetry", "song meanings"),
              ("finding words for their feelings", "decoding song meanings"),
              ("lyrics", "storytelling", "music-fans"), (T, R),
              "quotes lyrics that say what they could not", True),
    Archetype("main_character", "Main-character energy seekers", ("confident", "empowering", "epic", "dark", "uplifting"),
              ("medium", "high"), ("pop", "hip hop", "rap", "r&b", "electronic", "alt"),
              ("confidence", "glow up", "fashion", "self love", "empower"),
              ("fashion", "glow-ups", "city walks", "self-improvement"),
              ("feeling confident", "starting a new chapter"),
              ("cinematic", "transformation", "lifestyle"), (T, R),
              "uses songs to step into a bolder version of themselves"),
    Archetype("focus", "Calm focus seekers", ("calm", "chill", "dreamy", "melancholic"),
              ("low",), ("lo-fi", "lofi", "ambient", "classical", "jazz", "piano", "chill", "acoustic"),
              ("study", "focus", "work", "sleep", "calm"),
              ("study sessions", "cozy routines", "reading", "rainy days"),
              ("staying focused", "winding down"),
              ("chill", "aesthetic", "lifestyle"), (Y, R),
              "keeps calm songs on in the background of long sessions"),
    Archetype("music_fans", "New-music diggers", ("energetic", "mysterious", "dark", "intense", "epic", "playful"),
              ("low", "medium", "high"), ("indie", "alt", "electronic", "hip hop", "rap", "rock", "experimental"),
              ("new music", "fans", "music lovers", "playlist", "underground"),
              ("discovering artists early", "playlists", "behind-the-scenes content"),
              ("being first to a great song", "connecting with the artist"),
              ("music-fans", "cinematic", "storytelling"), (T, Y, R),
              "likes finding a song before everyone else does"),
)


@dataclass(frozen=True)
class ArchetypeRo:
    """Romanian copy for one archetype (`brief.language == "ro"`); same meaning, still a hypothesis."""

    label: str
    interests: tuple[str, ...]
    motivations: tuple[str, ...]
    why: str  # completes "... se potrivește cu un ascultător care ..."


ARCHETYPES_RO: dict[str, ArchetypeRo] = {
    "overthinkers": ArchetypeRo(
        "Cei care analizează totul noaptea târziu",
        ("playlisturi de noapte", "meme-uri cu care te identifici", "jurnal", "seriale de suflet"),
        ("să se simtă înțeleși", "descărcare emoțională", "să pună sentimentele în cuvinte"),
        "folosește piesele ca să numească sentimente pe care nu le-a spus cu voce tare"),
    "romantics": ArchetypeRo(
        "Romanticii incurabili",
        ("conținut de cuplu", "idei de întâlniri", "povești de dragoste", "dansuri lente"),
        ("să împartă o piesă cu cineva special", "să retrăiască prima iubire"),
        "îi trimite piese persoanei la care se gândește"),
    "training": ArchetypeRo(
        "Pasionații de antrenamente",
        ("antrenamente de forță", "alergare", "momente sportive", "dezvoltare personală"),
        ("motivație să tragă mai tare", "senzația că nimic nu-i stă în cale"),
        "alege piese care fac ultima serie să pară posibilă"),
    "nightlife": ArchetypeRo(
        "Fanii de festivaluri și petreceri",
        ("festivaluri", "seturi de DJ", "ieșiri în oraș", "vloguri de concert"),
        ("să retrăiască cele mai tari nopți", "starea de dinainte de ieșit în oraș"),
        "caută momentul în care drop-ul lovește mulțimea"),
    "friends": ArchetypeRo(
        "Gașca de prieteni nostalgici",
        ("excursii în grup", "poze vechi", "grupuri de chat", "amintiri de vară"),
        ("să sărbătorească prietenia", "să-și amintească o perioadă trăită împreună"),
        "transformă piesele în amintiri comune cu apropiații săi"),
    "aesthetes": ArchetypeRo(
        "Curatorii de estetică",
        ("fotografie pe film", "slow living", "amenajarea camerei", "moodboard-uri"),
        ("să creeze o atmosferă", "exprimarea de sine prin imagini"),
        "salvează piesele care se potrivesc cu universul vizual pe care și-l construiește"),
    "travellers": ArchetypeRo(
        "Visătorii la călătorii",
        ("vloguri de călătorie", "road trip-uri", "locuri ascunse", "apusuri"),
        ("evadarea din rutină", "dorul de ducă"),
        "pune coloană sonoră călătoriilor făcute și celor pe care le plănuiește"),
    "comedy": ArchetypeRo(
        "Iubitorii de meme și umor",
        ("scenete", "meme-uri", "videoclipuri de reacție", "grupuri de chat"),
        ("să râdă de experiențe comune", "să le trimită prietenilor ceva amuzant"),
        "răspândește piese prin glume pe care le poate trimite prietenilor"),
    "lyric_lovers": ArchetypeRo(
        "Îndrăgostiții de versuri",
        ("compoziție", "editări cu versuri", "poezie", "semnificația pieselor"),
        ("să găsească cuvinte pentru ce simt", "să descifreze sensul pieselor"),
        "citează versuri care spun ce n-a reușit să spună"),
    "main_character": ArchetypeRo(
        "Cei cu energie de personaj principal",
        ("modă", "transformări", "plimbări prin oraș", "dezvoltare personală"),
        ("să se simtă încrezători", "începutul unui nou capitol"),
        "folosește piesele ca să devină o versiune mai îndrăzneață a sa"),
    "focus": ArchetypeRo(
        "Cei care caută liniște și concentrare",
        ("sesiuni de studiu", "rutine relaxante", "lectură", "zile ploioase"),
        ("să rămână concentrați", "să se relaxeze"),
        "ascultă piese calme în fundal în sesiunile lungi"),
    "music_fans": ArchetypeRo(
        "Vânătorii de muzică nouă",
        ("artiști descoperiți devreme", "playlisturi", "conținut din culise"),
        ("să fie primii care află de o piesă bună", "conexiunea cu artistul"),
        "îi place să descopere o piesă înaintea tuturor"),
}

_RO_BY_LABEL = {a.label: ARCHETYPES_RO[a.key].label for a in ARCHETYPES if a.key in ARCHETYPES_RO}


def label_ro(label: str) -> str:
    """Romanian label for an English archetype label (unchanged when unknown or already Romanian)."""
    return _RO_BY_LABEL.get(label, label)
