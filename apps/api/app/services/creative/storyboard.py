"""Scene timing: contiguous scenes from 0, boundaries snapped to beats inside the segment."""
from __future__ import annotations

import bisect
import math

from soundseed_contracts.models import MIN_SCENE_S, SegmentCandidate

MIN_SCENES = 3
MAX_SCENES_PER_CONCEPT = 8
MIN_TOTAL_S = 5.0
TARGET_MIN_SCENE_S = 1.0  # aim for scenes of at least 1 s; never below the contract minimum


def storyboard_total(segment: SegmentCandidate, format_max_s: float) -> float:
    """total = min(segment duration, format max); both are >= 5 s by contract / library validation.
    Rounded down to the millisecond so it never exceeds the segment."""
    seg_d = segment.end_s - segment.start_s
    total = min(seg_d, max(format_max_s, MIN_TOTAL_S))
    return math.floor(total * 1000) / 1000


def scene_count(requested: int, total: float) -> int:
    n = max(MIN_SCENES, min(MAX_SCENES_PER_CONCEPT, requested))
    return max(MIN_SCENES, min(n, int(total // TARGET_MIN_SCENE_S)))


def scene_boundaries(total: float, n: int, beats_abs: list[float], segment_start: float) -> list[tuple[float, float]]:
    """Split [0, total] into n contiguous scenes. Internal boundaries snap to the nearest beat (relative
    to segment start) within a third of a scene length, keeping every scene >= MIN_SCENE_S."""
    rel_beats = sorted(b - segment_start for b in beats_abs if 0.0 < b - segment_start < total)
    ideal = total / n
    min_len = max(MIN_SCENE_S, min(TARGET_MIN_SCENE_S, ideal * 0.5))
    window = ideal / 3.0
    bounds = [0.0]
    for k in range(1, n):
        target = ideal * k
        chosen = target
        if rel_beats:
            i = bisect.bisect_left(rel_beats, target)
            near = [rel_beats[j] for j in (i - 1, i) if 0 <= j < len(rel_beats)]
            best = min(near, key=lambda b: abs(b - target))
            if abs(best - target) <= window:
                chosen = best
        lo = bounds[-1] + min_len
        hi = total - min_len * (n - k)
        if not (lo <= chosen <= hi):
            chosen = min(max(target, lo), hi)
        bounds.append(round(chosen, 3))
    bounds.append(round(total, 3))
    return [(bounds[i], bounds[i + 1]) for i in range(n)]
