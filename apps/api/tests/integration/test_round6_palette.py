"""qa-4, round 6 — item 1: palettes (independent verification). Ported to main by qa-5 (round 9).

* every generated concept carries 1–2 `palette_options` consistent with `palette` / `palette_choice`;
* monotonicity measured in a perceptual colour space implemented HERE (OKLab from the published sRGB
  matrices, not the product's `palette.py` helpers) over a grid of real analyses with varied arousal/valence;
* the user override appears only when the brief states something usable (EN + RO, with/without diacritics);
* `PATCH /concepts/{id}` with `palette_choice` and with a custom `palette` through the real API; the video
  becomes stale.
"""
from __future__ import annotations

import itertools

import numpy as np
import pytest
from soundseed_contracts.api import ConceptOut
from soundseed_contracts.models import (
    CampaignBrief,
    CreativeConcept,
    MusicAnalysisResult,
)

from .conftest import Env

# ---- own colour science (Björn Ottosson, "A perceptual color space for image processing", 2020) ----------------
_M1 = np.array([[0.4122214708, 0.5363325363, 0.0514459929],
                [0.2119034982, 0.6806995451, 0.1073969566],
                [0.0883024619, 0.2817188376, 0.6299787005]])
_M2 = np.array([[0.2104542553, 0.7936177850, -0.0040720468],
                [1.9779984951, -2.4285922050, 0.4505937099],
                [0.0259040371, 0.7827717662, -0.8086757660]])


def hex_rgb(h: str) -> np.ndarray:
    assert len(h) == 7 and h[0] == "#", h
    return np.array([int(h[i:i + 2], 16) for i in (1, 3, 5)], dtype=float) / 255.0


def to_linear(c: np.ndarray) -> np.ndarray:
    return np.where(c <= 0.04045, c / 12.92, ((c + 0.055) / 1.055) ** 2.4)


def oklch(h: str) -> tuple[float, float, float]:
    lms = _M1 @ to_linear(hex_rgb(h))
    L, a, b = _M2 @ np.cbrt(lms)
    return float(L), float(np.hypot(a, b)), float(np.degrees(np.arctan2(b, a)) % 360)


def mean_chroma(colors) -> float:
    return float(np.mean([oklch(c)[1] for c in colors]))


def mean_lightness(colors) -> float:
    return float(np.mean([oklch(c)[0] for c in colors]))


def test_own_oklab_matches_reference_points():
    # reference values from Ottosson's post: white L=1, C=0; pure sRGB red L=0.628, C=0.258, h=29.2
    L, C, _ = oklch("#FFFFFF")
    assert abs(L - 1) < 1e-3 and C < 1e-3
    L, C, h = oklch("#FF0000")
    assert abs(L - 0.628) < 2e-3 and abs(C - 0.2577) < 2e-3 and abs(h - 29.23) < 0.5


# ---- consistency helpers ---------------------------------------------------------------------------------------------
def assert_consistent(c: dict) -> None:
    opts = c["palette_options"]
    assert 1 <= len(opts) <= 2, c["id"]
    sources = [o["source"] for o in opts]
    assert len(set(sources)) == len(sources)
    assert sources[0] == "music_recommendation", sources
    by = {o["source"]: o for o in opts}
    assert c["palette_choice"] in by, (c["palette_choice"], sources)
    assert c["palette"] == by[c["palette_choice"]]["colors"]
    for o in opts:
        assert 2 <= len(o["colors"]) <= 4 and o["rationale"].strip()
        assert "AI" not in o["rationale"].split() and "proven" not in o["rationale"].lower()


# ---- engine-level: grid of analyses --------------------------------------------------------------------------------
QUANT = 0.006  # 8-bit hex quantisation moves OKLab L/C by ~0.002 per colour; allow a little more on means
A_GRID = [0.0, 0.2, 0.4, 0.6, 0.8, 1.0]
V_GRID = [-0.8, -0.4, 0.0, 0.4, 0.8]  # the music engine caps |valence| at 0.8


@pytest.fixture(scope="module")
def base(env: Env) -> tuple[CampaignBrief, MusicAnalysisResult]:
    c = env.analyzed_campaign(song_title="Palette Grid")
    an = MusicAnalysisResult.model_validate(env.get(f"campaigns/{c['id']}/analysis").json()["result"])
    brief = CampaignBrief(song_title="Palette Grid", artist_name="QA", genre="synth-pop")
    return brief, an


def _concepts(env: Env, brief: CampaignBrief, an: MusicAnalysisResult, count: int = 5) -> list[CreativeConcept]:
    eng = env.engines.creative
    aud = eng.generate_audiences(brief, an)
    return eng.generate_concepts(brief, an, an.segments, aud, count)


