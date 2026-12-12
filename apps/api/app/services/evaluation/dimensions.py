"""The ten evaluation dimensions. Each scorer is a pure function of the `EvaluationRequest`.

Every score is 0–100 and comes with a one-sentence explanation that cites the measured basis, plus
(when relevant) a specific recommendation. Scores are heuristic creative-quality estimates; they are
not predictions of views, engagement or virality. Constants below are documented assumptions and are
repeated in the campaign report's `assumptions`.
"""
from __future__ import annotations

import bisect
import colorsys
import itertools
import statistics
from dataclasses import dataclass, field

from soundseed_contracts.enums import Platform
from soundseed_contracts.models import CreativeConcept, EvaluationRequest

from .text import HIGH_ENERGY_MOODS, canonical_moods, jaccard, quote, tokens

# ---- documented assumptions ------------------------------------------------------------------------
HOOK_WORDS = (3, 10)  # a hook that reads at a glance
HOOK_READ_WPS = 3.0  # words per second a viewer reads comfortably on a phone
HOOK_DEADLINE_S = 3.0  # the hook should be on screen within the first 3 s
TEXT_MAX_CPS = 15.0  # comfortable on-screen reading speed (characters per second)
TEXT_MAX_LINE = 32  # characters per line that fit a 9:16 frame at legible size
TEXT_MIN_SCENE_S = 1.2  # minimum time a text card should stay up
BEAT_TOLERANCE_S = 0.10  # a cut within 100 ms of a beat counts as on-beat
PLATFORM_WINDOWS: dict[Platform, tuple[float, float]] = {  # editorial assumptions, not platform rules
    Platform.TIKTOK: (9.0, 30.0),
    Platform.INSTAGRAM_REELS: (9.0, 30.0),
    Platform.YOUTUBE_SHORTS: (15.0, 60.0),
}
TARGET_SATURATION = {"high": 0.75, "medium": 0.55, "low": 0.35}
FAST_EDIT_WORDS = {"fast", "quick", "rapid", "snappy", "punchy", "beat", "beats", "on-beat", "cut", "cuts", "hard"}
SLOW_EDIT_WORDS = {"slow", "minimal", "long", "lingering", "gentle", "continuous", "calm", "soft"}

PLATFORM_NAMES = {Platform.TIKTOK: "TikTok", Platform.INSTAGRAM_REELS: "Instagram Reels",
                  Platform.YOUTUBE_SHORTS: "YouTube Shorts"}

LABELS = {
    "hook_clarity": "Hook clarity",
    "audience_relevance": "Audience relevance",
    "music_visual_coherence": "Music and visual coherence",
    "text_readability": "On-screen text readability",
    "pacing": "Pacing",
    "creative_originality": "Creative originality",
    "emotional_consistency": "Emotional consistency",
    "platform_compatibility": "Platform compatibility",
    "technical_quality": "Technical quality",
    "campaign_diversity": "Campaign diversity contribution",
}


@dataclass
class Dim:
    key: str
    score: float
    explanation: str
    method: str = "heuristic"
    strength: str = ""
    weakness: str = ""
    recs: list[str] = field(default_factory=list)

    @property
    def label(self) -> str:
        return LABELS[self.key]


def _c(x: float) -> float:
    return max(0.0, min(1.0, x))


def _pct(x: float) -> float:
    return round(100.0 * _c(x), 1)


def _window_fit(value: float, lo: float, hi: float, slack: float) -> float:
    """1 inside [lo, hi], linearly down to 0 at `slack` outside."""
    if lo <= value <= hi:
        return 1.0
    d = lo - value if value < lo else value - hi
    return _c(1.0 - d / slack)


def _overlap(a: str | None, b: str | None) -> float:
    ta, tb = set(tokens(a)), set(tokens(b))
    if not ta or not tb:
        return 0.0
    return len(ta & tb) / len(ta)


def _beats_in(req: EvaluationRequest) -> list[float]:
    s, e = req.segment.start_s, req.segment.start_s + req.concept.total_duration_s
    return [b for b in req.analysis.beats if s <= b <= e]


def format_energy(req: EvaluationRequest) -> float:
    """0..1 share of the format's compatible moods that are high-energy."""
    moods = canonical_moods(req.content_format.compatible_moods)
    return len(moods & HIGH_ENERGY_MOODS) / len(moods) if moods else 0.5


