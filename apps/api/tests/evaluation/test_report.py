from __future__ import annotations

from soundseed_contracts.enums import Platform
from soundseed_contracts.models import (
    EVALUATION_DISCLAIMER,
    CampaignReport,
    ProviderUsageRecord,
)

from .conftest import (
    AUD_SAD,
    SEG_B,
    make_concept,
    make_request,
    strong_concept,
    weak_concept,
)
from .test_evaluate import assert_no_forbidden


def _distinct(cid: str, title: str = "Night drive alone", hook: str = "Two in the morning, nowhere to go"):
    return make_concept(cid, title=title, fmt="night-drive", aud=AUD_SAD, seg=SEG_B, hook=hook,
                        bounds=[0.0, 4.0, 8.0, 12.0], texts=[hook, None, None], palette=["#0B1D3A", "#FF8C00"],
                        platform=Platform.YOUTUBE_SHORTS)


def _report(engine, concepts, rendered, failed=(), usage=()):
    evals = {c.id: engine.evaluate(make_request(c, concepts)) for c in concepts if c.id in rendered}
    return evals, engine.build_report(concepts, evals, list(rendered), list(failed), 12.34, list(usage))


def test_report_counts_and_order(engine):
    s, w = strong_concept(), weak_concept()
    pending = _distinct("5" * 32, "Unrendered idea", "Never rendered hook here")
    broken = _distinct("6" * 32, "Broken render", "Render that failed")
    concepts = [w, pending, broken, s]
    evals, rep = _report(engine, concepts, [w.id, s.id], [broken.id])
    CampaignReport.model_validate(rep.model_dump())
    assert (rep.concepts_total, rep.videos_ready, rep.videos_failed) == (4, 2, 1)
    assert rep.processing_seconds == 12.34 and rep.provider_usage == []
    order = rep.recommended_testing_order
    assert [e.concept_id for e in order] == [s.id, w.id, pending.id, broken.id]
    assert [e.test_priority for e in order] == [1, 2, 3, 4]
    assert order[0].overall_score == evals[s.id].overall_score and order[0].rendered
    assert order[2].overall_score is None and not order[2].rendered and "Not rendered" in order[2].reasoning
    assert "failed" in order[3].reasoning
    assert rep.disclaimer == EVALUATION_DISCLAIMER
    assert any("No savings" in a for a in rep.assumptions)
    assert any("editorial assumptions" in a for a in rep.assumptions)


def test_diversity_aware_tie_break(engine):
    a = strong_concept("1" * 32)
    twin = strong_concept("3" * 32).model_copy(update={"title": "Twin"})
    other = _distinct("4" * 32)
    concepts = [a, twin, other]
    evals = {c.id: engine.evaluate(make_request(c, concepts)) for c in concepts}
    # Force a near-tie: twin scores 1 point above `other`, but repeats the first pick's angles.
    first = evals[a.id].overall_score
    evals[twin.id] = evals[twin.id].model_copy(update={"overall_score": first - 1})
    evals[other.id] = evals[other.id].model_copy(update={"overall_score": first - 2})
    rep = engine.build_report(concepts, evals, [c.id for c in concepts], [], 1.0, [])
    ids = [e.concept_id for e in rep.recommended_testing_order]
    assert ids == [a.id, other.id, twin.id]
    assert "diversity" in rep.recommended_testing_order[1].reasoning
    # Outside the tie margin, score wins.
    evals[other.id] = evals[other.id].model_copy(update={"overall_score": first - 10})
    rep = engine.build_report(concepts, evals, [c.id for c in concepts], [], 1.0, [])
    assert [e.concept_id for e in rep.recommended_testing_order] == [a.id, twin.id, other.id]


def test_campaign_diversity_high_vs_low(engine):
    s = strong_concept()
    twin = strong_concept("3" * 32)
    _, low = _report(engine, [s, twin], [s.id, twin.id])
    _, high = _report(engine, [s, _distinct("4" * 32)], [s.id, "4" * 32])
    assert low.diversity_score < 10 and high.diversity_score > 90
    assert "distinct formats" in high.diversity_explanation
    _, single = _report(engine, [s], [s.id])
    assert single.diversity_score == 0 and "Only one concept" in single.diversity_explanation


def test_usage_passed_through_with_assumption(engine):
    s = strong_concept()
    usage = [ProviderUsageRecord(capability="llm", provider="anthropic", model="m", units={"input_tokens": 10},
                                 estimated_cost_usd=0.01, paid=True)]
    _, rep = _report(engine, [s], [s.id], usage=usage)
    assert rep.provider_usage == usage
    assert any("per-call estimates" in a for a in rep.assumptions)


def test_rendered_without_evaluation_and_determinism(engine):
    s, w = strong_concept(), weak_concept()
    evals = {s.id: engine.evaluate(make_request(s, [s, w]))}
    r1 = engine.build_report([s, w], evals, [s.id, w.id], [], 3.0, [])
    r2 = engine.build_report([s, w], evals, [s.id, w.id], [], 3.0, [])
    assert r1.model_dump() == r2.model_dump()
    last = r1.recommended_testing_order[-1]
    assert last.concept_id == w.id and last.rendered and last.overall_score is None


def test_report_forbidden_vocabulary(engine):
    s, w = strong_concept(), weak_concept()
    _, rep = _report(engine, [s, w], [s.id], [w.id])
    texts = [rep.diversity_explanation, *rep.assumptions, *(e.reasoning for e in rep.recommended_testing_order)]
    assert_no_forbidden(texts)
