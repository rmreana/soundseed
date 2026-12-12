"""Campaign report: set-level diversity, a recommended testing order and the assumptions behind it.

The report contains no savings, ROI, reach or engagement figures: only counts, the measured processing
time and provider usage exactly as the backend recorded them, plus heuristic scores.
"""
from __future__ import annotations

import itertools
import statistics

from soundseed_contracts.models import (
    CampaignReport,
    ContentEvaluation,
    CreativeConcept,
    ProviderUsageRecord,
    ReportVideoEntry,
)

from . import dimensions as D
from .text import fit, jaccard, tokens

TIE_MARGIN = 3.0  # overall scores within 3 points are treated as a tie and broken by diversity
DIVERSITY_WEIGHTS = {"format": 0.30, "audience": 0.25, "segment": 0.20, "platform": 0.10, "hook": 0.15}


def _attrs(c: CreativeConcept) -> dict[str, str]:
    return {"format": c.format_id, "audience": c.audience_id, "segment": c.segment_id,
            "platform": D.PLATFORM_NAMES[c.recommended_platform]}


def _n(k: int, noun: str) -> str:
    return f"{k} {noun}{'' if k == 1 else 's'}"


def campaign_diversity(concepts: list[CreativeConcept]) -> tuple[float, str]:
    n = len(concepts)
    if n < 2:
        return 0.0, ("Only one concept exists, so the campaign tests a single creative angle; diversity is scored 0 "
                     "until more concepts are added.")
    counts = {k: len({_attrs(c)[k] for c in concepts}) for k in ("format", "audience", "segment", "platform")}
    ratios = {k: (v - 1) / (n - 1) for k, v in counts.items()}
    hook_d = statistics.fmean(1.0 - jaccard(set(tokens(a.opening_hook)), set(tokens(b.opening_hook)))
                              for a, b in itertools.combinations(concepts, 2))
    ratios["hook"] = hook_d
    score = round(100 * sum(DIVERSITY_WEIGHTS[k] * min(1.0, v) for k, v in ratios.items()), 1)
    expl = (f"{n} concepts use {_n(counts['format'], 'distinct format')}, {_n(counts['audience'], 'audience')}, "
            f"{_n(counts['segment'], 'song segment')} and {_n(counts['platform'], 'platform')}, with an average "
            f"hook-wording distance of {hook_d:.2f} (0 = identical, 1 = no shared words).")
    return score, fit(expl)


def _weakest(ev: ContentEvaluation) -> str:
    d = min(ev.dimensions, key=lambda x: (x.score, x.dimension))
    return f"weakest area: {d.label.lower()} ({d.score:.0f})"


def testing_order(concepts: list[CreativeConcept], evaluations: dict[str, ContentEvaluation],
                  rendered: set[str], failed: set[str]) -> list[ReportVideoEntry]:
    index = {c.id: i for i, c in enumerate(concepts)}
    scored = [c for c in concepts if c.id in rendered and c.id in evaluations]
    entries: list[ReportVideoEntry] = []
    seen: dict[str, set[str]] = {k: set() for k in ("format", "audience", "segment", "platform")}

    def novelty(c: CreativeConcept) -> list[str]:
        return [k for k, v in _attrs(c).items() if v not in seen[k]]

    remaining = list(scored)
    while remaining:
        top = max(evaluations[c.id].overall_score for c in remaining)
        tied = [c for c in remaining if evaluations[c.id].overall_score >= top - TIE_MARGIN]
        pick = min(tied, key=lambda c: (-len(novelty(c)), -evaluations[c.id].overall_score, index[c.id]))
        ev = evaluations[pick.id]
        new = novelty(pick)
        if not entries:
            why = "highest heuristic score"
        elif ev.overall_score >= top:
            why = "highest remaining heuristic score"
        else:
            why = (f"within {TIE_MARGIN:.0f} points of the highest remaining score and chosen for diversity")
        div = (f"adds a new {', '.join(new)} to the test set" if new and entries
               else "first entry sets the baseline" if not entries
               else "repeats angles already in the test set")
        entries.append(ReportVideoEntry(
            concept_id=pick.id, title=pick.title, overall_score=ev.overall_score, rendered=True,
            test_priority=len(entries) + 1,
            reasoning=fit(f"Score {ev.overall_score:.0f}/100 ({why}); {div}; {_weakest(ev)}.")))
        for k, v in _attrs(pick).items():
            seen[k].add(v)
        remaining.remove(pick)

    def tail(cs: list[CreativeConcept], reason: str, is_rendered: bool) -> None:
        for c in cs:
            entries.append(ReportVideoEntry(concept_id=c.id, title=c.title, overall_score=None, rendered=is_rendered,
                                            test_priority=len(entries) + 1, reasoning=reason))

    unscored = [c for c in concepts if c.id in rendered and c.id not in evaluations]
    tail(unscored, "Rendered but not evaluated, so it is ordered after the scored videos.", True)
    pending = [c for c in concepts if c.id not in rendered and c.id not in failed]
    tail(pending, "Not rendered yet: render it before testing.", False)
    broken = [c for c in concepts if c.id in failed and c.id not in rendered]
    tail(broken, "The latest render failed: re-render it before testing.", False)
    return entries


