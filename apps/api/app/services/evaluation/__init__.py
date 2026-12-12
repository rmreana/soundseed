"""Evaluation engine: local, deterministic heuristic scoring of concepts and rendered videos.

Factory: `get_engine(settings) -> EvaluationEngine`. No LLM, no network, no file access.
"""
from __future__ import annotations

from soundseed_contracts.engines import EngineSettings

from .engine import HeuristicEvaluationEngine


def get_engine(settings: EngineSettings) -> HeuristicEvaluationEngine:
    return HeuristicEvaluationEngine()


__all__ = ["HeuristicEvaluationEngine", "get_engine"]
