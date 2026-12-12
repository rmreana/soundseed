"""normalize(): content validation, canonical transcoding, hostile inputs (Gate A F-001/F-017/F-019)."""
from __future__ import annotations

import time
from pathlib import Path

import numpy as np
import pytest
import soundfile as sf
from app.services.music import get_engine, media
from soundseed_contracts.engines import EngineError

from .conftest import ffmpeg_encode, make_settings, tone, write_wav


def _assert_no_path_leak(exc: EngineError, *paths: Path) -> None:
    for text in (exc.message, exc.detail or "", str(exc)):
        for p in paths:
            assert str(p) not in text
        assert "/Users/" not in text and "/tmp" not in text and "/private/" not in text


def _assert_canonical(nt, dst: Path) -> None:
    assert nt.path.parent == dst.resolve()
    assert nt.path.name.startswith("track-") and nt.path.suffix == ".wav"
    info = sf.info(str(nt.path))
    assert (info.samplerate, info.channels, info.subtype, info.format) == (44100, 2, "PCM_16", "WAV")
    assert nt.info.sample_rate == 44100 and nt.info.channels == 2 and nt.info.codec == "pcm_s16le"
    assert nt.info.container == "wav"


@pytest.fixture
def src_dir(tmp_path) -> Path:
    d = tmp_path / "upload"
    d.mkdir()
    return d


@pytest.fixture
def dst(tmp_path) -> Path:
    d = tmp_path / "out"
    d.mkdir()
    return d


def test_wav_happy_path(src_dir, dst):
    src = write_wav(src_dir / "a1b2c3", tone(6.0))  # extension-less random-style name
    nt = get_engine(make_settings()).normalize(src, dst)
    _assert_canonical(nt, dst)
    assert nt.source_info.container == "wav" and nt.source_info.codec.startswith("pcm_")
    assert nt.source_info.sample_rate == 22050 and nt.source_info.channels == 1
    assert abs(nt.info.duration_s - 6.0) < 0.05


def test_mp3_happy_path(src_dir, dst):
    wav = write_wav(src_dir / "seed.wav", tone(7.0))
    mp3 = src_dir / "upload-mp3"
    ffmpeg_encode(["-i", str(wav), "-c:a", "libmp3lame", "-b:a", "128k", "-f", "mp3", str(mp3)])
    nt = get_engine(make_settings()).normalize(mp3, dst)
    _assert_canonical(nt, dst)
    assert nt.source_info.container == "mp3" and nt.source_info.codec == "mp3"
    assert abs(nt.info.duration_s - 7.0) < 0.2


def test_m4a_happy_path(src_dir, dst):
    wav = write_wav(src_dir / "seed.wav", tone(7.0))
    m4a = src_dir / "upload-m4a"
    ffmpeg_encode(["-i", str(wav), "-c:a", "aac", "-b:a", "128k", "-f", "ipod", str(m4a)])
    nt = get_engine(make_settings()).normalize(m4a, dst)
    _assert_canonical(nt, dst)
    assert nt.source_info.container == "m4a" and nt.source_info.codec == "aac"


def test_mp3_with_cover_art_is_accepted(src_dir, dst):
    from PIL import Image

    wav = write_wav(src_dir / "seed.wav", tone(6.0))
    img = src_dir / "cover.png"
    Image.new("RGB", (32, 32), (200, 30, 30)).save(img)
    mp3 = src_dir / "upload"
    ffmpeg_encode(["-i", str(wav), "-i", str(img), "-map", "0:a", "-map", "1:v", "-c:a", "libmp3lame",
                   "-c:v", "png", "-disposition:v", "attached_pic", "-id3v2_version", "3", "-f", "mp3", str(mp3)])
    nt = get_engine(make_settings()).normalize(mp3, dst)
    _assert_canonical(nt, dst)


def _reject(src: Path, dst: Path, code: str, settings=None) -> EngineError:
    with pytest.raises(EngineError) as ei:
        get_engine(settings or make_settings()).normalize(src, dst)
    assert ei.value.code == code, (ei.value.code, ei.value.detail)
    assert list(dst.iterdir()) == [], "no partial output may remain"
    _assert_no_path_leak(ei.value, src, dst)
    return ei.value


def test_text_renamed_to_mp3_rejected(src_dir, dst):
    src = src_dir / "song.mp3"
    src.write_text("This is definitely not an MP3 file.\n" * 50)
    _reject(src, dst, "unsupported_media")


def test_random_bytes_with_id3_prefix_rejected(src_dir, dst):
    src = src_dir / "song.mp3"
    rng = np.random.default_rng(1)
    src.write_bytes(b"ID3" + bytes(rng.integers(0, 256, 4000, dtype=np.uint8)))
    _reject(src, dst, "unsupported_media")


def test_truncated_wav_rejected(src_dir, dst):
    full = write_wav(src_dir / "full.wav", tone(10.0))
    cut = src_dir / "cut.wav"
    cut.write_bytes(full.read_bytes()[: 44 + 2000])  # header claims 10 s, ~0.05 s present
    _reject(cut, dst, "unsupported_media")


def test_truncated_mp3_rejected(src_dir, dst):
    wav = write_wav(src_dir / "seed.wav", tone(10.0))
    mp3 = src_dir / "full.mp3"
    ffmpeg_encode(["-i", str(wav), "-c:a", "libmp3lame", "-b:a", "128k", str(mp3)])
    cut = src_dir / "cut.mp3"
    cut.write_bytes(mp3.read_bytes()[:3000])
    _reject(cut, dst, "unsupported_media")


