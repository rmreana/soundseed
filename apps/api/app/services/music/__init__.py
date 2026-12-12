"""Music intelligence engine (on-device: ffmpeg/ffprobe + librosa).

Public entry point: ``get_engine(settings) -> MusicEngine``.
"""
from __future__ import annotations

from soundseed_contracts.engines import EngineSettings, MusicEngine

from .engine import LocalMusicEngine

__all__ = ["LocalMusicEngine", "get_engine"]


def get_engine(settings: EngineSettings) -> MusicEngine:
    return LocalMusicEngine(settings)
