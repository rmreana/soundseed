"""Caption legibility (round 6, creative-3): every caption box reaches WCAG 2.2 AA 4.5:1 against the real background.

Backgrounds are the lightest palettes the generator produces (music recommendation + user "pastel/white"
overrides) rendered by the procedural visual generator in every style, plus a full render checked on the
encoded MP4. The contrast is measured independently of `text.plan_legibility`: the sprite PNG is composited onto
the background and the pixels around the glyphs are measured.
"""
from __future__ import annotations

import subprocess
from itertools import product
from pathlib import Path

import numpy as np
import pytest
from app.services.creative.palette import (
    Affect,
    music_palette,
    parse_user_cue,
    relative_luminance,
    user_palette,
)
from app.services.video import procedural, text
from app.services.video.renderer import LEGIBILITY_WARNING_PREFIX
from PIL import Image
from videotest_helpers import make_concept, make_request, requires_ffmpeg

W, H = 540, 960
WHITE_L = 1.0


def _lum(rgb01: np.ndarray) -> np.ndarray:
    return text.wcag_luminance(rgb01)


def lightest_palettes(k: int = 6) -> list[list[str]]:
    cands: list[list[str]] = []
    for a, v, seed in product((0.0, 0.3, 0.6, 1.0), (0.4, 0.7, 1.0), range(6)):
        cands.append(music_palette(a, v, seed).colors)
    for words in ("pastel white airy", "pastel yellow light", "light beige", "pastel pink bright", "white"):
        cue = parse_user_cue(words)
        assert cue is not None
        for seed in range(6):
            cands.append(user_palette(cue, Affect(0.2, 0.9, False), seed).colors)
    cands.sort(key=lambda p: -np.mean([relative_luminance(c) for c in p]))
    return cands[:k]


def _composite(bg: np.ndarray, sprite: Image.Image, x: int, y: int) -> tuple[np.ndarray, np.ndarray]:
    s = np.asarray(sprite.convert("RGBA"), dtype=np.float64) / 255.0
    h, w = s.shape[:2]
    region = bg[y:y + h, x:x + w, :3].astype(np.float64) / 255.0
    a = s[..., 3:4]
    return s[..., :3] * a + region * (1 - a), s


def measured_contrast(bg: np.ndarray, spr: text.TextSprite) -> float:
    """Contrast between the caption's fill colour and the background *around* its glyphs after compositing:
    interior pixels of the box that carry no glyph/stroke (sprite RGB is pure black = backdrop/shadow, or the
    sprite is transparent)."""
    img = Image.open(spr.path)
    comp, s = _composite(bg, img, spr.x, spr.y)
    m = int(0.12 * spr.h)
    comp, s = comp[m:-m, m:-m], s[m:-m, m:-m]
    rgb, alpha = s[..., :3], s[..., 3]
    dark_text = spr.correction == "dark_text"
    if dark_text:
        mask = alpha < 0.02
        text_l = float(_lum(np.array(text.DARK) / 255.0))
    else:
        mask = (np.all(rgb < 0.01, axis=-1) & (alpha > 0)) | (alpha < 0.02)
        text_l = WHITE_L
    assert mask.sum() > 200, "not enough background pixels to measure"
    lum = _lum(comp[mask])
    worst = float(np.percentile(lum, 5 if dark_text else 95))
    return text.contrast_ratio(text_l, worst)


def test_wcag_formula():
    assert text.contrast_ratio(1.0, 0.0) == pytest.approx(21.0)
    assert float(_lum(np.array([1.0, 1.0, 1.0]))) == pytest.approx(1.0)
    # #767676 on white is the classic 4.54:1 AA boundary
    grey = float(_lum(np.array([0x76, 0x76, 0x76]) / 255.0))
    assert text.contrast_ratio(1.0, grey) == pytest.approx(4.54, abs=0.01)


