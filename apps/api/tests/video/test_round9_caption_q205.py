"""Round 9 / Q-205 (qa-4): caption legibility must hold on the FULL-RESOLUTION rendered frame.

Before the fix the renderer planned legibility on frames downscaled to 1/6 with area averaging, so small bright
detail (halftone dots, sparkles) was averaged away: over qa-4's halftone background the planner believed 6.2:1
and added nothing, while the composited full-resolution frame measured ~2.2:1. Now the renderer samples
full-resolution crops of exactly the caption box (`text.caption_box` + `_clip_samples`).

Contrast is measured here independently of `app.services.video.text` with qa-4's method (WCAG 2.x relative
luminance of eroded glyph cores against the 90th luminance percentile of the ring of pixels beyond stroke and
drop shadow)."""
from __future__ import annotations

import subprocess
from pathlib import Path

import numpy as np
from app.services.video import procedural, text
from PIL import Image
from scipy import ndimage
from videotest_helpers import make_concept, make_request, requires_ffmpeg

W, H = 540, 960  # PREVIEW
MIN_CONTRAST = 4.5
MP4 = "mov,mp4,m4a,3gp,3g2,mj2"
CAPTION = "Expectation:"


# ---- independent WCAG + qa-4 ring measurement --------------------------------------------------------------
def rel_lum(rgb: np.ndarray) -> np.ndarray:
    c = np.asarray(rgb, dtype=np.float64) / 255.0
    lin = np.where(c <= 0.03928, c / 12.92, ((c + 0.055) / 1.055) ** 2.4)
    return lin[..., 0] * 0.2126 + lin[..., 1] * 0.7152 + lin[..., 2] * 0.0722


def contrast(a: float, b: float) -> float:
    hi, lo = max(a, b), min(a, b)
    return (hi + 0.05) / (lo + 0.05)


def _disk(r: int) -> np.ndarray:
    y, x = np.ogrid[-r:r + 1, -r:r + 1]
    return x * x + y * y <= r * r


