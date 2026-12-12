"""Untrusted visual media: content validation and canonical re-encoding.

Accepts JPEG/PNG/WebP images (Pillow, ``formats=`` allowlist, never FFmpeg) and
MP4/MOV videos (ffprobe with a fixed demuxer allowlist) by content only;
extensions and client filenames are ignored. Everything accepted is
re-encoded into ``dst_dir`` under a random name with metadata stripped.
"""
from __future__ import annotations

import warnings
from dataclasses import dataclass
from pathlib import Path

from PIL import Image, ImageOps
from soundseed_contracts.engines import EngineError
from soundseed_contracts.enums import AssetKind
from soundseed_contracts.models import UserAsset, new_id

from . import paths
from .ffmpeg import MP4_FORMATS, FFmpeg, file_arg, input_args, run

IMAGE_FORMATS = ["JPEG", "PNG", "WEBP"]
MIN_DIM, MAX_DIM = 16, 8192
MAX_FPS = 120.0
MAX_STORED_LONG_SIDE = 2560  # images are downscaled to this on re-encode
MAX_VIDEO_LONG_SIDE = 1920
ALLOWED_CONTAINER_NAMES = {"mov", "mp4", "m4a", "3gp", "3g2", "mj2"}
_MP4_BOXES = (b"ftyp", b"moov", b"mdat", b"wide", b"free", b"skip")


@dataclass(frozen=True)
class MediaLimits:
    max_bytes: int = 50 * 1024 * 1024
    max_image_pixels: int = 40_000_000
    max_video_s: float = 120.0


def _unsupported(detail: str) -> EngineError:
    return EngineError("unsupported_media", "Unsupported or invalid media file. Use JPG, PNG, WebP, MP4 or MOV.", detail=detail)


def open_image_safely(src: Path, max_pixels: int = 40_000_000) -> Image.Image:
    """Open, bound, verify and fully decode an untrusted image. Returns RGB/RGBA."""
    # Pillow's own bomb guard as a second line of defence (errors at 2x this value).
    Image.MAX_IMAGE_PIXELS = max_pixels
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with Image.open(src, formats=IMAGE_FORMATS) as probe:
                fmt = probe.format
                w, h = probe.size
                if w * h > max_pixels or not (MIN_DIM <= w <= MAX_DIM and MIN_DIM <= h <= MAX_DIM):
                    raise _unsupported("image dimensions out of range")
                probe.verify()
            with Image.open(src, formats=IMAGE_FORMATS) as im:
                if im.format != fmt or im.size != (w, h):
                    raise _unsupported("image changed between opens")
                im.seek(0)  # first frame only for animated WebP/APNG
                im.load()
                im = ImageOps.exif_transpose(im)
                has_alpha = im.mode in ("RGBA", "LA", "PA") or (im.mode == "P" and "transparency" in im.info)
                return im.convert("RGBA" if has_alpha else "RGB")
    except EngineError:
        raise
    except (OSError, ValueError, SyntaxError, EOFError, Image.DecompressionBombError, Image.DecompressionBombWarning, MemoryError) as exc:
        raise _unsupported(f"image decode failed: {type(exc).__name__}") from None


def _head(src: Path, n: int = 16) -> bytes:
    try:
        with open(src, "rb") as f:
            return f.read(n)
    except OSError:
        return b""


def _is_image_magic(head: bytes) -> bool:
    return head.startswith((b"\xff\xd8\xff", b"\x89PNG\r\n\x1a\n")) or head[:4] == b"RIFF" and head[8:12] == b"WEBP"


def _looks_like_mp4(head: bytes) -> bool:
    return len(head) >= 8 and head[4:8] in _MP4_BOXES


def store_image(im: Image.Image, dst_dir: Path) -> tuple[Path, int, int]:
    long_side = max(im.size)
    if long_side > MAX_STORED_LONG_SIDE:
        scale = MAX_STORED_LONG_SIDE / long_side
        im = im.resize((max(1, round(im.width * scale)), max(1, round(im.height * scale))), Image.Resampling.LANCZOS)
    if im.mode == "RGBA":
        dst = paths.child(dst_dir, f"asset_{paths.token()}.png")
        im.save(dst, "PNG")  # no info/exif passed -> metadata stripped
    else:
        dst = paths.child(dst_dir, f"asset_{paths.token()}.jpg")
        im.convert("RGB").save(dst, "JPEG", quality=92)
    return dst, im.width, im.height


