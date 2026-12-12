"""Referential and timing validation shared by demo output, LLM output and user edits."""
from __future__ import annotations

from collections.abc import Collection

from pydantic import ValidationError
from soundseed_contracts.engines import EngineError
from soundseed_contracts.models import (
    MAX_SEGMENT_S,
    MIN_SEGMENT_S,
    AudienceHypothesis,
    CreativeConcept,
    SegmentCandidate,
)

from .library import FormatEntry

TOLERANCE_S = 0.05


def _invalid(message: str, detail: str | None = None) -> EngineError:
    return EngineError("invalid_concept", message, retryable=False, detail=detail)


def validate_concept(
    concept: CreativeConcept,
    library: dict[str, FormatEntry],
    segments: list[SegmentCandidate],
    audiences: list[AudienceHypothesis],
    asset_ids: Collection[str] | None = None,
) -> CreativeConcept:
    # Re-validate the whole model: a caller may have built it with model_construct / mutated it.
    try:
        concept = CreativeConcept.model_validate(concept.model_dump(mode="python"))
    except ValidationError as exc:
        raise _invalid("The concept is not valid.", detail=f"{exc.error_count()} validation error(s)") from None
    if concept.format_id not in library:
        raise _invalid("The concept uses an unknown content format.")
    if concept.audience_id not in {a.id for a in audiences}:
        raise _invalid("The concept refers to an audience that is not part of this campaign.")
    segment = next((s for s in segments if s.id == concept.segment_id), None)
    if segment is None:
        raise _invalid("The concept refers to an excerpt that is not part of this campaign.")
    seg_d = segment.end_s - segment.start_s
    total = concept.total_duration_s
    if total > seg_d + TOLERANCE_S:
        raise _invalid("The storyboard is longer than the selected excerpt.")
    if total < MIN_SEGMENT_S - TOLERANCE_S or total > MAX_SEGMENT_S + TOLERANCE_S:
        raise _invalid(f"The storyboard must last between {MIN_SEGMENT_S:g} and {MAX_SEGMENT_S:g} seconds.")
    allowed_assets = set(asset_ids or ())
    for scene in concept.scenes:
        if scene.asset_id is not None and scene.asset_id not in allowed_assets:
            raise _invalid("A scene refers to a media asset that is not part of this campaign.")
    return concept


def check_distinct(concepts: list[CreativeConcept], avoid: list[CreativeConcept]) -> None:
    """No two concepts (including the avoided ones) share a format."""
    seen = {c.format_id for c in avoid}
    for c in concepts:
        if c.format_id in seen:
            raise _invalid("Concepts must use different content formats.")
        seen.add(c.format_id)
