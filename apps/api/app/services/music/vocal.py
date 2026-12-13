"""Heuristic singing-voice activity over time (numpy / scipy / librosa only; no model, no separation network).

Why: vocal prominence was the strongest of eight audio predictors of how fast listeners recognise a song
section (Van Balen et al. 2015, β = 0.14; `docs/research/catchiness-and-memorability.md` §1.1, §3 "Vocal
presence", §5.1), and vocal melodies are remembered better than the same melodies on instruments (Weiss et
al. 2012, ibid. [S6]). The engine had no vocal feature before (SYNTHESIS.md, "What the research agrees on" 3).

Method (all on a 11.025 kHz mono copy: the singing voice and its first harmonics lie below 5.5 kHz):

1. **Two-stage harmonic/percussive separation** (after Tachibana et al.'s singing-voice enhancement idea):
   * stage 1, long window (372 ms, 2.7 Hz bins): median-filter HPSS. *Stationary* partials (pads, sustained
     synth leads, held chords) are narrow spectral peaks at this resolution and go to the harmonic part,
     which is discarded; the voice — whose partials wobble with vibrato, drift, jitter and syllables and are
     therefore spread over several bins — goes to the "percussive" residual together with the drums. The
     frequency kernel (9 bins ≈ 24 Hz) is narrow on purpose: a partial smeared over a few bins already
     counts as "percussive" there, so a voice with a small vibrato (±20 cents) is kept too
     (music-engine-5: with a 186 ms window and a 17-bin kernel such a voice lost most of its energy in
     stage 1 and was found in only ≈ 15 % of sung frames; see the round-6 music-engine-5 report);
   * stage 2, short window (46 ms): HPSS of that residual. Drums are percussive at this resolution, the
     voice is harmonic: the stage-2 harmonic part is the voice-enhanced signal.
2. **Voiced pitch** of the enhanced signal: ``librosa.pyin`` in a vocal range of 80-1000 Hz
   (research §5.1 recommends 80-1000 Hz).
3. **Gates**:
   * *pitch micro-variation*: RMS frame-to-frame pitch change inside continuous pitch runs (jumps over
     80 cents = note changes are excluded). Sung notes carry vibrato, drift and jitter (≈ 8-18 cents per
     23 ms frame on our synthetic voice); a synthesizer holds its pitch exactly (≈ 0). This is the gate that
     keeps sustained synth leads out;
   * *level*: the enhanced signal's share of the mix RMS (a voice in a pop mix is prominent; 0 at ≤ 8 %,
     1 at ≥ 28 % — drums dominate a mix's RMS, so a clearly audible voice can be well below half of it).
4. Product of voiced probability and gates, smoothed over 0.5 s, rescaled so that 0.5 is the decision
   threshold, block-averaged onto the stored energy hop grid (≤ 1200 points).

Resource bounds (round 9, F-042): steps 1-2 plus the RMS frames run per block — a 60 s core with 4 s of
context on each side that is analysed and discarded, resampled to 11.025 kHz per block, every block start on
the common STFT/pYIN frame grid. The per-frame values (f0, voiced probability, RMS) are written into
track-length arrays (≈ 50 k frames for 20 min) and step 3-4 run once over them. The STFT/HPSS chain reaches
< 1 s from a frame, so the core frames equal a single pass (measured difference ≤ 2e-7 on the activity, no
decision flips, at 22.05, 44.1 and 16 kHz input; ``tests/music/test_vocal_blocks.py``). Measured peak memory
above baseline: ≈ +0.25-0.33 GB at 180-1200 s (single pass: +0.5 GB at 180 s, +1-1.6 GB at 600 s, +1.8 GB at
1200 s). The caller's ``progress`` runs before each block; the job runner's callback raises on cancel,
timeout or shutdown, which stops the work within one block (≈ 1-2 s). Audio after ``MAX_SECONDS`` is not
analysed (a time bound: ≈ 20-40 s of work at 1200 s): its activity is 0 on the stored grid ("no voice
detected") and ``analysis.extract`` adds a warning.

Measured on synthetic material only (no real singing exists in the repository — see the round-6 report for
the table): ≈ 0.93 frame accuracy on a formant-synthesised vibrato voice over a full arrangement, ≈ 1 % of
frames flagged on a steady saw synth lead playing the same melody, ≈ 4 % on the instrumental arrangement.
Known blind spots: a perfectly steady, vibrato-free voice is partly classed as an instrument; instruments
with vibrato or pitch bends (violin, guitar bends, a synth with pitch LFO) can be classed as voice. The
output is therefore always described as an *estimate*.
"""
from __future__ import annotations

