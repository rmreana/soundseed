"""Diversity-aware excerpt selection: per-candidate descriptors, a pairwise similarity and MMR.

Every selected excerpt becomes one video, so near-duplicates (e.g. the two identical choruses of a
song) waste creative opportunities. Selection therefore balances an excerpt's own heuristic score
(relevance, unchanged, see ``segments.py``) against its similarity to excerpts already chosen.

Descriptors (per candidate span, computed once in ``analyze``)
------------------------------------------------------------
All span statistics are duration-weighted over the beat-synchronous analysis units (the beat tracker
can leave a beatless passage as one long unit). Cost: O(1) per candidate via prefix sums.

* ``timbre``  mean and spread of the beat-synchronous MFCC 1-12 + log spectral centroid / flatness /
  rolloff units (track-standardised in ``analysis.unit_descriptors``); the spread part is centred on
  the candidate-pool mean.
* ``chroma``  mean beat-synchronous chroma profile (harmony / melody), track-standardised.
* ``rhythm``  mean tempo-normalised onset pattern (4 sub-beat slots), onset rate, onset strength.
* ``energy``  from the stored RMS envelope: mean, slope, dynamic range (p90-p10) and a 4-point
  contour; standardised over the candidate pool (σ floored at 0.05 so a flat track stays "similar").
* structure  share of the span in each detected section instance and in each repetition label.
* Moods are track-level only in this engine, so no per-excerpt mood descriptor exists; brightness
  and loudness (the measured inputs of the mood rules) are covered by timbre and energy.
* Lyrics are untimed: no lyric descriptor is used for similarity (lines cannot be placed in time).
  Repeated lyric lines are assumed to sit in repeated sections, which the structure term covers.

Similarity in [0, 1] (symmetric)
--------------------------------
``group_sim = max(0, cos([u, c], [v, c]))`` — an *anchored* cosine: a constant ``c = ANCHOR·√d``
is appended to both standardised vectors, so two spans that are both close to the track average count
as similar (plain cosine of two near-zero vectors is noise) while vectors pointing in opposite
directions (a loud bright chorus vs a quiet dark verse) score 0.

    acoustic  = Σ GROUP_WEIGHTS[g] · group_sim_g          (renormalised over available groups)
    structure = max(Σ min(instance shares), LABEL_SIMILARITY · Σ min(label shares))
    content   = max(CONTENT_ACOUSTIC · acoustic + (1 - CONTENT_ACOUSTIC) · structure, structure)
    temporal  = max(IoU, exp(-|Δcentre| / PROXIMITY_TAU_S))
    similarity = 1 - (1 - temporal) · (1 - content)       (noisy-OR)

Rationale: being close in time OR sounding alike each make two excerpts redundant on their own, so the
two are combined with a noisy-OR instead of an average (an average would let two acoustically identical
choruses far apart look only "half similar"). Timbre carries the most weight because it is what a
listener notices first in a 15 s clip (instrumentation, brightness); harmony next (a chorus vs a verse
usually changes chords); energy then rhythm (often shared across a whole song).

Selection (Maximal Marginal Relevance)
--------------------------------------
Hard constraints: overlap ≤ 25 % of the shorter excerpt, contract bounds 5-30 s, 3-5 results.
Quality floor: only candidates with ``score ≥ min_relevance_ratio × best`` take part in MMR. Greedy:
the first pick is the best score; each next pick maximises

    (1 - w) · score / best  -  w · min(1, max_sim_to_selected + TYPE_REPEAT_PENALTY · [section type covered])

"Section type" is the excerpt's dominant structural label (repetition group: e.g. both choruses share
one label, verses another, a bridge or drop its own). The small extra term prefers covering distinct
section types when quality is comparable (the coarse ``segment_type`` classifier labels most
non-chorus material VERSE, so it is not used here); it is scaled by ``w`` so ``w = 0`` reproduces pure relevance ranking. Picks
4-5 are optional: kept only when their score is ≥ ``EXTRA_SCORE_RATIO`` × best (as before) and, for
``w > 0``, their similarity to every kept excerpt is < ``REDUNDANT_SIMILARITY``. If fewer than 3
pass the floor, the best remaining non-overlapping candidates fill up and a warning says so.

Set-level choice (Q-101)
------------------------
Greedy MMR alone is path-dependent: on the demo track a small weight (0.2) took a span straddling a
verse and the second chorus as its "different" second pick (its blended mean vector cancels out), which
then left room for the tail of that chorus as the third pick — a MORE redundant set than at ``w = 0``.
Two changes fix this without touching ``w = 0``:

* ``structure`` is a lower bound of ``content`` (shared section material is redundant even when the
  blended acoustic mean hides it);
* for ``w > 0`` greedy MMR is run at every weight of the fixed ``WEIGHT_GRID`` (0, 0.05, ..., 1), and the
  set maximising ``(1 - w)·mean(score/best) - w·mean pairwise similarity`` is returned. The family does
  not depend on ``w``, so the returned set's mean pairwise similarity is non-increasing in ``w``. The
  relevance term is capped at the relevance ranking's mean (a set only exceeds it through fewer picks or
  greedy non-overlap artefacts), which extends the guarantee down to ``w = 0``.
"""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
from soundseed_contracts.enums import SegmentType

