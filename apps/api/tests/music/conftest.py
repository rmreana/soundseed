"""Fixtures for music-engine tests. All media is synthesized in code; no network."""
from __future__ import annotations

import importlib.util
import shutil
import subprocess
from pathlib import Path

import numpy as np
import pytest
import soundfile as sf
from soundseed_contracts.engines import EngineSettings
from soundseed_contracts.models import CampaignBrief

REPO = Path(__file__).resolve().parents[4]
FFMPEG = shutil.which("ffmpeg")
SR = 22050


def make_settings(**kw) -> EngineSettings:
    base = {"assets_dir": REPO / "assets", "subprocess_timeout_s": 60}
    base.update(kw)
    return EngineSettings(**base)


def write_wav(path: Path, y: np.ndarray, sr: int = SR) -> Path:
    sf.write(str(path), y.astype(np.float32), sr, subtype="PCM_16", format="WAV")
    return path


def tone(seconds: float, freq: float = 440.0, sr: int = SR, amp: float = 0.4) -> np.ndarray:
    t = np.arange(int(seconds * sr)) / sr
    return amp * np.sin(2 * np.pi * freq * t)


def ffmpeg_encode(args: list[str], timeout: float = 60) -> None:
    """Test-only fixture encoding (our own fixed arguments)."""
    assert FFMPEG, "ffmpeg is required for these tests"
    subprocess.run([FFMPEG, "-hide_banner", "-v", "error", "-nostdin", "-y", *args],
                   check=True, timeout=timeout, capture_output=True)


def load_demo_module():
    spec = importlib.util.spec_from_file_location("make_demo_track", REPO / "scripts" / "make_demo_track.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def brief(**kw) -> CampaignBrief:
    return CampaignBrief(song_title="Demo", artist_name="Soundseed", **kw)


@pytest.fixture
def settings() -> EngineSettings:
    return make_settings()


@pytest.fixture(scope="session")
def demo_module():
    return load_demo_module()


@pytest.fixture(scope="session")
def demo_wav(tmp_path_factory, demo_module) -> Path:
    p = tmp_path_factory.mktemp("demo") / "demo-upload"
    demo_module.write_wav(p, demo_module.synthesize())
    return p


@pytest.fixture(scope="session")
def demo_canonical(tmp_path_factory, demo_wav):
    from app.services.music import get_engine

    d = tmp_path_factory.mktemp("canon")
    return get_engine(make_settings()).normalize(demo_wav, d)


@pytest.fixture(scope="session")
def demo_analysis(demo_canonical):
    import time

    from app.services.music import get_engine

    events: list[tuple[float, str]] = []
    t0 = time.perf_counter()
    lyrics = (REPO / "assets" / "demo" / "demo-lyrics.txt").read_text(encoding="utf-8")
    result = get_engine(make_settings()).analyze(
        demo_canonical.path, brief(lyrics=lyrics), lambda f, m: events.append((f, m))
    )
    return result, time.perf_counter() - t0, events
