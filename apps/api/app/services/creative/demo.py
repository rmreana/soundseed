"""Deterministic `demo-templates` concept generator.

Output is labeled `GenerationMode.DEMO_TEMPLATE` / provider `demo-templates`. It is reproducible for the
same inputs (seeded RNG) and differs on regeneration because the seed includes the `avoid` set and
avoided formats are excluded.
"""
from __future__ import annotations

import random
from collections import Counter

from soundseed_contracts.engines import EngineError
from soundseed_contracts.enums import GenerationMode, Platform, TransitionIn
from soundseed_contracts.models import (
    AudienceHypothesis,
    CreativeConcept,
    SegmentCandidate,
    StoryboardScene,
    new_id,
)

from .library import FormatEntry, scene_text_alternatives
from .palette import describe, palette_options
from .storyboard import scene_boundaries, scene_count, storyboard_total
from .text import build_hashtags, can_render, clean, render, tag_word, with_article
from .traits import ENERGY_RO, TEMPO_RO, SongContext, stable_seed

DEMO_PROVIDER = "demo-templates"
_FALLBACK_TAGS = ("newmusic", "music", "songoftheday")
_FALLBACK_TAGS_RO = ("muzicanoua", "muzica", "melodiazilei")
SEGMENT_RO = {
    "CHORUS": "refren", "VERSE": "strofă", "HOOK": "hook", "DROP": "drop", "BUILD_UP": "crescendo",
    "BRIDGE": "bridge", "INTRO": "intro", "OUTRO": "outro", "CUSTOM": "fragmentul ales",
}


def _format_score(entry: FormatEntry, audience: AudienceHypothesis, ctx: SongContext, rng: random.Random) -> float:
    f, d = entry.format, entry.demo
    s = 0.0
    for i, mood in enumerate(ctx.moods):
        if mood in f.compatible_moods:
            s += 3.0 if i == 0 else 1.5
    if ctx.energy_level in d.energy_levels:
        s += 2.0
    if f.id in audience.suitable_format_ids:
        s += 3.0
    if "lyrics" in f.audience_traits and not ctx.has_lyrics:
        s -= 3.0
    if ctx.notes:
        words = {w for w in f.id.split("-") if len(w) > 3} | {w.lower() for w in f.name.split() if len(w) > 3}
        if any(w in ctx.notes for w in words):
            s += 3.0
    return s + rng.random() * 1.5


def _pick_segment(entry: FormatEntry, segments: list[SegmentCandidate], used: Counter) -> SegmentCandidate:
    preferred = entry.demo.preferred_segments

    def key(seg: SegmentCandidate):
        pref_rank = preferred.index(seg.segment_type) if seg.segment_type in preferred else len(preferred)
        return (used[seg.id], pref_rank, -seg.score, seg.start_s)

    return min(segments, key=key)


def _choose(templates: list[str], values: dict[str, str], rng: random.Random) -> str:
    """Pick a template whose placeholders all have values."""
    usable = [t for t in templates if can_render(t, values)]
    return rng.choice(usable or templates)


def _platform(audience: AudienceHypothesis, ctx: SongContext, slot: int) -> Platform:
    targets = [Platform(p) for p in ctx.platforms] or [Platform.TIKTOK]
    for p in audience.recommended_platforms:
        if p in targets:
            # spread across targets when the audience fits several of them
            fits = [q for q in audience.recommended_platforms if q in targets]
            return fits[slot % len(fits)]
    return targets[slot % len(targets)]


def scene_text_index(k: int, n: int, available: int) -> int | None:
    """Map scene k of n onto an index of `scene_texts` (length `available`): 0 is the hook, the last
    scene gets the closing card, middle scenes spread evenly over the middle entries (each used once)."""
    if k == 0 or available < 2:
        return None
    if k == n - 1:
        return available - 1
    middle = available - 2
    if middle <= 0:
        return None
    return 1 + (k - 1) * middle // max(1, n - 2)


def _scene_text(texts: list, k: int, n: int, values: dict[str, str], articles: bool = True) -> str | None:
    idx = scene_text_index(k, n, len(texts))
    if idx is None:
        return None
    for alt in scene_text_alternatives(texts[idx]):
        if can_render(alt, values):
            return render(alt, values, 90, articles=articles) or None
    return None


