"""The one small interface between the renderer and AI-video providers.

``settings.video_provider`` picks the adapter: ``veo`` -> Google Gemini Omni (Veo itself is shut down in the
Gemini API), the only AI-video provider. Everything downstream (untrusted-clip validation and re-encode, 9:16 cover
crop, audio dropped, clip caps, per-scene fallback, ``UsedAsset``) is shared in ``renderer.py``.
"""
from __future__ import annotations

from collections.abc import Callable
from typing import Protocol

from soundseed_contracts.engines import EngineSettings, SpendGuard
from soundseed_contracts.secrets import usable_secret

AI_VIDEO_PROVIDERS = ("veo",)  # VIDEO_PROVIDER values that select an AI-video adapter


class AIVideoClient(Protocol):
    provider: str  # UsedAsset.provider, e.g. "gemini-omni"
    license: str  # UsedAsset.license
    model: str

    def clip_seconds(self, scene_s: float, max_clip_s: int) -> int: ...

    def is_stop_error(self, exc: BaseException) -> bool: ...

    def generate(self, prompt: str, seconds: int, should_stop: Callable[[], bool] | None = None) -> bytes: ...



def provider_key_configured(settings: EngineSettings) -> bool:
    """True when the selected AI-video provider has a real (non-placeholder) key."""
    if settings.video_provider == "veo":
        return usable_secret(settings.gemini_api_key) is not None
    return False


def build_ai_video_client(settings: EngineSettings, spend: SpendGuard, transport=None, *,
                          resolver=None) -> AIVideoClient | None:
    """The selected adapter's client, or None for ``video_provider == "local"``. Raises on misconfiguration."""
    if settings.video_provider == "veo":
        from app.providers.video import gemini_omni

        return gemini_omni.build_client(settings, spend, transport, resolver=resolver)
    return None


def build_prompt(visual_prompt: str, visual_direction: str | None) -> str:
    from app.providers.video.prompt import build_prompt as _build

    return _build(visual_prompt, visual_direction)
