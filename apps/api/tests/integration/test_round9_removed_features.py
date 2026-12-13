"""qa-5, round 9 — fal.ai, crun.ai, the Agnes AI hub and local lyric timing (Whisper) are really gone (D34).

Replaces qa-4's `test_round6_lyric_timing.py` (feature removed; Q-203 CLOSED — FEATURE REMOVED).

* `/capabilities` offers none of them; transcription is reported disabled / not available;
* the OpenAPI schema and the analysis payload carry no lyric-timing fields;
* settings validation rejects the removed provider names; the launcher refuses to start with them;
* a client that tries to choose one through the API gets the contract error envelope (422 validation_error);
* the egress allowlist and the provider packages contain none of them; the web sources do not mention them.
"""
from __future__ import annotations

import importlib
import json
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest
from app.config import Settings, build_engine_settings
from soundseed_contracts.api import AnalysisOut, CapabilitiesOut
from soundseed_contracts.engines import EngineSettings

from .conftest import API, REPO, Env

REMOVED = ("fal", "crun", "agnes", "whisper", "whisper-local", "faster-whisper", "faster_whisper")
REMOVED_RE = re.compile(r"\b(fal(\.ai|\.run|_ai|-ai)?|crun(\.ai)?|agnes|whisper(-local)?|faster[-_]whisper|"
                        r"lyric[ _-]?timing|timed[ _]lines|timing_method|draft_transcript)\b", re.IGNORECASE)


def _strings(obj) -> list[str]:
    if isinstance(obj, dict):
        return [s for k, v in obj.items() for s in (str(k), *_strings(v))]
    if isinstance(obj, list):
        return [s for v in obj for s in _strings(v)]
    return [str(obj)]


# ---- API surface ------------------------------------------------------------------------------------------------
def test_capabilities_offer_no_removed_provider(env: Env):
    r = env.get("capabilities")
    assert r.status_code == 200
    caps = CapabilitiesOut.model_validate(r.json())
    for p in caps.providers:
        assert p.provider.lower() not in REMOVED, p
    hits = [s for s in _strings(r.json()) if REMOVED_RE.search(s)]
    assert not hits, hits
    trans = [p for p in caps.providers if p.capability == "transcription"]
    assert len(trans) <= 1
    for p in trans:
        assert p.available is False and p.mode == "disabled", p


def test_openapi_has_no_lyric_timing_or_removed_provider(env: Env):
    schema = env.client.get("/openapi.json")
    if schema.status_code == 404:  # docs may be disabled outside development: check the router instead
        paths = [getattr(r, "path", "") for r in env.app.routes]
        assert not [p for p in paths if REMOVED_RE.search(p)], paths
        return
    text = json.dumps(schema.json())
    assert not REMOVED_RE.search(text), REMOVED_RE.search(text).group(0)


def test_analysis_payload_has_no_timing_fields(env: Env):
    c = env.analyzed_campaign(song_title="No Timing", lyrics="We run through the night\nand never look back")
    r = env.get(f"campaigns/{c['id']}/analysis")
    AnalysisOut.model_validate(r.json())
    res = r.json()["result"]
    ly = res["lyrics"]
    assert ly is not None and ly["source"] == "manual"
    assert not ({"timed_lines", "timing_method", "draft_transcript"} & set(ly)), ly
    assert all("lyrical_relevance" not in s["score_components"] for s in res["segments"])
    assert not [w for w in res["warnings"] if REMOVED_RE.search(w)], res["warnings"]


@pytest.mark.parametrize("field,value", [
    ("video_provider", "fal"), ("video_provider", "crun"), ("image_provider", "agnes"),
    ("transcription_provider", "whisper-local"), ("lyric_timing", True),
])
def test_choosing_a_removed_provider_through_the_api_is_a_validation_error(env: Env, field, value):
    body = {"song_title": "Choose", "artist_name": "QA", field: value}
    r = env.post("campaigns", body)
    assert r.status_code == 422, r.text
    err = r.json()["error"]
    assert err["code"] == "validation_error"
    assert "Traceback" not in r.text and "/Users/" not in r.text
    c = env.create_campaign(song_title="Patch")
    r = env.patch(f"campaigns/{c['id']}", {field: value})
    assert r.status_code == 422 and r.json()["error"]["code"] == "validation_error", r.text


