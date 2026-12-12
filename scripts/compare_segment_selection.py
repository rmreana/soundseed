#!/usr/bin/env python3
"""Compare the legacy excerpt selector with the diversity-aware (MMR) selector on the same tracks.

Tracks: ``assets/demo/soundseed-demo-track.wav`` plus synthesized tracks generated in code
(``apps/api/tests/music/synth_tracks.py``: verse/chorus/bridge/drop, through-composed, repetitive loop,
25 s short track, a song with a synthetic voice and the same song with a steady synth lead). Each track goes through the real engine (normalize → analyze) in a temp dir; the
legacy selection is computed on the same analysis context. Nothing is written to the repository.

Usage (from the repo root)::

    PYTHONPATH=apps/api:packages/contracts python scripts/compare_segment_selection.py [--weight 0.35] [--md OUT.md]
    PYTHONPATH=apps/api:packages/contracts python scripts/compare_segment_selection.py --sweep 0,0.1,0.2,0.35,0.5,0.7,1

``--sweep`` prints, per track and weight, the engine's mean pairwise similarity of the selection
(``diversity.set_redundancy`` on the selection descriptors) and the selected spans, instead of the
legacy/MMR comparison.

Metrics per selection: excerpts (start-end type score), dominant section labels, mean pairwise acoustic
similarity (diversity.similarity_parts()["acoustic"], descriptors standardised over the candidate
pool), minimum distance between excerpt centres, distinct section instances / repetition labels,
mean and minimum heuristic score. Scores are heuristic suitability estimates, not predictions.
"""
from __future__ import annotations

import argparse
import itertools
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(REPO / "apps" / "api"), str(REPO / "packages" / "contracts")]

import numpy as np
import soundfile as sf
from app.services.music import diversity, get_engine, segments
from app.services.music.engine import LocalMusicEngine
from soundseed_contracts.engines import EngineSettings
from soundseed_contracts.models import CampaignBrief
from tests.music import synth_tracks as st


def _ctx_from_engine(engine: LocalMusicEngine, path: Path) -> tuple[segments.Context, object]:
    """Run analyze() and capture the exact selection context it built (including unit descriptors)."""
    captured: dict = {}
    original = segments.propose

    def spy(ctx, warnings, **kw):
        captured["ctx"] = ctx
        return original(ctx, warnings, **kw)

    segments.propose = spy
    try:
        result = engine.analyze(path, CampaignBrief(song_title="Compare", artist_name="Soundseed"))
    finally:
        segments.propose = original
    return captured["ctx"], result


def metrics(ctx: segments.Context, segs) -> dict:
    scored = segments.candidates(ctx, [])
    pool = [(a, b) for _, a, b, _ in scored]
    spans = [(s.start_s, s.end_s) for s in segs]
    d = diversity.build_descriptors(ctx, pool + spans)[len(pool):]
    centres = [(a + b) / 2 for a, b in spans]
    dist = min((abs(x - y) for x, y in itertools.combinations(centres, 2)), default=float("nan"))
    scores = [s.score for s in segs]
    return {
        "excerpts": ", ".join(f"{s.start_s:.1f}-{s.end_s:.1f} {s.segment_type.value.lower()} {s.score:.1f}" for s in segs),
        "labels": "".join(x.dominant_label for x in d),
        "acoustic": diversity.mean_pairwise_similarity(d, "acoustic"),
        "similarity": diversity.mean_pairwise_similarity(d, "similarity"),
        "min_dist": dist,
        "sections": len({x.dominant_section for x in d}),
        "groups": len({x.dominant_label for x in d}),
        "mean_score": float(np.mean(scores)) if scores else float("nan"),
        "min_score": min(scores) if scores else float("nan"),
    }


