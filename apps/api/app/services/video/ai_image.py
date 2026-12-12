"""AI-image provider selection for the renderer.

``settings.image_provider == "gemini"`` selects the Google Gemini image adapter (the only AI-image provider).
Everything downstream (hardened Pillow decode, pixel cap, 9:16 cover-crop, ``max_ai_images_per_video``,
per-scene fallback) lives in ``renderer.py``. The client exposes ``generate(prompt) -> bytes``.
"""
from __future__ import annotations

from soundseed_contracts.engines import EngineSettings, SpendGuard
from soundseed_contracts.secrets import usable_secret

AI_IMAGE_PROVIDERS = ("gemini",)  # IMAGE_PROVIDER values that select an AI-image adapter


def provider_key_configured(settings: EngineSettings) -> bool:
    if settings.image_provider == "gemini":
        return usable_secret(settings.gemini_api_key) is not None
    return False


def used_label(settings: EngineSettings) -> tuple[str, str]:
    """(``UsedAsset.provider``, ``UsedAsset.license``) for AI images of the selected provider."""
    from app.providers.image import LICENSE, PROVIDER

    return PROVIDER, LICENSE


def build_ai_image_client(settings: EngineSettings, spend: SpendGuard, transport=None, *, resolver=None):
    """The selected adapter's client, or None for ``image_provider == "local"``. Raises on misconfiguration."""
    if settings.image_provider == "gemini":
        from app.providers.image import build_client

        return build_client(settings, spend, transport, resolver=resolver)
    return None