@pytest.mark.parametrize("palette", lightest_palettes())
def test_every_caption_box_over_the_lightest_palettes_reaches_4_5(tmp_path: Path, palette):
    assert np.mean([relative_luminance(c) for c in palette]) > 0.4  # these really are light palettes
    results = []
    for i, style in enumerate(procedural.STYLES):
        bg = np.asarray(procedural.generate(W, H, palette, 1234 + i, style).convert("RGB"))
        for j, caption in enumerate(("Wait for the drop", "This is the song you play at 2am when nobody is awake")):
            spr = text.render_caption(caption, W, H, tmp_path / f"c_{i}_{j}.png", backgrounds=[bg])
            assert spr is not None and spr.contrast is not None
            assert spr.contrast >= text.MIN_CONTRAST
            results.append(measured_contrast(bg, spr))
        tag = text.render_tag("Porch Light", "Nova Lane", W, H, tmp_path / f"t_{i}.png", backgrounds=[bg])
        assert tag is not None and tag.contrast is not None and tag.contrast >= text.MIN_CONTRAST
    assert min(results) >= text.MIN_CONTRAST, results  # 100 % of caption boxes


def test_dark_background_needs_no_correction(tmp_path: Path):
    bg = np.full((H, W, 3), 20, dtype=np.uint8)
    spr = text.render_caption("Quiet line", W, H, tmp_path / "c.png", backgrounds=[bg])
    assert spr is not None and spr.correction is None and spr.contrast_before == spr.contrast
    assert spr.contrast >= 15
    img = np.asarray(Image.open(spr.path))
    assert img[..., 3][5, 5] == 0  # no backdrop drawn


def test_uniform_light_background_switches_to_dark_text(tmp_path: Path):
    bg = np.full((H, W, 3), 250, dtype=np.uint8)
    spr = text.render_caption("Bright day", W, H, tmp_path / "c.png", backgrounds=[bg])
    assert spr is not None and spr.correction == "dark_text" and spr.contrast_before < 1.5
    assert measured_contrast(bg, spr) >= text.MIN_CONTRAST


def test_mixed_background_gets_a_backdrop(tmp_path: Path):
    bg = np.zeros((H, W, 3), dtype=np.uint8)
    bg[:, ::2] = 255  # half white, half black: neither text colour works alone
    spr = text.render_caption("Busy background", W, H, tmp_path / "c.png", backgrounds=[bg])
    assert spr is not None and spr.correction == "backdrop"
    assert measured_contrast(bg, spr) >= text.MIN_CONTRAST


def test_without_backgrounds_rendering_is_unchanged(tmp_path: Path):
    spr = text.render_caption("No measurement", W, H, tmp_path / "c.png")
    assert spr is not None and spr.contrast is None and spr.correction is None


@requires_ffmpeg
def test_full_render_over_a_white_palette_is_legible_in_the_encoded_video(engine, song, tmp_path: Path):
    concept = make_concept(n_scenes=3, total=9.0, texts=["Wait for it", "Second line", "Last card"])
    concept = concept.model_copy(update={"palette": ["#FFFFFF", "#FFF7E8", "#F4F1FF"]})
    req = make_request(song, tmp_path / "out", concept=concept)
    (tmp_path / "out").mkdir()
    res = engine.render(req, None, None)
    notes = [w for w in res.warnings if w.startswith(LEGIBILITY_WARNING_PREFIX)]
    assert len(notes) == 1 and "4.5:1" in notes[0]
    # decode a frame in the middle of scene 1 and measure the caption box margins (no glyphs there)
    t = 1.5
    raw = subprocess.run(
        ["ffmpeg", "-hide_banner", "-nostdin", "-v", "error", "-protocol_whitelist", "file",
         "-format_whitelist", "mov,mp4,m4a,3gp,3g2,mj2", "-ss", f"{t}", "-f", "mov", "-i", f"file:{res.video_path}",
         "-frames:v", "1", "-f", "rawvideo", "-pix_fmt", "rgb24", "pipe:1"],
        capture_output=True, timeout=60, check=True).stdout
    frame = np.frombuffer(raw, dtype=np.uint8).reshape(H, W, 3)
    probe = text.render_caption("Wait for it", W, H, tmp_path / "probe.png")  # same deterministic layout
    assert probe is not None
    m = int(0.12 * probe.h)
    side = frame[probe.y + m: probe.y + probe.h - m, probe.x + m: probe.x + m + 12]
    lum = _lum(side.reshape(-1, 3) / 255.0)
    # white text over a darkened backdrop, or dark text over a uniformly light background
    white_ok = text.contrast_ratio(1.0, float(np.percentile(lum, 95)))
    dark_ok = text.contrast_ratio(float(_lum(np.array(text.DARK) / 255.0)), float(np.percentile(lum, 5)))
    assert max(white_ok, dark_ok) >= text.MIN_CONTRAST
