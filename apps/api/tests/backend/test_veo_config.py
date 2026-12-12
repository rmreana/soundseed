"""Config wiring for AI video (VIDEO_PROVIDER=veo -> Google Gemini Omni) and the render-job timeout."""
from __future__ import annotations

import pytest
from app.config import Settings, build_engine_settings

from .conftest import make_settings

FAKE = "gk" + "W5" * 19  # dummy 40-char value; never sent anywhere


def test_env_is_read_into_engine_settings(tmp_path, monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", FAKE)
    monkeypatch.setenv("VIDEO_PROVIDER", " Veo ")
    monkeypatch.setenv("GEMINI_VIDEO_MODEL", " gemini-omni-1.1-flash ")
    monkeypatch.setenv("MAX_AI_VIDEO_CLIPS_PER_VIDEO", "3")
    monkeypatch.setenv("MAX_AI_VIDEO_CLIP_SECONDS", "6")
    monkeypatch.setenv("AI_VIDEO_TIMEOUT_S", "300")
    s = Settings(_env_file=None, app_env="test", database_url=f"sqlite:///{tmp_path}/j.db",
                 storage_path=str(tmp_path / "st"))
    es = build_engine_settings(s)
    assert es.video_provider == "veo" and es.gemini_video_model == "gemini-omni-1.1-flash"
    assert es.max_ai_video_clips_per_video == 3 and es.max_ai_video_clip_seconds == 6
    assert es.ai_video_poll_timeout_s == 300
    assert FAKE not in repr(s) and FAKE not in repr(es)


def test_defaults(tmp_path):
    es = build_engine_settings(make_settings(tmp_path))
    assert es.video_provider == "local" and es.gemini_video_model == ""
    assert (es.max_ai_video_clips_per_video, es.max_ai_video_clip_seconds, es.ai_video_poll_timeout_s) == (2, 8, 600)


@pytest.mark.parametrize("kw", [{"max_ai_video_clips_per_video": 7}, {"max_ai_video_clips_per_video": -1},
                                {"max_ai_video_clip_seconds": 13}, {"max_ai_video_clip_seconds": 1},
                                {"ai_video_timeout_s": 10}, {"gemini_video_model": "x" * 81}])
def test_bounds(tmp_path, kw):
    with pytest.raises(ValueError):
        make_settings(tmp_path, **kw)


def test_unknown_video_provider_rejected_by_engine_settings(tmp_path):
    with pytest.raises(ValueError):
        build_engine_settings(make_settings(tmp_path, video_provider="sora"))


def test_render_timeout_unchanged_without_ai_video(tmp_path):
    s = make_settings(tmp_path, video_provider="veo", gemini_api_key=FAKE)  # demo mode on -> inactive
    assert not s.ai_video_active
    assert s.job_timeout_s("RENDER_VIDEO") == 900 and s.job_timeout_s("RUN_PIPELINE") == 3600


def test_render_timeout_covers_ai_video_wait(tmp_path):
    s = make_settings(tmp_path, demo_mode=False, video_provider="veo", gemini_api_key=FAKE)
    assert s.ai_video_active
    render = s.job_timeout_s("RENDER_VIDEO")
    assert render >= s.ai_video_timeout_s + 600
    assert s.job_timeout_s("RUN_PIPELINE") >= render * 3  # 5 videos, 2 concurrent -> 3 rounds
    six = make_settings(tmp_path, demo_mode=False, video_provider="veo", gemini_api_key=FAKE,
                        max_ai_video_clips_per_video=6)
    assert six.job_timeout_s("RENDER_VIDEO") >= 2 * six.ai_video_timeout_s  # two waves of 3 clips
    big = make_settings(tmp_path, demo_mode=False, video_provider="veo", gemini_api_key=FAKE,
                        job_timeout_render_s=5000)
    assert big.job_timeout_s("RENDER_VIDEO") == 5000  # never lowered
    placeholder = make_settings(tmp_path, demo_mode=False, video_provider="veo", gemini_api_key="YOUR_GEMINI_KEY")
    assert not placeholder.ai_video_active and placeholder.job_timeout_s("RENDER_VIDEO") == 900
