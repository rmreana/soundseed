"""Heuristic evaluation engine: local, deterministic, no file or network access, no LLM.

Overall score = weighted mean of the ten dimension scores (weights in `dimensions.WEIGHTS`); when the
video failed to render (`probe is None`) technical quality is 0 and the overall is capped at
`FAILED_RENDER_CAP`. Strengths / weaknesses / recommendations are derived from the highest and lowest
dimensions and cite their measured basis.
"""
from __future__ import annotations

from soundseed_contracts.engines import EngineError, SpendGuard
from soundseed_contracts.enums import Capability, ProviderMode
from soundseed_contracts.models import (
    CampaignReport,
    ContentEvaluation,
    CreativeConcept,
    DimensionScore,
    EvaluationRequest,
    ProviderCapability,
    ProviderUsageRecord,
)

from .dimensions import FAILED_RENDER_CAP, SCORERS, WEIGHTS, Dim
from .report import build_campaign_report
from .text import fit

STRONG_AT = 75.0
WEAK_BELOW = 60.0
MAX_ITEMS = 6


class HeuristicEvaluationEngine:
    provider = "heuristic"

    def evaluate(self, request: EvaluationRequest, spend: SpendGuard | None = None) -> ContentEvaluation:
        # `spend` is accepted for interface compatibility; this engine never calls out.
        c = request.concept
        if (c.format_id != request.content_format.id or c.audience_id != request.audience.id
                or c.segment_id != request.segment.id):
            raise EngineError("invalid_request", "The evaluation inputs do not belong to this concept.")
        dims = [scorer(request) for scorer in SCORERS]
        overall = sum(WEIGHTS[d.key] * d.score for d in dims)
        if request.probe is None:
            overall = min(overall, FAILED_RENDER_CAP)
        strengths, weaknesses, recs = _summaries(dims)
        return ContentEvaluation(
            overall_score=round(overall, 1),
            dimensions=[DimensionScore(dimension=d.key, label=d.label, score=round(d.score, 1),
                                       explanation=fit(d.explanation), method=d.method) for d in dims],
            strengths=strengths,
            weaknesses=weaknesses,
            recommendations=recs,
            mode="heuristic",
        )

    def build_report(
        self,
        concepts: list[CreativeConcept],
        evaluations: dict[str, ContentEvaluation],
        rendered_concept_ids: list[str],
        failed_concept_ids: list[str],
        processing_seconds: float,
        provider_usage: list[ProviderUsageRecord],
    ) -> CampaignReport:
        return build_campaign_report(concepts, evaluations, rendered_concept_ids, failed_concept_ids,
                                     processing_seconds, provider_usage)

    def capabilities(self) -> list[ProviderCapability]:
        return [ProviderCapability(capability=Capability.EVALUATION, provider=self.provider,
                                   mode=ProviderMode.LOCAL, available=True, paid=False)]


def _summaries(dims: list[Dim]) -> tuple[list[str], list[str], list[str]]:
    order = {d.key: i for i, d in enumerate(dims)}
    desc = sorted(dims, key=lambda d: (-d.score, order[d.key]))
    asc = sorted(dims, key=lambda d: (d.score, order[d.key]))

    strong = [d for d in desc if d.score >= STRONG_AT and d.strength][:3]
    if not strong and desc[0].strength:
        strong = [desc[0]]
    strengths = [fit(f"{d.label} ({d.score:.0f}/100): {d.strength}") for d in strong]

    weak = [d for d in asc if d.score < WEAK_BELOW and d.weakness][:3]
    if not weak and asc[0].score < 80 and asc[0].weakness:
        weak = [asc[0]]
    weaknesses = [fit(f"{d.label} ({d.score:.0f}/100): {d.weakness}") for d in weak]

    # Round-robin over the lowest-scoring dimensions: each one's most important fix first.
    recs: list[str] = []
    needy = [d for d in asc if d.score < 85 and d.recs]
    for rank in range(max((len(d.recs) for d in needy), default=0)):
        for d in needy:
            if rank < len(d.recs):
                r = fit(d.recs[rank])
                if r not in recs:
                    recs.append(r)
    if not recs:
        recs = ["No dimension fell below the heuristic thresholds; test this video as it is."]
    return strengths[:MAX_ITEMS], weaknesses[:MAX_ITEMS], recs[:MAX_ITEMS]
