"""Excerpt proposal and scoring.

Everything here works from data stored in ``MusicAnalysisResult`` (energy envelope, beats, sections and
their repetition groups, chorus candidates, transitions, vocal activity, lyrics incl. timed lines), so
``score_segment`` can re-score a user-adjusted range without reloading audio and gives the same number
``analyze`` would.

Score = 100 × weighted mean of components (each 0..1). Weights live in ONE table, ``WEIGHTS``, with one
column per profile. The profile is chosen automatically from the stored vocal activity: ``vocal`` when
singing is estimated in ≥ ``VOCAL_PROFILE_SHARE`` of the track, else ``instrumental``.

| component            | vocal | instr. | measured as | evidence (docs/research/…) |
|----------------------|-------|--------|-------------|-----------------------------|
| repetition           | 0.25  | 0.30   | 0.6·Müller-style fitness (coverage × match quality of the excerpt's copies elsewhere) + 0.4·direct recurrence (share of the excerpt that recurs) | structure §2.2, §5.2 (fitness [8]); catchiness §1.2, §3 (timbral recurrence β 0.05, melodic repetitivity β 0.12 [S2]) |
| energy               | 0.25  | 0.30   | mean RMS energy ÷ 90th percentile of the track | catchiness §1.4, §5.4 (energy finds choruses, F 0.756 [S14]); not "catchiness" itself |
| vocal_presence       | 0.20  | 0.00   | 0.85·share of excerpt with singing (estimated) + 0.15 if the voice enters in the first 3 s | catchiness §1.1, §5.1 (strongest predictor, β 0.14 [S2]; [S6]); entry bonus: §1.3 (pilot [S1], low confidence → small) |
| beat_alignment       | 0.12  | 0.17   | start/end distance to strong beats, local beat regularity, BPM confidence | catchiness §3 "Rhythmic regularity" (B); mainly an editing-quality term |
| transition_proximity | 0.13  | 0.18   | section change at the start, or energy rise / section change 0.25-3 s after it | structure §2.3, §5.3 (Hooked: section starts [14]); catchiness §1.7, §5.4 (anticipation, small N) |
| duration_fit         | 0.05  | 0.05   | 1.0 for 12-20 s, tapering outside | design choice (short-form length), no research weight |

Lyrics do not add a component (catchiness §5.3: the old ``0.25 + 0.75·chorus share`` double-
counted the chorus share), so pasting lyrics leaves every score unchanged. ``vocal_presence``
is reported in the instrumental profile too, with weight 0 (informational).
Weights are research-informed judgement, not fitted: there is no labelled data to fit them on yet.
Scores are heuristic suitability estimates (agreement with what a human might pick); they are not
predictions of views, engagement or virality.

Selection among the scored candidates is diversity-aware (Maximal Marginal Relevance, see
``diversity.py``). The selected excerpts additionally carry ``score_components["distinctiveness"]``
(1 − max similarity to the other selected excerpts); it is informational and NOT part of the score.
The previous selector is kept as ``select_segments_legacy`` for the comparison harness and tests.
"""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
from soundseed_contracts.enums import SegmentType
from soundseed_contracts.models import (
    MAX_SEGMENT_S,
    MIN_SEGMENT_S,
    LyricsAnalysis,
    MusicAnalysisResult,
    Section,
    SegmentCandidate,
    Transition,
)

from . import diversity, vocal

