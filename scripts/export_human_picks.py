#!/usr/bin/env python3
"""Export human excerpt picks from a Soundseed app database as ``soundseed-eval/1`` annotation files.

A "human pick" is an excerpt the user created or adjusted in the app: an ``audio_segments`` row with
``user_adjusted = 1`` or ``segment_type = "CUSTOM"``. One JSON file per campaign that has at least one
pick is written to ``--out``; its ``audio`` field is the absolute path of the campaign's canonical WAV in
storage. Feed the folder to ``scripts/eval_excerpts.py --annotations``.

Read-only: the database is opened with SQLite ``mode=ro`` and storage is only stat()ed. Nothing from
the campaign's free text (titles, lyrics, notes) is exported. Keep the output OUTSIDE the repository: it
contains local file paths.

Caveat: users adjust what the engine proposed, so these picks are biased towards the engine's own
proposals (anchoring); treat agreement on them as an upper bound.

Usage::

    python scripts/export_human_picks.py --db data/soundseed.db --storage data/storage --out ~/soundseed-picks
"""
from __future__ import annotations

import argparse
import json
import re
import sqlite3
import sys
from pathlib import Path
from urllib.parse import quote

REPO = Path(__file__).resolve().parents[1]
if str(REPO / "scripts") not in sys.path:
    sys.path.insert(0, str(REPO / "scripts"))

from evaltools.schema import Item

KEY_RE = re.compile(r"^([a-f0-9]{32})/track/([a-f0-9]{32})\.wav$")  # app.services.storage key format
ID_RE = re.compile(r"^[a-f0-9]{32}$")


def _ro_connect(db: Path) -> sqlite3.Connection:
    p = Path(db).resolve()
    if not p.is_file():
        raise FileNotFoundError("database file not found")
    con = sqlite3.connect(f"file:{quote(str(p))}?mode=ro", uri=True)
    con.execute("PRAGMA query_only = ON")
    return con


def _track_path(storage: Path, campaign_id: str, key: str) -> Path | None:
    m = KEY_RE.match(key or "")
    if not m or m.group(1) != campaign_id:
        return None
    root = storage.resolve()
    p = (root / key).resolve()
    if not p.is_relative_to(root) or not p.is_file():
        return None
    return p


def export(db: Path, storage: Path) -> tuple[list[Item], dict[str, int]]:
    """Build one Item per campaign with picks. Returns (items, counters)."""
    stats = {"campaigns": 0, "with_picks": 0, "picks": 0, "skipped_no_audio": 0, "skipped_invalid": 0}
    items: list[Item] = []
    con = _ro_connect(db)
    try:
        campaigns = con.execute(
            "SELECT c.id, t.storage_key, t.info FROM campaigns c JOIN tracks t ON t.campaign_id = c.id ORDER BY c.created_at, c.id"
        ).fetchall()
        for cid, key, info in campaigns:
            stats["campaigns"] += 1
            if not ID_RE.match(cid or ""):
                stats["skipped_invalid"] += 1
                continue
            rows = con.execute(
                "SELECT data, user_adjusted FROM audio_segments WHERE campaign_id = ? ORDER BY created_at, id", (cid,)
            ).fetchall()
            picks = []
            for data, adjusted in rows:
                d = json.loads(data) if isinstance(data, str) else (data or {})
                if not (adjusted or d.get("segment_type") == "CUSTOM"):
                    continue
                try:
                    a, b = float(d["start_s"]), float(d["end_s"])
                except (KeyError, TypeError, ValueError):
                    continue
                if b > a >= 0:
                    picks.append({"start_s": round(a, 3), "end_s": round(b, 3)})
            if not picks:
                continue
            audio = _track_path(storage, cid, key)
            if audio is None:
                stats["skipped_no_audio"] += 1
                continue
            try:
                duration = float((json.loads(info) if isinstance(info, str) else info or {}).get("duration_s") or 0) or None
            except (TypeError, ValueError, json.JSONDecodeError):
                duration = None
            try:
                item = Item.model_validate({
                    "schema": "soundseed-eval/1", "id": f"app-{cid[:16]}", "source": "human_picks",
                    "audio": str(audio), "duration_s": duration, "sections": [],
                    "annotators": [{"id": "app-user", "picks": picks[:10]}],
                    "tags": ["app-export"],
                    "notes": "Exported from the Soundseed app: excerpts the user created or adjusted.",
                })
            except ValueError:
                stats["skipped_invalid"] += 1
                continue
            items.append(item)
            stats["with_picks"] += 1
            stats["picks"] += len(item.annotators[0].picks)
    finally:
        con.close()
    return items, stats


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--db", type=Path, required=True, help="path of the app's SQLite database (opened read-only)")
    ap.add_argument("--storage", type=Path, required=True, help="the app's STORAGE_PATH")
    ap.add_argument("--out", type=Path, required=True, help="output folder for the annotation files")
    args = ap.parse_args(argv)
    try:
        items, stats = export(args.db, args.storage)
    except (FileNotFoundError, sqlite3.Error) as exc:
        print(f"error: cannot read the database ({type(exc).__name__})", file=sys.stderr)
        return 2
    if items:
        args.out.mkdir(parents=True, exist_ok=True)
        for item in items:
            (args.out / f"{item.id}.json").write_text(item.to_json(), encoding="utf-8")
    print(json.dumps(stats))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
