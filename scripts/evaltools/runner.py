"""Run the REAL music engine (normalize → analyze) on annotated items and score its output.

Everything runs locally in a temporary directory; no network, no API keys, nothing written to the repo
unless the caller asks for an output file.
"""
from __future__ import annotations

import datetime as _dt
import json
import shutil
import tempfile
import time
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path

import soundfile as sf

from . import metrics as M
from . import synth
from .acoustic import selection_similarity
from .schema import Item

HARNESS_VERSION = "soundseed-eval-harness/1"
RESULT_SCHEMA = "soundseed-eval-result/1"
REPO = synth.REPO

# (key, column title, direction) — direction: +1 higher is better, -1 lower is better, 0 descriptive.
METRICS: tuple[tuple[str, str, int], ...] = (
    ("hit1", "hit@1", 1),
    ("hit3", "hit@3", 1),
    ("chorus_f1", "chorus F1", 1),
    ("boundary_f05", "boundary F@0.5 s", 1),
    ("boundary_f3", "boundary F@3 s", 1),
    ("pairwise_f", "section PWF", 1),
    ("start_err_top1_s", "start err top-1 (s)", -1),
    ("start_err_mean_s", "start err mean (s)", -1),
    ("acoustic_sim", "mean pairwise acoustic sim", 0),
    ("analysis_s", "analysis time (s)", -1),
)


@dataclass(frozen=True)
class Case:
    item: Item
    audio: Path


# ------------------------------------------------------------------------------------------ inputs
def synthetic_cases(tmp: Path, names: Iterable[str] | None = None) -> list[Case]:
    """Render the synthetic tracks into ``tmp`` (deterministic) and return them with their ground truth."""
    wanted = set(names) if names else None
    out: list[Case] = []
    if (wanted is None or "demo-track" in wanted) and synth.DEMO_TRACK.is_file():
        out.append(Case(synth.demo_item(synth.DEMO_TRACK.name), synth.DEMO_TRACK))
    for spec in synth.SPECS:
        if wanted is not None and spec.name not in wanted:
            continue
        p = Path(tmp) / f"{spec.name}.wav"
        sf.write(str(p), synth.render(spec), synth.SR, subtype="PCM_16", format="WAV")
        out.append(Case(synth.to_item(spec, p.name), p))
    if wanted is not None and (missing := wanted - {c.item.id for c in out}):
        raise ValueError(f"unknown synthetic track(s): {', '.join(sorted(missing))}")
    return out


def make_engine(**overrides):
    """The product's music engine with default settings (overrides are EngineSettings fields)."""
    from app.services.music import get_engine
    from soundseed_contracts.engines import EngineSettings

    ffmpeg, ffprobe = shutil.which("ffmpeg"), shutil.which("ffprobe")
    if not ffmpeg or not ffprobe:
        raise RuntimeError("ffmpeg/ffprobe not found on PATH")
    settings = EngineSettings(assets_dir=REPO / "assets", ffmpeg_path=str(Path(ffmpeg).resolve()),
                              ffprobe_path=str(Path(ffprobe).resolve()), **overrides)
    return get_engine(settings)


# ------------------------------------------------------------------------------------------ scoring
def score_output(item: Item, duration: float, segments: Sequence[tuple[float, float, float, str]],
                 sections: Sequence[tuple[float, float, str]], chorus: Sequence[tuple[float, float]]) -> dict:
    """All per-item metrics from the engine output (pure; used by the runner and the tests).

    ``segments``: (start, end, score, type) in the engine's order; ranked here by score (stable).
    """
    ranked = [(a, b) for a, b, _, _ in sorted(segments, key=lambda s: -s[2])]
    best = item.best_parts()
    cf = M.interval_f1(chorus, item.chorus_spans())
    ref_sections = [(s.start_s, s.end_s, s.label) for s in item.sections]
    ref_b = M.internal_boundaries([(a, b) for a, b, _ in ref_sections], duration) if ref_sections else []
    est_b = M.internal_boundaries([(a, b) for a, b, _ in sections], duration)
    starts = item.section_starts()
    out = {
        "hit1": M.hit_at_k(ranked, best, 1),
        "hit3": M.hit_at_k(ranked, best, 3),
        "chorus_f1": cf["f1"] if cf else None,
        "chorus_precision": cf["precision"] if cf else None,
        "chorus_recall": cf["recall"] if cf else None,
        "boundary_f05": M.boundary_f(est_b, ref_b, 0.5) if ref_sections else None,
        "boundary_f3": M.boundary_f(est_b, ref_b, 3.0) if ref_sections else None,
        "pairwise_f": M.pairwise_f(sections, ref_sections, duration) if ref_sections else None,
        "start_err_top1_s": M.start_error(ranked[0][0], starts) if ranked else None,
        "start_err_mean_s": M.mean(M.start_error(a, starts) for a, _ in ranked),
    }
    if len(item.annotators) >= 2:  # engine vs each annotator separately, comparable to human-human agreement
        per = [a.ranked() for a in item.annotators]
        out["hit1_per_annotator"] = M.mean(M.hit_at_k(ranked, p, 1) for p in per)
        out["hit3_per_annotator"] = M.mean(M.hit_at_k(ranked, p, 3) for p in per)
    return out


