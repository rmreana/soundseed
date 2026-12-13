"""Evidence-based colour palettes (round 6): music affect -> OKLCH palette, plus a user-stated override.

Evidence base: `docs/research/music-and-colour.md` (cited below as "MC §x"). Summary of the mapping:
- Non-synaesthetes match colours to music through the music's *emotion*, not raw audio features (MC §2.1,
  Palmer et al. 2013; Whiteford et al. 2018), so the inputs are arousal (0..1) and valence (-1..1).
- chroma rises with arousal (strongest link, rs = .72; MC §1.2, §3.1);
- mean lightness rises with valence (rs = .48) and falls slightly with arousal (rs = -.55; MC §1.3-1.4);
- hue is the least reliable channel (MC §2.3), so it is only a *soft* bias: toward yellow/orange for positive
  valence, blue for negative valence (MC §1.3), red for high arousal with negative valence (MC §3.1, [2][5]);
- harmony: one narrow hue family with a strong light/dark spread plus at most one accent (MC §2.4, §5.2).
No pitch/key -> hue mapping and no genre -> colour lookup (MC §5 "Skip").

Everything is computed in OKLab/OKLCH (Ottosson 2020 matrices) with numpy; every output colour is inside the
sRGB gamut by construction (chroma is reduced at constant lightness and hue until it fits). The output is a
heuristic: rationales say "colours chosen to match the song's mood, based on published music-colour research
(heuristic)" and never claim proof or performance effects (MC §5 "Allowed UI wording").
"""
from __future__ import annotations

import math
import random
import re
import unicodedata
from collections.abc import Sequence
from dataclasses import dataclass, replace

import numpy as np
from soundseed_contracts.models import MusicAnalysisResult, PaletteOption

from .text import clean

MUSIC = "music_recommendation"
USER = "user_override"

# ---- colour science ------------------------------------------------------------------------------
_M1 = np.array([[0.4122214708, 0.5363325363, 0.0514459929],
                [0.2119034982, 0.6806995451, 0.1073969566],
                [0.0883024619, 0.2817188376, 0.6299787005]])
_M2 = np.array([[0.2104542553, 0.7936177850, -0.0040720468],
                [1.9779984951, -2.4285922050, 0.4505937099],
                [0.0259040371, 0.7827717662, -0.8086757660]])
_M2_INV = np.array([[1.0, 0.3963377774, 0.2158037573],
                    [1.0, -0.1055613458, -0.0638541728],
                    [1.0, -0.0894841775, -1.2914855480]])
_M1_INV = np.array([[4.0767416621, -3.3077115913, 0.2309699292],
                    [-1.2684380046, 2.6097574011, -0.3413193965],
                    [-0.0041960863, -0.7034186147, 1.7076147010]])
_GAMUT_EPS = 1e-7


def srgb_to_linear(c: np.ndarray) -> np.ndarray:
    c = np.asarray(c, dtype=np.float64)
    return np.where(c <= 0.04045, c / 12.92, ((c + 0.055) / 1.055) ** 2.4)


def linear_to_srgb(c: np.ndarray) -> np.ndarray:
    c = np.asarray(c, dtype=np.float64)
    return np.where(c <= 0.0031308, 12.92 * c, 1.055 * np.power(np.clip(c, 0.0, None), 1 / 2.4) - 0.055)


def linear_to_oklab(rgb: np.ndarray) -> np.ndarray:
    lms = np.asarray(rgb, dtype=np.float64) @ _M1.T
    return np.cbrt(lms) @ _M2.T


def oklab_to_linear(lab: np.ndarray) -> np.ndarray:
    lms_ = np.asarray(lab, dtype=np.float64) @ _M2_INV.T
    return (lms_ ** 3) @ _M1_INV.T


def oklch_to_linear(L, C, h_deg) -> np.ndarray:
    L, C, h = np.broadcast_arrays(np.asarray(L, float), np.asarray(C, float), np.radians(np.asarray(h_deg, float)))
    lab = np.stack([L, C * np.cos(h), C * np.sin(h)], axis=-1)
    return oklab_to_linear(lab)


def in_gamut(rgb_linear: np.ndarray) -> np.ndarray:
    return np.all((rgb_linear >= -_GAMUT_EPS) & (rgb_linear <= 1 + _GAMUT_EPS), axis=-1)


