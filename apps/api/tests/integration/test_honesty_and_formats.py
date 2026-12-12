"""Demo-mode honesty (spec §30 #13, #14) and other audio containers end to end through analysis (#3)."""
from __future__ import annotations

import json
import re

import pytest
from soundseed_contracts.models import EVALUATION_DISCLAIMER

from .conftest import AUDIO_FORMATS, DEMO_TRACK, encode_audio, ffprobe

# Sentences that legitimately mention virality to DENY it. They are removed before scanning.
ALLOWED_NEGATIONS = (
    EVALUATION_DISCLAIMER,
    "Scores are heuristic estimates, not predictions of views, engagement or virality.",
)
BANNED = re.compile(r"viral|guarantee", re.IGNORECASE)
FAKE_METRIC = re.compile(
    r"\b\d[\d,.]*\s*[km]?\+?\s*(views|followers|likes|streams|shares|plays|impressions)\b"
    r"|engagement rate|\bctr\b|conversion rate|\b\d+(\.\d+)?\s*%\s*(engagement|reach|growth|more)",
    re.IGNORECASE)


def _scan(text: str) -> list[str]:
    for ok in ALLOWED_NEGATIONS:
        text = text.replace(json.dumps(ok)[1:-1], "").replace(ok, "")
    return [m.group(0) for m in BANNED.finditer(text)] + [m.group(0) for m in FAKE_METRIC.finditer(text)]


def test_capabilities_are_honest_in_demo_mode(env):
    caps = env.get("capabilities").json()
    assert caps["demo_mode"] is True and caps["paid_generation_enabled"] is False
    assert caps["auth"] == "none-local-only"
    notices = " ".join(caps["notices"])
    assert "Demo mode" in notices and "DEMO_TEMPLATE" in notices and "Paid generation is disabled" in notices
    assert "not predictions of views" in notices
    for p in caps["providers"]:
        assert p["mode"] in ("local", "disabled"), p  # nothing live in demo mode
        assert not (p["paid"] and p["available"]), p
    by_cap = {p["capability"]: p for p in caps["providers"]}
    assert by_cap["llm"]["provider"] != "anthropic" or not by_cap["llm"]["available"]
    assert by_cap["stock"]["available"] is False
    assert by_cap["evaluation"]["mode"] == "local"
    assert env.get("health").json()["demo_mode"] is True


def test_outputs_are_labeled_and_free_of_hype(env, acceptance):
    cid = acceptance.campaign["id"]
    for v in acceptance.videos:
        assert v["generation_summary"] and "no generative AI" in v["generation_summary"]
        assert all(u["source"] == "LOCAL_PROCEDURAL" and u["license"] for u in v["used_assets"])
        assert v["evaluation"]["disclaimer"] == EVALUATION_DISCLAIMER
    for x in acceptance.concepts.values():
        assert x["generation_mode"] == "DEMO_TEMPLATE"
    concepts = env.get(f"campaigns/{cid}/concepts").json()
    assert all(a["is_hypothesis"] is True and a["generation_mode"] == "DEMO_TEMPLATE" for a in concepts["audiences"])
    assert concepts["formats"] and all("not a verified live trend" in f["provenance"].lower()
                                       for f in concepts["formats"])
    report = env.get(f"campaigns/{cid}/report").json()["report"]
    assert report["disclaimer"] == EVALUATION_DISCLAIMER and report["assumptions"]

    # Every JSON body this suite has seen so far, plus the read routes of the acceptance campaign.
    for path in ("capabilities", "formats", f"campaigns/{cid}", f"campaigns/{cid}/analysis",
                 f"campaigns/{cid}/segments", f"campaigns/{cid}/concepts", f"campaigns/{cid}/videos",
                 f"campaigns/{cid}/report", f"campaigns/{cid}/jobs"):
        env.get(path)
    assert len(env.seen) > 20, "too few responses captured for a meaningful scan"
    hits = {}
    for body in env.seen:
        found = _scan(body)
        if found:
            hits[body[:120]] = found
    assert not hits, hits


@pytest.mark.parametrize("ext,codec,mime,container", [
    ("mp3", ["-c:a", "libmp3lame", "-b:a", "160k", "-f", "mp3"], "audio/mpeg", "mp3"),
    ("m4a", ["-c:a", "aac", "-b:a", "160k", "-f", "ipod"], "audio/mp4", "mov,mp4,m4a,3gp,3g2,mj2"),
])
def test_mp3_and_m4a_uploads_work_through_analysis(env, tmp_path, ext, codec, mime, container):
    src = encode_audio(DEMO_TRACK, tmp_path / f"demo.{ext}", codec, seconds=45.0)
    assert ffprobe(src, AUDIO_FORMATS)["format"]["format_name"] == container
    c = env.create_campaign(song_title=f"Format {ext}")
    r = env.upload(c["id"], data=src.read_bytes(), name=f"demo.{ext}", mime=mime)
    assert r.status_code == 201, r.text
    info = r.json()["info"]
    assert info["sample_rate"] == 44100 and info["channels"] == 2 and abs(info["duration_s"] - 45.0) < 0.3
    j = env.post(f"campaigns/{c['id']}/analyze").json()
    done = env.wait_job(j["id"])
    assert done["status"] == "SUCCEEDED", done
    a = env.get(f"campaigns/{c['id']}/analysis").json()["result"]
    assert a["track"]["duration_s"] == pytest.approx(45.0, abs=0.3)
    assert a["segments"] and a["bpm"] > 0
    assert env.get(f"campaigns/{c['id']}").json()["status"] == "ANALYSIS_COMPLETE"
    # the uploaded container is not trusted for the canonical copy: it is always WAV
    wav = env.client.get(f"/api/v1/campaigns/{c['id']}/track/audio")
    assert wav.status_code == 200 and wav.content[:4] == b"RIFF"
    env.delete(f"campaigns/{c['id']}")
