"""The one annotation schema shared by every ground-truth source (synthetic, app export, owner folder).

A JSON file holds ONE item::

    {
      "schema": "soundseed-eval/1",
      "id": "my-song-01",                       # [A-Za-z0-9_.-], unique within a run
      "source": "owner",                        # "synthetic" | "human_picks" | "owner"
      "audio": "audio/my-song.mp3",             # relative to the JSON file's folder, or absolute
      "duration_s": 212.4,                      # optional, informational
      "sections": [                             # optional reference structure (boundaries, chorus F1)
        {"start_s": 0.0, "end_s": 12.1, "label": "intro", "function": "intro"},
        {"start_s": 12.1, "end_s": 40.0, "label": "A", "function": "verse"}
      ],
      "annotators": [                           # >= 1; each annotator marks 1-10 "parts I would post"
        {"id": "ana", "picks": [{"start_s": 61.0, "end_s": 76.0, "rank": 1}]},
        {"id": "bob", "picks": [{"start_s": 60.5, "end_s": 75.0}]}
      ],
      "tags": ["pop", "ro"],
      "notes": "free text, never interpreted"
    }

Text fields are data only: nothing in an annotation selects code, URLs or tools. The audio path is
resolved by the loader and the file is validated by content by the real engine (``normalize``).
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

SCHEMA_VERSION = "soundseed-eval/1"
MAX_ANNOTATION_BYTES = 256 * 1024
Ident = Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9_.-]{1,64}$")]
Function = Literal["intro", "verse", "pre-chorus", "chorus", "hook", "bridge", "build", "drop",
                   "breakdown", "instrumental", "outro", "other"]
CHORUS_FUNCTIONS = frozenset({"chorus"})  # chorus F1 reference: sections whose function is "chorus"


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class SpanModel(_Strict):
    start_s: float = Field(ge=0, le=36_000)
    end_s: float = Field(gt=0, le=36_000)

    @model_validator(mode="after")
    def _order(self):
        if self.end_s <= self.start_s:
            raise ValueError("end_s must be greater than start_s")
        return self

    @property
    def span(self) -> tuple[float, float]:
        return (self.start_s, self.end_s)


class SectionModel(SpanModel):
    label: Annotated[str, StringConstraints(min_length=1, max_length=32)]
    function: Function = "other"


class Pick(SpanModel):
    rank: int | None = Field(default=None, ge=1, le=10)


class Annotator(_Strict):
    id: Ident
    picks: list[Pick] = Field(min_length=1, max_length=10)

    def ranked(self) -> list[tuple[float, float]]:
        """Picks in rank order (unranked picks keep file order, after ranked ones)."""
        order = sorted(range(len(self.picks)), key=lambda i: (self.picks[i].rank is None, self.picks[i].rank or 0, i))
        return [self.picks[i].span for i in order]


class Item(_Strict):
    schema_: Literal["soundseed-eval/1"] = Field(alias="schema")
    id: Ident
    source: Literal["synthetic", "human_picks", "owner"]
    audio: Annotated[str, StringConstraints(min_length=1, max_length=1024)]
    duration_s: float | None = Field(default=None, gt=0, le=36_000)
    sections: list[SectionModel] = Field(default_factory=list, max_length=200)
    annotators: list[Annotator] = Field(min_length=1, max_length=20)
    tags: list[Annotated[str, StringConstraints(max_length=32)]] = Field(default_factory=list, max_length=20)
    notes: Annotated[str, StringConstraints(max_length=2000)] = ""

    model_config = ConfigDict(extra="forbid", frozen=True, populate_by_name=True)

    @model_validator(mode="after")
    def _consistent(self):
        prev_end = -1.0
        for s in self.sections:
            if s.start_s < prev_end - 1e-6:
                raise ValueError("sections must be sorted and must not overlap")
            prev_end = s.end_s
        if len({a.id for a in self.annotators}) != len(self.annotators):
            raise ValueError("annotator ids must be unique")
        if self.duration_s is not None:
            limit = self.duration_s + 0.5
            spans = [s.end_s for s in self.sections] + [p.end_s for a in self.annotators for p in a.picks]
            if any(e > limit for e in spans):
                raise ValueError("a section or pick ends after duration_s")
        return self

    # ---- derived ground truth ----------------------------------------------------------------
    def best_parts(self) -> list[tuple[float, float]]:
        """Ground-truth "best parts": the union of every annotator's picks."""
        return [p.span for a in self.annotators for p in a.picks]

    def chorus_spans(self) -> list[tuple[float, float]]:
        return [s.span for s in self.sections if s.function in CHORUS_FUNCTIONS]

    def section_starts(self) -> list[float]:
        """Reference entry points: section starts when sections exist, otherwise every pick start."""
        if self.sections:
            return [s.start_s for s in self.sections]
        return sorted({p.start_s for a in self.annotators for p in a.picks})

    def to_json(self) -> str:
        return json.dumps(self.model_dump(mode="json", by_alias=True), indent=2, sort_keys=False) + "\n"


def load_item(path: Path) -> Item:
    """Parse and validate one annotation file (size-capped; JSON only)."""
    p = Path(path)
    if not p.is_file() or p.stat().st_size > MAX_ANNOTATION_BYTES:
        raise ValueError(f"{p.name}: not a file or larger than {MAX_ANNOTATION_BYTES} bytes")
    return Item.model_validate_json(p.read_bytes())


def resolve_audio(item: Item, annotation_dir: Path) -> Path:
    """Resolve the item's audio path (relative to its annotation folder) to an existing regular file."""
    raw = Path(item.audio).expanduser()
    p = (raw if raw.is_absolute() else Path(annotation_dir) / raw).resolve()
    if not p.is_file():
        raise ValueError(f"{item.id}: audio file not found")
    return p


def load_dir(directory: Path) -> list[tuple[Item, Path]]:
    """Load every ``*.json`` in ``directory`` (non-recursive, sorted). Raises on the first invalid file."""
    d = Path(directory).resolve()
    if not d.is_dir():
        raise ValueError("annotation directory not found")
    out = []
    for f in sorted(d.glob("*.json")):
        item = load_item(f)
        out.append((item, resolve_audio(item, d)))
    ids = [i.id for i, _ in out]
    if len(set(ids)) != len(ids):
        raise ValueError("duplicate item ids in annotation directory")
    return out