def max_chroma(L, h_deg, iterations: int = 28) -> np.ndarray:
    """Largest OKLCH chroma that stays inside sRGB at lightness L and hue h (vectorised bisection)."""
    L = np.asarray(L, dtype=np.float64)
    h = np.broadcast_to(np.asarray(h_deg, dtype=np.float64), L.shape)
    lo, hi = np.zeros_like(L), np.full_like(L, 0.4)
    for _ in range(iterations):
        mid = (lo + hi) / 2
        ok = in_gamut(oklch_to_linear(L, mid, h))
        lo, hi = np.where(ok, mid, lo), np.where(ok, hi, mid)
    return lo


def hex_to_rgb(hex_color: str) -> np.ndarray:
    s = hex_color.strip().lstrip("#")
    return np.array([int(s[i:i + 2], 16) for i in (0, 2, 4)], dtype=np.float64) / 255.0


def hex_to_oklch(hex_color: str) -> tuple[float, float, float]:
    L, a, b = linear_to_oklab(srgb_to_linear(hex_to_rgb(hex_color)))
    return float(L), float(math.hypot(a, b)), float(math.degrees(math.atan2(b, a)) % 360)


def relative_luminance(hex_color: str) -> float:
    """WCAG 2.2 relative luminance (MC §2.5)."""
    r, g, b = srgb_to_linear(hex_to_rgb(hex_color))
    return float(0.2126 * r + 0.7152 * g + 0.0722 * b)


def _to_hex(L: float, C: float, h: float) -> str:
    rgb = np.clip(linear_to_srgb(np.clip(oklch_to_linear(L, C, h), 0.0, 1.0)), 0.0, 1.0)
    r, g, b = (round(float(x) * 255) for x in rgb)
    return f"#{r:02X}{g:02X}{b:02X}"


def hue_distance(a: float, b: float) -> float:
    d = abs(a - b) % 360
    return min(d, 360 - d)


# ---- affect ------------------------------------------------------------------------------------
# Canonical mood -> (valence -1..1, arousal 0..1): positions on the valence/arousal circumplex.
# These coordinates are this module's parameter choice (MC §5.1 asks for stated moods "mapped to
# valence/arousal coordinates"); they are not measured values.
MOOD_VA: dict[str, tuple[float, float]] = {
    "energetic": (0.4, 0.85), "uplifting": (0.6, 0.6), "happy": (0.75, 0.6), "euphoric": (0.8, 0.95),
    "melancholic": (-0.55, 0.25), "sad": (-0.75, 0.2), "nostalgic": (-0.1, 0.3), "romantic": (0.5, 0.35),
    "dreamy": (0.3, 0.2), "chill": (0.35, 0.15), "calm": (0.4, 0.05), "dark": (-0.6, 0.55),
    "intense": (-0.2, 0.9), "confident": (0.45, 0.7), "playful": (0.65, 0.65), "mysterious": (-0.25, 0.4),
    "epic": (0.3, 0.85), "emotional": (-0.2, 0.5), "aggressive": (-0.6, 0.95), "empowering": (0.6, 0.75),
}
ENERGY_AROUSAL = {"low": 0.25, "medium": 0.5, "high": 0.78}


@dataclass(frozen=True)
class Affect:
    arousal: float  # 0..1
    valence: float  # -1..1
    measured: bool  # True when both came from MusicAnalysisResult.arousal/.valence


def _clip(x: float, lo: float, hi: float) -> float:
    return lo if x < lo else min(x, hi)


def mood_affect(moods: Sequence[str]) -> tuple[float, float] | None:
    pts = [MOOD_VA[m] for m in moods if m in MOOD_VA]
    if not pts:
        return None
    # earlier moods are more salient
    w = [1.0 / (1 + i) for i in range(len(pts))]
    v = sum(p[0] * wi for p, wi in zip(pts, w)) / sum(w)
    a = sum(p[1] * wi for p, wi in zip(pts, w)) / sum(w)
    return v, a


