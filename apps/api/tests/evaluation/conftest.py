"""Contract-built fixtures for the evaluation engine (no files, no network)."""
from __future__ import annotations

from pathlib import Path

import pytest
from app.services.evaluation import get_engine
from soundseed_contracts.engines import EngineSettings
from soundseed_contracts.enums import GenerationMode, Platform, SegmentType
from soundseed_contracts.models import (
    AudienceHypothesis,
    CampaignBrief,
    ContentFormat,
    CreativeConcept,
    EvaluationRequest,
    LyricsAnalysis,
    MediaProbe,
    MusicAnalysisResult,
    SegmentCandidate,
    StoryboardScene,
    TrackInfo,
)

BPM = 120.0
BEAT = 60.0 / BPM
SEG_START = 20.0

SEG_A = "a" * 32
SEG_B = "b" * 32
AUD_DANCE = "d" * 32
AUD_SAD = "e" * 32


def make_format(fid: str, moods: list[str], traits: list[str], style: str, dur=(8.0, 20.0)) -> ContentFormat:
    return ContentFormat(
        id=fid, name=fid.replace("-", " ").title(), description="Test format.", compatible_moods=moods,
        suggested_duration_s=dur, hook_structure="Hook up front.", scene_structure=["Open", "Middle", "End"],
        visual_requirements=[], editing_style=style, audience_traits=traits, provenance="Test fixture.")


FORMATS = {
    "dance-moment": make_format("dance-moment", ["energetic", "happy", "playful", "euphoric"],
                                ["party", "high-energy", "dance"], "Fast cuts on the beat, punchy and snappy."),
    "night-drive": make_format("night-drive", ["melancholic", "dreamy", "dark", "nostalgic"],
                               ["chill", "emotional"], "Slow, continuous motion; minimal cuts; gentle crossfades."),
    "festival-recap": make_format("festival-recap", ["euphoric", "energetic", "epic"],
                                  ["party", "festival"], "Quick cuts synced to the beat."),
}

AUDIENCES = {
    AUD_DANCE: AudienceHypothesis(
        id=AUD_DANCE, label="Festival and nightlife fans", interests=["festivals", "dance", "party nights"],
        emotional_motivations=["reliving the best nights", "feeling euphoric"],
        suitable_format_ids=["dance-moment", "festival-recap"],
        recommended_platforms=[Platform.TIKTOK, Platform.INSTAGRAM_REELS], rationale="Test.",
        generation_mode=GenerationMode.DEMO_TEMPLATE),
    AUD_SAD: AudienceHypothesis(
        id=AUD_SAD, label="Late-night overthinkers", interests=["journaling", "comfort shows"],
        emotional_motivations=["catharsis", "feeling understood"], suitable_format_ids=["night-drive"],
        recommended_platforms=[Platform.YOUTUBE_SHORTS], rationale="Test.",
        generation_mode=GenerationMode.DEMO_TEMPLATE),
}


def make_analysis(lyrics: bool = True) -> MusicAnalysisResult:
    beats = [round(i * BEAT, 3) for i in range(int(60 / BEAT))]
    hop = 0.5
    energy = [0.3 if (i * hop) < SEG_START else 0.8 for i in range(int(60 / hop))]
    return MusicAnalysisResult(
        analysis_version="test", track=TrackInfo(duration_s=60, sample_rate=44100, channels=2, codec="pcm_s16le",
                                                 container="wav"),
        bpm=BPM, bpm_confidence=0.9, beats=beats, onsets=beats, energy_hop_s=hop, energy=energy,
        waveform_peaks=[0.5] * 10, sections=[], chorus_candidates=[], transitions=[],
        moods=["energetic", "danceable", "bright", "uplifting"], energy_level="high",
        lyrics=LyricsAnalysis(language="en", themes=["nightlife"], emotional_tone=["joyful", "urgent"],
                              memorable_phrases=["we dance all night"], narrative_opportunities=[],
                              source="manual", method="heuristic") if lyrics else None,
        segments=[segment(SEG_A), segment(SEG_B, start=40.0)],
    )


