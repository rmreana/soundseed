"""Untrusted-upload validation and canonical transcoding with ffprobe/ffmpeg.

Security properties (see CLAUDE.md):
- argument arrays only, ``shell=False``, stdin closed, explicit timeout, process killed on timeout;
- captured output is bounded (spooled to temp files, read with a byte cap);
- executables are resolved to absolute paths; the child gets its own process group, killed on timeout;
- inputs are passed as ``file:<absolute path>`` with ``-protocol_whitelist file`` and a fixed
  ``-format_whitelist`` (Gate A F-001), so a path can never be read as an option, another protocol, or a
  script-like demuxer (concat/ffconcat, hls, image2, lavfi, subtitles); magic bytes are checked first;
- the format is decided from ffprobe's content sniffing, never from the file name;
- errors raised as ``EngineError`` never contain filesystem paths or raw tool output.
"""
from __future__ import annotations

import json
import math
import os
import re
import shutil
import signal
import subprocess
import tempfile
import uuid
from dataclasses import dataclass
from pathlib import Path

from soundseed_contracts.engines import EngineError, EngineSettings
from soundseed_contracts.models import NormalizedTrack, TrackInfo

MAX_PROBE_OUTPUT = 256 * 1024
MAX_STDERR = 64 * 1024
# Gate A F-001: the only demuxers FFmpeg may use on an untrusted upload / on our own WAV.
UPLOAD_FORMATS = "mp3,wav,mov,mp4,m4a,3gp,3g2,mj2"
CANONICAL_FORMATS = "wav"
ACCEPTED_FORMAT_NAMES = {"mp3", "wav", "mov,mp4,m4a,3gp,3g2,mj2"}
MIN_AUDIO_S = 5.0  # contract minimum segment length: shorter tracks cannot yield an excerpt
MIN_PROBE_SCORE = 25  # ffprobe format-detection confidence (0-100); lower = guess
CANONICAL_SR = 44100
CANONICAL_CHANNELS = 2

_PATHLIKE_RE = re.compile(r"(file:)?/[^\s'\"]+")


class _ToolTimeout(Exception):
    pass


def _scrub(text: str) -> str:
    """Remove path-like tokens from tool diagnostics (logged as `detail` only)."""
    return _PATHLIKE_RE.sub("<path>", text)[:300]


def resolve_tool(name: str) -> str:
    """Absolute path of an executable (settings may give a bare name such as "ffmpeg")."""
    found = name if os.path.isabs(name) else shutil.which(name)
    if not found or not os.path.isfile(found) or not os.access(found, os.X_OK):
        raise EngineError(
            "media_tools_unavailable", "Audio tools are not available on the server.",
            detail=f"executable not found: {Path(name).name}",
        )
    return os.path.abspath(found)


def _kill_group(proc: subprocess.Popen) -> None:
    try:
        os.killpg(proc.pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError):
        pass
    try:
        proc.kill()
    except ProcessLookupError:
        pass
    proc.wait()


def run_tool(cmd: list[str], timeout_s: float, max_stdout: int = MAX_PROBE_OUTPUT) -> tuple[int, bytes, bytes]:
    """Run an external tool safely; return (returncode, stdout[:cap], stderr[:64 KB]).

    The child runs in its own session (process group) and the whole group is killed on
    timeout or on any exception (F-019). Output is spooled to temp files and read with a cap.
    Raises EngineError("media_tools_unavailable") if the binary is missing and _ToolTimeout
    if it exceeds ``timeout_s``.
    """
    cmd = [resolve_tool(cmd[0]), *cmd[1:]]
    with tempfile.TemporaryFile() as out, tempfile.TemporaryFile() as err:
        try:
            proc = subprocess.Popen(
                cmd, stdin=subprocess.DEVNULL, stdout=out, stderr=err, shell=False,
                close_fds=True, start_new_session=True,
            )
        except OSError as exc:
            raise EngineError(
                "media_tools_unavailable", "Audio tools are not available on the server.",
                detail=f"cannot start {Path(cmd[0]).name}: {type(exc).__name__}",
            ) from None
        try:
            rc = proc.wait(timeout=timeout_s)
        except subprocess.TimeoutExpired:
            raise _ToolTimeout() from None
        finally:
            if proc.poll() is None:
                _kill_group(proc)
        out.seek(0)
        stdout = out.read(max_stdout + 1)
        err.seek(0)
        stderr = err.read(MAX_STDERR)
    if len(stdout) > max_stdout:
        raise EngineError("unsupported_media", "The file could not be read as audio.", detail="probe output too large")
    return rc, stdout, stderr