def build_scenes(entry: FormatEntry, segment: SegmentCandidate, beats: list[float], hook: str,
                 values: dict[str, str], ro_values: dict[str, str] | None = None) -> list[StoryboardScene]:
    """`ro_values` (Romanian mode): scene descriptions and on-screen text come from `entry.ro`; visual
    prompts stay English (`values`) because they drive stock-footage search."""
    f, d = entry.format, entry.demo
    ro = entry.ro if ro_values is not None else None
    structures = ro.scene_structure if ro is not None else f.scene_structure
    texts = ro.scene_texts if ro is not None else d.scene_texts
    text_values = ro_values if ro is not None and ro_values is not None else values
    total = storyboard_total(segment, f.suggested_duration_s[1])
    n = scene_count(len(f.scene_structure), total)
    bounds = scene_boundaries(total, n, beats, segment.start_s)
    scenes = []
    used: set[str] = set()
    for k, (start, end) in enumerate(bounds):
        structure = structures[min(k, len(structures) - 1)]
        prompt = render(d.scene_prompts[k % len(d.scene_prompts)], values, 500)
        text = hook if k == 0 else _scene_text(texts, k, n, text_values, articles=ro is None)
        if k > 0 and text and (text.casefold() == hook.casefold() or text.casefold() in used):
            text = None
        if text:
            used.add(text.casefold())
        scenes.append(
            StoryboardScene(
                index=k,
                start_s=start,
                end_s=end,
                description=clean(structure, 500),
                visual_prompt=prompt,
                on_screen_text=text or None,
                motion=d.motions[k % len(d.motions)],
                transition_in=TransitionIn.CUT if k == 0 else d.transition,
            )
        )
    return scenes


def demo_hashtags(ctx: SongContext, entry: FormatEntry, extra: list[str] | None = None) -> list[str]:
    ro = entry.ro if ctx.is_ro else None
    cands = [tag_word(ctx.title), tag_word(ctx.artist), *(extra or []), *(ro.hashtags if ro else entry.demo.hashtags)]
    if ctx.genre:
        cands.append(tag_word(ctx.genre))
    tags = build_hashtags(cands, 8)
    if len(tags) < 3:
        tags = build_hashtags([*tags, *(_FALLBACK_TAGS_RO if ro else _FALLBACK_TAGS)], 8)
    return tags


