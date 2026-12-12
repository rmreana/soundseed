"""User media validation (hostile uploads) and user assets in renders."""
from __future__ import annotations

import subprocess
from pathlib import Path

import numpy as np
import pytest
from app.services.video import get_engine
from app.services.video.ffmpeg import MP4_FORMATS
from app.services.video.media import validate_video
from PIL import Image
from soundseed_contracts.engines import EngineError
from soundseed_contracts.enums import AssetKind, AssetSource
from videotest_helpers import (
    make_concept,
    make_request,
    make_time_coded_wav,
    requires_ffmpeg,
)

pytestmark = requires_ffmpeg


def make_jpeg(path: Path, size=(800, 600)) -> Path:
    arr = (np.random.default_rng(1).random((size[1], size[0], 3)) * 255).astype("uint8")
    im = Image.fromarray(arr)
    exif = Image.Exif()
    exif[0x010F] = "SecretCameraMaker"
    im.save(path, "JPEG", exif=exif.tobytes())
    return path


def make_mp4(path: Path, seconds: float = 2.0, size: str = "640x360") -> Path:
    # Test-fixture generation only (lavfi source); the engine never opens lavfi.
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", f"testsrc2=size={size}:rate=25:duration={seconds}",
                    "-metadata", "title=SecretTitle", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-f", "mp4", str(path)],
                   check=True, timeout=60)
    return path


def test_image_is_validated_and_reencoded_without_metadata(engine, tmp_path):
    src = make_jpeg(tmp_path / "upload.bin")
    asset = engine.validate_user_media(src, tmp_path / "store")
    assert asset.kind == AssetKind.IMAGE and (asset.width, asset.height) == (800, 600)
    assert asset.path.parent == (tmp_path / "store").resolve()
    assert "upload" not in asset.path.name
    assert b"SecretCameraMaker" not in asset.path.read_bytes()


def test_png_with_alpha_kept_as_png(engine, tmp_path):
    src = tmp_path / "a.webp"  # extension is irrelevant
    Image.new("RGBA", (64, 64), (255, 0, 0, 128)).save(src, "PNG")
    asset = engine.validate_user_media(src, tmp_path / "store")
    assert asset.path.suffix == ".png"


def test_video_is_validated_and_reencoded(engine, tmp_path):
    src = make_mp4(tmp_path / "clip.mov")
    asset = engine.validate_user_media(src, tmp_path / "store")
    assert asset.kind == AssetKind.VIDEO and asset.width == 640 and asset.height == 360
    assert asset.duration_s == pytest.approx(2.0, abs=0.2)
    assert b"SecretTitle" not in asset.path.read_bytes()


@pytest.mark.parametrize("content", [
    b"just some text pretending to be an image",
    b"\x89PNG\r\n\x1a\n" + b"garbage" * 20,  # PNG magic, broken body
    b"\xff\xd8\xff\xe0" + b"\x00" * 50,  # JPEG magic, broken body
    b"\x00\x00\x00\x18ftypisom" + b"\x00" * 100,  # MP4 magic, broken body
    b"%PDF-1.7\n...",
    b"GIF89a" + b"\x00" * 30,
])
@pytest.mark.parametrize("name", ["x.jpg", "x.mp4", "x.png"])
def test_renamed_non_media_rejected(engine, tmp_path, content, name):
    src = tmp_path / name
    src.write_bytes(content)
    with pytest.raises(EngineError) as ei:
        engine.validate_user_media(src, tmp_path / "store")
    assert ei.value.code == "unsupported_media"
    assert str(tmp_path) not in ei.value.message
    assert not any((tmp_path / "store").glob("*")) if (tmp_path / "store").exists() else True


def test_oversize_image_rejected(settings, tmp_path):
    eng = get_engine(settings.model_copy(update={"max_image_pixels": 10_000}))
    src = tmp_path / "big.png"
    Image.new("RGB", (200, 200)).save(src, "PNG")  # 40 000 px > 10 000
    with pytest.raises(EngineError):
        eng.validate_user_media(src, tmp_path / "store")


