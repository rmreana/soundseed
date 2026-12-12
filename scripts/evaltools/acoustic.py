"""Engine-independent acoustic similarity of an excerpt selection.

The engine's own similarity (``app.services.music.diversity``) will change as the engine changes, so
it cannot be the yardstick. This module computes a fixed descriptor from the canonical WAV the engine
wrote (our own intermediate, read with soundfile): 20 MFCCs (without c0, i.e. timbre independent of
loudness) and 12 chroma bins, each standardised over the whole track; an excerpt is the mean vector of
its frames per group; similarity = mean over groups of the cosine (range -1..1). A selection's value is
the mean over excerpt pairs. Lower = acoustically more varied selection. It is a description of the
selection, not a quality score (diversity is a product goal, DECISIONS.md D25, not a research finding).
"""
from __future__ import annotations

import itertools
from pathlib import Path

import librosa
import numpy as np
import soundfile as sf

SR = 22050
HOP = 512


def _features(path: Path) -> dict[str, np.ndarray]:
    data, file_sr = sf.read(str(path), dtype="float32", always_2d=True)
    y = librosa.resample(data.mean(axis=1), orig_sr=file_sr, target_sr=SR, res_type="soxr_hq")
    mfcc = librosa.feature.mfcc(y=y, sr=SR, n_mfcc=21, hop_length=HOP)[1:]
    chroma = librosa.feature.chroma_stft(y=y, sr=SR, hop_length=HOP)
    out = {}
    for name, f in (("mfcc", mfcc), ("chroma", chroma)):
        mu, sd = f.mean(axis=1, keepdims=True), f.std(axis=1, keepdims=True) + 1e-8
        out[name] = (f - mu) / sd
    return out


def _cos(u: np.ndarray, v: np.ndarray) -> float:
    nu, nv = float(np.linalg.norm(u)), float(np.linalg.norm(v))
    return float(np.dot(u, v) / (nu * nv)) if nu > 1e-9 and nv > 1e-9 else 0.0


def selection_similarity(path: Path, spans: list[tuple[float, float]]) -> float | None:
    """Mean pairwise similarity of the spans (None for fewer than two)."""
    if len(spans) < 2:
        return None
    feats = _features(path)
    n = next(iter(feats.values())).shape[1]

    def vec(name: str, a: float, b: float) -> np.ndarray:
        i = min(n - 1, max(0, int(a * SR / HOP)))
        j = min(n, max(i + 1, int(b * SR / HOP)))
        return feats[name][:, i:j].mean(axis=1)

    vals = []
    for (a0, a1), (b0, b1) in itertools.combinations(spans, 2):
        vals.append(float(np.mean([_cos(vec(g, a0, a1), vec(g, b0, b1)) for g in feats])))
    return float(np.mean(vals))
