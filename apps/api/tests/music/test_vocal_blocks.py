"""Round 9 (music-engine-6, F-042): blocked vocal-activity estimation — bounded block sizes, equivalence with
the single pass, cancellation between blocks, explicit behaviour after MAX_SECONDS. Synthetic audio only."""
from __future__ import annotations

import itertools
import math

import numpy as np
import pytest
from app.services.music import analysis, vocal
from scipy.signal import resample_poly

from . import synth_tracks as st

MAX_WINDOW = int((vocal.BLOCK_S + 2 * vocal.CONTEXT_S) * vocal.SR_V) + vocal.LONG_HOP


class Cancelled(Exception):
    pass


def _fake_features(calls: list[int]):
    """Stand-in for the expensive per-block chain: records the window length, returns a steady 'voice'
    (vibrato-like micro-variation, full voicing, voice = whole mix) on the block's pYIN frames."""
    def fake(y2: np.ndarray):
        calls.append(len(y2))
        n = 1 + len(y2) // vocal.PYIN_HOP
        f0 = 220.0 * 2 ** (10.0 * np.sin(np.arange(n)) / 1200.0)
        ones = np.ones(n)
        return f0, ones, ones, ones
    return fake


@pytest.fixture(scope="module")
def song():
    y, _ = st.render_with_voice(st.VOCAL_SONG, {"verse", "chorus"})
    return y[: 50 * st.SR].astype(np.float32)  # pad + verse + start of the chorus


# ---- block plan ------------------------------------------------------------------------------------------
@pytest.mark.parametrize("seconds", [5, 64, 65, 180, 600, 1200, 3600])
def test_block_plan_tiles_and_is_bounded(seconds):
    n = seconds * vocal.SR_V
    plan = vocal.blocks(n)
    assert plan[0][1] == 0 and plan[-1][2] == n and plan[-1][3] == n
    for (_, _, c1, _), (_, c0, _, _) in itertools.pairwise(plan):
        assert c1 == c0  # cores tile the signal without gaps or overlap
    for e0, c0, c1, e1 in plan:
        assert 0 <= e0 <= c0 < c1 <= e1 <= n
        assert e1 - e0 <= MAX_WINDOW  # memory bound: independent of the track length
        assert e0 % vocal.LONG_HOP == 0 and c0 % vocal.LONG_HOP == 0  # on the global frame grid
        if c0 > 0:
            assert c0 - e0 == round(vocal.CONTEXT_S * vocal.SR_V / vocal.LONG_HOP) * vocal.LONG_HOP


def test_pyin_only_sees_bounded_windows(monkeypatch, song):
    """The real chain on a track longer than one block: every pyin call gets at most one block window."""
    real = vocal.librosa.pyin
    sizes: list[int] = []

    def spy(y, **kw):
        sizes.append(len(y))
        return real(y, **kw)

    monkeypatch.setattr(vocal.librosa, "pyin", spy)
    act, _ = vocal.frame_activity(song, st.SR, block_s=15.0)
    assert len(sizes) == len(vocal.blocks(int(np.ceil(len(song) * vocal.SR_V / st.SR)), 15.0)) >= 3
    assert max(sizes) <= int((15.0 + 2 * vocal.CONTEXT_S) * vocal.SR_V) + vocal.LONG_HOP
    assert len(act) == 1 + int(np.ceil(len(song) * vocal.SR_V / st.SR)) // vocal.PYIN_HOP


def test_long_track_windows_are_bounded(monkeypatch):
    calls: list[int] = []
    monkeypatch.setattr(vocal, "_block_features", _fake_features(calls))
    y = (0.1 * np.sin(np.arange(400 * vocal.SR_V) * 0.05)).astype(np.float32)
    act, _ = vocal.frame_activity(y, vocal.SR_V)
    assert len(calls) == len(vocal.blocks(len(y))) >= 6
    assert max(calls) <= MAX_WINDOW
    assert len(act) == 1 + len(y) // vocal.PYIN_HOP


# ---- equivalence -------------------------------------------------------------------------------------------
@pytest.mark.parametrize("sr", [st.SR, 16000])
def test_blocked_matches_single_pass(song, sr):
    y = song if sr == st.SR else resample_poly(song, 320, 441).astype(np.float32)
    ref, hop_ref = vocal.frame_activity(y, sr, block_s=math.inf)
    got, hop = vocal.frame_activity(y, sr, block_s=12.0)  # 4+ blocks over 50 s, default context
    assert hop == hop_ref and len(got) == len(ref)
    # production rate (22.05 kHz, integer ratio to SR_V): measured ≤ 2e-7; 16 kHz: measured ≤ 0.008
    assert float(np.max(np.abs(got - ref))) <= (1e-4 if sr == st.SR else 0.02)
    assert np.array_equal(got >= vocal.ACTIVE, ref >= vocal.ACTIVE)
    assert np.mean(ref >= vocal.ACTIVE) > 0.2  # the comparison covers real voice detections