# One weight table, one column per profile (see the module docstring for the evidence of each row).
WEIGHTS: dict[str, dict[str, float]] = {
    "vocal": {
        "repetition": 0.25, "energy": 0.25, "vocal_presence": 0.20, "beat_alignment": 0.12,
        "transition_proximity": 0.13, "duration_fit": 0.05,
    },
    "instrumental": {
        "repetition": 0.30, "energy": 0.30, "vocal_presence": 0.0, "beat_alignment": 0.17,
        "transition_proximity": 0.18, "duration_fit": 0.05,
    },
}
VOCAL_PROFILE_SHARE = 0.2  # instrumental synthetic tracks measured 1-7 % false "voice" frames
FITNESS_SHARE = 0.6  # fitness vs direct recurrence inside the repetition component
ENTRY_WINDOW_S = 3.0
ENTRY_BONUS = 0.15
TARGET_LENGTHS = (10.0, 12.5, 15.0, 20.0, 25.0)
SHORT_LENGTHS = (5.0, 7.5, 10.0, 12.5, 15.0, 20.0, 25.0)
MAX_OVERLAP = 0.25
MAX_RETURN = 5
MIN_RETURN = 3
MAX_CANDIDATES = 3000  # bounds descriptor/selection work on long tracks (best scores are kept)
LEAD_IN_MAX_S = 2.0  # pickup before a section start allowed when the voice enters early


@dataclass
class Context:
    duration: float
    bpm: float
    bpm_confidence: float
    beats: np.ndarray
    energy: np.ndarray
    energy_hop_s: float
    sections: list[Section]
    chorus: list[Section]
    transitions: list[Transition]
    lyrics: LyricsAnalysis | None
    units: diversity.UnitFeatures | None = field(default=None)
    vocal: np.ndarray = field(default_factory=lambda: np.zeros(0))

    def __post_init__(self) -> None:
        self.vocal = np.asarray(self.vocal, dtype=float)
        self.strong = _strong_beats(self)
        self.energy_ref = float(np.percentile(self.energy, 90)) if len(self.energy) else 0.0
        self.energy_mean = float(np.mean(self.energy)) if len(self.energy) else 0.0
        self.vocal_share = float(np.mean(self.vocal >= vocal.ACTIVE)) if len(self.vocal) else 0.0
        self.profile = "vocal" if self.vocal_share >= VOCAL_PROFILE_SHARE else "instrumental"
        self.families = _families(self.sections)

    @classmethod
    def from_analysis(cls, a: MusicAnalysisResult) -> Context:
        return cls(
            duration=a.track.duration_s, bpm=a.bpm, bpm_confidence=a.bpm_confidence,
            beats=np.asarray(a.beats, dtype=float), energy=np.asarray(a.energy, dtype=float),
            energy_hop_s=a.energy_hop_s, sections=list(a.sections), chorus=list(a.chorus_candidates),
            transitions=list(a.transitions), lyrics=a.lyrics, vocal=np.asarray(a.vocal_activity, dtype=float),
        )


def _strong_beats(ctx: Context) -> np.ndarray:
    """Downbeat-like beats: the 1-in-4 beat phase that best matches section starts and energy rises.

    Pop structure changes almost always land on bar lines, so the phase that coincides with the
    most detected boundaries is taken as the bar phase. Falls back to a 0.5 s grid without beats.
    """
    b = ctx.beats
    if len(b) < 8:
        return np.arange(0.0, max(ctx.duration, 0.5), 0.5)
    period = float(np.median(np.diff(b)))
    events = [s.start_s for s in ctx.sections[1:]] + [t.time_s for t in ctx.transitions if t.kind == "energy_rise"]
    best_p, best_v = 0, -1.0
    for p in range(4):
        cand = b[p::4]
        v = sum(1.0 for t in events if len(cand) and np.min(np.abs(cand - t)) < 0.6 * period)
        if v > best_v:
            best_p, best_v = p, v
    return b[best_p::4]


def _nearest(arr: np.ndarray, t: float) -> float:
    if len(arr) == 0:
        return t
    return float(arr[int(np.argmin(np.abs(arr - t)))])


def _overlap(a0: float, a1: float, b0: float, b1: float) -> float:
    return max(0.0, min(a1, b1) - max(a0, b0))


def _share(secs: list[Section], a: float, b: float) -> float:
    return sum(_overlap(a, b, s.start_s, s.end_s) for s in secs) / max(b - a, 1e-6)


