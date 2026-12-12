/**
 * Hand-written mirror of packages/contracts/soundseed_contracts (CONTRACT_VERSION 1.9.0):
 * enums.py, models.py and api.py. Field names are exact. Datetimes are ISO-8601 strings.
 * If this file and the Python contracts disagree, the Python contracts win.
 */

export const CONTRACT_VERSION = "1.9.0";

// v1.9.0 fields are all optional here: an older API that omits them must still render.

// ---- enums.py ----------------------------------------------------------------
export const CAMPAIGN_STATUSES = [
  "DRAFT",
  "TRACK_UPLOADED",
  "ANALYZING",
  "ANALYSIS_COMPLETE",
  "GENERATING_CONCEPTS",
  "CONCEPTS_READY",
  "GENERATING_ASSETS",
  "RENDERING",
  "EVALUATING",
  "COMPLETED",
  "PARTIALLY_COMPLETED",
  "FAILED",
] as const;
export type CampaignStatus = (typeof CAMPAIGN_STATUSES)[number];

export type JobStatus = "QUEUED" | "RUNNING" | "SUCCEEDED" | "FAILED" | "CANCELED";
export type JobType = "ANALYZE" | "GENERATE_CONCEPTS" | "REGENERATE_CONCEPT" | "RENDER_VIDEO" | "RUN_PIPELINE";
export type VideoStatus = "PENDING" | "RENDERING" | "READY" | "FAILED";
export type SegmentType =
  | "CHORUS"
  | "HOOK"
  | "DROP"
  | "BUILD_UP"
  | "VERSE"
  | "BRIDGE"
  | "INTRO"
  | "OUTRO"
  | "CUSTOM";

export const PLATFORMS = ["TIKTOK", "INSTAGRAM_REELS", "YOUTUBE_SHORTS"] as const;
export type Platform = (typeof PLATFORMS)[number];

export type AssetKind = "IMAGE" | "VIDEO";
export type AssetSource = "LOCAL_PROCEDURAL" | "USER_UPLOAD" | "STOCK" | "AI_IMAGE" | "AI_VIDEO";
export type GenerationMode = "DEMO_TEMPLATE" | "LLM" | "USER_EDITED";
export type Capability = "llm" | "transcription" | "image" | "video" | "stock" | "evaluation";
export type ProviderMode = "local" | "live" | "disabled";
export type Motion = "static" | "zoom_in" | "zoom_out" | "pan_left" | "pan_right" | "pan_up" | "pan_down";
export type TransitionIn = "cut" | "fade" | "crossfade";
export type RenderQuality = "preview" | "final";

// ---- models.py limits ----------------------------------------------------------
export const LIMITS = {
  MIN_SEGMENT_S: 5.0,
  MAX_SEGMENT_S: 30.0,
  MAX_TRACK_S: 24 * 3600,
  MAX_SCENES: 12,
  MIN_SCENE_S: 0.5,
  MAX_LYRICS_CHARS: 10_000,
  MAX_HASHTAGS: 12,
  SHORT_TEXT: 120,
  MEDIUM_TEXT: 500,
  LONG_TEXT: 2000,
  OPENING_HOOK: 90,
  ON_SCREEN_TEXT: 90,
} as const;

export const EVALUATION_DISCLAIMER =
  "Heuristic creative-quality estimate. Not a measurement or prediction of views, engagement or virality.";

// ---- models.py -----------------------------------------------------------------
export interface ProviderCapability {
  capability: Capability;
  provider: string;
  mode: ProviderMode;
  available: boolean;
  reason?: string | null;
  paid: boolean;
}

export interface TrackInfo {
  duration_s: number;
  sample_rate: number;
  channels: number;
  codec: string;
  container: string;
}

export interface Section {
  start_s: number;
  end_s: number;
  label: string;
  repetition_group?: number | null;
  mean_energy: number;
}

export interface Transition {
  time_s: number;
  kind: "energy_rise" | "energy_drop" | "section_change";
  strength: number;
}

export interface LyricsAnalysis {
  language: string;
  themes: string[];
  emotional_tone: string[];
  memorable_phrases: string[];
  narrative_opportunities: string[];
  source: "manual" | "transcription";
  method: "heuristic" | "llm";
}

export interface SegmentCandidate {
  id: string;
  start_s: number;
  end_s: number;
  segment_type: SegmentType;
  score: number;
  explanation: string;
  score_components: Record<string, number>;
}