def _has_audio_magic(path: Path) -> bool:
    """Cheap content precheck before any FFmpeg demuxer sees the file (F-001 defence in depth)."""
    try:
        with open(path, "rb") as fh:
            head = fh.read(12)
    except OSError:
        return False
    if len(head) < 12:
        return False
    if head[:4] in (b"RIFF", b"RF64") and head[8:12] == b"WAVE":
        return True
    if head[:3] == b"ID3":
        return True
    if head[0] == 0xFF and (head[1] & 0xE0) == 0xE0 and (head[1] & 0x06) != 0:  # MPEG audio frame sync, layer set
        return True
    return head[4:8] == b"ftyp"  # ISO BMFF (m4a/mp4/mov)


@dataclass(frozen=True)
class ProbeResult:
    container: str  # canonical short name: "mp3" | "wav" | "m4a" | raw format_name
    format_name: str
    codec: str
    duration_s: float
    sample_rate: int
    channels: int
    accepted: bool  # container/codec pair is one we accept for uploads


def _float(v: object) -> float | None:
    try:
        f = float(v)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return None
    return f if math.isfinite(f) else None


def _classify(format_name: str, codec: str) -> tuple[str, bool]:
    fmts = set(format_name.split(","))
    if "wav" in fmts and codec.startswith("pcm_"):
        return "wav", True
    if "mp3" in fmts and codec == "mp3":
        return "mp3", True
    if fmts & {"mov", "mp4", "m4a"} and codec == "aac":
        return "m4a", True
    return format_name[:40] or "unknown", False


def probe_audio(path: Path, settings: EngineSettings, formats: str = UPLOAD_FORMATS) -> ProbeResult:
    """ffprobe ``path`` and describe its first audio stream.

    Raises EngineError("unsupported_media") when the file is not decodable audio,
    has no audio stream, has real video streams, or has zero/unknown duration.
    """
    src = Path(path).resolve()
    if not src.is_file():
        raise EngineError("unsupported_media", "The audio file is missing or unreadable.", detail="not a regular file")
    cmd = [
        settings.ffprobe_path,
        "-hide_banner", "-v", "error",
        "-protocol_whitelist", "file",
        "-format_whitelist", formats,
        "-print_format", "json",
        "-show_entries",
        ("format=format_name,duration,probe_score:"
        "stream=index,codec_type,codec_name,sample_rate,channels,duration:"
        "stream_disposition=attached_pic"),
        f"file:{src}",
    ]
    try:
        rc, out, err = run_tool(cmd, settings.subprocess_timeout_s)
    except _ToolTimeout:
        raise EngineError("unsupported_media", "The file took too long to inspect.", detail="ffprobe timeout") from None
    unsupported = "The file is not a supported audio file (MP3, WAV or M4A/AAC)."
    if rc != 0:
        raise EngineError("unsupported_media", unsupported, detail=f"ffprobe rc={rc}: {_scrub(err.decode('utf-8', 'replace'))}")
    try:
        data = json.loads(out.decode("utf-8", "replace"))
    except json.JSONDecodeError:
        raise EngineError("unsupported_media", unsupported, detail="ffprobe output not JSON") from None
    fmt = data.get("format") or {}
    streams = data.get("streams") or []
    if not isinstance(fmt, dict) or not isinstance(streams, list):
        raise EngineError("unsupported_media", unsupported, detail="unexpected ffprobe structure")
    score = _float(fmt.get("probe_score"))
    if score is None or score < MIN_PROBE_SCORE:
        raise EngineError("unsupported_media", unsupported, detail=f"low probe score {score}")
    audio = [s for s in streams if isinstance(s, dict) and s.get("codec_type") == "audio"]
    video = [
        s for s in streams
        if isinstance(s, dict) and s.get("codec_type") == "video"
        and (s.get("disposition") or {}).get("attached_pic") != 1
    ]
    if not audio:
        raise EngineError("unsupported_media", "The file contains no audio.", detail="no audio stream")
    if video:
        raise EngineError("unsupported_media", "Video files are not accepted; upload an audio file.", detail="has video stream")
    a = audio[0]
    format_name = str(fmt.get("format_name") or "")
    if format_name not in ACCEPTED_FORMAT_NAMES or format_name.split(",")[0] not in formats.split(","):
        raise EngineError("unsupported_media", unsupported, detail=f"format not allowed: {format_name[:40]}")
    codec = str(a.get("codec_name") or "unknown")
    container, accepted = _classify(format_name, codec)
    duration = _float(fmt.get("duration")) or _float(a.get("duration"))
    if duration is None or duration <= 0:
        raise EngineError("unsupported_media", "The audio duration could not be determined.", detail="zero/unknown duration")
    sr = int(_float(a.get("sample_rate")) or 0)
    ch = int(_float(a.get("channels")) or 0)
    if sr <= 0 or ch <= 0:
        raise EngineError("unsupported_media", unsupported, detail="missing sample rate/channels")
    return ProbeResult(container, format_name, codec[:40], duration, sr, ch, accepted)


