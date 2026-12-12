from __future__ import annotations

import re
import time

import pytest
from app.services.evaluation.dimensions import WEIGHTS
from app.services.evaluation.text import FORBIDDEN_PATTERNS, quote
from soundseed_contracts.engines import EngineError, EvaluationEngine
from soundseed_contracts.models import (
    EVALUATION_DISCLAIMER,
    ContentEvaluation,
    MediaProbe,
)

from .conftest import (
    AUD_SAD,
    SEG_B,
    good_probe,
    make_analysis,
    make_concept,
    make_request,
    strong_concept,
    weak_concept,
)

DIMENSIONS = set(WEIGHTS)


def strings_of(ev: ContentEvaluation) -> list[str]:
    out = [ev.disclaimer, *ev.strengths, *ev.weaknesses, *ev.recommendations]
    for d in ev.dimensions:
        out += [d.label, d.explanation]
    return out


def assert_no_forbidden(texts: list[str]) -> None:
    for t in texts:
        # The contract disclaimer itself says "Not a ... prediction of views, engagement or virality".
        if t == EVALUATION_DISCLAIMER:
            continue
        for pat in FORBIDDEN_PATTERNS:
            assert not pat.search(t), (pat.pattern, t)


def test_protocol_and_capabilities(engine):
    assert isinstance(engine, EvaluationEngine)
    caps = engine.capabilities()
    assert len(caps) == 1
    c = caps[0]
    assert (c.capability.value, c.provider, c.mode.value, c.available, c.paid) == (
        "evaluation", "heuristic", "local", True, False)


def test_weights_sum_to_one():
    assert abs(sum(WEIGHTS.values()) - 1.0) < 1e-9


def test_all_dimensions_present_and_explained(engine):
    s, w = strong_concept(), weak_concept()
    ev = engine.evaluate(make_request(s, [s, w]))
    assert {d.dimension for d in ev.dimensions} == DIMENSIONS
    assert ev.mode == "heuristic" and ev.disclaimer == EVALUATION_DISCLAIMER
    for d in ev.dimensions:
        assert 0 <= d.score <= 100
        assert d.explanation.endswith(".") and len(d.explanation) <= 500
        assert d.method == ("deterministic" if d.dimension == "technical_quality" else "heuristic")
    expected = sum(WEIGHTS[d.dimension] * d.score for d in ev.dimensions)
    assert ev.overall_score == pytest.approx(expected, abs=0.1)
    assert len(ev.strengths) <= 6 and len(ev.weaknesses) <= 6 and len(ev.recommendations) <= 6
    ContentEvaluation.model_validate(ev.model_dump())  # round-trips through the contract


def test_strong_beats_weak_on_overall_and_key_dimensions(engine):
    s, w = strong_concept(), weak_concept()
    es = engine.evaluate(make_request(s, [s, w]))
    ew = engine.evaluate(make_request(w, [s, w]))
    assert es.overall_score > ew.overall_score + 20
    ds = {d.dimension: d.score for d in es.dimensions}
    dw = {d.dimension: d.score for d in ew.dimensions}
    for dim in ("hook_clarity", "audience_relevance", "music_visual_coherence", "text_readability",
                "emotional_consistency", "platform_compatibility"):
        assert ds[dim] > dw[dim], dim
    assert ds["music_visual_coherence"] >= 80  # every cut on a beat at 120 BPM
    assert "5 of 5 cuts" in next(d.explanation for d in es.dimensions if d.dimension == "music_visual_coherence")
    assert es.strengths and ew.weaknesses and ew.recommendations
    # Recommendations are specific: they cite measured numbers.
    joined = " ".join(ew.recommendations)
    assert "characters per second" in joined and re.search(r"\d", joined)


def test_failed_video_scores_zero_technical_and_caps_overall(engine):
    s, w = strong_concept(), weak_concept()
    ev = engine.evaluate(make_request(s, [s, w], use_probe=False))
    tech = next(d for d in ev.dimensions if d.dimension == "technical_quality")
    assert tech.score == 0 and tech.method == "deterministic" and "failed to render" in tech.explanation
    assert ev.overall_score <= 35
    assert any("Re-render" in r for r in ev.recommendations)


