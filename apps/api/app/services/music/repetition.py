"""Beat-synchronous repetition analysis: key-shift-invariant, path-enhanced self-similarity.

Evidence base: `docs/research/music-structure-and-encoding.md` §2.1-2.2, §3, §5.2-5.3 —
* self-similarity with path enhancement, Foote novelty, Serrà structure features and the Müller fitness
  measure are the classical, dependency-free forms of what the engine did with mean-vector clustering
  (§1.4, §3 table rows 1-4);
* modulated (key-shifted) last choruses are handled by comparing chroma under all 12 circular shifts, as
  Goto's RefraiD (80/100 RWC-Pop choruses found) and Müller do (§2.2, §4 "Within the current stack");
* boundaries: the brief asks to keep the better of novelty/structure-feature boundaries and the round-1
  agglomerative segmentation *by measured result* — see ``segmenter_comparison`` in the round-6 report and
  ``BOUNDARY_METHOD`` below.

Everything here is computed once in ``analyze`` from audio. Scoring (``segments.py``) only sees the stored
result of it: section boundaries, repetition groups (which sections are copies of each other, including
transposed copies) and ``section_change`` transitions whose strength is the novelty at that boundary.

Units are beats (or a 0.5 s grid without a usable beat), aggregated 2:1 when a track has more than
``MAX_UNITS`` of them, so every matrix is at most ``MAX_UNITS``² (≈ 2.6 MB per float32 matrix).
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
from scipy.cluster.hierarchy import fcluster, linkage
from scipy.ndimage import gaussian_filter1d

MAX_UNITS = 800
PATH_LEN = 8  # diagonal smoothing length in units (≈ 2 bars of 4/4): path enhancement
CHROMA_WEIGHT = 0.6  # harmony vs timbre in the self-similarity (timbre is not transposed)
TIMBRE_ANCHOR = 0.5
NOVELTY_KERNEL = 16  # checkerboard kernel width in units (≈ 4 bars)
GROUP_SIMILARITY = 0.81  # calibrated on the synthetic ground truth (see report): same ≥ 0.825, different ≤ 0.80
MIN_PATH = 4  # sections shorter than this (units) are compared by their mean features instead
ALIGN_SLACK = 2  # ± units of start misalignment tolerated when matching two sections


@dataclass
class Repetition:
    s_inv: np.ndarray  # (n, n) path-enhanced, transposition-invariant similarity (-1..1)
    s_plain: np.ndarray  # (n, n) unsmoothed similarity, no shift (for novelty / homogeneity)
    shift: np.ndarray  # (n, n) int8 chroma shift that maximised s_inv
    novelty: np.ndarray  # (n,) 0..1 checkerboard novelty on s_plain (NOVELTY_KERNEL)
    factor: int  # units per matrix row (1, or 2 when aggregated)


def _center_norm(x: np.ndarray) -> np.ndarray:
    """Row-centre then L2-normalise (rows = units). Centred chroma makes the cosine exactly shift-invariant."""
    x = x - x.mean(axis=1, keepdims=True)
    return x / (np.linalg.norm(x, axis=1, keepdims=True) + 1e-9)


def _anchored_norm(x: np.ndarray) -> np.ndarray:
    """Append a constant TIMBRE_ANCHOR·√d to track-standardised rows, then L2-normalise. Two near-average
    units count as similar (a plain cosine of two near-zero vectors is noise), while a distinctive unit
    (e.g. a loud chorus in a mostly quiet song) stays dissimilar to average ones."""
    c = np.full((len(x), 1), TIMBRE_ANCHOR * np.sqrt(x.shape[1]))
    x = np.hstack([x, c])
    return x / (np.linalg.norm(x, axis=1, keepdims=True) + 1e-9)


def _diag_smooth(s: np.ndarray, length: int) -> np.ndarray:
    """Forward mean along the main-diagonal direction: out[i, j] = mean_l s[i+l, j+l] (path enhancement)."""
    n = s.shape[0]
    acc = np.zeros_like(s)
    cnt = np.zeros_like(s)
    for k in range(length):
        if k >= n:
            break
        acc[: n - k, : n - k] += s[k:, k:]
        cnt[: n - k, : n - k] += 1.0
    return acc / np.maximum(cnt, 1.0)


def _aggregate(x: np.ndarray, factor: int) -> np.ndarray:
    if factor == 1:
        return x
    n = (len(x) // factor) * factor
    head = x[:n].reshape(-1, factor, x.shape[1]).mean(axis=1)
    return np.vstack([head, x[n:].mean(axis=0, keepdims=True)]) if n < len(x) else head


def analyse(chroma_units: np.ndarray, timbre_units: np.ndarray) -> Repetition:
    """chroma_units (n, 12) raw beat-synchronous chroma, timbre_units (n, d) track-standardised timbre."""
    n0 = len(chroma_units)
    factor = 1 if n0 <= MAX_UNITS else int(np.ceil(n0 / MAX_UNITS))
    c = _center_norm(_aggregate(np.asarray(chroma_units, dtype=np.float64), factor)).astype(np.float32)
    t = _anchored_norm(_aggregate(np.asarray(timbre_units, dtype=np.float64), factor)).astype(np.float32)
    tt = t @ t.T
    s_plain = CHROMA_WEIGHT * (c @ c.T) + (1 - CHROMA_WEIGHT) * tt
    best = np.full_like(tt, -np.inf)
    shift = np.zeros(tt.shape, dtype=np.int8)
    for k in range(12):  # transposition-invariant: smooth each shift's matrix, then take the max
        sk = _diag_smooth(CHROMA_WEIGHT * (c @ np.roll(c, k, axis=1).T) + (1 - CHROMA_WEIGHT) * tt, PATH_LEN)
        better = sk > best
        best[better] = sk[better]
        shift[better] = k
    return Repetition(s_inv=best, s_plain=s_plain, shift=shift, novelty=novelty(s_plain), factor=factor)


def novelty(s: np.ndarray, width: int = NOVELTY_KERNEL) -> np.ndarray:
    """Foote checkerboard novelty (Gaussian-tapered kernel), scaled to 0..1."""
    n = s.shape[0]
    half = max(2, width // 2)
    if n < 2 * half + 1:
        return np.zeros(n)
    ax = np.arange(-half, half) + 0.5
    g = np.exp(-0.5 * (ax / (0.5 * half)) ** 2)
    kern = np.outer(g, g) * np.sign(ax)[:, None] * np.sign(ax)[None, :]
    pad = np.pad(s, half, mode="edge")
    out = np.zeros(n)
    for i in range(n):
        out[i] = float(np.sum(kern * pad[i: i + 2 * half, i: i + 2 * half]))
    out = np.maximum(out, 0.0)
    top = float(np.max(out))
    return out / top if top > 1e-9 else out


def peaks(nov: np.ndarray, min_gap: int, rel: float = 0.15) -> list[int]:
    """Local maxima of a novelty curve, at least ``min_gap`` units apart, above ``rel`` × max (greedy by height)."""
    n = len(nov)
    if n < 3:
        return []
    sm = gaussian_filter1d(nov, 1.0)
    cand = [i for i in range(1, n - 1) if sm[i] >= sm[i - 1] and sm[i] > sm[i + 1] and sm[i] >= rel]
    cand.sort(key=lambda i: (-sm[i], i))
    chosen: list[int] = []
    for i in cand:
        if all(abs(i - j) >= min_gap for j in chosen):
            chosen.append(i)
    return sorted(chosen)


def section_similarity(rep: Repetition, a0: int, a1: int, b0: int, b1: int) -> tuple[float, int]:
    """Path similarity of two sections given in *original* units: mean of the transposition-invariant
    similarity along the aligned diagonal (starts aligned within ±ALIGN_SLACK), and the chroma shift used.

    The diagonal is read from per-shift smoothed matrices, so a transposed repeat (constant shift along
    the path) scores like an exact repeat while chance per-cell maxima are averaged out.
    """
    f = rep.factor
    a0, a1, b0, b1 = a0 // f, max(a0 // f + 1, a1 // f), b0 // f, max(b0 // f + 1, b1 // f)
    n = rep.s_inv.shape[0]
    length = min(a1 - a0, b1 - b0)
    if length <= 0:
        return 0.0, 0
    best, best_k = -1.0, 0
    for d in range(-ALIGN_SLACK, ALIGN_SLACK + 1):
        j0 = b0 + d
        if j0 < 0 or j0 + length > n or a0 + length > n or abs(j0 - a0) < length:
            continue  # out of range, or the window would overlap itself (trivial self-match)
        ii = np.arange(a0, a0 + length)
        jj = np.arange(j0, j0 + length)
        # sample the smoothed diagonal every PATH_LEN/2 units (each value already averages PATH_LEN cells)
        step = max(1, PATH_LEN // 2)
        vals = rep.s_inv[ii[::step], jj[::step]]
        ks = rep.shift[ii[::step], jj[::step]]
        k = int(np.bincount(ks.astype(int), minlength=12).argmax())  # dominant shift along the path
        v = float(np.mean(vals))
        if v > best:
            best, best_k = v, k
    return best, best_k


def group_sections(rep: Repetition, spans: list[tuple[int, int]], cos_dist: np.ndarray,
                   cos_threshold: float, combine: bool = True) -> np.ndarray:
    """Repetition groups (1-based cluster ids) of sections given as unit spans.

    Each pair gets a normalised distance where 1.0 is the "repeat" threshold:
    * ``path``   = (1 − path similarity) / (1 − GROUP_SIMILARITY): aligned, transposition-invariant;
    * ``cosine`` = mean-feature cosine distance / ``cos_threshold`` (the round-1 grouping).
    With ``combine`` the pair distance is the smaller of the two (either kind of evidence makes a repeat:
    the mean-feature test is robust to boundary errors, the path test finds key-shifted repeats); without
    it only the path test is used. Sections shorter than MIN_PATH units (e.g. a beatless intro the beat
    tracker left as one long unit) use the cosine test only: a 1-3 cell path is not evidence.
    Average linkage, cut at 1.0.
    """
    m = len(spans)
    if m < 2:
        return np.ones(m, dtype=int)
    dist = np.zeros((m, m))
    for i in range(m):
        for j in range(i + 1, m):
            d_cos = float(cos_dist[i, j]) / cos_threshold
            if min(spans[i][1] - spans[i][0], spans[j][1] - spans[j][0]) < MIN_PATH * rep.factor:
                d = d_cos
            else:
                s1, _ = section_similarity(rep, *spans[i], *spans[j])
                s2, _ = section_similarity(rep, *spans[j], *spans[i])
                d_path = (1.0 - max(s1, s2)) / (1.0 - GROUP_SIMILARITY)
                d = min(d_cos, d_path) if combine else d_path
            dist[i, j] = dist[j, i] = d
    iu = np.triu_indices(m, 1)
    return fcluster(linkage(dist[iu], method="average"), t=1.0, criterion="distance")