# ---- 1. hook clarity ---------------------------------------------------------------------------------
def hook_clarity(req: EvaluationRequest) -> Dim:
    c = req.concept
    hook = c.opening_hook
    words = tokens(hook)
    n = len(words)
    lo, hi = HOOK_WORDS
    length = _window_fit(n, lo, hi, 8)
    avg_len = statistics.fmean(len(w) for w in words) if words else 0.0
    read = _c(1.0 - max(0.0, avg_len - 6.5) / 4.0) if words else 0.0
    shown = next((s for s in c.scenes if s.on_screen_text and _overlap(hook, s.on_screen_text) >= 0.5), None)
    if shown is None:
        presence, where = 0.2, "is not shown as on-screen text"
        dwell = c.scenes[0].end_s - c.scenes[0].start_s
    else:
        presence = 1.0 if shown.index == 0 else (0.6 if shown.start_s <= HOOK_DEADLINE_S else 0.2)
        where = f"appears on screen in scene {shown.index} at {shown.start_s:.1f}s"
        dwell = shown.end_s - shown.start_s
    needed = max(1.0, n / HOOK_READ_WPS)
    timing = _c(dwell / needed)
    score = 100 * (0.3 * length + 0.2 * read + 0.3 * presence + 0.2 * timing)
    d = Dim("hook_clarity", round(score, 1),
            f'Hook "{quote(hook)}" has {n} words (target {lo}-{hi}) with average word length {avg_len:.1f}; it '
            f"{where} and stays {dwell:.1f}s against about {needed:.1f}s needed to read it.")
    if length < 0.8:
        d.recs.append(f"Rewrite the hook to {lo}-{hi} words (it has {n}) so it reads at a glance.")
    if presence < 1.0:
        d.recs.append("Put the hook as on-screen text in the first scene so it lands in the opening second.")
    if timing < 0.8:
        d.recs.append(f"Keep the hook on screen for at least {needed:.1f}s (currently {dwell:.1f}s) or shorten it.")
    if read < 0.8:
        d.recs.append("Use shorter, everyday words in the hook; long words slow reading on a phone.")
    d.strength = f"The hook is short and on screen from the start ({n} words, scene {0 if shown is None else shown.index})."
    d.weakness = f"The hook is hard to take in quickly ({n} words, {where})."
    return d


# ---- 2. audience relevance -----------------------------------------------------------------------------
def audience_relevance(req: EvaluationRequest) -> Dim:
    c, a, f = req.concept, req.audience, req.content_format
    fmt_ok = c.format_id in a.suitable_format_ids
    a_words = set(tokens(" ".join([*a.interests, *a.emotional_motivations, a.label])))
    f_words = set(tokens(" ".join([*f.audience_traits, *f.compatible_moods, f.name])))
    a_moods = canonical_moods([*a.interests, *a.emotional_motivations, a.label])
    f_moods = canonical_moods([*f.compatible_moods, *f.audience_traits])
    shared = len((a_words & f_words) | (a_moods & f_moods))
    mood = _c(shared / 2.0)
    in_aud = c.recommended_platform in a.recommended_platforms
    in_brief = c.recommended_platform in req.brief.target_platforms
    platform = 0.5 * in_aud + 0.5 * in_brief
    score = 100 * (0.45 * fmt_ok + 0.30 * mood + 0.25 * platform)
    plat = PLATFORM_NAMES[c.recommended_platform]
    d = Dim("audience_relevance", round(score, 1),
            f"Format '{c.format_id}' is {'in' if fmt_ok else 'not in'} the suitable formats of audience "
            f'"{quote(a.label)}", {shared} interest or mood term{'s' if shared != 1 else ''} overlap{'s' if shared == 1 else ''} with the format, and {plat} is '
            f"{'a' if in_aud else 'not a'} recommended platform for that audience and "
            f"{'is' if in_brief else 'is not'} a campaign target.")
    if not fmt_ok:
        d.recs.append(f'Pair this audience with one of its suitable formats ({", ".join(a.suitable_format_ids[:3])}) '
                      "or target an audience that suits this format.")
    if mood < 0.5:
        d.recs.append("Tie the visuals or caption to the audience's stated interests so the fit is obvious.")
    if not in_aud or not in_brief:
        good = [PLATFORM_NAMES[p] for p in a.recommended_platforms if p in req.brief.target_platforms]
        if good:
            d.recs.append(f"Recommend {good[0]} instead of {plat}: it is both a campaign target and suits the audience.")
    d.strength = f'The format and platform match the "{quote(a.label, 40)}" audience hypothesis.'
    d.weakness = f'The concept only loosely matches the "{quote(a.label, 40)}" audience hypothesis.'
    return d