export interface MusicAnalysisResult {
  analysis_version: string;
  track: TrackInfo;
  bpm: number;
  bpm_confidence: number;
  beats: number[];
  onsets: number[];
  energy_hop_s: number;
  energy: number[];
  waveform_peaks: number[];
  sections: Section[];
  chorus_candidates: Section[];
  transitions: Transition[];
  moods: string[];
  energy_level: "low" | "medium" | "high";
  /** v1.9.0: estimated singing-voice activity 0..1 on the energy hop grid (empty when not computed). Heuristic. */
  vocal_activity?: number[];
  /** v1.9.0: heuristic affect estimates used for colour: arousal 0..1, valence -1..1. */
  arousal?: number | null;
  valence?: number | null;
  lyrics?: LyricsAnalysis | null;
  segments: SegmentCandidate[];
  warnings: string[];
}

export interface ContentFormat {
  id: string;
  name: string;
  description: string;
  compatible_moods: string[];
  suggested_duration_s: [number, number];
  hook_structure: string;
  scene_structure: string[];
  visual_requirements: string[];
  editing_style: string;
  audience_traits: string[];
  provenance: string;
}

export interface AudienceHypothesis {
  id: string;
  label: string;
  interests: string[];
  emotional_motivations: string[];
  suitable_format_ids: string[];
  recommended_platforms: Platform[];
  rationale: string;
  is_hypothesis: true;
  generation_mode: GenerationMode;
}

export const PALETTE_SOURCES = ["music_recommendation", "user_override"] as const;
export type PaletteSource = (typeof PALETTE_SOURCES)[number];

/** v1.9.0: one selectable colour palette for a concept. */
export interface PaletteOption {
  /** "music_recommendation": research-based heuristic from the music's arousal/valence (not generative AI).
   *  "user_override": from what the user stated or picked by hand. */
  source: PaletteSource;
  colors: string[];
  rationale: string;
}

export interface StoryboardScene {
  index: number;
  start_s: number;
  end_s: number;
  description: string;
  visual_prompt: string;
  on_screen_text?: string | null;
  motion: Motion;
  transition_in: TransitionIn;
  asset_id?: string | null;
}

export interface CreativeConcept {
  id: string;
  title: string;
  format_id: string;
  audience_id: string;
  segment_id: string;
  objective: string;
  opening_hook: string;
  justification: string;
  visual_direction: string;
  /** Always the ACTIVE palette. */
  palette: string[];
  /** v1.9.0: the options behind `palette` (0–2 entries, at most one per source). */
  palette_options?: PaletteOption[];
  palette_choice?: PaletteSource;
  scenes: StoryboardScene[];
  caption: string;
  hashtags: string[];
  recommended_platform: Platform;
  asset_requirements: string[];
  generation_mode: GenerationMode;
  provider: string;
}

export interface UsedAsset {
  scene_index: number;
  source: AssetSource;
  provider: string;
  license: string;
  attribution?: string | null;
  /** v1.1.0: https-only URL. The UI still scheme-checks it (safeExternalUrl) before rendering a link. */
  source_url?: string | null;
  asset_id?: string | null;
}

export interface MediaProbe {
  width: number;
  height: number;
  fps: number;
  duration_s: number;
  video_codec: string;
  audio_codec: string | null;
  has_audio: boolean;
  size_bytes: number;
}

export interface DimensionScore {
  dimension: string;
  label: string;
  score: number;
  explanation: string;
  method: "deterministic" | "heuristic" | "ai_assisted";
}

export interface ContentEvaluation {
  overall_score: number;
  dimensions: DimensionScore[];
  strengths: string[];
  weaknesses: string[];
  recommendations: string[];
  mode: "heuristic" | "ai_assisted";
  disclaimer: string;
}

export interface ProviderUsageRecord {
  capability: string;
  provider: string;
  model?: string | null;
  units: Record<string, number>;
  estimated_cost_usd?: number | null;
  paid: boolean;
}

export interface ReportVideoEntry {
  concept_id: string;
  title: string;
  overall_score: number | null;
  rendered: boolean;
  test_priority: number;
  reasoning: string;
}

export interface CampaignReport {
  concepts_total: number;
  videos_ready: number;
  videos_failed: number;
  diversity_score: number;
  diversity_explanation: string;
  processing_seconds: number;
  provider_usage: ProviderUsageRecord[];
  recommended_testing_order: ReportVideoEntry[];
  assumptions: string[];
  disclaimer: string;
}

// ---- api.py --------------------------------------------------------------------
export interface ErrorBody {
  code: string;
  message: string;
  details?: Record<string, unknown>[] | null;
  request_id: string;
}

export interface ErrorResponse {
  error: ErrorBody;
}

export interface HealthOut {
  status: string;
  version: string;
  demo_mode: boolean;
}