def test_technical_quality_is_deterministic_from_probe(engine):
    s, w = strong_concept(), weak_concept()

    def tech(probe: MediaProbe) -> float:
        ev = engine.evaluate(make_request(s, [s, w], probe))
        return next(d.score for d in ev.dimensions if d.dimension == "technical_quality")

    assert tech(good_probe(12.0)) == 100
    assert 90 <= tech(good_probe(12.0, preview=True)) < 100
    silent = MediaProbe(width=1080, height=1920, fps=30, duration_s=12.0, video_codec="h264", audio_codec=None,
                        has_audio=False, size_bytes=1000)
    assert tech(silent) <= 75
    wrong = MediaProbe(width=640, height=480, fps=10, duration_s=4.0, video_codec="mpeg4", audio_codec="mp3",
                       has_audio=True, size_bytes=1000)
    assert tech(wrong) < 40


def test_diversity_dimensions_high_vs_low(engine):
    s = strong_concept()
    twin = strong_concept("3" * 32)  # same format/audience/segment/platform/hook
    distinct = make_concept("4" * 32, title="Night drive alone", fmt="night-drive", aud=AUD_SAD, seg=SEG_B,
                            hook="Two in the morning, nowhere to go", bounds=[0.0, 4.0, 8.0, 12.0],
                            texts=["Two in the morning, nowhere to go", None, None], palette=["#0B1D3A", "#FF8C00"],
                            platform=s.recommended_platform.__class__("YOUTUBE_SHORTS"))

    def dims(c, allc):
        return {d.dimension: d.score for d in engine.evaluate(make_request(c, allc)).dimensions}

    low = dims(s, [s, twin])
    high = dims(s, [s, distinct])
    assert low["creative_originality"] == 0 and low["campaign_diversity"] == 0
    assert high["creative_originality"] >= 90 and high["campaign_diversity"] == 100


def test_lyrics_absent_and_single_concept(engine):
    s = strong_concept()
    ev = engine.evaluate(make_request(s, [s], analysis=make_analysis(lyrics=False)))
    d = {x.dimension: x for x in ev.dimensions}
    assert "only concept" in d["creative_originality"].explanation
    assert d["emotional_consistency"].score > 50


def test_mismatched_inputs_raise_engine_error(engine):
    s, w = strong_concept(), weak_concept()
    req = make_request(s, [s, w])
    bad = req.model_copy(update={"concept": w.model_copy(update={"segment_id": SEG_B})})
    with pytest.raises(EngineError) as exc:
        engine.evaluate(bad)
    assert exc.value.code == "invalid_request"


def test_deterministic_and_fast(engine):
    s, w = strong_concept(), weak_concept()
    req = make_request(w, [s, w])
    first = engine.evaluate(req).model_dump()
    t0 = time.perf_counter()
    for _ in range(20):
        assert engine.evaluate(req).model_dump() == first
    assert (time.perf_counter() - t0) / 20 < 0.05


def test_forbidden_vocabulary_including_hostile_text(engine):
    s, w = strong_concept(), weak_concept()
    hostile = s.model_copy(update={
        "opening_hook": "This will go viral, guaranteed 1M views and 50% reach",
        "title": "Guaranteed viral hit",
    })
    hostile = hostile.model_copy(update={"scenes": [
        sc.model_copy(update={"on_screen_text": "This will go viral, guaranteed 1M views and 50% reach"})
        if sc.index == 0 else sc for sc in hostile.scenes]})
    texts = []
    for c, allc in ((s, [s, w]), (w, [s, w]), (hostile, [hostile, w])):
        texts += strings_of(engine.evaluate(make_request(c, allc)))
        texts += strings_of(engine.evaluate(make_request(c, allc, use_probe=False)))
    assert_no_forbidden(texts)


def test_quote_is_short_and_clean():
    q = quote("a" * 300 + "\u202e evil")
    assert len(q) <= 60 and "\u202e" not in q
    assert quote("line1\nline2\tx") == "line1 line2 x"
    assert quote(None) == "(empty)"
    assert "viral" not in quote("totally viral").lower()