# ---- 3. music / visual coherence -----------------------------------------------------------------------
def _palette_saturation(palette: list[str]) -> float:
    sats = []
    for h in palette:
        r, g, b = (int(h[i:i + 2], 16) / 255 for i in (1, 3, 5))
        sats.append(colorsys.rgb_to_hsv(r, g, b)[1])
    return statistics.fmean(sats)


def segment_energy(req: EvaluationRequest) -> float | None:
    an, seg = req.analysis, req.segment
    if not an.energy:
        return None
    i0 = int(seg.start_s / an.energy_hop_s)
    i1 = max(i0 + 1, int((seg.start_s + req.concept.total_duration_s) / an.energy_hop_s))
    vals = an.energy[i0:i1]
    return statistics.fmean(vals) if vals else None


def cut_alignment(req: EvaluationRequest) -> tuple[float | None, int, int]:
    """(score 0..1 or None when no beats, on-beat cuts, total cuts)."""
    beats = _beats_in(req)
    cuts = [req.segment.start_s + s.end_s for s in req.concept.scenes[:-1]]
    if len(beats) < 2 or not cuts:
        return None, 0, len(cuts)
    half = max(BEAT_TOLERANCE_S * 1.5, statistics.median(b - a for a, b in itertools.pairwise(beats)) / 2)
    scores, on = [], 0
    for t in cuts:
        i = bisect.bisect_left(beats, t)
        dist = min(abs(beats[j] - t) for j in (i - 1, i) if 0 <= j < len(beats))
        if dist <= BEAT_TOLERANCE_S:
            on += 1
            scores.append(1.0)
        else:
            scores.append(_c(1.0 - (dist - BEAT_TOLERANCE_S) / (half - BEAT_TOLERANCE_S)))
    return statistics.fmean(scores), on, len(cuts)


def music_visual_coherence(req: EvaluationRequest) -> Dim:
    beat, on, ncuts = cut_alignment(req)
    beat_v = 0.5 if beat is None else beat
    sat = _palette_saturation(req.concept.palette)
    target = TARGET_SATURATION[req.analysis.energy_level]
    palette = _c(1.0 - abs(sat - target) / 0.5)
    seg_e = segment_energy(req)
    fe = format_energy(req)
    energy = 0.5 if seg_e is None else _c(1.0 - abs(seg_e - fe))
    score = 100 * (0.45 * beat_v + 0.25 * palette + 0.30 * energy)
    beat_txt = (f"{on} of {ncuts} cuts land within {BEAT_TOLERANCE_S * 1000:.0f} ms of a beat"
                if beat is not None else "no beats were detected in the excerpt, so cut alignment is neutral")
    seg_txt = f"{seg_e:.2f}" if seg_e is not None else "unknown"
    d = Dim("music_visual_coherence", round(score, 1),
            f"{beat_txt[0].upper()}{beat_txt[1:]}, palette saturation {sat:.2f} vs about {target:.2f} expected for "
            f"{req.analysis.energy_level}-energy music, and excerpt energy {seg_txt} vs format energy {fe:.2f}.")
    if beat is not None and beat < 0.7:
        d.recs.append(f"Snap scene cuts to beats: only {on} of {ncuts} cuts are on the beat.")
    if palette < 0.6:
        word = "more saturated" if sat < target else "softer, less saturated"
        d.recs.append(f"Use a {word} palette to match the {req.analysis.energy_level}-energy track.")
    if energy < 0.6 and seg_e is not None:
        d.recs.append("Choose a segment whose energy matches the format "
                      f"({'a higher-energy part such as the chorus or drop' if seg_e < fe else 'a calmer part'}), "
                      "or pick a format that suits this excerpt.")
    d.strength = f"Edits and colours follow the music ({beat_txt})."
    d.weakness = f"Visual rhythm and colour drift from the music ({beat_txt})."
    return d