# ---------------------------------------------------------------------------- repetition (stored structure)
def _families(sections: list[Section]) -> dict[int, list[Section]]:
    fam: dict[int, list[Section]] = {}
    for s in sections:
        if s.repetition_group is not None:
            fam.setdefault(s.repetition_group, []).append(s)
    return fam


def _curve(x: np.ndarray, hop: float, a: float, b: float, n: int) -> np.ndarray:
    """Resample a stored curve over [a, b] to n points (nearest sample)."""
    if len(x) == 0 or hop <= 0:
        return np.zeros(n)
    t = a + (np.arange(n) + 0.5) * (b - a) / n
    return x[np.clip((t / hop).astype(int), 0, len(x) - 1)]


def _match_quality(ctx: Context, p0: float, q0: float, length: float) -> float:
    """Agreement (0..1) of the stored energy and vocal contours of [p0, p0+L] and its copy [q0, q0+L].

    The audio-level similarity of the copies was already established in ``analyze`` (path-enhanced,
    transposition-invariant self-similarity, ``repetition.py``); only its *outcome* (the groups) is stored,
    so the per-candidate match-quality term of the fitness uses the contours that ARE stored.
    """
    n = max(4, int(length / max(ctx.energy_hop_s, 0.05)))
    n = min(n, 200)
    e1 = _curve(ctx.energy, ctx.energy_hop_s, p0, p0 + length, n)
    e2 = _curve(ctx.energy, ctx.energy_hop_s, q0, q0 + length, n)
    scale = max(float(np.mean(e1)), float(np.mean(e2)), 0.05)
    q_e = max(0.0, 1.0 - float(np.mean(np.abs(e1 - e2))) / scale)
    if len(ctx.vocal):
        v1 = _curve(ctx.vocal, ctx.energy_hop_s, p0, p0 + length, n)
        v2 = _curve(ctx.vocal, ctx.energy_hop_s, q0, q0 + length, n)
        return 0.6 * q_e + 0.4 * max(0.0, 1.0 - float(np.mean(np.abs(v1 - v2))))
    return q_e


def repetition_terms(ctx: Context, a: float, b: float) -> dict[str, float]:
    """Müller-style fitness and direct recurrence of the excerpt [a, b] from the stored structure.

    Every part of the excerpt lying in a section of repetition group g has an aligned copy at the same
    offset in every other section of g (copies are clipped to their section). Then:
    * ``copies``   = Σ copy length / excerpt length (how many times the excerpt recurs elsewhere);
    * ``coverage`` = 1 − exp(−copies) (saturating; one full copy → 0.63, two → 0.86);
    * ``quality``  = copy-length-weighted mean contour agreement (``_match_quality``);
    * ``fitness``  = harmonic mean of quality and coverage, as Müller et al. (2011) combine score and
      coverage (``music-structure-and-encoding.md`` §3, [8]);
    * ``recurrence`` = share of the excerpt's time that has at least one copy, weighted by the best match
      quality there — the direct excerpt-vs-rest-of-song measure (catchiness report §5.2).
    """
    d = max(b - a, 1e-6)
    copy_len, q_acc, rec = 0.0, 0.0, 0.0
    for s in ctx.sections:
        if s.repetition_group is None:
            continue
        p0, p1 = max(a, s.start_s), min(b, s.end_s)
        if p1 <= p0:
            continue
        off = p0 - s.start_s
        best_q = 0.0
        for o in ctx.families.get(s.repetition_group, []):
            if o is s:
                continue
            q0 = o.start_s + off
            length = min(p1 - p0, o.end_s - q0)
            if length <= 0.5:
                continue
            q = _match_quality(ctx, p0, q0, length)
            copy_len += length
            q_acc += q * length
            best_q = max(best_q, q * length / (p1 - p0))
        rec += best_q * (p1 - p0)
    copies = copy_len / d
    coverage = 1.0 - float(np.exp(-copies))
    quality = q_acc / copy_len if copy_len > 0 else 0.0
    fitness = 2 * quality * coverage / (quality + coverage) if quality + coverage > 0 else 0.0
    return {"copies": copies, "coverage": coverage, "quality": quality, "fitness": fitness,
            "recurrence": min(1.0, rec / d)}


