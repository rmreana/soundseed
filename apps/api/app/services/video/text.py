"""Rasterize on-screen text to transparent PNGs with Pillow.

Text (from users, lyrics or an LLM) is treated purely as glyphs to draw: it is
never passed to FFmpeg, never used in a filename, never interpreted.
Layout respects short-form safe zones: nothing in the top 12 %, bottom 22 % or
right 14 % of the frame.
"""
from __future__ import annotations

import os
import unicodedata
from collections.abc import Sequence
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

SAFE_TOP = 0.12
SAFE_BOTTOM = 0.22
SAFE_RIGHT = 0.14
SAFE_LEFT = 0.06

_BOLD_FONTS = (
    "/System/Library/Fonts/Supplemental/Arial Bold.ttf",
    "/Library/Fonts/Arial Bold.ttf",
    "/System/Library/Fonts/Supplemental/Arial Black.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    "/usr/share/fonts/TTF/DejaVuSans-Bold.ttf",
    "/usr/share/fonts/dejavu/DejaVuSans-Bold.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
    "C:/Windows/Fonts/arialbd.ttf",
)
_WIDE_FONTS = (  # broad Unicode coverage (CJK, Hangul, Indic, ...)
    "/Library/Fonts/Arial Unicode.ttf",
    "/System/Library/Fonts/Supplemental/Arial Unicode.ttf",
    "/usr/share/fonts/truetype/noto/NotoSans-Bold.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    "C:/Windows/Fonts/arialuni.ttf",
)


@lru_cache(maxsize=4)
def _first_existing(candidates: tuple[str, ...]) -> str | None:
    for c in candidates:
        try:
            if os.path.isfile(c):
                ImageFont.truetype(c, 20)
                return c
        except OSError:
            continue
    return None


def _needs_wide_font(text: str) -> bool:
    # Letters beyond Latin/Greek/Cyrillic (Latin Extended Additional excluded).
    return any(
        ord(ch) > 0x052F and not (0x1E00 <= ord(ch) <= 0x1EFF) and unicodedata.category(ch).startswith("L")
        for ch in text
    )


def load_font(size: int, text: str = "") -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    path = None
    if _needs_wide_font(text):
        path = _first_existing(_WIDE_FONTS)
    path = path or _first_existing(_BOLD_FONTS)
    if path:
        try:
            return ImageFont.truetype(path, size)
        except OSError:
            pass
    return ImageFont.load_default(size=size)


def clean_text(text: str | None, max_chars: int = 200) -> str:
    """Normalize, drop control/format characters (keep newlines), collapse spaces."""
    if not text:
        return ""
    text = unicodedata.normalize("NFC", text)
    out = []
    for ch in text[: max_chars * 2]:
        if ch in "\n\r":
            out.append("\n")
        elif ch == "\t":
            out.append(" ")
        elif unicodedata.category(ch) in ("Cc", "Cf", "Cs", "Co", "Cn"):
            continue
        else:
            out.append(ch)
    lines = [" ".join(line.split()) for line in "".join(out).split("\n")]
    return "\n".join(line for line in lines if line)[:max_chars].strip()


def _text_w(font, s: str) -> float:
    if not s:
        return 0.0
    return float(font.getlength(s))


def wrap(text: str, font, max_w: float) -> list[str]:
    lines: list[str] = []
    for para in text.split("\n"):
        cur = ""
        for word in para.split(" "):
            cand = f"{cur} {word}" if cur else word
            if _text_w(font, cand) <= max_w:
                cur = cand
                continue
            if cur:
                lines.append(cur)
                cur = ""
            # word alone too long -> hard-break by characters
            while _text_w(font, word) > max_w and len(word) > 1:
                cut = len(word) - 1
                while cut > 1 and _text_w(font, word[:cut]) > max_w:
                    cut -= 1
                lines.append(word[:cut])
                word = word[cut:]
            cur = word
        if cur:
            lines.append(cur)
    return lines


@dataclass
class TextSprite:
    path: Path
    x: int
    y: int
    w: int
    h: int
    # Legibility (WCAG 2.2 SC 1.4.3): text-vs-background contrast before/after correction; None = not measured.
    contrast_before: float | None = None
    contrast: float | None = None
    correction: str | None = None  # None | "backdrop" | "dark_text"