# ---- settings / launcher -------------------------------------------------------------------------------------------
@pytest.mark.parametrize("field,value", [
    ("video_provider", "fal"), ("video_provider", "crun"), ("video_provider", "agnes"),
    ("image_provider", "agnes"), ("image_provider", "fal"), ("llm_provider", "agnes"),
    ("transcription_provider", "whisper-local"), ("transcription_provider", "whisper"),
])
def test_settings_reject_removed_provider_names(field, value):
    with pytest.raises(ValueError):
        s = Settings(_env_file=None, app_env="test", **{field: value})
        build_engine_settings(s)


def test_engine_settings_only_offer_current_providers():
    def literal(name):
        return set(EngineSettings.model_fields[name].annotation.__args__)

    assert literal("llm_provider") == {"demo", "anthropic", "gemini"}
    assert literal("image_provider") == {"local", "gemini"}
    assert literal("video_provider") == {"local", "veo"}
    assert not [f for f in EngineSettings.model_fields if REMOVED_RE.search(f) or "whisper" in f]
    assert not [f for f in Settings.model_fields if REMOVED_RE.search(f) or f.startswith(("fal_", "crun_", "agnes_"))]


def _launch(tmp_path, **env_overrides) -> subprocess.CompletedProcess:
    env = {"PATH": "/usr/bin:/bin", "HOME": str(tmp_path), "APP_PORT": "8097", "APP_ENV": "development",
           "DATABASE_URL": f"sqlite:///{tmp_path / 'db.sqlite'}", "STORAGE_PATH": str(tmp_path / "storage"),
           "PYTHONPATH": f"{REPO / 'apps/api'}:{REPO / 'packages/contracts'}", **env_overrides}
    return subprocess.run([sys.executable, "-m", "app"], cwd=str(tmp_path), env=env, capture_output=True, text=True,
                          timeout=90, shell=False, check=False)


@pytest.mark.parametrize("kv", [{"VIDEO_PROVIDER": "fal"}, {"IMAGE_PROVIDER": "agnes"},
                                {"TRANSCRIPTION_PROVIDER": "whisper-local"}])
def test_launcher_refuses_removed_providers(tmp_path, kv):
    if (REPO / ".env").exists():
        pytest.skip("a .env exists in this checkout; the launcher would read it (never done by QA)")
    out = _launch(tmp_path, **kv)
    assert out.returncode != 0, out.stdout[-500:]
    assert "Uvicorn running" not in out.stderr


# Q-207: with a removed (or any unknown) provider name the launcher dies with an uncaught pydantic ValidationError
# traceback (exit 1) instead of its own "refusing to start: ..." message (exit 2) used for every other bad setting.
@pytest.mark.xfail(strict=True, reason="Q-207: invalid provider name gives a raw traceback, not 'refusing to start'")
@pytest.mark.parametrize("kv", [{"VIDEO_PROVIDER": "fal"}, {"TRANSCRIPTION_PROVIDER": "whisper-local"}])
def test_q207_launcher_refusal_is_clean(tmp_path, kv):
    if (REPO / ".env").exists():
        pytest.skip("a .env exists in this checkout; the launcher would read it (never done by QA)")
    out = _launch(tmp_path, **kv)
    assert out.returncode == 2 and "refusing to start" in out.stderr and "Traceback" not in out.stderr, \
        (out.returncode, out.stderr[-300:])


# ---- code ------------------------------------------------------------------------------------------------------------
def test_egress_allowlist_has_no_removed_hosts():
    from app.providers.net import EGRESS_HOSTS

    hosts = {h.lower() for h in EGRESS_HOSTS}
    assert not [h for h in hosts if any(x in h for x in ("fal.", "crun", "agnes", "huggingface"))], hosts


@pytest.mark.parametrize("mod", ["app.providers.video.fal", "app.providers.video.crun", "app.providers.video.agnes",
                                 "app.providers.image.agnes", "app.services.music.lyric_timing"])
def test_removed_modules_are_gone(mod):
    with pytest.raises(ModuleNotFoundError):
        importlib.import_module(mod)


def test_web_sources_do_not_offer_removed_features():
    hits = []
    for sub in ("app", "components", "lib", "types", "hooks"):
        for root, _dirs, files in os.walk(REPO / "apps/web" / sub):
            for f in files:
                if f.endswith((".ts", ".tsx", ".js", ".mjs")):
                    p = os.path.join(root, f)
                    for i, line in enumerate(Path(p).read_text("utf-8").splitlines(), 1):
                        if REMOVED_RE.search(line):
                            hits.append(f"{os.path.relpath(p, REPO)}:{i}: {line.strip()[:100]}")
    assert not hits, hits


def test_capabilities_route_is_mounted(env: Env):
    assert env.client.get(f"{API}/capabilities").status_code == 200