# ---------------------------------------------------------------------------- scoring
def components(ctx: Context, a: float, b: float) -> tuple[dict[str, float], dict]:
    d = b - a
    facts: dict = {}
    repeated = [s for s in ctx.sections if s.repetition_group is not None]
    rep_share = _share(repeated, a, b)
    chorus_share = _share(ctx.chorus, a, b)
    rt = repetition_terms(ctx, a, b)
    facts.update(rep_share=rep_share, chorus_share=chorus_share, rep=rt)
    rep = FITNESS_SHARE * rt["fitness"] + (1 - FITNESS_SHARE) * rt["recurrence"]

    if len(ctx.energy) and ctx.energy_ref > 1e-9:
        i0 = int(a / ctx.energy_hop_s)
        i1 = max(i0 + 1, int(np.ceil(b / ctx.energy_hop_s)))
        e_w = float(np.mean(ctx.energy[i0:i1])) if i0 < len(ctx.energy) else 0.0
        energy = min(1.0, e_w / ctx.energy_ref)
    else:
        e_w, energy = 0.0, 0.0
    facts.update(mean_energy=e_w)

    if len(ctx.beats) >= 8:
        period = float(np.median(np.diff(ctx.beats)))
        ds = abs(_nearest(ctx.strong, a) - a)
        de = abs(_nearest(ctx.strong, b) - b)
        align = 0.5 * (np.exp(-ds / 0.08) + np.exp(-de / 0.08))
        inside = ctx.beats[(ctx.beats >= a) & (ctx.beats <= b)]
        if len(inside) >= 4:
            ibi = np.diff(inside)
            stability = max(0.0, 1.0 - 5.0 * float(np.std(ibi) / (np.mean(ibi) + 1e-9)))
        else:
            stability = 0.0
        beat = 0.5 * align + 0.25 * stability + 0.25 * ctx.bpm_confidence
        facts.update(on_strong_beat=ds < 0.25 * period, stability=stability)
    else:
        beat = 0.0
        facts.update(on_strong_beat=False, stability=0.0)

    best_t, best_v = None, 0.0
    for t in ctx.transitions:
        if t.kind == "energy_drop":
            continue
        rel = t.time_s - a
        if t.kind == "section_change" and -0.25 <= rel <= 0.25:
            v = t.strength  # starts ON a section change (novelty peak): Hooked [14] section-start entry
        elif -0.25 <= rel <= 4.0:
            # a short lead-in into a change: best 0.25-3 s before it
            w = 1.0 if 0.25 <= rel <= 3.0 else 0.7
            v = t.strength * w * (1.0 if t.kind == "energy_rise" else 0.8)
        else:
            continue
        if v > best_v:
            best_t, best_v = t, v
    facts.update(transition=best_t)

    if 12.0 <= d <= 20.0:
        dur = 1.0
    elif d < 12.0:
        dur = max(0.3, 1.0 - (12.0 - d) * 0.1)
    else:
        dur = max(0.3, 1.0 - (d - 20.0) * 0.1)

    comps = {
        "repetition": rep,
        "energy": energy,
        "beat_alignment": float(beat),
        "transition_proximity": best_v,
        "duration_fit": dur,
    }
    if len(ctx.vocal):
        share = vocal.share_active(ctx.vocal, ctx.energy_hop_s, a, b)
        entry = vocal.first_entry(ctx.vocal, ctx.energy_hop_s, a, min(b, a + ENTRY_WINDOW_S))
        comps["vocal_presence"] = (1 - ENTRY_BONUS) * share + (ENTRY_BONUS if entry is not None else 0.0)
        facts.update(vocal_share=share, vocal_entry=entry)
    return {k: round(min(1.0, max(0.0, float(v))), 4) for k, v in comps.items()}, facts


