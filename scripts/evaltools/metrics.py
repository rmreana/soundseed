"""Pure evaluation metrics on time spans (seconds). No audio, no engine imports; deterministic.

Definitions follow ``docs/research/music-structure-and-encoding.md`` §5.1 and §2.1 (hit-rate
tolerances 0.5 s / 3 s; chorus F1 as in Wang, Hung & Smith 2022 [5]) and
``docs/research/catchiness-and-memorability.md`` §5.5 (agreement with human picks; human-human
agreement first, as the ceiling). Full definitions: ``docs/research/EVALUATION.md``.
"""
from __future__ import annotations

from collections.abc import Iterable, Sequence

Span = tuple[float, float]

HIT_MIN_SHARE = 0.5  # an excerpt "hits" when >= 50 % of ITS OWN length lies inside ground-truth best parts
BOUNDARY_WINDOWS = (0.5, 3.0)  # §2.1: the two standard hit-rate tolerances
PWF_FRAME_S = 0.1


def merge(spans: Iterable[Span]) -> list[Span]:
    """Union of spans as sorted, non-overlapping spans (touching spans are joined)."""
    out: list[list[float]] = []
    for a, b in sorted((float(a), float(b)) for a, b in spans if b > a):
        if out and a <= out[-1][1]:
            out[-1][1] = max(out[-1][1], b)
        else:
            out.append([a, b])
    return [(a, b) for a, b in out]


def overlap(a: Span, b: Span) -> float:
    return max(0.0, min(a[1], b[1]) - max(a[0], b[0]))


def covered(span: Span, truth: Sequence[Span]) -> float:
    """Seconds of ``span`` that lie inside the union of ``truth``."""
    return sum(overlap(span, t) for t in merge(truth))


def is_hit(excerpt: Span, best_parts: Sequence[Span], min_share: float = HIT_MIN_SHARE) -> bool:
    length = excerpt[1] - excerpt[0]
    if length <= 0 or not best_parts:
        return False
    return covered(excerpt, best_parts) >= min_share * length - 1e-9


def hit_at_k(ranked: Sequence[Span], best_parts: Sequence[Span], k: int) -> float | None:
    """1.0 if any of the top-``k`` excerpts hits, else 0.0; None when there is no ground truth."""
    if not best_parts:
        return None
    return 1.0 if any(is_hit(e, best_parts) for e in ranked[:k]) else 0.0


def interval_f1(pred: Sequence[Span], truth: Sequence[Span]) -> dict[str, float] | None:
    """Time-weighted precision/recall/F1 of a binary labelling (e.g. "is chorus").

    Equivalent to frame-wise CF1 with infinitely small frames. None when the truth is empty
    (the metric is undefined for songs without an annotated chorus).
    """
    t = merge(truth)
    if not t:
        return None
    p = merge(pred)
    inter = sum(overlap(x, y) for x in p for y in t)
    tp_len, t_len = sum(b - a for a, b in p), sum(b - a for a, b in t)
    precision = inter / tp_len if tp_len > 0 else 0.0
    recall = inter / t_len
    f1 = 2 * precision * recall / (precision + recall) if precision + recall > 0 else 0.0
    return {"precision": precision, "recall": recall, "f1": f1}


def internal_boundaries(sections: Sequence[Span], duration: float, edge_s: float = 0.25) -> list[float]:
    """Section boundaries excluding the track start and end (standard practice: trivial boundaries are
    not counted). Starts and ends are both used so a gap between sections yields two boundaries."""
    pts = sorted({round(float(x), 3) for s in sections for x in s})
    return [p for p in pts if edge_s < p < duration - edge_s]


def _max_matching(est: Sequence[float], ref: Sequence[float], window: float) -> int:
    """Size of a maximum one-to-one matching with |e - r| <= window (Kuhn's augmenting paths)."""
    adj = [[j for j, r in enumerate(ref) if abs(e - r) <= window + 1e-9] for e in est]
    match_r: dict[int, int] = {}

    def augment(i: int, seen: set[int]) -> bool:
        for j in adj[i]:
            if j in seen:
                continue
            seen.add(j)
            if j not in match_r or augment(match_r[j], seen):
                match_r[j] = i
                return True
        return False

    return sum(1 for i in range(len(est)) if augment(i, set()))


