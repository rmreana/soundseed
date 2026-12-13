"""qa-5, round 9 — caption contrast >= 4.5:1 on REAL rendered frames for every content format and BOTH palette
options (music recommendation and user override).

The concepts come from the real creative engine (demo mode) for a campaign analysed through the API, one per
format; each is rendered by the real video engine at PREVIEW twice per palette option — with its on-screen text
and with all on-screen text removed — and the caption is located and measured with qa-4's independent method
(`test_round6_caption_contrast.measure`: own WCAG maths, glyph cores vs. the ring beyond stroke and shadow).

Default run: a fixed spread of 8 formats (keeps the suite fast). `QA5_ALL_FORMATS=1` runs all of them; qa-5's
full-matrix result is in `docs/agent-reports/qa-5-round9.md`.
"""
from __future__ import annotations

import os
from pathlib import Path

import pytest
from soundseed_contracts.enums import RenderQuality
from soundseed_contracts.models import (
    CampaignBrief,
    CreativeConcept,
    MusicAnalysisResult,
    RenderRequest,
)

from .conftest import API, Env
from .test_round6_caption_contrast import MIN_CONTRAST, frame_rgb, measure

PREFS = "pastel pink and soft lilac"  # a usable colour statement -> two palette options
ALL = os.environ.get("QA5_ALL_FORMATS") == "1"


@pytest.fixture(scope="module")
def song(env: Env, tmp_path_factory) -> dict:
    c = env.analyzed_campaign(song_title="Caption Matrix", creative_preferences=PREFS)
    an = MusicAnalysisResult.model_validate(env.get(f"campaigns/{c['id']}/analysis").json()["result"])
    # segment ids are random per upload and feed the creative seed: fix them so the matrix is deterministic
    an = an.model_copy(update={"segments": [s.model_copy(update={"id": f"{i:032x}"})
                                            for i, s in enumerate(an.segments)]})
    out = tmp_path_factory.mktemp("qa5-captions")
    wav = out / "track.wav"
    r = env.client.get(f"{API}/campaigns/{c['id']}/track/audio")
    assert r.status_code == 200
    wav.write_bytes(r.content)
    brief = CampaignBrief(song_title="Caption Matrix", artist_name="QA Ensemble", genre="synth-pop",
                          creative_preferences=PREFS)
    eng = env.engines.creative
    aud = eng.generate_audiences(brief, an)
    n_formats = len(env.get("formats").json())
    got: list[CreativeConcept] = []
    while len(got) < n_formats:
        got += eng.generate_concepts(brief, an, an.segments, aud, min(5, n_formats - len(got)), avoid=got)
    by_format = {k.format_id: k for k in got}
    assert len(by_format) == n_formats
    return {"analysis": an, "wav": wav, "concepts": by_format, "dir": out}


def _render(env: Env, song: dict, concept: CreativeConcept, tag: str) -> Path:
    seg = {s.id: s for s in song["analysis"].segments}[concept.segment_id]
    out = song["dir"] / tag
    out.mkdir()
    req = RenderRequest(concept=concept, segment_start_s=seg.start_s, segment_end_s=seg.end_s,
                        audio_path=song["wav"], beats=song["analysis"].beats, song_title="Caption Matrix",
                        artist_name="QA Ensemble", output_dir=out, quality=RenderQuality.PREVIEW)
    return env.engines.video.render(req).video_path


def _measure_concept(env: Env, song: dict, concept: CreativeConcept, tag: str) -> list[dict]:
    with_text = _render(env, song, concept, f"{tag}-text")
    no_text = concept.model_copy(update={"scenes": [s.model_copy(update={"on_screen_text": None})
                                                    for s in concept.scenes]})
    without = _render(env, song, no_text, f"{tag}-plain")
    total = concept.total_duration_s
    res = []
    for s in concept.scenes:
        if not (s.on_screen_text or "").strip():
            continue
        a, b = s.start_s + 0.35, min(s.end_s - 0.2, total - 0.45)
        for frac in (0.2, 0.5, 0.8):
            if b <= a:
                continue
            t = a + (b - a) * frac
            res.append({"scene": s.index, "t": round(t, 2), "m": measure(frame_rgb(with_text, t),
                                                                       frame_rgb(without, t))})
    return res


FORMAT_SUBSET = ["aesthetic-broll", "dance-moment", "golden-hour", "lyric-visualization", "night-drive",
                 "photo-slideshow", "rainy-day-mood", "text-message-narrative"]


@pytest.mark.parametrize("option", [0, 1], ids=["music_recommendation", "user_override"])
def test_caption_contrast_every_format(env: Env, song, option):
    formats = sorted(song["concepts"]) if ALL else FORMAT_SUBSET
    assert set(formats) <= set(song["concepts"]), set(formats) - set(song["concepts"])
    rows, failures, unmeasured, no_text = [], [], [], []
    for fid in formats:
        concept = song["concepts"][fid]
        opts = concept.palette_options
        assert [o.source for o in opts] == ["music_recommendation", "user_override"], (fid, opts)
        opt = opts[option]
        concept = concept.model_copy(update={"palette": opt.colors, "palette_choice": opt.source})
        if not any((s.on_screen_text or "").strip() for s in concept.scenes):
            no_text.append(fid)
            continue
        res = _measure_concept(env, song, concept, f"{fid}-{option}")
        found = [r for r in res if r["m"] is not None]
        if len(found) < 0.8 * len(res):
            unmeasured.append((fid, len(res) - len(found), len(res)))
        lows = [round(r["m"]["contrast"], 2) for r in found]
        rows.append((fid, len(res), min(lows) if lows else None))
        failures += [(fid, r["scene"], r["t"], round(r["m"]["contrast"], 2), r["m"]["polarity"]) for r in found
                     if r["m"]["contrast"] < MIN_CONTRAST]
    print(f"\n[qa-5] option {option}: {len(rows)} formats measured, min contrast per format: {rows}")
    print(f"[qa-5] option {option}: formats without on-screen text: {no_text}; partly unmeasured: {unmeasured}")
    assert rows, "nothing measured"
    assert not unmeasured, unmeasured
    assert not failures, failures
