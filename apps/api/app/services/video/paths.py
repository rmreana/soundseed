"""Path confinement helpers. Every file the engine writes goes through ``child``."""
from __future__ import annotations

import re
import uuid
from pathlib import Path

from soundseed_contracts.engines import EngineError

_SAFE_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,95}$")


def safe_root(root: Path) -> Path:
    root = Path(root)
    if not root.is_absolute():
        raise EngineError("render_failed", "Invalid output location.", detail="output dir must be absolute")
    root.mkdir(parents=True, exist_ok=True)
    resolved = root.resolve(strict=True)
    if not resolved.is_dir():
        raise EngineError("render_failed", "Invalid output location.", detail="output dir is not a directory")
    return resolved


def child(root: Path, name: str) -> Path:
    """Return ``root/name`` after verifying ``name`` is a generated, safe basename
    and that the result resolves inside ``root``."""
    if not _SAFE_NAME.match(name) or ".." in name:
        raise EngineError("render_failed", "Internal file naming error.", detail="unsafe generated name")
    root_r = Path(root).resolve()
    p = (root_r / name).resolve()
    if p.parent != root_r:
        raise EngineError("render_failed", "Internal file naming error.", detail="path escapes root")
    return p


def inside(root: Path, path: Path) -> bool:
    try:
        Path(path).resolve().relative_to(Path(root).resolve())
        return True
    except (ValueError, OSError):
        return False


def token() -> str:
    return uuid.uuid4().hex
