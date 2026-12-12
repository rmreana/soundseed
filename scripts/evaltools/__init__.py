"""Soundseed excerpt-selection evaluation harness (round 6, step A).

Modules: ``schema`` (one annotation schema for every ground-truth source), ``metrics`` (pure functions,
no audio), ``acoustic`` (engine-independent similarity of a selection), ``synth`` (synthetic tracks with
exact section maps), ``runner`` (runs the real music engine, aggregates, renders Markdown, compares runs).
CLI: ``scripts/eval_excerpts.py``. Documentation: ``docs/research/EVALUATION.md``.
"""
