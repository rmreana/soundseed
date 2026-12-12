"""SEGMENT_DIVERSITY_WEIGHT / SEGMENT_MIN_RELEVANCE_RATIO → Settings → EngineSettings (contracts v1.6.0)."""
from __future__ import annotations

import pytest
from app.config import Settings, build_engine_settings
from pydantic import ValidationError
from soundseed_contracts.engines import EngineSettings

from .conftest import make_settings


def test_defaults_match_contract(tmp_path):
    es = build_engine_settings(make_settings(tmp_path))
    assert es.segment_diversity_weight == 0.35
    assert es.segment_min_relevance_ratio == 0.6


def test_read_from_environment(tmp_path, monkeypatch):
    monkeypatch.setenv("SEGMENT_DIVERSITY_WEIGHT", "0.5")
    monkeypatch.setenv("SEGMENT_MIN_RELEVANCE_RATIO", "0.75")
    monkeypatch.setenv("ALLOWED_ORIGINS", "http://127.0.0.1:3000")
    s = Settings(_env_file=None)
    es = build_engine_settings(s)
    assert es.segment_diversity_weight == 0.5
    assert es.segment_min_relevance_ratio == 0.75


@pytest.mark.parametrize("value", [0.0, 1.0])
def test_bounds_inclusive(tmp_path, value):
    es = build_engine_settings(make_settings(tmp_path, segment_diversity_weight=value, segment_min_relevance_ratio=value))
    assert es.segment_diversity_weight == value and es.segment_min_relevance_ratio == value


@pytest.mark.parametrize("field", ["segment_diversity_weight", "segment_min_relevance_ratio"])
@pytest.mark.parametrize("value", [-0.01, 1.01, 5, "nan", "inf", "abc"])
def test_invalid_values_rejected(tmp_path, field, value):
    with pytest.raises(ValidationError):
        make_settings(tmp_path, **{field: value})


@pytest.mark.parametrize("env", ["SEGMENT_DIVERSITY_WEIGHT", "SEGMENT_MIN_RELEVANCE_RATIO"])
def test_invalid_env_rejected(monkeypatch, env):
    monkeypatch.setenv(env, "1.5")
    with pytest.raises(ValidationError):
        Settings(_env_file=None)


@pytest.mark.parametrize("value", [-0.1, 1.1])
def test_contract_rejects_invalid_weight(tmp_path, value):
    with pytest.raises(ValidationError):
        EngineSettings(assets_dir=tmp_path, segment_diversity_weight=value)
    with pytest.raises(ValidationError):
        EngineSettings(assets_dir=tmp_path, segment_min_relevance_ratio=value)
