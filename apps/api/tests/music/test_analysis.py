"""analyze(): acceptance on the synthesized demo song + invariants and degenerate inputs."""
from __future__ import annotations

import itertools
import re

import numpy as np
import pytest
from app.services.music import engine as engine_mod
from app.services.music import get_engine
from soundseed_contracts.engines import EngineError, MusicEngine
from soundseed_contracts.enums import Capability, ProviderMode, SegmentType
from soundseed_contracts.models import MusicAnalysisResult

from .conftest import brief, make_settings, tone, write_wav

CHORUSES = [(24.0, 40.0), (52.0, 68.0)]
FORBIDDEN = re.compile(r"\b(viral|virality|views|engagement|guarantee\w*|predict\w*|will perform)\b", re.IGNORECASE)


def _ov(a0, a1, b0, b1):
    return max(0.0, min(a1, b1) - max(a0, b0))


# ---- acceptance on the demo song ------------------------------------------------------
def test_demo_bpm(demo_analysis, demo_module):
    r, _, _ = demo_analysis
    assert abs(r.bpm - demo_module.BPM) <= 3, r.bpm
    assert r.bpm_confidence > 0.5


def test_demo_segment_count_and_chorus_overlap(demo_analysis):
    r, _, _ = demo_analysis
    assert 3 <= len(r.segments) <= 5
    best = max(
        _ov(s.start_s, s.end_s, c0, c1) / (s.end_s - s.start_s) for s in r.segments for c0, c1 in CHORUSES
    )
    assert best >= 0.6, best
    assert any(s.segment_type == SegmentType.CHORUS for s in r.segments)


def test_demo_detects_repeated_chorus(demo_analysis):
    r, _, _ = demo_analysis
    assert len(r.chorus_candidates) >= 2
    for c0, c1 in CHORUSES:
        assert any(_ov(c.start_s, c.end_s, c0, c1) >= 0.75 * (c1 - c0) for c in r.chorus_candidates)
    groups = {c.repetition_group for c in r.chorus_candidates}
    assert None not in groups


def test_demo_fast_and_valid(demo_analysis):
    r, elapsed, _ = demo_analysis
    assert elapsed < 30
    again = MusicAnalysisResult.model_validate_json(r.model_dump_json())
    assert again == r


def test_progress_is_real_and_monotonic(demo_analysis):
    _, _, events = demo_analysis
    fr = [f for f, _ in events]
    assert fr[0] == 0.0 and fr[-1] == 1.0
    assert all(0.0 <= a <= b <= 1.0 for a, b in itertools.pairwise(fr))
    assert len(events) >= 5


def test_lyrics_analysis_attached(demo_analysis):
    r, _, _ = demo_analysis
    assert r.lyrics is not None and r.lyrics.method == "heuristic" and r.lyrics.source == "manual"
    # Round 6: pasted lyrics without timing no longer add a score component (no double count of the chorus).
    assert all("lyrical_relevance" not in s.score_components for s in r.segments)


# ---- invariants ----------------------------------------------------------------------------
def test_time_series_invariants(demo_analysis):
    r, _, _ = demo_analysis
    dur = r.track.duration_s
    assert r.beats == sorted(r.beats) and all(0 <= b <= dur for b in r.beats)
    assert r.onsets == sorted(r.onsets) and all(0 <= o <= dur for o in r.onsets)
    assert 0 < len(r.energy) <= 1200 and all(0 <= e <= 1 for e in r.energy) and max(r.energy) == pytest.approx(1.0, abs=1e-3)
    assert abs(len(r.energy) * r.energy_hop_s - dur) < 0.05
    assert 0 < len(r.waveform_peaks) <= 2000 and all(0 <= p <= 1 for p in r.waveform_peaks)
    assert r.energy_level in ("low", "medium", "high") and 1 <= len(r.moods) <= 8


def test_sections_cover_track(demo_analysis):
    r, _, _ = demo_analysis
    s = r.sections
    assert s[0].start_s == 0 and s[-1].end_s == pytest.approx(r.track.duration_s, abs=0.01)
    assert all(a.end_s == b.start_s for a, b in itertools.pairwise(s))
    assert all(x.end_s > x.start_s for x in s)
    assert [t.time_s for t in r.transitions] == sorted(t.time_s for t in r.transitions)


