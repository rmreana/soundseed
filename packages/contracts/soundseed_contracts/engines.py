"""Engine interfaces: the seams between the backend and the specialist engines.

Manager-owned. Each engine package exposes a factory at a fixed import path:

    app.services.music.get_engine(settings: EngineSettings) -> MusicEngine
    app.services.creative.get_engine(settings: EngineSettings) -> CreativeEngine
    app.services.video.get_engine(settings: EngineSettings) -> VideoEngine
    app.services.evaluation.get_engine(settings: EngineSettings) -> EvaluationEngine

Engines are synchronous, blocking, and free of DB/HTTP-framework dependencies.
The backend runs them in worker threads. Engines must:
- raise EngineError (never leak raw tracebacks / secrets) for expected failures;
- write files only inside the directories they are handed;
- never perform an external network call unless the provider is configured,
  `brief.external_providers_consent` is true and, for paid calls, the
  SpendGuard approves.
"""
from __future__ import annotations

from collections.abc import Callable, Collection
from pathlib import Path
from typing import Literal, Protocol, runtime_checkable

from pydantic import BaseModel, ConfigDict, Field, SecretStr, field_validator

from .models import (
    AudienceHypothesis,
    CampaignBrief,
    CampaignReport,
    ContentEvaluation,
    ContentFormat,
    CreativeConcept,
    EvaluationRequest,
    MediaProbe,
    MusicAnalysisResult,
    NormalizedTrack,
    ProviderCapability,
    ProviderUsageRecord,
    RenderRequest,
    RenderResult,
    SegmentCandidate,
    UserAsset,
)
from .secrets import usable_secret

ProgressCallback = Callable[[float, str], None]  # (fraction 0..1, short message)


