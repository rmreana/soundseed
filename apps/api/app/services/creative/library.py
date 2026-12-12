"""Content-format library loaded from `assets/content-templates/*.json`.

One file = one format. Each file is ``{"format": <ContentFormat>, "demo": <DemoTemplate>}``; the
`format` part is the shared contract model, `demo` holds the copy templates used by the offline
`demo-templates` generator. Every file is schema-validated at engine construction; any problem raises
`FormatLibraryError` naming the file so a bad template fails startup loudly instead of at runtime.
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Annotated, Literal

from pydantic import Field, StringConstraints, ValidationError, model_validator
from soundseed_contracts.enums import Motion, SegmentType, TransitionIn
from soundseed_contracts.models import ContentFormat, StrictModel

from .text import ALLOWED_PLACEHOLDERS, placeholders

TEMPLATES_SUBDIR = "content-templates"
MAX_TEMPLATE_FILE_BYTES = 64 * 1024
MAX_TEMPLATE_FILES = 200

Tpl = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=300)]
TagWord = Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9_]{1,40}$")]


class FormatLibraryError(RuntimeError):
    """The format library on disk is missing or invalid (startup error)."""


class DemoTemplate(StrictModel):
    titles: list[Tpl] = Field(min_length=1, max_length=10)
    hooks: list[Tpl] = Field(min_length=1, max_length=10)
    captions: list[Tpl] = Field(min_length=1, max_length=10)
    scene_prompts: list[Tpl] = Field(min_length=2, max_length=12)
    # On-screen text per scene_structure entry. Index 0 is always replaced by the opening hook; the last
    # entry is the closing card. An entry may be a list of alternatives: the first one that renders with
    # the song's traits is used (e.g. a lyric line, else a lyric-free beat).
    scene_texts: list[Tpl | Annotated[list[Tpl], Field(min_length=1, max_length=4)] | None] = Field(
        default_factory=list, max_length=12)
    motions: list[Motion] = Field(min_length=1, max_length=12)
    transition: TransitionIn = TransitionIn.CUT
    hashtags: list[TagWord] = Field(min_length=1, max_length=6)
    visual_direction: Tpl
    asset_requirements: list[Tpl] = Field(default_factory=list, max_length=6)
    preferred_segments: list[SegmentType] = Field(default_factory=list, max_length=9)
    energy_levels: list[Literal["low", "medium", "high"]] = Field(min_length=1, max_length=3)

    @model_validator(mode="after")
    def _check_placeholders(self) -> DemoTemplate:
        texts = [*self.titles, *self.hooks, *self.captions, *self.scene_prompts, self.visual_direction,
                 *self.asset_requirements, *(t for alts in self.scene_texts for t in scene_text_alternatives(alts))]
        for t in texts:
            unknown = placeholders(t) - ALLOWED_PLACEHOLDERS
            if unknown:
                raise ValueError(f"unknown placeholder(s) {sorted(unknown)} in template {t!r}")
        # at least one hook must render without lyrics so every song gets a hook
        if all("phrase" in placeholders(h) for h in self.hooks):
            raise ValueError("at least one hook must not depend on {phrase}")
        return self


def scene_text_alternatives(entry: str | list[str] | None) -> list[str]:
    if entry is None:
        return []
    return [entry] if isinstance(entry, str) else list(entry)


def _check_placeholders(texts: list[str]) -> None:
    for t in texts:
        unknown = placeholders(t) - ALLOWED_PLACEHOLDERS
        if unknown:
            raise ValueError(f"unknown placeholder(s) {sorted(unknown)} in template {t!r}")


class RoTemplate(StrictModel):
    """Romanian copy for one format (used when `brief.language == "ro"`).

    Same placeholders as `DemoTemplate`, but the inserted values are Romanian: `{mood}` is a lower-case noun
    ("nostalgie", "energie"), `{theme}` a lower-case noun phrase ("un nou început"), `{palette_word}` a colour
    phrase ("tonuri de albastru și gri"). `scene_prompts` are not translated: they drive stock-footage search,
    which works best in English. Hashtag words are ASCII (diacritics dropped), as Romanian users usually type them.
    """

    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
    description: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)]
    hook_structure: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)]
    scene_structure: list[Tpl] = Field(min_length=2, max_length=12)
    visual_requirements: list[Tpl] = Field(default_factory=list, max_length=8)
    editing_style: Tpl
    titles: list[Tpl] = Field(min_length=1, max_length=10)
    hooks: list[Tpl] = Field(min_length=1, max_length=10)
    captions: list[Tpl] = Field(min_length=1, max_length=10)
    scene_texts: list[Tpl | Annotated[list[Tpl], Field(min_length=1, max_length=4)] | None] = Field(
        default_factory=list, max_length=12)
    hashtags: list[TagWord] = Field(min_length=1, max_length=6)
    visual_direction: Tpl
    asset_requirements: list[Tpl] = Field(default_factory=list, max_length=6)

    @model_validator(mode="after")
    def _check_ro_placeholders(self) -> RoTemplate:
        _check_placeholders([*self.titles, *self.hooks, *self.captions, self.visual_direction,
                             *self.asset_requirements,
                             *(t for alts in self.scene_texts for t in scene_text_alternatives(alts))])
        if all("phrase" in placeholders(h) for h in self.hooks):
            raise ValueError("at least one Romanian hook must not depend on {phrase}")
        return self


class FormatFile(StrictModel):
    format: ContentFormat
    demo: DemoTemplate
    ro: RoTemplate | None = None

    @model_validator(mode="after")
    def _check_format(self) -> FormatFile:
        lo, hi = self.format.suggested_duration_s
        if not (0 < lo <= hi) or hi < 5:
            raise ValueError("suggested_duration_s must be (min, max) with 0 < min <= max and max >= 5")
        prov = self.format.provenance.lower()
        if "soundseed" not in prov or "not a verified live trend" not in prov:
            raise ValueError("provenance must state it is curated by the Soundseed team and not a verified live trend")
        if self.ro is not None:
            if len(self.ro.scene_structure) != len(self.format.scene_structure):
                raise ValueError("ro.scene_structure must have one entry per format.scene_structure entry")
            if len(self.ro.scene_texts) != len(self.demo.scene_texts):
                raise ValueError("ro.scene_texts must have one entry per demo.scene_texts entry")
        return self


@dataclass(frozen=True)
class FormatEntry:
    format: ContentFormat
    demo: DemoTemplate
    ro: RoTemplate | None = None

    @property
    def id(self) -> str:
        return self.format.id


def load_library(assets_dir: Path) -> dict[str, FormatEntry]:
    root = (Path(assets_dir) / TEMPLATES_SUBDIR).resolve()
    if not root.is_dir():
        raise FormatLibraryError(f"content template directory not found: {TEMPLATES_SUBDIR}/")
    files = sorted(p for p in root.iterdir() if p.suffix == ".json")
    if not files:
        raise FormatLibraryError(f"no content templates found in {TEMPLATES_SUBDIR}/")
    if len(files) > MAX_TEMPLATE_FILES:
        raise FormatLibraryError(f"too many content templates (max {MAX_TEMPLATE_FILES})")
    entries: dict[str, FormatEntry] = {}
    for path in files:
        name = f"{TEMPLATES_SUBDIR}/{path.name}"
        resolved = path.resolve()
        if resolved.parent != root or not resolved.is_file():
            raise FormatLibraryError(f"{name}: not a regular file inside the template directory")
        if resolved.stat().st_size > MAX_TEMPLATE_FILE_BYTES:
            raise FormatLibraryError(f"{name}: file too large")
        try:
            data = json.loads(resolved.read_text(encoding="utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise FormatLibraryError(f"{name}: invalid JSON ({exc.__class__.__name__})") from None
        try:
            parsed = FormatFile.model_validate(data)
        except ValidationError as exc:
            problems = "; ".join(
                f"{'.'.join(str(x) for x in e['loc'])}: {e['msg']}" for e in exc.errors(include_url=False)[:5]
            )
            raise FormatLibraryError(f"{name}: schema validation failed: {problems}") from None
        fid = parsed.format.id
        if path.stem != fid:
            raise FormatLibraryError(f"{name}: file name must match format id '{fid}'")
        if fid in entries:
            raise FormatLibraryError(f"{name}: duplicate format id '{fid}'")
        entries[fid] = FormatEntry(format=parsed.format, demo=parsed.demo, ro=parsed.ro)
    return entries
