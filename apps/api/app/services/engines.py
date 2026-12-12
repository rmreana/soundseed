"""Engine loader: imports `app.services.<name>.get_engine` lazily.

music, creative and video are required (missing = startup error). evaluation is optional: when its
package is absent, videos are stored with `evaluation=None` and capabilities report it as disabled.
"""
from __future__ import annotations

import importlib
from dataclasses import dataclass

from soundseed_contracts.engines import (
    CreativeEngine,
    EngineSettings,
    EvaluationEngine,
    MusicEngine,
    VideoEngine,
)

from app.config import StartupError


@dataclass
class Engines:
    music: MusicEngine
    creative: CreativeEngine
    video: VideoEngine
    evaluation: EvaluationEngine | None = None


def _load(name: str, settings: EngineSettings, required: bool):
    module_name = f"app.services.{name}"
    try:
        module = importlib.import_module(module_name)
    except ModuleNotFoundError as exc:
        # Only "the engine package itself is missing" is tolerated; a broken import inside an
        # installed engine is always a startup error.
        if exc.name == module_name and not required:
            return None
        if exc.name == module_name:
            raise StartupError(f"required engine package '{module_name}' is not installed") from None
        raise
    factory = getattr(module, "get_engine", None)
    if not callable(factory):
        raise StartupError(f"engine package '{module_name}' has no get_engine()")
    return factory(settings)


def load_engines(settings: EngineSettings) -> Engines:
    engines = Engines(
        music=_load("music", settings, True),
        creative=_load("creative", settings, True),
        video=_load("video", settings, True),
        evaluation=_load("evaluation", settings, False),
    )
    checks = [(engines.music, MusicEngine), (engines.creative, CreativeEngine), (engines.video, VideoEngine)]
    if engines.evaluation is not None:
        checks.append((engines.evaluation, EvaluationEngine))
    for engine, proto in checks:
        if not isinstance(engine, proto):
            raise StartupError(f"engine {type(engine).__name__} does not implement {proto.__name__}")
    return engines
