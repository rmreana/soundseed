#!/usr/bin/env python3
"""Synthesize Soundseed's original demo song (no samples, no third-party material).

Writes ``assets/demo/soundseed-demo-track.wav`` (mono, 22.05 kHz, 16-bit PCM, ~76 s).

Structure (120 BPM, 4/4, one bar = 2 s):

    intro   0-8 s    pad chords only, quiet
    verse   8-24 s   kick/snare, bass, plucked chords (A minor)
    chorus 24-40 s   four-on-the-floor, hats, bass, bright chords, lead hook (louder)
    verse  40-52 s   as verse 1 (shorter)
    chorus 52-68 s   identical to chorus 1
    outro  68-76 s   pad chords fading out

Everything is generated from numpy oscillators and seeded noise, so the output is
byte-for-byte deterministic. Usage::

    python scripts/make_demo_track.py [--out PATH]
"""
from __future__ import annotations

import argparse
import wave
from pathlib import Path

import numpy as np

SR = 22050
BPM = 120.0
BEAT_S = 60.0 / BPM
BAR_S = 4 * BEAT_S
SEED = 20261211

# (name, start_bar, n_bars)
STRUCTURE: list[tuple[str, int, int]] = [
    ("intro", 0, 4),
    ("verse", 4, 8),
    ("chorus", 12, 8),
    ("verse", 20, 6),
    ("chorus", 26, 8),
    ("outro", 34, 4),
]
TOTAL_BARS = 38
DURATION_S = TOTAL_BARS * BAR_S


def section_times() -> list[tuple[str, float, float]]:
    return [(n, b * BAR_S, (b + k) * BAR_S) for n, b, k in STRUCTURE]


def _midi_hz(m: float) -> float:
    return 440.0 * 2 ** ((m - 69) / 12)


# One chord per bar; MIDI note numbers.
VERSE_CHORDS = [[57, 60, 64], [62, 65, 69], [57, 60, 64], [56, 59, 64]]  # Am Dm Am E
CHORUS_CHORDS = [[53, 57, 60], [55, 59, 62], [48, 52, 55], [48, 52, 55]]  # F G C C
INTRO_CHORDS = [[57, 60, 64], [53, 57, 60], [57, 60, 64], [53, 57, 60]]  # Am F Am F
# Lead hook for the chorus: (beat offset within 2-bar phrase, length in beats, midi)
HOOK = [(0, 1, 72), (1, 0.5, 74), (1.5, 0.5, 76), (2, 1.5, 79), (4, 1, 77), (5, 1, 76), (6, 2, 72)]


class Mixer:
    def __init__(self, n: int, rng: np.random.Generator):
        self.buf = np.zeros(n, dtype=np.float64)
        self.rng = rng

    def add(self, t0: float, sig: np.ndarray, gain: float) -> None:
        i = round(t0 * SR)
        if i >= len(self.buf):
            return
        j = min(len(self.buf), i + len(sig))
        self.buf[i:j] += gain * sig[: j - i]


def _env(n: int, attack: float, decay: float) -> np.ndarray:
    t = np.arange(n) / SR
    a = np.clip(t / max(attack, 1e-4), 0, 1)
    return a * np.exp(-t / max(decay, 1e-4))


def kick() -> np.ndarray:
    n = int(0.25 * SR)
    t = np.arange(n) / SR
    freq = 50 + 90 * np.exp(-t * 30)
    phase = 2 * np.pi * np.cumsum(freq) / SR
    return np.sin(phase) * _env(n, 0.002, 0.09)


def snare(rng: np.random.Generator) -> np.ndarray:
    n = int(0.2 * SR)
    t = np.arange(n) / SR
    noise = rng.standard_normal(n) * _env(n, 0.001, 0.05)
    tone = np.sin(2 * np.pi * 190 * t) * _env(n, 0.001, 0.04)
    return 0.6 * noise + 0.5 * tone


