"""F-001 (FFmpeg demuxer allowlist), F-009 (streamed size caps), F-017 (decode limits), hostile filenames,
storage containment — through the HTTP API with the real engines, plus direct engine probes that skip the
magic-byte precheck so the `-format_whitelist` control itself is tested."""
from __future__ import annotations

import io
import struct
import zlib
from pathlib import Path

import pytest
from app.config import build_engine_settings
from app.services.music import media as music_media
from app.services.video import get_engine as get_video_engine
from PIL import Image
from soundseed_contracts.engines import EngineError

from .conftest import (
    API,
    H,
    assert_envelope,
    create_campaign,
    needs_ffmpeg,
    upload,
    wav_bytes,
)

pytestmark = needs_ffmpeg


def _png(w: int, h: int) -> bytes:
    b = io.BytesIO()
    Image.new("RGB", (w, h), (200, 30, 30)).save(b, "PNG")
    return b.getvalue()


def _png_header_bomb(w: int, h: int) -> bytes:
    def chunk(t: bytes, d: bytes) -> bytes:
        return struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d) & 0xFFFFFFFF)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(b"\x00" * 10)) + chunk(b"IEND", b""))


def _plant_secret_wav(storage_root: Path) -> Path:
    """A file the attacker wants FFmpeg to read: a sibling inside the storage root."""
    target = storage_root / "victim"
    target.mkdir(parents=True, exist_ok=True)
    p = target / "track.wav"
    p.write_bytes(wav_bytes(6.0))
    return p


def _storage_files(root: Path) -> set[Path]:
    return {p for p in root.rglob("*") if p.is_file()}


PLAYLISTS = {
    "ffconcat": b"ffconcat version 1.0\nfile victim/track.wav\nfile ../victim/track.wav\n",
    "ffconcat_riff_prefixed": b"RIFF\x24\x00\x00\x00WAVEffconcat version 1.0\nfile victim/track.wav\n",
    "ffconcat_id3_prefixed": b"ID3\x04\x00\x00\x00\x00\x00\x00ffconcat version 1.0\nfile victim/track.wav\n",
    "hls": b"#EXTM3U\n#EXT-X-TARGETDURATION:10\n#EXTINF:10,\nvictim/track.wav\n#EXT-X-ENDLIST\n",
    "hls_ftyp_prefixed": b"\x00\x00\x00\x18ftypM4A \x00\x00\x00\x00#EXTM3U\n#EXTINF:10,\nvictim/track.wav\n",
}


@pytest.mark.parametrize("name", sorted(PLAYLISTS))
@pytest.mark.parametrize("filename", ["song.mp3", "song.wav", "song.m4a", "list.m3u8", "x.ffconcat"])
def test_playlist_uploads_rejected_as_track(client, name, filename):
    _plant_secret_wav(client.rt.storage.root)
    cid = create_campaign(client)["id"]
    before = _storage_files(client.rt.storage.root)
    r = upload(client, cid, PLAYLISTS[name], filename, ctype="audio/mpeg")
    assert_envelope(r, 422, "unsupported_media")
    assert client.get(f"{API}/campaigns/{cid}/track").status_code == 404
    assert _storage_files(client.rt.storage.root) == before  # nothing new stored, temp dir cleaned


@pytest.mark.parametrize("name", sorted(PLAYLISTS))
def test_playlist_uploads_rejected_as_asset(client, name):
    _plant_secret_wav(client.rt.storage.root)
    cid = create_campaign(client)["id"]
    r = upload(client, cid, PLAYLISTS[name], "clip.mp4", kind="assets", ctype="video/mp4")
    assert_envelope(r, 422, "unsupported_media")
    assert client.get(f"{API}/campaigns/{cid}/assets").json()["items"] == []


@pytest.mark.parametrize("name", ["ffconcat", "hls"])
def test_format_whitelist_blocks_playlists_without_magic_precheck(tmp_path, settings, name):
    """Defence in depth: call ffprobe/ffmpeg wrappers directly (skipping the magic-byte check)."""
    es = build_engine_settings(settings)
    _plant_secret_wav(tmp_path)
    up = tmp_path / "0123456789abcdef0123456789abcdef"  # extension-less random-style name
    up.write_bytes(PLAYLISTS[name])
    with pytest.raises(EngineError) as ei:
        music_media.probe_audio(up, es)
    assert ei.value.code == "unsupported_media"
    video = get_video_engine(es)
    out = tmp_path / "out"
    out.mkdir()
    up2 = tmp_path / "fedcba9876543210fedcba9876543210"
    up2.write_bytes(b"\x00\x00\x00\x18ftypisom" + PLAYLISTS[name])
    with pytest.raises(EngineError):
        video.validate_user_media(up2, out)
    assert list(out.iterdir()) == []


