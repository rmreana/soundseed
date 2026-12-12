"""Spec §30 acceptance flow with real engines + independent media verification (ffprobe/ffmpeg/numpy).

Criteria touched: 2 create, 3 upload, 4 analysis, 5 excerpts, 6 distinct concepts, 7 >=3 playable vertical
videos, 8 correct excerpts, 9 captions/hooks/explanations, 10 download.
"""
from __future__ import annotations

import numpy as np
from scipy.signal import correlate

from .conftest import AUDIO_FORMATS, MP4_FORMATS, decode_audio, decode_frame, ffprobe

SR = 22050


def _fps(stream: dict) -> float:
    num, den = stream["avg_frame_rate"].split("/")
    return float(num) / float(den)


def test_pipeline_produces_at_least_three_ready_downloadable_videos(acceptance):
    a = acceptance
    assert a.run_job["status"] == "SUCCEEDED", a.run_job
    assert a.campaign["status"] == "COMPLETED"
    assert a.campaign["video_count"] >= 3 and a.campaign["concept_count"] >= 3
    assert len(a.videos) >= 3
    assert all(v["status"] == "READY" for v in a.videos)
    assert set(a.files) == {v["id"] for v in a.videos}
    for p in a.files.values():
        head = p.read_bytes()[:12]
        assert head[4:8] == b"ftyp", "download is not an MP4"


def test_download_headers_are_attachment_with_safe_name(env, acceptance):
    v = acceptance.videos[0]
    r = env.client.get(v["download_url"])
    assert r.headers["content-type"] == "video/mp4"
    cd = r.headers["content-disposition"]
    assert cd.startswith("attachment") and ".mp4" in cd and "/" not in cd.split("filename", 1)[1]
    assert r.headers["x-content-type-options"] == "nosniff"


def test_final_quality_mp4_properties(acceptance):
    for v in acceptance.videos:
        data = ffprobe(acceptance.files[v["id"]])
        assert data["format"]["format_name"].split(",")[0] in MP4_FORMATS.split(",")
        vs = [s for s in data["streams"] if s["codec_type"] == "video"]
        aus = [s for s in data["streams"] if s["codec_type"] == "audio"]
        assert len(vs) == 1 and len(aus) == 1
        assert vs[0]["codec_name"] == "h264" and aus[0]["codec_name"] == "aac"
        assert (vs[0]["width"], vs[0]["height"]) == (1080, 1920) and v["quality"] == "final"
        assert abs(_fps(vs[0]) - 30.0) < 0.01
        expected = acceptance.concepts[v["concept_id"]]["scenes"][-1]["end_s"]
        assert abs(float(data["format"]["duration"]) - expected) <= 0.25, (data["format"]["duration"], expected)
        # The API's own probe must agree with what we measured.
        assert v["probe"]["width"] == 1080 and v["probe"]["height"] == 1920 and v["probe"]["has_audio"]


def _best_alignment(ref: np.ndarray, sig: np.ndarray) -> tuple[int, float]:
    """Lag (samples) of `sig` inside `ref` and the normalized correlation at that lag."""
    c = correlate(ref, sig, mode="valid", method="fft")
    lag = int(np.argmax(c))
    win = ref[lag:lag + sig.size]
    ncc = float(np.dot(win, sig) / (np.linalg.norm(win) * np.linalg.norm(sig) + 1e-12))
    return lag, ncc


def test_audio_is_the_selected_excerpt(acceptance):
    """Decode each video's audio and the canonical track at [segment.start_s, +duration] and compare.

    The first 0.6 s and last 1.2 s are skipped (fades); the canonical window is widened by +-0.25 s so
    the AAC priming delay / encoder offset is found by cross-correlation instead of assumed."""
    pad, head, tail = 0.25, 0.6, 1.2
    for v in acceptance.videos:
        concept = acceptance.concepts[v["concept_id"]]
        seg = acceptance.segments[concept["segment_id"]]
        dur = concept["scenes"][-1]["end_s"]
        vid = decode_audio(acceptance.files[v["id"]], MP4_FORMATS)
        assert vid.size >= int((dur - 0.3) * SR), "video audio is shorter than the storyboard"
        body = vid[int(head * SR):int((dur - tail) * SR)]
        assert np.sqrt(np.mean(body ** 2)) > 1e-3, "video audio is silent"
        start = max(0.0, seg["start_s"] + head - pad)
        ref = decode_audio(acceptance.track_wav, "wav", start=start, duration=(dur - head - tail) + 2 * pad)
        lag, ncc = _best_alignment(ref, body)
        offset_s = start + lag / SR - (seg["start_s"] + head)
        assert ncc >= 0.95, f"video {v['id']}: excerpt mismatch (ncc={ncc:.3f})"
        assert abs(offset_s) <= 0.1, f"video {v['id']}: excerpt offset {offset_s:+.3f}s from segment start"
        # Negative control: the same window 2.3 s later in the song must NOT match as well.
        wrong = decode_audio(acceptance.track_wav, "wav", start=start + 2.3, duration=body.size / SR)
        n = min(wrong.size, body.size)
        bad = float(np.dot(wrong[:n], body[:n]) / (np.linalg.norm(wrong[:n]) * np.linalg.norm(body[:n]) + 1e-12))
        assert bad < 0.8, f"negative control unexpectedly matched ({bad:.3f})"


