"""Evidence-based palettes (round 6): monotonicity, gamut, harmony, music/user options, Romanian colour words."""
from __future__ import annotations

from itertools import product

import numpy as np
import pytest
from app.services.creative import palette as P
from app.services.creative.engine import SoundseedCreativeEngine
from app.services.creative.palette import (
    Affect,
    affect_from_analysis,
    apply_palette_update,
    hex_to_oklch,
    hue_distance,
    music_palette,
    palette_options,
    parse_user_cue,
    relative_luminance,
    user_palette,
)
from soundseed_contracts.engines import EngineSettings
from soundseed_contracts.models import CreativeConcept, PaletteOption

from .conftest import ASSETS, confident_hiphop, energetic_edm, melancholic_indie

SEEDS = range(12)
GRID = np.round(np.linspace(0.0, 1.0, 11), 3)
VGRID = np.round(np.linspace(-1.0, 1.0, 11), 3)
QUANT = 0.004  # 8-bit #RRGGBB quantisation can move OKLab L/C by ~0.002


def mean_c(colors):
    return float(np.mean([hex_to_oklch(c)[1] for c in colors]))


def mean_l(colors):
    return float(np.mean([hex_to_oklch(c)[0] for c in colors]))


@pytest.mark.parametrize("seed", SEEDS)
@pytest.mark.parametrize("valence", [-1.0, -0.5, 0.0, 0.5, 1.0])
def test_more_arousal_never_lowers_mean_chroma(seed, valence):
    prev_exact = prev_hex = -1.0
    for a in GRID:
        p = music_palette(float(a), valence, seed)
        exact = float(np.mean([c for _l, c, _h in p.oklch]))
        assert exact >= prev_exact - 1e-12, (a, exact, prev_exact)
        assert mean_c(p.colors) >= prev_hex - QUANT
        prev_exact, prev_hex = exact, mean_c(p.colors)


@pytest.mark.parametrize("seed", SEEDS)
@pytest.mark.parametrize("arousal", [0.0, 0.25, 0.5, 0.75, 1.0])
def test_higher_valence_never_lowers_mean_lightness(seed, arousal):
    prev_exact = prev_hex = -1.0
    for v in VGRID:
        p = music_palette(arousal, float(v), seed)
        exact = float(np.mean([L for L, _c, _h in p.oklch]))
        assert exact >= prev_exact - 1e-12
        assert mean_l(p.colors) >= prev_hex - QUANT
        prev_exact, prev_hex = exact, mean_l(p.colors)


def test_direction_of_effects_is_substantial():
    calm = np.mean([mean_c(music_palette(0.05, 0.0, s).colors) for s in SEEDS])
    agitated = np.mean([mean_c(music_palette(0.95, 0.0, s).colors) for s in SEEDS])
    assert agitated > calm + 0.05
    sad = np.mean([mean_l(music_palette(0.3, -0.9, s).colors) for s in SEEDS])
    happy = np.mean([mean_l(music_palette(0.3, 0.9, s).colors) for s in SEEDS])
    assert happy > sad + 0.2


def _family_hue(colors_lch, accent_index):
    return [h for i, (_l, c, h) in enumerate(colors_lch) if i != accent_index and c > 0.02]


def test_hue_biases_are_soft_but_point_the_right_way():
    def near(seed_set, a, v, target):
        return np.mean([hue_distance(P.spec_from_affect(a, v, s).hue, target) for s in seed_set])

    seeds = range(200)
    assert near(seeds, 0.4, 0.9, P.HUE_WARM) < 45  # happy -> yellow/orange
    assert near(seeds, 0.1, -0.9, P.HUE_BLUE) < 45  # sad, calm -> blue
    assert near(seeds, 0.95, -0.9, P.HUE_RED) < 45  # agitated, negative -> red
    # neutral valence keeps seeded variety (soft bias)
    hues = [P.spec_from_affect(0.5, 0.0, s).hue for s in seeds]
    assert np.std(hues) > 60


