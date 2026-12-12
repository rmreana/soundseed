"""On-device procedural visuals (``LOCAL_PROCEDURAL``).

Abstract, palette-driven backgrounds generated with numpy + Pillow. No AI model,
no network, no third-party media. Deterministic for a given seed.

Text from the storyboard (``visual_prompt``) is only *hashed* into a seed and
scanned for a few mood keywords; it is never interpreted otherwise.
"""
from __future__ import annotations

import hashlib
from collections.abc import Callable

import numpy as np
from PIL import Image, ImageDraw, ImageFilter

LICENSE = "Generated locally (no third-party rights)"
PROVIDER = "local-procedural"

STYLES = ("aurora", "bokeh", "waves", "rings", "stripes", "halftone", "sunburst")

_MOOD_WORDS = {
    "dark": ("dark", "night", "moody", "shadow", "noir", "melanch", "sad", "lonely", "rain"),
    "bright": ("bright", "sun", "summer", "happy", "joy", "energetic", "party", "pop", "vibrant"),
    "soft": ("dream", "soft", "calm", "chill", "gentle", "haze", "nostalg", "romantic", "lofi", "lo-fi"),
    "neon": ("neon", "club", "electr", "cyber", "rave", "synth", "laser"),
}


def seed_from(*parts: object) -> int:
    h = hashlib.sha256("\x1f".join(str(p) for p in parts).encode("utf-8", "replace")).digest()
    return int.from_bytes(h[:8], "big")


def detect_mood(*texts: str | None) -> str | None:
    blob = " ".join(t.lower() for t in texts if t)
    best, best_n = None, 0
    for mood, words in _MOOD_WORDS.items():
        n = sum(blob.count(w) for w in words)
        if n > best_n:
            best, best_n = mood, n
    return best


def pick_style(concept_seed: int, scene_index: int, mood: str | None) -> str:
    """Different concepts start at different styles; consecutive scenes rotate."""
    preferred = {
        "dark": ("bokeh", "rings", "aurora"),
        "neon": ("stripes", "sunburst", "halftone"),
        "soft": ("aurora", "waves", "bokeh"),
        "bright": ("sunburst", "halftone", "waves"),
    }.get(mood or "")
    order = list(STYLES)
    if preferred:
        order = list(preferred) + [s for s in STYLES if s not in preferred]
    # len(STYLES) is prime, so either step visits every style before repeating.
    step = 1 + (concept_seed >> 8) % 2
    offset = concept_seed % (3 if preferred else len(order))
    return order[(offset + scene_index * step) % len(order)]


# ---- colour helpers -----------------------------------------------------------
def parse_palette(palette: list[str]) -> np.ndarray:
    cols = []
    for c in palette:
        c = c.strip().lstrip("#")
        try:
            cols.append([int(c[i : i + 2], 16) for i in (0, 2, 4)])
        except (ValueError, IndexError):
            continue
    if len(cols) < 2:
        cols = [[20, 24, 60], [230, 80, 140]]
    return np.asarray(cols, dtype=np.float32)


def _lum(c: np.ndarray) -> np.ndarray:
    return c @ np.asarray([0.2126, 0.7152, 0.0722], dtype=np.float32)


def ramp(pal: np.ndarray, t: np.ndarray) -> np.ndarray:
    """Map t in [0,1] (any shape) through the palette sorted by luminance."""
    stops = pal[np.argsort(_lum(pal))]
    n = len(stops)
    x = np.clip(t, 0, 1) * (n - 1)
    i0 = np.clip(np.floor(x).astype(np.int32), 0, n - 2)
    f = (x - i0)[..., None]
    return stops[i0] * (1 - f) + stops[i0 + 1] * f


def _screen(a: np.ndarray, b: np.ndarray) -> np.ndarray:
    return 255 - (255 - a) * (255 - b) / 255


def _grid(w: int, h: int) -> tuple[np.ndarray, np.ndarray]:
    y, x = np.mgrid[0:h, 0:w].astype(np.float32)
    return x / max(w - 1, 1), y / max(h - 1, 1)


