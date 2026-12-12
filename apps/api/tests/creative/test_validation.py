import pytest
from soundseed_contracts.engines import EngineError
from soundseed_contracts.models import SegmentCandidate, StoryboardScene, new_id

from .conftest import melancholic_indie


@pytest.fixture
def setup(engine):
    brief, analysis = melancholic_indie()
    auds = engine.generate_audiences(brief, analysis)
    concept = engine.generate_concepts(brief, analysis, analysis.segments, auds, 1)[0]
    return concept, analysis.segments, auds


def _expect_invalid(engine, concept, segs, auds, **kw):
    with pytest.raises(EngineError) as exc:
        engine.validate_concept(concept, segs, auds, **kw)
    assert exc.value.code == "invalid_concept"
    assert "/" not in exc.value.message
    return exc.value


def test_valid_concept_passes(engine, setup):
    concept, segs, auds = setup
    assert engine.validate_concept(concept, segs, auds).id == concept.id


def test_unknown_references_rejected(engine, setup):
    concept, segs, auds = setup
    _expect_invalid(engine, concept.model_copy(update={"format_id": "not-a-format"}), segs, auds)
    _expect_invalid(engine, concept.model_copy(update={"audience_id": new_id()}), segs, auds)
    _expect_invalid(engine, concept.model_copy(update={"segment_id": new_id()}), segs, auds)


def test_storyboard_must_fit_segment(engine, setup):
    concept, _segs, auds = setup
    short = SegmentCandidate(id=concept.segment_id, start_s=0, end_s=5.0, segment_type="CUSTOM", score=50,
                             explanation="user excerpt")
    if concept.total_duration_s > 5.05:
        _expect_invalid(engine, concept, [short], auds)


def test_asset_ids_only_from_caller(engine, setup):
    concept, segs, auds = setup
    asset = new_id()
    scenes = [s.model_copy(update={"asset_id": asset}) if s.index == 1 else s for s in concept.scenes]
    pinned = concept.model_copy(update={"scenes": scenes})
    _expect_invalid(engine, pinned, segs, auds)  # no asset list supplied
    _expect_invalid(engine, pinned, segs, auds, asset_ids=[new_id()])
    assert engine.validate_concept(pinned, segs, auds, asset_ids=[asset]).scenes[1].asset_id == asset


def test_constructed_invalid_model_rejected(engine, setup):
    concept, segs, auds = setup
    bad_scene = StoryboardScene.model_construct(index=0, start_s=0, end_s=0.1, description="x", visual_prompt="y",
                                                on_screen_text=None, motion="static", transition_in="cut",
                                                asset_id=None)
    broken = concept.model_copy(update={"scenes": [bad_scene] + concept.scenes[1:]})
    _expect_invalid(engine, broken, segs, auds)
