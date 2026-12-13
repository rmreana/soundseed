"""qa-4, round 6 — item 3: a `language="ro"` campaign end to end in demo mode (real engines, real API).

* every user-facing concept/audience text is Romanian with comma-below diacritics (ș ț), never cedilla (ş ţ);
* no English leftovers in titles / hooks / captions / on-screen text / audiences (own word list below);
* lyric language detection on Romanian text with and without diacritics (own texts);
* every response validates against the contracts.
"""
from __future__ import annotations

import re
import unicodedata

import pytest
from app.services.music.lyrics import analyze_lyrics, guess_language, tokenize
from soundseed_contracts.api import AnalysisOut, ConceptsOut, VideoOut

from .conftest import Env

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


def strip_diacritics(text: str) -> str:
    return "".join(ch for ch in unicodedata.normalize("NFD", text) if unicodedata.category(ch) != "Mn")


# Own list of English function words, campaign words and the English mood/theme vocabulary that have no
# Romanian homograph (deliberately excluded homographs/loans: "are", "moment", "camera", "text", "show",
# "artist", "party", "chill", "play", "line", "in", "a", "pe", "nu", "fan", "film", "video", "neon", "hit", "start").
ENGLISH = {
    "the", "and", "with", "your", "you", "this", "that", "for", "from", "into", "when", "what", "who", "how",
    "our", "they", "their", "is", "it", "its", "of", "to", "on", "at", "by", "be", "just", "like",
    "feel", "feels", "every", "night", "day", "love", "song", "watch", "here", "now", "then",
    "scene", "chorus", "verse", "caption", "shows", "let", "lets", "make", "made", "out", "up", "down", "over",
    "after", "before", "while", "where", "will", "can", "get", "got", "new", "first", "last", "story", "behind",
    "about", "mood", "energy", "ending", "opening", "light", "lights", "city", "life", "dance", "dancing",
    "street", "until", "listen", "sound", "track", "fans", "people", "someone", "everyone", "nobody",
    "favorite", "favourite", "heart", "lyrics", "lyric", "lines", "words", "close", "fast",
    "nightlife", "summer", "home", "friends", "memories", "freedom", "heartbreak", "longing", "hopeful",
    "romantic", "dreamy", "euphoric", "melancholic", "nostalgic", "uplifting", "playful", "dark",
}
# Social-media / music jargon that Romanian creators use as loanwords and that the template author used on
# purpose ("pe beat", "POV:", "vibe", "partea de build", "hook-ului", "slow motion", "engagement"). Not failed;
# listed in the report for the native-speaker review.
JARGON = {"beat", "pov", "vibe", "build", "hook", "slow", "motion", "engagement", "drop", "loop", "edit",
          "challenge", "trend", "duet", "stitch", "flash"}
CEDILLA = "şţŞŢ"
RO_LETTERS = "ăâîșțĂÂÎȘȚ"


def english_words(text: str) -> set[str]:
    toks = re.findall(r"[^\W\d_][\w'’-]*", text)  # unicode words: "trăită" must not yield "it"
    return {t.lower() for t in toks if t.lower() in ENGLISH}


@pytest.fixture(scope="module")
def ro(env: Env) -> dict:
    c = env.create_campaign(song_title="Lumini de neon", artist_name="Ana Pop", genre="pop", language="ro",
                            desired_video_count=3, lyrics=LYRICS_RO,
                            objective="Mai multe salvări și distribuiri pentru single",
                            audience_notes="tineri din orașe mari care ies seara")
    assert env.upload(c["id"]).status_code == 201
    job = env.run(c["id"], quality="preview")
    assert job["status"] == "SUCCEEDED", job
    concepts = env.get(f"campaigns/{c['id']}/concepts")
    analysis = env.get(f"campaigns/{c['id']}/analysis")
    videos = env.get(f"campaigns/{c['id']}/videos")
    assert concepts.status_code == analysis.status_code == videos.status_code == 200
    return {"campaign": c, "concepts": concepts.json(), "analysis": analysis.json(), "videos": videos.json()}


