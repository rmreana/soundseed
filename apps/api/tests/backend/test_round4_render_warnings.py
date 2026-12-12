"""Round 4 item 5: render warnings reach `generation_summary` as fixed, bounded, backend-authored notes."""
from __future__ import annotations

import pytest
from app.services.campaigns.pipeline import (
    MAX_SUMMARY_CHARS,
    generation_summary,
    render_warning_notes,
)
from soundseed_contracts.enums import AssetSource
from soundseed_contracts.models import UsedAsset

from .conftest import H, ready_campaign, wait_idle

PROC = UsedAsset(scene_index=0, source=AssetSource.LOCAL_PROCEDURAL, provider="local", license="Generated locally")
BASE = "Local procedural visuals + local FFmpeg (no generative AI visuals)"


def _renderer_strings() -> dict[str, str]:
    """The renderer's real warning texts (imported/copied from services/video/renderer.py) so a wording change
    there that breaks the mapping fails here."""
    from app.services.video.renderer import AI_REFUSED_WARNING

    return {
        "refused": AI_REFUSED_WARNING,
        "stopped": "AI image generation stopped: not authorized by the campaign's consent or spend limits; "
                   "remaining scenes used other visuals.",
        "misconfigured": "AI image generation is misconfigured; local visuals were used.",
        "scene": "Scene 3: the AI image could not be generated; another visual was used.",
        "stock_denied": "Stock visuals were not authorized for this campaign; local visuals were used.",
        "stock_partial": "Stock visuals were unavailable for some scenes; local visuals were used.",
        "media": "A provided media file could not be used and was replaced.",
        "pinned": "Scene 2: the pinned media was not provided; used another visual.",
    }


def test_every_match_key_still_occurs_in_the_renderer():
    """Drift guard: the renderer (video-engine owned) must still emit the phrases the mapping matches on."""
    from pathlib import Path

    from app.services.campaigns.pipeline import _WARNING_NOTES
    from app.services.video import renderer

    src = " ".join(Path(renderer.__file__).read_text().split())
    for key, _note in _WARNING_NOTES:
        assert key in src or key in renderer.AI_REFUSED_WARNING, key


def test_no_warnings_keeps_the_summary_unchanged():
    assert generation_summary([PROC]) == BASE
    assert generation_summary([PROC], []) == BASE


def test_refusal_is_summarized_with_a_fixed_note():
    s = generation_summary([PROC], [_renderer_strings()["refused"]])
    assert s == BASE + " · AI images unavailable: provider quota, billing or key permissions"


def test_every_known_warning_maps_and_duplicates_collapse():
    w = _renderer_strings()
    notes = render_warning_notes([w["scene"], w["scene"].replace("3", "4"), w["stopped"], w["media"], w["pinned"],
                                  w["stock_partial"], w["stock_denied"], w["misconfigured"]])
    assert notes == ["some AI images could not be generated", "AI images stopped by consent or spend limits",
                     "some of your media could not be used", "stock visuals unavailable for some scenes",
                     "stock visuals not authorized", "AI images unavailable: provider misconfigured"]


def test_unknown_or_hostile_warning_text_is_never_copied():
    hostile = ["<script>alert(1)</script> sk-ant-REPLACE_ME", "/Users/someone/secret/path.mp4 failed",
               "AIzaREPLACE_ME\u202e\x00"]
    s = generation_summary([PROC], hostile)
    assert s == BASE + " · other render warnings"
    for h in hostile:
        assert h not in s
    assert "<" not in s and "REPLACE_ME" not in s and "/Users" not in s


def test_summary_is_length_bounded():
    w = list(_renderer_strings().values()) + ["unknown"] * 20
    s = generation_summary([PROC], w)
    assert len(s) <= MAX_SUMMARY_CHARS
    assert s.startswith(BASE + " · ")
    assert not s.endswith("; ")


@pytest.mark.parametrize("warnings,expected", [
    ([], BASE),
    (["AI image generation is misconfigured; local visuals were used."],
     BASE + " · AI images unavailable: provider misconfigured"),
])
def test_render_job_stores_summary_with_warnings(client, warnings, expected):
    client.engines.video.warnings = warnings
    c = ready_campaign(client)
    cid = c["id"]
    client.post(f"/api/v1/campaigns/{cid}/videos", json={}, headers=H)
    wait_idle(client, cid)
    videos = client.get(f"/api/v1/campaigns/{cid}/videos").json()["items"]
    assert videos and all(v["generation_summary"] == expected for v in videos)
