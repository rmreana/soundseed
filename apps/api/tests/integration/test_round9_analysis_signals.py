"""qa-5, round 9 — vocal presence and repetition data in the analysis payload, through the real API.

Own synthesized material (not the music engine's fixtures): a 120 BPM arrangement (kick, bass, steady pad)
in an A-B-A-B form where the B sections (the "chorus") carry a formant-shaped, vibrato voice, plus the same
arrangement with the voice removed (instrumental). Checked:

* `vocal_activity` sits on the energy hop grid, values in 0..1, higher where the voice sings;
* the instrumental version is not reported as sung;
* repeated sections share a `repetition_group`; segments carry `repetition` and `vocal_presence`
  score components in 0..1, and an excerpt over the voice has more `vocal_presence` than one without;
* nothing in the payload claims more than an estimate.
"""
from __future__ import annotations

import io

import numpy as np
import pytest
import soundfile as sf
from soundseed_contracts.api import AnalysisOut

from .conftest import Env

SR = 22050
BPM = 120
BEAT = 60 / BPM
SECTION_S = 16 * BEAT  # 8 s per section
FORM = ["A", "B", "A", "B", "A", "B"]  # 48 s
VOICE_IN = {"B"}


def _arrangement(rng: np.random.Generator, n: int) -> np.ndarray:
    t = np.arange(n) / SR
    out = np.zeros(n)
    # kick on every beat
    k = int(0.12 * SR)
    kt = np.arange(k) / SR
    kick = np.sin(2 * np.pi * (50 + 80 * np.exp(-kt * 30)) * kt) * np.exp(-kt * 18)
    for b in np.arange(0, n / SR, BEAT):
        i = int(b * SR)
        out[i:i + k] += 0.8 * kick[: max(0, min(k, n - i))]
    # hi-hat noise on off-beats
    h = int(0.03 * SR)
    for b in np.arange(BEAT / 2, n / SR, BEAT):
        i = int(b * SR)
        out[i:i + h] += 0.08 * rng.standard_normal(min(h, n - i)) * np.exp(-np.arange(min(h, n - i)) / (0.006 * SR))
    # steady bass + pad, a different chord colour per section letter
    roots = {"A": 55.0, "B": 65.41}
    for si, letter in enumerate(FORM):
        a, b = int(si * SECTION_S * SR), min(n, int((si + 1) * SECTION_S * SR))
        tt = t[a:b]
        f = roots[letter]
        out[a:b] += 0.25 * np.sin(2 * np.pi * f * tt)
        for mult in (4, 5, 6):  # steady pad, no vibrato
            out[a:b] += 0.05 * np.sin(2 * np.pi * f * mult * tt)
    return out


def _voice(rng: np.random.Generator, n_sec: float) -> np.ndarray:
    """Formant-weighted harmonic voice with 5.5 Hz vibrato (+-35 cents), pitch jitter and syllable envelopes."""
    n = int(n_sec * SR)
    t = np.arange(n) / SR
    melody = [220.0, 246.94, 261.63, 293.66, 261.63, 246.94, 220.0, 196.0]
    note_len = 2 * BEAT
    f0 = np.array([melody[int(x / note_len) % len(melody)] for x in t])
    jitter = np.cumsum(rng.standard_normal(n)) / np.sqrt(SR) * 0.4
    cents = 35 * np.sin(2 * np.pi * 5.5 * t) + 8 * jitter
    f = f0 * 2 ** (cents / 1200)
    phase = 2 * np.pi * np.cumsum(f) / SR
    formants = [(700, 130), (1220, 70), (2600, 160)]  # an "ah"
    sig = np.zeros(n)
    for hnum in range(1, 25):  # glottal-like source (harmonics 1/k^1.2) shaped by the vowel formants
        fh = hnum * f
        boost = 1 + 3 * sum(np.exp(-0.5 * ((fh - fc) / bw) ** 2) for fc, bw in formants)
        sig += boost / hnum**1.2 * np.sin(hnum * phase) * (fh < SR / 2)
    syll = 0.5 * (1 - np.cos(2 * np.pi * (t % BEAT) / BEAT)) ** 0.5  # one syllable per beat
    return 0.5 * sig / np.max(np.abs(sig)) * (0.35 + 0.65 * syll)


def _track(with_voice: bool, seed: int = 9) -> bytes:
    rng = np.random.default_rng(seed)
    n = int(len(FORM) * SECTION_S * SR)
    mix = _arrangement(rng, n)
    if with_voice:
        for si, letter in enumerate(FORM):
            if letter in VOICE_IN:
                a = int(si * SECTION_S * SR)
                v = _voice(rng, SECTION_S)
                mix[a:a + len(v)] += v[: n - a]
    mix = 0.9 * mix / np.max(np.abs(mix))
    buf = io.BytesIO()
    sf.write(buf, np.stack([mix, mix], axis=1).astype(np.float32), SR, format="WAV", subtype="PCM_16")
    return buf.getvalue()