def affect_from_analysis(analysis: MusicAnalysisResult, canonical_moods: Sequence[str]) -> Affect:
    """Use the analysis' arousal/valence when present; otherwise derive conservative values from the energy
    level, tempo and mood descriptors (tempo only nudges arousal: it must not drive lightness, MC §1.4)."""
    ma = mood_affect(canonical_moods)
    if analysis.arousal is not None:
        arousal = float(analysis.arousal)
    else:
        a0 = ENERGY_AROUSAL.get(analysis.energy_level, 0.5)
        if analysis.bpm > 0:
            a0 += 0.08 * _clip((analysis.bpm - 110.0) / 50.0, -1.0, 1.0)
        arousal = 0.65 * a0 + 0.35 * (ma[1] if ma else a0)
    if analysis.valence is not None:
        valence = float(analysis.valence)
    else:
        valence = 0.7 * ma[0] if ma else 0.0  # shrunk toward neutral: moods are a weak valence proxy
    return Affect(round(_clip(arousal, 0.0, 1.0), 3), round(_clip(valence, -1.0, 1.0), 3),
                  analysis.arousal is not None and analysis.valence is not None)


# ---- generator ---------------------------------------------------------------------------------
HUE_WARM = 75.0  # yellow-orange (OKLCH hue)
HUE_BLUE = 255.0
HUE_RED = 28.0
L_MIN, L_MAX = 0.12, 0.96
MIN_LIGHTNESS_SPREAD = 0.40  # ~40 L* units (MC §5.2)
MAX_FAMILY_HUE_SPREAD = 40.0  # "about a ±40° hue window" -> we keep the whole family within 40° (MC §5.2)
CHROMA_SAFETY = 0.97

# family layouts: (lightness offsets from the mean, chroma factor relative to the spec chroma)
_FAMILY = {
    2: ((-0.24, 0.20), (0.8, 0.4)),
    3: ((-0.24, 0.0, 0.20), (0.6, 1.0, 0.35)),
    4: ((-0.26, -0.08, 0.08, 0.22), (0.55, 1.0, 0.8, 0.3)),
}


@dataclass(frozen=True)
class PaletteSpec:
    lightness: float  # target mean OKLab L of the hue family
    chroma: float  # OKLCH chroma of the most colourful family colour
    hue: float  # hue centre in degrees
    count: int  # 2..4 colours in total
    accent: bool  # last colour is a contrasting accent (at most one)
    accent_hue: float
    accent_gain: float  # accent chroma relative to the spec chroma
    hue_step: float  # family hue offsets are multiples of this (deg)


def _circular_mean(pairs: Sequence[tuple[float, float]]) -> float:
    x = sum(w * math.cos(math.radians(h)) for h, w in pairs)
    y = sum(w * math.sin(math.radians(h)) for h, w in pairs)
    if abs(x) < 1e-9 and abs(y) < 1e-9:
        return pairs[0][0] % 360
    return math.degrees(math.atan2(y, x)) % 360


def spec_from_affect(arousal: float, valence: float, seed: int) -> PaletteSpec:
    rng = random.Random(seed)
    seed_hue = rng.uniform(0, 360)
    count = 3 + rng.randrange(2)
    accent = rng.random() < 0.5
    accent_offset = rng.uniform(150, 210)
    hue_step = rng.uniform(6.0, MAX_FAMILY_HUE_SPREAD / 3.2) * rng.choice((-1, 1))
    pos, neg = max(valence, 0.0), max(-valence, 0.0)
    hue = _circular_mean([
        (seed_hue, 0.8),  # seeded variety; the affect biases below dominate once |valence| > ~0.3
        (HUE_WARM, 3.0 * pos),  # happier -> yellower (MC §1.3)
        (HUE_BLUE, 3.0 * neg * (1 - arousal)),  # sadder -> bluer (MC §1.3)
        (HUE_RED, 3.5 * neg * arousal),  # agitated + negative -> redder (MC §3.1)
    ])
    return PaletteSpec(
        lightness=0.60 + 0.16 * valence - 0.08 * arousal,  # MC §3.1 rows "Valence/Arousal -> Lightness"
        chroma=0.035 + 0.20 * arousal,  # MC §3.1 row "Arousal -> Saturation"
        hue=hue, count=count, accent=accent, accent_hue=(hue + accent_offset) % 360,
        accent_gain=0.4 + 0.8 * arousal, hue_step=hue_step,
    )