import math
from collections.abc import Callable
from dataclasses import dataclass

import librosa
import numpy as np
from scipy.ndimage import uniform_filter1d

SR_V = 11025
# HPSS hops are 1/4 (stage 1) and 1/2 (stage 2) of the window; the median kernels are given in frames of
# those hops. Halving the frame rate and the kernel lengths (same kernels in seconds) cut the detector's
# time roughly in half at the same accuracy (music-engine-5 report §3).
LONG_FFT, LONG_HOP = 4096, 1024  # 372 ms window: steady partials are narrow peaks, a sung partial is not
LONG_KERNEL = (15, 9)  # (time: 15 frames ≈ 1.4 s, frequency: 9 bins ≈ 24 Hz)
SHORT_FFT, SHORT_HOP = 512, 256  # 46 ms window: the voice is "harmonic" here, drums are not
SHORT_KERNEL = (9, 17)  # (time: 9 frames ≈ 0.2 s, frequency: 17 bins ≈ 370 Hz)
PYIN_FRAME, PYIN_HOP = 1024, 256  # 23 ms hop
FMIN, FMAX = 80.0, 1000.0
JUMP_CENTS = 80.0  # larger frame-to-frame pitch changes are note changes, not micro-variation
VAR_LO, VAR_SPAN = 4.0, 8.0  # micro-variation gate: 0 at ≤ 4 cents RMS per frame, 1 at ≥ 12
LEVEL_LO, LEVEL_SPAN = 0.08, 0.20  # level gate on the enhanced/mix RMS ratio
SMOOTH_S = 0.5
THRESHOLD = 0.2  # on the smoothed product; mapped to 0.5 in the stored curve
ACTIVE = 0.5  # stored-curve value at/above which a frame counts as "voice"
MAX_SECONDS = 1200.0  # time bound (≈ 30 s of work); later audio is not estimated (0 = "no voice", see to_grid)
BLOCK_S = 60.0  # core length of one processing block (F-042: bounded memory, cancel point between blocks)
CONTEXT_S = 4.0  # analysed on each side of a core and discarded: block edges then match a single pass


@dataclass
class VocalResult:
    activity: np.ndarray  # 0..1 on the requested grid (0.5 = decision threshold)
    share: float  # share of the track's time with activity ≥ ACTIVE
    covered_s: float = 0.0  # seconds actually estimated (≤ MAX_SECONDS); the grid is 0 after this


def _win_mean(x: np.ndarray, valid: np.ndarray, w: int) -> np.ndarray:
    num = uniform_filter1d(np.where(valid, x, 0.0), w, mode="nearest")
    den = uniform_filter1d(valid.astype(np.float64), w, mode="nearest")
    return num / np.maximum(den, 1e-6)


def blocks(n: int, block_s: float = BLOCK_S, context_s: float = CONTEXT_S) -> list[tuple[int, int, int, int]]:
    """Split ``n`` samples (at SR_V) into ``(e0, c0, c1, e1)``: core ``[c0, c1)`` tiles the signal, the analysed
    window ``[e0, e1)`` adds up to ``context_s`` on each side. All bounds except the final ``n`` are multiples of
    ``LONG_HOP`` (hence of ``SHORT_HOP`` and ``PYIN_HOP``), so every block's frames sit on the global frame grid.
    """
    core = max(1, round(block_s * SR_V / LONG_HOP)) * LONG_HOP if np.isfinite(block_s) else n
    ctx = round(context_s * SR_V / LONG_HOP) * LONG_HOP
    if n <= core + ctx:  # short track: one pass over everything (identical to the unblocked method)
        return [(0, 0, n, n)]
    out = []
    for c0 in range(0, n, core):
        c1 = min(n, c0 + core)
        out.append((max(0, c0 - ctx), c0, c1, min(n, c1 + ctx)))
    if len(out) > 1 and out[-1][2] - out[-1][1] < ctx:  # fold a sliver of a last core into the previous block
        e0, c0, _, _ = out[-2]
        out[-2:] = [(e0, c0, n, n)]
    return out


