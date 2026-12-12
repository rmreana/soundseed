"""End-to-end render tests (real FFmpeg, synthesized inputs, no network)."""
from __future__ import annotations

import subprocess
from pathlib import Path

import numpy as np
import pytest
import soundfile as sf
from app.services.video import get_engine
from app.services.video.ffmpeg import Canceled
from PIL import Image
from soundseed_contracts.engines import EngineError, VideoEngine
from soundseed_contracts.enums import AssetSource
from videotest_helpers import FREQS, make_concept, make_request, requires_ffmpeg

pytestmark = requires_ffmpeg


def ffprobe_streams(path: Path) -> str:
    return subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "stream=codec_name,width,height,avg_frame_rate,pix_fmt:format=duration",
         "-of", "compact", str(path)], capture_output=True, text=True, timeout=30, check=True).stdout


def test_get_engine_is_video_engine(engine):
    assert isinstance(engine, VideoEngine)


def test_final_render_4_scenes_15s(engine, song, tmp_path):
    out = tmp_path / "out"
    seen: list[float] = []
    res = engine.render(make_request(song, out, quality="final"), progress=lambda f, m: seen.append(f))
    p = res.probe
    assert (p.width, p.height) == (1080, 1920)
    assert p.video_codec == "h264" and p.audio_codec == "aac" and p.has_audio
    assert abs(p.fps - 30) < 0.01
    assert abs(p.duration_s - 15.0) <= 0.25
    raw = ffprobe_streams(res.video_path)
    assert "pix_fmt=yuv420p" in raw
    # independent ffprobe read of the file agrees
    dur = float(raw.split("format|duration=")[1].split()[0])
    assert abs(dur - 15.0) <= 0.25
    # faststart: moov before mdat
    head = res.video_path.read_bytes()[:200_000]
    assert head.find(b"moov") != -1 and head.find(b"moov") < head.find(b"mdat")
    # thumbnail is a real JPEG of the right size
    with Image.open(res.thumbnail_path) as im:
        assert im.format == "JPEG" and im.size == (1080, 1920)
    # only the two outputs remain, inside output_dir
    assert sorted(x.name for x in out.iterdir()) == sorted([res.video_path.name, res.thumbnail_path.name])
    assert res.video_path.parent == out.resolve()
    assert [u.source for u in res.used_assets] == [AssetSource.LOCAL_PROCEDURAL] * 4
    assert all(u.license == "Generated locally (no third-party rights)" for u in res.used_assets)
    assert seen[0] == 0.0 and seen[-1] == 1.0 and seen == sorted(seen)


def _dominant(x: np.ndarray, sr: int) -> float:
    spec = np.abs(np.fft.rfft(x * np.hanning(len(x))))
    return float(np.fft.rfftfreq(len(x), 1 / sr)[int(np.argmax(spec))])


@pytest.mark.parametrize("start", [12.5, 7.5])
def test_audio_is_exact_excerpt(engine, song, tmp_path, start):
    # 5 s storyboard straddling a block boundary: first half one tone, second half the next.
    concept = make_concept(n_scenes=2, total=5.0)
    res = engine.render(make_request(song, tmp_path / "o", start=start, concept=concept))
    wav = tmp_path / "decoded.wav"
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", str(res.video_path), "-vn", "-ac", "1", "-ar", "44100", str(wav)],
                   check=True, timeout=60)
    data, sr = sf.read(str(wav))
    assert abs(len(data) / sr - 5.0) < 0.1
    boundary = (int(start // 5) + 1) * 5 - start  # seconds into the excerpt where the tone changes
    before = data[int(0.3 * sr): int((boundary - 0.2) * sr)]
    after = data[int((boundary + 0.2) * sr): int(4.4 * sr)]
    expected_before = FREQS[int(start // 5)]
    expected_after = FREQS[int(start // 5) + 1]
    assert abs(_dominant(before, sr) - expected_before) < 6
    assert abs(_dominant(after, sr) - expected_after) < 6
    # short fades: start and end are quiet, the body is not
    assert np.abs(data[:200]).max() < 0.05
    assert np.abs(data[int(sr): int(2 * sr)]).max() > 0.2


HOSTILE = [
    "It's 5:00, [in] %{pts} ; rm -rf / \\ back\\slash",
    "$(touch pwned) `id` \"quoted\" 'single'\nnew line\ttab",
    "Supercalifragilisticexpialidocious_with_no_spaces_at_all_whatsoever_aaaaaaaaaaaa",
    "",
]


def test_hostile_text_renders_and_creates_no_extra_files(engine, song, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    concept = make_concept(texts=HOSTILE)
    out = tmp_path / "out"
    req = make_request(song, out, concept=concept)
    req = req.model_copy(update={"song_title": "Title: [x]; %{n}", "artist_name": "Ar'tist $(id)"})
    res = engine.render(req)
    assert abs(res.probe.duration_s - 15.0) <= 0.25
    assert sorted(x.name for x in out.iterdir()) == sorted([res.video_path.name, res.thumbnail_path.name])
    assert not (tmp_path / "pwned").exists()
    assert sorted(x.name for x in tmp_path.iterdir()) == sorted(["out", "song.wav"])


def test_unicode_text_renders(engine, song, tmp_path):
    concept = make_concept(texts=["Ünïcødé — ça va? Ελληνικά", "日本語のテキスト 한국어", "Кириллица", None])
    res = engine.render(make_request(song, tmp_path / "o", concept=concept))
    assert res.probe.has_audio


def test_cancel_kills_render_and_cleans_up(engine, song, tmp_path):
    out = tmp_path / "out"

    def progress(f: float, msg: str) -> None:
        if f > 0.3:
            raise Canceled()

    with pytest.raises(Canceled):
        engine.render(make_request(song, out, quality="final"), progress=progress)
    assert list(out.iterdir()) == []


def test_storyboard_beyond_audio_is_rejected(engine, tmp_path):
    from videotest_helpers import make_time_coded_wav

    short = make_time_coded_wav(tmp_path / "short.wav", duration_s=12.0)
    with pytest.raises(EngineError) as ei:
        engine.render(make_request(short, tmp_path / "o", start=5.0))
    assert ei.value.code == "invalid_concept"
    assert "/" not in ei.value.message
    assert list((tmp_path / "o").iterdir()) == []


def test_missing_ffmpeg_reports_unavailable(settings):
    eng = get_engine(settings.model_copy(update={"ffmpeg_path": "/nonexistent/ffmpeg"}))
    video = next(c for c in eng.capabilities() if c.capability == "video")
    assert video.available is False and video.reason


def test_relative_output_dir_rejected(engine, song):
    with pytest.raises(EngineError):
        engine.render(make_request(song, Path("relative/out")))