export interface LimitsOut {
  max_upload_size_mb: number;
  max_audio_duration_seconds: number;
  max_campaign_videos: number;
  max_concurrent_jobs: number;
}

export interface CapabilitiesOut {
  demo_mode: boolean;
  auth: string;
  paid_generation_enabled: boolean;
  providers: ProviderCapability[];
  limits: LimitsOut;
  notices: string[];
}

export interface CampaignCreate {
  song_title: string;
  artist_name: string;
  genre?: string | null;
  language?: string | null;
  objective?: string | null;
  target_platforms?: Platform[];
  audience_notes?: string | null;
  creative_preferences?: string | null;
  lyrics?: string | null;
  desired_video_count?: number;
  external_providers_consent?: boolean;
}

export type CampaignUpdate = Partial<{
  song_title: string | null;
  artist_name: string | null;
  genre: string | null;
  language: string | null;
  objective: string | null;
  target_platforms: Platform[] | null;
  audience_notes: string | null;
  creative_preferences: string | null;
  lyrics: string | null;
  desired_video_count: number | null;
  external_providers_consent: boolean | null;
}>;

export interface TrackOut {
  id: string;
  campaign_id: string;
  original_filename: string;
  info: TrackInfo;
  audio_url: string;
  created_at: string;
}

export interface CampaignOut {
  id: string;
  song_title: string;
  artist_name: string;
  genre: string | null;
  language: string | null;
  objective: string | null;
  target_platforms: Platform[];
  audience_notes: string | null;
  creative_preferences: string | null;
  lyrics: string | null;
  desired_video_count: number;
  external_providers_consent: boolean;
  status: CampaignStatus;
  status_message?: string | null;
  has_track: boolean;
  video_count: number;
  concept_count: number;
  thumbnail_url?: string | null;
  created_at: string;
  updated_at: string;
}

export interface CampaignList {
  items: CampaignOut[];
}

export interface AnalysisOut {
  campaign_id: string;
  result: MusicAnalysisResult;
  created_at: string;
}

export interface SegmentOut extends SegmentCandidate {
  campaign_id: string;
  user_adjusted: boolean;
  preview_url: string;
}

export interface SegmentList {
  items: SegmentOut[];
}

export interface SegmentWrite {
  start_s: number;
  end_s: number;
}

export interface ConceptOut extends CreativeConcept {
  campaign_id: string;
  version: number;
  stale_video: boolean;
  updated_at: string;
}

export interface ConceptsOut {
  audiences: AudienceHypothesis[];
  concepts: ConceptOut[];
  formats: ContentFormat[];
}

export type ConceptUpdate = Partial<{
  title: string;
  opening_hook: string;
  caption: string;
  hashtags: string[];
  visual_direction: string;
  palette: string[];
  /** v1.9.0: switch between stored options. Sending `palette` instead creates/selects the user override. */
  palette_choice: PaletteSource;
  segment_id: string;
  scenes: StoryboardScene[];
}>;

export interface GenerateConceptsIn {
  count?: number | null;
  replace_existing?: boolean;
}

export interface RenderIn {
  quality?: RenderQuality;
}

export interface RunPipelineIn {
  force?: boolean;
  quality?: RenderQuality;
}

export interface MediaAssetOut {
  id: string;
  campaign_id: string;
  kind: AssetKind;
  original_filename: string;
  width: number;
  height: number;
  duration_s: number | null;
  content_url: string;
  created_at: string;
}

export interface MediaAssetList {
  items: MediaAssetOut[];
}

export interface VideoOut {
  id: string;
  campaign_id: string;
  concept_id: string;
  concept_version: number;
  status: VideoStatus;
  quality: RenderQuality;
  error_message?: string | null;
  probe?: MediaProbe | null;
  used_assets: UsedAsset[];
  generation_summary?: string | null;
  evaluation?: ContentEvaluation | null;
  stream_url?: string | null;
  download_url?: string | null;
  thumbnail_url?: string | null;
  render_seconds?: number | null;
  created_at: string;
  updated_at: string;
}

export interface VideoList {
  items: VideoOut[];
}

export interface JobOut {
  id: string;
  campaign_id: string;
  type: JobType;
  status: JobStatus;
  progress: number;
  stage?: string | null;
  target_id?: string | null;
  parent_job_id?: string | null;
  attempt: number;
  max_attempts: number;
  error_code?: string | null;
  error_message?: string | null;
  retryable: boolean;
  created_at: string;
  started_at?: string | null;
  finished_at?: string | null;
}

export interface JobList {
  items: JobOut[];
}

export interface ReportOut {
  campaign_id: string;
  report: CampaignReport;
  generated_at: string;
}