def assumptions(usage: list[ProviderUsageRecord]) -> list[str]:
    w = ", ".join(f"{D.LABELS[k].lower()} {v:.2f}" for k, v in D.WEIGHTS.items())
    out = [
        ("All scores are heuristic creative-quality estimates computed locally from the storyboard, the music "
        "analysis and the rendered file; they are not measurements or forecasts of views or engagement."),
        f"Overall score = weighted mean of dimension scores with weights: {w}.",
        (f"A concept whose video failed to render scores 0 for technical quality and at most "
        f"{D.FAILED_RENDER_CAP:.0f} overall."),
        (f"Hook clarity assumes a hook of {D.HOOK_WORDS[0]}-{D.HOOK_WORDS[1]} words, read at about "
        f"{D.HOOK_READ_WPS:.0f} words per second, on screen within the first {D.HOOK_DEADLINE_S:.0f}s."),
        (f"Text readability assumes at most {D.TEXT_MAX_CPS:.0f} characters per second, {D.TEXT_MAX_LINE} "
        f"characters per line in a 9:16 frame, and at least {D.TEXT_MIN_SCENE_S:.1f}s per text card."),
        (f"A cut counts as on-beat within {D.BEAT_TOLERANCE_S * 1000:.0f} ms of a detected beat; palette fit compares "
        "mean colour saturation with the track's measured energy level."),
        ("Pacing targets 2-4 beats per scene for fast-cut formats and 4-8 beats for slower formats, inferred from the "
        "format's editing style and moods."),
        "Platform length windows are editorial assumptions, not platform rules: "
        + "; ".join(f"{D.PLATFORM_NAMES[p]} {lo:.0f}-{hi:.0f}s" for p, (lo, hi) in D.PLATFORM_WINDOWS.items()) + ".",
        ("Technical quality is measured with ffprobe: 1080x1920 is final quality and 540x960 is a preview; H.264 "
        "video, AAC audio, 24-60 fps and a duration within 0.25s of the storyboard score highest."),
        ("Diversity counts distinct formats, audience hypotheses, song segments and platforms across concepts plus "
        "hook-wording distance; audiences are hypotheses, not measured audience data."),
        (f"The testing order ranks rendered videos by overall score; scores within {TIE_MARGIN:.0f} points are "
        "treated as ties and the one adding the most new angles is tested first."),
        "Processing time is the measured wall-clock sum of the campaign's job durations as recorded by the backend.",
        "No savings, cost-efficiency or return figures are estimated.",
    ]
    if any(u.estimated_cost_usd for u in usage):
        out.append("Provider costs are per-call estimates recorded at call time, not invoiced amounts.")
    elif not usage:
        out.append("No external provider calls were recorded for this campaign.")
    return [fit(a) for a in out]


def build_campaign_report(concepts: list[CreativeConcept], evaluations: dict[str, ContentEvaluation],
                          rendered_concept_ids: list[str], failed_concept_ids: list[str],
                          processing_seconds: float, provider_usage: list[ProviderUsageRecord]) -> CampaignReport:
    score, expl = campaign_diversity(concepts)
    rendered, failed = set(rendered_concept_ids), set(failed_concept_ids)
    return CampaignReport(
        concepts_total=len(concepts),
        videos_ready=len(rendered),
        videos_failed=len(failed - rendered),
        diversity_score=score,
        diversity_explanation=expl,
        processing_seconds=max(0.0, float(processing_seconds)),
        provider_usage=list(provider_usage)[:500],
        recommended_testing_order=testing_order(concepts, evaluations, rendered, failed),
        assumptions=assumptions(provider_usage),
    )