def _slots(spec: PaletteSpec) -> list[tuple[float, float, float]]:
    """(L, target chroma, hue) per colour, before gamut mapping."""
    n_family = spec.count - (1 if spec.accent else 0)
    n_family = max(2, n_family)
    offsets, factors = _FAMILY[n_family]
    ls = [spec.lightness + o for o in offsets]
    shift = 0.0  # shift the whole ramp (never squeeze it) so the light/dark spread survives the bounds
    if min(ls) < L_MIN:
        shift = L_MIN - min(ls)
    elif max(ls) > L_MAX:
        shift = L_MAX - max(ls)
    centre = (n_family - 1) / 2
    out = [(L + shift, spec.chroma * f, (spec.hue + (i - centre) * spec.hue_step) % 360)
           for i, (L, f) in enumerate(zip(ls, factors))]
    if spec.accent and len(out) < spec.count:
        acc_l = _clip(spec.lightness + 0.10, L_MIN + 0.1, 0.85)
        out.append((acc_l, spec.chroma * spec.accent_gain, spec.accent_hue))
    return out


@dataclass(frozen=True)
class GeneratedPalette:
    colors: list[str]
    oklch: list[tuple[float, float, float]]  # pre-quantisation values (for tests and explanations)
    spec: PaletteSpec


def build_palette(spec: PaletteSpec, ceilings: Sequence[float] | None = None) -> GeneratedPalette:
    """Gamut-map every slot (reduce chroma at constant L and hue) and quantise to #RRGGBB."""
    slots = _slots(spec)
    Ls = np.array([s[0] for s in slots])
    hs = np.array([s[2] for s in slots])
    cmax = max_chroma(Ls, hs) * CHROMA_SAFETY
    lch = []
    for i, (L, C, h) in enumerate(slots):
        c = min(C, float(cmax[i]))
        if ceilings is not None:
            c = min(c, ceilings[i])
        lch.append((float(L), max(0.0, c), float(h)))
    return GeneratedPalette([_to_hex(*x) for x in lch], lch, spec)


_AROUSAL_GRID = np.linspace(0.0, 1.0, 101)


def music_palette(arousal: float, valence: float, seed: int) -> GeneratedPalette:
    """Affect -> palette. Each slot's chroma is capped by the smallest gamut ceiling that slot meets over the
    whole arousal range (at this valence and seed). The cap does not depend on arousal, so mean chroma is
    monotone non-decreasing in arousal by construction; mean lightness is monotone in valence because the
    lightness ramp is a shifted copy of `0.60 + 0.16·valence - 0.08·arousal`."""
    arousal, valence = _clip(arousal, 0.0, 1.0), _clip(valence, -1.0, 1.0)
    spec = spec_from_affect(arousal, valence, seed)
    grid = [_slots(spec_from_affect(float(a), valence, seed)) for a in _AROUSAL_GRID]
    n = len(grid[0])
    Ls = np.array([[g[i][0] for i in range(n)] for g in grid])
    hs = np.array([[g[i][2] for i in range(n)] for g in grid])
    ceilings = (max_chroma(Ls, hs) * CHROMA_SAFETY).min(axis=0)
    return build_palette(spec, [float(c) for c in ceilings])


# ---- user-stated cues ----------------------------------------------------------------------------
def fold(text: str) -> str:
    """Lower-case, strip diacritics (ă->a, ș/ş->s, î->i ...)."""
    s = unicodedata.normalize("NFKD", text.lower())
    return "".join(ch for ch in s if not unicodedata.combining(ch))


_TOKEN_RE = re.compile(r"[a-z0-9]+")
_NEGATIONS = {"not", "no", "without", "never", "nu", "fara", "nici", "avoid", "dont", "don", "doesnt", "doesn",
              "nothing", "none"}
# A negation covers at most this many following words ("not too dark", "fără prea mult roșu", "without any
# dark colours"); its scope also ends at a clause boundary: punctuation or a contrastive/affirming word.
NEGATION_WINDOW = 3
_CLAUSE_WORDS = {"but", "instead", "rather", "however", "though", "although", "only", "just", "with",
                 "dar", "ci", "insa", "totusi", "doar", "numai", "cu", "iar"}
# words, or one clause-boundary punctuation mark (folded text: diacritics already removed)
_CUE_TOKEN_RE = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)?|[.,;:!?()\[\]/|\n\u2013\u2014]")