GROUP_WEIGHTS = {"timbre": 0.35, "chroma": 0.30, "energy": 0.20, "rhythm": 0.15}
ANCHOR = 0.2  # per-dimension RMS (in σ) below which a descriptor counts as "track average"
LABEL_SIMILARITY = 0.9  # same repetition group, different instance (e.g. chorus 1 vs chorus 2)
CONTENT_ACOUSTIC = 0.7  # acoustic vs structural share of the content similarity
PROXIMITY_TAU_S = 10.0  # adjacent 15 s excerpts (centres 15 s apart) → proximity 0.22
TYPE_REPEAT_PENALTY = 0.2
ENERGY_SD_FLOOR = 0.05
EXTRA_SCORE_RATIO = 0.85
REDUNDANT_SIMILARITY = 0.6  # an optional 4th/5th excerpt this similar to a kept one is dropped (w > 0)
MAX_OVERLAP = 0.25
MAX_RETURN = 5
WEIGHT_GRID = tuple(round(0.05 * k, 2) for k in range(21))  # 0, 0.05, ..., 1.0: fixed MMR family
MIN_RETURN = 3


@dataclass
class UnitFeatures:
    times: np.ndarray  # n+1 unit boundaries (s)
    groups: dict[str, np.ndarray]  # name -> (n, d), track-standardised

    def __post_init__(self) -> None:
        # Duration-weighted prefix sums: units are beats, but the beat tracker can leave long gaps
        # (e.g. a beatless outro becomes one 8 s unit), so every unit counts by its length in seconds.
        self._dt = np.diff(np.asarray(self.times, dtype=np.float64))
        cdt = np.concatenate([[0.0], np.cumsum(self._dt)])
        self._cs: dict[str, tuple[np.ndarray, np.ndarray, np.ndarray]] = {}
        for k, x in self.groups.items():
            x = np.asarray(x, dtype=np.float64)
            wx = x * self._dt[:, None]
            zero = np.zeros((1, x.shape[1]))
            self._cs[k] = (cdt, np.vstack([zero, np.cumsum(wx, axis=0)]), np.vstack([zero, np.cumsum(wx * x, axis=0)]))

    def mean_std(self, group: str, a: float, b: float) -> tuple[np.ndarray, np.ndarray]:
        """Time-weighted mean and standard deviation of a group over [a, b] (partial units pro rata)."""
        cdt, c1, c2 = self._cs[group]
        t = self.times
        n = len(t) - 1

        def prefix(c: np.ndarray, x: float) -> np.ndarray:
            i = int(np.clip(np.searchsorted(t, x, side="right") - 1, 0, n - 1))
            frac = min(1.0, max(0.0, (x - t[i]) / max(self._dt[i], 1e-9)))
            return c[i] + frac * (c[i + 1] - c[i])

        w = float(prefix(cdt[:, None], b)[0] - prefix(cdt[:, None], a)[0])
        if w <= 1e-9:
            i = int(np.clip(np.searchsorted(t, a, side="right") - 1, 0, n - 1))
            row = self.groups[group][i].astype(np.float64)
            return row, np.zeros_like(row)
        mean = (prefix(c1, b) - prefix(c1, a)) / w
        var = np.maximum(0.0, (prefix(c2, b) - prefix(c2, a)) / w - mean * mean)
        return mean, np.sqrt(var)


