"""Shared enumerations. Manager-owned: do not change without approval."""
from enum import StrEnum


class CampaignStatus(StrEnum):
    DRAFT = "DRAFT"
    TRACK_UPLOADED = "TRACK_UPLOADED"
    ANALYZING = "ANALYZING"
    ANALYSIS_COMPLETE = "ANALYSIS_COMPLETE"
    GENERATING_CONCEPTS = "GENERATING_CONCEPTS"
    CONCEPTS_READY = "CONCEPTS_READY"
    GENERATING_ASSETS = "GENERATING_ASSETS"
    RENDERING = "RENDERING"
    EVALUATING = "EVALUATING"
    COMPLETED = "COMPLETED"
    PARTIALLY_COMPLETED = "PARTIALLY_COMPLETED"
    FAILED = "FAILED"


class JobStatus(StrEnum):
    QUEUED = "QUEUED"
    RUNNING = "RUNNING"
    SUCCEEDED = "SUCCEEDED"
    FAILED = "FAILED"
    CANCELED = "CANCELED"


class JobType(StrEnum):
    ANALYZE = "ANALYZE"
    GENERATE_CONCEPTS = "GENERATE_CONCEPTS"
    REGENERATE_CONCEPT = "REGENERATE_CONCEPT"
    RENDER_VIDEO = "RENDER_VIDEO"
    RUN_PIPELINE = "RUN_PIPELINE"


class VideoStatus(StrEnum):
    PENDING = "PENDING"
    RENDERING = "RENDERING"
    READY = "READY"
    FAILED = "FAILED"


class SegmentType(StrEnum):
    CHORUS = "CHORUS"
    HOOK = "HOOK"
    DROP = "DROP"
    BUILD_UP = "BUILD_UP"
    VERSE = "VERSE"
    BRIDGE = "BRIDGE"
    INTRO = "INTRO"
    OUTRO = "OUTRO"
    CUSTOM = "CUSTOM"  # user-defined


class Platform(StrEnum):
    TIKTOK = "TIKTOK"
    INSTAGRAM_REELS = "INSTAGRAM_REELS"
    YOUTUBE_SHORTS = "YOUTUBE_SHORTS"


class AssetKind(StrEnum):
    IMAGE = "IMAGE"
    VIDEO = "VIDEO"


class AssetSource(StrEnum):
    """How a visual was obtained. Always surfaced to the user."""

    LOCAL_PROCEDURAL = "LOCAL_PROCEDURAL"  # generated on-device, no AI model
    USER_UPLOAD = "USER_UPLOAD"
    STOCK = "STOCK"
    AI_IMAGE = "AI_IMAGE"
    AI_VIDEO = "AI_VIDEO"


class GenerationMode(StrEnum):
    """Never label DEMO_TEMPLATE output as AI-generated."""

    DEMO_TEMPLATE = "DEMO_TEMPLATE"  # deterministic local templates
    LLM = "LLM"  # live large-language-model output
    USER_EDITED = "USER_EDITED"


class Capability(StrEnum):
    LLM = "llm"
    TRANSCRIPTION = "transcription"
    IMAGE = "image"
    VIDEO = "video"
    STOCK = "stock"
    EVALUATION = "evaluation"


class ProviderMode(StrEnum):
    LOCAL = "local"  # on-device, deterministic / heuristic
    LIVE = "live"  # configured external provider
    DISABLED = "disabled"


class Motion(StrEnum):
    STATIC = "static"
    ZOOM_IN = "zoom_in"
    ZOOM_OUT = "zoom_out"
    PAN_LEFT = "pan_left"
    PAN_RIGHT = "pan_right"
    PAN_UP = "pan_up"
    PAN_DOWN = "pan_down"


class TransitionIn(StrEnum):
    CUT = "cut"
    FADE = "fade"
    CROSSFADE = "crossfade"


class RenderQuality(StrEnum):
    PREVIEW = "preview"  # 540x960
    FINAL = "final"  # 1080x1920