# ---- 4. text readability --------------------------------------------------------------------------------
def text_readability(req: EvaluationRequest) -> Dim:
    scenes = [s for s in req.concept.scenes if s.on_screen_text and s.on_screen_text.strip()]
    if not scenes:
        d = Dim("text_readability", 70.0,
                "No scene carries on-screen text, so nothing needs to be read; the message relies on visuals and the "
                "caption (neutral score).")
        d.recs.append("Consider a short text card in the first scene so the idea is clear with the sound off.")
        d.weakness = "No on-screen text: the idea is unclear with the sound off."
        d.strength = "No on-screen text competes with the visuals."
        return d
    per, worst_cps, worst_line, shortest = [], 0.0, 0, 1e9
    for s in scenes:
        text = s.on_screen_text or ""
        dur = s.end_s - s.start_s
        chars = len(text.replace("\n", ""))
        cps = chars / dur
        line = max(len(x) for x in text.split("\n"))
        worst_cps, worst_line, shortest = max(worst_cps, cps), max(worst_line, line), min(shortest, dur)
        per.append(statistics.fmean([
            _c(1.0 - max(0.0, cps - TEXT_MAX_CPS) / TEXT_MAX_CPS),
            _c(1.0 - max(0, line - TEXT_MAX_LINE) / TEXT_MAX_LINE),
            _c(dur / TEXT_MIN_SCENE_S),
        ]))
    score = 100 * statistics.fmean(per)
    d = Dim("text_readability", round(score, 1),
            f"{len(scenes)} text card{'s' if len(scenes) != 1 else ''} peak{'s' if len(scenes) == 1 else ''} at {worst_cps:.1f} characters per second (comfortable up to "
            f"{TEXT_MAX_CPS:.0f}), the longest line has {worst_line} characters (target {TEXT_MAX_LINE} or fewer) "
            f"and the shortest text scene lasts {shortest:.1f}s (minimum {TEXT_MIN_SCENE_S:.1f}s).")
    if worst_cps > TEXT_MAX_CPS:
        d.recs.append(f"Cut on-screen text or lengthen its scene: {worst_cps:.0f} characters per second is too fast "
                      f"to read (aim for {TEXT_MAX_CPS:.0f} or fewer).")
    if worst_line > TEXT_MAX_LINE:
        d.recs.append(f"Break text lines to {TEXT_MAX_LINE} characters or fewer (longest is {worst_line}).")
    if shortest < TEXT_MIN_SCENE_S:
        d.recs.append(f"Hold every text card for at least {TEXT_MIN_SCENE_S:.1f}s (shortest is {shortest:.1f}s).")
    d.strength = f"On-screen text is easy to read ({worst_cps:.0f} characters per second at most)."
    d.weakness = f"On-screen text is hard to read in time ({worst_cps:.0f} characters per second at most)."
    return d


# ---- 5. pacing -------------------------------------------------------------------------------------------
def scene_target(req: EvaluationRequest) -> tuple[float, float, str]:
    """Target scene length (s) from BPM and the format's editing style / mood energy."""
    style = set(tokens(req.content_format.editing_style))
    fast_votes = len(style & FAST_EDIT_WORDS) - len(style & SLOW_EDIT_WORDS) + (1 if format_energy(req) >= 0.5 else -1)
    fast = fast_votes > 0
    bpm = req.analysis.bpm
    if bpm >= 40 and req.analysis.bpm_confidence >= 0.2:
        period = 60.0 / bpm
        lo, hi = (2 * period, 4 * period) if fast else (4 * period, 8 * period)
        return lo, hi, f"{'2-4' if fast else '4-8'} beats at {bpm:.0f} BPM"
    lo, hi = (1.0, 2.5) if fast else (2.0, 5.0)
    return lo, hi, f"{lo:.1f}-{hi:.1f}s (no reliable BPM)"


