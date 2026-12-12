"""Tests of the excerpt-evaluation harness (scripts/eval_excerpts.py, scripts/evaltools, export_human_picks).

Metrics are checked on hand-made cases with known answers; the end-to-end run uses the REAL music engine
on short synthetic audio generated here (no third-party media, no network) and must be deterministic.
The export script runs on a temporary database built from the app's own ORM models, never on data/.
"""
from __future__ import annotations

import hashlib
import json
import shutil
import sys
import uuid
from pathlib import Path

import numpy as np
import pytest
import soundfile as sf
from pydantic import ValidationError

REPO = Path(__file__).resolve().parents[4]
if str(REPO / "scripts") not in sys.path:
    sys.path.insert(0, str(REPO / "scripts"))

import eval_excerpts
import export_human_picks
from evaltools import metrics as M
from evaltools import runner, schema, synth

HAS_FFMPEG = shutil.which("ffmpeg") is not None and shutil.which("ffprobe") is not None


def _item(**kw) -> schema.Item:
    base = {"schema": "soundseed-eval/1", "id": "x", "source": "owner", "audio": "a.wav", "duration_s": 100.0,
            "sections": [], "annotators": [{"id": "a", "picks": [{"start_s": 40.0, "end_s": 60.0}]}]}
    base.update(kw)
    return schema.Item.model_validate(base)


# ------------------------------------------------------------------------------------------ metrics
def test_merge_and_overlap():
    assert M.merge([(5, 10), (0, 2), (2, 3), (9, 12)]) == [(0, 3), (5, 12)]
    assert M.covered((0, 10), [(2, 4), (3, 6), (8, 20)]) == pytest.approx(6.0)


def test_hit_rule_is_half_of_the_excerpt():
    best = [(40.0, 60.0)]
    assert M.is_hit((30.0, 50.0), best)  # exactly 50 % inside
    assert not M.is_hit((29.0, 49.0), best)  # 45 %
    assert M.is_hit((45.0, 55.0), best)
    assert M.is_hit((30.0, 50.0), [(30.0, 35.0), (35.0, 40.0)])  # contiguous best parts are merged
    ranked = [(0.0, 15.0), (20.0, 35.0), (42.0, 57.0)]
    assert M.hit_at_k(ranked, best, 1) == 0.0
    assert M.hit_at_k(ranked, best, 2) == 0.0
    assert M.hit_at_k(ranked, best, 3) == 1.0
    assert M.hit_at_k(ranked, [], 3) is None


def test_chorus_f1_known_values():
    r = M.interval_f1(pred=[(0, 10)], truth=[(5, 15)])
    assert r == {"precision": 0.5, "recall": 0.5, "f1": 0.5}
    r = M.interval_f1(pred=[(0, 10), (20, 30)], truth=[(0, 10)])
    assert r["precision"] == 0.5 and r["recall"] == 1.0 and r["f1"] == pytest.approx(2 / 3)
    assert M.interval_f1(pred=[], truth=[(0, 1)])["f1"] == 0.0
    assert M.interval_f1(pred=[(0, 1)], truth=[]) is None


def test_boundary_f_windows_and_one_to_one_matching():
    ref = [10.0, 20.0, 30.0]
    assert M.boundary_f([10.2, 20.4, 30.0], ref, 0.5) == 1.0
    assert M.boundary_f([11.0, 22.0, 30.0], ref, 0.5) == pytest.approx(1 / 3)
    assert M.boundary_f([11.0, 22.0, 30.0], ref, 3.0) == 1.0
    # two estimates near one reference count once: P = 1/2, R = 1/3
    assert M.boundary_f([10.0, 10.3], ref, 0.5) == pytest.approx(2 * 0.5 * (1 / 3) / (0.5 + 1 / 3))
    # matching must be maximal: a greedy 21 -> 20 would leave 19 unmatched
    assert M.boundary_f([19.0, 21.0], [20.0, 22.0], 1.0) == 1.0
    assert M.boundary_f([], ref, 3.0) == 0.0
    assert M.boundary_f([1.0], [], 3.0) is None
    assert M.internal_boundaries([(0, 10), (10, 20), (20, 30)], 30.0) == [10.0, 20.0]