def _analyse(env: Env, data: bytes, title: str) -> dict:
    c = env.create_campaign(song_title=title, desired_video_count=1)
    r = env.upload(c["id"], data=data, name="x.wav")
    assert r.status_code == 201, r.text
    j = env.post(f"campaigns/{c['id']}/analyze").json()
    assert env.wait_job(j["id"])["status"] == "SUCCEEDED"
    r = env.get(f"campaigns/{c['id']}/analysis")
    assert r.status_code == 200
    AnalysisOut.model_validate(r.json())
    return r.json()["result"]


@pytest.fixture(scope="module")
def sung(env: Env) -> dict:
    return _analyse(env, _track(True), "Sung Chorus")


@pytest.fixture(scope="module")
def instrumental(env: Env) -> dict:
    return _analyse(env, _track(False), "Instrumental")


def _voice_mask(res: dict) -> np.ndarray:
    hop = res["energy_hop_s"]
    times = (np.arange(len(res["vocal_activity"])) + 0.5) * hop
    letters = [FORM[min(int(x // SECTION_S), len(FORM) - 1)] for x in times]
    return np.array([lt in VOICE_IN for lt in letters])


def test_vocal_activity_shape_and_range(sung, instrumental):
    for res in (sung, instrumental):
        va = res["vocal_activity"]
        assert va, "vocal_activity is empty"
        assert len(va) == len(res["energy"]), (len(va), len(res["energy"]))
        assert all(0.0 <= x <= 1.0 for x in va)
        assert len(va) * res["energy_hop_s"] == pytest.approx(res["track"]["duration_s"], rel=0.05)


def test_vocal_activity_follows_the_voice(sung):
    va = np.array(sung["vocal_activity"])
    m = _voice_mask(sung)
    on, off = float(va[m].mean()), float(va[~m].mean())
    print(f"[qa-5] vocal activity: sung sections {on:.2f}, instrumental sections {off:.2f}")
    assert on > off + 0.25, (on, off)
    assert float(np.mean(va[~m] >= 0.5)) < 0.2


def test_instrumental_is_not_reported_as_sung(instrumental):
    va = np.array(instrumental["vocal_activity"])
    print(f"[qa-5] instrumental: mean {va.mean():.2f}, share >= 0.5: {np.mean(va >= 0.5):.2f}")
    assert float(np.mean(va >= 0.5)) < 0.15, float(np.mean(va >= 0.5))


def test_repeated_sections_share_a_repetition_group(sung):
    secs = sung["sections"]
    assert len(secs) >= 3, secs
    groups = [s["repetition_group"] for s in secs if s["repetition_group"] is not None]
    assert groups and len(groups) > len(set(groups)), secs  # at least one group repeats


def test_score_components_present_and_bounded(sung, instrumental):
    for res in (sung, instrumental):
        for s in res["segments"]:
            comps = s["score_components"]
            assert "repetition" in comps and "vocal_presence" in comps, comps
            assert all(0.0 <= v <= 1.0 for v in comps.values()), comps
            assert 0 <= s["score"] <= 100


def test_vocal_presence_higher_on_sung_excerpts(sung):
    def sung_share(seg):
        a, b = seg["start_s"], seg["end_s"]
        inside = sum(max(0.0, min(b, (i + 1) * SECTION_S) - max(a, i * SECTION_S))
                     for i, lt in enumerate(FORM) if lt in VOICE_IN)
        return inside / (b - a)

    segs = sung["segments"]
    hi = [s["score_components"]["vocal_presence"] for s in segs if sung_share(s) >= 0.6]
    lo = [s["score_components"]["vocal_presence"] for s in segs if sung_share(s) <= 0.3]
    print(f"[qa-5] vocal_presence on mostly-sung excerpts {hi}, on mostly-instrumental {lo}")
    assert hi, [(s["start_s"], s["end_s"]) for s in segs]
    if lo:
        assert min(hi) > max(lo)


def test_instrumental_track_gets_little_vocal_presence(instrumental):
    assert max(s["score_components"]["vocal_presence"] for s in instrumental["segments"]) < 0.35


def test_explanations_do_not_overclaim(sung, instrumental):
    for res in (sung, instrumental):
        text = " ".join(s["explanation"] for s in res["segments"]).lower() + " ".join(res["warnings"]).lower()
        for bad in ("viral", "guarantee", "will get", "predicts", "million"):
            assert bad not in text, bad