def pacing(req: EvaluationRequest) -> Dim:
    c, f = req.concept, req.content_format
    durs = [s.end_s - s.start_s for s in c.scenes]
    lo, hi, basis = scene_target(req)
    within = sum(1 for x in durs if lo * 0.75 <= x <= hi * 1.25) / len(durs)
    cv = statistics.pstdev(durs) / statistics.fmean(durs)
    variety = 1.0 if cv <= 0.6 else _c(1.0 - (cv - 0.6))
    flo, fhi = f.suggested_duration_s
    total = c.total_duration_s
    dfit = _window_fit(total, flo, fhi, max(3.0, 0.5 * (fhi - flo)))
    score = 100 * (0.45 * within + 0.20 * variety + 0.35 * dfit)
    d = Dim("pacing", round(score, 1),
            f"{round(within * len(durs))} of {len(durs)} scenes fall in the {lo:.1f}-{hi:.1f}s target "
            f"({basis}, '{f.id}' editing style), scene-length variation is {cv:.2f}, and the {total:.1f}s total "
            f"is {'inside' if dfit == 1.0 else 'outside'} the format's {flo:.0f}-{fhi:.0f}s guidance.")
    if within < 0.7:
        short = sum(1 for x in durs if x < lo * 0.75)
        long_ = sum(1 for x in durs if x > hi * 1.25)
        fixes = [t for t, n in ((f"merge {short} too-short scene{'s' if short != 1 else ''}", short),
                                (f"split {long_} too-long scene{'s' if long_ != 1 else ''}", long_)) if n]
        d.recs.append(f"{' and '.join(fixes).capitalize()} so most scenes last {lo:.1f}-{hi:.1f}s ({basis}).")
    if dfit < 1.0:
        d.recs.append(f"Trim or extend the storyboard to {flo:.0f}-{fhi:.0f}s, the format's suggested length "
                      f"(now {total:.1f}s).")
    if variety < 0.8:
        d.recs.append("Even out scene lengths; very uneven scenes make the edit feel unintentional.")
    d.strength = f"Scene lengths fit the tempo and format ({basis})."
    d.weakness = f"Scene lengths do not fit the tempo or format ({basis})."
    return d


# ---- 6. creative originality ---------------------------------------------------------------------------
def concept_distance(a: CreativeConcept, b: CreativeConcept) -> float:
    hook = 1.0 - jaccard(set(tokens(a.opening_hook)), set(tokens(b.opening_hook)))
    return (0.35 * (a.format_id != b.format_id) + 0.20 * (a.audience_id != b.audience_id)
            + 0.20 * (a.segment_id != b.segment_id) + 0.25 * hook)


def creative_originality(req: EvaluationRequest) -> Dim:
    others = [o for o in req.all_concepts if o.id != req.concept.id]
    if not others:
        return Dim("creative_originality", 70.0,
                   "This is the only concept in the campaign, so there is nothing to compare against (neutral score).",
                   strength="No overlapping concepts.", weakness="Originality could not be compared.")
    nearest = min(others, key=lambda o: (concept_distance(req.concept, o), o.id))
    dist = concept_distance(req.concept, nearest)
    same = [name for name, eq in (("format", nearest.format_id == req.concept.format_id),
                                  ("audience", nearest.audience_id == req.concept.audience_id),
                                  ("segment", nearest.segment_id == req.concept.segment_id)) if eq]
    hook_sim = jaccard(set(tokens(req.concept.opening_hook)), set(tokens(nearest.opening_hook)))
    d = Dim("creative_originality", _pct(dist),
            f'The closest other concept, "{quote(nearest.title, 50)}", shares '
            f"{', '.join(same) if same else 'no format, audience or segment'} and {hook_sim:.0%} of hook words "
            f"(distance {dist:.2f} of 1.00).")
    if same:
        d.recs.append(f"Differentiate from \"{quote(nearest.title, 50)}\": change the {same[0]} so the two videos "
                      "test different ideas.")
    if hook_sim >= 0.4:
        d.recs.append("Rewrite the hook with different wording from the closest concept.")
    d.strength = "Clearly different from the other concepts in format, audience, segment and wording."
    d.weakness = f"Too close to \"{quote(nearest.title, 50)}\" to test a different idea."
    return d


# ---- 7. emotional consistency ------------------------------------------------------------------------------
def song_moods(req: EvaluationRequest) -> tuple[set[str], set[str]]:
    audio = canonical_moods(req.analysis.moods)
    lyric = canonical_moods(req.analysis.lyrics.emotional_tone) if req.analysis.lyrics else set()
    return audio, lyric