def _fps(v: dict) -> float:
    for key in ("avg_frame_rate", "r_frame_rate"):
        val = v.get(key)
        if isinstance(val, str) and "/" in val:
            num, den = val.split("/", 1)
            try:
                if float(den):
                    return float(num) / float(den)
            except ValueError:
                continue
    return 0.0


def validate_video(ff: FFmpeg, src: Path, max_video_s: float) -> tuple[int, int, float]:
    data = ff.probe_json(src, MP4_FORMATS, error_code="unsupported_media")
    fmt = data.get("format") or {}
    names = set(str(fmt.get("format_name") or "").split(","))
    if not names or not names <= ALLOWED_CONTAINER_NAMES:
        raise _unsupported("container not in allowlist")
    streams = [s for s in data.get("streams") or [] if isinstance(s, dict)]
    videos = [s for s in streams if s.get("codec_type") == "video" and not (s.get("disposition") or {}).get("attached_pic")]
    if len(videos) != 1:
        raise _unsupported("expected exactly one video stream")
    v = videos[0]
    try:
        w, h = int(v.get("width") or 0), int(v.get("height") or 0)
        dur = float(fmt.get("duration") or v.get("duration") or 0)
    except (TypeError, ValueError):
        raise _unsupported("unreadable video metadata") from None
    if not (MIN_DIM <= w <= MAX_DIM and MIN_DIM <= h <= MAX_DIM):
        raise _unsupported("video dimensions out of range")
    if not (0.2 <= dur <= max_video_s):
        raise _unsupported("video duration out of range")
    if not (0 < _fps(v) <= MAX_FPS):
        raise _unsupported("video frame rate out of range")
    return w, h, dur


def reencode_video(ff: FFmpeg, src: Path, dst_dir: Path, max_video_s: float) -> Path:
    dst = paths.child(dst_dir, f"asset_{paths.token()}.mp4")
    m = MAX_VIDEO_LONG_SIDE
    vf = (
        f"scale=w='min({m},iw)':h='min({m},ih)':force_original_aspect_ratio=decrease:force_divisible_by=2,"
        "fps=fps=30,setsar=1,format=yuv420p"
    )
    cmd = ff.base() + input_args(src, MP4_FORMATS) + [
        "-map", "0:v:0", "-an", "-sn", "-dn", "-map_metadata", "-1", "-map_chapters", "-1",
        "-t", f"{max_video_s:.3f}", "-vf", vf,
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-pix_fmt", "yuv420p",
        *ff.output_cap(), "-movflags", "+faststart", "-f", "mp4", file_arg(dst),
    ]
    ok = False
    try:
        run(cmd, timeout_s=ff.timeout_s, error_code="unsupported_media", error_message="Could not process this video.")
        ok = True
    except EngineError as exc:
        if exc.code == "render_timeout":
            raise
        raise _unsupported("video re-encode failed") from None
    finally:
        if not ok:
            dst.unlink(missing_ok=True)
    return dst


def validate_media(ff: FFmpeg, src: Path, dst_dir: Path, limits: MediaLimits) -> UserAsset:
    src = Path(src)
    try:
        if src.is_symlink() or not src.is_file():
            raise _unsupported("source is not a regular file")
        size = src.stat().st_size
    except OSError:
        raise _unsupported("source unreadable") from None
    if size == 0 or size > limits.max_bytes:
        raise _unsupported("file size out of range")
    dst_root = paths.safe_root(Path(dst_dir))
    head = _head(src)

    if _is_image_magic(head):
        im = open_image_safely(src, limits.max_image_pixels)
        dst, w, h = store_image(im, dst_root)
        return UserAsset(id=new_id(), kind=AssetKind.IMAGE, path=dst, width=w, height=h)

    if _looks_like_mp4(head):
        validate_video(ff, src, limits.max_video_s)
        dst = reencode_video(ff, src, dst_root, limits.max_video_s)
        try:
            p = ff.probe(dst, MP4_FORMATS, error_code="unsupported_media")
        except EngineError:
            dst.unlink(missing_ok=True)
            raise _unsupported("re-encoded video unreadable") from None
        return UserAsset(id=new_id(), kind=AssetKind.VIDEO, path=dst, width=p.width, height=p.height, duration_s=p.duration_s)

    raise _unsupported("unrecognized file signature")
