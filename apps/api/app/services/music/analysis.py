"""Feature extraction and structural analysis (librosa + numpy, deterministic).

Pipeline (all on mono 22.05 kHz audio, hop 512 ≈ 23 ms):
1. Beat tracking (`librosa.beat.beat_track`) → BPM, beat times; confidence = beat-interval regularity
   × pulse salience (onset strength on beats vs. overall).
2. Onsets, RMS energy envelope (≤ 1200 points, normalised to the track maximum), waveform peaks.
3. Structure: beat-synchronous chroma + MFCC + loudness, z-scored, over-segmented with temporally
   constrained agglomerative clustering (`librosa.segment.agglomerative`), then adjacent near-identical
   pieces are merged. Round 6: sections are grouped into repetition groups (labelled A, B, C… by first
   appearance) when EITHER their mean features are close (round-1 cosine test) OR their aligned,
   path-enhanced, transposition-invariant self-similarity is high (``repetition.py``) — this finds
   key-shifted (modulated) repeats. Novelty-peak boundaries were measured as an alternative and kept
   off (``BOUNDARY_METHOD``; numbers in ``docs/agent-reports/music-engine-4-round6.md``).
4. Chorus candidates: sections of repeated groups whose energy is high relative to the track.
5. Transitions: section changes, each placed on the strongest novelty peak within ±``SNAP_UNITS`` beats
   of the section boundary (strength = that novelty), + energy rises/drops on a smoothed envelope.
6. Mood descriptors: rule-based on tempo, loudness, onset density, brightness and major/minor
   key-profile correlation. These are heuristic labels, not emotion recognition.
7. Affect estimates for colour (round 6): ``arousal`` 0..1 from loudness, onset density, tempo and spectral
   flux; ``valence`` −1..1 from a major/minor key-profile contrast scaled by key clarity — a WEAK proxy.
8. Vocal activity (round 6, ``vocal.py``): estimated singing-voice curve on the energy hop grid.
"""
from __future__ import annotations

from dataclasses import dataclass, field

import librosa
import numpy as np
from scipy.cluster.hierarchy import fcluster, linkage
from scipy.ndimage import uniform_filter1d
from soundseed_contracts.models import Section, Transition

from . import repetition, vocal

SR = 22050
HOP = 512
FRAME_S = HOP / SR
MAX_ENERGY_POINTS = 1200
MAX_PEAKS = 2000
MAX_BEATS = 5000
MAX_ONSETS = 5000
MAX_SECTIONS = 64
MAX_CHORUS = 16
MAX_TRANSITIONS = 128
SILENCE_PEAK = 1e-3  # ≈ -60 dBFS
GROUP_DISTANCE = 0.35  # cosine distance under which two sections count as repeats
MIN_SECTION_S = 4.0
BOUNDARY_METHOD = "agglomerative"  # or "novelty"; chosen by measurement (see report)
GROUPING = "both"  # "path" | "cosine" (round 1) | "both"; chosen by measurement
NOVELTY_PEAK_REL = 0.15
SNAP_UNITS = 4  # ± units (beats) = one 4/4 bar searched for the novelty peak that places a section change


@dataclass
class Features:
    duration_s: float
    bpm: float = 0.0
    bpm_confidence: float = 0.0
    beats: np.ndarray = field(default_factory=lambda: np.zeros(0))
    onsets: np.ndarray = field(default_factory=lambda: np.zeros(0))
    energy: np.ndarray = field(default_factory=lambda: np.zeros(0))
    energy_hop_s: float = FRAME_S
    peaks: np.ndarray = field(default_factory=lambda: np.zeros(0))
    sections: list[Section] = field(default_factory=list)
    chorus: list[Section] = field(default_factory=list)
    transitions: list[Transition] = field(default_factory=list)
    moods: list[str] = field(default_factory=list)
    energy_level: str = "low"
    warnings: list[str] = field(default_factory=list)
    silent: bool = False
    # Per analysis unit (beat, or 0.5 s grid) descriptors for excerpt diversity (not part of the contract):
    # unit_times = n+1 boundaries in seconds, unit_groups = {group: (n, d) float32, z-scored over the track}.
    unit_times: np.ndarray | None = None
    unit_groups: dict[str, np.ndarray] | None = None
    centroid_mean: float | None = None
    flux_mean: float = 0.0  # mean onset strength (spectral flux) over the track
    arousal: float | None = None
    valence: float | None = None
    vocal: np.ndarray = field(default_factory=lambda: np.zeros(0))  # 0..1 on the energy grid
    vocal_share: float = 0.0