def tracks(tmp: Path):
    yield "demo (assets)", REPO / "assets" / "demo" / "soundseed-demo-track.wav"
    for name, (blocks, seconds) in st.TRACKS.items():
        p = tmp / f"{name}.wav"
        sf.write(str(p), st.render(blocks, seconds).astype(np.float32), st.SR, subtype="PCM_16", format="WAV")
        yield name, p
    # round 6: a song with a synthetic formant voice (last chorus +2 semitones), and the same arrangement
    # with a steady synth lead instead of the voice (vocal-detector false-positive case)
    for name, kw in (("vocal-song", {}), ("synth-lead-song", {"lead": "synth"})):
        p = tmp / f"{name}.wav"
        y, _ = st.render_with_voice(st.VOCAL_SONG, {"verse", "chorus"}, **kw)
        sf.write(str(p), y.astype(np.float32), st.SR, subtype="PCM_16", format="WAV")
        yield name, p


def sweep(weights: list[float], ratio: float, md: Path | None) -> int:
    rows = ["| track | " + " | ".join(f"w={w:g}" for w in weights) + " | non-increasing |",
            "|---|" + "---|" * (len(weights) + 1)]
    base = get_engine(EngineSettings(assets_dir=REPO / "assets"))
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        for name, src in tracks(tmp):
            out = tmp / f"norm-{abs(hash(name))}"
            out.mkdir()
            ctx, _ = _ctx_from_engine(base, base.normalize(src, out).path)
            scored = segments.candidates(ctx, [])
            descs = diversity.build_descriptors(ctx, [(a, b) for _, a, b, _ in scored])
            sim = diversity._SimCache(descs)
            cells, vals = [], []
            for w in weights:
                sel = diversity.select_mmr(scored, descs, w, ratio, [])
                r = diversity.set_redundancy(sel.picks, sim)
                vals.append(r)
                spans = " ".join(f"{scored[i][1]:.0f}-{scored[i][2]:.0f}{descs[i].dominant_label}" for i in sel.picks)
                cells.append(f"{r:.3f}<br>{spans}")
            ok = all(b <= a + 1e-9 for a, b in itertools.pairwise(vals))
            rows.append(f"| {name} | " + " | ".join(cells) + f" | {'yes' if ok else 'NO'} |")
    table = "\n".join(rows)
    print(table)
    if md:
        md.write_text(table + "\n", encoding="utf-8")
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--weight", type=float, default=0.35)
    ap.add_argument("--ratio", type=float, default=0.6)
    ap.add_argument("--md", type=Path, help="also write the markdown table to this file")
    ap.add_argument("--sweep", help="comma-separated weights: print a weight sweep table instead")
    args = ap.parse_args(argv)
    if args.sweep:
        return sweep([float(w) for w in args.sweep.split(",")], args.ratio, args.md)
    settings = EngineSettings(assets_dir=REPO / "assets", segment_diversity_weight=args.weight,
                              segment_min_relevance_ratio=args.ratio)
    engine = get_engine(settings)
    header = ("| track | selector | excerpts (start-end type score) | labels | mean acoustic sim | mean overall sim "
              "| min centre dist (s) | distinct sections / groups | mean / min score |")
    rows = [header,
            "|---|---|---|---|---|---|---|---|---|"]
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        for name, src in tracks(tmp):
            out = tmp / f"norm-{abs(hash(name))}"
            out.mkdir()
            canon = engine.normalize(src, out)
            ctx, result = _ctx_from_engine(engine, canon.path)
            legacy = segments.propose_legacy(ctx, [])
            for label, segs in (("legacy", legacy), (f"MMR w={args.weight}", result.segments)):
                m = metrics(ctx, segs)
                rows.append(
                    f"| {name} | {label} | {m['excerpts']} | {m['labels']} | {m['acoustic']:.2f} | {m['similarity']:.2f} "
                    f"| {m['min_dist']:.1f} | {m['sections']} / {m['groups']} | {m['mean_score']:.1f} / {m['min_score']:.1f} |"
                )
    table = "\n".join(rows)
    print(table)
    if args.md:
        args.md.write_text(table + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