def total(comps: dict[str, float], profile: str = "vocal") -> float:
    table = WEIGHTS[profile]
    w = {k: table[k] for k in comps if k in table}  # informational keys (distinctiveness) excluded
    s = sum(w.values())
    return round(100.0 * sum(comps[k] * w[k] for k in w) / s, 1) if s > 0 else 0.0


def classify(ctx: Context, a: float, b: float, comps: dict[str, float], facts: dict) -> SegmentType:
    d = b - a
    if facts["chorus_share"] >= 0.5:
        return SegmentType.CHORUS
    secs = ctx.sections
    if len(secs) >= 3:
        first, last = secs[0], secs[-1]
        if first.repetition_group is None and _overlap(a, b, first.start_s, first.end_s) >= 0.6 * d:
            return SegmentType.INTRO
        if last.repetition_group is None and _overlap(a, b, last.start_s, last.end_s) >= 0.6 * d:
            return SegmentType.OUTRO
    rises = [t for t in ctx.transitions if t.kind == "energy_rise" and a <= t.time_s <= b]
    if any(t.strength >= 0.4 and t.time_s - a >= 0.5 * d for t in rises):
        return SegmentType.BUILD_UP
    if any(t.strength >= 0.6 and t.time_s - a <= 3.0 for t in rises) and comps["energy"] >= 0.75:
        return SegmentType.DROP
    if facts["rep_share"] >= 0.5 and comps["energy"] >= 0.7:
        return SegmentType.HOOK
    return SegmentType.VERSE


def _kind(kind: SegmentType) -> str:
    return kind.value.lower().replace("_", "-")


def explain(ctx: Context, a: float, b: float, comps: dict[str, float], facts: dict, kind: SegmentType,
            extra: str | None = None) -> str:
    parts: list[str] = [f"{b - a:.1f} s excerpt ({_kind(kind)})."]
    rt = facts["rep"]
    if rt["copies"] > 0.05:
        where = " (chorus candidate)" if facts["chorus_share"] >= 0.5 else ""
        parts.append(f"Its material recurs about {rt['copies']:.1f}× elsewhere in the track{where}; "
                     f"repetition fitness {rt['fitness']:.2f}.")
    else:
        parts.append("Material is not repeated elsewhere in the track.")
    if "vocal_share" in facts:
        if facts["vocal_share"] >= 0.1:  # below ≈ the measured false-positive rate: no claim
            s = f"Singing detected in ~{facts['vocal_share']:.0%} of the excerpt (estimated)"
            if facts["vocal_entry"] is not None:
                s += f"; voice enters {facts['vocal_entry'] - a:.1f} s after the start"
            parts.append(s + ".")
        else:
            parts.append("Little or no singing detected in the excerpt (estimated).")
    if ctx.energy_mean > 0:
        parts.append(f"Mean energy {facts['mean_energy']:.2f} vs track average {ctx.energy_mean:.2f}.")
    t = facts["transition"]
    if t is not None:
        what = "energy rise" if t.kind == "energy_rise" else "section change"
        rel = t.time_s - a
        parts.append(f"Starts on a {what} at {t.time_s:.1f} s." if abs(rel) <= 0.25 else
                     f"A {what} at {t.time_s:.1f} s comes {max(0.0, rel):.1f} s after the start.")
    if len(ctx.beats) >= 8 and ctx.bpm > 0:
        on = "starts on a strong beat" if facts["on_strong_beat"] else "starts between strong beats"
        parts.append(f"Tempo ≈{ctx.bpm:.0f} BPM; {on}.")
    else:
        parts.append("No stable beat was detected.")
    if extra:
        parts.append(extra)
    text = " ".join(parts)
    return text if len(text) <= 500 else text[:497] + "..."