@pytest.fixture(scope="module")
def grid(env: Env, base) -> dict[tuple[float, float], dict[str, CreativeConcept]]:
    brief, an = base
    out = {}
    for a, v in itertools.product(A_GRID, V_GRID):
        cs = _concepts(env, brief, an.model_copy(update={"arousal": a, "valence": v}))
        out[(a, v)] = {c.format_id: c for c in cs}
    return out


def test_every_grid_concept_has_consistent_options(grid):
    n = 0
    for concepts in grid.values():
        for c in concepts.values():
            CreativeConcept.model_validate(c.model_dump())
            assert_consistent(c.model_dump(mode="json"))
            assert [o.source for o in c.palette_options] == ["music_recommendation"]  # no user text in brief
            n += 1
    assert n >= len(grid) * 3


def _music(c: CreativeConcept) -> list[str]:
    return c.palette_options[0].colors


def test_arousal_up_never_lowers_mean_chroma(grid):
    checked = 0
    for v in V_GRID:
        for lo, hi in itertools.pairwise(A_GRID):
            for fid in grid[(lo, v)].keys() & grid[(hi, v)].keys():
                c_lo, c_hi = mean_chroma(_music(grid[(lo, v)][fid])), mean_chroma(_music(grid[(hi, v)][fid]))
                assert c_hi >= c_lo - QUANT, (fid, v, lo, hi, c_lo, c_hi)
                checked += 1
    assert checked >= 50
    # and the effect is real, not just "not lower"
    for v in V_GRID:
        common = grid[(0.0, v)].keys() & grid[(1.0, v)].keys()
        assert common
        d = np.mean([mean_chroma(_music(grid[(1.0, v)][f])) - mean_chroma(_music(grid[(0.0, v)][f])) for f in common])
        assert d > 0.04, (v, d)


def test_valence_up_never_lowers_mean_lightness(grid):
    checked = 0
    for a in A_GRID:
        for lo, hi in itertools.pairwise(V_GRID):
            for fid in grid[(a, lo)].keys() & grid[(a, hi)].keys():
                l_lo, l_hi = mean_lightness(_music(grid[(a, lo)][fid])), mean_lightness(_music(grid[(a, hi)][fid]))
                assert l_hi >= l_lo - QUANT, (fid, a, lo, hi, l_lo, l_hi)
                checked += 1
    assert checked >= 50
    for a in A_GRID:
        common = grid[(a, -0.8)].keys() & grid[(a, 0.8)].keys()
        d = np.mean([mean_lightness(_music(grid[(a, 0.8)][f])) - mean_lightness(_music(grid[(a, -0.8)][f]))
                     for f in common])
        assert d > 0.1, (a, d)


def _fixed_ids(an: MusicAnalysisResult) -> MusicAnalysisResult:
    """Segment ids are random per upload and feed the palette seed; fix them so these checks are deterministic
    (qa-4's original version of the fallback test passed or failed depending on the random ids)."""
    return an.model_copy(update={"segments": [s.model_copy(update={"id": f"{i:032x}"})
                                              for i, s in enumerate(an.segments)]})


def _fallback_violations(env: Env, base, titles: int) -> tuple[int, int]:
    _, an = base
    an = _fixed_ids(an).model_copy(update={"arousal": None, "valence": None})
    bad = total = 0
    for t in range(titles):
        brief = CampaignBrief(song_title=f"Fallback {t}", artist_name="QA", genre="synth-pop")
        res = {lvl: {c.format_id: c for c in _concepts(env, brief, an.model_copy(update={"energy_level": lvl}))}
               for lvl in ("low", "medium", "high")}
        for lo, hi in (("low", "medium"), ("medium", "high")):
            for fid in res[lo].keys() & res[hi].keys():
                total += 1
                bad += mean_chroma(_music(res[hi][fid])) < mean_chroma(_music(res[lo][fid])) - QUANT
    return bad, total


def test_fallback_affect_raises_chroma_on_average(env: Env, base):
    """Old analyses (no arousal/valence) fall back to energy level: on average low -> high raises chroma."""
    _, an = base
    an = _fixed_ids(an).model_copy(update={"arousal": None, "valence": None})
    means = {}
    for lvl in ("low", "high"):
        vals = []
        for t in range(10):
            brief = CampaignBrief(song_title=f"Fallback {t}", artist_name="QA", genre="synth-pop")
            vals += [mean_chroma(_music(c)) for c in _concepts(env, brief, an.model_copy(update={"energy_level": lvl}))]
        means[lvl] = float(np.mean(vals))
    assert means["high"] > means["low"] + 0.02, means