@dataclass
class Descriptor:
    start: float
    end: float
    vecs: dict[str, np.ndarray] = field(default_factory=dict)
    instance_share: dict[int, float] = field(default_factory=dict)
    label_share: dict[str, float] = field(default_factory=dict)
    energy_mean: float = 0.0
    dominant_section: int = -1
    dominant_label: str = "?"


def _energy_raw(energy: np.ndarray, hop: float, a: float, b: float) -> np.ndarray:
    if len(energy) == 0 or hop <= 0:
        return np.zeros(7)
    i0 = min(int(a / hop), len(energy) - 1)
    i1 = max(i0 + 2, int(np.ceil(b / hop)))
    e = energy[i0:min(i1, len(energy))]
    if len(e) < 2:
        e = np.concatenate([e, e]) if len(e) else np.zeros(2)
    x = np.arange(len(e)) * hop
    slope = float(np.polyfit(x, e, 1)[0]) * 10.0 if len(e) >= 3 else 0.0  # change per 10 s
    contour = np.array([float(np.mean(p)) for p in np.array_split(e, 4) if len(p)] + [0.0] * 4)[:4]
    m = float(np.mean(e))
    return np.concatenate([[m, slope, float(np.percentile(e, 90) - np.percentile(e, 10))], contour - m])


def build_descriptors(ctx, spans: list[tuple[float, float]]) -> list[Descriptor]:
    """Descriptors for each (start, end) span, standardised over this candidate pool."""
    units: UnitFeatures | None = getattr(ctx, "units", None)
    out: list[Descriptor] = []
    for a, b in spans:
        d = Descriptor(start=a, end=b)
        length = max(b - a, 1e-6)
        best_i, best_v = -1, 0.0
        for i, s in enumerate(ctx.sections):
            ov = max(0.0, min(b, s.end_s) - max(a, s.start_s)) / length
            if ov > 0:
                d.instance_share[i] = ov
                d.label_share[s.label] = d.label_share.get(s.label, 0.0) + ov
                if ov > best_v:
                    best_i, best_v = i, ov
        if best_i >= 0:
            d.dominant_section, d.dominant_label = best_i, ctx.sections[best_i].label
        er = _energy_raw(ctx.energy, ctx.energy_hop_s, a, b)
        d.energy_mean = float(er[0])
        d.vecs["energy"] = er
        if units is not None:
            tm, ts = units.mean_std("timbre", a, b)
            d.vecs["timbre"] = np.concatenate([tm, ts])
            d.vecs["chroma"] = units.mean_std("chroma", a, b)[0]
            d.vecs["rhythm"] = units.mean_std("rhythm", a, b)[0]
        out.append(d)
    if not out:
        return out
    # pool-level steps: centre the timbre spread part; standardise energy with a σ floor
    if "timbre" in out[0].vecs:
        half = len(out[0].vecs["timbre"]) // 2
        spread_mu = np.mean([d.vecs["timbre"][half:] for d in out], axis=0)
        for d in out:
            d.vecs["timbre"] = np.concatenate([d.vecs["timbre"][:half], d.vecs["timbre"][half:] - spread_mu])
    E = np.array([d.vecs["energy"] for d in out])
    mu, sd = E.mean(axis=0), np.maximum(E.std(axis=0), ENERGY_SD_FLOOR)
    for d, row in zip(out, E):
        d.vecs["energy"] = (row - mu) / sd
    return out


def anchored_cosine(u: np.ndarray, v: np.ndarray) -> float:
    c = ANCHOR * np.sqrt(len(u))
    num = float(np.dot(u, v)) + c * c
    den = float(np.sqrt((np.dot(u, u) + c * c) * (np.dot(v, v) + c * c)))
    return float(min(1.0, max(0.0, num / den)))