# ---- legibility (docs/research/music-and-colour.md §2.5, §5.3) ------------------------------------
# WCAG 2.2 AA: >= 4.5:1 for normal text, 3:1 for large text. Burned-in captions are "large" in pixels, but the
# video is shown scaled down on phones, so every caption is held to the stricter 4.5:1.
MIN_CONTRAST = 4.5
BG_PERCENTILE = 95.0  # judge white text against the bright end of the box (backgrounds are gradients)
# The compositor adds a beat pulse of up to +0.045 brightness and x264/yuv420p adds a little noise: measure
# against a background that is this much brighter (sRGB, 0..1) than the sampled pixels.
BG_MARGIN = 0.06
WHITE = (255, 255, 255)
DARK = (14, 14, 18)
MAX_BACKDROP_ALPHA = 0.92


def wcag_luminance(rgb: np.ndarray) -> np.ndarray:
    """Relative luminance of sRGB values in 0..1 (last axis = RGB)."""
    c = np.asarray(rgb, dtype=np.float64)
    lin = np.where(c <= 0.04045, c / 12.92, ((c + 0.055) / 1.055) ** 2.4)
    return lin @ np.array([0.2126, 0.7152, 0.0722])


def contrast_ratio(l1: float, l2: float) -> float:
    hi, lo = max(l1, l2), min(l1, l2)
    return (hi + 0.05) / (lo + 0.05)


def box_pixels(backgrounds: Sequence[np.ndarray], box: tuple[int, int, int, int], frame_w: int,
               frame_h: int) -> np.ndarray | None:
    """sRGB pixels (N x 3, 0..1) under `box` (x, y, w, h in output-frame pixels) from background samples of any
    resolution with the frame's aspect ratio (uint8 HxWx3). Raw values: `_contrast_vs` applies the margin."""
    x, y, w, h = box
    parts = []
    for bg in backgrounds:
        arr = np.asarray(bg)
        if arr.ndim != 3 or arr.shape[2] < 3 or arr.size == 0:
            continue
        sh, sw = arr.shape[:2]
        x0 = max(0, int(np.floor(x * sw / frame_w)))
        y0 = max(0, int(np.floor(y * sh / frame_h)))
        x1 = min(sw, int(np.ceil((x + w) * sw / frame_w)))
        y1 = min(sh, int(np.ceil((y + h) * sh / frame_h)))
        if x1 > x0 and y1 > y0:
            parts.append(arr[y0:y1, x0:x1, :3].reshape(-1, 3).astype(np.float64) / 255.0)
    if not parts:
        return None
    return np.concatenate(parts)


# Q-205: legibility is planned on FULL-RESOLUTION pixels of the caption box (`box_samples`). A box of a final
# render holds ~1e6 pixels per sampled frame, so the planner works on a fixed-seed uniform random subsample of
# this many pixels: the standard error of the 95th-percentile rank is then ~0.1 percentile points, and nothing
# is averaged away (unlike a downscaled frame, where small bright detail such as halftone dots disappears).
MAX_PLAN_PIXELS = 60_000


def sample_pixels(crops: Sequence[np.ndarray], max_pixels: int = MAX_PLAN_PIXELS) -> np.ndarray | None:
    """sRGB pixels (N x 3, 0..1) from full-resolution crops of exactly the text box (uint8 HxWx3); at most
    `max_pixels`, drawn uniformly at random (fixed seed, deterministic) so no fine detail is filtered out."""
    arrs = []
    for crop in crops:
        arr = np.asarray(crop)
        if arr.ndim == 3 and arr.shape[2] >= 3 and arr.size:
            arrs.append(arr[..., :3].reshape(-1, 3))
    if not arrs:
        return None
    total = sum(len(a) for a in arrs)
    if total <= max_pixels:
        return np.concatenate(arrs).astype(np.float64) / 255.0
    rng = np.random.default_rng(0)
    parts = []
    for a in arrs:
        k = max(1, round(max_pixels * len(a) / total))
        parts.append(a[rng.choice(len(a), size=min(k, len(a)), replace=False)])
    return np.concatenate(parts).astype(np.float64) / 255.0


