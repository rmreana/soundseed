"""Diversity-aware excerpt selection (round 3): similarity, MMR, quality floor, configurability."""
from __future__ import annotations

import itertools
import re
import time

import numpy as np
import pytest
from app.services.music import analysis, diversity, get_engine, segments
from pydantic import ValidationError
from soundseed_contracts.engines import EngineSettings
from soundseed_contracts.models import MusicAnalysisResult

from . import synth_tracks as st
from .conftest import REPO, brief, make_settings, write_wav

FORBIDDEN = re.compile(r"\b(viral|virality|views|engagement|guarantee\w*|predict\w*|will perform)\b", re.IGNORECASE)
WEIGHTS = (0.0, 0.2, 0.35, 0.5, 0.7, 1.0)


# ---- helpers ------------------------------------------------------------------------------------
def make_ctx(y: np.ndarray, sr: int = st.SR) -> segments.Context:
    """Same feature path as LocalMusicEngine.analyze (minus file I/O), for fast selection sweeps."""
    import librosa

    if sr != analysis.SR:
        y = librosa.resample(y, orig_sr=sr, target_sr=analysis.SR, res_type="soxr_hq")
    y = np.asarray(y, dtype=np.float32)
    f = analysis.extract(y, len(y) / analysis.SR, lambda *_: None)
    units = diversity.UnitFeatures(f.unit_times, f.unit_groups) if f.unit_groups is not None else None
    return segments.Context(
        duration=f.duration_s, bpm=f.bpm, bpm_confidence=f.bpm_confidence, beats=np.round(f.beats, 3),
        energy=np.round(f.energy, 4), energy_hop_s=round(f.energy_hop_s, 6), sections=f.sections,
        chorus=f.chorus, transitions=f.transitions, lyrics=None, units=units,
        vocal=np.round(np.clip(f.vocal, 0, 1), 3)[: len(f.energy)],
    )


def descs_for(ctx, segs) -> list[diversity.Descriptor]:
    return diversity.build_descriptors(ctx, [(s.start_s, s.end_s) for s in segs])


def pool_descs(ctx, spans):
    """Descriptors standardised over the full candidate pool (as during selection)."""
    scored = segments.candidates(ctx, [])
    allspans = [(a, b) for _, a, b, _ in scored]
    d = diversity.build_descriptors(ctx, allspans + list(spans))
    return d[len(allspans):]


def mean_pair(ctx, segs, key="acoustic") -> float:
    spans = [(s.start_s, s.end_s) for s in segs]
    d = pool_descs(ctx, spans)
    return diversity.mean_pairwise_similarity(d, key)


def overlaps_ok(segs) -> bool:
    for a, b in itertools.combinations(segs, 2):
        ov = max(0.0, min(a.end_s, b.end_s) - max(a.start_s, b.start_s))
        if ov > 0.25 * min(a.end_s - a.start_s, b.end_s - b.start_s) + 1e-6:
            return False
    return True


@pytest.fixture(scope="session")
def vcb_ctx():
    return make_ctx(st.render(st.VCB))


@pytest.fixture(scope="session")
def demo_ctx(demo_module):
    return make_ctx(demo_module.synthesize(), demo_module.SR)


@pytest.fixture(scope="session")
def through_ctx():
    return make_ctx(st.render(st.THROUGH))


@pytest.fixture(scope="session")
def loop_ctx():
    return make_ctx(st.render(st.LOOP))


@pytest.fixture(scope="session")
def strong_ctx():
    return make_ctx(st.render(st.ONE_STRONG))