def make_candidate(ctx: Context, a: float, b: float, kind: SegmentType | None = None,
                   distinct: float | None = None, contrast: str | None = None) -> SegmentCandidate:
    comps, facts = components(ctx, a, b)
    k = kind or classify(ctx, a, b, comps, facts)
    score = total(comps, ctx.profile)
    if distinct is not None:
        comps = {**comps, "distinctiveness": round(min(1.0, max(0.0, distinct)), 4)}
    return SegmentCandidate(
        start_s=round(a, 3), end_s=round(b, 3), segment_type=k, score=score,
        explanation=explain(ctx, a, b, comps, facts, k, contrast), score_components=comps,
    )


# ---------------------------------------------------------------------------- proposal
def snapped_starts(ctx: Context) -> list[float]:
    """Section-start entry points: every ``section_change`` (placed on the strongest novelty peak near the
    section boundary in ``analyze``), snapped to the nearest beat; plus a short lead-in (≤ LEAD_IN_MAX_S,
    on a beat) when the voice enters just before the change (a pickup) or an energy rise follows within 3 s.
    ``music-structure-and-encoding.md`` §5.3; Hooked [14] (excerpts starting at section starts)."""
    beats = ctx.beats if len(ctx.beats) >= 8 else ctx.strong
    out: set[float] = set()
    for t in ctx.transitions:
        if t.kind != "section_change":
            continue
        base = _nearest(beats, t.time_s)
        out.add(round(base, 3))
        lead = None
        entry = vocal.first_entry(ctx.vocal, ctx.energy_hop_s, max(0.0, base - LEAD_IN_MAX_S), base + 0.25) \
            if len(ctx.vocal) else None
        if entry is not None and entry < base - 0.1:
            lead = _nearest(beats[beats <= entry + 0.05], entry) if np.any(beats <= entry + 0.05) else None
        elif any(r.kind == "energy_rise" and 0.25 < r.time_s - base <= 3.0 for r in ctx.transitions):
            prev = beats[beats < base - 0.05]
            lead = float(prev[-2]) if len(prev) >= 2 else None  # two beats of lead-in
        if lead is not None and 0 < base - lead <= LEAD_IN_MAX_S + 0.05:
            out.add(round(lead, 3))
    return sorted(out)


def candidates(ctx: Context, warnings: list[str]) -> list[tuple[float, float, float, SegmentType]]:
    """All candidate spans as (score, start, end, type), best score first (≤ MAX_CANDIDATES)."""
    dur = ctx.duration
    if dur < MIN_SEGMENT_S:
        return []
    lengths = TARGET_LENGTHS if dur >= 40.0 else SHORT_LENGTHS
    min_len = 10.0 if dur >= 40.0 else MIN_SEGMENT_S
    if dur < 40.0:
        warnings.append("The track is short, so excerpts may be shorter than 10 s.")
    grid = ctx.strong if len(ctx.strong) else np.arange(0.0, dur, 0.5)
    ends_grid = np.append(grid, dur)
    starts = sorted({float(round(s, 3)) for s in grid if s <= dur - min_len} | {0.0}
                    | {s for s in snapped_starts(ctx) if s <= dur - min_len})

    spans: set[tuple[float, float]] = set()
    for s in starts:
        for L in lengths:
            if L > dur:
                continue
            e = _nearest(ends_grid, s + L)
            if e - s < min_len or e - s > MAX_SEGMENT_S or e - s > 25.0 + 0.5 or e > dur:
                e = min(s + L, dur)
            if min_len - 1e-6 <= e - s <= 25.0 + 0.5:
                spans.add((round(s, 3), round(e, 3)))
        for sec in ctx.chorus:  # chorus-aligned: lead in from this start to the chorus end
            e = sec.end_s
            if 0 <= sec.start_s - s <= 4.0 and min_len <= e - s <= 25.0:
                spans.add((round(s, 3), round(e, 3)))
    if dur <= MAX_SEGMENT_S:
        spans.add((0.0, round(dur, 3)))

    scored = []
    for a, b in spans:
        comps, facts = components(ctx, a, b)
        scored.append((total(comps, ctx.profile), a, b, classify(ctx, a, b, comps, facts)))
    scored.sort(key=lambda x: (-x[0], x[1], x[2]))
    return scored[:MAX_CANDIDATES]