def test_positive_control_ffconcat_is_dangerous_without_whitelist(tmp_path):
    """Proves the fixture is a real attack: with only `-protocol_whitelist file` FFmpeg follows the list."""
    import shutil
    import subprocess

    _plant_secret_wav(tmp_path)
    up = tmp_path / "0123456789abcdef0123456789abcdef"
    up.write_bytes(PLAYLISTS["ffconcat"].split(b"\nfile ../")[0] + b"\n")
    p = subprocess.run([shutil.which("ffprobe"), "-hide_banner", "-v", "error", "-protocol_whitelist", "file",
                        "-show_entries", "format=format_name", "-of", "csv=p=0", f"file:{up}"],
                       capture_output=True, text=True, timeout=30, check=False)
    assert p.stdout.strip() == "concat"


def test_chunked_oversize_upload_aborted_and_cleaned(client):
    cid = create_campaign(client)["id"]
    limit = client.rt.settings.max_upload_bytes

    def gen():
        yield b'--XyZ\r\nContent-Disposition: form-data; name="file"; filename="a.wav"\r\nContent-Type: audio/wav\r\n\r\n'
        sent = 0
        while sent < limit + 512 * 1024:
            yield b"\x00" * 65536
            sent += 65536
        yield b"\r\n--XyZ--\r\n"

    r = client.post(f"{API}/campaigns/{cid}/track", content=gen(),
                    headers={**H, "Content-Type": "multipart/form-data; boundary=XyZ"})
    assert_envelope(r, 413, "payload_too_large")
    tmp = client.rt.storage.root / "_tmp"
    assert list(tmp.iterdir()) == []


def test_declared_oversize_upload_rejected_before_reading(client):
    cid = create_campaign(client)["id"]
    r = client.post(f"{API}/campaigns/{cid}/track", content=b"x",
                    headers={**H, "Content-Type": "multipart/form-data; boundary=XyZ",
                             "Content-Length": str(10 * 1024 * 1024 * 1024)})
    assert_envelope(r, 413, "payload_too_large")


@pytest.mark.parametrize("files", [
    [("file", ("a.wav", b"RIFF", "audio/wav")), ("file", ("b.wav", b"RIFF", "audio/wav"))],
    [("notfile", ("a.wav", b"RIFF", "audio/wav"))],
])
def test_multipart_shape_enforced(client, files):
    cid = create_campaign(client)["id"]
    assert_envelope(client.post(f"{API}/campaigns/{cid}/track", files=files, headers=H), 400, "bad_request")


def test_non_multipart_upload_rejected(client):
    cid = create_campaign(client)["id"]
    r = client.post(f"{API}/campaigns/{cid}/track", content=wav_bytes(6), headers={**H, "Content-Type": "audio/wav"})
    assert_envelope(r, 415, "unsupported_media_type")


def test_hostile_filename_never_reaches_a_path(client):
    root = client.rt.storage.root
    cid = create_campaign(client)["id"]
    name = "../../../../tmp/evil\u202egnp.wav"
    r = upload(client, cid, wav_bytes(8.0), name)
    assert r.status_code == 201, r.text
    shown = r.json()["original_filename"]
    assert "/" not in shown and "\\" not in shown and "\u202e" not in shown and ".." not in shown
    for p in _storage_files(root):
        assert p.resolve().is_relative_to(root)
        assert "evil" not in p.name
    with client.rt.sf() as db:
        from app.models import Track
        key = db.query(Track).one().storage_key
    assert key.startswith(f"{cid}/track/") and key.endswith(".wav")


@pytest.mark.parametrize("label,data,name", [
    ("png_header_bomb", _png_header_bomb(60000, 60000), "x.png"),
    ("png_too_wide", _png(9000, 20), "x.png"),
    ("svg_script", b'<svg xmlns="http://www.w3.org/2000/svg" onload="alert(1)"><script>alert(1)</script></svg>', "x.svg"),
    ("svg_as_png", b'<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script></svg>', "x.png"),
    ("html_as_jpg", b"<html><script>alert(document.domain)</script></html>", "x.jpg"),
])
def test_hostile_images_rejected(client, label, data, name):
    cid = create_campaign(client)["id"]
    assert_envelope(upload(client, cid, data, name, kind="assets", ctype="image/png"), 422, "unsupported_media")


@pytest.mark.parametrize("fmt", ["GIF", "TIFF", "BMP"])
def test_non_allowlisted_pillow_formats_rejected(client, fmt):
    b = io.BytesIO()
    Image.new("RGB", (64, 64)).save(b, fmt)
    cid = create_campaign(client)["id"]
    assert_envelope(upload(client, cid, b.getvalue(), "x.png", kind="assets", ctype="image/png"), 422,
                    "unsupported_media")


def test_polyglot_image_is_reencoded_and_served_with_fixed_type(client):
    cid = create_campaign(client)["id"]
    r = upload(client, cid, _png(64, 64) + b"<script>alert(1)</script>", "<img src=x onerror=alert(1)>.png",
               kind="assets", ctype="image/png")
    assert r.status_code == 201, r.text
    content = client.get(r.json()["content_url"])
    assert content.status_code == 200
    assert b"<script>" not in content.content
    assert content.headers["content-type"] in ("image/jpeg", "image/png")
    assert content.headers["x-content-type-options"] == "nosniff"
