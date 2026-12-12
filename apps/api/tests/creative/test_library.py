import json
import shutil

import pytest
from app.services.creative.library import FormatLibraryError, load_library
from soundseed_contracts.engines import EngineSettings

from .conftest import ASSETS

SPEC_EXAMPLES = {
    "relatable-pov", "relationship-meme", "emotional-storytelling", "cinematic-montage", "photo-slideshow",
    "text-message-narrative", "festival-recap", "lifestyle-day-in-life", "gym-motivation",
    "friendship-nostalgia", "travel-memories", "beat-synced-transitions", "lyric-visualization",
    "dramatic-reveal", "mini-narrative", "aesthetic-broll", "situational-comedy",
}


def test_library_loads_about_thirty_formats_with_honest_provenance():
    lib = load_library(ASSETS)
    assert 28 <= len(lib) <= 40
    assert SPEC_EXAMPLES <= set(lib)
    for entry in lib.values():
        prov = entry.format.provenance.lower()
        assert "soundseed team" in prov and "not a verified live trend" in prov


@pytest.fixture
def tmp_assets(tmp_path):
    shutil.copytree(ASSETS / "content-templates", tmp_path / "content-templates")
    return tmp_path


def _mutate(tmp_assets, fid, fn):
    p = tmp_assets / "content-templates" / f"{fid}.json"
    data = json.loads(p.read_text())
    fn(data)
    p.write_text(json.dumps(data))


def test_adding_a_file_adds_a_format(tmp_assets):
    src = json.loads((tmp_assets / "content-templates" / "relatable-pov.json").read_text())
    src["format"]["id"] = "custom-format"
    (tmp_assets / "content-templates" / "custom-format.json").write_text(json.dumps(src))
    assert "custom-format" in load_library(tmp_assets)


@pytest.mark.parametrize("mutation, needle", [
    (lambda d: d["format"].pop("provenance"), "schema validation failed"),
    (lambda d: d["format"].__setitem__("provenance", "Trending now on TikTok!"), "provenance"),
    (lambda d: d["format"].__setitem__("unexpected", 1), "schema validation failed"),
    (lambda d: d["demo"]["hooks"].__setitem__(0, "Hello {secret_path}"), "unknown placeholder"),
    (lambda d: d["format"].__setitem__("suggested_duration_s", [3, 4]), "suggested_duration_s"),
    (lambda d: d["format"].__setitem__("id", "other-id"), "must match format id"),
])
def test_bad_template_is_a_clear_startup_error(tmp_assets, mutation, needle):
    _mutate(tmp_assets, "relatable-pov", mutation)
    with pytest.raises(FormatLibraryError) as exc:
        load_library(tmp_assets)
    assert "relatable-pov.json" in str(exc.value)
    assert needle in str(exc.value)


def test_invalid_json_and_missing_dir(tmp_assets, tmp_path):
    (tmp_assets / "content-templates" / "broken.json").write_text("{not json")
    with pytest.raises(FormatLibraryError, match="broken.json: invalid JSON"):
        load_library(tmp_assets)
    with pytest.raises(FormatLibraryError, match="not found"):
        load_library(tmp_path / "nowhere")


def test_engine_construction_fails_on_bad_library(tmp_assets):
    from app.services.creative import get_engine

    _mutate(tmp_assets, "relatable-pov", lambda d: d["format"].__setitem__("scene_structure", []))
    with pytest.raises(FormatLibraryError):
        get_engine(EngineSettings(assets_dir=tmp_assets))