def _contrast_vs(px: np.ndarray, text_rgb: tuple[int, int, int], scrim_alpha: float = 0.0) -> float:
    """Worst-case (percentile) contrast between text and pixels darkened by a black scrim of `scrim_alpha`
    (blending in sRGB space, as the compositor does)."""
    lt = float(wcag_luminance(np.array(text_rgb) / 255.0))
    if lt >= 0.5:  # light text: the brightest (and brightened) background pixels are the worst case
        lum = wcag_luminance(np.clip(px + BG_MARGIN, 0.0, 1.0) * (1.0 - scrim_alpha))
        worst = float(np.percentile(lum, BG_PERCENTILE))
    else:  # dark text: the darkest (and darkened) background pixels are the worst case
        lum = wcag_luminance(np.clip(px - BG_MARGIN, 0.0, 1.0) * (1.0 - scrim_alpha))
        worst = float(np.percentile(lum, 100.0 - BG_PERCENTILE))
    return contrast_ratio(lt, worst)


@dataclass(frozen=True)
class Legibility:
    text_rgb: tuple[int, int, int]
    stroke_rgb: tuple[int, int, int]
    backdrop_alpha: float  # 0 = no backdrop
    before: float | None
    after: float | None
    correction: str | None


def plan_legibility(px: np.ndarray | None, base_backdrop: float = 0.0, target: float = MIN_CONTRAST, *,
                    allow_dark_text: bool = True) -> Legibility:
    """Choose text colour / backdrop so that the measured contrast reaches `target`.
    1. white text already passes -> unchanged;
    2. the whole box is light enough for dark text -> switch to dark text;
    3. otherwise add the lightest black backdrop that reaches the target (bisection on its opacity)."""
    if px is None or len(px) == 0:
        return Legibility(WHITE, (10, 10, 14), base_backdrop, None, None, None)
    before = _contrast_vs(px, WHITE, base_backdrop)
    if before >= target:
        return Legibility(WHITE, (10, 10, 14), base_backdrop, before, before, None)
    dark = _contrast_vs(px, DARK, 0.0) if allow_dark_text and base_backdrop == 0.0 else 0.0
    if dark >= target:
        return Legibility(DARK, (245, 245, 245), 0.0, before, dark, "dark_text")
    lo, hi = base_backdrop, MAX_BACKDROP_ALPHA
    if _contrast_vs(px, WHITE, hi) < target:  # cannot happen for WHITE vs <=8 % of white, kept for safety
        hi = 1.0
    for _ in range(20):
        mid = (lo + hi) / 2
        if _contrast_vs(px, WHITE, mid) >= target:
            hi = mid
        else:
            lo = mid
    alpha = min(1.0, hi + 0.02)
    return Legibility(WHITE, (10, 10, 14), alpha, before, _contrast_vs(px, WHITE, alpha), "backdrop")


