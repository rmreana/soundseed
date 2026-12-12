"""Text helpers for the evaluation engine.

All input text (hooks, lyrics, titles, LLM/provider output) is untrusted data. It is only ever
tokenized, measured or quoted in short, cleaned fragments; it is never interpreted.
"""
from __future__ import annotations

import re
import unicodedata

QUOTE_MAX = 60

# Generated strings must never imply predictions of reach. These patterns are scrubbed from every
# string the engine emits (including quoted user fragments) and are asserted absent by the tests.
FORBIDDEN_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"viral\w*", re.IGNORECASE),
    re.compile(r"guarantee\w*", re.IGNORECASE),
    re.compile(r"\bwill\s+get\b", re.IGNORECASE),
    re.compile(r"\d[\d.,]*\s*[kKmM]?\s*(?:views?|likes?|shares?|followers?|streams?|plays?)\b", re.IGNORECASE),
    re.compile(r"\d[\d.,]*\s*%\s*(?:of\s+)?(?:reach|engagement|audience)", re.IGNORECASE),
    re.compile(r"\bengagement\s+rate\b", re.IGNORECASE),
)

_WORD_RE = re.compile(r"[^\W_]+(?:'[^\W_]+)?", re.UNICODE)

# Canonical mood vocabulary of the format library plus mappings from the music engine's measured
# descriptors and the lyric analyser's tone labels. Unknown words fall back to substring matching.
CANONICAL_MOODS = frozenset({
    "energetic", "uplifting", "happy", "euphoric", "melancholic", "sad", "nostalgic", "romantic",
    "dreamy", "chill", "calm", "dark", "intense", "confident", "playful", "mysterious", "epic",
    "emotional", "aggressive", "empowering",
})
MOOD_MAP: dict[str, tuple[str, ...]] = {
    # music-engine descriptors
    "steady": (), "danceable": ("energetic", "playful", "happy"), "fast-paced": ("energetic", "intense"),
    "laid-back": ("chill", "calm"), "bright": ("happy", "uplifting"), "warm": ("romantic", "chill"),
    "moody": ("dark", "mysterious", "intense"), "dynamic": ("epic", "intense"), "quiet": ("calm",),
    "melancholic": ("melancholic", "sad", "emotional"), "uplifting": ("uplifting", "happy", "euphoric"),
    "intense": ("intense", "epic", "aggressive"), "calm": ("calm", "chill"), "dark": ("dark", "mysterious"),
    # lyric tones
    "joyful": ("happy", "euphoric", "playful"), "romantic": ("romantic", "emotional"),
    "defiant": ("empowering", "confident", "aggressive"), "hopeful": ("uplifting", "dreamy"),
    "urgent": ("intense", "energetic"), "nostalgic": ("nostalgic",), "neutral": (),
}
HIGH_ENERGY_MOODS = frozenset({"energetic", "euphoric", "intense", "aggressive", "epic", "confident",
                               "empowering", "playful", "happy"})


def clean(text: str) -> str:
    """Drop control/format characters (incl. bidi overrides), collapse whitespace."""
    s = "".join(" " if ch in "\n\r\t" else ch for ch in text if ch in "\n\r\t" or unicodedata.category(ch)[0] != "C")
    return re.sub(r"\s+", " ", unicodedata.normalize("NFC", s)).strip()


def scrub(text: str) -> str:
    for pat in FORBIDDEN_PATTERNS:
        text = pat.sub("…", text)
    return text


def quote(text: str | None, n: int = QUOTE_MAX) -> str:
    """A short, cleaned, scrubbed fragment of untrusted text, safe to embed in an explanation."""
    s = scrub(clean(text or "")).replace('"', "'")
    if len(s) > n:
        s = s[: n - 1].rstrip() + "…"
    return s or "(empty)"


def fit(text: str, limit: int = 500) -> str:
    """Make a generated sentence contract-safe: clean, scrubbed, within the length limit."""
    s = scrub(clean(text))
    return s if len(s) <= limit else s[: limit - 1].rstrip() + "…"


def tokens(text: str | None) -> list[str]:
    return [t.casefold() for t in _WORD_RE.findall(clean(text or ""))]


def jaccard(a: set[str], b: set[str]) -> float:
    if not a and not b:
        return 1.0
    return len(a & b) / len(a | b)


def canonical_moods(words: list[str]) -> set[str]:
    out: set[str] = set()
    for raw in words:
        w = clean(raw).casefold()
        if w in MOOD_MAP:
            out.update(MOOD_MAP[w])
        elif w in CANONICAL_MOODS:
            out.add(w)
        else:
            out.update(m for m in CANONICAL_MOODS if m[:5] in w)
    return out
