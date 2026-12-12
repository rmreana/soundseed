"""Held-out synthetic tracks (music-engine-5, round 6) — NOT part of the manager's 14-track harness.

They exist to check that scoring changes made while looking at the harness generalise: different seeds,
tempi and forms from ``scripts/evaltools/synth.py`` SPECS, built with the same block vocabulary so the ground
truth is exact. As in the harness, the "best parts" are defined BY CONSTRUCTION (the chorus / hook /
climax); they measure structure recovery, not taste.

Run them through the harness runner (scratchpad or test)::

    cases = heldout_cases(tmp_dir)
    result = runner.run(cases, runner.make_engine())
"""
from __future__ import annotations

import sys
from pathlib import Path

import soundfile as sf

REPO = Path(__file__).resolve().parents[4]
if str(REPO / "scripts") not in sys.path:
    sys.path.insert(0, str(REPO / "scripts"))

from evaltools import runner, synth
from evaltools.synth import B, TrackSpec

PAD4 = B("pad", 4, "intro", label="intro")

HELDOUT: tuple[TrackSpec, ...] = (
    TrackSpec("ho-late-hook-vocal", (
        PAD4, B("verse", 8, "verse", vocal="verse"), B("verse", 8, "verse", vocal="verse"),
        B("bridge", 4, "pre-chorus", label="pre"), B("verse", 8, "verse", vocal="verse"),
        B("chorus", 8, "chorus", best=True, vocal="chorus"), B("pad", 4, "outro", label="outro")),
        bpm=100.0, seed=23, tags=("vocal", "late-chorus"),
        notes="Three sung verses, one sung chorus near the end (≈ 77 % into the track)."),
    TrackSpec("ho-instrumental-single-climax", (
        B("pad", 6, "intro", label="intro"), B("verse", 8, "verse"), B("bridge", 6, "bridge", tr=2),
        B("build", 4, "build"), B("inst", 8, "chorus", best=True, gain=1.2, label="climax"),
        B("pad", 6, "outro", label="outro", tr=-2)),
        bpm=128.0, seed=31, tags=("instrumental", "no-repetition"),
        notes="No voice, nothing repeats; one loud climax after a build."),
    TrackSpec("ho-two-hooks", (
        PAD4, B("verse", 8, "verse", vocal="verse"), B("chorus", 8, "chorus", best=True, vocal="chorus"),
        B("inst", 4, "hook", best=True, label="hook2"), B("verse", 8, "verse", vocal="verse"),
        B("chorus", 8, "chorus", best=True, vocal="chorus"), B("inst", 4, "hook", best=True, label="hook2"),
        B("pad", 4, "outro", label="outro")),
        bpm=110.0, seed=41, tags=("vocal", "two-hooks"),
        notes="A sung chorus and a different instrumental post-chorus hook; both count as best parts."),
    TrackSpec("ho-long-outro", (
        PAD4, B("verse", 8, "verse", vocal="verse"), B("chorus", 8, "chorus", best=True, vocal="chorus"),
        B("verse", 8, "verse", vocal="verse"), B("chorus", 8, "chorus", best=True, vocal="chorus"),
        B("ballad", 8, "outro", label="outro"), B("pad", 12, "outro", label="outro2")),
        bpm=124.0, seed=53, tags=("vocal", "long-outro"),
        notes="Two sung choruses, then a 20-bar quiet outro (≈ 39 % of the track)."),
    TrackSpec("ho-short-choruses-rap", (
        B("loop", 4, "intro", label="intro"), B("loop", 8, "verse", vocal="rap", label="verse"),
        B("chorus", 4, "chorus", best=True, vocal="chorus"), B("loop", 8, "verse", vocal="rap", label="verse"),
        B("chorus", 4, "chorus", best=True, vocal="chorus"), B("loop", 8, "verse", vocal="rap", label="verse"),
        B("chorus", 4, "chorus", best=True, vocal="chorus"), B("loop", 2, "outro", label="outro")),
        bpm=96.0, seed=67, tags=("vocal", "hip-hop"),
        notes="Rapped verses over a beat loop, short (4-bar) sung pop choruses."),
)
NAMES = tuple(s.name for s in HELDOUT)


def heldout_cases(tmp: Path, names: tuple[str, ...] | None = None) -> list[runner.Case]:
    """Render the held-out tracks into ``tmp`` and return harness cases with their ground truth."""
    out = []
    for spec in HELDOUT:
        if names is not None and spec.name not in names:
            continue
        p = Path(tmp) / f"{spec.name}.wav"
        sf.write(str(p), synth.render(spec), synth.SR, subtype="PCM_16", format="WAV")
        out.append(runner.Case(synth.to_item(spec, p.name), p))
    return out