class DemoConceptGenerator:
    def __init__(self, library: dict[str, FormatEntry]):
        self._lib = library

    def generate(self, ctx: SongContext, segments: list[SegmentCandidate], audiences: list[AudienceHypothesis],
                 count: int, avoid_formats: set[str], beats: list[float], rng: random.Random) -> list[CreativeConcept]:
        if not segments or not audiences:
            raise EngineError("invalid_request", "Concepts need at least one excerpt and one audience.")
        used_formats = set(avoid_formats)
        seg_use: Counter = Counter()
        offset = rng.randrange(len(audiences))
        out: list[CreativeConcept] = []
        for slot in range(count):
            audience = audiences[(offset + slot) % len(audiences)]
            candidates = [e for fid, e in self._lib.items() if fid not in used_formats]
            if not candidates:
                raise EngineError("no_distinct_concept", "No further distinct content format is available for this campaign.")
            entry = max(candidates, key=lambda e: (_format_score(e, audience, ctx, rng), e.id))
            used_formats.add(entry.id)
            segment = _pick_segment(entry, segments, seg_use)
            seg_use[segment.id] += 1
            out.append(self._concept(ctx, entry, audience, segment, beats, slot, rng))
        return out

    def _concept(self, ctx: SongContext, entry: FormatEntry, audience: AudienceHypothesis, segment: SegmentCandidate,
                 beats: list[float], slot: int, rng: random.Random) -> CreativeConcept:
        f, d = entry.format, entry.demo
        ro = entry.ro if ctx.is_ro else None
        mood = next((m for m in ctx.moods[slot:] + ctx.moods[:slot] if m in f.compatible_moods), ctx.primary_mood)
        theme = ctx.themes[slot % len(ctx.themes)]
        phrase = ctx.phrases[slot % len(ctx.phrases)] if ctx.phrases else ""
        pal = palette_options(ctx.affect, ctx.user_cue, stable_seed(ctx.seed_material, "palette", f.id),
                              "ro" if ro else "en")
        values = {**ctx.values(theme=theme, phrase=phrase, mood=mood), "palette_word": describe(pal.palette)}
        if ro is not None:
            theme_ro = ctx.themes_ro[slot % len(ctx.themes_ro)] if ctx.themes_ro else ""
            vro = {**ctx.values_ro(theme=theme_ro, phrase=phrase, mood=mood), "palette_word": describe(pal.palette, "ro")}
            hook = render(_choose(ro.hooks, vro, rng), vro, 90, articles=False)
            title = render(_choose(ro.titles, vro, rng), vro, 120, articles=False)
            caption = render(_choose(ro.captions, vro, rng), vro, 500, articles=False)
            scenes = build_scenes(entry, segment, beats, hook, values, vro)
            objective, justification = self._ro_rationale(ctx, entry, audience, segment, mood)
            visual_direction = clean(f"{render(ro.visual_direction, vro, articles=False)} Montaj: {ro.editing_style}", 500)
            req_src = [*(render(a, vro, 500, articles=False) for a in ro.asset_requirements), *ro.visual_requirements]
            fallback_title = clean(f"{ro.name}: {ctx.title}", 120)
        else:
            hook = render(_choose(d.hooks, values, rng), values, 90)
            title = render(_choose(d.titles, values, rng), values, 120)
            caption = render(_choose(d.captions, values, rng), values, 500)
            scenes = build_scenes(entry, segment, beats, hook, values)
            seg_label = segment.segment_type.value.lower().replace("_", "-")
            seg_range = f"{segment.start_s:.1f}-{segment.end_s:.1f} s"
            objective = ctx.objective or clean(
                f"Introduce '{ctx.title}' by {ctx.artist} to {audience.label.lower()} with "
                f"{with_article(f.name.lower())} built around the {seg_label} section.", 500)
            justification = clean(
                f"{f.name}: {f.description} It fits the song's {mood} mood and {ctx.tempo}, {ctx.energy_level}-energy feel. "
                f"Excerpt: the {seg_label} ({seg_range}) - {segment.explanation} "
                f"Audience hypothesis: {audience.label}. Hook structure: {f.hook_structure} "
                "This is a heuristic creative rationale, not a prediction of views or engagement.", 2000)
            visual_direction = clean(f"{render(d.visual_direction, values)} Editing: {f.editing_style}", 500)
            req_src = [*(render(a, values, 500) for a in d.asset_requirements), *f.visual_requirements]
            fallback_title = clean(f"{f.name}: {ctx.title}", 120)
        reqs: list[str] = []
        for r in req_src:
            r = clean(r, 500)
            if r and r not in reqs:
                reqs.append(r)
        return CreativeConcept(
            id=new_id(),
            title=title or fallback_title,
            format_id=f.id,
            audience_id=audience.id,
            segment_id=segment.id,
            objective=objective,
            opening_hook=hook,
            justification=justification,
            visual_direction=visual_direction,
            palette=pal.palette,
            palette_options=pal.options,
            palette_choice=pal.choice,
            scenes=scenes,
            caption=caption,
            hashtags=demo_hashtags(ctx, entry),
            recommended_platform=_platform(audience, ctx, slot),
            asset_requirements=reqs[:8],
            generation_mode=GenerationMode.DEMO_TEMPLATE,
            provider=DEMO_PROVIDER,
        )

    @staticmethod
    def _ro_rationale(ctx: SongContext, entry: FormatEntry, audience: AudienceHypothesis, segment: SegmentCandidate,
                      mood: str) -> tuple[str, str]:
        from ..audience.archetypes import label_ro  # local: audience imports creative
        from .traits import MOOD_RO

        ro = entry.ro
        assert ro is not None
        seg_label = SEGMENT_RO.get(segment.segment_type.value, segment.segment_type.value.lower())
        seg_range = f"{segment.start_s:.1f}-{segment.end_s:.1f} s".replace(".", ",")
        aud = label_ro(audience.label)
        objective = ctx.objective or clean(
            f"Prezintă piesa „{ctx.title}” de {ctx.artist} publicului „{aud}” printr-un format "
            f"„{ro.name}” construit în jurul secțiunii {seg_label}.", 500)
        justification = clean(
            f"{ro.name}: {ro.description} Se potrivește cu starea de {MOOD_RO.get(mood, mood)} a piesei și cu "
            f"tempoul {TEMPO_RO.get(ctx.tempo, ctx.tempo)}, cu {ENERGY_RO.get(ctx.energy_level, ctx.energy_level)}. "
            f"Fragment: {seg_label} ({seg_range}). Ipoteză de public: {aud}. Structura hook-ului: {ro.hook_structure} "
            "Aceasta este o justificare creativă euristică, nu o predicție de vizualizări sau de engagement.", 2000)
        return objective, justification
