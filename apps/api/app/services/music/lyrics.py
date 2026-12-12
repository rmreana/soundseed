"""Deterministic lyric heuristics (no model, no network).

Lyrics are untrusted user text. They are only tokenised, counted and quoted back as data; nothing in
them is interpreted, executed or used to choose files, URLs or tools.

Languages: en, es, fr, de, it and ro. Romanian text appears in three spellings in the wild: the
standard comma-below letters (ș ț), the legacy cedilla letters (ş ţ) and no diacritics at all (common
when typing on phones). All three are treated as the same word: tokens are compared after
`canon()` (cedilla → comma-below, curly apostrophe → ') and, with a lower weight, after `fold()`
(all diacritics removed).
"""
from __future__ import annotations

import re
import unicodedata
from collections import Counter

from soundseed_contracts.models import MAX_LYRICS_CHARS, LyricsAnalysis

# ---- normalisation -------------------------------------------------------------------------------
_CANON = str.maketrans({"ş": "ș", "Ş": "Ș", "ţ": "ț", "Ţ": "Ț", "’": "'", "‘": "'", "ʼ": "'"})
_FOLD_EXTRA = str.maketrans({"ß": "ss", "œ": "oe", "æ": "ae", "ø": "o", "đ": "d", "ł": "l", "ı": "i"})


def canon(s: str) -> str:
    """NFC, lower-case, Romanian cedilla letters → comma-below, curly apostrophes → '."""
    return unicodedata.normalize("NFC", s).translate(_CANON).lower()


def fold(s: str) -> str:
    """Lower-case and strip every diacritic ("Ș", "ş", "s" → "s"; "inimă" → "inima"; "cœur" → "coeur")."""
    s = unicodedata.normalize("NFKD", s.lower())
    s = "".join(ch for ch in s if not unicodedata.combining(ch))
    return s.translate(_FOLD_EXTRA).translate(_CANON)


# ---- language guess ------------------------------------------------------------------------------
# Function words per language, in their standard spelling (Romanian with comma-below letters).
STOPWORDS: dict[str, set[str]] = {
    "en": {"the", "and", "you", "i", "to", "a", "of", "in", "my", "me", "it", "is", "that", "on", "for", "your", "we", "be", "with", "this", "all", "no", "not", "are", "just", "don't", "can", "what", "so", "but", "was", "when", "like", "love", "know", "oh", "yeah", "it's", "i'm"},
    "es": {"el", "la", "de", "que", "y", "en", "un", "una", "los", "las", "por", "con", "para", "mi", "tu", "te", "me", "lo", "se", "no", "es", "como", "pero", "más", "yo", "amor", "qué", "cuando", "si", "al", "del", "sin", "quiero", "ti", "nunca", "nada", "vida", "corazón"},
    "fr": {"le", "la", "les", "de", "et", "un", "une", "je", "tu", "il", "elle", "nous", "vous", "des", "du", "est", "pas", "que", "qui", "dans", "pour", "sur", "mon", "ma", "mes", "ton", "ta", "avec", "ce", "suis", "c'est", "j'ai", "moi", "toi"},
    "de": {"der", "die", "das", "und", "ich", "du", "nicht", "ist", "ein", "eine", "mit", "mich", "dich", "mir", "dir", "auf", "für", "sie", "wir", "es", "zu", "den", "dem", "bin", "auch", "noch", "wie", "was", "nur"},
    # Italian is listed so that Romanian is not mistaken for it (and vice versa) on short texts.
    "it": {"il", "lo", "gli", "di", "che", "e", "è", "non", "per", "una", "sono", "mi", "ti", "ci", "con", "del", "della", "nel", "nella", "ma", "come", "più", "io", "questo", "quando", "sei", "anche", "perché", "mio", "mia", "tuo", "tua", "amore", "cuore", "voglio", "ancora", "mai", "sempre", "notte", "solo"},
    "ro": {"și", "să", "nu", "în", "eu", "tu", "el", "ea", "noi", "voi", "ei", "că", "de", "la", "pe", "cu", "mai", "din", "ce", "un", "o", "este", "e", "sunt", "ești", "mă", "te", "îmi", "îți", "mi", "ți", "mea", "meu", "tău", "ta", "mele", "pentru", "dar", "sau", "când", "cum", "unde", "acum", "tot", "toată", "fără", "asta", "doar", "încă", "iar", "dacă", "care", "într", "dintr", "după", "vreau", "am", "ai", "avem", "fi", "va", "nici", "lângă", "inima", "iubire", "tine", "mine", "ție", "mie", "mult", "foarte", "iubesc", "dor", "noastră", "nostru"},
}