# ---- similarity ---------------------------------------------------------------------------------
def test_identical_sections_similar_contrasting_not(vcb_ctx):
    # truth: chorus 24-40 / 56-72 / 112-128, verse 40-56, bridge 72-88, drop 96-112 (1 bar = 2 s)
    c1, c2, c3, verse, bridge, drop = pool_descs(
        vcb_ctx, [(24, 38), (56, 70), (112, 126), (40, 54), (72, 86), (96, 110)]
    )
    sim = diversity.similarity
    assert sim(c1, c2) > 0.8 and sim(c1, c3) > 0.8, (sim(c1, c2), sim(c1, c3))
    for other in (verse, bridge, drop):
        assert sim(c1, other) < 0.5, sim(c1, other)
        assert sim(c1, c2) - sim(c1, other) > 0.3
    # acoustic part alone separates them too (choruses far apart in time still count as similar)
    assert diversity.similarity_parts(c1, c2)["acoustic"] > 0.8
    assert diversity.similarity_parts(c1, bridge)["acoustic"] < 0.4


def test_similarity_symmetric_and_bounded(vcb_ctx):
    rng = np.random.default_rng(1)
    starts = rng.uniform(0, 110, 25)
    spans = [(float(a), float(a + rng.uniform(5, 25))) for a in starts]
    d = pool_descs(vcb_ctx, spans)
    for x, y in itertools.combinations(d, 2):
        s1, s2 = diversity.similarity(x, y), diversity.similarity(y, x)
        assert s1 == pytest.approx(s2, abs=1e-12)
        assert 0.0 <= s1 <= 1.0
    for x in d:
        assert diversity.similarity(x, x) == pytest.approx(1.0)


def test_temporal_overlap_and_proximity():
    """Without acoustic/structural information, similarity is the temporal term: IoU / proximity."""
    base = diversity.Descriptor(10.0, 25.0)
    same = diversity.Descriptor(10.0, 25.0)
    assert diversity.similarity(base, same) == pytest.approx(1.0)
    prev = 1.0
    for shift in (2.0, 5.0, 10.0, 15.0, 25.0, 40.0, 80.0):
        s = diversity.similarity(base, diversity.Descriptor(10.0 + shift, 25.0 + shift))
        assert s < prev  # strictly decaying with the distance between centres
        prev = s
    assert prev < 0.01
    far = diversity.similarity(base, diversity.Descriptor(100.0, 115.0))
    assert far == pytest.approx(np.exp(-90.0 / diversity.PROXIMITY_TAU_S))


def test_anchored_cosine_properties():
    u = np.array([1.0, -2.0, 0.5])
    assert diversity.anchored_cosine(u, u) == pytest.approx(1.0)
    assert diversity.anchored_cosine(u, -u) == 0.0
    near_avg = np.full(3, 0.01)
    assert diversity.anchored_cosine(near_avg, -near_avg) > 0.9  # both ≈ track average → similar


# ---- selection on the engine output -------------------------------------------------------------
def _ov(a0, a1, b0, b1):
    return max(0.0, min(a1, b1) - max(a0, b0))


def test_demo_no_longer_returns_both_choruses(demo_analysis):
    """Outcome on the demo: one chorus + verse/outro contrast (both choruses only if nothing else passed)."""
    r, _, _ = demo_analysis
    truth = [(24.0, 40.0), (52.0, 68.0)]
    in_chorus = [
        s for s in r.segments
        if max(_ov(s.start_s, s.end_s, a, b) for a, b in truth) >= 0.5 * (s.end_s - s.start_s)
    ]
    assert len(in_chorus) == 1, [(s.start_s, s.end_s) for s in r.segments]
    assert 3 <= len(r.segments) <= 5 and overlaps_ok(r.segments)
    assert not any("quality floor" in w or "lower-scoring" in w for w in r.warnings)
    best = r.segments[0].score
    assert all(s.score >= 0.6 * best for s in r.segments)


def test_distinctiveness_and_explanation(demo_analysis):
    r, _, _ = demo_analysis
    for s in r.segments:
        d = s.score_components["distinctiveness"]
        assert 0.0 <= d <= 1.0
        assert "Closest other pick" in s.explanation and "similarity" in s.explanation
        assert not FORBIDDEN.search(s.explanation)
        assert len(s.explanation) <= 500
        # score stays the excerpt's own suitability: distinctiveness is not part of it
        comps = {k: v for k, v in s.score_components.items() if k != "distinctiveness"}
        assert s.score == segments.total(comps, segments.Context.from_analysis(r).profile)