def test_contracts_validate(ro):
    ConceptsOut.model_validate(ro["concepts"])
    AnalysisOut.model_validate(ro["analysis"])
    for v in ro["videos"]["items"]:
        VideoOut.model_validate(v)
        assert v["status"] == "READY", v
    assert len(ro["concepts"]["concepts"]) == 3


def _user_facing(concept: dict) -> dict[str, str]:
    fields = {"title": concept["title"], "opening_hook": concept["opening_hook"], "caption": concept["caption"],
              "objective": concept["objective"], "justification": concept["justification"],
              "visual_direction": concept["visual_direction"]}
    for s in concept["scenes"]:
        fields[f"scene{s['index']}.description"] = s["description"]
        if s.get("on_screen_text"):
            fields[f"scene{s['index']}.on_screen_text"] = s["on_screen_text"]
    for i, o in enumerate(concept["palette_options"]):
        fields[f"palette{i}.rationale"] = o["rationale"]
    for i, r in enumerate(concept["asset_requirements"]):
        fields[f"asset_requirements{i}"] = r
    return fields


def _without_user_text(text: str, also: tuple[str, ...] = ()) -> str:
    # the song title / artist / lyric lines the user wrote may legitimately be quoted
    for s in ("Lumini de neon", "Ana Pop", *[ln for ln in LYRICS_RO.splitlines() if ln.strip()], *also):
        text = text.replace(s, " ")
    return text


# The lyric heuristics label Romanian lyrics with ENGLISH theme names; those leak into Romanian copy (Q-204,
# strict xfail below). The other checks remove exactly these labels so they keep testing everything else.
THEME_LABELS = tuple(analyze_lyrics(LYRICS_RO).themes)


def test_no_english_leftovers_in_copy(ro):
    problems = []
    for c in ro["concepts"]["concepts"]:
        for name, text in _user_facing(c).items():
            found = english_words(_without_user_text(text, THEME_LABELS))
            if found:
                problems.append((c["format_id"], name, sorted(found), text))
    assert not problems, problems


@pytest.fixture(scope="module")
def all_formats(env: Env, ro) -> list:
    """Every content format rendered in Romanian by the creative engine for this campaign (deterministic)."""
    from soundseed_contracts.models import CampaignBrief, MusicAnalysisResult

    an = MusicAnalysisResult.model_validate(ro["analysis"]["result"])
    brief = CampaignBrief(song_title="Lumini de neon", artist_name="Ana Pop", genre="pop", language="ro",
                          lyrics=LYRICS_RO, audience_notes="tineri din orașe mari care ies seara")
    eng = env.engines.creative
    aud = eng.generate_audiences(brief, an)
    got: list = []
    n_formats = len(env.get("formats").json())
    while len(got) < n_formats:
        k = min(5, n_formats - len(got))
        got += eng.generate_concepts(brief, an, an.segments, aud, k, avoid=got)
    assert len({c.format_id for c in got}) == n_formats
    return [c.model_dump(mode="json") for c in got]


def test_all_formats_romanian_without_english_leftovers(all_formats):
    problems = []
    for c in all_formats:
        for name, text in _user_facing(c).items():
            found = english_words(_without_user_text(text, THEME_LABELS))
            if found:
                problems.append((c["format_id"], name, sorted(found), text))
    assert not problems, problems
    assert not any(ch in str(all_formats) for ch in CEDILLA)


# Q-204 fixed by creative-4 (round 9); strict-xfail marker removed by the manager
def test_q204_lyric_themes_never_leak_english_into_romanian_copy(all_formats, ro):
    leaks = [(c["format_id"], name, text) for c in all_formats for name, text in _user_facing(c).items()
             if any(label in text for label in THEME_LABELS)]
    leaks += [("audience", a["label"], a["rationale"]) for a in ro["concepts"]["audiences"]
              if any(label in a["rationale"] for label in THEME_LABELS)]
    assert not leaks, leaks


