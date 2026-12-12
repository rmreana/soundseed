"""ASGI middleware (pure ASGI, so checks run before routing and body parsing).

Order, outermost first (Gate A F-002/F-012):
  EdgeGuard      request id; loopback-only client AND server socket (403); exact Host allowlist (400);
                 security headers on every response; unhandled exception -> 500 envelope
  CORSMiddleware explicit origins, explicit methods/headers, no credentials
  MutationGuard  POST/PUT/PATCH/DELETE (OPTIONS skipped): `X-Soundseed-Client: web` (403), Origin
                 allowlist incl. rejecting `null` (403), token-bucket rate limit (429), strict content
                 types (415), Content-Length + streamed byte caps (413) — before any body parsing.
"""
from __future__ import annotations

import ipaddress
import json
import logging
import re
import threading
import time
import uuid

from soundseed_contracts.api import ErrorBody, ErrorResponse
from soundseed_contracts.secrets import redact

from app.config import Settings, normalized_origins

log = logging.getLogger("soundseed.http")

MUTATING = {"POST", "PUT", "PATCH", "DELETE"}
UPLOAD_PATH_RE = re.compile(r"^/api/v1/campaigns/[^/]+/(track|assets)/?$")
MULTIPART_OVERHEAD = 64 * 1024

SECURITY_HEADERS = [
    (b"x-content-type-options", b"nosniff"),
    (b"x-frame-options", b"DENY"),
    (b"referrer-policy", b"no-referrer"),
    (b"cross-origin-resource-policy", b"same-site"),
    (b"content-security-policy", b"default-src 'none'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'"),
    (b"permissions-policy", b"camera=(), microphone=(), geolocation=(), payment=(), usb=()"),
    (b"cache-control", b"no-store"),
]


def _header(scope, name: bytes) -> str | None:
    for k, v in scope.get("headers") or []:
        if k == name:
            return v.decode("latin-1")
    return None


def _request_id(scope) -> str:
    state = scope.setdefault("state", {})
    if not state.get("request_id"):
        state["request_id"] = uuid.uuid4().hex
    return state["request_id"]


async def send_error(scope, send, status: int, code: str, message: str, headers: list | None = None) -> None:
    body = ErrorResponse(error=ErrorBody(code=code, message=message, request_id=_request_id(scope)))
    payload = json.dumps(body.model_dump(exclude_none=True)).encode()
    hdrs = [(b"content-type", b"application/json"), (b"content-length", str(len(payload)).encode())]
    hdrs += headers or []
    await send({"type": "http.response.start", "status": status, "headers": hdrs})
    await send({"type": "http.response.body", "body": payload})


async def _drain(receive) -> None:
    """Consume nothing more; the connection is closed by the server after the response."""
    return


def is_loopback(host: str | None) -> bool:
    if not host:
        return False
    try:
        return ipaddress.ip_address(host.strip("[]").split("%")[0]).is_loopback
    except ValueError:
        return False


class EdgeGuard:
    def __init__(self, app, settings: Settings):
        self.app = app
        self.settings = settings
        self.trusted_hosts = settings.trusted_hosts
        # TestClient reports client "testclient"; only accepted in APP_ENV=test
        self.test_clients = {"testclient"} if settings.app_env == "test" else set()

    def _host_ok(self, scope) -> bool:
        host = _header(scope, b"host")
        if not host:
            return False
        host = host.strip().lower()
        if host.startswith("["):
            name = host.split("]")[0] + "]"
        else:
            name = host.rsplit(":", 1)[0] if host.count(":") == 1 else host
        return name in self.trusted_hosts

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            if scope["type"] == "websocket":
                await send({"type": "websocket.close", "code": 1008})
                return
            await self.app(scope, receive, send)
            return
        rid = _request_id(scope)
        client = (scope.get("client") or (None, None))[0]
        server = (scope.get("server") or (None, None))[0]
        if not (is_loopback(client) or client in self.test_clients):
            log.warning("rejected non-loopback client", extra={"request_id": rid})
            await send_error(scope, send, 403, "forbidden", "This API only accepts local connections.")
            return
        if server is not None and not (is_loopback(server) or server in ("testserver",) and self.test_clients):
            await send_error(scope, send, 403, "forbidden", "This API only accepts local connections.")
            return
        if not self._host_ok(scope):
            await send_error(scope, send, 400, "bad_request", "Invalid host header.")
            return
        is_docs = scope.get("path", "").startswith("/api/v1/openapi.json")
        started = False

        async def send_wrapper(message):
            nonlocal started
            if message["type"] == "http.response.start":
                started = True
                headers = [(k, v) for k, v in message.get("headers", []) if k.lower() not in
                           {h for h, _ in SECURITY_HEADERS} and k.lower() != b"server"]
                headers += SECURITY_HEADERS
                headers.append((b"x-request-id", rid.encode()))
                message = {**message, "headers": headers}
            await send(message)

        t0 = time.monotonic()
        try:
            await self.app(scope, receive, send_wrapper)
        except Exception as exc:  # noqa: BLE001 - last line of defense: envelope, no traceback
            log.error("unhandled error", extra={"request_id": rid, "path": scope.get("path", "")[:200],
                                                "error": redact(f"{type(exc).__name__}: {exc}",
                                                                self.settings.secret_values())[:1000]})
            if not started:
                await send_error(scope, send_wrapper, 500, "internal_error", "Internal server error")
        finally:
            if not is_docs:
                log.debug("request", extra={"request_id": rid, "method": scope.get("method"),
                                            "path": scope.get("path", "")[:200],
                                            "ms": round((time.monotonic() - t0) * 1000, 1)})


