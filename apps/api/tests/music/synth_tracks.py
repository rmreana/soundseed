"""Deterministic synthesized test tracks with known structure (numpy only, no third-party media).

Reuses the oscillators/drums of ``scripts/make_demo_track.py``. Each track is a list of
(style, n_bars, transpose) blocks at 120 BPM (one bar = 2 s). Used by the music tests and by
``scripts/compare_segment_selection.py``. Audio is generated in memory / temp dirs only.
"""
from __future__ import annotations

import importlib.util
from pathlib import Path

import numpy as np

REPO = Path(__file__).resolve().parents[4]


def _demo():
    spec = importlib.util.spec_from_file_location("make_demo_track", REPO / "scripts" / "make_demo_track.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


D = _demo()
SR, BEAT, BAR = D.SR, D.BEAT_S, D.BAR_S
hz = D._midi_hz

VERSE = [[57, 60, 64], [62, 65, 69], [57, 60, 64], [56, 59, 64]]  # Am Dm Am E
CHORUS = [[53, 57, 60], [55, 59, 62], [48, 52, 55], [48, 52, 55]]  # F G C C
BRIDGE = [[58, 62, 65], [63, 67, 70], [61, 65, 68], [60, 63, 67]]  # Bb Eb Db Cm
PAD = [[57, 60, 64], [53, 57, 60]]


def _block(mix: D.Mixer, rng, t0: float, style: str, n_bars: int, tr: int) -> None:
    k, s, h = D.kick(), D.snare(rng), D.hat(rng)
    for bar in range(n_bars):
        tb0 = t0 + bar * BAR
        if style == "pad":
            for m in PAD[bar % 2]:
                mix.add(tb0, D.tone(hz(m + tr), BAR, "sine", 3.0), 0.07)
            continue
        if style == "build":
            hits = 4 * (2 ** min(2, bar))  # quarter → eighth → sixteenth snare roll
            for i in range(hits):
                mix.add(tb0 + i * BAR / hits, s, 0.15 + 0.35 * (bar * hits + i) / (n_bars * hits))
            mix.add(tb0, D.tone(hz(45 + tr + 2 * bar), BAR, "saw", 2.0), 0.05)
            continue
        prog = {"verse": VERSE, "chorus": CHORUS, "bridge": BRIDGE, "drop": [[45, 45, 45]]}[style]
        chord = [m + tr for m in prog[bar % len(prog)]]
        for beat in range(4):
            tb = tb0 + beat * BEAT
            if style == "chorus":
                mix.add(tb, k, 0.9)
                if beat in (1, 3):
                    mix.add(tb, s, 0.5)
                for half in (0.0, 0.5):
                    mix.add(tb + half * BEAT, h, 0.25)
                    mix.add(tb + half * BEAT, D.tone(hz(chord[0] - 24), BEAT / 2, "square", 0.2), 0.22)
            elif style == "verse":
                if beat in (0, 2):
                    mix.add(tb, k, 0.65)
                if beat in (1, 3):
                    mix.add(tb, s, 0.35)
                mix.add(tb, D.tone(hz(chord[0] - 24), BEAT, "sine", 0.3), 0.3)
            elif style == "bridge":  # half-time, no kick, sustained high melody
                if beat == 2:
                    mix.add(tb, s, 0.3)
                mix.add(tb, D.tone(hz(chord[(beat + bar) % 3] + 24), BEAT, "sine", 0.6), 0.1)
            elif style == "drop":  # four-on-the-floor + sixteenth hats + sixteenth square bass, no chords
                mix.add(tb, k, 1.0)
                for q in range(4):
                    mix.add(tb + q * BEAT / 4, h, 0.35)
                    mix.add(tb + q * BEAT / 4, D.tone(hz(33 + tr), BEAT / 4, "square", 0.1), 0.3)
        if style == "verse":
            for m in chord:
                for beat in (0, 1.5, 3):
                    mix.add(tb0 + beat * BEAT, D.tone(hz(m), 0.4, "sine", 0.15), 0.07)
        elif style == "chorus":
            for m in chord:
                mix.add(tb0, D.tone(hz(m + 12), BAR, "saw", 1.5), 0.06)
            if bar % 2 == 0:
                for off, ln, m in D.HOOK:
                    mix.add(tb0 + off * BEAT, D.tone(hz(m + tr), ln * BEAT, "square", 0.8), 0.12)
        elif style == "bridge":
            for m in chord:
                mix.add(tb0, D.tone(hz(m), BAR, "sine", 3.0), 0.08)


def render(blocks: list[tuple[str, int, int]], seconds: float | None = None, seed: int = 7) -> np.ndarray:
    rng = np.random.default_rng(seed)
    total = sum(n for _, n, _ in blocks) * BAR
    n = int((seconds if seconds is not None else total) * SR)
    mix = D.Mixer(n, rng)
    t = 0.0
    for style, bars, tr in blocks:
        _block(mix, rng, t, style, bars, tr)
        t += bars * BAR
    y = mix.buf
    return y / (np.max(np.abs(y)) + 1e-9) * 0.89


# Named structures: (style, bars, transpose). 1 bar = 2 s.
VCB = [("pad", 4, 0), ("verse", 8, 0), ("chorus", 8, 0), ("verse", 8, 0), ("chorus", 8, 0),
       ("bridge", 8, 0), ("build", 4, 0), ("drop", 8, 0), ("chorus", 8, 0), ("pad", 4, 0)]  # 136 s
THROUGH = [("pad", 4, 0), ("verse", 6, 0), ("bridge", 6, 3), ("chorus", 6, 5), ("drop", 6, 0),
           ("verse", 6, -4), ("bridge", 6, -2), ("pad", 4, 6)]  # 88 s, nothing repeats exactly
LOOP = [("chorus", 30, 0)]  # 60 s of one repeated 2-bar loop
SHORT = [("verse", 6, 0), ("chorus", 6, 0)]  # 24 s (+1 s tail)
ONE_STRONG = [("pad", 20, 0), ("chorus", 8, 0), ("pad", 20, 0)]  # 96 s: one strong section, weak rest

TRACKS: dict[str, tuple[list[tuple[str, int, int]], float | None]] = {
    "verse-chorus-bridge-drop": (VCB, None),
    "through-composed": (THROUGH, None),
    "repetitive-loop": (LOOP, None),
    "short-25s": (SHORT, 25.0),
}


def section_truth(blocks: list[tuple[str, int, int]]) -> list[tuple[str, float, float]]:
    out, t = [], 0.0
    for style, bars, _ in blocks:
        out.append((style, t, t + bars * BAR))
        t += bars * BAR
    return out


# ---------------------------------------------------------------------------- synthetic "singing" test double
# A formant voice: glottal-like harmonic source (−12 dB/octave), vowel formant envelope (F1-F3), vibrato
# (≈5.5 Hz, ±35-50 cents, delayed onset), slow pitch drift and jitter, portamento between notes, syllable
# gaps with fricative noise bursts, breath noise. It is NOT real singing: it only exercises the cues the
# detector uses (voiced pitch in a vocal range, natural pitch micro-variation, formant changes per syllable).
VOWELS = {
    "a": (800.0, 1150.0, 2900.0), "e": (450.0, 1900.0, 2600.0), "i": (320.0, 2300.0, 3000.0),
    "o": (500.0, 900.0, 2500.0), "u": (350.0, 700.0, 2450.0),
}
# A tune (beat offset within a 2-bar phrase, length in beats, MIDI) sung on every phrase; transposed by `tr`.
MELODY = [(0, 1, 64), (1, 1, 67), (2, 1.5, 69), (3.5, 0.5, 67), (4, 1, 64), (5, 1, 62), (6, 1.5, 60)]
VERSE_MELODY = [(0, 0.5, 57), (0.5, 0.5, 57), (1, 1, 60), (2, 0.5, 59), (2.5, 1.5, 57), (4.5, 0.5, 55),
                (5, 1, 57), (6, 1, 52)]  # lower, speech-like verse line


def sing(n: int, phrases: list[tuple[float, int] | tuple[float, int, list]], seed: int = 11, base_midi: int = 0,
         vibrato_cents: float = 40.0, sr: int = SR) -> np.ndarray:
    """Render a tune (default MELODY) at each (phrase_start_s, transpose[, tune]) into n samples."""
    rng = np.random.default_rng(seed)
    out = np.zeros(n)
    vowels = list(VOWELS)
    prev = None
    for ph in phrases:
        p0, tr = ph[0], ph[1]
        tune = ph[2] if len(ph) > 2 else MELODY
        for k, (off, ln, m) in enumerate(tune):
            t0 = p0 + off * BEAT
            dur = ln * BEAT * 0.92
            i0 = int(t0 * sr)
            m_len = int(dur * sr)
            if i0 >= n:
                break
            m_len = min(m_len, n - i0)
            t = np.arange(m_len) / sr
            target = m + tr + base_midi
            start = prev if prev is not None else target
            glide = target + (start - target) * np.exp(-t / 0.04)  # portamento
            vib_amp = vibrato_cents / 100.0 * np.clip((t - 0.12) / 0.15, 0, 1)
            vib = vib_amp * np.sin(2 * np.pi * (5.3 + 0.4 * rng.random()) * t + rng.random() * 6.28)
            drift = np.cumsum(rng.standard_normal(m_len)) / np.sqrt(sr) * 0.6  # random-walk drift (semitones)
            midi = glide + vib + drift
            f0 = 440.0 * 2 ** ((midi - 69) / 12)
            phase = 2 * np.pi * np.cumsum(f0) / sr
            vow_a = VOWELS[vowels[(k + int(p0)) % len(vowels)]]
            vow_b = VOWELS[vowels[(k + int(p0) + 2) % len(vowels)]]
            mix_v = np.clip(t / max(dur, 1e-3), 0, 1)  # diphthong: formants glide within the note
            sig = np.zeros(m_len)
            for h in range(1, 40):
                fh = h * f0
                if np.min(fh) > 5000:
                    break
                env = np.zeros(m_len)
                for j in range(3):
                    fc = vow_a[j] * (1 - mix_v) + vow_b[j] * mix_v
                    bw = 80.0 + 40.0 * j
                    env += (1.0 / (1 + j)) / (1 + ((fh - fc) / bw) ** 2)
                sig += (1.0 / h) * (0.15 + env) * np.sin(h * phase) * (fh < 5000)
            sig += 0.05 * rng.standard_normal(m_len) * np.std(sig)  # breath
            amp = np.clip(t / 0.03, 0, 1) * np.clip((dur - t) / 0.06, 0, 1)
            amp *= 1.0 + 0.15 * np.sin(2 * np.pi * 4.0 * t)  # syllabic swell
            sig *= amp
            # consonant: short fricative burst before the vowel
            c_len = min(int(0.04 * sr), m_len)
            burst = rng.standard_normal(c_len)
            burst = np.diff(burst, prepend=0.0) * 0.2 * np.std(sig)
            out[i0:i0 + m_len] += sig
            out[i0:i0 + c_len] += burst
            prev = target
    return out


def render_with_voice(blocks: list[tuple[str, int, int]], sung: set[str], seconds: float | None = None,
                      seed: int = 7, voice_gain: float = 0.6, lead: str | None = None,
                      vibrato_cents: float = 40.0) -> tuple[np.ndarray, np.ndarray]:
    """Instrumental blocks + the synthetic voice on every block whose style is in ``sung``.

    ``lead="synth"`` instead plays the same melody as a sustained saw lead with a perfectly steady pitch
    (the false-positive case). Returns (audio, truth) where truth is a per-10 ms boolean "voice sounding"
    mask (note spans of the sung melody only, never the synth lead).
    """
    rng = np.random.default_rng(seed)
    total = sum(nb for _, nb, _ in blocks) * BAR
    n = int((seconds if seconds is not None else total) * SR)
    mix = D.Mixer(n, rng)
    t = 0.0
    phrases: list[tuple[float, int]] = []
    for style, bars, tr in blocks:
        _block(mix, rng, t, style, bars, tr)
        if style in sung:
            tune = VERSE_MELODY if style == "verse" else MELODY
            phrases += [(t + 2 * BAR * k, tr, tune) for k in range(bars // 2)]
        t += bars * BAR
    inst = mix.buf / (np.max(np.abs(mix.buf)) + 1e-9)
    truth = np.zeros(int(n / SR * 100) + 1, dtype=bool)
    if lead == "synth":
        voice = np.zeros(n)
        for p0, tr, tune in phrases:
            for off, ln, m in tune:
                t0 = p0 + off * BEAT
                sig = D.tone(hz(m + tr), ln * BEAT * 0.92, "saw", 3.0)
                i0 = int(t0 * SR)
                j = min(n, i0 + len(sig))
                if i0 < n:
                    voice[i0:j] += sig[: j - i0]
    else:
        voice = sing(n, phrases, vibrato_cents=vibrato_cents)
        for p0, _, tune in phrases:
            for off, ln, _m in tune:
                a = p0 + off * BEAT
                truth[int(a * 100): int((a + ln * BEAT * 0.92) * 100)] = True
    voice = voice / (np.max(np.abs(voice)) + 1e-9)
    y = inst + voice_gain * voice
    return y / (np.max(np.abs(y)) + 1e-9) * 0.89, truth


# Vocal-led song: verses and choruses sung, the rest instrumental; the last chorus modulates up 2 semitones.
VOCAL_SONG = [("pad", 4, 0), ("verse", 8, 0), ("chorus", 8, 0), ("verse", 8, 0), ("chorus", 8, 0),
              ("bridge", 8, 0), ("chorus", 8, 2), ("pad", 4, 0)]  # 112 s
