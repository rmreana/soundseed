"""Hardened FFmpeg / ffprobe subprocess helpers.

Rules enforced here (see CLAUDE.md "Security rules for code"):
- argument arrays only, ``shell=False``; every argument must already be a ``str``;
- absolute executable paths; ``-nostdin`` on ffmpeg only (ffprobe rejects it);
- EVERY input gets ``-protocol_whitelist file`` (``pipe`` only for our own raw
  frame pipe) AND a fixed ``-format_whitelist`` (Gate A F-001);
- processes run in their own session; timeout/cancel kills the whole process
  group (F-019); stderr capped at 64 KB;
- inputs and outputs are passed as ``file:<absolute path>`` so no other protocol
  or option can be smuggled in through a path;
- explicit wall-clock timeout enforced by a watchdog that kills the process;
- stdout/stderr are drained concurrently into bounded buffers;
- errors surface as ``EngineError`` without paths or raw stderr (a sanitized
  tail goes to ``detail`` for server logs only).
"""
from __future__ import annotations

import json
import os
import re
import shutil
import signal
import subprocess
import threading
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import IO

from soundseed_contracts.engines import EngineError
from soundseed_contracts.models import MediaProbe

# Fixed demuxer allowlists (F-001).
MP4_FORMATS = "mov,mp4,m4a,3gp,3g2,mj2"  # untrusted video and our own MP4 intermediates
WAV_FORMATS = "wav"
PNG_FORMATS = "image2"  # only our own generated PNG sprites, with -pattern_type none
RAW_FORMATS = "rawvideo"  # only our own frame pipe
MAX_STDOUT_BYTES = 4 * 1024 * 1024
MAX_STDERR_BYTES = 64 * 1024


class Canceled(Exception):
    """Raised (by a progress callback) to abort a running job."""


@dataclass
class RunResult:
    returncode: int
    stdout: bytes
    stderr_tail: str


def file_arg(path: Path) -> str:
    """Render an absolute local path as an explicit ``file:`` URL argument."""
    p = Path(path)
    if not p.is_absolute():
        raise EngineError("render_failed", "Internal media path error.", detail="non-absolute media path")
    return "file:" + str(p)


_FORCED = {MP4_FORMATS: "mov", WAV_FORMATS: "wav", PNG_FORMATS: "image2", RAW_FORMATS: "rawvideo"}


def input_args(path: Path | str, formats: str, pre: Sequence[str] = ()) -> list[str]:
    """Arguments for one FFmpeg input: protocol + format whitelisted, demuxer forced."""
    if formats not in _FORCED:
        raise EngineError("render_failed", "Video rendering failed.", detail="unknown input format class")
    if isinstance(path, str) and path == "pipe:0":
        if formats != RAW_FORMATS:
            raise EngineError("render_failed", "Video rendering failed.", detail="pipe only for raw frames")
        proto, src = "pipe", "pipe:0"
    else:
        proto, src = "file", file_arg(Path(path))
    return ["-protocol_whitelist", proto, "-format_whitelist", formats, *pre, "-f", _FORCED[formats], "-i", src]


def resolve_executable(name: str) -> str | None:
    """Absolute path of an executable, or None."""
    if os.path.isabs(name):
        return name if os.path.isfile(name) and os.access(name, os.X_OK) else None
    found = shutil.which(name)
    return os.path.abspath(found) if found else None


def _sanitize(text: str) -> str:
    # Drop anything path-like before it can reach a log line.
    text = re.sub(r"file:[^\s'\"]+", "file:<path>", text)
    text = re.sub(r"(/[^\s'\":]+)+", "<path>", text)
    return text[-2000:]


def _drain(stream: IO[bytes], buf: bytearray, limit: int, keep_tail: bool, on_line: Callable[[str], None] | None) -> None:
    try:
        for line in iter(stream.readline, b""):
            if on_line is not None:
                try:
                    on_line(line.decode("utf-8", "replace").strip())
                except Exception:  # noqa: BLE001, S110 - progress sinks must not break draining; cancel uses cancel_check
                    pass
            buf.extend(line)
            if len(buf) > limit:
                if keep_tail:
                    del buf[: len(buf) - limit]
                else:
                    del buf[limit:]
    finally:
        stream.close()