def emotional_consistency(req: EvaluationRequest) -> Dim:
    audio, lyric = song_moods(req)
    fmt = canonical_moods(req.content_format.compatible_moods)
    a_hit, l_hit = sorted(audio & fmt), sorted(lyric & fmt)
    a_s = _c(len(a_hit) / min(2, len(audio))) if audio else 0.5
    if lyric:
        score = 100 * (0.6 * a_s + 0.4 * _c(len(l_hit) / min(2, len(lyric))))
    else:
        score = 100 * a_s
    shared = ", ".join((a_hit + [m for m in l_hit if m not in a_hit])[:4]) or "none"
    d = Dim("emotional_consistency", round(score, 1),
            f"The format's moods share [{shared}] with the song's measured moods"
            f"{' and lyric tone' if lyric else ''} (song: {', '.join(sorted(audio)[:4]) or 'none detected'}"
            f"{'; lyrics: ' + ', '.join(sorted(lyric)[:3]) if lyric else ''}).")
    if score < 60:
        want = sorted(audio | lyric)[:3]
        if want:
            d.recs.append(f"Pick a format whose mood is {', '.join(want)} to match the song.")
        else:
            d.recs.append("Add lyrics or a genre to the brief so the song's mood can be matched.")
    d.strength = f"The format's mood matches the song ({shared})."
    d.weakness = "The format's mood clashes with the song's measured mood and lyric tone."
    return d


# ---- 8. platform compatibility ---------------------------------------------------------------------------
def platform_compatibility(req: EvaluationRequest) -> Dim:
    plat = req.concept.recommended_platform
    name = PLATFORM_NAMES[plat]
    lo, hi = PLATFORM_WINDOWS[plat]
    total = req.probe.duration_s if req.probe else req.concept.total_duration_s
    dur = _window_fit(total, lo, hi, 6.0)
    if req.probe is None:
        aspect, a_txt = 0.5, "the 9:16 aspect ratio is unverified because no video was rendered"
    else:
        ratio = req.probe.width / max(1, req.probe.height)
        aspect = 1.0 if abs(ratio - 9 / 16) < 0.01 else 0.2
        a_txt = f"the video is {req.probe.width}x{req.probe.height} ({'9:16' if aspect == 1.0 else 'not 9:16'})"
    target = plat in req.brief.target_platforms
    score = 100 * (0.5 * dur + 0.3 * aspect + 0.2 * target)
    d = Dim("platform_compatibility", round(score, 1),
            f"At {total:.1f}s the clip is {'inside' if dur == 1.0 else 'outside'} the assumed {lo:.0f}-{hi:.0f}s "
            f"window for {name}, {a_txt}, and {name} is {'' if target else 'not '}a campaign target.")
    if dur < 1.0:
        d.recs.append(f"Adjust the length to {lo:.0f}-{hi:.0f}s for {name} (now {total:.1f}s).")
    if req.probe is not None and aspect < 1.0:
        d.recs.append("Re-render at 9:16 (1080x1920).")
    if not target and req.brief.target_platforms:
        d.recs.append(f"Retarget to {PLATFORM_NAMES[req.brief.target_platforms[0]]}, one of the campaign's "
                      "chosen platforms.")
    ok = [x for x, v in (("length", dur == 1.0), ("9:16 framing", aspect == 1.0), ("campaign target", target)) if v]
    bad = [x for x, v in (("length", dur < 1.0), ("framing", aspect < 1.0), ("campaign target", not target)) if v]
    d.strength = f"Fits {name}: {', '.join(ok)}." if ok else ""
    d.weakness = f"Does not fit {name} on {', '.join(bad)}." if bad else ""
    return d


