"""Q-101: raising ``segment_diversity_weight`` must never make the selection more redundant.

Two checks over a weight sweep on the real demo asset and the synthesized harness tracks:

* the engine's own set redundancy (mean pairwise ``diversity.similarity`` over the selection, on the
  descriptors selection uses) is non-increasing EXACTLY — this holds by construction of
  ``diversity.select_mmr`` (argmax of a function linear in w over a weight-independent family);
* an independent measure written here (z-scored MFCC means + mean chroma, cosine) is non-increasing
  within 0.02, so the guarantee is not an artefact of the engine's similarity definition.
"""
from __future__ import annotations

import itertools

import librosa
import numpy as np
import pytest
import soundfile as sf
from app.services.music import diversity, segments

from . import synth_tracks as st
from .conftest import REPO
from .test_diversity import make_ctx

BRIEF_SWEEP = (0.0, 0.1, 0.2, 0.35, 0.5, 0.7, 1.0)
FINE_SWEEP = tuple(sorted(set(diversity.WEIGHT_GRID) | {0.01, 0.12, 0.33, 0.37, 0.61, 0.99}))
TRACKS = ("demo_asset", "vcb", "through", "loop")


@pytest.fixture(scope="module")
def audio() -> dict[str, tuple[np.ndarray, int]]:
    y, sr = sf.read(str(REPO / "assets" / "demo" / "soundseed-demo-track.wav"), dtype="float32", always_2d=True)
    return {
        "demo_asset": (y.mean(axis=1), sr),
        "vcb": (st.render(st.VCB), st.SR),
        "through": (st.render(st.THROUGH), st.SR),
        "loop": (st.render(st.LOOP), st.SR),
    }


@pytest.fixture(scope="module")
def ctxs(audio) -> dict[str, segments.Context]:
    return {k: make_ctx(y, sr) for k, (y, sr) in audio.items()}


def engine_redundancy(ctx: segments.Context, segs) -> float:
    scored = segments.candidates(ctx, [])
    descs = diversity.build_descriptors(ctx, [(a, b) for _, a, b, _ in scored])
    index = {(round(a, 3), round(b, 3)): i for i, (_, a, b, _) in enumerate(scored)}
    picks = [index[(round(s.start_s, 3), round(s.end_s, 3))] for s in segs]
    return diversity.set_redundancy(picks, diversity._SimCache(descs))


def independent_similarity(y: np.ndarray, sr: int, spans: list[tuple[float, float]]) -> float:
    hop = 512
    mf = librosa.feature.mfcc(y=y, sr=sr, n_mfcc=20, hop_length=hop)[1:]
    mf = (mf - mf.mean(axis=1, keepdims=True)) / (mf.std(axis=1, keepdims=True) + 1e-9)
    ch = librosa.feature.chroma_stft(y=y, sr=sr, hop_length=hop)
    f = sr / hop

    def desc(a: float, b: float):
        i0 = int(a * f)
        i1 = max(i0 + 1, int(b * f))
        return mf[:, i0:i1].mean(axis=1), ch[:, i0:i1].mean(axis=1)

    def cos(u, v):
        nu, nv = np.linalg.norm(u), np.linalg.norm(v)
        return 1.0 if nu < 1e-9 or nv < 1e-9 else float(u @ v / (nu * nv))

    vals = []
    for p, q in itertools.combinations(spans, 2):
        (m1, c1), (m2, c2) = desc(*p), desc(*q)
        vals.append(0.5 * (cos(m1, m2) + 1) / 2 + 0.5 * cos(c1, c2))
    return float(np.mean(vals)) if vals else 0.0


@pytest.mark.parametrize("name", TRACKS)
def test_engine_redundancy_exactly_monotone(ctxs, name):
    ctx = ctxs[name]
    vals = [engine_redundancy(ctx, segments.propose(ctx, [], diversity_weight=w)) for w in FINE_SWEEP]
    for (w1, a), (w2, b) in itertools.pairwise(zip(FINE_SWEEP, vals)):
        assert b <= a + 1e-9, (name, w1, w2, vals)


@pytest.mark.parametrize("name", TRACKS)
def test_independent_similarity_monotone(audio, ctxs, name):
    """Full selections are compared when two consecutive weights return the same number of excerpts.
    When the count changes (w > 0 drops optional 4th/5th near-duplicates — e.g. on a contrast-free loop,
    unchanged since round 3), a mean over 5 copies vs over 3 copies is not a diversity comparison, so the
    three mandatory picks (best scores) are compared instead."""
    y, sr = audio[name]
    ctx = ctxs[name]
    sels = [[(s.start_s, s.end_s) for s in segments.propose(ctx, [], diversity_weight=w)] for w in BRIEF_SWEEP]
    for w, (lo, hi) in zip(BRIEF_SWEEP[1:], itertools.pairwise(sels)):
        if len(lo) != len(hi):
            lo, hi = lo[:3], hi[:3]  # selections are sorted best score first
        a, b = independent_similarity(y, sr, lo), independent_similarity(y, sr, hi)
        assert b <= a + 0.02, (name, w, a, b, lo, hi)


def test_demo_low_weight_does_not_pick_straddling_chorus_pair(ctxs):
    """The exact Q-101 symptom: w = 0.2 must not be more redundant than w = 0 on the demo."""
    ctx = ctxs["demo_asset"]
    r0 = engine_redundancy(ctx, segments.propose(ctx, [], diversity_weight=0.0))
    r2 = engine_redundancy(ctx, segments.propose(ctx, [], diversity_weight=0.2))
    assert r2 <= r0 + 1e-9


def test_structure_is_a_lower_bound_of_content(ctxs):
    """A span straddling verse + chorus shares chorus material with a chorus even if its blended mean
    vector does not look like one: content similarity is never below the structural overlap."""
    ctx = ctxs["demo_asset"]
    scored = segments.candidates(ctx, [])
    descs = diversity.build_descriptors(ctx, [(a, b) for _, a, b, _ in scored])
    for x, y in itertools.combinations(descs[:60], 2):
        p = diversity.similarity_parts(x, y)
        assert p["content"] >= p["structure"] - 1e-12
        assert p["similarity"] >= p["content"] - 1e-12


def test_weight_zero_ignores_family(ctxs):
    """w = 0 is the plain greedy relevance ranking (the family is only used for w > 0)."""
    ctx = ctxs["vcb"]
    scored = segments.candidates(ctx, [])
    descs = diversity.build_descriptors(ctx, [(a, b) for _, a, b, _ in scored])
    sel = diversity.select_mmr(scored, descs, 0.0, 0.6, [])
    assert sel.picks[0] == 0
    assert sel.picks == sorted(sel.picks, key=lambda i: (-scored[i][0], scored[i][1]))