def similarity_parts(x: Descriptor, y: Descriptor) -> dict[str, float]:
    parts: dict[str, float] = {}
    wsum, acc = 0.0, 0.0
    for g, w in GROUP_WEIGHTS.items():
        if g in x.vecs and g in y.vecs:
            parts[g] = anchored_cosine(x.vecs[g], y.vecs[g])
            acc += w * parts[g]
            wsum += w
    parts["acoustic"] = acc / wsum if wsum else 0.0
    inst = sum(min(v, y.instance_share.get(k, 0.0)) for k, v in x.instance_share.items())
    lab = sum(min(v, y.label_share.get(k, 0.0)) for k, v in x.label_share.items())
    parts["structure"] = max(inst, LABEL_SIMILARITY * lab)
    inter = max(0.0, min(x.end, y.end) - max(x.start, y.start))
    union = max(x.end, y.end) - min(x.start, y.start)
    iou = inter / union if union > 0 else 0.0
    dc = abs((x.start + x.end) - (y.start + y.end)) / 2.0
    parts["temporal"] = max(iou, float(np.exp(-dc / PROXIMITY_TAU_S)))
    # Structure is a lower bound: a span that straddles two sections is summarised by one *blended* mean
    # vector, which can cancel out (e.g. 63 % verse + 37 % chorus looks like neither), so its acoustic
    # similarity to a full chorus can be near 0 although a third of it IS chorus material (Q-101).
    blend = CONTENT_ACOUSTIC * parts["acoustic"] + (1 - CONTENT_ACOUSTIC) * parts["structure"]
    content = max(blend, parts["structure"])
    parts["content"] = content
    parts["similarity"] = float(min(1.0, max(0.0, 1.0 - (1.0 - parts["temporal"]) * (1.0 - content))))
    return parts


def similarity(x: Descriptor, y: Descriptor) -> float:
    return similarity_parts(x, y)["similarity"]


# ---------------------------------------------------------------------------- selection
def _fits(c: tuple, chosen: list[tuple]) -> bool:
    return all(
        max(0.0, min(c[2], y) - max(c[1], x)) <= MAX_OVERLAP * min(c[2] - c[1], y - x) + 1e-6
        for _, x, y, *_ in chosen
    )


@dataclass
class Selection:
    picks: list[int]  # indices into the candidate list, best score first
    below_floor: set[int]


class _SimCache:
    """Lazily computed similarity rows (one per picked index), shared by every greedy run."""

    def __init__(self, descs: list[Descriptor]) -> None:
        self.descs = descs
        self.rows: dict[int, dict[int, float]] = {}

    def __call__(self, i: int, j: int) -> float:
        if i == j:
            return 1.0
        a, b = (i, j) if i < j else (j, i)
        row = self.rows.setdefault(a, {})
        if b not in row:
            row[b] = similarity(self.descs[a], self.descs[b])
        return row[b]


def _greedy(scored: list[tuple], descs: list[Descriptor], weight: float, eligible: list[int], best: float,
            sim: _SimCache) -> list[int]:
    """One greedy MMR pass at ``weight`` plus the optional 4th/5th rule (no fill-up)."""
    chosen: list[int] = []
    max_sim = {i: 0.0 for i in eligible}
    labels: set[str] = set()
    while len(chosen) < MAX_RETURN:
        avail = [i for i in eligible if i not in chosen and _fits(scored[i], [scored[j] for j in chosen])]
        if not avail:
            break

        def value(i: int) -> tuple:
            s, a, b, _ = scored[i]
            rel = s / best if best > 0 else 1.0
            seen = descs[i].dominant_label in labels
            pen = min(1.0, max_sim[i] + (TYPE_REPEAT_PENALTY if seen else 0.0)) if chosen else 0.0
            return ((1.0 - weight) * rel - weight * pen, s, -a, -b)

        pick = max(avail, key=value)
        chosen.append(pick)
        labels.add(descs[pick].dominant_label)
        if weight > 0:
            for i in avail:
                if i != pick:
                    max_sim[i] = max(max_sim[i], sim(i, pick))
    kept = chosen[:MIN_RETURN]
    for i in chosen[MIN_RETURN:]:  # optional 4th/5th excerpt: strong AND (when w > 0) not a near-duplicate
        if scored[i][0] < EXTRA_SCORE_RATIO * best:
            continue
        if weight > 0 and max(sim(i, j) for j in kept) >= REDUNDANT_SIMILARITY:
            continue
        kept.append(i)
    return kept


def _fill(scored: list[tuple], kept: list[int]) -> tuple[list[int], set[int]]:
    """Fewer than MIN_RETURN kept: add the best remaining non-overlapping candidates (score order)."""
    kept = list(kept)
    below: set[int] = set()
    for i, c in enumerate(scored):
        if len(kept) >= MIN_RETURN:
            break
        if i in kept or not _fits(c, [scored[j] for j in kept]):
            continue
        kept.append(i)
        below.add(i)
    return kept, below