# ---- styles (all operate on a small canvas, values 0..255 float32) -------------
def _aurora(w: int, h: int, pal: np.ndarray, rng: np.random.Generator) -> np.ndarray:
    x, y = _grid(w, h)
    ang = rng.uniform(0, np.pi)
    t = (x * np.cos(ang) + y * np.sin(ang))
    t = (t - t.min()) / max(float(np.ptp(t)), 1e-6)
    img = ramp(pal, t) * 0.55
    layer = Image.new("RGB", (w, h), (0, 0, 0))
    d = ImageDraw.Draw(layer)
    for _ in range(int(rng.integers(4, 7))):
        c = pal[int(rng.integers(len(pal)))]
        cx, cy = rng.uniform(-0.1, 1.1) * w, rng.uniform(0, 1) * h
        rx, ry = rng.uniform(0.35, 0.8) * w, rng.uniform(0.12, 0.3) * h
        d.ellipse([cx - rx, cy - ry, cx + rx, cy + ry], fill=tuple(int(v) for v in c))
    blobs = np.asarray(layer.filter(ImageFilter.GaussianBlur(w * 0.12)), dtype=np.float32)
    return _screen(img, blobs * 0.85)


def _bokeh(w: int, h: int, pal: np.ndarray, rng: np.random.Generator) -> np.ndarray:
    _x, y = _grid(w, h)
    dark = pal[np.argsort(_lum(pal))][0] * 0.35
    base = np.broadcast_to(dark, (h, w, 3)) * (0.6 + 0.6 * y[..., None])
    out = base.astype(np.float32)
    for depth, blur in ((0, 0.03), (1, 0.012), (2, 0.004)):
        layer = Image.new("RGB", (w, h), (0, 0, 0))
        d = ImageDraw.Draw(layer)
        for _ in range(int(rng.integers(10, 22)) - depth * 3):
            c = pal[int(rng.integers(len(pal)))] * rng.uniform(0.45, 1.0)
            r = rng.uniform(0.03, 0.11) * w * (1.4 - depth * 0.3)
            cx, cy = rng.uniform(0, w), rng.uniform(0, h)
            d.ellipse([cx - r, cy - r, cx + r, cy + r], fill=tuple(int(v) for v in c))
        arr = np.asarray(layer.filter(ImageFilter.GaussianBlur(max(1.0, w * blur))), dtype=np.float32)
        out = _screen(out, arr * (0.55 + 0.2 * depth))
    return out


def _waves(w: int, h: int, pal: np.ndarray, rng: np.random.Generator) -> np.ndarray:
    x, y = _grid(w, h)
    f1, f2, f3 = rng.uniform(2, 5), rng.uniform(1, 3), rng.uniform(3, 8)
    p1, p2 = rng.uniform(0, 6.28, 2)
    field = np.sin(y * f1 * 3.14 + np.sin(x * f2 * 3.14 + p1) * 1.6 + p2)
    field += 0.5 * np.sin((x + y) * f3 + p1)
    t = (field - field.min()) / max(float(np.ptp(field)), 1e-6)
    t = 0.5 + 0.5 * np.sin(t * 3.14 * rng.uniform(1.0, 2.2))
    return ramp(pal, t)


def _rings(w: int, h: int, pal: np.ndarray, rng: np.random.Generator) -> np.ndarray:
    x, y = _grid(w, h)
    cx, cy = rng.uniform(0.2, 0.8), rng.uniform(0.25, 0.75)
    r = np.sqrt((x - cx) ** 2 + ((y - cy) * h / w) ** 2)
    freq = rng.uniform(5, 12)
    t = 0.5 + 0.5 * np.cos(r * freq * 6.28)
    t = t * np.clip(1.15 - r * 0.9, 0, 1)
    return ramp(pal, t * 0.85 + 0.05)


def _stripes(w: int, h: int, pal: np.ndarray, rng: np.random.Generator) -> np.ndarray:
    x, y = _grid(w, h)
    ang = rng.uniform(0.3, 1.2) * rng.choice([-1, 1])
    u = x * np.cos(ang) * w / h + y * np.sin(ang)
    n = rng.uniform(5, 11)
    band = np.floor(u * n).astype(np.int64) % len(pal)
    img = pal[band] * 0.8
    layer = Image.new("RGB", (w, h), (0, 0, 0))
    d = ImageDraw.Draw(layer)
    for _ in range(int(rng.integers(2, 4))):
        c = pal[int(rng.integers(len(pal)))]
        cx, cy, rr = rng.uniform(0, w), rng.uniform(0, h), rng.uniform(0.15, 0.4) * w
        if rng.random() < 0.5:
            d.ellipse([cx - rr, cy - rr, cx + rr, cy + rr], fill=tuple(int(v) for v in c))
        else:
            d.polygon([(cx, cy - rr), (cx + rr, cy + rr), (cx - rr, cy + rr)], fill=tuple(int(v) for v in c))
    shapes = np.asarray(layer.filter(ImageFilter.GaussianBlur(w * 0.004)), dtype=np.float32)
    return _screen(img, shapes * 0.7)


