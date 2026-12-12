"""Round 6 (music-engine-4): vocal presence, repetition fitness / modulated choruses, start snapping,
re-weighting (lyrics do not raise a score), affect estimates. All audio is synthesized."""
from __future__ import annotations

import numpy as np
import pytest
from app.services.music import analysis, get_engine, segments, vocal
from app.services.music import engine as engine_mod
from app.services.music.lyrics import analyze_lyrics
from soundseed_contracts.models import (
    Section,
    Transition,
)

from . import synth_tracks as st
from .conftest import brief, make_settings, write_wav
from .test_diversity import make_ctx

POP_MOD = [("pad", 4, 0), ("verse", 8, 0), ("chorus", 8, 0), ("verse", 8, 0), ("chorus", 8, 0),
           ("bridge", 8, 0), ("chorus", 8, 2), ("pad", 4, 0)]  # last chorus up 2 semitones


def _ov(a0, a1, b0, b1):
    return max(0.0, min(a1, b1) - max(a0, b0))


@pytest.fixture(scope="module")
def vocal_song():
    y, truth = st.render_with_voice(st.VOCAL_SONG, {"verse", "chorus"})
    return y, truth


@pytest.fixture(scope="module")
def vocal_ctx(vocal_song):
    return make_ctx(vocal_song[0])


@pytest.fixture(scope="module")
def mod_ctx():
    return make_ctx(st.render(POP_MOD))


# ---- 1. vocal presence ----------------------------------------------------------------------------
def test_vocal_frame_accuracy_on_synthetic_voice(vocal_song):
    y, truth = vocal_song
    from scipy.ndimage import binary_closing

    act, hop = vocal.frame_activity(y, st.SR)
    t = np.arange(len(act)) * hop
    tr = binary_closing(truth, structure=np.ones(31))[np.clip((t * 100).astype(int), 0, len(truth) - 1)]
    pred = act >= vocal.ACTIVE
    assert np.mean(pred == tr) >= 0.85
    assert np.mean(pred[~tr]) <= 0.12


def test_vocal_vs_instrumental_sections(vocal_ctx):
    truth = st.section_truth(st.VOCAL_SONG)
    hop = vocal_ctx.energy_hop_s
    for style, a, b in truth:
        share = vocal.share_active(vocal_ctx.vocal, hop, a + 1, b - 1)
        if style in ("verse", "chorus"):
            assert share >= 0.6, (style, a, share)
        else:
            assert share <= 0.15, (style, a, share)
    assert vocal_ctx.profile == "vocal"


def test_steady_synth_lead_is_not_voice():
    y, _ = st.render_with_voice(st.VOCAL_SONG, {"verse", "chorus"}, lead="synth")
    act, _ = vocal.frame_activity(y, st.SR)
    assert np.mean(act >= vocal.ACTIVE) <= 0.05


@pytest.mark.parametrize("name", ["VCB", "LOOP"])
def test_instrumental_tracks_choose_instrumental_profile(name):
    ctx = make_ctx(st.render(getattr(st, name)))
    assert ctx.vocal_share < segments.VOCAL_PROFILE_SHARE
    assert ctx.profile == "instrumental"
    comps, _ = segments.components(ctx, 10.0, 25.0)
    assert segments.WEIGHTS["instrumental"]["vocal_presence"] == 0.0 and "vocal_presence" in comps


def test_vocal_presence_component_and_explanation(vocal_ctx):
    verse = segments.make_candidate(vocal_ctx, 10.0, 24.0)  # sung verse
    bridge = segments.make_candidate(vocal_ctx, 74.0, 86.0)  # instrumental bridge
    assert verse.score_components["vocal_presence"] > 0.6 > bridge.score_components["vocal_presence"]
    assert "Singing detected in ~" in verse.explanation and "(estimated)" in verse.explanation
    assert "Little or no singing detected" in bridge.explanation


def test_vocal_entry_bonus():
    hop = 0.1
    curve = np.zeros(600)
    curve[100:] = 1.0  # voice from 10 s on
    ctx = segments.Context(duration=60.0, bpm=0, bpm_confidence=0, beats=np.zeros(0), energy=np.ones(600) * 0.5,
                           energy_hop_s=hop, sections=[], chorus=[], transitions=[], lyrics=None, vocal=curve)
    with_entry, _ = segments.components(ctx, 8.0, 20.0)  # voice enters 2 s in
    late, _ = segments.components(ctx, 5.0, 17.0)  # enters 5 s in: no bonus
    assert with_entry["vocal_presence"] > late["vocal_presence"]


