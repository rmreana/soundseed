"""Server-side settings (env + optional `.env`), startup safety checks and EngineSettings.

The API has no authentication, so it fails closed: it refuses to start unless it is bound to a
loopback address, not in production mode, and every allowed browser origin is a loopback origin.
"""
from __future__ import annotations

import ipaddress
import math
from pathlib import Path
from typing import Annotated, Literal
from urllib.parse import urlsplit

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict
from soundseed_contracts.engines import EngineSettings
from soundseed_contracts.secrets import usable_secret

REPO_ROOT = Path(__file__).resolve().parents[3]
APP_VERSION = "0.1.0"
AI_VIDEO_CONCURRENCY = 3  # mirrors app.services.video.renderer.AI_VIDEO_CONCURRENCY
RENDER_BASE_ALLOWANCE_S = 600  # AI images + scene rendering + compose, on top of the AI-video wait
PIPELINE_BASE_ALLOWANCE_S = 1200  # analysis + concepts, on top of the renders


class StartupError(RuntimeError):
    """Raised when the configuration is unsafe or incomplete. The process must not start."""


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=str(REPO_ROOT / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    # application
    app_env: Literal["development", "test", "production"] = "development"
    app_host: str = "127.0.0.1"
    app_port: int = Field(default=8000, ge=1, le=65535)
    demo_mode: bool = True

    # persistence
    database_url: str = "sqlite:///./data/soundseed.db"
    storage_provider: Literal["local"] = "local"
    storage_path: str = "./data/storage"

    # providers
    llm_provider: str = "demo"
    stock_provider: str = "disabled"
    image_provider: str = "local"
    video_provider: str = "local"
    transcription_provider: Literal["disabled"] = "disabled"  # transcription is not implemented
    evaluation_provider: str = "heuristic"
    anthropic_api_key: SecretStr | None = None
    anthropic_model: str = "claude-sonnet-5-5"
    pexels_api_key: SecretStr | None = None
    gemini_api_key: SecretStr | None = None
    gemini_text_model: str = Field(default="", max_length=80)  # "" = adapter's documented default
    gemini_image_model: str = Field(default="", max_length=80)  # "" = adapter's documented default
    max_ai_images_per_video: int = Field(default=6, ge=0, le=12)
    # AI video (VIDEO_PROVIDER=veo; served by Google Gemini Omni because Veo is shut down in the Gemini API)
    gemini_video_model: str = Field(default="", max_length=80)  # "" = adapter's documented default
    max_ai_video_clips_per_video: int = Field(default=2, ge=0, le=6)
    max_ai_video_clip_seconds: int = Field(default=8, ge=2, le=12)
    ai_video_timeout_s: int = Field(default=600, ge=30, le=1800)  # wait for one clip (EngineSettings poll timeout)
    # limits
    max_upload_size_mb: int = Field(default=50, ge=1, le=500)
    max_audio_duration_seconds: int = Field(default=600, ge=10, le=3600)
    max_campaign_videos: int = Field(default=5, ge=1, le=5)
    max_concurrent_jobs: int = Field(default=2, ge=1, le=8)
    max_assets_per_campaign: int = Field(default=20, ge=0, le=20)
    max_json_body_bytes: int = Field(default=64 * 1024, ge=1024, le=1024 * 1024)

    # spending (paid calls are off unless ALL are set)
    allow_paid_generation: bool = False
    max_paid_generations_per_campaign: int = Field(default=0, ge=0)
    max_campaign_cost_usd: float = Field(default=0.0, ge=0)
    max_total_cost_usd: float = Field(default=0.0, ge=0)  # global cap across all campaigns (F-003)

    # global caps (F-018)
    max_campaigns: int = Field(default=200, ge=1)
    max_queued_jobs: int = Field(default=20, ge=1)

    # browser security
    allowed_origins: Annotated[list[str], NoDecode] = ["http://localhost:3000", "http://127.0.0.1:3000"]

    # rate limiting (token bucket per client IP on mutating routes)
    rate_limit_per_minute: int = Field(default=240, ge=1)
    rate_limit_burst: int = Field(default=60, ge=1)

    # tools / engines
    ffmpeg_path: str = "ffmpeg"
    ffprobe_path: str = "ffprobe"
    subprocess_timeout_s: int = Field(default=300, ge=5, le=3600)
    assets_dir: str = str(REPO_ROOT / "assets")
    # excerpt selection (contracts v1.6.0): 0 = pure relevance ranking … 1 = pure diversity
    segment_diversity_weight: float = Field(default=0.35, ge=0.0, le=1.0, allow_inf_nan=False)
    segment_min_relevance_ratio: float = Field(default=0.6, ge=0.0, le=1.0, allow_inf_nan=False)

    # jobs: per-type timeouts (seconds)
    job_timeout_analyze_s: int = Field(default=600, ge=1)
    job_timeout_concepts_s: int = Field(default=300, ge=1)
    job_timeout_render_s: int = Field(default=900, ge=1)
    job_timeout_pipeline_s: int = Field(default=3600, ge=1)
    job_poll_interval_s: float = Field(default=0.25, gt=0, le=5)

    log_level: str = "INFO"

    def secret_values(self) -> tuple[str, ...]:
        """Exact configured secret values, for log redaction only."""
        out = []
        for s in (self.anthropic_api_key, self.pexels_api_key, self.gemini_api_key):
            if s is not None:
                out.append(s.get_secret_value())
        return tuple(out)

    @field_validator("allowed_origins", mode="before")
    @classmethod
    def _split_origins(cls, v: object) -> object:
        if isinstance(v, str):
            return [o.strip() for o in v.split(",") if o.strip()]
        return v

    @field_validator("llm_provider", "image_provider", "stock_provider", "video_provider",
                     "transcription_provider", mode="before")
    @classmethod
    def _provider_name(cls, v: object) -> object:
        return v.strip().lower() if isinstance(v, str) else v

    @field_validator("gemini_text_model", "gemini_image_model", "gemini_video_model", mode="before")
    @classmethod
    def _model_id(cls, v: object) -> object:
        return v.strip() if isinstance(v, str) else v

    @field_validator("anthropic_api_key", "pexels_api_key", "gemini_api_key", mode="before")
    @classmethod
    def _placeholder_is_none(cls, v: object) -> SecretStr | None:
        if v is None or isinstance(v, (str, SecretStr)):
            return usable_secret(v)  # type: ignore[arg-type]
        raise ValueError("invalid secret value")

    # ---- derived ---------------------------------------------------------------------------
    @property
    def max_upload_bytes(self) -> int:
        return self.max_upload_size_mb * 1024 * 1024

    @property
    def paid_generation_enabled(self) -> bool:
        return (
            self.allow_paid_generation
            and self.max_paid_generations_per_campaign > 0
            and self.max_campaign_cost_usd > 0
            and self.max_total_cost_usd > 0
            and math.isfinite(self.max_campaign_cost_usd)
            and math.isfinite(self.max_total_cost_usd)
        )

    @property
    def storage_root(self) -> Path:
        return _resolve_repo_path(self.storage_path)

    @property
    def sqlite_path(self) -> Path:
        prefix = "sqlite:///"
        if not self.database_url.startswith(prefix):
            raise StartupError("DATABASE_URL must be a sqlite:/// URL")
        raw = self.database_url[len(prefix):]
        if not raw or raw.startswith(":memory:") or "?" in raw:
            raise StartupError("DATABASE_URL must point to a SQLite file")
        return _resolve_repo_path(raw)

    @property
    def trusted_hosts(self) -> set[str]:
        hosts = {"localhost", "127.0.0.1"}
        if self.app_host.strip("[]") == "::1":
            hosts.add("[::1]")
        if self.app_env == "test":
            hosts.add("testserver")
        return hosts

    @property
    def ai_video_active(self) -> bool:
        if self.demo_mode or self.max_ai_video_clips_per_video <= 0:
            return False
        if self.video_provider == "veo":
            return usable_secret(self.gemini_api_key) is not None
        return False

    def job_timeout_s(self, job_type: str) -> int:
        render = self.job_timeout_render_s
        pipeline = self.job_timeout_pipeline_s
        if self.ai_video_active:
            # One render may wait up to AI_VIDEO_TIMEOUT_S per wave of (<= 3 concurrent) AI clips, on top of the
            # normal render time: extend the render (and the pipeline that waits for its renders) accordingly.
            waves = math.ceil(self.max_ai_video_clips_per_video / AI_VIDEO_CONCURRENCY)
            render = max(render, self.ai_video_timeout_s * waves + RENDER_BASE_ALLOWANCE_S)
            rounds = math.ceil(self.max_campaign_videos / self.max_concurrent_jobs)
            pipeline = max(pipeline, render * rounds + PIPELINE_BASE_ALLOWANCE_S)
        return {
            "ANALYZE": self.job_timeout_analyze_s,
            "GENERATE_CONCEPTS": self.job_timeout_concepts_s,
            "REGENERATE_CONCEPT": self.job_timeout_concepts_s,
            "RENDER_VIDEO": render,
            "RUN_PIPELINE": pipeline,
        }[job_type]


def _resolve_repo_path(raw: str) -> Path:
    p = Path(raw).expanduser()
    if not p.is_absolute():
        p = REPO_ROOT / p
    return p.resolve()


def _is_loopback_host(host: str) -> bool:
    host = host.strip().strip("[]").lower()
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def validate_startup(settings: Settings) -> None:
    """Fail closed on any configuration that would expose the unauthenticated API."""
    if settings.app_env == "production":
        raise StartupError("APP_ENV=production is not supported: the API has no authentication")
    if not _is_loopback_host(settings.app_host):
        raise StartupError("APP_HOST must be a loopback address (127.0.0.1, ::1 or localhost)")
    if not settings.allowed_origins:
        raise StartupError("ALLOWED_ORIGINS must list at least one loopback origin")
    for origin in settings.allowed_origins:
        if "*" in origin:
            raise StartupError("ALLOWED_ORIGINS must not contain wildcards")
        parts = urlsplit(origin)
        if parts.scheme not in ("http", "https") or not parts.hostname:
            raise StartupError("ALLOWED_ORIGINS entries must be http(s)://host[:port]")
        if parts.path not in ("", "/") or parts.query or parts.fragment or parts.username:
            raise StartupError("ALLOWED_ORIGINS entries must not contain a path, query or credentials")
        if not _is_loopback_host(parts.hostname):
            raise StartupError("ALLOWED_ORIGINS may only contain loopback origins")
    _ = settings.sqlite_path  # validates DATABASE_URL
    root = settings.storage_root
    web_dir = (REPO_ROOT / "apps" / "web").resolve()
    if root == web_dir or root.is_relative_to(web_dir):
        raise StartupError("STORAGE_PATH must not be inside a web-served directory")


def normalized_origins(settings: Settings) -> list[str]:
    return [o.rstrip("/") for o in settings.allowed_origins]


def build_engine_settings(settings: Settings) -> EngineSettings:
    return EngineSettings(
        demo_mode=settings.demo_mode,
        ffmpeg_path=settings.ffmpeg_path,
        ffprobe_path=settings.ffprobe_path,
        max_audio_duration_s=settings.max_audio_duration_seconds,
        max_upload_bytes=settings.max_upload_bytes,
        subprocess_timeout_s=settings.subprocess_timeout_s,
        assets_dir=_resolve_repo_path(settings.assets_dir),
        llm_provider=settings.llm_provider,
        stock_provider=settings.stock_provider,
        image_provider=settings.image_provider,
        video_provider=settings.video_provider,
        transcription_provider=settings.transcription_provider,
        evaluation_provider=settings.evaluation_provider,
        anthropic_api_key=usable_secret(settings.anthropic_api_key),
        anthropic_model=settings.anthropic_model,
        pexels_api_key=usable_secret(settings.pexels_api_key),
        gemini_api_key=usable_secret(settings.gemini_api_key),
        gemini_text_model=settings.gemini_text_model,
        gemini_image_model=settings.gemini_image_model,
        max_ai_images_per_video=settings.max_ai_images_per_video,
        gemini_video_model=settings.gemini_video_model,
        max_ai_video_clips_per_video=settings.max_ai_video_clips_per_video,
        max_ai_video_clip_seconds=settings.max_ai_video_clip_seconds,
        ai_video_poll_timeout_s=settings.ai_video_timeout_s,
        segment_diversity_weight=settings.segment_diversity_weight,
        segment_min_relevance_ratio=settings.segment_min_relevance_ratio,
    )