# ---------------------------------------------------------------------------- helpers
def _clip01(x: float) -> float:
    return float(min(1.0, max(0.0, x)))


def _block_reduce(x: np.ndarray, n_out: int, how: str) -> np.ndarray:
    if len(x) == 0:
        return np.zeros(0)
    n_out = max(1, min(n_out, len(x)))
    edges = np.linspace(0, len(x), n_out + 1).astype(int)
    f = np.max if how == "max" else np.mean
    return np.array([f(x[edges[i]: max(edges[i + 1], edges[i] + 1)]) for i in range(n_out)])


def _cap_sorted(times: np.ndarray, strengths: np.ndarray | None, cap: int) -> np.ndarray:
    if len(times) <= cap:
        return times
    if strengths is None:
        idx = np.linspace(0, len(times) - 1, cap).astype(int)
    else:
        idx = np.sort(np.argsort(-strengths, kind="stable")[:cap])
    return times[idx]


# ---------------------------------------------------------------------------- stages
def rhythm(y: np.ndarray, f: Features) -> np.ndarray:
    """Beat tracking + onsets. Returns the onset-strength envelope."""
    env = librosa.onset.onset_strength(y=y, sr=SR, hop_length=HOP)
    tempo, beat_frames = librosa.beat.beat_track(onset_envelope=env, sr=SR, hop_length=HOP, units="frames")
    bpm = float(np.atleast_1d(tempo)[0]) if np.size(tempo) else 0.0
    beat_frames = np.asarray(beat_frames, dtype=int)
    beats = librosa.frames_to_time(beat_frames, sr=SR, hop_length=HOP)
    beats = beats[(beats >= 0) & (beats <= f.duration_s)]
    if len(beats) > MAX_BEATS:
        beats = beats[:MAX_BEATS]
        f.warnings.append("Beat list truncated to the contract maximum.")
    if len(beats) >= 4 and bpm > 0:
        ibi = np.diff(beats)
        regularity = _clip01(1.0 - 4.0 * float(np.std(ibi) / (np.mean(ibi) + 1e-9)))
        on_beat = float(np.mean(env[np.clip(beat_frames[: len(beats)], 0, len(env) - 1)]))
        salience = _clip01((on_beat / (float(np.mean(env)) + 1e-9) - 1.0) / 2.0)
        f.bpm_confidence = round(0.5 * regularity + 0.5 * salience, 3)
        # Refine the frame-quantised tempo with a least-squares fit of beat time vs. beat index
        # over the regular part of the beat sequence (beats within ±25 % of the median interval).
        med = float(np.median(ibi))
        reg = np.abs(ibi - med) <= 0.25 * med
        if np.sum(reg) >= 8:
            idx = np.concatenate([[0], np.cumsum(np.maximum(1, np.round(ibi / med)))])
            slope = float(np.polyfit(idx, beats, 1)[0])
            if slope > 0 and abs(60.0 / slope - bpm) <= 0.1 * bpm:
                bpm = 60.0 / slope
        f.bpm = round(min(bpm, 400.0), 2)
        f.beats = beats
        if f.bpm < 70 or f.bpm > 180:
            f.warnings.append(
                f"Estimated tempo {f.bpm:.0f} BPM may be half or double the perceived tempo."
            )
        if f.bpm_confidence < 0.3:
            f.warnings.append("Beat detection confidence is low; beat-snapping may be imprecise.")
    else:
        f.warnings.append("No stable beat detected; excerpts are aligned to a fixed time grid.")

    on_frames = librosa.onset.onset_detect(onset_envelope=env, sr=SR, hop_length=HOP, units="frames")
    on_frames = np.asarray(on_frames, dtype=int)
    onsets = librosa.frames_to_time(on_frames, sr=SR, hop_length=HOP)
    strengths = env[np.clip(on_frames, 0, len(env) - 1)] if len(env) else None
    f.onsets = _cap_sorted(onsets, strengths, MAX_ONSETS)
    return env