# ---- 2. repetition: fitness, modulated chorus ------------------------------------------------------
def test_modulated_chorus_recall(mod_ctx):
    truth = [(s, a, b) for s, a, b in st.section_truth(POP_MOD) if s == "chorus"]
    for _, a, b in truth:  # every chorus, including the transposed last one, is a chorus candidate
        cov = sum(_ov(a, b, c.start_s, c.end_s) for c in mod_ctx.chorus)
        assert cov >= 0.75 * (b - a), (a, b, [(c.start_s, c.end_s) for c in mod_ctx.chorus])
    last = truth[-1]
    sec = max(mod_ctx.sections, key=lambda s: _ov(last[1], last[2], s.start_s, s.end_s))
    first = max(mod_ctx.sections, key=lambda s: _ov(truth[0][1], truth[0][2], s.start_s, s.end_s))
    assert sec.repetition_group is not None and sec.repetition_group == first.repetition_group


def test_modulated_chorus_needs_path_grouping(monkeypatch):
    """The round-1 cosine grouping alone misses the key-shifted chorus; the path test finds it."""
    y = st.render(POP_MOD)
    last = st.section_truth(POP_MOD)[6]
    res = {}
    for mode in ("cosine", "both"):
        monkeypatch.setattr(analysis, "GROUPING", mode)
        ctx = make_ctx(y)
        res[mode] = sum(_ov(last[1], last[2], c.start_s, c.end_s) for c in ctx.chorus) / (last[2] - last[1])
    assert res["both"] >= 0.75 > res["cosine"], res


def _toy_ctx(sections, energy=None, vocal_curve=None):
    e = np.full(1000, 0.5) if energy is None else energy
    return segments.Context(duration=100.0, bpm=0, bpm_confidence=0, beats=np.zeros(0), energy=e,
                            energy_hop_s=0.1, sections=sections, chorus=[], transitions=[], lyrics=None,
                            vocal=np.zeros(0) if vocal_curve is None else vocal_curve)


def test_fitness_grows_with_copies_and_needs_repeats():
    secs = [Section(start_s=0, end_s=20, label="A", repetition_group=0, mean_energy=0.5),
            Section(start_s=20, end_s=40, label="B", mean_energy=0.5),
            Section(start_s=40, end_s=60, label="A", repetition_group=0, mean_energy=0.5),
            Section(start_s=60, end_s=80, label="A", repetition_group=0, mean_energy=0.5),
            Section(start_s=80, end_s=100, label="C", mean_energy=0.5)]
    ctx = _toy_ctx(secs)
    rep3 = segments.repetition_terms(ctx, 42, 57)
    unique = segments.repetition_terms(ctx, 22, 37)
    assert unique["fitness"] == 0 and unique["recurrence"] == 0
    assert rep3["copies"] == pytest.approx(2.0) and rep3["fitness"] > 0.8 and rep3["recurrence"] > 0.9
    ctx2 = _toy_ctx(secs[:3] + [Section(start_s=60, end_s=80, label="D", mean_energy=0.5), secs[4]])
    assert segments.repetition_terms(ctx2, 42, 57)["fitness"] < rep3["fitness"]  # fewer copies


def test_fitness_match_quality_uses_contours():
    secs = [Section(start_s=0, end_s=20, label="A", repetition_group=0, mean_energy=0.5),
            Section(start_s=40, end_s=60, label="A", repetition_group=0, mean_energy=0.5)]
    same = segments.repetition_terms(_toy_ctx(secs), 2, 17)
    e = np.full(1000, 0.5)
    e[400:600] = np.tile([0.05, 1.0], 100)  # the "copy" has a very different contour
    diff = segments.repetition_terms(_toy_ctx(secs, energy=e), 2, 17)
    assert diff["quality"] < same["quality"] and diff["fitness"] < same["fitness"]


# ---- 3. starts --------------------------------------------------------------------------------------
def test_starts_snap_to_section_change_with_vocal_pickup():
    beats = np.arange(0.0, 60.0, 0.5)
    curve = np.zeros(600)
    curve[195:] = 1.0  # voice enters at 19.5 s, one beat before the section change at 20 s
    ctx = segments.Context(duration=60.0, bpm=120, bpm_confidence=0.9, beats=beats, energy=np.full(600, 0.5),
                           energy_hop_s=0.1, sections=[], chorus=[], lyrics=None, vocal=curve,
                           transitions=[Transition(time_s=20.02, kind="section_change", strength=0.8)])
    starts = segments.snapped_starts(ctx)
    assert 20.0 in starts and 19.5 in starts
    comps, _facts = segments.components(ctx, 20.0, 35.0)
    assert comps["transition_proximity"] == pytest.approx(0.8)