# Letters that (among the supported languages) only one language uses: a strong cue on short texts.
_CHAR_CUES: dict[str, tuple[str, float]] = {
    "ă": ("ro", 1.0), "ș": ("ro", 1.0), "ț": ("ro", 1.0),
    "ñ": ("es", 1.0), "¿": ("es", 1.0), "¡": ("es", 1.0),
    "ß": ("de", 1.0), "ä": ("de", 1.0), "ö": ("de", 1.0),
    "ç": ("fr", 0.5), "œ": ("fr", 0.5), "ê": ("fr", 0.5),
    "á": ("es", 0.5), "ó": ("es", 0.5), "í": ("es", 0.5), "ú": ("es", 0.5),
}
_STOP_EXACT = {lang: {canon(w) for w in ws} for lang, ws in STOPWORDS.items()}
_STOP_FOLDED = {lang: {fold(w) for w in ws} for lang, ws in STOPWORDS.items()}


def language_scores(tokens: list[str]) -> dict[str, float]:
    """Evidence per language: 1 per exact stop word, 0.5 per stop word matched only without
    diacritics (e.g. Romanian typed as "si", "sa", "in"), plus language-specific letters."""
    scores = dict.fromkeys(STOPWORDS, 0.0)
    for raw in tokens:
        t = canon(raw)
        f = fold(t)
        for lang in STOPWORDS:
            if t in _STOP_EXACT[lang]:
                scores[lang] += 1.0
            elif f in _STOP_FOLDED[lang]:
                scores[lang] += 0.5
        cued: set[str] = set()
        for ch in t:
            cue = _CHAR_CUES.get(ch)
            if cue and cue[0] not in cued:  # at most one cue per token and language
                cued.add(cue[0])
                scores[cue[0]] += cue[1]
    return scores


def guess_language(tokens: list[str]) -> str:
    if len(tokens) < 3:
        return "und"
    ranked = sorted(language_scores(tokens).items(), key=lambda kv: (-kv[1], kv[0]))
    (best, n1), (_, n2) = ranked[0], ranked[1]
    if n1 >= 2 and n1 >= 0.08 * len(tokens) and n1 > 1.25 * n2:
        return best
    return "und"