def test_on_screen_text_and_titles_are_romanian(ro):
    concepts = ro["concepts"]["concepts"]
    # the most visible strings: each concept title/hook/caption, together, carry Romanian letters
    for c in concepts:
        visible = " ".join([c["title"], c["opening_hook"], c["caption"]] +
                           [s["on_screen_text"] or "" for s in c["scenes"]])
        assert any(ch in visible for ch in RO_LETTERS), (c["format_id"], visible)
        assert c["recommended_platform"]
        for h in c["hashtags"]:
            assert h.isascii(), h  # hashtags are ASCII by design (search-friendly)
            assert h.lower().lstrip("#") not in ENGLISH, h


def test_comma_below_never_cedilla(ro):
    blob = str(ro["concepts"])
    assert not any(ch in blob for ch in CEDILLA), [ch for ch in CEDILLA if ch in blob]
    assert "ș" in blob or "ț" in blob


def test_audiences_are_romanian(ro):
    for a in ro["concepts"]["audiences"]:
        text = " ".join([a["label"], a["rationale"], *a["interests"], *a["emotional_motivations"]])
        assert not english_words(_without_user_text(text, THEME_LABELS)), (english_words(text), text[:160])
        assert any(ch in text for ch in RO_LETTERS)
        assert a["is_hypothesis"] is True


def test_honesty_wording_in_romanian(ro):
    for c in ro["concepts"]["concepts"]:
        j = c["justification"].lower()
        assert "predicți" in j or "estimare" in j or "ipotez" in j, j
        for bad in ("viral garantat", "garantat", "milioane de vizualizări", "generat de ai", "inteligență artificială"):
            assert bad not in j


def test_lyrics_language_detected_ro_through_the_api(ro):
    ly = ro["analysis"]["result"]["lyrics"]
    assert ly is not None and ly["language"] == "ro", ly


def test_lyrics_language_without_diacritics_through_the_api(env: Env):
    c = env.analyzed_campaign(song_title="Fara diacritice", lyrics=strip_diacritics(LYRICS_RO))
    ly = env.get(f"campaigns/{c['id']}/analysis").json()["result"]["lyrics"]
    assert ly["language"] == "ro", ly


OWN_RO = [
    "Mi-e dor de tine în fiecare seară\nși nu mai pot să dorm fără tine",
    "Vino înapoi, că totul e pustiu\nCasa noastră tace, eu tot aici sunt",
    "Pe strada noastră plouă iar\nȘi tu nu ești, și eu aștept",
    "Hai să fugim din oraș la mare\nSă ne prindă soarele dimineața",
]
OWN_OTHER = {
    "en": "I keep the lights on for you tonight\nand I wait until the morning comes",
    "es": "Te espero en la playa cuando cae la noche\ny no quiero volver a casa sin ti",
    "it": "Ti aspetto sulla spiaggia quando scende la notte\ne non voglio tornare a casa senza di te",
    "fr": "Je t'attends sur la plage quand tombe la nuit\net je ne veux pas rentrer sans toi",
}


@pytest.mark.parametrize("text", OWN_RO)
def test_guess_language_ro_with_and_without_diacritics(text):
    assert guess_language(tokenize(text)) == "ro"
    assert guess_language(tokenize(strip_diacritics(text))) == "ro", strip_diacritics(text)
    cedilla = text.replace("ș", "ş").replace("ț", "ţ").replace("Ș", "Ş").replace("Ț", "Ţ")
    assert guess_language(tokenize(cedilla)) == "ro"
    la = analyze_lyrics(strip_diacritics(text))
    assert la is not None and la.language == "ro"


@pytest.mark.parametrize("lang,text", list(OWN_OTHER.items()))
def test_other_languages_are_not_taken_for_romanian(lang, text):
    got = guess_language(tokenize(text))
    assert got != "ro", (lang, got)
    assert got in (lang, "und"), (lang, got)


def test_rendered_video_text_is_the_romanian_copy(env: Env, ro, tmp_path):
    """The on-screen text in the storyboard is what is burned in: the backend stores the concept version used;
    the video must reference the current concept version (no stale English draft)."""
    by_id = {c["id"]: c for c in ro["concepts"]["concepts"]}
    for v in ro["videos"]["items"]:
        assert v["concept_id"] in by_id
        assert v["concept_version"] == by_id[v["concept_id"]]["version"]