def select_segments_legacy(scored: list[tuple], warnings: list[str]) -> list[tuple[float, float, float]]:
    """The round-1 selector (kept for the comparison harness and tests only).

    Greedy, non-overlapping (≤ 25 % of the shorter excerpt); a mild 8 % ranking penalty per
    already-chosen excerpt of the same type. Displayed scores are unchanged.
    """
    chosen: list[tuple[float, float, float]] = []
    types: list[SegmentType] = []
    remaining = scored
    while remaining and len(chosen) < MAX_RETURN:
        remaining = [
            c for c in remaining
            if all(_overlap(c[1], c[2], x, y) <= MAX_OVERLAP * min(c[2] - c[1], y - x) + 1e-6 for _, x, y in chosen)
        ]
        if not remaining:
            break
        pick = max(remaining, key=lambda c: (c[0] * 0.92 ** types.count(c[3]), -c[1], -c[2]))
        chosen.append(pick[:3])
        types.append(pick[3])
        remaining = [c for c in remaining if c is not pick]
    chosen.sort(key=lambda c: (-c[0], c[1]))
    if chosen:
        best = chosen[0][0]
        chosen = chosen[:MIN_RETURN] + [c for c in chosen[MIN_RETURN:] if c[0] >= 0.85 * best]
    if len(chosen) < MIN_RETURN:
        warnings.append(f"Only {len(chosen)} non-overlapping excerpt(s) fit in this track.")
    return chosen


def _contrast_sentence(ctx: Context, me: diversity.Descriptor, other: diversity.Descriptor,
                       other_kind: SegmentType, parts: dict[str, float]) -> str:
    """One measured sentence comparing an excerpt with its most similar other selected excerpt."""
    if me.dominant_label == other.dominant_label and me.dominant_label != "?":
        sec = f"same section {me.dominant_label}"
    else:
        sec = f"different section {me.dominant_label} vs {other.dominant_label}"
    return (
        f"Closest other pick: {other.start:.1f}-{other.end:.1f} s {_kind(other_kind)}, similarity "
        f"{parts['similarity']:.2f} ({sec}; energy {me.energy_mean:.2f} vs {other.energy_mean:.2f}; "
        f"harmony {parts.get('chroma', 0.0):.2f}; timbre {parts.get('timbre', 0.0):.2f})."
    )


def propose(ctx: Context, warnings: list[str], *, diversity_weight: float = 0.35,
            min_relevance_ratio: float = 0.6) -> list[SegmentCandidate]:
    """Score candidates and select 3-5 excerpts by MMR (see ``diversity.py``)."""
    scored = candidates(ctx, warnings)
    if not scored:
        return []
    descs = diversity.build_descriptors(ctx, [(a, b) for _, a, b, _ in scored])
    sel = diversity.select_mmr(scored, descs, diversity_weight, min_relevance_ratio, warnings)
    picked = [descs[i] for i in sel.picks]
    info = diversity.distinctiveness(picked)
    out: list[SegmentCandidate] = []
    for i, (dist, j, parts) in zip(sel.picks, info):
        _, a, b, _ = scored[i]
        extra = None
        if j is not None and parts is not None:
            extra = _contrast_sentence(ctx, descs[i], picked[j], scored[sel.picks[j]][3], parts)
            if i in sel.below_floor:
                extra += " Below the quality floor; added to reach three excerpts."
        out.append(make_candidate(ctx, a, b, distinct=dist if j is not None else None, contrast=extra))
    return out


def propose_legacy(ctx: Context, warnings: list[str]) -> list[SegmentCandidate]:
    """Round-1 behaviour end to end (comparison harness / tests only)."""
    return [make_candidate(ctx, a, b) for _, a, b in select_segments_legacy(candidates(ctx, warnings), warnings)]