# ---- 9. technical quality (deterministic) ------------------------------------------------------------------
def technical_quality(req: EvaluationRequest) -> Dim:
    p = req.probe
    if p is None:
        d = Dim("technical_quality", 0.0,
                "The video failed to render, so there is no file to measure (score 0).", method="deterministic")
        d.recs.append("Re-render this concept; review the render error before testing it.")
        d.weakness = "The render failed: there is no video to publish."
        return d
    size = (p.width, p.height)
    res = 1.0 if size == (1080, 1920) else 0.9 if size == (540, 960) else 0.6 if abs(p.width / max(1, p.height) - 9 / 16) < 0.01 else 0.2
    codec = 1.0 if p.video_codec.lower() in ("h264", "avc1") else 0.3
    audio = (1.0 if (p.audio_codec or "").lower() == "aac" else 0.6) if p.has_audio else 0.0
    fps = 1.0 if 23.9 <= p.fps <= 60.5 else 0.6 if 15 <= p.fps < 23.9 else 0.2
    diff = abs(p.duration_s - req.concept.total_duration_s)
    dur = 1.0 if diff <= 0.25 else 0.6 if diff <= 1.0 else 0.2
    score = 100 * (0.25 * res + 0.15 * codec + 0.25 * audio + 0.15 * fps + 0.20 * dur)
    res_txt = "final 1080x1920" if res == 1.0 else ("preview 540x960" if res == 0.9 else f"{p.width}x{p.height}")
    d = Dim("technical_quality", round(score, 1),
            f"Measured file: {res_txt}, {p.video_codec} video, "
            f"{(p.audio_codec or 'unknown') + ' audio' if p.has_audio else 'no audio track'}, {p.fps:.2f} fps, "
            f"{p.duration_s:.2f}s vs {req.concept.total_duration_s:.2f}s storyboard.", method="deterministic")
    if res == 0.9:
        d.recs.append("Render at final quality (1080x1920) before publishing; this is a preview.")
    elif res < 0.9:
        d.recs.append("Re-render at 1080x1920 (9:16).")
    if audio < 1.0:
        d.recs.append("Re-render with the song as an AAC audio track." if not p.has_audio
                      else "Re-encode audio as AAC for broad platform support.")
    if codec < 1.0:
        d.recs.append("Re-encode video as H.264.")
    if fps < 1.0:
        d.recs.append("Render at 24-60 fps.")
    if dur < 1.0:
        d.recs.append(f"Re-render: the file is {diff:.1f}s off the storyboard length.")
    d.strength = f"Technically clean file ({res_txt}, H.264/AAC, {p.fps:.0f} fps)."
    d.weakness = f"Technical issues in the rendered file ({res_txt}, {p.video_codec})."
    return d


# ---- 10. campaign diversity contribution ---------------------------------------------------------------------
def campaign_diversity(req: EvaluationRequest) -> Dim:
    c = req.concept
    others = [o for o in req.all_concepts if o.id != c.id]
    if not others:
        return Dim("campaign_diversity", 50.0,
                   "Single-concept campaign: this video is the only angle being tested (neutral score).",
                   strength="Sole concept.", weakness="Only one creative angle in the campaign.",
                   recs=["Add at least two more concepts with different formats or audiences to compare angles."])
    attrs = {
        "format": (c.format_id, [o.format_id for o in others]),
        "audience": (c.audience_id, [o.audience_id for o in others]),
        "segment": (c.segment_id, [o.segment_id for o in others]),
        "platform": (c.recommended_platform, [o.recommended_platform for o in others]),
    }
    unique = [k for k, (v, vs) in attrs.items() if v not in vs]
    weights = {"format": 0.4, "audience": 0.25, "segment": 0.2, "platform": 0.15}
    score = sum(weights[k] for k in unique)
    basis = (f"this is the only one with its {', '.join(unique)}" if unique
             else "this one shares its format, audience, segment and platform with others")
    d = Dim("campaign_diversity", _pct(score), f"Among {len(others) + 1} concepts, {basis}.")
    shared = [k for k in weights if k not in unique]
    if "format" in shared:
        d.recs.append("Switch to a format no other concept uses so the campaign tests a new angle.")
    elif shared and score < 0.4:
        d.recs.append(f"Use a different {shared[0]} from the other concepts to widen what the campaign tests.")
    d.strength = f"Adds a distinct angle to the campaign (unique {', '.join(unique) or 'nothing'})."
    d.weakness = "Overlaps with other concepts, so it adds little new to the campaign."
    return d


SCORERS = (hook_clarity, audience_relevance, music_visual_coherence, text_readability, pacing,
           creative_originality, emotional_consistency, platform_compatibility, technical_quality,
           campaign_diversity)

# Documented weights for the overall score (sum = 1.0).
WEIGHTS = {
    "hook_clarity": 0.14, "audience_relevance": 0.12, "music_visual_coherence": 0.12, "text_readability": 0.10,
    "pacing": 0.10, "creative_originality": 0.08, "emotional_consistency": 0.08, "platform_compatibility": 0.08,
    "technical_quality": 0.12, "campaign_diversity": 0.06,
}
FAILED_RENDER_CAP = 35.0  # a concept whose video failed cannot score above this overall
