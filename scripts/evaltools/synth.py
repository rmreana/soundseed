"""Synthetic evaluation tracks with exact section maps (numpy/scipy only; no third-party media).

Reuses the oscillators and drums of ``scripts/make_demo_track.py``. Every track is fully determined by
its spec and a seed, so the audio (and therefore the engine's output) is reproducible.

The cases follow the failure modes the research names:
* ``music-structure-and-encoding.md`` §2.2 / §5.1-2: key-modulated last chorus (Goto's RefraiD handles
  modulation; plain repetition does not), gradual songs without repetition, verse-vs-chorus confusions;
* ``catchiness-and-memorability.md`` §2.3 / §5.5 (voice is the strongest predictor; instrumental tracks
  should behave differently), §2.6 (build-ups and drops), §2.10 / §5.5 Q5 (EDM, hip-hop not covered by
  any benchmark), long intros and late choruses (excerpts should not default to the opening).

Ground truth "best parts" are defined BY CONSTRUCTION (the chorus / hook / drop sections). They measure
structure recovery, not taste: no human chose them.
"""
from __future__ import annotations

import importlib.util
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
from scipy.signal import lfilter

from .schema import Item

REPO = Path(__file__).resolve().parents[2]


def _demo():
    spec = importlib.util.spec_from_file_location("_soundseed_make_demo_track", REPO / "scripts" / "make_demo_track.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


D = _demo()
SR = D.SR
hz = D._midi_hz

VERSE = [[57, 60, 64], [62, 65, 69], [57, 60, 64], [56, 59, 64]]  # Am Dm Am E
CHORUS = [[53, 57, 60], [55, 59, 62], [48, 52, 55], [48, 52, 55]]  # F G C C
BRIDGE = [[58, 62, 65], [63, 67, 70], [61, 65, 68], [60, 63, 67]]  # Bb Eb Db Cm
INST = [[50, 53, 57], [52, 55, 59], [53, 57, 60], [55, 59, 62]]  # Dm Em F G (instrumental break)
PAD = [[57, 60, 64], [53, 57, 60]]
LOOP_KEYS = [[57, 60, 64, 67], [53, 57, 60, 64]]  # Am7 Fmaj7 (hip-hop keys loop)
# Sung melodies, one list of (beat offset, length in beats, midi) per bar (vowels cycle a-e-o-i).
VERSE_MELODY = [[(0, 1, 64), (1, 1, 65), (2, 2, 64)], [(0, 1, 62), (1, 1, 64), (2, 2, 60)]]
CHORUS_MELODY = [[(0, 1.5, 72), (1.5, 0.5, 71), (2, 2, 69)], [(0, 1, 67), (1, 1, 69), (2, 2, 72)]]
RAP_MELODY = [[(i * 0.5, 0.4, 57 + (i % 2)) for i in range(8)]]  # monotone rhythmic "rap" syllables
VOWELS = {  # (F1, F2, F3) Hz, bandwidths fixed below; Peterson & Barney-like adult values
    "a": (800, 1200, 2500), "e": (500, 1900, 2600), "o": (500, 900, 2400), "i": (300, 2200, 3000),
}


@dataclass(frozen=True)
class Block:
    style: str
    bars: int
    tr: int = 0  # transpose (semitones)
    vocal: str | None = None  # None | "verse" | "chorus" | "rap"
    level: float = 1.0  # used by "grad" (gradual build), 0..1
    label: str = ""  # section label for the ground truth (defaults to style)
    function: str = "other"
    best: bool = False  # part of the ground-truth "best parts"
    gain: float = 1.0  # loudness multiplier of the band (not the voice)


@dataclass(frozen=True)
class TrackSpec:
    name: str
    blocks: tuple[Block, ...]
    bpm: float = 120.0
    seed: int = 11
    tags: tuple[str, ...] = field(default_factory=tuple)
    notes: str = ""

    @property
    def bar_s(self) -> float:
        return 4 * 60.0 / self.bpm

    @property
    def duration_s(self) -> float:
        return sum(b.bars for b in self.blocks) * self.bar_s


# ------------------------------------------------------------------------------------------ voice
def _resonator(x: np.ndarray, f: float, bw: float) -> np.ndarray:
    r = np.exp(-np.pi * bw / SR)
    th = 2 * np.pi * f / SR
    return lfilter([1 - r], [1, -2 * r * np.cos(th), r * r], x)


def voice_note(freq: float, dur: float, vowel: str, rng: np.random.Generator) -> np.ndarray:
    """A vowel-like sung note: band-limited glottal-ish source (harmonics 1/k^1.2, vibrato, jitter) through
    three formant resonators, with a syllable envelope. Harmonic, pitched and formant-shaped like voice,
    but synthetic."""
    n = int(dur * SR)
    t = np.arange(n) / SR
    vib = 1 + 0.012 * np.sin(2 * np.pi * 5.5 * t + rng.uniform(0, 6.28)) * np.clip(t / 0.25, 0, 1)
    phase = 2 * np.pi * np.cumsum(freq * vib) / SR
    kmax = max(1, int(4000 / freq))
    src = sum(np.sin(k * phase) / k**1.2 for k in range(1, kmax + 1))
    src = src + 0.02 * rng.standard_normal(n)  # breath
    out = sum(g * _resonator(src, f, bw) for f, bw, g in zip(VOWELS[vowel], (80, 90, 120), (1.0, 0.6, 0.3)))
    env = np.clip(t / 0.04, 0, 1) * np.clip((dur - t) / 0.08, 0, 1)
    out = out * env
    return out / (np.max(np.abs(out)) + 1e-9)


def _add_vocal(mix, rng, t0: float, bars: int, bar_s: float, kind: str, tr: int) -> None:
    melody = {"verse": VERSE_MELODY, "chorus": CHORUS_MELODY, "rap": RAP_MELODY}[kind]
    gain = {"verse": 0.16, "chorus": 0.2, "rap": 0.15}[kind]
    beat = bar_s / 4
    vowels = "aeoi"
    i = 0
    for bar in range(bars):
        for off, ln, m in melody[bar % len(melody)]:
            mix.add(t0 + bar * bar_s + off * beat, voice_note(hz(m + tr), ln * beat * 0.95, vowels[i % 4], rng), gain)
            i += 1


# ------------------------------------------------------------------------------------------ band
class _Scaled:
    """Mixer proxy applying a block gain."""

    def __init__(self, mix, gain: float) -> None:
        self.mix, self.gain = mix, gain

    def add(self, t0: float, sig: np.ndarray, gain: float) -> None:
        self.mix.add(t0, sig, gain * self.gain)


def _block(mix, rng, t0: float, b: Block, bar_s: float) -> None:
    k, s, h = D.kick(), D.snare(rng), D.hat(rng)
    beat = bar_s / 4
    tr = b.tr
    for bar in range(b.bars):
        tb0 = t0 + bar * bar_s
        if b.style == "pad":
            for m in PAD[bar % 2]:
                mix.add(tb0, D.tone(hz(m + tr), bar_s, "sine", 3.0), 0.07)
            continue
        if b.style == "build":  # quarter -> eighth -> sixteenth snare roll, rising saw, noise riser
            hits = 4 * (2 ** min(2, bar))
            for i in range(hits):
                mix.add(tb0 + i * bar_s / hits, s, 0.15 + 0.35 * (bar * hits + i) / (b.bars * hits))
            mix.add(tb0, D.tone(hz(45 + tr + 2 * bar), bar_s, "saw", 2.0), 0.05)
            n = int(bar_s * SR)
            noise = np.diff(rng.standard_normal(n), prepend=0.0) * np.linspace(0, 1, n) * (bar + 1) / b.bars
            mix.add(tb0, noise, 0.04)
            continue
        if b.style == "drop":  # four-on-the-floor, sixteenth hats, sixteenth square bass, saw stabs
            for q in range(4):
                tb = tb0 + q * beat
                mix.add(tb, k, 1.0)
                for x in range(4):
                    mix.add(tb + x * beat / 4, h, 0.35)
                    mix.add(tb + x * beat / 4, D.tone(hz(33 + tr), beat / 4, "square", 0.1), 0.3)
                if q in (1, 3):
                    for m in CHORUS[bar % 4]:
                        mix.add(tb + beat / 2, D.tone(hz(m + 12 + tr), beat / 2, "saw", 0.2), 0.05)
            continue
        if b.style in ("loop", "loophook"):  # boom-bap: kick 1 & 2.5 (+3.75), snare 2 & 4, swung hats
            for x in (0.0, 1.5, 2.75):
                mix.add(tb0 + x * beat, k, 0.85)
            for x in (1, 3):
                mix.add(tb0 + x * beat, s, 0.5)
            for i in range(8):
                mix.add(tb0 + (i * 0.5 + (0.08 if i % 2 else 0.0)) * beat, h, 0.18)
            for m in LOOP_KEYS[bar % 2]:
                mix.add(tb0, D.tone(hz(m + tr), bar_s * 0.9, "sine", 1.2), 0.05)
            mix.add(tb0, D.tone(hz(LOOP_KEYS[bar % 2][0] - 24 + tr), bar_s * 0.5, "sine", 0.6), 0.3)
            if b.style == "loophook" and bar % 2 == 0:
                for off, ln, m in D.HOOK:
                    mix.add(tb0 + off * beat, D.tone(hz(m + tr), ln * beat, "square", 0.6), 0.1)
            continue
        if b.style == "ballad":  # soft sine piano arpeggio, no drums
            chord = [m + tr for m in VERSE[bar % 4]]
            for i in range(8):
                mix.add(tb0 + i * beat / 2, D.tone(hz(chord[i % 3]), beat, "sine", 0.6), 0.06)
            mix.add(tb0, D.tone(hz(chord[0] - 12), bar_s, "sine", 2.0), 0.08)
            continue
        if b.style == "grad":  # gradual build: density grows with `level`, harmony changes via `tr`
            chord = [m + tr for m in BRIDGE[bar % 4]]
            for m in chord:
                mix.add(tb0, D.tone(hz(m), bar_s, "sine", 3.0), 0.05 + 0.03 * b.level)
            for q in range(4):
                tb = tb0 + q * beat
                if b.level >= 0.3 and q in (0, 2):
                    mix.add(tb, k, 0.4 + 0.5 * b.level)
                if b.level >= 0.5 and q in (1, 3):
                    mix.add(tb, s, 0.2 + 0.3 * b.level)
                if b.level >= 0.7:
                    for x in (0.0, 0.5):
                        mix.add(tb + x * beat, h, 0.1 + 0.15 * b.level)
                if b.level >= 0.2:
                    mix.add(tb, D.tone(hz(chord[0] - 24), beat, "square", 0.25), 0.1 + 0.15 * b.level)
            if b.level >= 0.9 and bar % 2 == 0:
                for off, ln, m in D.HOOK:
                    mix.add(tb0 + off * beat, D.tone(hz(m + tr), ln * beat, "square", 0.8), 0.12)
            continue
        prog = {"verse": VERSE, "vfull": VERSE, "chorus": CHORUS, "bridge": BRIDGE, "inst": INST}[b.style]
        chord = [m + tr for m in prog[bar % len(prog)]]
        loud = b.style in ("chorus", "inst", "vfull")
        for q in range(4):
            tb = tb0 + q * beat
            if loud:
                mix.add(tb, k, 0.9)
                if q in (1, 3):
                    mix.add(tb, s, 0.5)
                for x in (0.0, 0.5):
                    mix.add(tb + x * beat, h, 0.25)
                    mix.add(tb + x * beat, D.tone(hz(chord[0] - 24), beat / 2, "square", 0.2), 0.22)
            elif b.style == "verse":
                if q in (0, 2):
                    mix.add(tb, k, 0.65)
                if q in (1, 3):
                    mix.add(tb, s, 0.35)
                mix.add(tb, D.tone(hz(chord[0] - 24), beat, "sine", 0.3), 0.3)
            elif b.style == "bridge":
                if q == 2:
                    mix.add(tb, s, 0.3)
                mix.add(tb, D.tone(hz(chord[(q + bar) % 3] + 24), beat, "sine", 0.6), 0.1)
        if b.style in ("verse", "vfull"):
            for m in chord:
                for x in (0, 1.5, 3):
                    mix.add(tb0 + x * beat, D.tone(hz(m), 0.4, "sine", 0.15), 0.07)
        if loud and b.style != "vfull":
            for m in chord:
                mix.add(tb0, D.tone(hz(m + 12), bar_s, "saw", 1.5), 0.06)
            if b.style == "chorus" and bar % 2 == 0:
                for off, ln, m in D.HOOK:
                    mix.add(tb0 + off * beat, D.tone(hz(m + tr), ln * beat, "square", 0.8), 0.12)
            if b.style == "inst":  # a different, busier lead riff (no voice)
                for i in range(8):
                    mix.add(tb0 + i * beat / 2, D.tone(hz(chord[i % 3] + 24), beat / 2, "square", 0.3), 0.08)
        elif b.style == "bridge":
            for m in chord:
                mix.add(tb0, D.tone(hz(m), bar_s, "sine", 3.0), 0.08)


def render(spec: TrackSpec) -> np.ndarray:
    rng = np.random.default_rng(spec.seed)
    n = round(spec.duration_s * SR)
    mix = D.Mixer(n, rng)
    t = 0.0
    for b in spec.blocks:
        _block(_Scaled(mix, b.gain), rng, t, b, spec.bar_s)
        if b.vocal:
            _add_vocal(mix, rng, t, b.bars, spec.bar_s, b.vocal, b.tr)
        t += b.bars * spec.bar_s
    y = mix.buf
    return (y / (np.max(np.abs(y)) + 1e-9) * 0.89).astype(np.float32)


def to_item(spec: TrackSpec, audio: str) -> Item:
    sections, picks, t = [], [], 0.0
    for b in spec.blocks:
        end = t + b.bars * spec.bar_s
        if sections and sections[-1]["label"] == (b.label or b.style) and sections[-1]["function"] == b.function \
                and sections[-1]["_best"] == b.best:
            sections[-1]["end_s"] = round(end, 3)  # merge contiguous identical blocks
        else:
            sections.append({"start_s": round(t, 3), "end_s": round(end, 3), "label": b.label or b.style,
                             "function": b.function, "_best": b.best})
        t = end
    for s in sections:
        if s.pop("_best"):
            picks.append({"start_s": s["start_s"], "end_s": s["end_s"]})
    return Item.model_validate({
        "schema": "soundseed-eval/1", "id": spec.name, "source": "synthetic", "audio": audio,
        "duration_s": round(spec.duration_s, 3), "sections": sections,
        "annotators": [{"id": "construction", "picks": picks}],
        "tags": list(spec.tags), "notes": spec.notes,
    })


# ------------------------------------------------------------------------------------------ cases
def B(style, bars, function, *, best=False, tr=0, vocal=None, label="", level=1.0, gain=1.0) -> Block:
    return Block(style, bars, tr, vocal, level, label or style, function, best, gain)


INTRO, OUTRO = B("pad", 4, "intro", label="intro"), B("pad", 4, "outro", label="outro")

SPECS: tuple[TrackSpec, ...] = (
    TrackSpec("verse-chorus-bridge-drop", (
        INTRO, B("verse", 8, "verse"), B("chorus", 8, "chorus", best=True), B("verse", 8, "verse"),
        B("chorus", 8, "chorus", best=True), B("bridge", 8, "bridge"), B("build", 4, "build"),
        B("drop", 8, "drop"), B("chorus", 8, "chorus", best=True), OUTRO),
        tags=("pop", "instrumental"), notes="Classic form; same blocks as tests/music/synth_tracks.py VCB."),
    TrackSpec("through-composed", (
        INTRO, B("verse", 6, "verse"), B("bridge", 6, "bridge", tr=3), B("chorus", 6, "chorus", best=True, tr=5),
        B("drop", 6, "drop"), B("verse", 6, "verse", tr=-4, label="verse2"),
        B("bridge", 6, "bridge", tr=-2, label="bridge2"), B("pad", 4, "outro", tr=6, label="outro")),
        tags=("no-repetition",), notes="Nothing repeats exactly; one hook section."),
    TrackSpec("repetitive-loop", (B("chorus", 30, "chorus", best=True),),
              tags=("sanity",), notes="One 2-bar loop for 60 s: every excerpt is a hit (sanity check)."),
    TrackSpec("short-25s", (B("verse", 6, "verse"), B("chorus", 6, "chorus", best=True)),
              tags=("short",), notes="24 s; barely longer than the longest excerpt."),
    TrackSpec("modulated-final-chorus", (
        INTRO, B("verse", 8, "verse", vocal="verse"), B("chorus", 8, "chorus", best=True, vocal="chorus"),
        B("verse", 8, "verse", vocal="verse"), B("chorus", 8, "chorus", best=True, vocal="chorus"),
        B("bridge", 6, "bridge"), B("chorus", 8, "chorus", best=True, tr=2, vocal="chorus", label="chorus+2"),
        B("chorus", 4, "chorus", best=True, tr=2, vocal="chorus", label="chorus+2"), OUTRO),
        tags=("modulation", "vocal"), notes="Final chorus transposed up 2 semitones (truck-driver change)."),
    TrackSpec("gradual-build", (
        B("grad", 6, "intro", level=0.0, tr=0, label="g0"), B("grad", 6, "verse", level=0.25, tr=2, label="g1"),
        B("grad", 6, "verse", level=0.45, tr=-3, label="g2"), B("grad", 6, "pre-chorus", level=0.65, tr=5, label="g3"),
        B("grad", 6, "build", level=0.8, tr=-1, label="g4"), B("grad", 8, "chorus", level=1.0, tr=3, label="g5", best=True),
        B("pad", 3, "outro", tr=3, label="outro")),
        tags=("no-repetition", "gradual"), notes="Density rises block by block; harmony never repeats; climax last."),
    TrackSpec("edm-build-drop", (
        B("pad", 8, "intro", label="intro"), B("build", 4, "build"), B("drop", 8, "drop", best=True),
        B("pad", 8, "breakdown", label="breakdown", tr=-2), B("build", 4, "build"), B("drop", 8, "drop", best=True),
        OUTRO),
        tags=("edm",), notes="Build-up then drop, twice; no chorus in the pop sense (chorus F1 undefined)."),
    TrackSpec("hiphop-loop-hook", (
        B("loop", 4, "intro", label="intro"), B("loop", 8, "verse", vocal="rap", label="verse"),
        B("loophook", 8, "hook", best=True, vocal="chorus", label="hook"), B("loop", 8, "verse", vocal="rap", label="verse"),
        B("loophook", 8, "hook", best=True, vocal="chorus", label="hook"), B("loop", 8, "verse", vocal="rap", label="verse"),
        B("loophook", 8, "hook", best=True, vocal="chorus", label="hook")),
        bpm=90.0, tags=("hip-hop", "vocal", "loop"),
        notes="One beat loop throughout; hook = loop + melodic lead + sung line; verses = rhythmic monotone voice."),
    TrackSpec("ballad-late-chorus", (
        B("pad", 4, "intro", label="intro"), B("ballad", 12, "verse", vocal="verse", label="verse"),
        B("ballad", 12, "verse", vocal="verse", label="verse"), B("bridge", 4, "pre-chorus", label="pre"),
        B("chorus", 8, "chorus", best=True, vocal="chorus"), OUTRO),
        tags=("ballad", "vocal", "late-chorus"), notes="Single chorus starting at 64 s of 88 s."),
    TrackSpec("long-intro", (
        B("pad", 24, "intro", label="intro"), B("verse", 8, "verse"), B("chorus", 8, "chorus", best=True),
        B("verse", 8, "verse"), B("chorus", 8, "chorus", best=True), OUTRO),
        tags=("long-intro",), notes="48 s ambient intro before anything happens."),
    TrackSpec("vocal-only-in-some-sections", (
        INTRO, B("verse", 8, "verse", vocal="verse"), B("chorus", 8, "chorus", best=True, vocal="chorus"),
        B("inst", 8, "instrumental", gain=1.4), B("verse", 8, "verse", vocal="verse"),
        B("chorus", 8, "chorus", best=True, vocal="chorus"), B("inst", 8, "instrumental", gain=1.4), OUTRO),
        tags=("vocal",),
        notes="Instrumental breaks (no voice) LOUDER than the sung choruses and repeated as often: tests vocal presence."),
    TrackSpec("loud-verse", (
        INTRO, B("vfull", 8, "verse", vocal="verse", label="verse", gain=1.15),
        B("chorus", 8, "chorus", best=True, vocal="chorus"), B("vfull", 8, "verse", vocal="verse", label="verse", gain=1.15),
        B("chorus", 8, "chorus", best=True, vocal="chorus"), B("bridge", 4, "bridge"),
        B("chorus", 8, "chorus", best=True, vocal="chorus"), OUTRO),
        tags=("vocal", "verse-vs-chorus"),
        notes="Verses as loud as choruses (full drums) and repeated: only harmony, hook and melody separate them."),
    TrackSpec("instrumental", (
        INTRO, B("verse", 8, "verse"), B("chorus", 8, "chorus", best=True), B("verse", 8, "verse"),
        B("chorus", 8, "chorus", best=True), B("bridge", 8, "bridge"), B("chorus", 8, "chorus", best=True), OUTRO),
        tags=("instrumental",), notes="No voice anywhere; chorus carries an instrumental hook."),
)


def demo_item(audio: str) -> Item:
    """The committed demo song (assets/demo), whose section map is defined in make_demo_track.py."""
    sections = [{"start_s": a, "end_s": b, "label": n, "function": n} for n, a, b in D.section_times()]
    picks = [{"start_s": a, "end_s": b} for n, a, b in D.section_times() if n == "chorus"]
    return Item.model_validate({
        "schema": "soundseed-eval/1", "id": "demo-track", "source": "synthetic", "audio": audio,
        "duration_s": D.DURATION_S, "sections": sections, "annotators": [{"id": "construction", "picks": picks}],
        "tags": ["pop", "instrumental"], "notes": "assets/demo/soundseed-demo-track.wav",
    })


DEMO_TRACK = REPO / "assets" / "demo" / "soundseed-demo-track.wav"
NAMES = ("demo-track",) + tuple(s.name for s in SPECS)