class EngineError(Exception):
    """Expected, user-presentable engine failure.

    code: stable machine code, e.g. "unsupported_media", "audio_too_long",
          "provider_unavailable", "provider_timeout", "invalid_provider_response",
          "spend_limit", "consent_required", "render_failed", "render_timeout",
          "invalid_concept" (422), "invalid_segment" (422), "invalid_request" (422),
          "no_distinct_concept" (409), "media_tools_unavailable" (503).
    message: safe to show to the user (no paths, secrets or stack traces).
    detail: internal diagnostic for server logs only (must still be secret-free).
    """

    def __init__(self, code: str, message: str, *, retryable: bool = False, detail: str | None = None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.retryable = retryable
        self.detail = detail


class SpendGuard(Protocol):
    """External-call gate, implemented by the backend (F-003).

    Rules for engines:
    - `spend is None` means NO external call of any kind may be made.
    - Call authorize() immediately before EVERY outbound HTTP attempt (each retry
      is a new attempt), paid or free. Free calls pass estimated_cost_usd=0,
      paid=False. Anthropic calls are always paid=True with a cost estimate based
      on max_tokens.
    - authorize() checks LIVE campaign consent, provider enablement and (for paid
      calls) the global and per-campaign caps, and atomically reserves the
      estimate. It raises EngineError(code="spend_limit" | "consent_required").
    - Call record() after every attempt that reached the provider, with actual
      usage; this settles the reservation.
    """

    def authorize(self, *, capability: str, provider: str, estimated_cost_usd: float, paid: bool = True) -> None: ...

    def record(self, usage: ProviderUsageRecord) -> None: ...


class EngineSettings(BaseModel):
    """Built by the backend from server-side env. Secrets are SecretStr and are
    None when unset OR when the value is a placeholder (see secrets.py)."""

    model_config = ConfigDict(extra="forbid")

    demo_mode: bool = True
    ffmpeg_path: str = "ffmpeg"
    ffprobe_path: str = "ffprobe"
    max_audio_duration_s: int = 600
    max_upload_bytes: int = 50 * 1024 * 1024
    subprocess_timeout_s: int = 300
    assets_dir: Path  # repo `assets/` (content-templates, demo)

    llm_provider: Literal["demo", "anthropic", "gemini"] = "demo"
    stock_provider: Literal["disabled", "pexels"] = "disabled"
    image_provider: Literal["local", "gemini"] = "local"
    # "veo" = Google Gemini Omni clips (Veo itself is shut down in the Gemini API)
    video_provider: Literal["local", "veo"] = "local"
    transcription_provider: Literal["disabled"] = "disabled"
    evaluation_provider: Literal["heuristic"] = "heuristic"

    anthropic_api_key: SecretStr | None = None
    anthropic_model: str = "claude-sonnet-5-5"
    pexels_api_key: SecretStr | None = None
    gemini_api_key: SecretStr | None = None
    # Empty string = "use the adapter's documented default model" (adapter owner verifies it against the docs).
    gemini_text_model: str = ""
    gemini_image_model: str = ""
    max_ai_images_per_video: int = 6
    gemini_video_model: str = ""  # empty = the Veo adapter's documented default
    # AI video is slow and costly: hard cap on generated clips per rendered video and on seconds per clip.
    max_ai_video_clips_per_video: int = Field(default=2, ge=0, le=6)
    max_ai_video_clip_seconds: int = Field(default=8, ge=2, le=12)
    ai_video_poll_timeout_s: int = Field(default=600, ge=30, le=1800)

    # Excerpt selection: 0 = pure relevance ranking, 1 = pure diversity. The selector uses Maximal
    # Marginal Relevance: score = (1 - w) * relevance - w * max similarity to already selected excerpts.
    segment_diversity_weight: float = Field(default=0.35, ge=0.0, le=1.0)
    # An excerpt whose own heuristic score is below this fraction of the best candidate's score is never
    # selected just to add variety.
    segment_min_relevance_ratio: float = Field(default=0.6, ge=0.0, le=1.0)

    http_timeout_s: float = 30.0
    http_max_retries: int = 2
    max_download_bytes: int = 60 * 1024 * 1024

    # decode / resource limits (F-017)
    max_image_pixels: int = 40_000_000
    max_user_video_duration_s: int = 120
    max_output_bytes: int = 200 * 1024 * 1024

    @field_validator("anthropic_api_key", "pexels_api_key", "gemini_api_key", mode="before")
    @classmethod
    def _no_placeholders(cls, v):  # F-004: placeholders never become usable secrets
        return usable_secret(v)


@runtime_checkable
class MusicEngine(Protocol):
    def normalize(self, src: Path, dst_dir: Path) -> NormalizedTrack:
        """Content-validate an untrusted upload (ffprobe, not extension/MIME),
        enforce duration limits, transcode to canonical WAV in dst_dir."""

    def analyze(self, audio_path: Path, brief: CampaignBrief, progress: ProgressCallback | None = None) -> MusicAnalysisResult: ...

    def score_segment(self, analysis: MusicAnalysisResult, start_s: float, end_s: float) -> SegmentCandidate:
        """Score a user-adjusted excerpt (segment_type=CUSTOM unless it matches a detected one)."""

    def capabilities(self) -> list[ProviderCapability]: ...


@runtime_checkable
class CreativeEngine(Protocol):
    def list_formats(self) -> list[ContentFormat]: ...

    def generate_audiences(self, brief: CampaignBrief, analysis: MusicAnalysisResult, count: int = 3, spend: SpendGuard | None = None) -> list[AudienceHypothesis]: ...

    def generate_concepts(
        self,
        brief: CampaignBrief,
        analysis: MusicAnalysisResult,
        segments: list[SegmentCandidate],
        audiences: list[AudienceHypothesis],
        count: int,
        avoid: list[CreativeConcept] | None = None,
        spend: SpendGuard | None = None,
    ) -> list[CreativeConcept]:
        """Return `count` mutually distinct concepts, also distinct from `avoid`
        (different format and/or audience and/or segment). Regeneration of one
        concept = count=1 with avoid=<all current concepts>."""

    def validate_concept(
        self,
        concept: CreativeConcept,
        segments: list[SegmentCandidate],
        audiences: list[AudienceHypothesis],
        *,
        asset_ids: Collection[str] | None = None,  # campaign user-asset ids; scene.asset_id must be in it
    ) -> CreativeConcept:
        """Check referential integrity (format/audience/segment exist) and that
        scenes fit the segment. Raise EngineError(code="invalid_concept")."""

    def capabilities(self) -> list[ProviderCapability]: ...


@runtime_checkable
class VideoEngine(Protocol):
    def validate_user_media(self, src: Path, dst_dir: Path) -> UserAsset:
        """Content-validate an untrusted image/video upload and re-encode it
        into dst_dir (strips metadata). Raise EngineError("unsupported_media")."""

    def render(self, request: RenderRequest, progress: ProgressCallback | None = None, spend: SpendGuard | None = None) -> RenderResult: ...

    def probe(self, path: Path) -> MediaProbe: ...

    def capabilities(self) -> list[ProviderCapability]: ...


@runtime_checkable
class EvaluationEngine(Protocol):
    def evaluate(self, request: EvaluationRequest, spend: SpendGuard | None = None) -> ContentEvaluation: ...

    def build_report(
        self,
        concepts: list[CreativeConcept],
        evaluations: dict[str, ContentEvaluation],  # concept_id -> evaluation
        rendered_concept_ids: list[str],
        failed_concept_ids: list[str],
        processing_seconds: float,
        provider_usage: list[ProviderUsageRecord],
    ) -> CampaignReport: ...

    def capabilities(self) -> list[ProviderCapability]: ...
