"""Creative intelligence engine (formats, audiences, concepts, storyboards).

Entry point: ``get_engine(settings) -> CreativeEngine``. Importing is lazy so that
`app.services.audience` can reuse helpers from this package without an import cycle.
"""
from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:  # pragma: no cover
    from soundseed_contracts.engines import EngineSettings

    from .engine import SoundseedCreativeEngine


def get_engine(settings: EngineSettings) -> SoundseedCreativeEngine:
    """Build the creative engine. Raises `FormatLibraryError` if the format library is missing or invalid."""
    from .engine import SoundseedCreativeEngine

    return SoundseedCreativeEngine(settings)


__all__ = ["get_engine"]