def ring_contrast(img: np.ndarray, core: np.ndarray) -> float:
    """White glyph `core` pixels against the 90th luminance percentile of the ring beyond stroke and shadow."""
    w = img.shape[1]
    stroke = max(1, int(w * 0.105) // 14)
    r_in, r_out = int(2.5 * stroke + 2), int(2.5 * stroke + 2 + 8 * w / 540)
    dist = ndimage.distance_transform_edt(~core)
    shifted = np.zeros_like(core)
    dy, dx = int(1.5 * stroke), stroke
    shifted[dy:, dx:] = core[:-dy, :-dx]
    ring = (dist >= r_in) & (dist <= r_out) & (ndimage.distance_transform_edt(~shifted) >= r_in)
    assert ring.sum() >= 50
    lum_core = float(np.median(rel_lum(img[core])))
    return contrast(lum_core, float(np.percentile(rel_lum(img[ring]), 90)))


def halftone(w: int = W, h: int = H, bright=(236, 150, 200), base=(70, 25, 55), pitch=12, radius=3) -> np.ndarray:
    """qa-4's background: small bright dots (like the procedural halftone style) on a dark base."""
    yy, xx = np.mgrid[0:h, 0:w]
    dots = ((yy % pitch - pitch / 2) ** 2 + (xx % pitch - pitch / 2) ** 2) <= radius**2
    out = np.empty((h, w, 3), dtype=np.uint8)
    out[:] = base
    out[dots] = bright
    return out


def glyph_core(sprite_path: Path, x: int, y: int, w: int = W, h: int = H) -> np.ndarray:
    sprite = np.asarray(Image.open(sprite_path).convert("RGBA"))
    core_s = ndimage.binary_erosion((sprite[..., 3] == 255) & (sprite[..., :3].min(axis=2) >= 250), _disk(1))
    core = np.zeros((h, w), dtype=bool)
    core[y:y + sprite.shape[0], x:x + sprite.shape[1]] = core_s
    return core


def composite(bg: np.ndarray, spr: text.TextSprite) -> np.ndarray:
    frame = Image.fromarray(bg).convert("RGBA")
    frame.alpha_composite(Image.open(spr.path).convert("RGBA"), (spr.x, spr.y))
    return np.asarray(frame.convert("RGB"))


def measured(bg: np.ndarray, spr: text.TextSprite) -> float:
    core = glyph_core(spr.path, spr.x, spr.y, bg.shape[1], bg.shape[0])
    assert core.sum() > 500
    return ring_contrast(composite(bg, spr), core)


def decode(path: Path, t: float, w: int = W, h: int = H) -> np.ndarray:
    raw = subprocess.run(
        ["ffmpeg", "-hide_banner", "-nostdin", "-v", "error", "-protocol_whitelist", "file", "-format_whitelist", MP4,
         "-ss", f"{t:.3f}", "-f", "mov", "-i", f"file:{path}", "-frames:v", "1", "-f", "rawvideo", "-pix_fmt",
         "rgb24", "pipe:1"], capture_output=True, timeout=60, check=True, shell=False).stdout
    return np.frombuffer(raw, dtype=np.uint8).reshape(h, w, 3)


# ---- unit level --------------------------------------------------------------------------------------------
def test_q205_downscaled_planning_is_the_defect(tmp_path):
    """Characterizes the old path (kept for callers that pass whole frames): a 1/6 area-downscaled sample hides
    the dots, the planner adds nothing and the full-resolution result is far below 4.5:1."""
    bg = halftone()
    small = np.asarray(Image.fromarray(bg).resize((W // 6 // 2 * 2, H // 6 // 2 * 2), Image.Resampling.BOX))
    spr = text.render_caption(CAPTION, W, H, tmp_path / "old.png", backgrounds=[small])
    assert spr is not None and spr.correction is None
    assert measured(bg, spr) < MIN_CONTRAST


def test_q205_full_resolution_box_samples_hold_at_full_resolution(tmp_path):
    bg = halftone()
    box = text.caption_box(CAPTION, W, H)
    assert box is not None
    x, y, w, h = box
    spr = text.render_caption(CAPTION, W, H, tmp_path / "new.png", box_samples=[bg[y:y + h, x:x + w]])
    assert spr is not None and (spr.x, spr.y, spr.w, spr.h) == box  # caption_box matches the sprite
    assert spr.correction is not None and spr.contrast >= MIN_CONTRAST
    assert measured(bg, spr) >= MIN_CONTRAST


def test_tag_box_matches_render_tag(tmp_path):
    box = text.tag_box("Porch Light", "Nova Lane", W, H)
    tag = text.render_tag("Porch Light", "Nova Lane", W, H, tmp_path / "t.png")
    assert tag is not None and (tag.x, tag.y, tag.w, tag.h) == box
    assert text.tag_box("", "", W, H) is None and text.caption_box("  ", W, H) is None


def test_sample_pixels_is_capped_deterministic_and_keeps_fine_detail():
    bg = halftone(1080, 1920, pitch=24, radius=6)  # final-size frame, same dot coverage
    crops = [bg[200:900, 60:960]] * 4
    a, b = text.sample_pixels(crops), text.sample_pixels(crops)
    assert a is not None and len(a) <= text.MAX_PLAN_PIXELS + len(crops)
    assert np.array_equal(a, b)
    dot_share = float((halftone(1080, 1920, pitch=24, radius=6)[200:900, 60:960, 0] == 236).mean())
    assert abs(float((a[:, 0] > 0.9).mean()) - dot_share) < 0.01  # dots are sampled, not averaged away


# ---- renderer path: real encoded clip -> _clip_samples -> render_caption -> full-resolution frame -------------
def _halftone_clip(path: Path, seconds: float = 2.0) -> Path:
    frame = halftone().tobytes()
    n = int(seconds * 30)
    subprocess.run(["ffmpeg", "-hide_banner", "-nostdin", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgb24",
                    "-s", f"{W}x{H}", "-r", "30", "-i", "pipe:0", "-c:v", "libx264", "-pix_fmt", "yuv420p",
                    "-crf", "18", f"file:{path}"], input=frame * n, capture_output=True, timeout=120, check=True,
                   shell=False)
    return path


@requires_ffmpeg
def test_q205_renderer_samples_full_resolution_box(engine, tmp_path):
    clip = _halftone_clip(tmp_path / "clip.mp4")
    box = text.caption_box(CAPTION, W, H)
    tag = text.tag_box("Porch Light", "Nova Lane", W, H)
    crops = engine.renderer._clip_samples(clip, 0.0, 2.0, W, H, [box, tag], tmp_path)
    assert len(crops) == 2 and 6 <= len(crops[0]) == len(crops[1]) <= 8
    assert crops[0][0].shape == (box[3], box[2], 3) and crops[1][0].shape == (tag[3], tag[2], 3)
    assert not list(tmp_path.glob("samples_*"))  # the raw sample file is removed
    spr = text.render_caption(CAPTION, W, H, tmp_path / "c.png", box_samples=crops[0])
    assert spr is not None and spr.correction is not None
    assert measured(decode(clip, 1.0), spr) >= MIN_CONTRAST


@requires_ffmpeg
def test_q205_full_render_over_halftone_is_legible(engine, song, tmp_path, monkeypatch):
    """End to end: every procedural scene is qa-4's halftone; the encoded PREVIEW video is measured."""
    def fake_generate(width, height, palette, seed, style, mood=None):
        pitch = max(4, round(12 * width / W))
        return Image.fromarray(halftone(width, height, pitch=pitch, radius=max(1, pitch // 4)))

    monkeypatch.setattr(procedural, "generate", fake_generate)
    texts = [CAPTION, "Hold the line", "Every light", "Last card"]
    concept = make_concept(n_scenes=4, total=10.0, texts=texts)
    req = make_request(song, tmp_path / "out", concept=concept)
    (tmp_path / "out").mkdir()
    res = engine.render(req, None, None)
    results = []
    for s in concept.scenes:
        probe = text.render_caption(s.on_screen_text, W, H, tmp_path / f"probe_{s.index}.png")  # same layout
        assert probe is not None
        core = glyph_core(probe.path, probe.x, probe.y)
        a, b = s.start_s + 0.6, s.end_s - 0.6
        for t in (a, (a + b) / 2, b):
            results.append(ring_contrast(decode(res.video_path, t), core))
    assert min(results) >= MIN_CONTRAST, [round(r, 2) for r in results]
