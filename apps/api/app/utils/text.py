"""Filename sanitizing, slugs and ID checks. Nothing here is ever used to build a filesystem path
from client input."""
from __future__ import annotations

import re
import unicodedata

_ID_RE = re.compile(r"^[a-f0-9]{32}$")
_CONTROL_RE = re.compile(r"[\x00-\x1f\x7f-\x9f\u200b-\u200f\u202a-\u202e\u2066-\u2069]")


def is_valid_id(value: object) -> bool:
    return isinstance(value, str) and bool(_ID_RE.match(value))


def sanitize_display_filename(raw: str | None, max_len: int = 120) -> str:
    """Display-only name: basename, control/bidi chars stripped, length-capped."""
    if not raw:
        return "upload"
    name = raw.replace("\\", "/").split("/")[-1]
    name = _CONTROL_RE.sub("", name).strip().strip(".")
    name = unicodedata.normalize("NFC", name)
    if not name:
        return "upload"
    return name[:max_len]


def slugify_ascii(text: str, fallback: str = "soundseed", max_len: int = 60) -> str:
    """ASCII alnum + dashes only (used for generated download filenames)."""
    ascii_text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode("ascii")
    slug = re.sub(r"[^A-Za-z0-9]+", "-", ascii_text).strip("-").lower()
    slug = slug[:max_len].strip("-")
    return slug or fallback
