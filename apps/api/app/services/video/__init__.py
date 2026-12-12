"""Video engine: storyboard -> 9:16 MP4 (see ``renderer.py``).

Entry point: ``get_engine(settings) -> VideoEngine``.
"""
from __future__ import annotations

from soundseed_contracts.engines import EngineSettings, VideoEngine

from .engine import LocalVideoEngine


def get_engine(settings: EngineSettings) -> VideoEngine:
    return LocalVideoEngine(settings)


__all__ = ["LocalVideoEngine", "get_engine"]
