"""Demo on-screen copy coverage and a/an grammar."""
import re

import pytest
from app.services.creative.demo import scene_text_index
from app.services.creative.library import load_library, scene_text_alternatives
from app.services.creative.text import article_for, fix_articles, render, with_article
from soundseed_contracts.engines import EngineError

from .conftest import FIXTURES

BANNED = re.compile(r"\b(viral|million|guaranteed|trending|#1|chart|streams|fans (say|love)|everyone is)\b", re.IGNORECASE)
ARTICLE = re.compile(r"\b([Aa]n?) ([\w'-]+)")


def all_concepts(engine, fixture):
    brief, analysis = FIXTURES[fixture]()
    auds = engine.generate_audiences(brief, analysis)
    out = []
    while True:
        try:
            out += engine.generate_concepts(brief, analysis, analysis.segments, auds, 3, avoid=out)
        except EngineError:
            return brief, auds, out


@pytest.mark.parametrize("fixture", sorted(FIXTURES))
def test_most_demo_scenes_carry_on_screen_text(engine, fixture):
    _brief, _auds, concepts = all_concepts(engine, fixture)
    assert len(concepts) == len(engine.list_formats())  # every format exercised
    scenes = [s for c in concepts for s in c.scenes]
    with_text = [s for s in scenes if s.on_screen_text]
    assert len(with_text) / len(scenes) >= 0.7
    for c in concepts:
        texts = [s.on_screen_text for s in c.scenes if s.on_screen_text]
        assert len(texts) / len(c.scenes) >= 0.6, c.format_id
        assert len({t.casefold() for t in texts}) == len(texts), c.format_id  # no repeated captions
        assert all(len(t) <= 90 for t in texts)
        assert c.scenes[0].on_screen_text == c.opening_hook


@pytest.mark.parametrize("fixture", sorted(FIXTURES))
def test_demo_copy_references_the_song_and_makes_no_claims(engine, fixture):
    brief, _auds, concepts = all_concepts(engine, fixture)
    for c in concepts:
        texts = [s.on_screen_text for s in c.scenes if s.on_screen_text]
        assert brief.song_title in texts[-1]  # closing card names the song
        assert not BANNED.search(" ".join(texts)), c.format_id
    middles = {s.on_screen_text for c in concepts for s in c.scenes[1:-1] if s.on_screen_text}
    assert len(middles) >= 60  # varied per format, not one stock line


def test_lyric_alternative_falls_back_without_lyrics(engine):
    _brief, _auds, concepts = all_concepts(engine, "energetic_edm")  # no lyrics in this fixture
    night = next(c for c in concepts if c.format_id == "night-drive")
    assert any("Thinking about" in (s.on_screen_text or "") for s in night.scenes)
    _brief, _auds, concepts = all_concepts(engine, "melancholic_indie")
    night = next(c for c in concepts if c.format_id == "night-drive")
    assert any(s.on_screen_text == "I left the porch light on for you" for s in night.scenes)


def test_scene_text_index_spreads_middle_beats():
    assert [scene_text_index(k, 5, 5) for k in range(5)] == [None, 1, 2, 3, 4]
    assert [scene_text_index(k, 3, 5) for k in range(3)] == [None, 1, 4]
    assert [scene_text_index(k, 4, 6) for k in range(4)] == [None, 1, 3, 5]
    assert [scene_text_index(k, 4, 0) for k in range(4)] == [None] * 4


def test_library_scene_texts_cover_most_of_each_structure(settings):
    for fid, entry in load_library(settings.assets_dir).items():
        texts = entry.demo.scene_texts
        assert len(texts) == len(entry.format.scene_structure), fid
        filled = [t for t in texts[1:] if scene_text_alternatives(t)]
        assert len(filled) >= len(texts) - 1, fid


@pytest.mark.parametrize("word, art", [
    ("energetic", "an"), ("euphoric", "a"), ("uplifting", "an"), ("unique", "a"), ("upbeat", "an"),
    ("hour", "an"), ("honest", "an"), ("house", "a"), ("one-off", "a"), ("emotional storytelling", "an"),
    ("aesthetic b-roll", "an"), ("mid-tempo", "a"), ("8-bit", "an"), ("11pm", "an"), ("2am", "a"), ("", "a"),
    ("Outfit transitions", "an"), ("European", "a"), ("indie", "an"), ("'energetic'", "an"),
])
def test_article_for(word, art):
    assert article_for(word) == art


def test_with_article_and_fix_articles():
    assert with_article("energetic and euphoric") == "an energetic and euphoric"
    assert with_article("energetic", capitalize=True) == "An energetic"
    assert fix_articles("a energetic track with an calm feel. A uplifting hook") == (
        "an energetic track with a calm feel. An uplifting hook")


def test_render_adjusts_article_before_placeholder_only():
    vals = {"mood": "energetic", "phrase": "a apple a day"}
    assert render("with a {mood} grade", vals) == "with an energetic grade"
    assert render("A {mood} night", vals) == "An energetic night"
    assert render("an {mood}", {"mood": "dark"}) == "a dark"
    assert render("a {mood}", {"mood": ""}) == "a"
    # untrusted values (lyrics) are inserted verbatim, never rewritten
    assert render("{phrase}", vals) == "a apple a day"


@pytest.mark.parametrize("fixture", sorted(FIXTURES))
def test_generated_text_has_no_article_errors(engine, fixture):
    brief, auds, concepts = all_concepts(engine, fixture)
    composed = [a.rationale for a in auds]
    for c in concepts:
        composed += [c.objective, c.visual_direction, c.justification, *(s.on_screen_text or "" for s in c.scenes)]
    blob = "\n".join(composed)
    for user_text in (brief.song_title, brief.artist_name):
        blob = blob.replace(user_text, "")
    wrong = [m.group(0) for m in ARTICLE.finditer(blob) if article_for(m.group(2)) != m.group(1).lower()]
    assert wrong == []
