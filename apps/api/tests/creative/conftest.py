"""Fixtures for creative-engine tests: hand-built analyses (no audio), fake SpendGuard, mocked HTTP."""
from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

import httpx
import pytest
from app.providers.net.safe_http import OutboundRequest, RawResponse
from soundseed_contracts.engines import EngineError, EngineSettings
from soundseed_contracts.models import (
    CampaignBrief,
    LyricsAnalysis,
    MusicAnalysisResult,
    ProviderUsageRecord,
    SegmentCandidate,
    TrackInfo,
)

REPO_ROOT = Path(__file__).resolve().parents[4]
ASSETS = REPO_ROOT / "assets"
# Not a real credential: long enough to pass the placeholder filter, never sent anywhere (fake egress transport).
FIXTURE_KEY = "unit-fixture-credential-0123456789abcdef"


def _segments(specs):
    return [SegmentCandidate(start_s=a, end_s=b, segment_type=t, score=sc, explanation=e) for a, b, t, sc, e in specs]


def _analysis(*, bpm, moods, energy, segments, lyrics=None, duration=200.0):
    beat = 60.0 / bpm
    beats = [round(i * beat, 3) for i in range(int(duration / beat))]
    return MusicAnalysisResult(
        analysis_version="fixture-1",
        track=TrackInfo(duration_s=duration, sample_rate=44100, channels=2, codec="pcm_s16le", container="wav"),
        bpm=bpm, bpm_confidence=0.9, beats=beats, onsets=[], energy_hop_s=0.5, energy=[0.5] * 50,
        waveform_peaks=[0.5] * 50, sections=[], chorus_candidates=[], transitions=[], moods=moods,
        energy_level=energy, lyrics=lyrics, segments=segments,
    )


def melancholic_indie():
    segs = _segments([
        (52.0, 72.0, "CHORUS", 84, "Repeated, highest-energy vocal section."),
        (14.0, 26.0, "VERSE", 61, "Intimate first verse with clear vocals."),
        (120.0, 138.0, "BRIDGE", 58, "Stripped-back bridge before the last chorus."),
    ])
    lyrics = LyricsAnalysis(language="en", themes=["leaving home", "waiting"], emotional_tone=["longing"],
                            memorable_phrases=["I left the porch light on for you"],
                            narrative_opportunities=["someone waiting for a person who left"],
                            source="manual", method="heuristic")
    brief = CampaignBrief(song_title="Porch Light", artist_name="Nova Lane", genre="indie pop",
                          objective="Grow saves and playlist adds ahead of the EP.",
                          target_platforms=["TIKTOK", "INSTAGRAM_REELS"],
                          lyrics="I left the porch light on for you\nin case you find your way back")
    return brief, _analysis(bpm=84, moods=["melancholic", "dreamy"], energy="low", segments=segs, lyrics=lyrics)


def energetic_edm():
    segs = _segments([
        (60.0, 80.0, "DROP", 90, "Main drop right after the build."),
        (44.0, 60.0, "BUILD_UP", 70, "Rising build into the drop."),
        (100.0, 115.0, "HOOK", 74, "Vocal hook with a strong rhythmic chop."),
    ])
    brief = CampaignBrief(song_title="Strobe Season", artist_name="KAIRO", genre="house",
                          target_platforms=["TIKTOK", "YOUTUBE_SHORTS", "INSTAGRAM_REELS"],
                          audience_notes="festival and club crowd")
    return brief, _analysis(bpm=126, moods=["energetic", "euphoric"], energy="high", segments=segs)


def confident_hiphop():
    segs = _segments([
        (30.0, 55.0, "HOOK", 88, "Hook with the title line."),
        (90.0, 98.0, "VERSE", 55, "Punchy verse bars."),
    ])
    brief = CampaignBrief(song_title="Gold Teeth Grin", artist_name="Marlo Vance", genre="hip hop",
                          target_platforms=["INSTAGRAM_REELS"],
                          creative_preferences="glow up and outfit content")
    return brief, _analysis(bpm=94, moods=["confident", "dark"], energy="medium", segments=segs)


FIXTURES = {"melancholic_indie": melancholic_indie, "energetic_edm": energetic_edm, "confident_hiphop": confident_hiphop}


@pytest.fixture(params=sorted(FIXTURES))
def song(request):
    return FIXTURES[request.param]()


@pytest.fixture
def settings():
    return EngineSettings(assets_dir=ASSETS)


@pytest.fixture
def live_settings():
    return EngineSettings(assets_dir=ASSETS, demo_mode=False, llm_provider="anthropic",
                          anthropic_api_key=FIXTURE_KEY, http_timeout_s=5.0, http_max_retries=2)


@pytest.fixture
def engine(settings):
    from app.services.creative import get_engine

    return get_engine(settings)


class FakeSpend:
    def __init__(self, allow: bool = True, code: str = "spend_limit"):
        self.allow = allow
        self.code = code
        self.authorizations: list[dict] = []
        self.records: list[ProviderUsageRecord] = []

    def authorize(self, *, capability, provider, estimated_cost_usd, paid=True):
        self.authorizations.append({"capability": capability, "provider": provider,
                                        "estimated_cost_usd": estimated_cost_usd, "paid": paid})
        if not self.allow:
            raise EngineError(self.code, "Not allowed.")

    def record(self, usage):
        self.records.append(usage)


PUBLIC_IP = "160.79.104.10"  # documentation-free public address; nothing ever connects to it


def public_resolver(host, port):
    return [PUBLIC_IP]


@dataclass
class Captured:
    """What the egress transport was asked to send (normalized for assertions)."""

    method: str
    url: httpx.URL
    ip: str
    headers: dict[str, str]
    content: bytes


class Recorder:
    """Fake `EgressClient` transport: records each HTTP attempt and returns the handler's response.

    Handlers get a `Captured` request and return an `httpx.Response` (converted) or a `RawResponse`;
    they may raise `httpcore` exceptions to simulate timeouts / network failures.
    """

    def __init__(self, handler):
        self.handler = handler
        self.requests: list[Captured] = []

    def __call__(self, req: OutboundRequest) -> RawResponse:
        cap = Captured(req.method, httpx.URL(req.url), req.ip, {k.lower(): v for k, v in req.headers.items()},
                       req.body or b"")
        self.requests.append(cap)
        resp = self.handler(cap)
        if isinstance(resp, RawResponse):
            return resp
        return RawResponse(resp.status_code, {k.lower(): v for k, v in resp.headers.items()}, iter([resp.content]))

    @property
    def transport(self):
        return self

    def bodies(self):
        return [json.loads(r.content) for r in self.requests]
