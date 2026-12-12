"""Romanian lyric heuristics: spellings, language guess, themes/tones, memorable phrases.

All sample lines were written for these tests (not taken from published songs)."""
from __future__ import annotations

import unicodedata

import pytest
from app.services.music.lyrics import (
    analyze_lyrics,
    canon,
    fold,
    guess_language,
    line_key,
    tokenize,
)

RO_COMMA = "Și inima îmi bate tare când ești lângă mine\nNu pleca, rămâi cu mine în noaptea asta"
RO_CEDILLA = RO_COMMA.replace("ș", "ş").replace("Ș", "Ş").replace("ț", "ţ")
RO_PLAIN = "".join(ch for ch in unicodedata.normalize("NFKD", RO_COMMA) if not unicodedata.combining(ch))


def test_normalisation_helpers():
    assert canon("Şi ţie") == "și ție"
    assert fold("ȘI ŢIE ÎȚI") == "si tie iti"
    assert fold("cœur Straße") == "coeur strasse"
    assert line_key("Și te iubesc!") == line_key("si te IUBESC") == line_key("Şi  te iubesc...")
    # decomposed input (s + combining comma below) stays one word
    assert tokenize(unicodedata.normalize("NFD", "Știu că ești")) == ["știu", "că", "ești"]


@pytest.mark.parametrize("text", [RO_COMMA, RO_CEDILLA, RO_PLAIN])
def test_romanian_in_every_spelling(text):
    assert analyze_lyrics(text).language == "ro"


@pytest.mark.parametrize("text,lang", [
    ("Te iubesc, nu pleca", "ro"),
    ("Si te iubesc mai mult", "ro"),
    ("Dor de tine noaptea", "ro"),
    ("Vreau sa dansez cu tine in noaptea asta", "ro"),
    ("Ti amo, non lasciarmi mai", "it"),
    ("Il mio cuore batte per te", "it"),
    ("Te quiero, no me dejes nunca", "es"),
    ("Mi corazón late por ti", "es"),
    ("Mon cœur bat pour toi", "fr"),
    ("Je suis avec toi dans la nuit", "fr"),
    ("Ich liebe dich und du bist mir", "de"),
    ("Oh baby I love you tonight", "en"),
])
def test_short_text_language_guess(text, lang):
    assert guess_language(tokenize(text)) == lang


def test_ambiguous_short_text_stays_undetermined():
    assert guess_language(tokenize("Tu es ma vie")) == "und"  # es/fr/ro all plausible
    assert guess_language(tokenize("la la")) == "und"


def test_romanian_themes_and_tones():
    text = (
        "Te iubesc și inima mea e a ta\n"
        "Lacrimi pe obraz, sunt singură în oraș\n"
        "Dansăm pe străzi toată noaptea\n"
        "Mi-e dor de tine, îmi amintesc de vara noastră\n"
        "Te iubesc și inima mea e a ta\n"
    )
    la = analyze_lyrics(text)
    assert la.language == "ro"
    assert "love" in la.themes
    for theme in ("heartbreak", "city life", "nostalgia"):
        assert theme in la.themes
    assert "romantic" in la.emotional_tone and "melancholic" in la.emotional_tone


def test_romanian_lexicon_works_without_diacritics():
    plain = "Te iubesc si inima mea e a ta\nLacrimi pe obraz, sunt singura in oras\nOrasul doarme"
    la = analyze_lyrics(plain)
    assert "love" in la.themes and "romantic" in la.emotional_tone and "melancholic" in la.emotional_tone


def test_romanian_refrain_detected_across_spellings_and_quoted_as_written():
    text = (
        "Și te iubesc, rămâi aici\n"
        "Un vers despre drum și ploaie\n"
        "Şi te iubesc, rămâi aici\n"
        "si te iubesc ramai aici!\n"
        "Hai!\n"
    )
    la = analyze_lyrics(text)
    assert la.memorable_phrases[0] == "Și te iubesc, rămâi aici"  # first spelling the user wrote
    assert "Hai!" in la.memorable_phrases
    assert sum("iubesc" in p for p in la.memorable_phrases) == 1  # spellings are not separate phrases
    assert any("refrain" in o for o in la.narrative_opportunities)


def test_prefix_lexicon_entries_do_not_fire_on_other_languages():
    # French "dans" and English "vision"/"dragon" must not count as Romanian dance/dream/love words
    la = analyze_lyrics("Je marche dans la ville\nla vision du dragon dans la rue\ndans la nuit")
    assert "love" not in la.themes and "ambition & success" not in la.themes


def test_other_languages_keep_their_results():
    en = analyze_lyrics("Dancing in the city lights tonight\nDancing in the city lights tonight\nTears in the rain")
    assert en.language == "en" and en.memorable_phrases[0] == "Dancing in the city lights tonight"
    es = analyze_lyrics("Quiero estar contigo, mi amor, en la noche\ncon lágrimas en el corazón")
    assert es.language == "es" and "love" in es.themes
