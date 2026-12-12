"""Deterministic fake engines implementing the contract Protocols (tests only; never importable
from `app/`). They do no real media work: "valid audio" is a file starting with FAKE_AUDIO_MAGIC,
"valid image" a file starting with the PNG signature."""
from __future__ import annotations

import threading
import time
from pathlib import Path

from soundseed_contracts.engines import EngineError
from soundseed_contracts.enums import (
    AssetKind,
    AssetSource,
    Capability,
    GenerationMode,
    Platform,
    ProviderMode,
    SegmentType,
)
from soundseed_contracts.models import (
    AudienceHypothesis,
    CampaignReport,
    ContentEvaluation,
    ContentFormat,
    CreativeConcept,
    DimensionScore,
    MediaProbe,
    MusicAnalysisResult,
    NormalizedTrack,
    ProviderCapability,
    RenderResult,
    ReportVideoEntry,
    SegmentCandidate,
    StoryboardScene,
    TrackInfo,
    UsedAsset,
    UserAsset,
    new_id,
)

FAKE_AUDIO_MAGIC = b"FAKEAUDIO"
PNG_MAGIC = b"\x89PNG\r\n\x1a\n"
TRACK_S = 60.0


def _info(duration: float = TRACK_S) -> TrackInfo:
    return TrackInfo(duration_s=duration, sample_rate=44100, channels=2, codec="pcm_s16le", container="wav")


class FakeMusic:
    def __init__(self):
        self.analyze_calls = 0
        self.analyze_delay = 0.0
        self.fail_retryable_times = 0
        self.gate: threading.Event | None = None  # when set, analyze waits for it

    def normalize(self, src: Path, dst_dir: Path) -> NormalizedTrack:
        with open(src, "rb") as fh:
            head = fh.read(len(FAKE_AUDIO_MAGIC))
        if head != FAKE_AUDIO_MAGIC:
            raise EngineError("unsupported_media", "not audio", detail="magic mismatch")
        out = dst_dir / "canonical.wav"
        out.write_bytes(b"RIFF....WAVEfake")
        return NormalizedTrack(path=out, source_info=_info(), info=_info())

    def analyze(self, audio_path, brief, progress=None) -> MusicAnalysisResult:
        self.analyze_calls += 1
        assert Path(audio_path).is_file()
        if self.fail_retryable_times > 0:
            self.fail_retryable_times -= 1
            raise EngineError("analysis_failed", "transient", retryable=True)
        steps = 5
        for i in range(steps):
            if self.gate is not None:
                while not self.gate.wait(0.02):
                    if progress:
                        progress(i / steps, "waiting")
            if progress:
                progress(i / steps, f"step {i}")
            if self.analyze_delay:
                time.sleep(self.analyze_delay / steps)
        segments = [
            SegmentCandidate(start_s=10, end_s=25, segment_type=SegmentType.CHORUS, score=80, explanation="chorus"),
            SegmentCandidate(start_s=30, end_s=45, segment_type=SegmentType.HOOK, score=70, explanation="hook"),
            SegmentCandidate(start_s=0, end_s=15, segment_type=SegmentType.INTRO, score=50, explanation="intro"),
        ]
        return MusicAnalysisResult(
            analysis_version="fake-1", track=_info(), bpm=120, bpm_confidence=0.9,
            beats=[i * 0.5 for i in range(120)], onsets=[1.0, 2.0], energy_hop_s=0.5, energy=[0.5] * 120,
            waveform_peaks=[0.5] * 100, sections=[], chorus_candidates=[], transitions=[], moods=["energetic"],
            energy_level="high", segments=segments,
        )

    def score_segment(self, analysis, start_s, end_s) -> SegmentCandidate:
        return SegmentCandidate(start_s=start_s, end_s=end_s, segment_type=SegmentType.CUSTOM, score=55,
                                explanation="custom excerpt (fake score)")

    def capabilities(self):
        return [ProviderCapability(capability=Capability.EVALUATION, provider="fake-music", mode=ProviderMode.LOCAL,
                                   available=True)]


FORMAT_IDS = ["lyric-closeup", "mood-montage", "story-pov"]