# colour words (diacritic-free, English + Romanian incl. common inflections) -> hue in OKLCH degrees
HUE_WORDS: dict[str, float] = {}
for _hue, _words in (
    (28.0, "red reds crimson scarlet rosu rosie rosii rosul rosiatic"),
    (8.0, "pink pinks rose roz rozuri"),
    (335.0, "magenta fuchsia fucsia"),
    (55.0, "orange portocaliu portocalie portocalii coral corai"),
    (95.0, "yellow galben galbena galbene galbeni gold golden auriu aurie aurii"),
    (130.0, "lime"),
    (145.0, "green greens verde verzi emerald smarald"),
    (190.0, "teal turquoise turcoaz cyan aqua"),
    (255.0, "blue blues albastru albastra albastre albastri navy bleumarin azure azuriu bleu"),
    (300.0, "purple violet violete mov lavender lavanda lila indigo"),
):
    for _w in _words.split():
        HUE_WORDS[_w] = _hue

# modifiers: name -> words
MODIFIER_WORDS: dict[str, set[str]] = {
    "pastel": {"pastel", "pastels", "pasteluri", "pastelat", "pastelate"},
    "dark": {"dark", "darker", "moody", "noir", "intunecat", "intunecata", "intunecate", "intunecati", "inchis", "inchisa", "inchise", "sumbru", "sumbra"},
    "light": {"bright", "light", "airy", "luminos", "luminoasa", "luminoase", "deschis", "deschisa", "deschise"},
    "neon": {"neon", "fluorescent", "fluo", "fosforescent", "fosforescenta", "fosforescente", "electric"},
    "muted": {"muted", "desaturated", "faded", "washed", "estompat", "estompata", "estompate", "sters", "stearsa", "terse", "discret", "discrete"},
    "vivid": {"vivid", "vibrant", "saturated", "bold", "viu", "vie", "vii", "aprins", "aprinsa", "aprinse", "saturat", "saturata", "saturate", "intens", "intensa"},
    "mono": {"monochrome", "monochromatic", "grayscale", "greyscale", "monocrom", "monocroma", "alb-negru"},
    "warm": {"warm", "cald", "calda", "calde", "calzi"},
    "cool": {"cold", "cool", "cooler", "rece", "reci"},
    "black": {"black", "negru", "neagra", "negre"},
    "white": {"white", "alb", "alba", "albe"},
    "grey": {"grey", "gray", "gri", "cenusiu"},
    "brown": {"brown", "maro"},
    "beige": {"beige", "bej", "crem", "cream"},
}

# Romanian mood words (diacritic-free) -> canonical moods
RO_MOODS: dict[str, tuple[str, ...]] = {}
for _moods, _words in (
    (("sad",), "trist trista triste tristi tristete"),
    (("melancholic",), "melancolic melancolica melancolice melancolie"),
    (("nostalgic",), "nostalgic nostalgica nostalgice nostalgie"),
    (("happy",), "vesel vesela vesele veseli fericit fericita fericite fericire bucurie voios"),
    (("energetic",), "energic energica energice energie dinamic dinamica dans dansant dansanta"),
    (("romantic",), "romantic romantica romantice dragoste iubire"),
    (("calm",), "calm calma calme linistit linistita linistite liniste"),
    (("chill",), "relaxat relaxata relaxant relaxanta lejer"),
    (("dark",), "intunecat intunecata"),
    (("intense",), "intens intensa intense"),
    (("aggressive",), "agresiv agresiva furios furioasa furie"),
    (("dreamy",), "visator visatoare visare oniric onirica"),
    (("mysterious",), "misterios misterioasa mister"),
    (("epic",), "epic epica grandios grandioasa"),
    (("emotional",), "emotionant emotionanta emotional emotionala emotie emotii"),
    (("confident",), "increzator increzatoare incredere"),
    (("empowering",), "puternic puternica puternice"),
    (("uplifting",), "optimist optimista optimism"),
    (("euphoric",), "euforic euforica euforie"),
    (("playful",), "jucaus jucausa amuzant amuzanta"),
):
    for _w in _words.split():
        RO_MOODS[_w] = _moods