def _at_sr_v(y: np.ndarray, sr: int, e0: int, e1: int) -> np.ndarray:
    """Samples ``[e0, e1)`` of ``y`` resampled to SR_V, resampling only that window (plus a 0.1 s margin each
    side for the filter, trimmed off) so no full-length resampled copy is ever held."""
    if sr == SR_V:
        return y[e0:e1]
    q = SR_V // math.gcd(int(sr), SR_V)  # output step at which input and output samples coincide
    a0 = max(0, (e0 - SR_V // 10) // q * q)  # 0.1 s margin, on that common grid (same filter phase)
    i0, i1 = a0 * int(sr) // SR_V, min(len(y), int(np.ceil((e1 + SR_V // 10) * sr / SR_V)))
    seg = librosa.resample(y[i0:i1], orig_sr=sr, target_sr=SR_V, res_type="soxr_hq")
    out = seg[e0 - a0: e1 - a0]
    return np.pad(out, (0, (e1 - e0) - len(out)))


def _block_features(y2: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """Voice enhancement + pYIN + RMS on one window: (f0, voiced prob, voice RMS, mix RMS) per pYIN frame."""
    d1 = librosa.stft(y2, n_fft=LONG_FFT, hop_length=LONG_HOP)
    _, p1 = librosa.decompose.hpss(d1, kernel_size=LONG_KERNEL)
    del d1
    resid = librosa.istft(p1, hop_length=LONG_HOP, length=len(y2))
    del p1
    d2 = librosa.stft(resid, n_fft=SHORT_FFT, hop_length=SHORT_HOP)
    del resid
    h2, _ = librosa.decompose.hpss(d2, kernel_size=SHORT_KERNEL)
    del d2
    voice = librosa.istft(h2, hop_length=SHORT_HOP, length=len(y2))
    del h2
    f0, _, vprob = librosa.pyin(voice, fmin=FMIN, fmax=FMAX, sr=SR_V, frame_length=PYIN_FRAME,
                                hop_length=PYIN_HOP, resolution=0.1)
    n = len(vprob)
    rv = librosa.feature.rms(y=voice, frame_length=PYIN_FRAME, hop_length=PYIN_HOP)[0][:n]
    ry = librosa.feature.rms(y=y2, frame_length=PYIN_FRAME, hop_length=PYIN_HOP)[0][:n]
    return f0, vprob, np.pad(rv, (0, n - len(rv))), np.pad(ry, (0, n - len(ry)))


def frame_activity(y: np.ndarray, sr: int, progress: Callable[[float], None] | None = None, *,
                   block_s: float = BLOCK_S, context_s: float = CONTEXT_S) -> tuple[np.ndarray, float]:
    """Smoothed activity on the pYIN hop grid (0..1, 0.5 = threshold) and that grid's hop in seconds.

    Covers at most the first ``MAX_SECONDS`` of ``y`` (see ``to_grid`` for the tail). The expensive part runs
    in blocks of ``block_s`` (+ ``context_s`` each side), so peak memory does not grow with the track length;
    ``progress(fraction)`` is called before each block, and an exception it raises (job canceled, timed out,
    shutting down) stops the work there. Pass ``block_s=math.inf`` for the single-pass reference.
    """
    y = np.asarray(y, dtype=np.float32)
    y = y[: int(MAX_SECONDS * sr)]
    hop_s = PYIN_HOP / SR_V
    n2 = len(y) if sr == SR_V else int(np.ceil(len(y) * SR_V / sr))  # length of y at SR_V (librosa.resample)
    peak = max(float(y.max()), -float(y.min())) if len(y) else 0.0  # no |y| copy of the whole track
    if n2 < PYIN_FRAME * 2 or peak < 1e-4:
        return np.zeros(max(1, n2 // PYIN_HOP + 1)), hop_s
    n = 1 + n2 // PYIN_HOP  # pYIN frames over the whole signal (centred frames)
    f0, vprob = np.full(n, np.nan), np.zeros(n)
    rv, ry = np.zeros(n), np.zeros(n)
    plan = blocks(n2, block_s, context_s)
    for k, (e0, c0, c1, e1) in enumerate(plan):
        if progress is not None:
            progress(k / len(plan))
        bf0, bvp, brv, bry = _block_features(_at_sr_v(y, sr, e0, e1))
        g0, g1 = c0 // PYIN_HOP, (n if c1 == n2 else c1 // PYIN_HOP)  # this block's core frames
        j0, j1 = g0 - e0 // PYIN_HOP, g1 - e0 // PYIN_HOP
        f0[g0:g1], vprob[g0:g1], rv[g0:g1], ry[g0:g1] = bf0[j0:j1], bvp[j0:j1], brv[j0:j1], bry[j0:j1]
    if progress is not None:
        progress(1.0)
    vprob = np.nan_to_num(vprob)
    voiced = np.isfinite(f0) & (vprob > 0.2)
    cents = 1200.0 * np.log2(np.where(voiced, f0, 440.0) / 440.0)
    dc = np.diff(cents, prepend=cents[0])
    ok = voiced & np.roll(voiced, 1) & (np.abs(dc) < JUMP_CENTS)
    ok[0] = False
    w = int(0.35 / hop_s) | 1
    var = np.sqrt(np.maximum(_win_mean(dc * dc, ok, w), 0.0))
    var = np.where(uniform_filter1d(ok.astype(np.float64), w, mode="nearest") > 0.3, var, 0.0)
    g_var = np.clip((var - VAR_LO) / VAR_SPAN, 0.0, 1.0)
    g_lvl = np.clip((rv / (ry + 1e-9) - LEVEL_LO) / LEVEL_SPAN, 0.0, 1.0)
    a = uniform_filter1d(vprob * g_var * g_lvl, int(SMOOTH_S / hop_s) | 1, mode="nearest")
    return np.clip(a * (ACTIVE / THRESHOLD), 0.0, 1.0), hop_s


def to_grid(act: np.ndarray, hop_s: float, n_out: int, out_hop_s: float) -> np.ndarray:
    """Average the frame activity into n_out bins of out_hop_s seconds (the stored energy grid).

    Bins that start after the last activity frame (the tail beyond ``MAX_SECONDS``, which is not estimated)
    are exactly 0: "no voice detected", never a copy of the last estimated value.
    """
    if n_out <= 0:
        return np.zeros(0)
    t = (np.arange(len(act)) + 0.5) * hop_s
    idx = np.clip((t / out_hop_s).astype(int), 0, n_out - 1)
    s = np.bincount(idx, weights=act, minlength=n_out)
    c = np.bincount(idx, minlength=n_out)
    out = np.zeros(n_out)
    nz = c > 0
    out[nz] = s[nz] / c[nz]
    if not nz.all():  # bins finer than the pYIN hop: nearest filled value
        filled = np.flatnonzero(nz)
        if len(filled):
            out = out[filled[np.clip(np.searchsorted(filled, np.arange(n_out)), 0, len(filled) - 1)]]
    out[np.arange(n_out) * out_hop_s >= len(act) * hop_s] = 0.0  # uncovered tail
    return out


def estimate(y: np.ndarray, sr: int, n_out: int, out_hop_s: float,
             progress: Callable[[float], None] | None = None) -> VocalResult:
    """Activity on the stored grid. ``share`` is over the whole grid (the uncovered tail counts as no voice),
    which is what ``segments`` recomputes from the stored curve."""
    act, hop_s = frame_activity(y, sr, progress)
    grid = np.round(np.clip(to_grid(act, hop_s, n_out, out_hop_s), 0.0, 1.0), 3)
    share = float(np.mean(grid >= ACTIVE)) if len(grid) else 0.0
    return VocalResult(activity=grid, share=share, covered_s=min(len(y) / sr, MAX_SECONDS))


# ---------------------------------------------------------------------------- helpers on a stored curve
def share_active(curve: np.ndarray, hop_s: float, a: float, b: float) -> float:
    """Share of [a, b] with activity ≥ ACTIVE on a stored curve (0 when no curve)."""
    if len(curve) == 0 or hop_s <= 0 or b <= a:
        return 0.0
    i0 = min(int(a / hop_s), len(curve) - 1)
    i1 = max(i0 + 1, int(np.ceil(b / hop_s)))
    seg = curve[i0:min(i1, len(curve))]
    return float(np.mean(seg >= ACTIVE)) if len(seg) else 0.0


def first_entry(curve: np.ndarray, hop_s: float, a: float, b: float) -> float | None:
    """Time of the first frame in [a, b] where the voice turns on (was off just before), else None."""
    if len(curve) == 0 or hop_s <= 0:
        return None
    i0 = max(0, int(a / hop_s))
    i1 = min(len(curve), int(np.ceil(b / hop_s)))
    on = curve >= ACTIVE
    for i in range(max(i0, 1), i1):
        if on[i] and not on[i - 1]:
            return i * hop_s
    return None