class FakeCreative:
    def __init__(self):
        self.calls = 0

    def list_formats(self):
        return [ContentFormat(id=f, name=f.replace("-", " ").title(), description="fake format",
                              compatible_moods=["energetic"], suggested_duration_s=(10, 20), hook_structure="hook",
                              scene_structure=["a", "b"], visual_requirements=[], editing_style="fast",
                              audience_traits=[], provenance="Fake test format")
                for f in FORMAT_IDS]

    def generate_audiences(self, brief, analysis, count=3, spend=None):
        return [AudienceHypothesis(label=f"Audience {i}", interests=["music"], emotional_motivations=["joy"],
                                   suitable_format_ids=[FORMAT_IDS[i % 3]], recommended_platforms=[Platform.TIKTOK],
                                   rationale="fake", generation_mode=GenerationMode.DEMO_TEMPLATE)
                for i in range(count)]

    def generate_concepts(self, brief, analysis, segments, audiences, count, avoid=None, spend=None):
        self.calls += 1
        out = []
        offset = len(avoid or [])
        for i in range(count):
            k = i + offset
            seg = segments[k % len(segments)]
            out.append(CreativeConcept(
                title=f"Concept {self.calls}-{k}", format_id=FORMAT_IDS[k % 3], audience_id=audiences[k % len(audiences)].id,
                segment_id=seg.id, objective="test", opening_hook="Look at this", justification="fake justification",
                visual_direction="neon", palette=["#000000", "#ffffff"],
                scenes=[StoryboardScene(index=0, start_s=0, end_s=5, description="a", visual_prompt="a"),
                        StoryboardScene(index=1, start_s=5, end_s=10, description="b", visual_prompt="b")],
                caption="caption", hashtags=["#test"], recommended_platform=Platform.TIKTOK, asset_requirements=[],
                generation_mode=GenerationMode.DEMO_TEMPLATE, provider="demo-templates",
            ))
        return out

    def validate_concept(self, concept, segments, audiences, *, asset_ids=None):
        self.last_asset_ids = None if asset_ids is None else set(asset_ids)
        pinned = {s.asset_id for s in concept.scenes if s.asset_id}
        if pinned - set(asset_ids or ()):
            raise EngineError("invalid_concept", "unknown asset")
        if concept.segment_id not in {s.id for s in segments}:
            raise EngineError("invalid_concept", "unknown segment")
        if concept.audience_id not in {a.id for a in audiences}:
            raise EngineError("invalid_concept", "unknown audience")
        if concept.format_id not in FORMAT_IDS:
            raise EngineError("invalid_concept", "unknown format")
        seg = next(s for s in segments if s.id == concept.segment_id)
        if concept.total_duration_s > seg.end_s - seg.start_s + 0.05:
            raise EngineError("invalid_concept", "too long")
        return concept

    def capabilities(self):
        return [ProviderCapability(capability=Capability.LLM, provider="demo-templates", mode=ProviderMode.LOCAL,
                                   available=True)]


class FakeVideo:
    def __init__(self):
        self.fail_titles: set[str] = set()
        self.fail_all = False
        self.render_calls = 0
        self.escape_path = False
        self.warnings: list[str] = []
        self.lock = threading.Lock()

    def validate_user_media(self, src, dst_dir):
        with open(src, "rb") as fh:
            head = fh.read(8)
        if head != PNG_MAGIC:
            raise EngineError("unsupported_media", "not an image")
        out = dst_dir / "asset.png"
        out.write_bytes(PNG_MAGIC + b"fakeimage")
        return UserAsset(id=new_id(), kind=AssetKind.IMAGE, path=out, width=100, height=100)

    def render(self, request, progress=None, spend=None):
        with self.lock:
            self.render_calls += 1
        if self.fail_all or request.concept.title in self.fail_titles:
            raise EngineError("render_failed", "fake render failure", detail="ffmpeg exit 1")
        assert Path(request.audio_path).is_file()
        for i in range(3):
            if progress:
                progress(i / 3, f"render {i}")
        out = Path(request.output_dir)
        video = out / "video.mp4"
        thumb = out / "thumb.jpg"
        if self.escape_path:
            video = out.parent / "escaped.mp4"
        video.write_bytes(b"\x00\x00\x00\x18ftypmp42" + b"0" * 2000)
        thumb.write_bytes(b"\xff\xd8\xff\xe0fakejpeg")
        return RenderResult(
            video_path=video, thumbnail_path=thumb,
            probe=MediaProbe(width=1080, height=1920, fps=30, duration_s=10, video_codec="h264", audio_codec="aac",
                             has_audio=True, size_bytes=video.stat().st_size),
            used_assets=[UsedAsset(scene_index=0, source=AssetSource.LOCAL_PROCEDURAL, provider="local",
                                   license="Generated locally")],
            render_seconds=0.01,
            warnings=list(self.warnings),
        )

    def probe(self, path):
        raise NotImplementedError

    def capabilities(self):
        return [ProviderCapability(capability=Capability.IMAGE, provider="local-procedural", mode=ProviderMode.LOCAL,
                                   available=True),
                ProviderCapability(capability=Capability.STOCK, provider="pexels", mode=ProviderMode.DISABLED,
                                   available=False, reason="Not configured")]


class FakeEvaluation:
    def evaluate(self, request, spend=None):
        return ContentEvaluation(
            overall_score=70, dimensions=[DimensionScore(dimension="hook_clarity", label="Hook", score=70,
                                                         explanation="fake", method="heuristic")],
            strengths=[], weaknesses=[], recommendations=[], mode="heuristic")

    def build_report(self, concepts, evaluations, rendered_concept_ids, failed_concept_ids, processing_seconds,
                     provider_usage):
        order = [ReportVideoEntry(concept_id=c.id, title=c.title,
                                  overall_score=evaluations[c.id].overall_score if c.id in evaluations else None,
                                  rendered=c.id in rendered_concept_ids, test_priority=i + 1, reasoning="fake")
                 for i, c in enumerate(concepts)]
        return CampaignReport(concepts_total=len(concepts), videos_ready=len(rendered_concept_ids),
                              videos_failed=len(failed_concept_ids), diversity_score=50, diversity_explanation="fake",
                              processing_seconds=processing_seconds, provider_usage=provider_usage,
                              recommended_testing_order=order, assumptions=["fake"])

    def capabilities(self):
        return [ProviderCapability(capability=Capability.EVALUATION, provider="heuristic", mode=ProviderMode.LOCAL,
                                   available=True)]
