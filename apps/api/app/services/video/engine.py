"""``LocalVideoEngine``: the ``soundseed_contracts.engines.VideoEngine`` implementation."""
from __future__ import annotations

from pathlib import Path

from soundseed_contracts.engines import (
    EngineError,
    EngineSettings,
    ProgressCallback,
    SpendGuard,
)
from soundseed_contracts.enums import Capability, ProviderMode
from soundseed_contracts.models import (
    MediaProbe,
    ProviderCapability,
    RenderRequest,
    RenderResult,
    UserAsset,
)
from soundseed_contracts.secrets import usable_secret

from . import procedural
from .ffmpeg import MP4_FORMATS, FFmpeg
from .media import validate_media
from .renderer import Renderer


class LocalVideoEngine:
    def __init__(self, settings: EngineSettings):
        self.settings = settings
        self.ff = FFmpeg(settings.ffmpeg_path, settings.ffprobe_path, settings.subprocess_timeout_s,
                         settings.max_output_bytes)
        self.renderer = Renderer(settings, self.ff)

    def validate_user_media(self, src: Path, dst_dir: Path) -> UserAsset:
        return validate_media(self.ff, Path(src), Path(dst_dir), self.renderer.limits)

    def render(self, request: RenderRequest, progress: ProgressCallback | None = None,
               spend: SpendGuard | None = None) -> RenderResult:
        return self.renderer.render(request, progress, spend)

    def probe(self, path: Path) -> MediaProbe:
        p = Path(path)
        if not p.is_absolute() or not p.is_file():
            raise EngineError("render_failed", "Media file not found.", detail="probe target missing")
        return self.ff.probe(p.resolve(), MP4_FORMATS)

    def capabilities(self) -> list[ProviderCapability]:
        ok, reason = self.ff.available()
        caps = [
            ProviderCapability(capability=Capability.VIDEO, provider="local-ffmpeg", mode=ProviderMode.LOCAL,
                               available=ok, reason=reason),
            ProviderCapability(capability=Capability.IMAGE, provider=procedural.PROVIDER, mode=ProviderMode.LOCAL,
                               available=True,
                               reason="Abstract visuals generated on this device; not an AI image model."),
        ]
        s = self.settings
        caps.append(self._ai_image_capability())
        caps.append(self._ai_video_capability())
        if s.stock_provider != "pexels":
            caps.append(ProviderCapability(capability=Capability.STOCK, provider="pexels", mode=ProviderMode.DISABLED,
                                           available=False, reason="Stock provider not enabled (STOCK_PROVIDER=disabled)."))
        elif usable_secret(s.pexels_api_key) is None:
            caps.append(ProviderCapability(capability=Capability.STOCK, provider="pexels", mode=ProviderMode.DISABLED,
                                           available=False, reason="Pexels API key is not configured."))
        else:
            caps.append(ProviderCapability(
                capability=Capability.STOCK, provider="pexels", mode=ProviderMode.LIVE, available=True,
                reason="Photos only; used per campaign only with external-provider consent.", paid=False))
        return caps

    def _ai_image_capability(self) -> ProviderCapability:
        s = self.settings
        def off(mode: ProviderMode, reason: str) -> ProviderCapability:
            return ProviderCapability(capability=Capability.IMAGE, provider="gemini", mode=mode, available=False,
                                      reason=reason, paid=True)

        if s.image_provider != "gemini":
            return off(ProviderMode.DISABLED, "AI image generation not enabled (IMAGE_PROVIDER=local).")
        if s.demo_mode:
            return off(ProviderMode.DISABLED, "Demo mode is on: AI image generation is not used.")
        if usable_secret(s.gemini_api_key) is None:
            return off(ProviderMode.DISABLED, "Gemini API key is not configured.")
        if s.max_ai_images_per_video <= 0:
            return off(ProviderMode.DISABLED, "AI images are disabled (MAX_AI_IMAGES_PER_VIDEO=0).")
        try:
            from app.providers.image import resolve_model

            model = resolve_model(s)
        except EngineError:
            return off(ProviderMode.DISABLED, "The configured Gemini image model id is invalid.")
        return ProviderCapability(
            capability=Capability.IMAGE, provider="gemini", mode=ProviderMode.LIVE, available=True, paid=True,
            reason=(f"AI scene images via Google Gemini ({model}), up to {s.max_ai_images_per_video} per video; "
                    "paid, used only with campaign consent and within the configured spend caps."))

    def _ai_video_capability(self) -> ProviderCapability:
        """AI video clips: ``VIDEO_PROVIDER=veo`` selects Google Gemini Omni (Veo is shut down in the Gemini API),
        the only AI-video provider. Reported LIVE only when it would really be used."""
        s = self.settings
        provider = "gemini-omni"

        def off(reason: str) -> ProviderCapability:
            return ProviderCapability(capability=Capability.VIDEO, provider=provider, mode=ProviderMode.DISABLED,
                                      available=False, reason=reason, paid=True)

        if s.video_provider != "veo":
            return off("AI video generation not enabled (VIDEO_PROVIDER=local).")
        if s.demo_mode:
            return off("Demo mode is on: AI video generation is not used.")
        from app.providers.video.gemini_omni import resolve_model

        if usable_secret(s.gemini_api_key) is None:
            return off("Gemini API key is not configured.")
        if s.max_ai_video_clips_per_video <= 0:
            return off("AI video is disabled (MAX_AI_VIDEO_CLIPS_PER_VIDEO=0).")
        try:
            model = resolve_model(s)
        except EngineError:
            return off("The configured AI video model id is invalid.")
        via = f"Google Gemini Omni ({model})"
        return ProviderCapability(
            capability=Capability.VIDEO, provider=provider, mode=ProviderMode.LIVE, available=True, paid=True,
            reason=(f"AI video clips via {via}, up to {s.max_ai_video_clips_per_video} "
                    f"per video, {s.max_ai_video_clip_seconds}s max each; paid, used only with campaign consent "
                    "and within the configured spend caps. Generated audio is discarded."))