def test_frames_are_not_blank_and_change_over_time(acceptance):
    for v in acceptance.videos:
        dur = acceptance.concepts[v["concept_id"]]["scenes"][-1]["end_s"]
        frames = [decode_frame(acceptance.files[v["id"]], dur * f) for f in (0.2, 0.5, 0.8)]
        for f in frames:
            assert f.mean() > 10, "frame is (nearly) black"
            assert f.std() > 4, "frame is a flat colour"
        for i in range(3):
            for j in range(i + 1, 3):
                assert np.abs(frames[i] - frames[j]).mean() > 2, "frames do not change over time"


def test_thumbnails_are_jpeg(env, acceptance):
    for v in acceptance.videos:
        r = env.client.get(v["thumbnail_url"])
        assert r.status_code == 200 and r.headers["content-type"] == "image/jpeg"
        assert r.content[:3] == b"\xff\xd8\xff"


def test_concepts_are_distinct_and_have_copy(acceptance):
    concepts = list(acceptance.concepts.values())
    assert len(concepts) >= 3
    assert len({c["format_id"] for c in concepts}) == len(concepts), "concepts reuse a content format"
    assert len({c["title"] for c in concepts}) == len(concepts)
    for c in concepts:
        assert c["caption"].strip() and c["opening_hook"].strip() and c["justification"].strip()
        assert c["hashtags"] and all(h.startswith("#") and len(h) > 1 for h in c["hashtags"])
        assert c["generation_mode"] == "DEMO_TEMPLATE"


def test_analysis_and_excerpt_previews(env, acceptance):
    cid = acceptance.campaign["id"]
    a = env.get(f"campaigns/{cid}/analysis").json()["result"]
    # demo track: 120 BPM, 76 s (assets/demo/README.md)
    assert abs(a["track"]["duration_s"] - 76.0) < 0.2
    assert abs(a["bpm"] - 120) < 3 or abs(a["bpm"] - 60) < 2 or abs(a["bpm"] - 240) < 4, a["bpm"]
    assert len(a["beats"]) > 50 and len(a["sections"]) >= 2 and len(a["waveform_peaks"]) > 50
    segs = env.get(f"campaigns/{cid}/segments").json()["items"]
    assert segs and segs == sorted(segs, key=lambda s: -s["score"])
    for s in segs:
        assert s["preview_url"].startswith(f"/api/v1/campaigns/{cid}/track/audio#t=")
        assert s["explanation"].strip()
    r = env.client.get(f"/api/v1/campaigns/{cid}/track/audio", headers={"Range": "bytes=0-1023"})
    assert r.status_code == 206 and r.headers["content-type"] == "audio/wav" and len(r.content) == 1024
    # The canonical audio is 44.1 kHz stereo PCM WAV whatever was uploaded (22.05 kHz mono here).
    info = ffprobe(acceptance.track_wav, AUDIO_FORMATS)["streams"][0]
    assert info["sample_rate"] == "44100" and info["channels"] == 2


def test_report_and_evaluations(env, acceptance):
    cid = acceptance.campaign["id"]
    rep = env.get(f"campaigns/{cid}/report").json()["report"]
    assert rep["videos_ready"] == len(acceptance.videos) and rep["videos_failed"] == 0
    assert rep["processing_seconds"] > 0
    assert [e["test_priority"] for e in rep["recommended_testing_order"]] == \
        list(range(1, len(rep["recommended_testing_order"]) + 1))
    for v in acceptance.videos:
        ev = v["evaluation"]
        assert ev is not None and ev["mode"] == "heuristic" and "virality" in ev["disclaimer"]