# genre words written in the user's notes -> the emotion such music usually carries (weak; genre acts only
# through emotion, MC §3.1 "Genre" row). Used only when no explicit mood word was given.
GENRE_VA: dict[str, tuple[float, float]] = {
    "techno": (0.1, 0.85), "house": (0.4, 0.75), "edm": (0.5, 0.9), "disco": (0.6, 0.75), "metal": (-0.4, 0.95),
    "punk": (-0.1, 0.9), "trap": (-0.2, 0.75), "drill": (-0.5, 0.8), "lofi": (0.2, 0.15), "ambient": (0.2, 0.05),
    "ballad": (-0.1, 0.2), "balada": (-0.1, 0.2), "jazz": (0.3, 0.3), "folk": (0.2, 0.3), "reggaeton": (0.5, 0.75),
    "acoustic": (0.1, 0.2), "acustic": (0.1, 0.2), "manele": (0.4, 0.7), "rave": (0.4, 0.95),
}


@dataclass(frozen=True)
class UserCue:
    words: tuple[str, ...]  # matched words as the user wrote them (for the quote)
    affect: tuple[float, float] | None  # (valence, arousal) from stated moods/genres
    hues: tuple[float, ...]
    modifiers: frozenset[str]

    @property
    def quote(self) -> str:
        return clean(", ".join(self.words), 60)


def _mood_hits(token: str) -> tuple[str, ...]:
    from .traits import (  # local import: traits imports this module
        CANONICAL_MOODS,
        MOOD_SYNONYMS,
    )

    if token in RO_MOODS:
        return RO_MOODS[token]
    if token in CANONICAL_MOODS:
        return (token,)
    for key, targets in MOOD_SYNONYMS.items():
        if (len(key) >= 4 and token.startswith(key)) or token == key:
            return targets
    return ()


def parse_user_cue(*texts: str | None) -> UserCue | None:
    """Mood, genre and colour words the user actually wrote (creative preferences, audience notes).
    Returns None when nothing usable was stated. Words negated by a preceding "not/no/without/nu/fără/..."
    within `NEGATION_WINDOW` words of the same clause are ignored ("not too dark", "fără prea mult roșu"); a
    comma, full stop or "but/dar/ci/doar/cu/..." ends the negation. The text is data: it only selects entries
    from the fixed tables above."""
    words: list[str] = []
    moods: list[str] = []
    genres: list[tuple[float, float]] = []
    hues: list[float] = []
    mods: set[str] = set()
    for text in texts:
        if not text:
            continue
        raw = clean(text, 2000)
        folded = fold(raw)
        # keep the original spelling for quoting: map folded token spans back onto the cleaned text
        if len(folded) != len(raw):
            raw = folded
        scope = 0  # words still covered by the last negation
        for m in _CUE_TOKEN_RE.finditer(folded):
            tok = m.group(0)
            if not tok[0].isalnum() or tok in _CLAUSE_WORDS:
                scope = 0  # clause boundary
                continue
            if tok in _NEGATIONS:
                scope = NEGATION_WINDOW
                continue
            original = raw[m.start():m.end()]
            if scope:
                scope -= 1
                continue
            hit = False
            if tok in HUE_WORDS:
                hues.append(HUE_WORDS[tok])
                hit = True
            for name, ws in MODIFIER_WORDS.items():
                if tok in ws:
                    mods.add(name)
                    hit = True
            mh = _mood_hits(tok)
            if mh:
                moods.extend(x for x in mh if x not in moods)
                hit = True
            if tok in GENRE_VA:
                genres.append(GENRE_VA[tok])
                hit = True
            if hit and original.lower() not in (w.lower() for w in words):
                words.append(original)
    if not words:
        return None
    affect = None
    ma = mood_affect(moods)
    if ma is not None:
        affect = ma
    elif genres:
        affect = (sum(g[0] for g in genres) / len(genres), sum(g[1] for g in genres) / len(genres))
    return UserCue(tuple(words), affect, tuple(dict.fromkeys(hues)), frozenset(mods))