def evaluate_case(engine, case: Case, tmp: Path) -> dict:
    from soundseed_contracts.engines import EngineError
    from soundseed_contracts.models import CampaignBrief

    item = case.item
    row: dict = {"id": item.id, "source": item.source, "tags": list(item.tags), "error": None,
                 "n_annotators": len(item.annotators), "best_parts": M.merge(item.best_parts())}
    if len(item.annotators) >= 2:
        row["agreement"] = M.annotator_agreement({a.id: a.ranked() for a in item.annotators})
    work = Path(tempfile.mkdtemp(prefix="case-", dir=tmp))
    try:
        t0 = time.perf_counter()
        canon = engine.normalize(case.audio, work)
        t1 = time.perf_counter()
        res = engine.analyze(canon.path, CampaignBrief(song_title="Evaluation", artist_name="Soundseed"))
        t2 = time.perf_counter()
    except EngineError as exc:  # the engine refused the item: a miss for hit@k, nothing else is defined
        row["error"] = exc.code
        row["metrics"] = {"hit1": 0.0 if item.best_parts() else None, "hit3": 0.0 if item.best_parts() else None}
        return row
    duration = res.track.duration_s
    segs = [(s.start_s, s.end_s, s.score, s.segment_type.value) for s in res.segments]
    sections = [(s.start_s, s.end_s, s.label) for s in res.sections]
    chorus = [(s.start_s, s.end_s) for s in res.chorus_candidates]
    m = score_output(item, duration, segs, sections, chorus)
    ranked = sorted(segs, key=lambda s: -s[2])
    m["acoustic_sim"] = selection_similarity(canon.path, [(a, b) for a, b, _, _ in ranked])
    m["analysis_s"] = round(t2 - t1, 2)
    m["normalize_s"] = round(t1 - t0, 2)
    row.update({
        "duration_s": round(duration, 3), "analysis_version": res.analysis_version,
        "excerpts": [{"start_s": a, "end_s": b, "score": sc, "type": ty} for a, b, sc, ty in ranked],
        "engine_sections": [{"start_s": a, "end_s": b, "label": lab} for a, b, lab in sections],
        "engine_chorus": [{"start_s": a, "end_s": b} for a, b in chorus],
        "metrics": {k: (round(v, 4) if isinstance(v, float) else v) for k, v in m.items()},
    })
    return row


def aggregate(rows: Sequence[dict]) -> dict:
    """Means per ground-truth source (sources are never mixed: synthetic ≠ taste)."""
    out: dict[str, dict] = {}
    for src in sorted({r["source"] for r in rows}):
        rs = [r for r in rows if r["source"] == src]
        agg: dict = {"n_items": len(rs), "n_errors": sum(1 for r in rs if r["error"])}
        keys = [k for k, _, _ in METRICS] + ["hit1_per_annotator", "hit3_per_annotator", "normalize_s",
                                              "chorus_precision", "chorus_recall"]
        for k in keys:
            vals = [r["metrics"].get(k) for r in rs]
            vals = [v for v in vals if v is not None]
            if vals:
                agg[k] = {"mean": round(sum(vals) / len(vals), 4), "n": len(vals)}
        ag = [r["agreement"] for r in rs if r.get("agreement")]
        if ag:
            agg["agreement"] = {k: {"mean": round(M.mean(a[k] for a in ag), 4), "n": len(ag)}
                                for k in ("hit1", "hit_any", "start_diff_s") if M.mean(a[k] for a in ag) is not None}
        out[src] = agg
    return out


