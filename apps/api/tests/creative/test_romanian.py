"""Romanian demo copy (round 6): every one of the 33 formats renders Romanian concepts that validate."""
from __future__ import annotations

import json
import re

import pytest
from app.services.creative.engine import DEMO_LANGUAGE_NOTE, SoundseedCreativeEngine
from app.services.creative.library import load_library
from soundseed_contracts.engines import EngineSettings
from soundseed_contracts.models import AudienceHypothesis, CreativeConcept

from .conftest import ASSETS, confident_hiphop, energetic_edm, melancholic_indie

CEDILLA = re.compile("[şţŞŢ]")
RO_LETTERS = re.compile("[ăâîșțĂÂÎȘȚ]")


@pytest.fixture(scope="module")
def engine():
    return SoundseedCreativeEngine(EngineSettings(assets_dir=ASSETS))


def test_every_format_has_a_romanian_block():
    lib = load_library(ASSETS)
    assert len(lib) == 33
    for fid, entry in lib.items():
        assert entry.ro is not None, fid
        raw = (ASSETS / "content-templates" / f"{fid}.json").read_text(encoding="utf-8")
        assert not CEDILLA.search(raw), f"{fid}: use comma-below ș/ț, not cedilla"
        blob = json.dumps(entry.ro.model_dump(), ensure_ascii=False)
        assert RO_LETTERS.search(blob), f"{fid}: Romanian copy without diacritics"


def _all_concepts(engine, brief, an):
    aud = engine.generate_audiences(brief, an)
    done: list[CreativeConcept] = []
    while len(done) < 33:
        done += engine.generate_concepts(brief, an, an.segments, aud, min(5, 33 - len(done)), avoid=done)
    return aud, done


def _without_user_text(text: str, brief, an) -> str:
    user = [brief.song_title, brief.artist_name, *(an.lyrics.memorable_phrases if an.lyrics else []),
            *(ln.strip() for ln in (brief.lyrics or "").splitlines() if ln.strip())]
    for s in sorted(user, key=len, reverse=True):
        text = text.replace(s, " ")
    return text


@pytest.mark.parametrize("fixture", [melancholic_indie, energetic_edm, confident_hiphop])
def test_romanian_output_for_all_33_formats_validates(engine, fixture):
    brief, an = fixture()
    brief = brief.model_copy(update={"language": "ro", "objective": None})
    aud, concepts = _all_concepts(engine, brief, an)
    assert len({c.format_id for c in concepts}) == 33
    lib = load_library(ASSETS)
    for a in aud:
        AudienceHypothesis.model_validate(a.model_dump())
        assert "ipoteză" in a.rationale and RO_LETTERS.search(a.label + a.rationale)
    for c in concepts:
        CreativeConcept.model_validate(c.model_dump())
        ro = lib[c.format_id].ro
        assert c.justification.startswith(ro.name)
        assert "nu o predicție" in c.justification
        assert c.objective.startswith("Prezintă piesa")
        assert c.visual_direction.endswith(ro.editing_style) or "Montaj:" in c.visual_direction
        assert c.palette_options and c.palette_options[0].rationale.startswith("Culori alese")
        copy = " ".join([c.title, c.opening_hook, c.caption, c.justification] +
                        [s.on_screen_text or "" for s in c.scenes] + [s.description for s in c.scenes])
        assert "{" not in copy and "}" not in copy
        # no English template words; the user's own lyric lines, title and artist may be quoted verbatim
        # (melancholic_indie is an English song: its "lyric-visualization" hook is the lyric line itself)
        assert not re.search(r"\b(the|with|and your)\b", _without_user_text(c.opening_hook + " " + c.caption,
                                                                            brief, an)), c.format_id
        # visual prompts stay English for stock search
        assert all(not RO_LETTERS.search(s.visual_prompt) for s in c.scenes)


def test_romanian_mood_words_are_inserted_as_nouns(engine):
    brief, an = melancholic_indie()
    brief = brief.model_copy(update={"language": "ro"})
    _aud, concepts = _all_concepts(engine, brief, an)
    text = " ".join(c.visual_direction + " " + c.justification for c in concepts)
    assert "melancolie" in text or "visare" in text
    assert "melancholic" not in text and "dreamy" not in text


def test_other_languages_keep_english_with_a_truthful_note(engine):
    brief, an = energetic_edm()
    brief = brief.model_copy(update={"language": "de"})
    aud = engine.generate_audiences(brief, an)
    c = engine.generate_concepts(brief, an, an.segments, aud, 1)[0]
    assert "This is a heuristic creative rationale" in c.justification
    cap = engine.capabilities()[0]
    assert cap.reason == DEMO_LANGUAGE_NOTE and "English and Romanian" in cap.reason


def test_llm_prompt_asks_for_the_brief_language():
    from app.services.creative.llm import SYSTEM_PROMPT, output_schema

    assert "song.language" in SYSTEM_PROMPT and "Romanian" in SYSTEM_PROMPT
    assert "Do not choose colours" in SYSTEM_PROMPT
    schema = output_schema(["a"], ["A1"], ["S1"], ["TIKTOK"])
    concept = schema["properties"]["concepts"]["items"]
    assert "palette" not in concept["properties"] and "palette" not in concept["required"]