def user_palette(cue: UserCue, base: Affect, seed: int) -> GeneratedPalette:
    """A stated mood replaces the audio-derived affect (MC §5 open question 1: stated mood is direct emotion
    evidence); colour words then steer hue, lightness and chroma directly."""
    valence, arousal = cue.affect if cue.affect is not None else (base.valence, base.arousal)
    spec = spec_from_affect(arousal, valence, seed)
    m = cue.modifiers
    L, C, hue = spec.lightness, spec.chroma, spec.hue
    accent, accent_hue = spec.accent, spec.accent_hue
    if cue.hues:
        hue = cue.hues[0]
        if len(cue.hues) > 1 and hue_distance(cue.hues[0], cue.hues[1]) > MAX_FAMILY_HUE_SPREAD:
            accent, accent_hue = True, cue.hues[1]  # a second named hue becomes the single accent
        elif not cue.hues[1:]:
            accent_hue = (hue + 180.0) % 360
    if "warm" in m and not cue.hues:
        hue = 55.0
    if "cool" in m and not cue.hues:
        hue = 240.0
    if "brown" in m:
        hue, C, L = (55.0 if not cue.hues else hue), min(C, 0.08), L - 0.08
    if "beige" in m:
        hue, C, L = (75.0 if not cue.hues else hue), min(C, 0.05), L + 0.08
    if "pastel" in m:
        L, C = max(L, 0.62) + 0.14, min(C, 0.07)
    if "light" in m and "dark" not in m:
        L += 0.10
    if "white" in m and "dark" not in m:
        L += 0.06
    if "dark" in m:
        L -= 0.15
    if "black" in m:
        L -= 0.08
    if "neon" in m:
        C, L, accent = max(C, 0.27), L - 0.10, True
    if "vivid" in m:
        C = max(C, 0.20)
    if "muted" in m:
        C *= 0.45
    if "grey" in m:
        C *= 0.35
    if "mono" in m:
        C = 0.0
    spec = replace(spec, lightness=_clip(L, 0.30, 0.80), chroma=_clip(C, 0.0, 0.32), hue=hue % 360,
                   accent=accent and C > 0.0, accent_hue=accent_hue % 360,
                   count=max(spec.count, 3) if accent else spec.count)
    return build_palette(spec)


# ---- describing palettes ---------------------------------------------------------------------------
_HUE_NAMES = (  # (upper bound, english, romanian)
    (15, "pink", "roz"), (45, "red", "roșu"), (75, "orange", "portocaliu"), (115, "gold", "auriu"),
    (135, "lime", "verde crud"), (170, "green", "verde"), (215, "teal", "turcoaz"), (240, "sky blue", "bleu"),
    (280, "blue", "albastru"), (320, "violet", "violet"), (345, "magenta", "magenta"), (361, "pink", "roz"),
)


def colour_name(L: float, C: float, h: float, lang: str = "en") -> str:
    ro = lang == "ro"
    if C < 0.035:
        if L < 0.3:
            return "negru" if ro else "black"
        if L > 0.88:
            return "alb" if ro else "white"
        return "gri" if ro else "grey"
    name = next((ro_n if ro else en for hi, en, ro_n in _HUE_NAMES if h < hi), "pink")
    if L < 0.42:
        return f"{name} închis" if ro else f"deep {name}"
    if L > 0.82:
        return f"{name} pal" if ro else f"pale {name}"
    return name


def describe(colors: Sequence[str], lang: str = "en") -> str:
    """Two-colour description for visual prompts: the darkest colour and the most chromatic other colour."""
    lch = [hex_to_oklch(c) for c in colors]
    order = sorted(range(len(lch)), key=lambda i: lch[i][0])
    first = order[0]
    rest = [i for i in order if i != first]
    second = max(rest, key=lambda i: lch[i][1]) if rest else first
    a, b = colour_name(*lch[first], lang=lang), colour_name(*lch[second], lang=lang)
    if a == b:
        return f"tonuri de {a}" if lang == "ro" else f"{a} tones"
    return f"tonuri de {a} și {b}" if lang == "ro" else f"{a} and {b}"


# ---- options --------------------------------------------------------------------------------------
RESEARCH_EN = "Colours chosen to match the song's mood, based on published music–colour research (heuristic)"
RESEARCH_RO = ("Culori alese pentru a se potrivi cu starea piesei, pe baza cercetărilor publicate despre muzică "
               "și culoare (euristic)")


def _num(x: float, lang: str, signed: bool = False) -> str:
    s = f"{x:+.2f}" if signed else f"{x:.2f}"
    s = s.replace("-", "−")
    return s.replace(".", ",") if lang == "ro" else s