def hat(rng: np.random.Generator) -> np.ndarray:
    n = int(0.06 * SR)
    noise = rng.standard_normal(n)
    noise = np.diff(noise, prepend=0.0)  # crude high-pass
    return noise * _env(n, 0.0005, 0.012)


def tone(freq: float, dur: float, kind: str, decay: float) -> np.ndarray:
    n = int(dur * SR)
    t = np.arange(n) / SR
    if kind == "saw":
        sig = sum(np.sin(2 * np.pi * freq * k * t) / k for k in range(1, 8))
    elif kind == "square":
        sig = sum(np.sin(2 * np.pi * freq * k * t) / k for k in range(1, 9, 2))
    else:
        sig = np.sin(2 * np.pi * freq * t) + 0.3 * np.sin(4 * np.pi * freq * t)
    rel = np.clip((dur - t) / 0.03, 0, 1)
    return sig * _env(n, 0.01, decay) * rel


def synthesize() -> np.ndarray:
    rng = np.random.default_rng(SEED)
    n = int(DURATION_S * SR)
    mix = Mixer(n, rng)
    k, s, h = kick(), snare(rng), hat(rng)

    for name, start_bar, n_bars in STRUCTURE:
        for bar in range(n_bars):
            t_bar = (start_bar + bar) * BAR_S
            if name in ("intro", "outro"):
                chord = INTRO_CHORDS[bar % 4]
                fade = 1.0 if name == "intro" else 1.0 - bar / n_bars
                for m in chord:
                    mix.add(t_bar, tone(_midi_hz(m), BAR_S, "sine", 3.0), 0.07 * fade)
                continue
            chorus = name == "chorus"
            chord = (CHORUS_CHORDS if chorus else VERSE_CHORDS)[bar % 4]
            for beat in range(4):
                tb = t_bar + beat * BEAT_S
                if chorus or beat in (0, 2):
                    mix.add(tb, k, 0.9 if chorus else 0.65)
                if beat in (1, 3):
                    mix.add(tb, s, 0.5 if chorus else 0.35)
                if chorus:
                    for half in (0.0, 0.5):
                        mix.add(tb + half * BEAT_S, h, 0.25)
                # bass: root, eighth notes in chorus, quarter notes in verse
                root = _midi_hz(chord[0] - 24)
                if chorus:
                    for half in (0.0, 0.5):
                        mix.add(tb + half * BEAT_S, tone(root, BEAT_S / 2, "square", 0.2), 0.22)
                else:
                    mix.add(tb, tone(root, BEAT_S, "sine", 0.3), 0.3)
            # chords: sustained saw stabs in chorus, plucks in verse
            for m in chord:
                if chorus:
                    mix.add(t_bar, tone(_midi_hz(m + 12), BAR_S, "saw", 1.5), 0.06)
                else:
                    for beat in (0, 1.5, 3):
                        mix.add(t_bar + beat * BEAT_S, tone(_midi_hz(m), 0.4, "sine", 0.15), 0.07)
            if chorus and bar % 2 == 0:
                for off, ln, m in HOOK:
                    mix.add(t_bar + off * BEAT_S, tone(_midi_hz(m), ln * BEAT_S, "square", 0.8), 0.12)

    y = mix.buf
    y = y / (np.max(np.abs(y)) + 1e-9) * 0.89
    return y


def write_wav(path: Path, y: np.ndarray) -> None:
    pcm = np.clip(np.round(y * 32767), -32768, 32767).astype("<i2")
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(SR)
        w.writeframes(pcm.tobytes())


def main(argv: list[str] | None = None) -> int:
    root = Path(__file__).resolve().parent.parent
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--out", type=Path, default=root / "assets" / "demo" / "soundseed-demo-track.wav")
    args = p.parse_args(argv)
    write_wav(args.out, synthesize())
    print(f"wrote {args.out} ({DURATION_S:.0f} s, {SR} Hz mono, {BPM:.0f} BPM)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
