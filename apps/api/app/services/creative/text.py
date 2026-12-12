"""Text hygiene helpers for generated copy.

Everything that ends up in a concept passes through `clean()`: user/lyric/LLM text is untrusted and
may carry control characters, bidi overrides or absurd lengths. Templates are rendered with a
single-pass placeholder substitution so values are never re-interpreted as templates.
"""
from __future__ import annotations

import re
import unicodedata

PLACEHOLDER_RE = re.compile(r"\{([a-z_]+)\}")
ALLOWED_PLACEHOLDERS = frozenset({"title", "artist", "theme", "mood", "genre", "phrase", "palette_word"})

_WS_RE = re.compile(r"\s+")
_TAG_STRIP_RE = re.compile(r"[^\w]", re.UNICODE)
HASHTAG_RE = re.compile(r"^#[^\s#]{1,48}$")


def clean(text: str | None, max_len: int | None = None) -> str:
    """Strip control/format characters (incl. bidi overrides, zero-width chars), collapse whitespace
    and truncate on a word boundary to `max_len` characters."""
    if not text:
        return ""
    out = []
    for ch in str(text):
        cat = unicodedata.category(ch)
        if ch in "\t\n\r\f\v":
            out.append(" ")
        elif cat in ("Cc", "Cf", "Cs", "Co", "Cn"):
            continue
        else:
            out.append(ch)
    s = _WS_RE.sub(" ", "".join(out)).strip()
    if max_len is not None and len(s) > max_len:
        s = truncate(s, max_len)
    return s


def truncate(s: str, max_len: int) -> str:
    if len(s) <= max_len:
        return s
    if max_len <= 1:
        return s[:max_len]
    cut = s[: max_len - 1]
    space = cut.rfind(" ")
    if space >= max_len // 2:
        cut = cut[:space]
    return cut.rstrip(" ,;:-") + "…"


def placeholders(template: str) -> set[str]:
    return set(PLACEHOLDER_RE.findall(template))


# Vowel-letter words that start with a consonant sound ("a unique", "a one-off", "a European") and
# consonant-letter words that start with a vowel sound ("an hour", "an honest").
_CONSONANT_SOUND_PREFIXES = ("uni", "use", "usu", "uti", "ura", "ure", "uro", "eu", "ewe", "one", "once", "ubiq", "uk")
_VOWEL_SOUND_PREFIXES = ("hour", "honest", "honor", "honour", "heir", "herb")
_ARTICLE_SLOT_RE = re.compile(r"\b(a|an|A|An)( +)\{([a-z_]+)\}")
_ARTICLE_BEFORE_WORD_RE = re.compile(r"\b(a|an|A|An)( +)([\w'-]+)", re.UNICODE)


def article_for(word: str) -> str:
    """'a' or 'an' for the (English) word that follows, by its first sound (heuristic)."""
    w = clean(word).lstrip("\"'([").lower()
    if not w:
        return "a"
    if w[0].isdigit():
        # eight, eleven, eighteen, 8x, 80s, 11...
        return "an" if w[0] == "8" or (w.startswith(("11", "18")) and not w[2:3].isdigit()) else "a"
    if w.startswith(_VOWEL_SOUND_PREFIXES):
        return "an"
    if w.startswith(_CONSONANT_SOUND_PREFIXES):
        return "a"
    return "an" if w[0] in "aeiou" else "a"


def with_article(word: str, *, capitalize: bool = False) -> str:
    """'energetic' -> 'an energetic', 'house' -> 'a house'."""
    art = article_for(word)
    if capitalize:
        art = art.capitalize()
    return f"{art} {word}"


def _match_case(article: str, like: str) -> str:
    return article.capitalize() if like[:1].isupper() else article


def fix_articles(text: str) -> str:
    """Correct 'a'/'an' before every following word ('a energetic' -> 'an energetic'). Use only on
    text we compose; untrusted text (lyrics, model output) is never rewritten."""
    return _ARTICLE_BEFORE_WORD_RE.sub(
        lambda m: _match_case(article_for(m.group(3)), m.group(1)) + m.group(2) + m.group(3), text)


def render(template: str, values: dict[str, str], max_len: int | None = None, *, articles: bool = True) -> str:
    """Single-pass substitution of `{name}` placeholders. Values are inserted verbatim (never parsed
    again), unknown placeholders are left empty. An article written directly before a placeholder
    (`a {mood}`) is adjusted to the inserted value (`an energetic`); lyric text itself is untouched.
    `articles=False` disables that English-only adjustment (Romanian templates: "a" is a Romanian word)."""

    def _slot(m: re.Match) -> str:
        value = values.get(m.group(3), "")
        if not clean(value):
            return m.group(0)
        return _match_case(article_for(value), m.group(1)) + m.group(2) + "{" + m.group(3) + "}"

    if articles:
        template = _ARTICLE_SLOT_RE.sub(_slot, template)
    rendered = PLACEHOLDER_RE.sub(lambda m: values.get(m.group(1), ""), template)
    return clean(rendered, max_len)


def can_render(template: str, values: dict[str, str]) -> bool:
    return all(values.get(name) for name in placeholders(template))


def tag_word(text: str, max_len: int = 40) -> str:
    """'Midnight City (Remix)' -> 'MidnightCityRemix' (letters/digits/underscore only)."""
    words = [w for w in (_TAG_STRIP_RE.sub("", w) for w in clean(text).split(" ")) if w]
    if len(words) == 1:
        return words[0][:max_len]
    joined = "".join(w[:1].upper() + w[1:] for w in words)
    return joined[:max_len]


def normalize_hashtag(tag: str) -> str | None:
    """Return a valid `#tag` or None."""
    body = tag_word(clean(tag).lstrip("#"), 48)
    if not body:
        return None
    candidate = "#" + body
    return candidate if HASHTAG_RE.match(candidate) else None


def build_hashtags(candidates: list[str], max_count: int = 8) -> list[str]:
    """Normalize, de-duplicate (case-insensitive) and cap a list of hashtag candidates."""
    seen: set[str] = set()
    out: list[str] = []
    for c in candidates:
        tag = normalize_hashtag(c)
        if tag and tag.lower() not in seen:
            seen.add(tag.lower())
            out.append(tag)
        if len(out) >= max_count:
            break
    return out