class TokenBucket:
    def __init__(self, per_minute: int, burst: int):
        self.rate = per_minute / 60.0
        self.burst = float(burst)
        self._state: dict[str, tuple[float, float]] = {}
        self._lock = threading.Lock()

    def take(self, key: str) -> float:
        """Returns 0 when allowed, else seconds to wait."""
        now = time.monotonic()
        with self._lock:
            tokens, last = self._state.get(key, (self.burst, now))
            tokens = min(self.burst, tokens + (now - last) * self.rate)
            if tokens >= 1:
                self._state[key] = (tokens - 1, now)
                return 0.0
            self._state[key] = (tokens, now)
            return (1 - tokens) / self.rate


class MutationGuard:
    def __init__(self, app, settings: Settings):
        self.app = app
        self.settings = settings
        self.origins = set(normalized_origins(settings))
        self.bucket = TokenBucket(settings.rate_limit_per_minute, settings.rate_limit_burst)

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or scope.get("method") not in MUTATING:
            await self.app(scope, receive, send)
            return
        if (_header(scope, b"x-soundseed-client") or "").strip() != "web":
            await send_error(scope, send, 403, "forbidden_client", "Missing or invalid X-Soundseed-Client header.")
            return
        origin = _header(scope, b"origin")
        if origin is not None and origin.strip().rstrip("/") not in self.origins:  # includes "null"
            await send_error(scope, send, 403, "forbidden_origin", "Origin not allowed.")
            return
        # On loopback every client is 127.0.0.1, so this bucket is effectively global (F-018).
        wait = self.bucket.take((scope.get("client") or ("local",))[0] or "local")
        if wait > 0:
            await send_error(scope, send, 429, "rate_limited", "Too many requests. Slow down.",
                             [(b"retry-after", str(max(1, int(wait + 0.999))).encode())])
            return

        path = scope.get("path", "")
        is_upload = scope["method"] == "POST" and bool(UPLOAD_PATH_RE.match(path))
        ctype = (_header(scope, b"content-type") or "").split(";")[0].strip().lower()
        cl_raw = _header(scope, b"content-length")
        chunked = "chunked" in (_header(scope, b"transfer-encoding") or "").lower()
        try:
            content_length = int(cl_raw) if cl_raw is not None else None
        except ValueError:
            await send_error(scope, send, 400, "bad_request", "Invalid Content-Length.")
            return
        if content_length is not None and content_length < 0:
            await send_error(scope, send, 400, "bad_request", "Invalid Content-Length.")
            return
        has_body = chunked or (content_length or 0) > 0

        if is_upload:
            if ctype != "multipart/form-data":
                await send_error(scope, send, 415, "unsupported_media_type", "Uploads must be multipart/form-data.")
                return
            limit = self.settings.max_upload_bytes + MULTIPART_OVERHEAD
        else:
            if has_body and ctype != "application/json":
                await send_error(scope, send, 415, "unsupported_media_type", "Request bodies must be application/json.")
                return
            limit = self.settings.max_json_body_bytes
        if content_length is not None and content_length > limit:
            await send_error(scope, send, 413, "payload_too_large", "Request body is too large.")
            return

        if not is_upload:
            # Buffer the (small) JSON body completely, enforcing the cap while reading, then replay it.
            body = bytearray()
            more = True
            while more:
                message = await receive()
                if message["type"] == "http.disconnect":
                    return
                body += message.get("body", b"")
                if len(body) > limit:
                    await send_error(scope, send, 413, "payload_too_large", "Request body is too large.")
                    return
                more = message.get("more_body", False)
            sent = False

            async def replay():
                nonlocal sent
                if not sent:
                    sent = True
                    return {"type": "http.request", "body": bytes(body), "more_body": False}
                return await receive()

            await self.app(scope, replay, send)
            return

        # Uploads: stream through, counting bytes; the route streams to disk and enforces the file cap.
        received = 0

        async def counting_receive():
            nonlocal received
            message = await receive()
            if message["type"] == "http.request":
                received += len(message.get("body", b""))
                if received > limit:
                    from app.utils.errors import AppError

                    raise AppError(413, "payload_too_large", "Upload is too large.")
            return message

        await self.app(scope, counting_receive, send)