def envelope(y: np.ndarray, f: Features) -> np.ndarray:
    """RMS envelope (≤1200 points, 0..1) and waveform peaks (≤2000, 0..1). Returns frame RMS."""
    rms = librosa.feature.rms(y=y, frame_length=2048, hop_length=HOP)[0].astype(np.float64)
    n_out = min(MAX_ENERGY_POINTS, len(rms))
    energy = _block_reduce(rms, n_out, "mean")
    top = float(np.max(energy)) if len(energy) else 0.0
    f.energy = energy / top if top > 1e-9 else np.zeros_like(energy)
    f.energy_hop_s = f.duration_s / max(1, len(energy))
    peaks = _block_reduce(np.abs(y), MAX_PEAKS, "max")
    pk = float(np.max(peaks)) if len(peaks) else 0.0
    f.peaks = peaks / pk if pk > 1e-9 else np.zeros_like(peaks)
    return rms


def _sync_grid(f: Features, n_frames: int) -> np.ndarray:
    """Frame indices delimiting analysis units: beats, or a 0.5 s grid without a usable beat."""
    if len(f.beats) >= 8:
        idx = librosa.time_to_frames(f.beats, sr=SR, hop_length=HOP)
    else:
        idx = np.arange(0, n_frames, max(1, round(0.5 / FRAME_S)))
    idx = np.unique(np.clip(idx, 0, n_frames - 1))
    if idx[0] != 0:
        idx = np.concatenate([[0], idx])
    return idx