@pytest.mark.parametrize("a,v,seed", list(product((0.0, 0.5, 1.0), (-1.0, 0.0, 1.0), range(8))))
def test_gamut_and_harmony(a, v, seed):
    p = music_palette(a, v, seed)
    assert 2 <= len(p.colors) <= 4
    for (L, C, h), hex_color in zip(p.oklch, p.colors):
        rgb = P.oklch_to_linear(L, C, h)
        assert P.in_gamut(rgb), (L, C, h)  # every colour is in sRGB before quantisation
        assert hex_color.startswith("#") and len(hex_color) == 7
    spec = p.spec
    fam = p.oklch[:-1] if spec.accent else p.oklch
    hues = [h for _l, _c, h in fam]
    # narrow hue family: every pair within the 40 degree window
    assert max(hue_distance(x, y) for x in hues for y in hues) <= P.MAX_FAMILY_HUE_SPREAD + 1e-6
    # strong lightness spread (~40 L* units)
    ls = [L for L, _c, _h in fam]
    assert max(ls) - min(ls) >= P.MIN_LIGHTNESS_SPREAD - 1e-9
    # at most one accent, and it really contrasts in hue
    if spec.accent:
        assert hue_distance(p.oklch[-1][2], spec.hue) >= 150 - 1e-6
    # a dark anchor exists (>= 4.5:1 with white text is then possible inside the palette)
    assert min(relative_luminance(c) for c in p.colors) <= 0.183


def test_deterministic():
    assert music_palette(0.4, 0.2, 7).colors == music_palette(0.4, 0.2, 7).colors
    assert music_palette(0.4, 0.2, 7).colors != music_palette(0.4, 0.2, 8).colors


# ---- affect derivation -------------------------------------------------------------------------------
def test_affect_uses_measured_values_when_present():
    _brief, an = melancholic_indie()
    measured = an.model_copy(update={"arousal": 0.9, "valence": -0.4})
    aff = affect_from_analysis(measured, ["melancholic"])
    assert aff == Affect(0.9, -0.4, True)


def test_affect_is_derived_conservatively_when_missing():
    _b, sad = melancholic_indie()
    _b, edm = energetic_edm()
    a_sad = affect_from_analysis(sad, ["melancholic", "dreamy"])
    a_edm = affect_from_analysis(edm, ["energetic", "euphoric"])
    assert not a_sad.measured and not a_edm.measured
    assert a_edm.arousal > a_sad.arousal and a_edm.valence > a_sad.valence
    assert abs(a_sad.valence) < 0.6 and abs(a_edm.valence) < 0.7  # shrunk toward neutral


# ---- user cues ----------------------------------------------------------------------------------------
@pytest.mark.parametrize("text,hue,mods", [
    ("neon pink and dark vibes", 8.0, {"neon", "dark"}),
    ("culori pastel, roz", 8.0, {"pastel"}),
    ("Vreau ceva întunecat, în roșu și negru", 28.0, {"dark", "black"}),
    ("tonuri calde, galben și auriu", 95.0, {"warm"}),
    ("albastru rece", 255.0, {"cool"}),
    ("verde estompat", 145.0, {"muted"}),
])
def test_colour_words_english_and_romanian(text, hue, mods):
    cue = parse_user_cue(text)
    assert cue is not None and cue.hues[0] == hue and mods <= set(cue.modifiers)


def test_romanian_mood_words_with_and_without_diacritics():
    for text in ("o piesă tristă și melancolică", "o piesa trista si melancolica", "o piesă tristă şi melancolică"):
        cue = parse_user_cue(text)
        assert cue is not None and cue.affect is not None and cue.affect[0] < -0.4
    happy = parse_user_cue("veselă, energică, de dans")
    assert happy is not None and happy.affect[0] > 0.3 and happy.affect[1] > 0.6


def test_negation_and_nothing_usable():
    assert parse_user_cue("glow up and outfit content") is None
    assert parse_user_cue("festival and club crowd") is None
    assert parse_user_cue(None, "") is None
    cue = parse_user_cue("not dark, fără roșu, but pastel")
    assert cue is not None and "dark" not in cue.modifiers and 28.0 not in cue.hues and "pastel" in cue.modifiers


def test_quote_is_short_and_clean():
    cue = parse_user_cue("pastel " * 3 + "\u202edark\u202c and " + " ".join(["neon"] * 40) + " albastru roz verde "
                         "galben violet portocaliu turcoaz magenta")
    assert cue is not None and len(cue.quote) <= 60
    assert "\u202e" not in cue.quote


def test_user_palette_follows_the_words():
    base = Affect(0.5, 0.0, False)
    pastel = user_palette(parse_user_cue("pastel"), base, 3)
    dark = user_palette(parse_user_cue("întunecat"), base, 3)
    neon = user_palette(parse_user_cue("neon"), base, 3)
    mono = user_palette(parse_user_cue("monochrome"), base, 3)
    assert mean_l(pastel.colors) > mean_l(dark.colors) + 0.2
    assert mean_c(neon.colors) > mean_c(pastel.colors) + 0.05
    assert mean_c(mono.colors) < 0.01
    red = user_palette(parse_user_cue("roșu"), base, 3)
    assert hue_distance(red.spec.hue, 28.0) < 1e-6


