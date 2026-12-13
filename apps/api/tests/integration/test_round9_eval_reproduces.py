"""qa-5, round 9 — the excerpt evaluation harness reproduces the committed round-6 result on this machine.

Runs `scripts/eval_excerpts.py` (real music engine, its 14 built-in synthetic tracks, no network) into a temp
file and compares every quality metric with `docs/research/eval-round6-final.json` (hit@1 0.93). Timing
metrics are machine-dependent and not compared.
"""
from __future__ import annotations

import json
import subprocess
import sys

from .conftest import REPO

TIMING = {"analysis_s", "normalize_s"}


def test_eval_harness_reproduces_round6_final(tmp_path):
    out = tmp_path / "eval.json"
    env = {"PATH": "/usr/bin:/bin:/opt/homebrew/bin:/usr/local/bin",
           "PYTHONPATH": f"{REPO / 'apps/api'}:{REPO / 'packages/contracts'}", "HOME": str(tmp_path)}
    r = subprocess.run([sys.executable, str(REPO / "scripts/eval_excerpts.py"), "--json", str(out)], cwd=str(REPO),
                       env=env, capture_output=True, text=True, timeout=900, shell=False, check=False)
    assert r.returncode == 0, r.stderr[-2000:]
    new = json.loads(out.read_text("utf-8"))
    ref = json.loads((REPO / "docs/research/eval-round6-final.json").read_text("utf-8"))
    a_new, a_ref = new["aggregate"]["synthetic"], ref["aggregate"]["synthetic"]
    assert a_new["n_items"] == a_ref["n_items"] == 14 and a_new["n_errors"] == 0
    assert round(a_new["hit1"]["mean"], 2) == 0.93 and a_new["hit3"]["mean"] == 1.0
    for k, v in a_ref.items():
        if isinstance(v, dict) and k not in TIMING:
            assert abs(a_new[k]["mean"] - v["mean"]) < 1e-3, (k, a_new[k], v)
            assert a_new[k]["n"] == v["n"], k
    # per item: same top-1 hit (the aggregate could hide compensating changes)
    def per_item(doc):
        return {it["id"]: it.get("metrics", it).get("hit1") for it in doc["items"]}

    assert per_item(new) == per_item(ref)