def _soft_backdrop(w: int, h: int, alpha: float, radius: int, inset: int) -> Image.Image:
    """Black rounded rectangle with feathered edges; full opacity everywhere glyphs can be."""
    a = round(255 * alpha)
    mask = Image.new("L", (w, h), 0)
    ImageDraw.Draw(mask).rounded_rectangle([inset, inset, w - 1 - inset, h - 1 - inset], radius=radius, fill=a)
    blur = max(1, inset // 2)
    mask = mask.filter(ImageFilter.GaussianBlur(blur))
    out = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    out.putalpha(mask)
    return out


def _line_metrics(font, size: int) -> tuple[int, int]:
    try:
        ascent, descent = font.getmetrics()
    except AttributeError:
        ascent, descent = size, size // 4
    return ascent, descent


@dataclass(frozen=True)
class _CaptionLayout:
    font: object
    size: int
    stroke: int
    lines: list[str]
    line_h: int
    pad: int
    left: int
    top: int
    width: int
    height: int


def _caption_layout(text: str, frame_w: int, frame_h: int, anchor_y: float) -> _CaptionLayout | None:
    text = clean_text(text, 120)
    if not text:
        return None
    left = int(frame_w * SAFE_LEFT)
    right = int(frame_w * (1 - SAFE_RIGHT))
    top = int(frame_h * SAFE_TOP)
    bottom = int(frame_h * (1 - SAFE_BOTTOM))
    box_w = right - left
    max_h = int((bottom - top) * 0.55)

    size = max(12, int(frame_w * 0.105))
    min_size = max(10, int(frame_w * 0.035))
    while True:
        font = load_font(size, text)
        stroke = max(1, size // 14)
        lines = wrap(text, font, box_w - 2 * stroke - size * 0.2)
        ascent, descent = _line_metrics(font, size)
        line_h = int((ascent + descent) * 1.08)
        total_h = line_h * len(lines)
        if (len(lines) <= 4 and total_h <= max_h) or size <= min_size:
            break
        size = max(min_size, int(size * 0.9))
    if len(lines) > 6:  # only reachable at min size with a very long text
        lines = lines[:6]
        lines[-1] = lines[-1][: max(1, len(lines[-1]) - 1)] + "…"
        total_h = line_h * len(lines)

    pad = stroke * 2 + size // 3
    canvas_w = box_w
    canvas_h = total_h + 2 * pad
    pos_y = int(top + (bottom - top) * anchor_y - canvas_h / 2)
    pos_y = max(top, min(pos_y, bottom - canvas_h))
    return _CaptionLayout(font, size, stroke, lines, line_h, pad, left, pos_y, canvas_w, canvas_h)


def caption_box(text: str, frame_w: int, frame_h: int, *, anchor_y: float = 0.40) -> tuple[int, int, int, int] | None:
    """(x, y, w, h) in frame pixels of the sprite `render_caption` will produce for `text` (None for empty text),
    so the caller can sample exactly that region of the background at full resolution (Q-205)."""
    lay = _caption_layout(text, frame_w, frame_h, anchor_y)
    return None if lay is None else (lay.left, lay.top, lay.width, lay.height)


def _plan_pixels(backgrounds: Sequence[np.ndarray] | None, box_samples: Sequence[np.ndarray] | None,
                 box: tuple[int, int, int, int], frame_w: int, frame_h: int) -> np.ndarray | None:
    if box_samples:
        return sample_pixels(box_samples)
    return box_pixels(backgrounds, box, frame_w, frame_h) if backgrounds else None


def render_caption(text: str, frame_w: int, frame_h: int, dst: Path, *, anchor_y: float = 0.40,
                   backgrounds: Sequence[np.ndarray] | None = None, allow_dark_text: bool = True,
                   box_samples: Sequence[np.ndarray] | None = None) -> TextSprite | None:
    """Big centered caption inside the safe zone. Returns None for empty text.

    `box_samples` (preferred, Q-205): full-resolution crops of exactly `caption_box(...)` from the frames that
    will be behind the caption. `backgrounds`: whole frames (uint8 HxWx3, any size with the frame's aspect ratio)
    -- a DOWNSCALED frame averages small bright detail away, so the guarantee only holds for full-resolution
    input. With either, the WCAG contrast of the text against the pixels under its box is measured and raised
    to `MIN_CONTRAST` with a soft backdrop or dark text (see `plan_legibility`). `allow_dark_text=False` when the
    background may later be darkened (the video's closing fade to black)."""
    lay = _caption_layout(text, frame_w, frame_h, anchor_y)
    if lay is None:
        return None
    font, size, stroke, lines, line_h, pad = lay.font, lay.size, lay.stroke, lay.lines, lay.line_h, lay.pad
    left, pos_y, canvas_w, canvas_h = lay.left, lay.top, lay.width, lay.height

    px = _plan_pixels(backgrounds, box_samples, (left, pos_y, canvas_w, canvas_h), frame_w, frame_h)
    leg = plan_legibility(px, allow_dark_text=allow_dark_text)
    shadow_rgba = (0, 0, 0, 200) if leg.text_rgb == WHITE else (255, 255, 255, 140)
    shadow = Image.new("RGBA", (canvas_w, canvas_h), (0, 0, 0, 0))
    fg = Image.new("RGBA", (canvas_w, canvas_h), (0, 0, 0, 0))
    ds, df = ImageDraw.Draw(shadow), ImageDraw.Draw(fg)
    y = pad
    for line in lines:
        lw = _text_w(font, line)
        x = (canvas_w - lw) / 2
        ds.text((x + stroke, y + stroke * 1.5), line, font=font, fill=shadow_rgba)
        df.text((x, y), line, font=font, fill=(*leg.text_rgb, 255), stroke_width=stroke,
                stroke_fill=(*leg.stroke_rgb, 235))
        y += line_h
    shadow = shadow.filter(ImageFilter.GaussianBlur(max(1, size // 10)))
    img = Image.alpha_composite(shadow, fg)
    if leg.backdrop_alpha > 0:
        # the feathered edge stays inside the padding, so every glyph sits on full backdrop opacity
        inset = max(1, pad // 4)
        img = Image.alpha_composite(_soft_backdrop(canvas_w, canvas_h, leg.backdrop_alpha, size // 3, inset), img)

    img.save(dst, "PNG")
    return TextSprite(dst, left, pos_y, canvas_w, canvas_h, leg.before, leg.after, leg.correction)


def _tag_layout(song_title: str, artist_name: str, frame_w: int, frame_h: int):
    title, artist = clean_text(song_title, 80).replace("\n", " "), clean_text(artist_name, 80).replace("\n", " ")
    label = " — ".join(p for p in (title, artist) if p)
    if not label:
        return None
    label = "♪ " + label
    left = int(frame_w * SAFE_LEFT)
    max_w = int(frame_w * (1 - SAFE_RIGHT)) - left
    size = max(10, int(frame_w * 0.032))
    font = load_font(size, label)
    pad_x, pad_y = size * 0.7, size * 0.45
    if _text_w(font, "♪") == 0 or not _glyph_ok(font):
        label = label[2:]
    while _text_w(font, label) + 2 * pad_x > max_w and len(label) > 2:
        label = label[:-2].rstrip() + "…"
    ascent, descent = _line_metrics(font, size)
    w = int(_text_w(font, label) + 2 * pad_x)
    h = int(ascent + descent + 2 * pad_y)
    y = int(frame_h * (1 - SAFE_BOTTOM)) - h - int(frame_h * 0.01)
    return font, label, pad_x, pad_y, left, y, w, h


def tag_box(song_title: str, artist_name: str, frame_w: int, frame_h: int) -> tuple[int, int, int, int] | None:
    """(x, y, w, h) in frame pixels of the sprite `render_tag` will produce (None when there is no label)."""
    lay = _tag_layout(song_title, artist_name, frame_w, frame_h)
    return None if lay is None else lay[4:]


def render_tag(song_title: str, artist_name: str, frame_w: int, frame_h: int, dst: Path, *,
               backgrounds: Sequence[np.ndarray] | None = None,
               box_samples: Sequence[np.ndarray] | None = None) -> TextSprite | None:
    """Small 'song title — artist' pill at the bottom-left of the safe zone. With `box_samples` (full-resolution
    crops of `tag_box(...)`, preferred) or `backgrounds`, the pill's opacity is raised when needed so the label
    reaches `MIN_CONTRAST` (it never switches to dark text)."""
    lay = _tag_layout(song_title, artist_name, frame_w, frame_h)
    if lay is None:
        return None
    font, label, pad_x, pad_y, left, y, w, h = lay
    base = 120 / 255
    px = _plan_pixels(backgrounds, box_samples, (left, y, w, h), frame_w, frame_h)
    leg = plan_legibility(px, base_backdrop=base)
    img = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle([0, 0, w - 1, h - 1], radius=h // 2, fill=(0, 0, 0, round(255 * leg.backdrop_alpha)))
    d.text((pad_x, pad_y), label, font=font, fill=(255, 255, 255, 255))
    img.save(dst, "PNG")
    return TextSprite(dst, left, y, w, h, leg.before, leg.after, leg.correction)


def _glyph_ok(font) -> bool:
    # Default bitmap fallback fonts may not have the note glyph; keep it simple.
    return isinstance(font, ImageFont.FreeTypeFont)