def run(cases: Sequence[Case], engine=None, label: str = "") -> dict:
    engine = engine or make_engine()
    with tempfile.TemporaryDirectory(prefix="soundseed-eval-") as td:
        rows = [evaluate_case(engine, c, Path(td)) for c in cases]
    versions = sorted({r["analysis_version"] for r in rows if r.get("analysis_version")})
    return {
        "schema": RESULT_SCHEMA,
        "harness_version": HARNESS_VERSION,
        "label": label,
        "generated_at": _dt.datetime.now(_dt.UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "engine": {"analysis_version": versions,
                   "segment_diversity_weight": engine.settings.segment_diversity_weight,
                   "segment_min_relevance_ratio": engine.settings.segment_min_relevance_ratio},
        "items": rows,
        "aggregate": aggregate(rows),
    }


# ------------------------------------------------------------------------------------------ output
def _f(v, key: str = "") -> str:
    if v is None:
        return "–"
    if key in ("hit1", "hit3") and v in (0.0, 1.0):
        return "✓" if v == 1.0 else "✗"
    if key.endswith("_s"):
        return f"{v:.1f}"
    return f"{v:.2f}"


def to_markdown(result: dict) -> str:
    lines = [f"Harness `{result['harness_version']}` · engine `{', '.join(result['engine']['analysis_version']) or '?'}`"
             f" · diversity weight {result['engine']['segment_diversity_weight']}"
             + (f" · {result['label']}" if result.get("label") else ""), ""]
    lines += ["| item | source | top-3 excerpts (s, by score) | " + " | ".join(t for _, t, _ in METRICS) + " |",
              "|---|---|---|" + "---|" * len(METRICS)]
    for r in result["items"]:
        if r["error"]:
            ex = f"engine error `{r['error']}`"
        else:
            ex = ", ".join(f"{e['start_s']:.1f}–{e['end_s']:.1f}" for e in r["excerpts"][:3])
        cells = [_f(r["metrics"].get(k), k) for k, _, _ in METRICS]
        lines.append(f"| {r['id']} | {r['source']} | {ex} | " + " | ".join(cells) + " |")
    lines += ["", "**Aggregate (mean over items where the metric is defined; n in brackets)**", "",
              "| source | items | errors | " + " | ".join(t for _, t, _ in METRICS) + " |",
              "|---|---|---|" + "---|" * len(METRICS)]
    for src, agg in result["aggregate"].items():
        cells = [f"{_f(agg[k]['mean'], k if k not in ('hit1', 'hit3') else '')} ({agg[k]['n']})" if k in agg else "–"
                 for k, _, _ in METRICS]
        lines.append(f"| {src} | {agg['n_items']} | {agg['n_errors']} | " + " | ".join(cells) + " |")
    ag_rows = [(src, agg) for src, agg in result["aggregate"].items() if "agreement" in agg]
    if ag_rows:
        lines += ["", "**Inter-annotator agreement (the ceiling) vs the engine, per annotator**", "",
                  "| source | items | human hit@1 | human hit@any | human start diff (s) | engine hit@1 | engine hit@3 |",
                  "|---|---|---|---|---|---|---|"]
        for src, agg in ag_rows:
            a = agg["agreement"]

            def g(d, k, key=""):
                return _f(d[k]["mean"], key) if k in d else "–"
            lines.append(f"| {src} | {a.get('hit1', {}).get('n', 0)} | {g(a, 'hit1')} | {g(a, 'hit_any')} | "
                         f"{g(a, 'start_diff_s', 'x_s')} | {g(agg, 'hit1_per_annotator')} | {g(agg, 'hit3_per_annotator')} |")
    return "\n".join(lines) + "\n"


def load_result(path: Path) -> dict:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if data.get("schema") != RESULT_SCHEMA:
        raise ValueError(f"{Path(path).name}: not a {RESULT_SCHEMA} file")
    return data


def compare(old: dict, new: dict) -> str:
    """Markdown table of aggregate deltas (new - old) per source, then per-item changes."""
    lines = [f"Comparing `{old.get('label') or old['generated_at']}` → `{new.get('label') or new['generated_at']}`", "",
             "| source | metric | old | new | Δ | better? |", "|---|---|---|---|---|---|"]
    for src in sorted(set(old["aggregate"]) | set(new["aggregate"])):
        a, b = old["aggregate"].get(src, {}), new["aggregate"].get(src, {})
        for k, title, direction in METRICS:
            va, vb = a.get(k, {}).get("mean"), b.get(k, {}).get("mean")
            if va is None and vb is None:
                continue
            d = None if va is None or vb is None else vb - va
            verdict = "–" if d is None or direction == 0 or abs(d) < 1e-9 else ("yes" if d * direction > 0 else "no")
            lines.append(f"| {src} | {title} | {_f(va, 'x' if k in ('hit1', 'hit3') else k)} | "
                         f"{_f(vb, 'x' if k in ('hit1', 'hit3') else k)} | {'–' if d is None else f'{d:+.3f}'} | {verdict} |")
    olds = {r["id"]: r for r in old["items"]}
    changed = ["", "**Per-item changes (hit@1, hit@3, chorus F1, boundary F@3 s, top-1 excerpt)**", "",
               "| item | metric | old | new |", "|---|---|---|---|"]
    n0 = len(changed)
    for r in new["items"]:
        o = olds.get(r["id"])
        if o is None:
            changed.append(f"| {r['id']} | (new item) | – | – |")
            continue
        for k in ("hit1", "hit3", "chorus_f1", "boundary_f3"):
            va, vb = o["metrics"].get(k), r["metrics"].get(k)
            if va != vb and not (va is not None and vb is not None and abs(va - vb) < 1e-3):
                changed.append(f"| {r['id']} | {k} | {_f(va, k)} | {_f(vb, k)} |")
        ta = o.get("excerpts", [{}])[0] if o.get("excerpts") else {}
        tb = r.get("excerpts", [{}])[0] if r.get("excerpts") else {}
        if (ta.get("start_s"), ta.get("end_s")) != (tb.get("start_s"), tb.get("end_s")):
            fmt = (lambda e: f"{e['start_s']:.1f}–{e['end_s']:.1f}" if e else "–")
            changed.append(f"| {r['id']} | top-1 excerpt | {fmt(ta)} | {fmt(tb)} |")
    if len(changed) == n0:
        changed.append("| (none) | | | |")
    return "\n".join(lines + changed) + "\n"