# ---- theme and tone lexicons ---------------------------------------------------------------------
# Entries ending in "*" are prefixes (used for heavily inflected Romanian stems; kept ≥ 4 letters and
# chosen not to collide with en/es/fr/de words). Matching is diacritics-insensitive (see `fold`).
THEMES: dict[str, set[str]] = {
    "love": {"love", "lover", "kiss", "baby", "darling", "amor", "amour", "liebe", "iubire", "heart",
             "corazón", "cœur", "herz", "besos", "beso", "bisou",
             "iubi*", "iubesc", "dragoste*", "drag", "dragă", "sărut*", "inim*"},
    "heartbreak": {"goodbye", "tears", "cry", "broken", "alone", "lonely", "lost", "leave", "left", "gone",
                   "lágrimas", "llorar", "larmes", "pleurer", "tränen", "allein",
                   "lacrim*", "plâng*", "singur*", "despărț*", "pierdut*", "plecat*", "adio"},
    "party & nightlife": {"party", "dance", "dancing", "club", "night", "tonight", "drink", "lights", "fiesta",
                          "bailar", "fête", "danser", "tanzen",
                          "petrecere*", "dansez", "dansăm", "dansează", "dansul", "noapte*", "lumini*", "chef"},
    "freedom": {"free", "freedom", "fly", "run", "running", "escape", "wild", "road", "away",
                "libertad", "liberté", "freiheit",
                "liber", "liberă", "libertate*", "zbor*", "zbura*", "fugi", "fugim", "drumul", "departe"},
    "ambition & success": {"dream", "dreams", "gold", "money", "win", "top", "rise", "soundseed", "dollar", "crown",
                           "sueño", "rêve", "traum",
                           "vis", "visul", "visuri*", "visez", "aur", "bani", "câștig*", "succes*", "coroan*"},
    "nostalgia": {"remember", "memories", "yesterday", "used", "young", "summer", "back", "old",
                  "recuerdo", "souvenir", "erinnerung",
                  "amintir*", "dor", "dorul", "ieri", "copilări*", "vara", "vară", "tinerețe*"},
    "resilience": {"fall", "stand", "strong", "fight", "never", "survive", "again", "hold", "pain",
                   "puternic*", "lupt*", "niciodată", "rezist*", "durere*", "ridic*", "cad"},
    "city life": {"city", "street", "streets", "neon", "window", "downtown", "lights", "train",
                  "ciudad", "ville", "stadt",
                  "oraș*", "strad*", "străzi*", "fereastr*", "trenul", "blocuri*", "cartier*"},
    "self-confidence": {"myself", "shine", "queen", "king", "boss", "power", "loud",
                        "regin*", "rege", "putere*", "strălucesc", "strălucire*"},
    "friendship & togetherness": {"friends", "together", "we", "us", "everybody", "crowd", "hands",
                                  "amigos", "amis", "freunde",
                                  "prieten*", "împreună", "toți", "mulțime*", "frați"},
}

TONES: dict[str, set[str]] = {
    "joyful": {"happy", "smile", "laugh", "sun", "sunshine", "fun", "party", "dance", "alive",
               "fericit*", "zâmb*", "râd", "râdem", "soarel*", "distracți*", "bucuri*"},
    "melancholic": {"sad", "tears", "cry", "alone", "lonely", "empty", "cold", "rain", "stranger",
                    "trist*", "lacrim*", "plâng*", "singur*", "rece", "ploai*", "gol"},
    "romantic": {"love", "kiss", "baby", "darling", "heart", "touch", "hold",
                 "iubi*", "sărut*", "drag", "dragă", "dragoste*", "inim*", "atingere*"},
    "defiant": {"never", "fight", "won't", "can't", "loud", "scream", "rise",
                "niciodată", "lupt*", "strig*", "rebel*"},
    "hopeful": {"tomorrow", "dream", "hope", "morning", "light", "new", "believe",
                "mâine", "speranț*", "dimineaț*", "lumina", "lumină", "cred", "visez"},
    "urgent": {"now", "time", "fast", "running", "heartbeat", "tonight", "once",
               "acum", "repede", "timpul", "grăbi*"},
    "nostalgic": {"remember", "used", "memories", "yesterday", "back",
                  "amintir*", "dor", "dorul", "ieri"},
}


class _Lexicon:
    def __init__(self, words: set[str]):
        self.exact = {fold(w) for w in words if not w.endswith("*")}
        self.prefixes = tuple(fold(w[:-1]) for w in words if w.endswith("*"))

    def __contains__(self, folded_token: str) -> bool:
        return folded_token in self.exact or (bool(self.prefixes) and folded_token.startswith(self.prefixes))


_THEME_LEX = {k: _Lexicon(v) for k, v in THEMES.items()}
_TONE_LEX = {k: _Lexicon(v) for k, v in TONES.items()}