def boundary_f(est: Sequence[float], ref: Sequence[float], window: float) -> float | None:
    """Boundary hit-rate F-measure (one-to-one matching within ±window). None if ``ref`` is empty."""
    if not ref:
        return None
    if not est:
        return 0.0
    hits = _max_matching(sorted(est), sorted(ref), window)
    p, r = hits / len(est), hits / len(ref)
    return 2 * p * r / (p + r) if p + r > 0 else 0.0


def _frame_labels(sections: Sequence[tuple[float, float, str]], n: int, frame: float) -> list[str]:
    labels = ["\x00none"] * n
    for a, b, lab in sections:
        for i in range(max(0, round(a / frame)), min(n, round(b / frame))):
            labels[i] = lab
    return labels


def pairwise_f(est: Sequence[tuple[float, float, str]], ref: Sequence[tuple[float, float, str]],
               duration: float, frame: float = PWF_FRAME_S) -> float | None:
    """Pairwise clustering F (Levy & Sandler; "PWF" in §2.1): over all frame pairs, precision = share of
    pairs the estimate puts in the same label that the reference also does; recall the converse."""
    n = round(duration / frame)
    if n < 2 or not ref:
        return None
    e, r = _frame_labels(est, n, frame), _frame_labels(ref, n, frame)

    def pairs(counts: dict) -> int:
        return sum(c * (c - 1) // 2 for c in counts.values())

    ce: dict[str, int] = {}
    cr: dict[str, int] = {}
    cj: dict[tuple[str, str], int] = {}
    for x, y in zip(e, r):
        ce[x] = ce.get(x, 0) + 1
        cr[y] = cr.get(y, 0) + 1
        cj[(x, y)] = cj.get((x, y), 0) + 1
    pe, pr, pj = pairs(ce), pairs(cr), pairs(cj)
    if pe == 0 or pr == 0:
        return 0.0
    p, rc = pj / pe, pj / pr
    return 2 * p * rc / (p + rc) if p + rc > 0 else 0.0


def start_error(start: float, truth_starts: Sequence[float]) -> float | None:
    """Absolute distance (s) from an excerpt start to the nearest ground-truth section start."""
    if not truth_starts:
        return None
    return min(abs(start - t) for t in truth_starts)


def mean(values: Iterable[float | None]) -> float | None:
    vals = [v for v in values if v is not None]
    return sum(vals) / len(vals) if vals else None


def annotator_agreement(picks_by_annotator: dict[str, Sequence[Span]]) -> dict[str, float | int | None]:
    """Human-human agreement, the ceiling for any automatic score (§5.5 of the catchiness report).

    For every ordered pair (A, B) of different annotators:
    * ``hit1``: A's FIRST pick (rank 1) hits B's picks (same ≥ 50 % rule as the engine's hit@1);
    * ``hit_any``: any of A's picks hits B's picks (analogue of hit@k with k = A's pick count);
    * ``start_diff_s``: |start of A's first pick - nearest start among B's picks|.
    Values are means over ordered pairs. None with fewer than two annotators.
    """
    ids = [a for a, p in picks_by_annotator.items() if p]
    if len(ids) < 2:
        return {"n_annotators": len(ids), "hit1": None, "hit_any": None, "start_diff_s": None}
    h1, ha, sd = [], [], []
    for a in ids:
        for b in ids:
            if a == b:
                continue
            pa, pb = list(picks_by_annotator[a]), list(picks_by_annotator[b])
            h1.append(1.0 if is_hit(pa[0], pb) else 0.0)
            ha.append(1.0 if any(is_hit(x, pb) for x in pa) else 0.0)
            sd.append(start_error(pa[0][0], [x[0] for x in pb]))
    return {"n_annotators": len(ids), "hit1": mean(h1), "hit_any": mean(ha), "start_diff_s": mean(sd)}