def run(
    cmd: Sequence[str],
    *,
    timeout_s: float,
    feed: Callable[[IO[bytes]], None] | None = None,
    on_stdout_line: Callable[[str], None] | None = None,
    error_code: str = "render_failed",
    error_message: str = "Video rendering failed.",
    check: bool = True,
    cancel_check: Callable[[], BaseException | None] | None = None,
) -> RunResult:
    """Run a media tool safely. ``feed`` (optional) writes to the child's stdin."""
    cmd = list(cmd)
    if not cmd or not all(isinstance(a, str) for a in cmd) or not os.path.isabs(cmd[0]):
        raise EngineError(error_code, error_message, detail="invalid command construction")
    timed_out = threading.Event()
    try:
        proc = subprocess.Popen(
            cmd,
            stdin=subprocess.PIPE if feed else subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            shell=False,
            close_fds=True,
            start_new_session=True,  # own process group -> killable as a unit
        )
    except OSError as exc:
        raise EngineError(error_code, error_message, retryable=False, detail=f"spawn failed: {type(exc).__name__}") from None

    def _kill_group() -> None:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except (OSError, ProcessLookupError):
            try:
                proc.kill()
            except OSError:
                pass

    def _kill() -> None:
        timed_out.set()
        _kill_group()

    watchdog = threading.Timer(timeout_s, _kill)
    watchdog.daemon = True
    out_buf, err_buf = bytearray(), bytearray()
    t_out = threading.Thread(target=_drain, args=(proc.stdout, out_buf, MAX_STDOUT_BYTES, False, on_stdout_line), daemon=True)
    t_err = threading.Thread(target=_drain, args=(proc.stderr, err_buf, MAX_STDERR_BYTES, True, None), daemon=True)
    watchdog.start()
    t_out.start()
    t_err.start()
    feed_error: BaseException | None = None
    try:
        if feed is not None and proc.stdin is not None:
            try:
                feed(proc.stdin)
            except (BrokenPipeError, OSError, ValueError) as exc:
                feed_error = exc
            except BaseException:
                _kill_group()
                raise
            finally:
                try:
                    proc.stdin.close()
                except OSError:
                    pass
        while True:
            try:
                proc.wait(timeout=0.25)
                break
            except subprocess.TimeoutExpired:
                exc = cancel_check() if cancel_check else None
                if exc is not None:
                    _kill_group()
                    proc.wait()
                    raise exc from None
    finally:
        watchdog.cancel()
        if proc.poll() is None:
            _kill_group()
            proc.wait()
        t_out.join(timeout=5)
        t_err.join(timeout=5)
    tail = _sanitize(err_buf.decode("utf-8", "replace"))
    if timed_out.is_set():
        raise EngineError("render_timeout", "Media processing timed out.", retryable=True, detail="media tool timed out")
    if check and (proc.returncode != 0 or feed_error is not None):
        raise EngineError(error_code, error_message, retryable=True, detail=f"exit={proc.returncode} stderr={tail}")
    return RunResult(proc.returncode, bytes(out_buf), tail)


class FFmpeg:
    """Thin, settings-bound wrapper around the ffmpeg/ffprobe executables."""

    def __init__(self, ffmpeg_path: str = "ffmpeg", ffprobe_path: str = "ffprobe", timeout_s: float = 300,
                 max_output_bytes: int = 200 * 1024 * 1024):
        self._ffmpeg = resolve_executable(ffmpeg_path)
        self._ffprobe = resolve_executable(ffprobe_path)
        self.timeout_s = float(timeout_s)
        self.max_output_bytes = int(max_output_bytes)

    def _exe(self, which: str | None) -> str:
        if which is None:
            raise EngineError("render_failed", "Video tools are not available on this machine.", detail="ffmpeg/ffprobe not found")
        return which

    def base(self) -> list[str]:
        return [self._exe(self._ffmpeg), "-hide_banner", "-nostdin", "-v", "error", "-y"]

    def output_cap(self) -> list[str]:
        return ["-fs", str(self.max_output_bytes)]

    def available(self) -> tuple[bool, str | None]:
        if self._ffmpeg is None or self._ffprobe is None:
            return False, "ffmpeg/ffprobe executable not found"
        for exe in (self._ffmpeg, self._ffprobe):
            try:
                run([exe, "-hide_banner", "-version"], timeout_s=15)
            except EngineError:
                return False, "ffmpeg/ffprobe executable not runnable"
        return True, None

    def probe_json(self, path: Path, formats: str = MP4_FORMATS, *, error_code: str = "render_failed") -> dict:
        cmd = [self._exe(self._ffprobe), "-hide_banner", "-v", "error",
               "-protocol_whitelist", "file", "-format_whitelist", formats, "-f", _FORCED[formats],
               "-print_format", "json", "-show_format", "-show_streams", file_arg(Path(path))]
        res = run(cmd, timeout_s=min(self.timeout_s, 60), error_code=error_code, error_message="Could not read media file.")
        try:
            data = json.loads(res.stdout.decode("utf-8", "replace") or "{}")
        except json.JSONDecodeError:
            raise EngineError(error_code, "Could not read media file.", detail="ffprobe returned invalid JSON") from None
        if not isinstance(data, dict):
            raise EngineError(error_code, "Could not read media file.", detail="ffprobe returned non-object")
        return data

    def probe(self, path: Path, formats: str = MP4_FORMATS, *, error_code: str = "render_failed") -> MediaProbe:
        data = self.probe_json(path, formats, error_code=error_code)
        return media_probe_from_json(data, Path(path))


def _rate(value: str | None) -> float:
    if not value or not isinstance(value, str):
        return 0.0
    try:
        if "/" in value:
            num, den = value.split("/", 1)
            d = float(den)
            return float(num) / d if d else 0.0
        return float(value)
    except ValueError:
        return 0.0


def _float(value: object, default: float = 0.0) -> float:
    try:
        return float(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return default


def media_probe_from_json(data: dict, path: Path) -> MediaProbe:
    streams = data.get("streams") or []
    fmt = data.get("format") or {}
    v = next((s for s in streams if isinstance(s, dict) and s.get("codec_type") == "video"), None)
    a = next((s for s in streams if isinstance(s, dict) and s.get("codec_type") == "audio"), None)
    if v is None:
        raise EngineError("render_failed", "Media file has no video stream.", detail="no video stream")
    fps = _rate(v.get("avg_frame_rate")) or _rate(v.get("r_frame_rate"))
    duration = _float(fmt.get("duration")) or _float(v.get("duration"))
    try:
        size = path.stat().st_size
    except OSError:
        size = int(_float(fmt.get("size")))
    return MediaProbe(
        width=int(v.get("width") or 0),
        height=int(v.get("height") or 0),
        fps=round(fps, 3),
        duration_s=round(duration, 3),
        video_codec=str(v.get("codec_name") or "unknown")[:120],
        audio_codec=str(a.get("codec_name"))[:120] if a and a.get("codec_name") else None,
        has_audio=a is not None,
        size_bytes=int(size),
    )
