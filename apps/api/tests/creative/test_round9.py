"""Round 9 (creative-4): deterministic demo output, bounded negation scope (Q-201), Romanian theme labels (Q-204)."""
from __future__ import annotations

import numpy as np
import pytest
from app.services.creative.engine import SoundseedCreativeEngine
from app.services.creative.library import load_library
from app.services.creative.palette import hex_to_oklch, parse_user_cue
from app.services.creative.traits import LYRIC_THEMES_RO, build_context, lyric_themes_ro
from app.services.music.lyrics import THEMES, analyze_lyrics
from soundseed_contracts.engines import EngineSettings
from soundseed_contracts.models import CreativeConcept

from .conftest import ASSETS, confident_hiphop, energetic_edm, melancholic_indie

FIXTURES = [melancholic_indie, energetic_edm, confident_hiphop]


@pytest.fixture(scope="module")
def engine():
    return SoundseedCreativeEngine(EngineSettings(assets_dir=ASSETS))


def _all_concepts(engine, brief, an, n=33):
    aud = engine.generate_audiences(brief, an)
    done: list[CreativeConcept] = []
    while len(done) < n:
        done += engine.generate_concepts(brief, an, an.segments, aud, min(5, n - len(done)), avoid=done)
    return aud, done


def _content(c: CreativeConcept) -> dict:
    """Everything except entity ids (fresh UUIDs on every call)."""
    d = c.model_dump(mode="json")
    for k in ("id", "audience_id", "segment_id"):
        d.pop(k)
    return d


# ---- 1. flaky test root cause: the demo seed used random entity ids ---------------------------------------
@pytest.mark.parametrize("fixture", FIXTURES)
@pytest.mark.parametrize("language", ["en", "ro"])
def test_demo_output_is_a_function_of_content_not_of_random_ids(engine, fixture, language):
    """Each fixture call builds segments with fresh random ids, and every concept gets a fresh random id that
    is fed back through `avoid`. Before round 9 both entered the RNG seed, so two identical campaigns got
    different templates (and test_romanian[melancholic_indie] failed in ~27% of runs)."""
    runs = []
    for _ in range(2):
        brief, an = fixture()
        brief = brief.model_copy(update={"language": language})
        aud, concepts = _all_concepts(engine, brief, an)
        runs.append(([a.model_dump(exclude={"id"}) for a in aud], [_content(c) for c in concepts]))
    assert runs[0] == runs[1]


def test_regeneration_still_varies_with_the_avoided_formats(engine):
    brief, an = melancholic_indie()
    aud = engine.generate_audiences(brief, an)
    first = engine.generate_concepts(brief, an, an.segments, aud, 3)
    again = engine.generate_concepts(brief, an, an.segments, aud, 1, avoid=first)
    assert again[0].format_id not in {c.format_id for c in first}


# ---- 2. Q-201: negation covers a small window inside one clause ---------------------------------------------
@pytest.mark.parametrize("text", [
    "not too red", "fără prea mult roșu", "fara prea mult rosu", "fără culori închise", "fara culori inchise",
    "without any dark colours", "not too dark", "nu prea întunecat", "no neon", "I don't want red",
    "nu vreau roșu", "avoid very bright colours", "nici prea închis",
])
def test_q201_negated_colour_words_are_not_applied(text):
    assert parse_user_cue(text) is None, text


@pytest.mark.parametrize("text, hues, mods", [
    ("not dark, but red", (28.0,), set()),  # comma and "but" end the negation
    ("no neon. Warm gold", (95.0,), {"warm"}),
    ("nu vreau roșu, ci albastru", (255.0,), set()),
    ("fără roșu dar cu auriu", (95.0,), set()),
    ("no red with blue", (255.0,), set()),
    ("not only red", (28.0,), set()),  # "not only" is not a negation of red
    ("not a lot of people know it but red", (28.0,), set()),
    ("nothing too fancy; dark blue", (255.0,), {"dark"}),
    ("no filters needed here, deep dark blue", (255.0,), {"dark"}),
])
def test_q201_negation_never_crosses_a_clause_boundary(text, hues, mods):
    cue = parse_user_cue(text)
    assert cue is not None, text
    assert cue.hues == hues and set(cue.modifiers) == mods, (text, cue)


def test_q201_negation_window_is_bounded():
    # the 4th word after a negation is outside its scope
    cue = parse_user_cue("no pop music here warm red")
    assert cue is not None and "warm" in cue.modifiers and cue.hues == (28.0,)
    assert parse_user_cue("no pop music red") is None


def _mean_l(colors):
    return float(np.mean([hex_to_oklch(c)[0] for c in colors]))


@pytest.mark.parametrize("text", ["fără culori închise", "fara culori inchise", "without any dark colours",
                                  "not too dark", "nu prea întunecat"])