def test_segment_rules(demo_analysis):
    r, _, _ = demo_analysis
    segs = r.segments
    beats = np.array(r.beats)
    for s in segs:
        d = s.end_s - s.start_s
        assert 10 - 1e-6 <= d <= 25 + 0.5
        assert 0 <= s.score <= 100
        assert set(s.score_components) >= {"repetition", "energy", "beat_alignment", "transition_proximity"}
        assert all(0 <= v <= 1 for v in s.score_components.values())
        assert np.min(np.abs(beats - s.start_s)) < 0.03, "start must be snapped to a beat"
        assert not FORBIDDEN.search(s.explanation), s.explanation
    for i, a in enumerate(segs):
        for b in segs[i + 1:]:
            ov = _ov(a.start_s, a.end_s, b.start_s, b.end_s)
            assert ov <= 0.25 * min(a.end_s - a.start_s, b.end_s - b.start_s) + 1e-6
    assert [s.score for s in segs] == sorted((s.score for s in segs), reverse=True)


def test_determinism(demo_canonical, demo_analysis):
    r1, _, _ = demo_analysis
    lyr = r1.lyrics  # same brief inputs
    from .conftest import REPO

    text = (REPO / "assets" / "demo" / "demo-lyrics.txt").read_text(encoding="utf-8")
    r2 = get_engine(make_settings()).analyze(demo_canonical.path, brief(lyrics=text))
    strip = lambda r: {**r.model_dump(), "segments": [{**s.model_dump(), "id": None} for s in r.segments]}
    assert strip(r1) == strip(r2)
    assert r2.lyrics == lyr


def test_engine_protocol_and_capabilities():
    e = get_engine(make_settings())
    assert isinstance(e, MusicEngine)
    caps = e.capabilities()
    tr = [c for c in caps if c.capability == Capability.TRANSCRIPTION]
    assert tr and tr[0].mode == ProviderMode.DISABLED and tr[0].available is False and tr[0].paid is False


# ---- degenerate inputs ---------------------------------------------------------------------
def _canon(tmp_path, y, sr=22050):
    src = write_wav(tmp_path / "in", y, sr)
    out = tmp_path / "out"
    out.mkdir()
    return get_engine(make_settings()).normalize(src, out).path


def test_silent_track(tmp_path):
    r = get_engine(make_settings()).analyze(_canon(tmp_path, np.zeros(22050 * 12)), brief())
    assert r.warnings and any("silent" in w for w in r.warnings)
    assert r.bpm == 0 and r.beats == [] and 1 <= len(r.segments) <= 5
    assert r.energy_level == "low" and all(e == 0 for e in r.energy)


def test_short_track(tmp_path):
    rng = np.random.default_rng(0)
    y = tone(8.0, 220) * (1 + 0.5 * np.sin(np.arange(8 * 22050) / 22050 * 2 * np.pi * 2)) + 0.01 * rng.standard_normal(8 * 22050)
    r = get_engine(make_settings()).analyze(_canon(tmp_path, y), brief())
    assert len(r.segments) >= 1
    for s in r.segments:
        assert 5 <= s.end_s - s.start_s <= r.track.duration_s + 1e-6
    assert any("short" in w.lower() for w in r.warnings)


def test_noise_track(tmp_path):
    y = 0.2 * np.random.default_rng(3).standard_normal(22050 * 30)
    r = get_engine(make_settings()).analyze(_canon(tmp_path, y), brief())
    MusicAnalysisResult.model_validate(r.model_dump())
    assert 1 <= len(r.segments) <= 5


def test_long_track(tmp_path, demo_module):
    y = np.tile(demo_module.synthesize(), 5)  # ~380 s
    r = get_engine(make_settings()).analyze(_canon(tmp_path, y), brief())
    assert r.track.duration_s > 370
    assert len(r.energy) <= 1200 and len(r.waveform_peaks) <= 2000 and len(r.beats) <= 5000
    assert 3 <= len(r.segments) <= 5
    assert abs(r.bpm - 120) <= 3


def test_analyze_rejects_over_limit_before_decoding(demo_canonical, monkeypatch):
    def boom(*a, **k):
        raise AssertionError("audio must not be decoded")

    monkeypatch.setattr(engine_mod.sf, "read", boom)
    with pytest.raises(EngineError) as ei:
        get_engine(make_settings(max_audio_duration_s=30)).analyze(demo_canonical.path, brief())
    assert ei.value.code == "audio_too_long"


def test_analyze_reads_only_canonical_wav(tmp_path):
    """Raw uploads (e.g. mp3) are never decoded by analyze(): only the canonical WAV (F-017)."""
    from .conftest import ffmpeg_encode

    wav = write_wav(tmp_path / "seed.wav", tone(8.0))
    mp3 = tmp_path / "raw.mp3"
    ffmpeg_encode(["-i", str(wav), "-c:a", "libmp3lame", str(mp3)])
    with pytest.raises(EngineError) as ei:
        get_engine(make_settings()).analyze(mp3, brief())
    assert ei.value.code == "unsupported_media"
    assert str(tmp_path) not in ei.value.message
