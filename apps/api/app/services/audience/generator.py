"""Deterministic audience-hypothesis generation (provider `demo-templates`).

Picks 2-4 archetypes whose music use matches the song's traits (moods, energy, genre, lyric content,
the brief's audience notes) and phrases each as a hypothesis. Rationales describe the *song* and never
contain numbers, percentages or claims of measured audience data.
"""
from __future__ import annotations

import random

from soundseed_contracts.enums import GenerationMode, Platform
from soundseed_contracts.models import AudienceHypothesis, ContentFormat, new_id

from ..creative.text import clean, with_article
from ..creative.traits import ENERGY_RO, MOOD_RO, TEMPO_RO, SongContext
from .archetypes import ARCHETYPES, ARCHETYPES_RO, Archetype

MIN_AUDIENCES = 2
MAX_AUDIENCES = 4
MAX_SUITABLE_FORMATS = 6


def _score(a: Archetype, ctx: SongContext, rng: random.Random) -> float:
    s = 0.0
    for i, mood in enumerate(ctx.moods):
        if mood in a.moods:
            s += 3.0 if i == 0 else 2.0
    if ctx.energy_level in a.energy:
        s += 1.5
    genre = ctx.genre.lower()
    if genre and any(w in genre for w in a.genre_words):
        s += 2.0
    if ctx.notes and any(w in ctx.notes for w in a.note_words):
        s += 3.0
    if a.needs_lyrics:
        s += 1.0 if ctx.has_lyrics else -6.0
    return s + rng.random() * 0.75  # seeded tie-break so regeneration can vary


def _format_fit(fmt: ContentFormat, a: Archetype, ctx: SongContext) -> float:
    traits = set(fmt.audience_traits)
    s = 2.0 * len(traits & set(a.format_traits))
    s += sum(1.0 for m in ctx.moods if m in fmt.compatible_moods)
    return s


def suitable_formats(a: Archetype, formats: list[ContentFormat], ctx: SongContext) -> list[str]:
    ranked = sorted(formats, key=lambda f: (-_format_fit(f, a, ctx), f.id))
    picked = [f.id for f in ranked if set(f.audience_traits) & set(a.format_traits)][:MAX_SUITABLE_FORMATS]
    return picked or [ranked[0].id]


def _platforms(a: Archetype, ctx: SongContext) -> list[Platform]:
    targets = [Platform(p) for p in ctx.platforms] or [Platform.TIKTOK]
    preferred = [p for p in a.platforms if p in targets]
    rest = [p for p in targets if p not in preferred]
    return (preferred + rest)[:3]


def _rationale(a: Archetype, ctx: SongContext) -> str:
    mood_phrase = " and ".join(ctx.moods[:2])
    genre = f" {ctx.genre}" if ctx.genre else ""
    theme = f", with lyrics about {ctx.themes[0]}" if ctx.has_lyrics and ctx.themes else ""
    text = (
        f"'{ctx.title}' by {ctx.artist} is {with_article(ctx.tempo)}, {ctx.energy_level}-energy{genre} track "
        f"with {with_article(mood_phrase)} feel{theme}. That lines up with a listener who {a.why}. "
        "This is a hypothesis to test, not measured audience data."
    )
    return clean(text, 500)


def _rationale_ro(a: Archetype, ctx: SongContext) -> str:
    ro = ARCHETYPES_RO[a.key]
    moods = " și ".join(MOOD_RO.get(m, m) for m in ctx.moods[:2])
    genre = f" de {ctx.genre}" if ctx.genre else ""
    theme = f", cu versuri despre {ctx.themes_ro[0]}" if ctx.has_lyrics and ctx.themes_ro else ""
    text = (
        f"„{ctx.title}” de {ctx.artist} este o piesă{genre} cu tempo {TEMPO_RO.get(ctx.tempo, ctx.tempo)} și "
        f"{ENERGY_RO.get(ctx.energy_level, ctx.energy_level)}, cu o stare de {moods}{theme}. Asta se potrivește cu "
        f"un ascultător care {ro.why}. Este o ipoteză de testat, nu date măsurate despre public."
    )
    return clean(text, 500)


def generate_audiences(ctx: SongContext, formats: list[ContentFormat], count: int, rng: random.Random) -> list[AudienceHypothesis]:
    count = max(MIN_AUDIENCES, min(MAX_AUDIENCES, count))
    ranked = sorted(ARCHETYPES, key=lambda a: -_score(a, ctx, rng))
    chosen: list[Archetype] = []
    for a in ranked:
        # keep the set diverse: skip archetypes that would share most of their format traits
        if any(len(set(a.format_traits) & set(c.format_traits)) >= 2 for c in chosen):
            continue
        chosen.append(a)
        if len(chosen) == count:
            break
    for a in ranked:  # fill up if diversity filtering left us short
        if len(chosen) == count:
            break
        if a not in chosen:
            chosen.append(a)
    out = []
    for a in chosen:
        ro = ARCHETYPES_RO.get(a.key) if ctx.is_ro else None
        out.append(
            AudienceHypothesis(
                id=new_id(),
                label=ro.label if ro else a.label,
                interests=list(ro.interests if ro else a.interests),
                emotional_motivations=list(ro.motivations if ro else a.motivations),
                suitable_format_ids=suitable_formats(a, formats, ctx),
                recommended_platforms=_platforms(a, ctx),
                rationale=_rationale_ro(a, ctx) if ro else _rationale(a, ctx),
                is_hypothesis=True,
                generation_mode=GenerationMode.DEMO_TEMPLATE,
            )
        )
    return out
