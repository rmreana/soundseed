"""PATCH /concepts/{id}: palette_choice switches the active option, custom colours become user_override (v1.9.0)."""
from __future__ import annotations

from soundseed_contracts.models import PaletteOption

from .conftest import H, ready_campaign, wait_job

MUSIC = ["#1B3150", "#A6AFC3", "#A48B74"]
USER = ["#FFC2D1", "#590D22"]


def _with_options(client):
    fake = client.engines.creative
    original = fake.generate_concepts

    def generate(*args, **kwargs):
        out = original(*args, **kwargs)
        opts = [PaletteOption(source="music_recommendation", colors=MUSIC, rationale="music"),
                PaletteOption(source="user_override", colors=USER, rationale="user")]
        return [c.model_copy(update={"palette": USER, "palette_options": opts, "palette_choice": "user_override"})
                for c in out]

    fake.generate_concepts = generate


def test_palette_choice_and_custom_palette(client):
    _with_options(client)
    c = ready_campaign(client)
    concept = client.get(f"/api/v1/campaigns/{c['id']}/concepts").json()["concepts"][0]
    assert concept["palette"] == USER and concept["palette_choice"] == "user_override"
    wait_job(client, client.post(f"/api/v1/concepts/{concept['id']}/render", json={}, headers=H).json()["id"])
    url = f"/api/v1/concepts/{concept['id']}"

    r = client.patch(url, json={"palette_choice": "music_recommendation"}, headers=H)
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["palette"] == MUSIC and out["palette_choice"] == "music_recommendation"
    assert out["stale_video"] is True and len(out["palette_options"]) == 2

    r = client.patch(url, json={"palette": ["#112233", "#ddeeff", "#abcdef"]}, headers=H)
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["palette"] == ["#112233", "#DDEEFF", "#ABCDEF"] and out["palette_choice"] == "user_override"
    sources = [o["source"] for o in out["palette_options"]]
    assert sources == ["music_recommendation", "user_override"]
    assert out["palette_options"][1]["colors"] == out["palette"]
    assert out["palette_options"][0]["colors"] == MUSIC  # recommendation kept
    assert out["stale_video"] is True

    # switch back to the recommendation and again to the (custom) override
    assert client.patch(url, json={"palette_choice": "music_recommendation"}, headers=H).json()["palette"] == MUSIC
    assert client.patch(url, json={"palette_choice": "user_override"}, headers=H).json()["palette"][0] == "#112233"

    # contradictory / invalid requests keep the contract rules
    assert client.patch(url, json={"palette": ["#112233", "#ddeeff"], "palette_choice": "music_recommendation"},
                        headers=H).status_code == 422
    assert client.patch(url, json={"palette": ["#112233"]}, headers=H).status_code == 422
    assert client.patch(url, json={"palette": ["red", "blue"]}, headers=H).status_code == 422
    assert client.patch(url, json={"palette_choice": "ai"}, headers=H).status_code == 422
    assert client.patch(url, json={"palette_choice": None}, headers=H).status_code == 422


def test_choice_without_that_option_is_rejected(client):
    c = ready_campaign(client)  # fake concepts carry no palette options (pre-v1.9.0 data)
    concept = client.get(f"/api/v1/campaigns/{c['id']}/concepts").json()["concepts"][0]
    url = f"/api/v1/concepts/{concept['id']}"
    r = client.patch(url, json={"palette_choice": "music_recommendation"}, headers=H)
    assert r.status_code == 422
    r = client.patch(url, json={"palette": ["#000000", "#FFFFFF"]}, headers=H)
    assert r.status_code == 200 and r.json()["palette_options"] == [
        {"source": "user_override", "colors": ["#000000", "#FFFFFF"], "rationale": "Colours picked by hand."}]
