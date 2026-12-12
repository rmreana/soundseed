"""AI video providers: Google Gemini Omni (``VIDEO_PROVIDER=veo``; Veo is shut down in the Gemini API),
the only AI-video provider. The renderer selects one via ``app.services.video.ai_video``."""
from .gemini_omni import (
    ALLOWED_HOSTS,
    DEFAULT_VIDEO_MODEL,
    LICENSE,
    PROVIDER,
    GeminiOmniVideoClient,
    build_client,
    build_prompt,
    clip_seconds,
    estimate_cost_usd,
    extract_video,
    is_stop_error,
    resolve_model,
)

__all__ = ["ALLOWED_HOSTS", "DEFAULT_VIDEO_MODEL", "LICENSE", "PROVIDER", "GeminiOmniVideoClient", "build_client",
           "build_prompt", "clip_seconds", "estimate_cost_usd", "extract_video",
           "is_stop_error", "resolve_model"]