def test_video_only_file_rejected(src_dir, dst):
    mp4 = src_dir / "clip.mp3"  # misleading name on purpose
    ffmpeg_encode(["-f", "lavfi", "-i", "testsrc=size=64x64:rate=10:duration=6",
                   "-c:v", "libx264", "-pix_fmt", "yuv420p", "-f", "mp4", str(mp4)])
    err = _reject(mp4, dst, "unsupported_media")
    assert "audio" in err.message.lower()


def test_video_with_audio_rejected(src_dir, dst):
    mp4 = src_dir / "clip"
    ffmpeg_encode(["-f", "lavfi", "-i", "testsrc=size=64x64:rate=10:duration=6",
                   "-f", "lavfi", "-i", "sine=frequency=440:duration=6",
                   "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest", "-f", "mp4", str(mp4)])
    _reject(mp4, dst, "unsupported_media")


def test_over_duration_rejected(src_dir, dst):
    src = write_wav(src_dir / "long", tone(12.0))
    err = _reject(src, dst, "audio_too_long", settings=make_settings(max_audio_duration_s=10))
    assert "10" in err.message


def test_too_short_rejected(src_dir, dst):
    _reject(write_wav(src_dir / "short", tone(3.0)), dst, "unsupported_media")


def test_unsupported_codec_rejected(src_dir, dst):
    """FLAC-in-WAV-name and Ogg are real audio but not on the accepted list."""
    wav = write_wav(src_dir / "seed.wav", tone(6.0))
    flac = src_dir / "song.wav"
    ffmpeg_encode(["-i", str(wav), "-c:a", "flac", "-f", "flac", str(flac)])
    _reject(flac, dst, "unsupported_media")


def test_upload_byte_limit(src_dir, dst):
    src = write_wav(src_dir / "big", tone(6.0))
    _reject(src, dst, "unsupported_media", settings=make_settings(max_upload_bytes=1000))


# ---- F-001: script-like demuxers must never be used on an upload ---------------------------
def _ffconcat_upload(src_dir: Path) -> tuple[Path, Path]:
    secret_dir = src_dir / "other-campaign"
    secret_dir.mkdir()
    write_wav(secret_dir / "track.wav", tone(8.0, freq=330.0))
    up = src_dir / "song.mp3"
    up.write_text("ffconcat version 1.0\nfile other-campaign/track.wav\n")
    return up, secret_dir / "track.wav"


def test_ffconcat_renamed_mp3_rejected(src_dir, dst):
    up, _ = _ffconcat_upload(src_dir)
    _reject(up, dst, "unsupported_media")


def test_ffconcat_rejected_even_without_magic_precheck(src_dir, dst, monkeypatch):
    """The FFmpeg format whitelist alone must stop the concat demuxer (defence in depth)."""
    monkeypatch.setattr(media, "_has_audio_magic", lambda p: True)
    up, _ = _ffconcat_upload(src_dir)
    _reject(up, dst, "unsupported_media")
    with pytest.raises(EngineError):
        media.probe_audio(up, make_settings())


def test_hls_playlist_rejected_even_without_magic_precheck(src_dir, dst, monkeypatch):
    monkeypatch.setattr(media, "_has_audio_magic", lambda p: True)
    seg = src_dir / "seg0.ts"
    ffmpeg_encode(["-f", "lavfi", "-i", "sine=frequency=440:duration=6", "-c:a", "aac", "-f", "mpegts", str(seg)])
    for name in ("list.m3u8", "song.mp3", "upload"):
        up = src_dir / name
        up.write_text("#EXTM3U\n#EXT-X-TARGETDURATION:6\n#EXTINF:6.0,\nseg0.ts\n#EXT-X-ENDLIST\n")
        _reject(up, dst, "unsupported_media")


def test_commands_use_whitelists(monkeypatch, src_dir, dst):
    seen: list[list[str]] = []
    real = media.run_tool

    def spy(cmd, timeout_s, max_stdout=media.MAX_PROBE_OUTPUT):
        seen.append(list(cmd))
        return real(cmd, timeout_s, max_stdout)

    monkeypatch.setattr(media, "run_tool", spy)
    get_engine(make_settings()).normalize(write_wav(src_dir / "x", tone(6.0)), dst)
    assert len(seen) == 3  # probe upload, transcode, probe output
    for cmd in seen:
        assert cmd[cmd.index("-protocol_whitelist") + 1] == "file"
        assert "-format_whitelist" in cmd and cmd.index("-format_whitelist") < len(cmd) - 1
        assert cmd[cmd.index("-v") + 1] == "error" and "-hide_banner" in cmd
        assert any(a.startswith("file:/") for a in cmd)
    assert "-nostdin" in seen[1] and "-nostdin" not in seen[0]
    assert seen[0][seen[0].index("-format_whitelist") + 1] == media.UPLOAD_FORMATS
    assert seen[2][seen[2].index("-format_whitelist") + 1] == "wav"


# ---- subprocess hygiene (F-019) ----------------------------------------------------------
def test_run_tool_kills_on_timeout():
    t0 = time.perf_counter()
    with pytest.raises(media._ToolTimeout):
        media.run_tool(["sleep", "20"], timeout_s=0.5)
    assert time.perf_counter() - t0 < 5


def test_run_tool_resolves_absolute_and_reports_missing():
    assert media.resolve_tool("ffprobe").startswith("/")
    with pytest.raises(EngineError) as ei:
        media.run_tool(["definitely-not-a-real-tool-xyz"], timeout_s=1)
    assert ei.value.code == "media_tools_unavailable"


def test_missing_source_file(dst, tmp_path):
    with pytest.raises(EngineError) as ei:
        get_engine(make_settings()).normalize(tmp_path / "nope", dst)
    assert ei.value.code == "unsupported_media"
    _assert_no_path_leak(ei.value, tmp_path)