def test_pairwise_f():
    ref = [(0, 10, "A"), (10, 20, "B"), (20, 30, "A")]
    assert M.pairwise_f(ref, ref, 30.0) == pytest.approx(1.0)
    # renaming labels does not matter
    assert M.pairwise_f([(0, 10, "x"), (10, 20, "y"), (20, 30, "x")], ref, 30.0) == pytest.approx(1.0)
    # one label for everything: recall 1, precision = same-label pairs in ref / all pairs
    one = M.pairwise_f([(0, 30, "Z")], ref, 30.0)
    n = 300
    same_ref = 200 * 199 // 2 + 100 * 99 // 2  # A: 200 frames, B: 100 frames (0.1 s frames)
    p = same_ref / (n * (n - 1) // 2)
    assert one == pytest.approx(2 * p / (p + 1), rel=1e-6)


def test_start_error_and_agreement():
    assert M.start_error(12.0, [0.0, 10.0, 30.0]) == 2.0
    assert M.start_error(1.0, []) is None
    ag = M.annotator_agreement({"a": [(40, 55), (0, 15)], "b": [(42, 57)], "c": [(80, 95)]})
    # ordered pairs: a->b hit, a->c miss, b->a hit, b->c miss, c->a miss, c->b miss
    assert ag["n_annotators"] == 3 and ag["hit1"] == pytest.approx(2 / 6)
    assert ag["hit_any"] == pytest.approx(2 / 6)
    assert M.annotator_agreement({"a": [(0, 10)]})["hit1"] is None


def test_score_output_on_hand_made_engine_output():
    item = _item(sections=[{"start_s": 0, "end_s": 20, "label": "v", "function": "verse"},
                           {"start_s": 20, "end_s": 40, "label": "c", "function": "chorus"},
                           {"start_s": 40, "end_s": 60, "label": "v", "function": "verse"},
                           {"start_s": 60, "end_s": 80, "label": "c", "function": "chorus"},
                           {"start_s": 80, "end_s": 100, "label": "o", "function": "outro"}],
                 annotators=[{"id": "a", "picks": [{"start_s": 60, "end_s": 75}]},
                             {"id": "b", "picks": [{"start_s": 20, "end_s": 35}]}])
    segs = [(0.0, 15.0, 50.0, "VERSE"), (61.0, 76.0, 90.0, "CHORUS"), (21.0, 36.0, 70.0, "CHORUS")]
    sections = [(0, 21, "A"), (21, 40, "B"), (40, 61, "A"), (61, 80, "B"), (80, 100, "C")]
    m = runner.score_output(item, 100.0, segs, sections, [(21, 40), (61, 80)])
    assert m["hit1"] == 1.0 and m["hit3"] == 1.0  # top by score is 61-76
    assert m["chorus_f1"] == pytest.approx(2 * 0.95 / 1.95)  # P = 1, R = 38/40
    assert m["boundary_f05"] == 0.5 and m["boundary_f3"] == 1.0  # 40 and 80 exact, 21/61 off by 1 s
    assert m["start_err_top1_s"] == pytest.approx(1.0)
    assert m["start_err_mean_s"] == pytest.approx(2 / 3)
    assert m["hit1_per_annotator"] == 0.5 and m["hit3_per_annotator"] == 1.0
    assert 0.9 < m["pairwise_f"] <= 1.0


# ------------------------------------------------------------------------------------------ schema
def test_schema_accepts_documented_example_and_rejects_bad_items():
    item = _item(sections=[{"start_s": 0, "end_s": 12, "label": "intro", "function": "intro"}],
                 annotators=[{"id": "ana", "picks": [{"start_s": 61, "end_s": 76, "rank": 1}]},
                             {"id": "bob", "picks": [{"start_s": 60.5, "end_s": 75}]}], tags=["pop", "ro"])
    assert item.best_parts() == [(61, 76), (60.5, 75)]
    assert schema.Item.model_validate_json(item.to_json()) == item
    bad = [
        {"extra": 1},
        {"schema": "soundseed-eval/2"},
        {"source": "rwc"},
        {"id": "../etc"},
        {"annotators": []},
        {"annotators": [{"id": "a", "picks": [{"start_s": 10, "end_s": 5}]}]},
        {"annotators": [{"id": "a", "picks": [{"start_s": 10, "end_s": 500}]}]},  # beyond duration
        {"annotators": [{"id": "a", "picks": [{"start_s": 1, "end_s": 5}]}, {"id": "a", "picks": [{"start_s": 1, "end_s": 5}]}]},
        {"sections": [{"start_s": 0, "end_s": 10, "label": "a"}, {"start_s": 5, "end_s": 20, "label": "b"}]},
        {"sections": [{"start_s": 0, "end_s": 10, "label": "a", "function": "refrain"}]},
    ]
    for kw in bad:
        with pytest.raises(ValidationError):
            _item(**kw)


def test_load_dir_resolves_audio_and_rejects_invalid(tmp_path):
    (tmp_path / "audio").mkdir()
    (tmp_path / "audio" / "s.wav").write_bytes(b"RIFF")
    (tmp_path / "one.json").write_text(_item(audio="audio/s.wav", id="one").to_json())
    [(item, audio)] = schema.load_dir(tmp_path)
    assert item.id == "one" and audio == (tmp_path / "audio" / "s.wav").resolve()
    (tmp_path / "two.json").write_text(_item(audio="missing.wav", id="two").to_json())
    with pytest.raises(ValueError, match="audio file not found"):
        schema.load_dir(tmp_path)
    (tmp_path / "two.json").write_text("x" * (schema.MAX_ANNOTATION_BYTES + 1))
    with pytest.raises(ValueError, match="larger than"):
        schema.load_dir(tmp_path)


# ------------------------------------------------------------------------------------------ synthetic
def test_synthetic_specs_have_valid_ground_truth():
    names = set()
    for spec in synth.SPECS:
        item = synth.to_item(spec, f"{spec.name}.wav")
        names.add(item.id)
        assert item.source == "synthetic" and item.best_parts(), spec.name
        assert item.sections[-1].end_s == pytest.approx(spec.duration_s, abs=1e-3)
        assert all(a.end_s <= b.start_s + 1e-6 for a, b in zip(item.sections, item.sections[1:]))
    assert len(names) == len(synth.SPECS)
    for required in ("modulated-final-chorus", "gradual-build", "edm-build-drop", "hiphop-loop-hook",
                     "ballad-late-chorus", "long-intro", "vocal-only-in-some-sections", "instrumental"):
        assert required in names


def test_synthetic_render_is_deterministic_and_sized():
    spec = next(s for s in synth.SPECS if s.name == "short-25s")
    a, b = synth.render(spec), synth.render(spec)
    assert np.array_equal(a, b) and len(a) == round(spec.duration_s * synth.SR)
    assert 0.5 < float(np.max(np.abs(a))) <= 0.9


def test_voice_note_is_harmonic_with_formants():
    y = synth.voice_note(220.0, 0.5, "a", np.random.default_rng(0))
    spec = np.abs(np.fft.rfft(y * np.hanning(len(y))))
    freqs = np.fft.rfftfreq(len(y), 1 / synth.SR)
    peak = freqs[int(np.argmax(spec[freqs > 100])) + int(np.sum(freqs <= 100))]
    assert peak % 220 < 15 or 220 - peak % 220 < 15  # energy sits on a harmonic of f0


# ------------------------------------------------------------------------------------------ end to end
def _strip_times(result: dict) -> list[dict]:
    rows = []
    for r in result["items"]:
        r = json.loads(json.dumps(r))
        for k in ("analysis_s", "normalize_s"):
            r.get("metrics", {}).pop(k, None)
        rows.append(r)
    return rows


@pytest.mark.skipif(not HAS_FFMPEG, reason="ffmpeg/ffprobe not available")
def test_end_to_end_is_deterministic_with_owner_annotations(tmp_path):
    ann = tmp_path / "owner"
    ann.mkdir()
    spec = next(s for s in synth.SPECS if s.name == "short-25s")
    sf.write(str(ann / "song.wav"), synth.render(spec), synth.SR, subtype="PCM_16", format="WAV")
    item = _item(id="owner-song", audio="song.wav", duration_s=24.0,
                 annotators=[{"id": "ana", "picks": [{"start_s": 12.0, "end_s": 24.0}]},
                             {"id": "bob", "picks": [{"start_s": 11.0, "end_s": 23.0}]}])
    (ann / "owner-song.json").write_text(item.to_json())

    out1, out2, md = tmp_path / "r1.json", tmp_path / "r2.json", tmp_path / "r.md"
    args = ["--only", "short-25s", "--only", "owner-song", "--annotations", str(ann)]
    assert eval_excerpts.main(args + ["--json", str(out1), "--md", str(md)]) == 0
    assert eval_excerpts.main(args + ["--json", str(out2)]) == 0
    r1, r2 = runner.load_result(out1), runner.load_result(out2)
    assert _strip_times(r1) == _strip_times(r2)
    by_id = {r["id"]: r for r in r1["items"]}
    assert set(by_id) == {"short-25s", "owner-song"}
    assert all(r["error"] is None for r in r1["items"])
    assert by_id["owner-song"]["agreement"]["hit1"] == 1.0  # the two annotators agree
    assert "hit1_per_annotator" in by_id["owner-song"]["metrics"]
    assert set(r1["aggregate"]) == {"synthetic", "owner"}  # sources are never mixed
    for r in r1["items"]:
        assert r["metrics"]["hit1"] in (0.0, 1.0) and r["metrics"]["analysis_s"] >= 0
        assert -1.0 <= r["metrics"]["acoustic_sim"] <= 1.0
    assert "Inter-annotator agreement" in md.read_text()
    cmp = runner.compare(r1, r2)
    assert "| (none) | | | |" in cmp  # identical selections


def test_compare_reports_deltas(tmp_path, capsys):
    def res(hit1: float, top: tuple[float, float]) -> dict:
        row = {"id": "t", "source": "synthetic", "error": None,
               "metrics": {"hit1": hit1, "hit3": 1.0, "analysis_s": 1.0},
               "excerpts": [{"start_s": top[0], "end_s": top[1], "score": 80.0, "type": "CHORUS"}]}
        return {"schema": runner.RESULT_SCHEMA, "harness_version": runner.HARNESS_VERSION, "label": f"h{hit1}",
                "generated_at": "2026-12-12T00:00:00Z", "items": [row], "aggregate": runner.aggregate([row]),
                "engine": {"analysis_version": ["x"], "segment_diversity_weight": 0.35,
                           "segment_min_relevance_ratio": 0.6}}
    old, new = tmp_path / "old.json", tmp_path / "new.json"
    old.write_text(json.dumps(res(0.0, (0.0, 15.0))))
    new.write_text(json.dumps(res(1.0, (40.0, 55.0))))
    assert eval_excerpts.main(["--compare", str(old), str(new)]) == 0
    out = capsys.readouterr().out
    assert "| synthetic | hit@1 | 0.00 | 1.00 | +1.000 | yes |" in out
    assert "| t | top-1 excerpt | 0.0–15.0 | 40.0–55.0 |" in out
    (tmp_path / "x.json").write_text("{}")
    with pytest.raises(ValueError):
        runner.load_result(tmp_path / "x.json")


# ------------------------------------------------------------------------------------------ export
def _make_app_db(root: Path) -> tuple[Path, Path, str]:
    from app.models import AudioSegment, Base, Campaign, Track, User
    from sqlalchemy import create_engine
    from sqlalchemy.orm import Session

    db, storage = root / "app.db", root / "storage"
    cid = uuid.uuid4().hex
    key = f"{cid}/track/{uuid.uuid4().hex}.wav"
    (storage / cid / "track").mkdir(parents=True)
    (storage / key).write_bytes(b"RIFF....WAVE")
    eng = create_engine(f"sqlite:///{db}")
    Base.metadata.create_all(eng)
    info = {"duration_s": 120.0, "sample_rate": 44100, "channels": 2, "codec": "pcm_s16le", "container": "wav"}

    def seg(a: float, b: float, kind: str, adjusted: bool) -> AudioSegment:
        sid = uuid.uuid4().hex
        data = {"id": sid, "start_s": a, "end_s": b, "segment_type": kind, "score": 70.0, "explanation": "x",
                "score_components": {}}
        return AudioSegment(id=sid, campaign_id=cid, data=data, score=70.0, user_adjusted=adjusted)

    with Session(eng) as s:
        u = User()
        s.add(u)
        s.flush()
        s.add(Campaign(id=cid, owner_id=u.id, song_title="Zqtitle", artist_name="Zqartist",
                       lyrics="Zqlyrics"))
        other = uuid.uuid4().hex  # a campaign without picks, and one whose track key escapes storage
        s.add(Campaign(id=other, owner_id=u.id, song_title="t", artist_name="a"))
        s.flush()
        s.add(Track(campaign_id=cid, original_filename="client name.mp3", storage_key=key, info=info, source_info=info))
        s.add(Track(campaign_id=other, original_filename="x.mp3", storage_key=f"{other}/track/../../../etc.wav",
                    info=info, source_info=info))
        s.add_all([seg(10, 25, "CHORUS", False), seg(30, 45, "CHORUS", True), seg(60, 72, "CUSTOM", True),
                   AudioSegment(id=uuid.uuid4().hex, campaign_id=other, data={"start_s": 1, "end_s": 9,
                                "segment_type": "CUSTOM"}, score=1.0, user_adjusted=True)])
        s.commit()
    eng.dispose()
    return db, storage, key


def test_export_human_picks_reads_only_and_writes_valid_items(tmp_path):
    db, storage, key = _make_app_db(tmp_path)
    before = hashlib.sha256(db.read_bytes()).hexdigest()
    items, stats = export_human_picks.export(db, storage)
    assert hashlib.sha256(db.read_bytes()).hexdigest() == before
    assert stats["campaigns"] == 2 and stats["with_picks"] == 1 and stats["picks"] == 2
    assert stats["skipped_no_audio"] == 1  # the path-escaping key is refused
    [item] = items
    assert item.source == "human_picks" and item.annotators[0].ranked() == [(30.0, 45.0), (60.0, 72.0)]
    assert Path(item.audio) == (storage / key).resolve() and item.duration_s == 120.0
    text = item.to_json()
    assert "Zq" not in text and "client name" not in text

    out = tmp_path / "picks"
    assert export_human_picks.main(["--db", str(db), "--storage", str(storage), "--out", str(out)]) == 0
    [(loaded, audio)] = schema.load_dir(out)
    assert loaded == item and audio == (storage / key).resolve()
    assert hashlib.sha256(db.read_bytes()).hexdigest() == before


def test_export_refuses_missing_db(tmp_path, capsys):
    assert export_human_picks.main(["--db", str(tmp_path / "none.db"), "--storage", str(tmp_path),
                                    "--out", str(tmp_path / "o")]) == 2
    assert not (tmp_path / "none.db").exists() and not (tmp_path / "o").exists()