def _track_info(p: ProbeResult) -> TrackInfo:
    return TrackInfo(
        duration_s=round(p.duration_s, 3), sample_rate=p.sample_rate, channels=p.channels,
        codec=p.codec, container=p.container,
    )


def normalize(src: Path, dst_dir: Path, settings: EngineSettings) -> NormalizedTrack:
    """Validate an untrusted upload by content and transcode it to canonical WAV in ``dst_dir``."""
    max_s = float(settings.max_audio_duration_s)
    try:
        size = Path(src).stat().st_size
    except OSError:
        raise EngineError("unsupported_media", "The audio file is missing or unreadable.", detail="stat failed") from None
    if size > settings.max_upload_bytes:
        raise EngineError("unsupported_media", "The file is larger than the upload limit.", detail="too many bytes")

    if not _has_audio_magic(Path(src)):
        raise EngineError("unsupported_media", "The file is not a supported audio file (MP3, WAV or M4A/AAC).", detail="magic bytes")
    probe = probe_audio(src, settings)
    if not probe.accepted:
        raise EngineError(
            "unsupported_media", "The file is not a supported audio file (MP3, WAV or M4A/AAC).",
            detail=f"rejected container/codec {probe.container}/{probe.codec}",
        )
    if probe.duration_s > max_s:
        raise EngineError("audio_too_long", f"The audio is longer than the {int(max_s)} s limit.", detail=f"{probe.duration_s:.1f}s")
    if probe.duration_s < MIN_AUDIO_S:
        raise EngineError("unsupported_media", f"The audio is shorter than {MIN_AUDIO_S:.0f} s.", detail=f"{probe.duration_s:.2f}s")

    out_dir = Path(dst_dir).resolve()
    if not out_dir.is_dir():
        raise EngineError("unsupported_media", "Could not store the audio.", detail="dst_dir missing")
    dst = (out_dir / f"track-{uuid.uuid4().hex}.wav").resolve()
    if dst.parent != out_dir:  # defensive: name is ours, but verify containment
        raise EngineError("unsupported_media", "Could not store the audio.", detail="path containment")

    cmd = [
        settings.ffmpeg_path,
        "-hide_banner", "-v", "error", "-nostdin", "-n",
        "-protocol_whitelist", "file",
        "-format_whitelist", UPLOAD_FORMATS,
        "-i", f"file:{Path(src).resolve()}",
        "-map", "0:a:0", "-vn", "-sn", "-dn", "-map_metadata", "-1",
        "-t", f"{max_s + 1:.3f}",  # never decode beyond the limit, whatever the header claims
        "-ac", str(CANONICAL_CHANNELS), "-ar", str(CANONICAL_SR), "-c:a", "pcm_s16le",
        "-fflags", "+bitexact", "-flags:a", "+bitexact",
        "-f", "wav", f"file:{dst}",
    ]
    ok = False
    try:
        try:
            rc, _, err = run_tool(cmd, settings.subprocess_timeout_s, max_stdout=MAX_STDERR)
        except _ToolTimeout:
            raise EngineError("unsupported_media", "The audio took too long to convert.", detail="ffmpeg timeout", retryable=True) from None
        if rc != 0 or not dst.is_file():
            raise EngineError(
                "unsupported_media", "The audio could not be decoded; the file may be corrupt.",
                detail=f"ffmpeg rc={rc}: {_scrub(err.decode('utf-8', 'replace'))}",
            )
        out = probe_audio(dst, settings, formats=CANONICAL_FORMATS)
        if out.duration_s > max_s + 0.05:
            raise EngineError("audio_too_long", f"The audio is longer than the {int(max_s)} s limit.", detail="decoded over limit")
        if out.duration_s < MIN_AUDIO_S or out.duration_s < 0.5 * probe.duration_s:
            raise EngineError(
                "unsupported_media", "The audio could not be fully decoded; the file may be truncated or corrupt.",
                detail=f"decoded {out.duration_s:.2f}s of declared {probe.duration_s:.2f}s",
            )
        ok = True
        return NormalizedTrack(path=dst, source_info=_track_info(probe), info=_track_info(out))
    finally:
        if not ok:
            dst.unlink(missing_ok=True)