# ---- options on concepts ----------------------------------------------------------------------------
def test_options_default_choice():
    aff = Affect(0.4, 0.2, False)
    only_music = palette_options(aff, None, 1)
    assert [o.source for o in only_music.options] == ["music_recommendation"]
    assert only_music.choice == "music_recommendation" and only_music.palette == only_music.options[0].colors
    both = palette_options(aff, parse_user_cue("pastel blue"), 1)
    assert [o.source for o in both.options] == ["music_recommendation", "user_override"]
    assert both.choice == "user_override" and both.palette == both.options[1].colors
    for o in both.options:
        PaletteOption.model_validate(o.model_dump())
        assert "AI" not in o.rationale and "proven" not in o.rationale.lower()
    assert "published music–colour research (heuristic)" in both.options[0].rationale
    assert "“pastel, blue”" in both.options[1].rationale


def test_romanian_rationales():
    both = palette_options(Affect(0.7, -0.5, True), parse_user_cue("roșu închis"), 1, "ro")
    assert both.options[0].rationale.startswith("Culori alese pentru a se potrivi cu starea piesei")
    assert "0,70" in both.options[0].rationale and "măsurate" in both.options[0].rationale
    assert "„roșu, închis”" in both.options[1].rationale


@pytest.fixture
def engine():
    return SoundseedCreativeEngine(EngineSettings(assets_dir=ASSETS))


def _concepts(engine, brief, an, count=3):
    aud = engine.generate_audiences(brief, an)
    return engine.generate_concepts(brief, an, an.segments, aud, count)


def test_demo_concepts_carry_both_options_when_the_user_stated_something(engine):
    brief, an = confident_hiphop()  # creative_preferences has no mood/colour words
    for c in _concepts(engine, brief, an):
        assert [o.source for o in c.palette_options] == ["music_recommendation"]
        assert c.palette_choice == "music_recommendation" and c.palette == c.palette_options[0].colors
    brief = brief.model_copy(update={"creative_preferences": "dark gold and black, confident"})
    cs = _concepts(engine, brief, an)
    for c in cs:
        assert [o.source for o in c.palette_options] == ["music_recommendation", "user_override"]
        assert c.palette_choice == "user_override" and c.palette == c.palette_options[1].colors
        CreativeConcept.model_validate(c.model_dump())
    # concepts differ in palette (seeded per format) but share the measured basis
    assert len({tuple(c.palette_options[0].colors) for c in cs}) > 1


def test_palette_word_in_visual_prompts_describes_the_actual_palette(engine):
    brief, an = melancholic_indie()
    c = _concepts(engine, brief, an, 1)[0]
    word = P.describe(c.palette)
    assert any(word in s.visual_prompt for s in c.scenes) or "{palette_word}" not in str(c.scenes)


# ---- PATCH helper ----------------------------------------------------------------------------------
def test_apply_palette_update_rules():
    cur = {"palette": ["#000000", "#FFFFFF"], "palette_choice": "user_override",
           "palette_options": [{"source": "music_recommendation", "colors": ["#111111", "#EEEEEE"], "rationale": "m"},
                               {"source": "user_override", "colors": ["#000000", "#FFFFFF"], "rationale": "u"}]}
    out = apply_palette_update(cur, {"palette_choice": "music_recommendation"})
    assert out["palette"] == ["#111111", "#EEEEEE"] and out["palette_choice"] == "music_recommendation"
    out = apply_palette_update(cur, {"palette": ["#abcdef", "#123456"]}, "ro")
    assert out["palette"] == ["#ABCDEF", "#123456"] and out["palette_choice"] == "user_override"
    assert out["palette_options"][1] == {"source": "user_override", "colors": ["#ABCDEF", "#123456"],
                                         "rationale": "Culori alese manual."}
    assert apply_palette_update(cur, {"title": "x"}) == {"title": "x"}
    with pytest.raises(P.PaletteUpdateError):
        apply_palette_update({"palette_options": []}, {"palette_choice": "music_recommendation"})
    with pytest.raises(P.PaletteUpdateError):
        apply_palette_update(cur, {"palette": ["#000000", "#FFFFFF"], "palette_choice": "music_recommendation"})