def test_vcb_covers_three_groups_and_beats_legacy(vcb_ctx):
    new = segments.propose(vcb_ctx, [])
    legacy = segments.propose_legacy(vcb_ctx, [])
    d = descs_for(vcb_ctx, new)
    labels = {x.dominant_label for x in d}
    assert len(labels) >= 3, labels
    assert overlaps_ok(new) and 3 <= len(new) <= 5
    assert mean_pair(vcb_ctx, new) < mean_pair(vcb_ctx, legacy)
    assert mean_pair(vcb_ctx, new, "similarity") < mean_pair(vcb_ctx, legacy, "similarity")


@pytest.mark.parametrize("name", ["vcb_ctx", "demo_ctx", "through_ctx", "loop_ctx", "strong_ctx"])
def test_hard_constraints_all_weights(request, name):
    ctx = request.getfixturevalue(name)
    for w in WEIGHTS:
        segs = segments.propose(ctx, [], diversity_weight=w)
        assert overlaps_ok(segs)
        assert 3 <= len(segs) <= 5
        assert all(5.0 <= s.end_s - s.start_s <= 30.0 for s in segs)
        assert [s.score for s in segs] == sorted((s.score for s in segs), reverse=True)


# ---- quality floor --------------------------------------------------------------------------------
def test_quality_floor_one_strong_section(strong_ctx):
    for w in (0.35, 0.7, 1.0):
        warnings: list[str] = []
        segs = segments.propose(strong_ctx, warnings, diversity_weight=w, min_relevance_ratio=0.6)
        best = segs[0].score
        below = [s for s in segs if s.score < 0.6 * best]
        above = [s for s in segs if s.score >= 0.6 * best]
        # weak excerpts only appear through the documented fill-up, never chosen for variety
        if below:
            assert any("lower-scoring" in x for x in warnings), warnings
            assert len(above) < 3
            assert all("Below the quality floor" in s.explanation for s in below)
        # the fill-up takes the best remaining candidates (identical for every w)
        ref = segments.propose(strong_ctx, [], diversity_weight=0.0)
        assert [(s.start_s, s.end_s) for s in below] == [(s.start_s, s.end_s) for s in ref if s.score < 0.6 * best]


def test_quality_floor_respected_when_enough_candidates(vcb_ctx):
    for w in WEIGHTS:
        warnings: list[str] = []
        segs = segments.propose(vcb_ctx, warnings, diversity_weight=w, min_relevance_ratio=0.6)
        assert all(s.score >= 0.6 * segs[0].score - 1e-9 for s in segs), (w, [s.score for s in segs])
        assert not any("lower-scoring" in x for x in warnings)


def test_floor_one_disables_variety(vcb_ctx):
    """ratio = 1: only the best-scoring candidates are eligible; the rest is a labelled fill-up."""
    warnings: list[str] = []
    segs = segments.propose(vcb_ctx, warnings, diversity_weight=1.0, min_relevance_ratio=1.0)
    assert segs[0].score == max(c[0] for c in segments.candidates(vcb_ctx, []))
    assert any("lower-scoring" in x for x in warnings)


# ---- configurability ------------------------------------------------------------------------------
def _reference_relevance(ctx) -> list[tuple[float, float]]:
    """Pure relevance ranking: greedy best score, non-overlap, 3 + extras ≥ 85 % of the best."""
    scored = segments.candidates(ctx, [])
    chosen: list[tuple] = []
    for c in scored:
        if len(chosen) >= 5:
            break
        if diversity._fits(c, chosen):
            chosen.append(c)
    best = chosen[0][0]
    kept = chosen[:3] + [c for c in chosen[3:] if c[0] >= 0.85 * best]
    kept.sort(key=lambda c: (-c[0], c[1]))
    return [(round(a, 3), round(b, 3)) for _, a, b, _ in kept]