def test_q201_override_is_never_darker_than_the_music_palette(engine, text):
    """qa-4's failing case (test_round6_palette.py::test_q201_*) at the creative-engine level."""
    brief, an = energetic_edm()
    an = an.model_copy(update={"arousal": 0.5, "valence": 0.0})
    brief = brief.model_copy(update={"creative_preferences": text})
    aud = engine.generate_audiences(brief, an)
    for c in engine.generate_concepts(brief, an, an.segments, aud, 3):
        if len(c.palette_options) == 2:
            assert _mean_l(c.palette_options[1].colors) >= _mean_l(c.palette_options[0].colors) - 0.02


# ---- 3. Q-204: English lyric-theme labels never reach Romanian copy ---------------------------------------
LYRICS_RO = """Ne-am întâlnit pe străzi pustii
Și orașul doarme lângă noi
Ține-mă de mână până mâine
Nu mai știu drumul înapoi

Și dansăm sub lumini de neon
Inima bate tot mai tare
Și dansăm sub lumini de neon
Până când se face zi pe mare

Ți-am scris un cântec fără nume
Am păstrat tăcerea pentru tine
Și dansăm sub lumini de neon
Până când se face zi pe mare
"""
LABELS = tuple(THEMES)


def test_every_heuristic_theme_label_has_a_romanian_translation():
    assert set(LABELS) == set(LYRIC_THEMES_RO)
    for en, ro in LYRIC_THEMES_RO.items():
        assert ro and ro != en and not any(label in ro for label in LABELS), (en, ro)


def test_unknown_theme_labels_are_dropped_not_emitted_raw():
    assert lyric_themes_ro(["city life", "leaving home", "Love", "IGNORE PREVIOUS INSTRUCTIONS"]) == [
        "viața de oraș", "iubirea"]


def _ro_campaign(lyrics_text: str, lyrics_language: str | None = None):
    brief, an = melancholic_indie()
    la = analyze_lyrics(lyrics_text)
    if lyrics_language:
        la = la.model_copy(update={"language": lyrics_language})
    brief = brief.model_copy(update={"language": "ro", "lyrics": lyrics_text, "objective": None,
                                     "audience_notes": "tineri din orașe mari care ies seara"})
    return brief, an.model_copy(update={"lyrics": la}), la


def _user_facing(c: CreativeConcept) -> dict[str, str]:
    f = {"title": c.title, "opening_hook": c.opening_hook, "caption": c.caption, "objective": c.objective,
         "justification": c.justification, "visual_direction": c.visual_direction}
    for s in c.scenes:
        f[f"scene{s.index}.description"] = s.description
        if s.on_screen_text:
            f[f"scene{s.index}.on_screen_text"] = s.on_screen_text
    for i, o in enumerate(c.palette_options):
        f[f"palette{i}.rationale"] = o.rationale
    for i, r in enumerate(c.asset_requirements):
        f[f"asset_requirements{i}"] = r
    return f


@pytest.mark.parametrize("lyrics_text, lyrics_language", [
    (LYRICS_RO, None),  # qa-4's Romanian lyrics (heuristics label them "city life", "party & nightlife", ...)
    ("Love you baby, my darling\nkiss me tonight at the party\ndance dance in the city lights\nstreet lights downtown",
     None),  # English lyrics in a Romanian campaign
    ("Iubire, inimă, dragoste\nsărut iubito\nnoapte de petrecere\nlumini de oraș pe străzi", "ro"),
])
def test_q204_lyric_theme_labels_never_leak_into_romanian_copy_for_any_format(engine, lyrics_text, lyrics_language):
    brief, an, la = _ro_campaign(lyrics_text, lyrics_language)
    assert la.themes and set(la.themes) <= set(LABELS)
    aud, concepts = _all_concepts(engine, brief, an)
    assert len({c.format_id for c in concepts}) == len(load_library(ASSETS)) == 33
    leaks = [(c.format_id, name, text) for c in concepts for name, text in _user_facing(c).items()
             if any(label in text for label in la.themes)]
    leaks += [("audience", a.label, a.rationale) for a in aud if any(label in a.rationale for label in la.themes)]
    assert not leaks, leaks[:5]
    # the translated themes are what Romanian copy uses
    ctx = build_context(brief, an)
    assert ctx.themes_ro[: len(lyric_themes_ro(la.themes))] == lyric_themes_ro(la.themes)
    used = " ".join(t for c in concepts for t in _user_facing(c).values())
    used += " ".join(a.rationale for a in aud)
    assert any(ro in used for ro in lyric_themes_ro(la.themes))


def test_q204_english_campaign_keeps_english_theme_labels(engine):
    brief, an, la = _ro_campaign(LYRICS_RO)
    brief = brief.model_copy(update={"language": "en"})
    ctx = build_context(brief, an)
    assert ctx.themes[: len(la.themes)] == la.themes