def test_too_long_video_rejected(settings, tmp_path):
    eng = get_engine(settings.model_copy(update={"max_user_video_duration_s": 1}))
    with pytest.raises(EngineError):
        eng.validate_user_media(make_mp4(tmp_path / "v.mp4", seconds=2.0), tmp_path / "store")


def _secret_target(tmp_path: Path) -> Path:
    d = tmp_path / "campB"
    d.mkdir()
    return make_time_coded_wav(d / "track.wav", duration_s=3.0)


@pytest.mark.parametrize("name", ["evil.mp4", "evil.mp3", "evil.mov"])
def test_ffconcat_playlist_rejected_and_reads_nothing(engine, tmp_path, name):
    """F-001: an ffconcat list renamed to a media extension must not make FFmpeg read another file."""
    _secret_target(tmp_path)
    src = tmp_path / name
    src.write_bytes(b"ffconcat version 1.0\nfile campB/track.wav\n")
    store = tmp_path / "store"
    with pytest.raises(EngineError):
        engine.validate_user_media(src, store)
    assert not store.exists() or not any(store.iterdir())
    # Even when probed directly (bypassing the magic-byte precheck) the demuxer allowlist refuses it.
    with pytest.raises(EngineError):
        validate_video(engine.ff, src, 120)


def test_ffconcat_with_mp4_magic_rejected(engine, tmp_path):
    _secret_target(tmp_path)
    src = tmp_path / "evil.mp4"
    # Starts with bytes that pass the MP4 box precheck, rest is a concat script.
    src.write_bytes(b"\x00\x00\x00\x08free" + b"\nffconcat version 1.0\nfile campB/track.wav\n")
    with pytest.raises(EngineError):
        engine.validate_user_media(src, tmp_path / "store")


@pytest.mark.parametrize("name", ["list.m3u8", "list.mp4"])
def test_hls_playlist_rejected(engine, tmp_path, name):
    secret = _secret_target(tmp_path)
    src = tmp_path / name
    src.write_bytes(f"#EXTM3U\n#EXT-X-TARGETDURATION:10\n#EXTINF:3.0,\n{secret.name}\n#EXT-X-ENDLIST\n".encode())
    with pytest.raises(EngineError):
        engine.validate_user_media(src, tmp_path / "store")
    with pytest.raises(EngineError):
        engine.ff.probe_json(src, MP4_FORMATS)


def test_symlink_upload_rejected(engine, tmp_path):
    real = make_jpeg(tmp_path / "real.jpg")
    link = tmp_path / "link.jpg"
    link.symlink_to(real)
    with pytest.raises(EngineError):
        engine.validate_user_media(link, tmp_path / "store")


def test_user_image_and_video_used_in_render(engine, song, tmp_path):
    store = tmp_path / "store"
    img = engine.validate_user_media(make_jpeg(tmp_path / "u1", size=(1200, 800)), store)
    vid = engine.validate_user_media(make_mp4(tmp_path / "u2", seconds=1.0), store)
    unknown = "f" * 32
    concept = make_concept(asset_ids=[vid.id, None, unknown, None])
    res = engine.render(make_request(song, tmp_path / "out", concept=concept, user_assets=[img, vid]))
    used = {u.scene_index: u for u in res.used_assets}
    assert used[0].source == AssetSource.USER_UPLOAD and used[0].asset_id == vid.id  # pinned video (looped)
    # unpinned image distributed over the remaining scenes, including the one with an unknown pin
    for i in (1, 2, 3):
        assert used[i].source == AssetSource.USER_UPLOAD and used[i].asset_id == img.id
    assert any("pinned media was not provided" in w for w in res.warnings)
    assert res.probe.width == 540 and abs(res.probe.duration_s - 15.0) <= 0.25


def test_unusable_user_asset_falls_back(engine, song, tmp_path):
    from soundseed_contracts.models import UserAsset, new_id

    bogus = tmp_path / "fake.jpg"
    bogus.write_bytes(b"not an image")
    asset = UserAsset(id=new_id(), kind=AssetKind.IMAGE, path=bogus, width=10, height=10)
    res = engine.render(make_request(song, tmp_path / "out", user_assets=[asset]))
    assert all(u.source == AssetSource.LOCAL_PROCEDURAL for u in res.used_assets)
    assert res.warnings