def set_redundancy(picks: list[int], sim: _SimCache) -> float:
    """Mean pairwise similarity of a selection (0 for fewer than two excerpts)."""
    pairs = [(i, j) for k, i in enumerate(picks) for j in picks[k + 1:]]
    return float(np.mean([sim(i, j) for i, j in pairs])) if pairs else 0.0


def select_mmr(
    scored: list[tuple[float, float, float, SegmentType]],
    descs: list[Descriptor],
    weight: float,
    min_ratio: float,
    warnings: list[str],
) -> Selection:
    """Diversity-aware selection over ``scored`` = [(score, start, end, type)], sorted best first.

    ``weight == 0``: the greedy relevance ranking. ``weight > 0``: greedy MMR is run at every weight of the
    fixed ``WEIGHT_GRID``; among the resulting selections (a family that does not depend on ``weight``) the
    one maximising ``(1 - w)·mean(score/best) - w·mean pairwise similarity`` is returned. Maximising a
    function linear in ``w`` over a fixed family makes the chosen set's mean pairwise similarity
    non-increasing in ``w`` (for w1 < w2 the two optimality inequalities add up to
    (w2 - w1)·(D1 - D2) ≥ 0), which plain greedy MMR does not guarantee (Q-101). Deterministic.
    """
    if not scored:
        return Selection([], set())
    best = scored[0][0]
    floor = min_ratio * best
    eligible = [i for i, c in enumerate(scored) if c[0] >= floor - 1e-9]
    sim = _SimCache(descs)

    def finish(kept: list[int]) -> tuple[list[int], set[int]]:
        kept, below = _fill(scored, kept) if len(kept) < MIN_RETURN else (list(kept), set())
        kept.sort(key=lambda i: (-scored[i][0], scored[i][1]))
        return kept, below

    def rel(picks: list[int]) -> float:
        return float(np.mean([scored[i][0] / best if best > 0 else 1.0 for i in picks])) if picks else 0.0

    base = finish(_greedy(scored, descs, 0.0, eligible, best, sim))
    chosen = base
    if weight > 0:
        family: dict[tuple[int, ...], tuple[list[int], set[int]]] = {tuple(base[0]): base}
        for g in WEIGHT_GRID[1:]:
            cand = finish(_greedy(scored, descs, g, eligible, best, sim))
            family.setdefault(tuple(cand[0]), cand)
        # Relevance is capped at the relevance ranking's own mean: a set can only "beat" it through fewer
        # picks or greedy non-overlap artefacts, which is not a reason to accept more redundancy. With the cap
        # the relevance ranking maximises the relevance term, so no w > 0 returns a set more redundant than
        # w = 0 either (same linear argument as above).
        r0 = rel(base[0])

        def objective(c: tuple[list[int], set[int]]) -> tuple:
            d = set_redundancy(c[0], sim)
            r = min(rel(c[0]), r0)
            return (round((1.0 - weight) * r - weight * d, 12), -d, rel(c[0]))

        chosen = max(family.values(), key=objective)  # ties: less redundant, more relevant, grid order
    kept, below = chosen
    if below:
        warnings.append(
            f"Only {len(kept) - len(below)} excerpt(s) scored at least {min_ratio:.0%} of the best "
            f"excerpt; {len(below)} lower-scoring excerpt(s) were added because at least {MIN_RETURN} are "
            "proposed when they fit."
        )
    if len(kept) < MIN_RETURN:
        warnings.append(f"Only {len(kept)} non-overlapping excerpt(s) fit in this track.")
    return Selection(kept, below)


def distinctiveness(descs: list[Descriptor]) -> list[tuple[float, int | None, dict[str, float] | None]]:
    """For each selected descriptor: (1 - max similarity to the others, index of that other, parts)."""
    out = []
    for i, d in enumerate(descs):
        best_j, best_p = None, None
        for j, e in enumerate(descs):
            if j == i:
                continue
            p = similarity_parts(d, e)
            if best_p is None or p["similarity"] > best_p["similarity"]:
                best_j, best_p = j, p
        out.append((1.0 - best_p["similarity"] if best_p else 1.0, best_j, best_p))
    return out


def mean_pairwise_similarity(descs: list[Descriptor], key: str = "acoustic") -> float:
    vals = [similarity_parts(a, b)[key] for i, a in enumerate(descs) for b in descs[i + 1:]]
    return float(np.mean(vals)) if vals else 0.0