# Q-206: on the fallback path the energy level is BOTH the arousal proxy AND part of the palette seed
# (`traits.build_context` seed_material includes "energy"), so raising the energy level re-rolls the hue family
# and the per-hue chroma ceiling: measured 23 of 218 low->medium / medium->high pairs (30 titles) where the
# higher energy level gives a LOWER mean chroma. With measured arousal (the grid above) the seed is constant and
# the property holds.
@pytest.mark.xfail(strict=True, reason="Q-206: fallback energy level also changes the palette seed")
def test_q206_fallback_affect_never_lowers_chroma(env: Env, base):
    bad, total = _fallback_violations(env, base, titles=30)
    assert total >= 150
    assert bad == 0, (bad, total)


# ---- user override only for usable statements ----------------------------------------------------------------------
USABLE = [
    ("creative_preferences", "warm golden tones, nostalgic"),
    ("creative_preferences", "dark blue and teal"),
    ("creative_preferences", "pastel pink"),
    ("creative_preferences", "culori calde, roșu și auriu"),
    ("creative_preferences", "culori calde, rosu si auriu"),
    ("creative_preferences", "atmosferă melancolică, nuanțe de albastru"),
    ("creative_preferences", "atmosfera melancolica, nuante de albastru"),
    ("creative_preferences", "roşu aprins"),  # legacy cedilla
    ("audience_notes", "fani de muzică tristă, întunecată"),
    ("audience_notes", "fani de muzica trista, intunecata"),
]
NOT_USABLE = [
    None,
    "glow up and outfit content",
    "post on Fridays, tag the label",
    "postăm vineri, etichetăm casa de discuri",
    "fără roșu",
    "no red",
    "1234 !!!",
]


@pytest.mark.parametrize("field,text", USABLE)
def test_user_override_when_brief_states_colour_or_mood(env: Env, base, field, text):
    brief, an = base
    cs = _concepts(env, brief.model_copy(update={field: text}), an, 3)
    for c in cs:
        d = c.model_dump(mode="json")
        assert_consistent(d)
        assert [o["source"] for o in d["palette_options"]] == ["music_recommendation", "user_override"], text
        assert d["palette_choice"] == "user_override"


@pytest.mark.parametrize("text", NOT_USABLE)
def test_no_user_override_without_a_usable_statement(env: Env, base, text):
    brief, an = base
    cs = _concepts(env, brief.model_copy(update={"creative_preferences": text, "genre": "dance pop"}), an, 3)
    for c in cs:
        assert [o.source for o in c.palette_options] == ["music_recommendation"], (text, c.palette_options)


def test_genre_alone_is_not_a_user_cue(env: Env, base):
    brief, an = base
    for g in ("metal", "ambient", "manele", "pop", "dark wave"):
        for c in _concepts(env, brief.model_copy(update={"genre": g}), an, 2):
            assert [o.source for o in c.palette_options] == ["music_recommendation"], g


def test_user_override_follows_the_words(env: Env, base):
    brief, an = base
    an = an.model_copy(update={"arousal": 0.5, "valence": 0.0})

    def override(text):
        cs = _concepts(env, brief.model_copy(update={"creative_preferences": text}), an, 3)
        return [c.palette_options[1].colors for c in cs]

    pastel = np.mean([mean_lightness(p) for p in override("pastel colours")])
    dark = np.mean([mean_lightness(p) for p in override("dark colours")])
    assert pastel > dark + 0.15
    for ro in ("culori închise", "culori inchise"):
        assert abs(np.mean([mean_lightness(p) for p in override(ro)]) - dark) < 0.08, ro
    # blue: the family hue (most colours) lands in the blue range of OKLCH (~220-290 deg)
    for word in ("blue", "albastru"):
        for pal in override(word):
            hues = [oklch(c)[2] for c in pal if oklch(c)[1] > 0.03]
            assert sum(200 <= h <= 300 for h in hues) >= len(hues) / 2, (word, pal, hues)


# Q-201: a negation separated from the colour word by one other word is not recognised, so the user gets the
# OPPOSITE of what they asked for ("fără culori închise" = "without dark colours" -> a dark override).
# Q-201 fixed by creative-4 (round 9); strict-xfail marker removed by the manager
@pytest.mark.parametrize("text", ["fără culori închise", "fara culori inchise", "without any dark colours",
                                  "not too dark", "nu prea întunecat"])
def test_q201_negated_colour_word_never_applied(env: Env, base, text):
    brief, an = base
    an = an.model_copy(update={"arousal": 0.5, "valence": 0.0})
    for c in _concepts(env, brief.model_copy(update={"creative_preferences": text}), an, 3):
        if len(c.palette_options) == 2:  # an override may exist, but must not be darker than the music one
            assert mean_lightness(c.palette_options[1].colors) >= mean_lightness(c.palette_options[0].colors) - 0.02