def test_short_track_is_one_pass(monkeypatch):
    calls: list[int] = []
    monkeypatch.setattr(vocal, "_block_features", _fake_features(calls))
    vocal.frame_activity((0.1 * np.sin(np.arange(30 * st.SR) * 0.05)).astype(np.float32), st.SR)
    assert len(calls) == 1


# ---- cancellation -------------------------------------------------------------------------------------------
def test_progress_exception_stops_between_blocks(monkeypatch):
    calls: list[int] = []
    monkeypatch.setattr(vocal, "_block_features", _fake_features(calls))
    seen: list[float] = []

    def progress(f: float) -> None:
        seen.append(f)
        if len(seen) == 3:
            raise Cancelled()

    y = (0.1 * np.sin(np.arange(600 * vocal.SR_V) * 0.05)).astype(np.float32)
    with pytest.raises(Cancelled):
        vocal.frame_activity(y, vocal.SR_V, progress)
    assert len(calls) == 2  # stopped before the third of ten blocks
    assert seen == sorted(seen) and seen[0] == 0.0


def test_job_callback_is_called_during_vocal_estimation(monkeypatch):
    """analysis.extract forwards the job's ProgressCallback into the blocks (0.65 → 0.70), so the worker's
    cancel/timeout/shutdown check raises inside vocal estimation and nothing after it runs."""
    calls: list[int] = []
    monkeypatch.setattr(vocal, "_block_features", _fake_features(calls))
    real_blocks = vocal.blocks
    monkeypatch.setattr(vocal, "blocks", lambda n, block_s, context_s: real_blocks(n, 6.0, context_s))
    y = st.render(st.SHORT, 25.0).astype(np.float32)
    seen: list[float] = []

    def progress(f: float, msg: str) -> None:
        seen.append(f)
        if msg == "Estimating vocal activity" and f > 0.65:
            raise Cancelled()

    with pytest.raises(Cancelled):
        analysis.extract(y, len(y) / st.SR, progress)
    assert len(calls) == 1  # first block ran, the check before the second one raised
    assert 0.65 < seen[-1] <= 0.70


# ---- beyond MAX_SECONDS --------------------------------------------------------------------------------------
def test_to_grid_tail_after_coverage_is_zero():
    act = np.ones(int(10.0 / 0.0232))  # 10 s of full activity
    grid = vocal.to_grid(act, 0.0232, 40, 0.5)  # a 20 s grid
    assert np.all(grid[:20] > 0.99)
    assert np.all(grid[20:] == 0.0)  # not the last estimated value repeated


def test_audio_after_max_seconds_is_not_estimated(monkeypatch):
    calls: list[int] = []
    monkeypatch.setattr(vocal, "_block_features", _fake_features(calls))
    monkeypatch.setattr(vocal, "MAX_SECONDS", 120.0)
    y = (0.1 * np.sin(np.arange(200 * vocal.SR_V) * 0.05)).astype(np.float32)
    r = vocal.estimate(y, vocal.SR_V, n_out=400, out_hop_s=0.5)  # 200 s grid
    assert sum(calls) <= 120 * vocal.SR_V + 2 * len(calls) * int(vocal.CONTEXT_S * vocal.SR_V)
    assert r.covered_s == 120.0
    assert np.all(r.activity[:239] >= vocal.ACTIVE)  # the fake voice is found where it was analysed
    assert np.all(r.activity[241:] == 0.0)  # tail (bins after the last frame at 120.0 s): "no voice detected"
    assert r.share == pytest.approx(np.mean(r.activity >= vocal.ACTIVE))  # whole-grid share, as segments.py


def test_extract_warns_when_vocal_estimate_is_truncated(monkeypatch):
    monkeypatch.setattr(vocal, "MAX_SECONDS", 15.0)
    y = st.render(st.SHORT, 25.0).astype(np.float32)
    f = analysis.extract(y, len(y) / st.SR, lambda *_: None)
    assert any("Vocal activity was estimated for the first" in w for w in f.warnings)
    hop = f.energy_hop_s
    assert np.all(f.vocal[int(np.ceil(15.0 / hop)) + 1:] == 0.0)
