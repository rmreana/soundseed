"""Spend guard knows the AI-video provider (manager integration fix after the veo-media merge)."""
from pathlib import Path

import pytest
from app.security.spend import DbSpendGuard
from soundseed_contracts.engines import EngineSettings

KEY = "SYNTHETIC-not-a-real-key-000000000000"


def _enabled(**kw):
    settings = EngineSettings(assets_dir=Path("assets"), demo_mode=False, **kw)
    guard = DbSpendGuard.__new__(DbSpendGuard)
    guard._settings = settings
    return guard._provider_enabled


@pytest.mark.parametrize("kw, capability, expected", [
    ({"video_provider": "veo", "gemini_api_key": KEY}, "video", True),
    ({"video_provider": "veo", "gemini_api_key": KEY}, "llm", False),
    ({"video_provider": "veo", "gemini_api_key": KEY}, "image", False),
    ({"video_provider": "local", "gemini_api_key": KEY}, "video", False),
    ({"video_provider": "veo"}, "video", False),
])
def test_gemini_omni_enabled_only_for_selected_video_with_key(kw, capability, expected):
    assert _enabled(**kw)("gemini-omni", capability) is expected


def test_demo_mode_disables_gemini_omni():
    settings = EngineSettings(assets_dir=Path("assets"), demo_mode=True, video_provider="veo", gemini_api_key=KEY)
    guard = DbSpendGuard.__new__(DbSpendGuard)
    guard._settings = settings
    assert guard._provider_enabled("gemini-omni", "video") is False