def music_rationale(affect: Affect, lang: str = "en") -> str:
    a, v = affect.arousal, affect.valence
    ro = lang == "ro"
    if ro:
        src = "măsurate din audio" if affect.measured else "estimate din energie, tempo și stări"
        sat = "culori mai saturate" if a >= 0.55 else "culori mai estompate" if a < 0.35 else "saturație medie"
        light = ("mai luminoase, mai calde" if v > 0.15 else "mai întunecate, mai reci" if v < -0.15
                 else "luminozitate neutră")
        if v < -0.15 and a >= 0.55:
            light = "mai întunecate, spre roșu"
        return clean(f"{RESEARCH_RO}: energie (arousal) {_num(a, lang)} → {sat}; valență {_num(v, lang, True)} → "
                     f"{light} (valori {src}).", 500)
    src = "measured from the audio" if affect.measured else "estimated from energy, tempo and moods"
    sat = "more saturated" if a >= 0.55 else "more muted" if a < 0.35 else "medium saturation"
    light = "lighter, warmer" if v > 0.15 else "darker, bluer" if v < -0.15 else "neutral lightness"
    if v < -0.15 and a >= 0.55:
        light = "darker, redder"
    return clean(f"{RESEARCH_EN}: arousal {_num(a, lang)} → {sat}; valence {_num(v, lang, True)} → {light} "
                 f"(values {src}).", 500)


def user_rationale(cue: UserCue, lang: str = "en") -> str:
    q = cue.quote
    if lang == "ro":
        return clean(f"Pe baza a ceea ce ai scris („{q}”): starea și culorile menționate au prioritate față de "
                     "recomandarea din muzică.", 500)
    return clean(f"Based on what you wrote (“{q}”): your stated mood and colours take priority over the "
                 "music-based recommendation.", 500)


def custom_rationale(lang: str = "en") -> str:
    return "Culori alese manual." if lang == "ro" else "Colours picked by hand."


@dataclass(frozen=True)
class PaletteChoice:
    options: list[PaletteOption]
    choice: str
    palette: list[str]


def palette_options(affect: Affect, cue: UserCue | None, seed: int, lang: str = "en") -> PaletteChoice:
    """Both options for one concept. Default: the user's stated preference when one exists (MC §5 open
    question 1), else the music recommendation."""
    music = music_palette(affect.arousal, affect.valence, seed)
    options = [PaletteOption(source=MUSIC, colors=music.colors, rationale=music_rationale(affect, lang))]
    if cue is not None:
        user = user_palette(cue, affect, seed)
        options.append(PaletteOption(source=USER, colors=user.colors, rationale=user_rationale(cue, lang)))
    active = options[-1]
    return PaletteChoice(options, active.source, list(active.colors))


# ---- user edits (backend PATCH) -------------------------------------------------------------------
class PaletteUpdateError(ValueError):
    def __init__(self, field: str, message: str):
        super().__init__(message)
        self.field = field
        self.message = message


def apply_palette_update(current: dict, changes: dict, lang: str = "en") -> dict:
    """Translate a ConceptUpdate's `palette` / `palette_choice` into concept fields.

    - `palette` (custom colours) creates/replaces the `user_override` option and selects it;
    - `palette_choice` switches the active option (it must exist);
    - `palette` with `palette_choice="music_recommendation"` is contradictory and rejected.
    Returns the updated `changes` dict (JSON-mode values); the caller re-validates the whole concept."""
    if "palette" not in changes and "palette_choice" not in changes:
        return changes
    out = dict(changes)
    options = [dict(o) for o in current.get("palette_options") or []]
    if "palette" in changes:
        if changes.get("palette_choice", USER) != USER:
            raise PaletteUpdateError("palette_choice", "custom colours always become the user_override option")
        colors = [str(c).upper() for c in changes["palette"]]
        options = [o for o in options if o.get("source") != USER]
        options.append({"source": USER, "colors": colors, "rationale": custom_rationale(lang)})
        out.update(palette=colors, palette_choice=USER)
    else:
        choice = changes["palette_choice"]
        match = next((o for o in options if o.get("source") == choice), None)
        if match is None:
            raise PaletteUpdateError("palette_choice", "this concept has no palette option of that kind")
        out.update(palette=list(match["colors"]), palette_choice=choice)
    order = {MUSIC: 0, USER: 1}
    out["palette_options"] = sorted(options, key=lambda o: order.get(o.get("source"), 2))
    return out