def segment(sid: str, start: float = SEG_START, length: float = 15.0) -> SegmentCandidate:
    return SegmentCandidate(id=sid, start_s=start, end_s=start + length, segment_type=SegmentType.CHORUS, score=80,
                            explanation="Test segment.")


def scenes(bounds: list[float], texts: list[str | None]) -> list[StoryboardScene]:
    return [StoryboardScene(index=i, start_s=bounds[i], end_s=bounds[i + 1], description="Scene.",
                            visual_prompt="Neon crowd.", on_screen_text=texts[i]) for i in range(len(bounds) - 1)]


def make_concept(cid: str, *, title: str, fmt: str, aud: str, seg: str, hook: str,
                 bounds: list[float], texts: list[str | None], palette: list[str],
                 platform: Platform = Platform.TIKTOK) -> CreativeConcept:
    return CreativeConcept(
        id=cid, title=title, format_id=fmt, audience_id=aud, segment_id=seg, objective="Test.",
        opening_hook=hook, justification="Test.", visual_direction="Test.", palette=palette,
        scenes=scenes(bounds, texts), caption="Test caption.", hashtags=["#test"], recommended_platform=platform,
        asset_requirements=[], generation_mode=GenerationMode.DEMO_TEMPLATE, provider="demo-templates")


def strong_concept(cid: str = "1" * 32) -> CreativeConcept:
    # 12 s total, cuts every 2 s (= 4 beats at 120 BPM, all on the beat), hook in scene 0.
    b = [0.0, 2.0, 4.0, 6.0, 8.0, 10.0, 12.0]
    return make_concept(cid, title="Dance floor at midnight", fmt="dance-moment", aud=AUD_DANCE, seg=SEG_A,
                        hook="When the drop hits at midnight", bounds=b,
                        texts=["When the drop hits at midnight", None, "Hands up", None, None, "Neon Nights"],
                        palette=["#FF3D7F", "#FFB800", "#00E0FF"])


def weak_concept(cid: str = "2" * 32) -> CreativeConcept:
    # Mismatched format/audience/platform, long hook never shown, off-beat cuts, dense text, dull palette.
    b = [0.0, 0.73, 1.37, 9.11, 14.0]
    long_hook = "Honestly this is probably the most incredibly complicated introductory sentence imaginable"
    dense = "So many words crammed into a tiny card that nobody can possibly read it"
    return make_concept(cid, title="Slow night drive", fmt="night-drive", aud=AUD_DANCE, seg=SEG_A,
                        hook=long_hook[:90], bounds=b, texts=[None, dense, None, None],
                        palette=["#808080", "#7A7A7A"], platform=Platform.YOUTUBE_SHORTS)


def good_probe(duration: float = 12.0, preview: bool = False) -> MediaProbe:
    w, h = (540, 960) if preview else (1080, 1920)
    return MediaProbe(width=w, height=h, fps=30.0, duration_s=duration, video_codec="h264", audio_codec="aac",
                      has_audio=True, size_bytes=2_000_000)


BRIEF = CampaignBrief(song_title="Neon Nights", artist_name="The Testers", target_platforms=[Platform.TIKTOK])


def make_request(concept: CreativeConcept, all_concepts: list[CreativeConcept], probe: MediaProbe | None = None,
                 *, analysis: MusicAnalysisResult | None = None, use_probe: bool = True) -> EvaluationRequest:
    an = analysis or make_analysis()
    seg = next(s for s in an.segments if s.id == concept.segment_id)
    if use_probe and probe is None:
        probe = good_probe(concept.total_duration_s)
    return EvaluationRequest(concept=concept, all_concepts=all_concepts, audience=AUDIENCES[concept.audience_id],
                             content_format=FORMATS[concept.format_id], segment=seg, analysis=an, probe=probe,
                             brief=BRIEF)


@pytest.fixture
def engine():
    return get_engine(EngineSettings(assets_dir=Path("/nonexistent")))