def structure(y: np.ndarray, rms: np.ndarray, f: Features, onset_env: np.ndarray | None = None) -> np.ndarray:
    """Sections, repetition groups, chorus candidates. Returns the track-mean chroma (for key)."""
    chroma = librosa.feature.chroma_stft(y=y, sr=SR, hop_length=HOP)
    mfcc = librosa.feature.mfcc(y=y, sr=SR, hop_length=HOP, n_mfcc=13)
    n = min(chroma.shape[1], mfcc.shape[1], len(rms))
    loud = librosa.amplitude_to_db(rms[:n] + 1e-6, ref=1.0)[None, :]
    feats = np.vstack([chroma[:, :n], mfcc[1:, :n], loud / 10.0])
    grid = _sync_grid(f, n)
    sync = librosa.util.sync(feats, grid, aggregate=np.mean, pad=True)  # (d, units)
    mu, sd = sync.mean(axis=1, keepdims=True), sync.std(axis=1, keepdims=True) + 1e-6
    z = (sync - mu) / sd
    # Harmony changes every bar inside a section; smooth chroma over ~4 bars (15 units, odd = centred) so the
    # clustering follows section-level changes. Timbre/loudness keep sharp edges (3-unit smoothing).
    z[:12] = uniform_filter1d(z[:12], size=15, axis=1, mode="nearest")
    z[12:] = uniform_filter1d(z[12:], size=3, axis=1, mode="nearest")
    unit_times = np.append(librosa.frames_to_time(grid, sr=SR, hop_length=HOP), f.duration_s)
    unit_times[0] = 0.0
    n_units = z.shape[1]
    unit_descriptors(y, chroma[:, :n], mfcc[:, :n], onset_env, grid, unit_times, f)

    rep = None
    if n_units >= 8:
        c_raw = librosa.util.sync(chroma[:, :n], grid, aggregate=np.mean, pad=True).T[:n_units]
        rep = repetition.analyse(c_raw, z[12:].T)
    if BOUNDARY_METHOD == "novelty" and rep is not None:
        min_gap = max(2, round(MIN_SECTION_S / max(float(np.median(np.diff(unit_times))), 1e-3) / rep.factor))
        bounds = [p * rep.factor for p in repetition.peaks(rep.novelty, min_gap, NOVELTY_PEAK_REL)]
    else:
        k = int(np.clip(round(f.duration_s / 10.0), 2, 48))
        k = min(k, max(1, n_units // 2))
        bounds = list(librosa.segment.agglomerative(z, k)) if k >= 2 else [0]
    bounds = sorted({int(b) for b in bounds if 0 <= int(b) < n_units} | {0})
    pieces = [(bounds[i], bounds[i + 1] if i + 1 < len(bounds) else n_units) for i in range(len(bounds))]
    pieces = [p for p in pieces if p[1] > p[0]]

    def vec(a: int, b: int) -> np.ndarray:
        seg = z[:, a:b]
        return np.concatenate([seg.mean(axis=1), 0.5 * seg.std(axis=1)])

    def cosd(u: np.ndarray, v: np.ndarray) -> float:
        return float(1.0 - np.dot(u, v) / (np.linalg.norm(u) * np.linalg.norm(v) + 1e-9))

    # 1) absorb pieces shorter than MIN_SECTION_S into their more similar neighbour
    merged: list[list[int]] = [list(p) for p in pieces]
    while len(merged) > 1:
        lens = [unit_times[b] - unit_times[a] for a, b in merged]
        i = int(np.argmin(lens))
        if lens[i] >= MIN_SECTION_S:
            break
        if i == 0:
            j = 1
        elif i == len(merged) - 1:
            j = i - 1
        else:
            v = vec(*merged[i])
            j = i - 1 if cosd(vec(*merged[i - 1]), v) <= cosd(vec(*merged[i + 1]), v) else i + 1
        lo, hi = min(i, j), max(i, j)
        merged[lo] = [merged[lo][0], merged[hi][1]]
        del merged[hi]
    # 2) merge adjacent near-identical pieces (over-segmentation of one section)
    out: list[list[int]] = []
    for a, b in merged:
        if out and cosd(vec(*out[-1]), vec(a, b)) < GROUP_DISTANCE * 0.5:
            out[-1][1] = b
        else:
            out.append([a, b])
    merged = out[:MAX_SECTIONS]
    merged[-1][1] = n_units

    vecs = np.array([vec(a, b) for a, b in merged])
    if len(merged) < 2:
        groups = np.array([1])
    elif GROUPING in ("path", "both") and rep is not None:
        cd = np.array([[cosd(u, v) for v in vecs] for u in vecs])
        groups = repetition.group_sections(rep, [(a, b) for a, b in merged], cd, GROUP_DISTANCE,
                                           combine=GROUPING == "both")
    else:
        groups = fcluster(linkage(vecs, method="average", metric="cosine"), t=GROUP_DISTANCE, criterion="distance")
    # relabel groups by first appearance: A, B, C…
    order: dict[int, int] = {}
    for g in groups:
        order.setdefault(int(g), len(order))
    counts = {g: int(np.sum(groups == g)) for g in set(groups.tolist())}

    sections: list[Section] = []
    for (a, b), g in zip(merged, groups):
        s, e = float(unit_times[a]), float(unit_times[b])
        gi = order[int(g)]
        label = chr(ord("A") + gi) if gi < 26 else f"S{gi}"
        sections.append(Section(
            start_s=round(s, 3), end_s=round(e, 3), label=label,
            repetition_group=gi if counts[int(g)] >= 2 else None,
            mean_energy=round(_mean_energy(f, s, e), 4),
        ))
    f.sections = sections
    _chorus(f)
    snap = _boundary_novelty(rep, loud[0], grid, n_units) if rep is not None else None
    for i in range(1, len(merged)):
        t_change, strength = sections[i].start_s, cosd(vecs[i - 1], vecs[i])
        if snap is not None:
            u = _snap_unit(snap, merged[i][0], SNAP_UNITS)
            t_change, strength = float(unit_times[u]), float(snap[u])
        f.transitions.append(Transition(time_s=round(t_change, 3), kind="section_change",
                                        strength=round(_clip01(strength), 3)))
    return chroma[:, :n].mean(axis=1)


def _boundary_novelty(rep: repetition.Repetition, loud_db: np.ndarray, grid: np.ndarray, n_units: int) -> np.ndarray:
    """Per-unit novelty used to place a section change exactly: ½·Foote novelty of the self-similarity
    (``repetition.NOVELTY_KERNEL`` ≈ 4 bars) + ½·loudness step (|mean dB over the next 4 units − previous 4|),
    each scaled to 0..1. Hooks tend to coincide with changes in texture (Burgoyne et al. 2013,
    ``music-structure-and-encoding.md`` §2.3), and excerpt starts should sit on the strongest novelty peak
    near a section start (ibid. §5.3).

    Round 6 (music-engine-5): the 2-bar kernel used before is shorter than the 2-bar harmonic cycle inside
    most sections, so its checkerboard response has side lobes two beats before and after a boundary and a
    dip on it; the snap then landed two beats early. The 4-bar kernel removes the side lobes (transition
    F@0.5 on 19 synthetic tracks 0.58 → 0.65 with the ±1-bar snap radius; report §2.3)."""
    local = np.repeat(rep.novelty, rep.factor)[:n_units]
    local = np.pad(local, (0, n_units - len(local)))
    ld = librosa.util.sync(loud_db[None, :], grid, aggregate=np.mean, pad=True)[0][:n_units]
    c = np.concatenate([[0.0], np.cumsum(ld)])
    w = 4
    idx = np.arange(n_units)
    a0, a1 = np.clip(idx - w, 0, n_units), np.clip(idx + w, 0, n_units)
    before = (c[idx] - c[a0]) / np.maximum(idx - a0, 1)
    after = (c[a1] - c[idx]) / np.maximum(a1 - idx, 1)
    step = np.where((idx >= 1) & (idx < n_units - 1), np.abs(after - before), 0.0)
    top = float(np.max(step))
    step = step / top if top > 1e-9 else step
    return 0.5 * local + 0.5 * step


def _snap_unit(nov: np.ndarray, u: int, radius: int) -> int:
    lo, hi = max(1, u - radius), min(len(nov) - 1, u + radius)
    return lo + int(np.argmax(nov[lo:hi + 1])) if hi >= lo else u


def _zscore_rows(x: np.ndarray) -> np.ndarray:
    """Standardise each column over the track's units (track-level standardisation)."""
    mu, sd = x.mean(axis=0, keepdims=True), x.std(axis=0, keepdims=True)
    return ((x - mu) / (sd + 1e-6)).astype(np.float32)


def unit_descriptors(y: np.ndarray, chroma: np.ndarray, mfcc: np.ndarray, onset_env: np.ndarray | None,
                     grid: np.ndarray, unit_times: np.ndarray, f: Features) -> None:
    """Beat-synchronous descriptor groups used to compare excerpts (see ``diversity.py``).

    * timbre  — MFCC 1-12, log spectral centroid, log spectral flatness, log 85 % rolloff (15 dims)
    * chroma  — 12-bin chroma profile (harmony / melody)
    * rhythm  — onset-strength pattern over 4 equal sub-beat slots (tempo-normalised, sums to 1),
                onset rate (onsets/s) and log mean onset strength (6 dims)

    One extra magnitude STFT is computed (spectral features); its centroid mean is reused for moods.
    Cost is linear in duration and bounded by the duration cap and MAX_BEATS units.
    """
    n = chroma.shape[1]
    S = np.abs(librosa.stft(y, n_fft=2048, hop_length=HOP))
    centroid = librosa.feature.spectral_centroid(S=S, sr=SR)[0]
    rolloff = librosa.feature.spectral_rolloff(S=S, sr=SR, roll_percent=0.85)[0]
    flatness = librosa.feature.spectral_flatness(S=S)[0]
    del S
    f.centroid_mean = float(np.mean(centroid))
    m = min(n, len(centroid))
    spec = np.vstack([
        np.log(centroid[:m] + 1.0), np.log(flatness[:m] + 1e-6), np.log(rolloff[:m] + 1.0),
    ])
    timbre = np.vstack([mfcc[1:13, :m], spec])
    g = grid[grid < m]
    t_sync = librosa.util.sync(timbre, g, aggregate=np.mean, pad=True).T
    c_sync = librosa.util.sync(chroma[:, :m], g, aggregate=np.mean, pad=True).T
    units = min(len(t_sync), len(unit_times) - 1)

    rh = np.zeros((units, 6), dtype=np.float64)
    env = onset_env if onset_env is not None and len(onset_env) else np.zeros(m)
    on = np.asarray(f.onsets, dtype=float)
    edges = np.append(g, m)[: units + 1]
    for i in range(units):
        a, b = int(edges[i]), int(max(edges[i + 1], edges[i] + 1))
        seg = env[a:min(b, len(env))]
        if len(seg) >= 4:
            parts = np.array_split(seg, 4)
            pat = np.array([float(np.mean(p)) for p in parts])
            rh[i, :4] = pat / (pat.sum() + 1e-9)
        else:
            rh[i, :4] = 0.25
        t0, t1 = unit_times[i], unit_times[i + 1]
        cnt = int(np.searchsorted(on, t1) - np.searchsorted(on, t0))
        rh[i, 4] = cnt / max(t1 - t0, 1e-3)
        rh[i, 5] = np.log(float(np.mean(seg)) + 1e-3) if len(seg) else np.log(1e-3)
    if units < 2:
        return
    f.unit_times = np.asarray(unit_times[: units + 1], dtype=float)
    f.unit_groups = {
        "timbre": _zscore_rows(t_sync[:units]),
        "chroma": _zscore_rows(c_sync[:units]),
        "rhythm": _zscore_rows(rh),
    }


def _mean_energy(f: Features, s: float, e: float) -> float:
    if len(f.energy) == 0:
        return 0.0
    i0 = int(s / f.energy_hop_s)
    i1 = max(i0 + 1, int(np.ceil(e / f.energy_hop_s)))
    return _clip01(float(np.mean(f.energy[i0:i1])) if i0 < len(f.energy) else 0.0)


def _chorus(f: Features) -> None:
    secs = f.sections
    if not secs:
        return
    energies = np.array([s.mean_energy for s in secs])
    ref = float(np.median(energies))
    groups: dict[int, list[Section]] = {}
    for s in secs:
        if s.repetition_group is not None:
            groups.setdefault(s.repetition_group, []).append(s)
    ranked = sorted(groups.values(), key=lambda g: -float(np.mean([s.mean_energy for s in g])))
    chosen: list[Section] = []
    for i, g in enumerate(ranked):
        ge = float(np.mean([s.mean_energy for s in g]))
        if ge >= ref and (i == 0 or ge >= 0.9 * float(np.mean([s.mean_energy for s in ranked[0]]))):
            chosen.extend(g)
    if not chosen:
        top = secs[int(np.argmax(energies))]
        if len(secs) >= 2 and top.mean_energy > 0:
            chosen = [top]
            f.warnings.append("No repeated high-energy section found; chorus candidate is the loudest section only.")
    f.chorus = sorted(chosen, key=lambda s: s.start_s)[:MAX_CHORUS]


def energy_transitions(f: Features) -> None:
    """Energy rises/drops: compare mean energy 2 s after vs. 2 s before each point."""
    e = f.energy
    if len(e) < 8:
        return
    w = max(1, round(2.0 / f.energy_hop_s))
    sm = uniform_filter1d(e, size=max(1, w // 2), mode="nearest")
    c = np.concatenate([[0.0], np.cumsum(sm)])
    idx = np.arange(w, len(sm) - w)
    if len(idx) == 0:
        return
    after = (c[idx + w] - c[idx]) / w
    before = (c[idx] - c[idx - w]) / w
    diff = after - before
    found: list[Transition] = []
    for sign, kind in ((1, "energy_rise"), (-1, "energy_drop")):
        d = sign * diff
        cand = [i for i in range(len(d)) if d[i] >= 0.12 and d[i] == d[max(0, i - w): i + w + 1].max()]
        last = -10 * w
        for i in cand:
            if i - last < w:
                continue
            last = i
            t = float(idx[i] * f.energy_hop_s)
            found.append(Transition(time_s=round(t, 3), kind=kind, strength=round(_clip01(d[i] * 2.0), 3)))
    f.transitions.extend(found)


def finalize_transitions(f: Features) -> None:
    tr = sorted(f.transitions, key=lambda t: (-t.strength, t.time_s))[:MAX_TRANSITIONS]
    f.transitions = sorted(tr, key=lambda t: (t.time_s, t.kind))


_MAJOR = np.array([6.35, 2.23, 3.48, 2.33, 4.38, 4.09, 2.52, 5.19, 2.39, 3.66, 2.29, 2.88])
_MINOR = np.array([6.33, 2.68, 3.52, 5.38, 2.60, 3.53, 2.54, 4.75, 3.98, 2.69, 3.34, 3.17])


def _mode(chroma_mean: np.ndarray) -> str | None:
    if chroma_mean is None or not np.any(chroma_mean > 0):
        return None
    best = {"major": -2.0, "minor": -2.0}
    for name, prof in (("major", _MAJOR), ("minor", _MINOR)):
        for r in range(12):
            c = float(np.corrcoef(chroma_mean, np.roll(prof, r))[0, 1])
            best[name] = max(best[name], c)
    if abs(best["major"] - best["minor"]) < 0.03:
        return None
    return "major" if best["major"] > best["minor"] else "minor"


def _mode_contrast(chroma_mean: np.ndarray | None) -> tuple[float, float]:
    """(best major − best minor key-profile correlation, key clarity = the larger of the two)."""
    if chroma_mean is None or not np.any(chroma_mean > 0):
        return 0.0, 0.0
    best = {"major": -2.0, "minor": -2.0}
    for name, prof in (("major", _MAJOR), ("minor", _MINOR)):
        for r in range(12):
            best[name] = max(best[name], float(np.corrcoef(chroma_mean, np.roll(prof, r))[0, 1]))
    return best["major"] - best["minor"], max(best["major"], best["minor"])


def affect(loud: float, density: float, tempo_f: float, flux: float, mode_diff: float,
           clarity: float) -> tuple[float, float]:
    """Arousal (0..1) and valence (−1..1) estimates for colour choice. Heuristic, not emotion recognition.

    Arousal = 0.35·loudness + 0.25·onset density + 0.20·tempo + 0.20·spectral flux, each scaled to 0..1 and
    non-decreasing in its input. Loudness, tempo and timbral/rhythmic activity are the acoustic cues most
    consistently linked to perceived arousal (``docs/research/music-and-colour.md``; arousal is the
    best-supported link to colour saturation, SYNTHESIS.md point 6).
    Valence = 0.8 · tanh(3 × (major − minor key-profile correlation)) × key-clarity ramp. Mode is a weak, often
    contradicted cue for valence; treat this value as a weak proxy only (it is capped at ±0.8 so it never
    reads as a confident extreme).
    """
    flux_f = _clip01(flux / 2.0)
    arousal = _clip01(0.35 * loud + 0.25 * density + 0.20 * tempo_f + 0.20 * flux_f)
    clar = _clip01((clarity - 0.2) / 0.5)
    valence = 0.8 * float(np.tanh(3.0 * mode_diff)) * clar
    return round(arousal, 3), round(float(np.clip(valence, -1.0, 1.0)), 3)


def moods(y: np.ndarray, rms: np.ndarray, chroma_mean: np.ndarray | None, f: Features) -> None:
    """Rule-based descriptors + energy_level from measured loudness, onset density and tempo."""
    if f.silent:
        f.moods, f.energy_level = ["quiet"], "low"
        f.arousal, f.valence = 0.0, 0.0
        return
    rms_db = float(20 * np.log10(np.sqrt(np.mean(rms ** 2)) + 1e-9))
    loud = _clip01((rms_db + 30.0) / 20.0)
    density = _clip01(len(f.onsets) / max(f.duration_s, 1e-6) / 4.0)
    tempo_f = _clip01((f.bpm - 70.0) / 90.0) if f.bpm else 0.0
    score = 0.5 * loud + 0.3 * density + 0.2 * tempo_f
    f.arousal, f.valence = affect(loud, density, tempo_f, f.flux_mean, *_mode_contrast(chroma_mean))
    f.energy_level = "high" if score >= 0.62 else ("medium" if score >= 0.38 else "low")
    centroid = f.centroid_mean if f.centroid_mean is not None else float(
        np.mean(librosa.feature.spectral_centroid(y=y, sr=SR, hop_length=HOP)))
    dyn = float(np.std(f.energy)) if len(f.energy) else 0.0
    mode = _mode(chroma_mean) if chroma_mean is not None else None

    out: list[str] = []
    out.append({"high": "energetic", "medium": "steady", "low": "calm"}[f.energy_level])
    if f.bpm >= 115 and f.bpm_confidence >= 0.4:
        out.append("danceable" if f.bpm <= 135 else "fast-paced")
    elif 0 < f.bpm < 95:
        out.append("laid-back")
    out.append("bright" if centroid >= 2500 else "warm" if centroid >= 1200 else "dark")
    if mode == "minor":
        out.append("melancholic" if f.energy_level != "high" else "moody")
    elif mode == "major":
        out.append("uplifting")
    if dyn >= 0.22:
        out.append("dynamic")
    if f.energy_level == "high" and loud >= 0.8:
        out.append("intense")
    seen: list[str] = []
    for m in out:
        if m not in seen:
            seen.append(m)
    f.moods = seen[:8]


def extract(y: np.ndarray, duration_s: float, progress) -> Features:
    f = Features(duration_s=duration_s)
    peak = float(np.max(np.abs(y))) if len(y) else 0.0
    f.silent = peak < SILENCE_PEAK
    progress(0.2, "Detecting tempo and beats")
    if f.silent:
        f.warnings.append("The audio is silent or nearly silent; musical features are not meaningful.")
        rms = envelope(y, f)
        f.sections = [Section(start_s=0.0, end_s=round(duration_s, 3), label="A", mean_energy=0.0)]
        moods(y, rms, None, f)
        f.vocal = np.zeros(len(f.energy))
        return f
    onset_env = rhythm(y, f)
    f.flux_mean = float(np.mean(onset_env)) if len(onset_env) else 0.0
    progress(0.35, "Measuring energy")
    rms = envelope(y, f)
    progress(0.5, "Finding song structure")
    chroma_mean = structure(y, rms, f, onset_env)
    energy_transitions(f)
    finalize_transitions(f)
    progress(0.6, "Describing mood")
    moods(y, rms, chroma_mean, f)
    progress(0.65, "Estimating vocal activity")
    # Blocked (F-042): the job's progress callback runs between blocks, so cancel/timeout/shutdown stop it there.
    vr = vocal.estimate(y, SR, len(f.energy), f.energy_hop_s,
                        progress=lambda x: progress(0.65 + 0.05 * x, "Estimating vocal activity"))
    f.vocal, f.vocal_share = vr.activity, vr.share
    if duration_s > vocal.MAX_SECONDS:
        f.warnings.append(f"Vocal activity was estimated for the first {vocal.MAX_SECONDS / 60:.0f} minutes only; "
                          "later parts are treated as having no vocals.")
    return f
