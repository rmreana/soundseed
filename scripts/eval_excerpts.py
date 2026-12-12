#!/usr/bin/env python3
"""Evaluate Soundseed's excerpt selection against ground truth (synthetic tracks, app human picks, owner set).

Runs the REAL music engine (normalize → analyze) on every item, then reports per item and per ground-truth
source: hit@1 / hit@3, chorus F1, boundary F@0.5 s / F@3 s, section pairwise F, start-point error, mean
pairwise acoustic similarity of the selection and analysis time; plus inter-annotator agreement (the
ceiling) for items with two or more annotators. Definitions and annotation schema:
``docs/research/EVALUATION.md``. Scores measure agreement with ground truth, never reach or virality.

Usage (from the repo root)::

    PYTHONPATH=apps/api:packages/contracts python scripts/eval_excerpts.py                # synthetic set
    PYTHONPATH=apps/api:packages/contracts python scripts/eval_excerpts.py \\
        --annotations ~/soundseed-eval --no-synthetic --json out.json --md out.md
    PYTHONPATH=apps/api:packages/contracts python scripts/eval_excerpts.py --compare old.json new.json
"""
from __future__ import annotations

import argparse
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
for _p in (REPO / "scripts", REPO / "apps" / "api", REPO / "packages" / "contracts"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

from evaltools import runner, schema


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--compare", nargs=2, type=Path, metavar=("OLD.json", "NEW.json"),
                    help="print the deltas between two result files and exit")
    ap.add_argument("--annotations", type=Path, action="append", default=[], metavar="DIR",
                    help="folder of soundseed-eval/1 JSON files (owner set or export_human_picks output); repeatable")
    ap.add_argument("--no-synthetic", action="store_true", help="skip the built-in synthetic tracks")
    ap.add_argument("--only", action="append", default=[], metavar="ID", help="evaluate only these item ids")
    ap.add_argument("--json", type=Path, help="write the full result JSON here")
    ap.add_argument("--md", type=Path, help="write the Markdown tables here")
    ap.add_argument("--label", default="", help="free label stored in the result (e.g. a git commit)")
    ap.add_argument("--diversity-weight", type=float, help="override EngineSettings.segment_diversity_weight")
    args = ap.parse_args(argv)

    if args.compare:
        print(runner.compare(runner.load_result(args.compare[0]), runner.load_result(args.compare[1])), end="")
        return 0

    overrides = {} if args.diversity_weight is None else {"segment_diversity_weight": args.diversity_weight}
    engine = runner.make_engine(**overrides)
    with tempfile.TemporaryDirectory(prefix="soundseed-eval-synth-") as td:
        cases: list[runner.Case] = []
        if not args.no_synthetic:
            from evaltools import synth
            names = [n for n in args.only if n in synth.NAMES] if args.only else None
            if not args.only or names:
                cases += runner.synthetic_cases(Path(td), names)
        for d in args.annotations:
            for item, audio in schema.load_dir(d):
                if not args.only or item.id in args.only:
                    cases.append(runner.Case(item, audio))
        ids = [c.item.id for c in cases]
        if len(set(ids)) != len(ids):
            print("error: duplicate item ids across sources", file=sys.stderr)
            return 2
        if not cases:
            print("error: nothing to evaluate", file=sys.stderr)
            return 2
        result = runner.run(cases, engine, label=args.label)
    md = runner.to_markdown(result)
    print(md, end="")
    if args.json:
        import json
        args.json.write_text(json.dumps(result, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    if args.md:
        args.md.write_text(md, encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