def _halftone(w: int, h: int, pal: np.ndarray, rng: np.random.Generator) -> np.ndarray:
    x, y = _grid(w, h)
    g = ramp(pal, y * 0.7 + 0.15 * np.sin(x * 4 + rng.uniform(0, 6))) * 0.45
    cell = max(6, int(w / rng.uniform(14, 24)))
    px, py = np.mgrid[0:h, 0:w]
    lx = (py % cell) / cell - 0.5
    ly = (px % cell) / cell - 0.5
    cx, cy = rng.uniform(0.2, 0.8), rng.uniform(0.2, 0.8)
    dist = np.sqrt((x - cx) ** 2 + ((y - cy) * h / w) ** 2)
    radius = np.clip(0.48 - dist * 0.55, 0.05, 0.48)
    dot = np.clip((radius - np.sqrt(lx**2 + ly**2)) * cell * 1.2, 0, 1)[..., None]
    col = ramp(pal, 1 - np.clip(dist, 0, 1))
    return g * (1 - dot) + col * dot


def _sunburst(w: int, h: int, pal: np.ndarray, rng: np.random.Generator) -> np.ndarray:
    x, y = _grid(w, h)
    cx, cy = rng.uniform(0.3, 0.7), rng.uniform(0.15, 0.6)
    a = np.arctan2((y - cy) * h / w, x - cx)
    rays = int(rng.integers(10, 22))
    t = 0.5 + 0.5 * np.sign(np.sin(a * rays))
    r = np.sqrt((x - cx) ** 2 + ((y - cy) * h / w) ** 2)
    glow = np.clip(1 - r * 1.3, 0, 1)
    base = ramp(pal, np.clip(0.25 + 0.5 * t * (1 - r) + 0.25 * glow, 0, 1))
    return base


_STYLE_FN: dict[str, Callable[[int, int, np.ndarray, np.random.Generator], np.ndarray]] = {
    "aurora": _aurora,
    "bokeh": _bokeh,
    "waves": _waves,
    "rings": _rings,
    "stripes": _stripes,
    "halftone": _halftone,
    "sunburst": _sunburst,
}


def generate(width: int, height: int, palette: list[str], seed: int, style: str, mood: str | None = None) -> Image.Image:
    """Return an RGB image of exactly ``width`` x ``height``."""
    rng = np.random.default_rng(seed)
    pal = parse_palette(palette)
    sw, sh = max(32, width // 2), max(32, height // 2)
    arr = _STYLE_FN.get(style, _aurora)(sw, sh, pal, rng).astype(np.float32)

    if mood == "dark":
        arr *= 0.72
    elif mood == "bright":
        arr = arr * 1.08 + 8
    elif mood == "neon":
        m = arr.mean(axis=2, keepdims=True)
        arr = m + (arr - m) * 1.35
    elif mood == "soft":
        arr = arr * 0.9 + 18

    img = Image.fromarray(np.clip(arr, 0, 255).astype(np.uint8), "RGB")
    if style in ("stripes", "halftone", "sunburst"):
        img = img.filter(ImageFilter.GaussianBlur(0.8 if mood != "soft" else 3))
    img = img.resize((width, height), Image.Resampling.BICUBIC)

    out = np.asarray(img, dtype=np.float32)
    # vignette
    x, y = _grid(width, height)
    v = 1 - 0.55 * np.clip(((x - 0.5) ** 2 + (y - 0.5) ** 2 * 0.8) * 1.9, 0, 1) ** 1.4
    out *= v[..., None]
    # film grain (monochrome)
    grain = rng.normal(0, 5.5 if mood != "soft" else 3.5, (height, width)).astype(np.float32)
    out += grain[..., None]
    return Image.fromarray(np.clip(out, 0, 255).astype(np.uint8), "RGB")
