"""File storage behind an opaque-key interface (LocalStorage today; S3 could implement `Storage`).

Keys look like `<campaign_id>/<kind>/<uuid>.<ext>`. Kinds and extensions come from fixed server-side
maps; client filenames never reach a path. Every access re-validates the key and verifies that the
resolved path stays inside the storage root.
"""
from __future__ import annotations

import contextlib
import os
import re
import shutil
import uuid
from collections.abc import Iterator
from pathlib import Path
from typing import BinaryIO, Protocol

KINDS = frozenset({"track", "assets", "videos", "thumbnails"})
EXTENSIONS = {  # fixed server-side map: normalized extension -> canonical extension
    "wav": "wav",
    "mp4": "mp4",
    "jpg": "jpg",
    "jpeg": "jpg",
    "png": "png",
    "webp": "webp",
}
_KEY_RE = re.compile(r"^([a-f0-9]{32})/([a-z]+)/([a-f0-9]{32})\.([a-z0-9]{2,4})$")
_CAMPAIGN_RE = re.compile(r"^[a-f0-9]{32}$")
_TMP_DIR = "_tmp"
_CHUNK = 1024 * 1024


class StorageError(Exception):
    pass


class StorageLimitExceeded(StorageError):
    pass


class Storage(Protocol):
    def put_file(self, src: Path, campaign_id: str, kind: str, ext: str) -> str: ...
    def write_stream(self, stream: BinaryIO, campaign_id: str, kind: str, ext: str, max_bytes: int) -> str: ...
    def local_path(self, key: str) -> Path: ...
    def exists(self, key: str) -> bool: ...
    def delete(self, key: str) -> None: ...
    def delete_prefix(self, campaign_id: str) -> None: ...
    def temp_dir(self) -> contextlib.AbstractContextManager[Path]: ...


def canonical_ext(ext: str) -> str:
    ext = ext.lower().lstrip(".")
    if ext not in EXTENSIONS:
        raise StorageError("unsupported file extension")
    return EXTENSIONS[ext]


class LocalStorage:
    def __init__(self, root: Path):
        self.root = Path(root).resolve()
        self.root.mkdir(parents=True, exist_ok=True, mode=0o700)
        os.chmod(self.root, 0o700)
        (self.root / _TMP_DIR).mkdir(exist_ok=True, mode=0o700)

    # ---- key handling ----------------------------------------------------------------------
    def _new_key(self, campaign_id: str, kind: str, ext: str) -> str:
        if not _CAMPAIGN_RE.match(campaign_id or ""):
            raise StorageError("invalid campaign id")
        if kind not in KINDS:
            raise StorageError("invalid storage kind")
        return f"{campaign_id}/{kind}/{uuid.uuid4().hex}.{canonical_ext(ext)}"

    def _contained(self, path: Path) -> Path:
        resolved = path.resolve()
        if resolved == self.root or not resolved.is_relative_to(self.root):
            raise StorageError("path escapes storage root")
        return resolved

    def local_path(self, key: str) -> Path:
        m = _KEY_RE.match(key or "")
        if not m or m.group(2) not in KINDS or m.group(4) not in EXTENSIONS.values():
            raise StorageError("invalid storage key")
        return self._contained(self.root / key)

    def _prepare(self, key: str) -> Path:
        dst = self.local_path(key)
        dst.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        self._contained(dst.parent)
        return dst

    # ---- writes ------------------------------------------------------------------------------
    def put_file(self, src: Path, campaign_id: str, kind: str, ext: str) -> str:
        """Move a server-produced file (already inside the storage root) to a new key."""
        src = self._contained(Path(src))
        if not src.is_file() or src.is_symlink():
            raise StorageError("source is not a regular file")
        key = self._new_key(campaign_id, kind, ext)
        dst = self._prepare(key)
        shutil.move(str(src), str(dst))
        os.chmod(dst, 0o600)
        return key

    def write_stream(self, stream: BinaryIO, campaign_id: str, kind: str, ext: str, max_bytes: int) -> str:
        key = self._new_key(campaign_id, kind, ext)
        dst = self._prepare(key)
        written = 0
        try:
            fd = os.open(dst, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(fd, "wb") as out:
                while chunk := stream.read(_CHUNK):
                    written += len(chunk)
                    if written > max_bytes:
                        raise StorageLimitExceeded("size limit exceeded")
                    out.write(chunk)
        except BaseException:
            dst.unlink(missing_ok=True)
            raise
        return key

    # ---- reads / deletes -------------------------------------------------------------------
    def exists(self, key: str) -> bool:
        try:
            return self.local_path(key).is_file()
        except StorageError:
            return False

    def delete(self, key: str) -> None:
        with contextlib.suppress(StorageError):
            self.local_path(key).unlink(missing_ok=True)

    def delete_prefix(self, campaign_id: str) -> None:
        if not _CAMPAIGN_RE.match(campaign_id or ""):
            raise StorageError("invalid campaign id")
        target = self.root / campaign_id
        if target.is_symlink():
            target.unlink()
            return
        if target.exists():
            shutil.rmtree(self._contained(target), ignore_errors=True)

    @contextlib.contextmanager
    def temp_dir(self) -> Iterator[Path]:
        """Private scratch directory inside the storage root, removed afterwards."""
        path = self.root / _TMP_DIR / uuid.uuid4().hex
        path.mkdir(mode=0o700)
        try:
            yield self._contained(path)
        finally:
            shutil.rmtree(path, ignore_errors=True)

    def is_inside(self, path: Path, base: Path | None = None) -> bool:
        base = (base or self.root).resolve()
        try:
            resolved = Path(path).resolve()
        except OSError:
            return False
        return resolved.is_relative_to(base) and resolved != base
