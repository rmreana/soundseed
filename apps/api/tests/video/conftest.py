"""Fixtures for video-engine tests."""
from __future__ import annotations

from pathlib import Path

import pytest
from app.services.video import get_engine
from soundseed_contracts.engines import EngineSettings
from videotest_helpers import make_time_coded_wav


@pytest.fixture
def settings(tmp_path: Path) -> EngineSettings:
    return EngineSettings(assets_dir=tmp_path / "assets", subprocess_timeout_s=120)


@pytest.fixture
def engine(settings):
    return get_engine(settings)


@pytest.fixture
def song(tmp_path: Path) -> Path:
    return make_time_coded_wav(tmp_path / "song.wav")
