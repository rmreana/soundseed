"""Streaming multipart reader for hostile uploads (Gate A F-009).

Exactly one part, named `file`, carrying a filename; streamed straight to `<work_dir>/<random>` (no
client-derived name or extension) while counting bytes; aborts with 413 once the cap is exceeded.
The caller owns `work_dir` (a fresh temp dir inside the storage root) and removes it in `finally`.
"""
from __future__ import annotations

import os
import uuid
from pathlib import Path

from python_multipart.multipart import MultipartParser, parse_options_header
from starlette.requests import ClientDisconnect, Request

from app.utils.errors import AppError, bad_request

_MAX_PARTS = 1


class _State:
    def __init__(self, dest: Path, max_bytes: int):
        self.dest = dest
        self.max_bytes = max_bytes
        self.parts = 0
        self.header_field = b""
        self.header_value = b""
        self.headers: dict[bytes, bytes] = {}
        self.fh = None
        self.written = 0
        self.filename: str | None = None
        self.got_file = False


async def receive_single_file(request: Request, work_dir: Path, max_bytes: int) -> tuple[Path, str | None]:
    mt, params = parse_options_header(request.headers.get("content-type", ""))
    boundary = params.get(b"boundary")
    if mt != b"multipart/form-data" or not boundary or len(boundary) > 200:
        raise AppError(415, "unsupported_media_type", "Uploads must be multipart/form-data.")
    dest = work_dir / uuid.uuid4().hex
    st = _State(dest, max_bytes)

    def on_part_begin():
        st.parts += 1
        if st.parts > _MAX_PARTS:
            raise bad_request("Send exactly one multipart part named 'file'.")
        st.headers = {}

    def on_header_field(data, start, end):
        st.header_field += data[start:end]

    def on_header_value(data, start, end):
        st.header_value += data[start:end]

    def on_header_end():
        st.headers[st.header_field.lower()] = st.header_value
        st.header_field = b""
        st.header_value = b""

    def on_headers_finished():
        _, opts = parse_options_header(st.headers.get(b"content-disposition", b""))
        if opts.get(b"name") != b"file" or b"filename" not in opts:
            raise bad_request("Send exactly one multipart part named 'file'.")
        st.filename = opts[b"filename"].decode("utf-8", "replace")
        fd = os.open(st.dest, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        st.fh = os.fdopen(fd, "wb")
        st.got_file = True

    def on_part_data(data, start, end):
        if st.fh is None:
            raise bad_request("Malformed multipart body.")
        st.written += end - start
        if st.written > st.max_bytes:
            raise AppError(413, "payload_too_large", "Upload is too large.")
        st.fh.write(data[start:end])

    def on_part_end():
        if st.fh is not None:
            st.fh.close()
            st.fh = None

    parser = MultipartParser(boundary, {
        "on_part_begin": on_part_begin, "on_header_field": on_header_field, "on_header_value": on_header_value,
        "on_header_end": on_header_end, "on_headers_finished": on_headers_finished,
        "on_part_data": on_part_data, "on_part_end": on_part_end,
    }, max_header_count=8, max_header_size=4096)
    try:
        async for chunk in request.stream():
            if chunk:
                parser.write(chunk)
        parser.finalize()
    except AppError:
        raise
    except ClientDisconnect:
        raise bad_request("Upload interrupted.") from None
    except Exception:  # noqa: BLE001 - malformed multipart
        raise bad_request("Malformed multipart body.") from None
    finally:
        if st.fh is not None:
            st.fh.close()
    if not st.got_file or st.written == 0:
        raise bad_request("Send exactly one non-empty multipart part named 'file'.")
    return dest, st.filename