def test_section_changes_sit_on_true_boundaries(vocal_ctx):
    truth = [a for _, a, _ in st.section_truth(st.VOCAL_SONG)[1:]]
    changes = [t.time_s for t in vocal_ctx.transitions if t.kind == "section_change"]
    hits = sum(any(abs(c - t) <= 1.0 for c in changes) for t in truth)
    assert hits >= len(truth) - 2, (changes, truth)


# ---- 4. re-weighting: lyrics --------------------------------------------------------------------------
LYR = "Hold on to the light tonight\nWe run through the city\nHold on to the light tonight\nNever let go\n"


def test_untimed_lyrics_do_not_change_scores(vocal_ctx):
    with_lyr = segments.Context(**{**_fields(vocal_ctx), "lyrics": analyze_lyrics(LYR)})
    no_lyr = segments.Context(**{**_fields(vocal_ctx), "lyrics": None})
    for a, b in [(10, 24), (24, 40), (74, 86), (40, 55)]:
        x, y = segments.make_candidate(with_lyr, a, b), segments.make_candidate(no_lyr, a, b)
        assert x.score == y.score and x.score_components == y.score_components
        assert "lyrical_relevance" not in x.score_components


def _fields(ctx):
    return {k: getattr(ctx, k) for k in ("duration", "bpm", "bpm_confidence", "beats", "energy", "energy_hop_s",
                                         "sections", "chorus", "transitions", "lyrics", "units", "vocal")}


# ---- 5. affect ---------------------------------------------------------------------------------------
def test_arousal_monotone_in_every_input():
    base = {"loud": 0.4, "density": 0.4, "tempo_f": 0.4, "flux": 0.8, "mode_diff": 0.0, "clarity": 0.6}
    a0, _ = analysis.affect(**base)
    for k, hi in (("loud", 0.9), ("density", 0.9), ("tempo_f", 0.9), ("flux", 1.8)):
        assert analysis.affect(**{**base, k: hi})[0] > a0, k
    assert 0.0 <= analysis.affect(0, 0, 0, 0, 0, 0)[0] <= analysis.affect(1, 1, 1, 5, 0, 1)[0] <= 1.0


def test_valence_monotone_in_mode_and_bounded():
    v = [analysis.affect(0.5, 0.5, 0.5, 1.0, d, 0.7)[1] for d in (-0.4, -0.1, 0.0, 0.1, 0.4)]
    assert v == sorted(v) and v[0] < 0 < v[-1] and all(-1 <= x <= 1 for x in v)
    assert analysis.affect(0.5, 0.5, 0.5, 1.0, 0.2, 0.1)[1] == 0.0  # no key clarity → no valence claim


def _chords(midis, seconds=24.0, sr=22050, amp=0.2, rate=None):
    t = np.arange(int(seconds * sr)) / sr
    y = sum(np.sin(2 * np.pi * 440 * 2 ** ((m - 69) / 12) * t) for m in midis)
    if rate:
        y = y * (0.55 + 0.45 * np.sign(np.sin(2 * np.pi * rate * t)))
    return amp * y / len(midis)


def test_affect_end_to_end_major_vs_minor_and_loud_fast(tmp_path):
    e = get_engine(make_settings())

    def run(name, y):
        src = write_wav(tmp_path / f"{name}-in", y)
        out = tmp_path / name
        out.mkdir()
        return e.analyze(e.normalize(src, out).path, brief())

    major = run("maj", _chords([60, 64, 67, 72]))
    minor = run("min", _chords([57, 60, 64, 69]))
    assert major.valence > minor.valence
    quiet = run("quiet", _chords([60, 64, 67], amp=0.05, rate=0.5))
    loud = run("loud", _chords([60, 64, 67], amp=0.8, rate=8.0) + 0.05 * np.random.default_rng(1).standard_normal(24 * 22050))
    assert loud.arousal > quiet.arousal
    for r in (major, minor, quiet, loud):
        assert 0 <= r.arousal <= 1 and -1 <= r.valence <= 1
        assert len(r.vocal_activity) == len(r.energy)


# ---- 7. stored-analysis reproducibility of the new fields ------------------------------------------
def test_demo_new_fields(demo_analysis):
    r, _, _ = demo_analysis
    assert len(r.vocal_activity) == len(r.energy) <= 1200 and all(0 <= v <= 1 for v in r.vocal_activity)
    assert r.arousal is not None and r.valence is not None
    ctx = segments.Context.from_analysis(r)
    assert ctx.profile == "instrumental"  # the demo has no voice
    assert engine_mod.ANALYSIS_VERSION.startswith("soundseed-music/1.3")