@pytest.mark.parametrize("name", ["vcb_ctx", "demo_ctx", "through_ctx", "loop_ctx"])
def test_weight_zero_is_relevance_ranking(request, name):
    ctx = request.getfixturevalue(name)
    segs = segments.propose(ctx, [], diversity_weight=0.0, min_relevance_ratio=0.6)
    assert [(s.start_s, s.end_s) for s in segs] == _reference_relevance(ctx)


@pytest.mark.parametrize("name", ["vcb_ctx", "demo_ctx", "through_ctx"])
def test_more_weight_never_more_similar(request, name):
    ctx = request.getfixturevalue(name)
    vals = [mean_pair(ctx, segments.propose(ctx, [], diversity_weight=w)) for w in WEIGHTS]
    for a, b in itertools.pairwise(vals):
        assert b <= a + 0.05, vals  # monotone non-increasing within tolerance


@pytest.mark.parametrize("value", [-0.01, 1.5, float("nan")])
def test_invalid_weights_rejected_by_contract(value):
    with pytest.raises(ValidationError):
        make_settings(segment_diversity_weight=value)
    with pytest.raises(ValidationError):
        make_settings(segment_min_relevance_ratio=value)


def test_engine_uses_settings(demo_canonical):
    lyrics = (REPO / "assets" / "demo" / "demo-lyrics.txt").read_text(encoding="utf-8")
    e0 = get_engine(make_settings(segment_diversity_weight=0.0))
    r0 = e0.analyze(demo_canonical.path, brief(lyrics=lyrics))
    ctx = segments.Context.from_analysis(r0)
    # w = 0: the stored selection is the relevance ranking (scores in descending order, best first)
    ranked = sorted((c for c in segments.candidates(ctx, [])), key=lambda c: -c[0])
    assert r0.segments[0].score == ranked[0][0]
    assert isinstance(EngineSettings.model_fields["segment_diversity_weight"].default, float)


# ---- edge cases, determinism, cost --------------------------------------------------------------
def _canon(tmp_path, y, sr=st.SR):
    src = write_wav(tmp_path / "in", y, sr)
    out = tmp_path / "out"
    out.mkdir()
    return get_engine(make_settings()).normalize(src, out).path


@pytest.mark.parametrize("seconds", [8.0, 12.0, 25.0])
def test_short_tracks(tmp_path, seconds):
    y = st.render(st.SHORT, seconds)
    r = get_engine(make_settings()).analyze(_canon(tmp_path, y), brief())
    MusicAnalysisResult.model_validate(r.model_dump())
    assert 1 <= len(r.segments) <= 5 and overlaps_ok(r.segments)
    for s in r.segments:
        assert 5.0 <= s.end_s - s.start_s <= min(30.0, r.track.duration_s + 1e-6)


def test_silent_track_selection(tmp_path):
    r = get_engine(make_settings()).analyze(_canon(tmp_path, np.zeros(st.SR * 12)), brief())
    assert 1 <= len(r.segments) <= 5 and overlaps_ok(r.segments)
    MusicAnalysisResult.model_validate(r.model_dump())


def test_selection_deterministic(vcb_ctx):
    a = segments.propose(vcb_ctx, [])
    b = segments.propose(vcb_ctx, [])
    strip = lambda xs: [{**x.model_dump(), "id": None} for x in xs]
    assert strip(a) == strip(b)


def test_demo_analysis_under_five_seconds(demo_canonical):
    e = get_engine(make_settings())
    e.analyze(demo_canonical.path, brief())  # warm-up (librosa/numba first-call compilation)
    t0 = time.perf_counter()
    e.analyze(demo_canonical.path, brief())
    assert time.perf_counter() - t0 < 5.0


def test_candidate_pool_bounded():
    assert segments.MAX_CANDIDATES <= 3000