# ---- PATCH through the real API, video becomes stale ---------------------------------------------------------------
@pytest.fixture(scope="module")
def rendered(env: Env) -> dict:
    c = env.create_campaign(song_title="Palette Patch", desired_video_count=1,
                            creative_preferences="culori calde, roșu și auriu")
    assert env.upload(c["id"]).status_code == 201
    job = env.run(c["id"], quality="preview")
    assert job["status"] == "SUCCEEDED", job
    concepts = env.get(f"campaigns/{c['id']}/concepts").json()["concepts"]
    videos = env.get(f"campaigns/{c['id']}/videos").json()["items"]
    assert concepts and all(v["status"] == "READY" for v in videos)
    return {"campaign": c, "concept": concepts[0]}


def test_api_concepts_are_consistent(rendered):
    c = rendered["concept"]
    ConceptOut.model_validate(c)
    assert_consistent(c)
    assert c["palette_choice"] == "user_override" and not c["stale_video"]


def test_patch_palette_choice_and_custom_palette(env: Env, rendered):
    cid = rendered["concept"]["id"]
    before = env.get(f"concepts/{cid}").json()
    music = before["palette_options"][0]["colors"]
    v0 = before["version"]

    r = env.patch(f"concepts/{cid}", {"palette_choice": "music_recommendation"})
    assert r.status_code == 200, r.text
    d = r.json()
    ConceptOut.model_validate(d)
    assert d["palette_choice"] == "music_recommendation" and d["palette"] == music
    assert d["stale_video"] is True and d["version"] == v0 + 1
    assert_consistent(d)
    # persisted
    assert env.get(f"concepts/{cid}").json()["palette"] == music

    r = env.patch(f"concepts/{cid}", {"palette": ["#a1b2c3", "#0F0F0F", "#ffeedd"]})
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["palette"] == ["#A1B2C3", "#0F0F0F", "#FFEEDD"] and d["palette_choice"] == "user_override"
    assert [o["source"] for o in d["palette_options"]] == ["music_recommendation", "user_override"]
    assert d["palette_options"][0]["colors"] == music  # the recommendation is kept
    assert d["stale_video"] is True
    assert_consistent(d)

    # back to the recommendation and again to the custom colours
    d = env.patch(f"concepts/{cid}", {"palette_choice": "music_recommendation"}).json()
    assert d["palette"] == music
    d = env.patch(f"concepts/{cid}", {"palette_choice": "user_override"}).json()
    assert d["palette"] == ["#A1B2C3", "#0F0F0F", "#FFEEDD"]

    # the campaign tells the user the video is out of date
    camp = env.get(f"campaigns/{rendered['campaign']['id']}/concepts").json()["concepts"][0]
    assert camp["stale_video"] is True


@pytest.mark.parametrize("body", [
    {"palette": ["#A1B2C3", "#000000"], "palette_choice": "music_recommendation"},
    {"palette": ["#A1B2C3"]},
    {"palette": ["red", "#000000"]},
    {"palette": ["#A1B2C3", "#000000", "#111111", "#222222", "#333333"]},
    {"palette_choice": "ai"},
    {"palette_choice": None, "palette": None, "title": None, "unknown": 1},
])
def test_patch_palette_rejections_use_the_error_envelope(env: Env, rendered, body):
    cid = rendered["concept"]["id"]
    before = env.get(f"concepts/{cid}").json()
    r = env.patch(f"concepts/{cid}", body)
    assert r.status_code == 422, (body, r.status_code, r.text)
    err = r.json()["error"]
    assert err["code"] == "validation_error" and "Traceback" not in r.text and "/Users/" not in r.text
    after = env.get(f"concepts/{cid}").json()
    assert after["palette"] == before["palette"] and after["version"] == before["version"]


def test_patch_missing_option_is_422(env: Env):
    """A concept without user text has only the music option: choosing `user_override` is a 422."""
    c = env.create_campaign(song_title="One Option", desired_video_count=1)
    assert env.upload(c["id"]).status_code == 201
    j = env.post(f"campaigns/{c['id']}/analyze").json()
    assert env.wait_job(j["id"])["status"] == "SUCCEEDED"
    j = env.post(f"campaigns/{c['id']}/concepts", {"count": 1}).json()
    assert env.wait_job(j["id"])["status"] == "SUCCEEDED"
    concept = env.get(f"campaigns/{c['id']}/concepts").json()["concepts"][0]
    assert [o["source"] for o in concept["palette_options"]] == ["music_recommendation"]
    r = env.patch(f"concepts/{concept['id']}", {"palette_choice": "user_override"})
    assert r.status_code == 422 and r.json()["error"]["code"] == "validation_error"
    # never rendered -> custom colours do not mark a video stale
    d = env.patch(f"concepts/{concept['id']}", {"palette": ["#123456", "#654321"]}).json()
    assert d["stale_video"] is False and d["palette_choice"] == "user_override"