# ---- text helpers --------------------------------------------------------------------------------
_WORD_RE = re.compile(r"[^\W\d_]+(?:['’][^\W\d_]+)?", re.UNICODE)
_LINE_PUNCT_RE = re.compile(r"[^\w\s']+", re.UNICODE)


def tokenize(text: str) -> list[str]:
    """Word tokens of `text` (NFC first, so decomposed diacritics stay inside the word), lower-cased."""
    return [canon(t) for t in _WORD_RE.findall(unicodedata.normalize("NFC", text))]


def line_key(line: str) -> str:
    """Spelling-insensitive identity of a line (case, diacritics, cedilla/comma, punctuation)."""
    return " ".join(_LINE_PUNCT_RE.sub(" ", fold(line)).split())


def clean_line(line: str) -> str:
    """NFC, drop control/format characters (incl. bidi overrides), collapse whitespace."""
    s = unicodedata.normalize("NFC", line)
    s = "".join(ch for ch in s if unicodedata.category(ch)[0] != "C" or ch == "\t")
    return re.sub(r"\s+", " ", s).strip()


_clean_line = clean_line  # backwards-compatible private name


def _quote(s: str, n: int = 120) -> str:
    return s if len(s) <= n else s[: n - 1].rstrip() + "…"


def analyze_lyrics(text: str) -> LyricsAnalysis | None:
    text = (text or "")[:MAX_LYRICS_CHARS]
    lines = [ln for ln in (clean_line(x) for x in text.splitlines()) if ln]
    if not lines:
        return None
    tokens = tokenize(" ".join(lines))
    folded = Counter(fold(t) for t in tokens)
    language = guess_language(tokens)

    def rank(lex: dict[str, _Lexicon], min_hits: int) -> list[str]:
        scored = [(sum(c for tok, c in folded.items() if tok in words), name) for name, words in lex.items()]
        return [name for sc, name in sorted(scored, key=lambda x: (-x[0], x[1])) if sc >= min_hits]

    themes = rank(_THEME_LEX, 2)[:5]
    tones = rank(_TONE_LEX, 1)[:4] or ["neutral"]

    # Repetition is judged on a spelling-insensitive key, so "Și te iubesc", "Şi te iubesc" and
    # "si te iubesc!" are the same refrain; the first spelling the user wrote is quoted back.
    keyed = [(line_key(ln), ln) for ln in lines]
    keyed = [(k, ln) for k, ln in keyed if k]
    norm = Counter(k for k, _ in keyed)
    first_form: dict[str, str] = {}
    for k, ln in keyed:
        first_form.setdefault(k, ln)
    repeated = [k for k, c in sorted(norm.items(), key=lambda kv: (-kv[1], kv[0])) if c >= 2]
    phrases: list[str] = [_quote(first_form[r]) for r in repeated]
    for k, ln in keyed:  # then short punchy lines (exclamations or ≤ 4 words)
        if len(phrases) >= 10:
            break
        n_words = len(ln.split())
        quoted = _quote(first_form[k])
        if 1 <= n_words <= 6 and quoted not in phrases and (ln.endswith("!") or n_words <= 4):
            phrases.append(quoted)
    phrases = phrases[:10]

    opportunities: list[str] = []
    if phrases:
        opportunities.append(f'Put the line "{_quote(phrases[0], 80)}" on screen as the hook text.')
    for th in themes[:3]:
        opportunities.append(f"Build a short visual story around the {th} theme found in the lyrics.")
    if tones and tones[0] != "neutral":
        opportunities.append(f"Match pacing and colour to the {tones[0]} tone of the words.")
    if repeated:
        opportunities.append("Cut on the repeated lines so the visual beat matches the lyrical refrain.")
    if not opportunities:
        opportunities.append("Use the lyrics as on-screen captions synced to the chosen excerpt.")

    return LyricsAnalysis(
        language=language,
        themes=themes,
        emotional_tone=tones,
        memorable_phrases=phrases,
        narrative_opportunities=opportunities[:10],
        source="manual",
        method="heuristic",
    )
