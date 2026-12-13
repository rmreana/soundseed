"""The single egress module (Gate A F-008): every outbound HTTP call goes here.

Guarantees:
- only hosts in ``EGRESS_HOSTS`` (and the caller's narrower allowlist);
  HTTPS only, port 443 only, no userinfo;
- DNS is resolved here and EVERY returned address must be public (private,
  loopback, link-local, multicast, reserved, unspecified, CGNAT, NAT64/6to4/
  Teredo-embedded private... are refused); the TCP connection goes to the
  vetted IP (no second lookup -> no DNS-rebinding window) while TLS still
  verifies the certificate for the hostname;
- redirects are never followed automatically: each hop is re-validated (max 3)
  and credentials are dropped on cross-host hops;
- ``spend is None`` => no call. ``spend.authorize`` runs before EVERY attempt
  (each retry and each redirect hop) and ``spend.record`` after every attempt
  (F-003); a paid attempt that may have been billed but returned no usable
  response (timeout after sending, broken/oversized body) is settled at the
  RESERVED estimate, never at 0 (see ``AttemptOutcome``);
- HTTP-status failures carry ``EngineError.status_code`` (int);
- per-phase timeouts plus an overall deadline, bounded retries (none for paid
  calls unless asked), streamed size caps, content-type allowlist;
- nothing here logs; errors carry no headers, bodies, keys or full URLs.
"""
from __future__ import annotations

import ipaddress
import json as _json
import re
import socket
import ssl
import time
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol
from urllib.parse import urljoin, urlsplit

import certifi
import httpcore
from soundseed_contracts.engines import EngineError, EngineSettings, SpendGuard
from soundseed_contracts.models import ProviderUsageRecord

# Frozen egress allowlist. Pexels: images.pexels.com is the host of every photo
# `src` URL in the documented API responses. Pexels video file links point at
# player.vimeo.com (which redirects to undocumented CDN hosts), so videos are
# intentionally NOT allowlisted. Google Gemini (generateContent, LLM + images): images come back inline as
# base64 in the JSON body, so no media/CDN host is allowlisted for it.
EGRESS_HOSTS = frozenset({"api.anthropic.com", "api.pexels.com", "images.pexels.com",
                          "generativelanguage.googleapis.com"})

REDIRECT_CODES = {301, 302, 303, 307, 308}
RETRY_STATUS = {429, 500, 502, 503, 504}
SENSITIVE_HEADERS = {"authorization", "x-api-key", "x-goog-api-key", "cookie", "proxy-authorization",
                     "anthropic-api-key"}
MAX_JSON_BYTES = 4 * 1024 * 1024
# Transport failures that happen before the request could reach the provider (nothing can be billed).
_NOT_SENT_ERRORS = (httpcore.ConnectError, httpcore.ConnectTimeout, httpcore.PoolTimeout,
                    httpcore.UnsupportedProtocol, httpcore.LocalProtocolError, ssl.SSLError, OSError)


_HEADER_NAME_CHARS = frozenset("!#$%&'*+-.^_`|~0123456789abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ")
MAX_HEADER_VALUE_CHARS = 8192


def _header_ok(name: object, value: object) -> bool:
    """RFC 9110 token name; value of visible ASCII with inner spaces/tabs only (no CR/LF/NUL, no non-ASCII)."""
    if not isinstance(name, str) or not isinstance(value, str) or not name or len(value) > MAX_HEADER_VALUE_CHARS:
        return False
    if not set(name) <= _HEADER_NAME_CHARS:
        return False
    if value != value.strip(" \t"):
        return False
    return all(0x21 <= ord(ch) <= 0x7E or ch in " \t" for ch in value)


def validate_headers(headers: dict[str, str]) -> None:
    """F-033: refuse unsendable outbound headers BEFORE any spend authorization or connection.

    The error is fixed: it names neither the header nor its value (a mistyped key must never end up in an
    exception, a log line or a response)."""
    for name, value in headers.items():
        if not _header_ok(name, value):
            raise EngineError("provider_unavailable", "The provider request could not be built. Check the "
                              "configured API key.", retryable=False, detail="invalid outbound header")


def _err(code: str, message: str, detail: str, retryable: bool = False) -> EngineError:
    return EngineError(code, message, retryable=retryable, detail=detail)


def _http_err(status: int, message: str, retryable: bool) -> EngineError:
    """Error for an unexpected HTTP status: structured ``status_code`` (callers must not parse ``detail``)."""
    exc = _err("provider_unavailable", message, f"http {status}", retryable=retryable)
    exc.status_code = int(status)  # type: ignore[attr-defined]
    return exc


def http_status_of(exc: BaseException) -> int | None:
    """The HTTP status of an egress error, or None when the failure was not an HTTP status."""
    status = getattr(exc, "status_code", None)
    return status if isinstance(status, int) and not isinstance(status, bool) else None


# ---- URL & address validation ------------------------------------------------
def validate_url(url: str, allowed_hosts: frozenset[str]) -> tuple[str, str]:
    """Return (normalized_url, host) or raise. No DNS here."""
    bad = "Provider returned an invalid link."
    if not isinstance(url, str) or len(url) > 4096 or any(c in url for c in "\r\n\t\x00 \\"):
        raise _err("invalid_provider_response", bad, "malformed url")
    parts = urlsplit(url)
    if parts.scheme.lower() != "https":
        raise _err("invalid_provider_response", bad, "non-https url refused")
    if parts.username is not None or parts.password is not None or "@" in parts.netloc:
        raise _err("invalid_provider_response", bad, "userinfo in url refused")
    host = (parts.hostname or "").lower().rstrip(".")
    try:
        port = parts.port
    except ValueError:
        raise _err("invalid_provider_response", bad, "bad port") from None
    if port not in (None, 443):
        raise _err("invalid_provider_response", bad, "non-443 port refused")
    if not host or host not in allowed_hosts:
        raise _err("invalid_provider_response", bad, "host not allowlisted")
    return parts._replace(scheme="https", netloc=host, fragment="").geturl(), host


_HOST_LABEL = r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?"
_HOSTNAME_RE = re.compile(rf"^(?=.{{1,253}}$){_HOST_LABEL}(?:\.{_HOST_LABEL})+$")


def is_reportable_hostname(host: object) -> bool:
    """A DNS hostname (lowercase letters, digits, '-', '.'; not an IP literal): safe to show in a report."""
    return isinstance(host, str) and bool(_HOSTNAME_RE.match(host)) and not host.replace(".", "").isdigit()


def reportable_hostname(url: object) -> str:
    """The hostname of a provider result URL (https, port 443, no userinfo), validated as a DNS hostname, or
    raise a fixed error. Used to refuse a non-allowlisted media host while naming ONLY the host (never the path,
    query or a token) so it can be reviewed."""
    bad = "Provider returned an invalid link."
    if not isinstance(url, str) or len(url) > 4096 or any(c in url for c in "\r\n\t\x00 \\"):
        raise _err("invalid_provider_response", bad, "malformed media url")
    parts = urlsplit(url)
    if parts.scheme.lower() != "https":
        raise _err("invalid_provider_response", bad, "non-https media url refused")
    if parts.username is not None or parts.password is not None or "@" in parts.netloc:
        raise _err("invalid_provider_response", bad, "userinfo in media url refused")
    try:
        port = parts.port
    except ValueError:
        raise _err("invalid_provider_response", bad, "bad media url port") from None
    if port not in (None, 443):
        raise _err("invalid_provider_response", bad, "non-443 media url refused")
    host = (parts.hostname or "").lower().rstrip(".")
    if not is_reportable_hostname(host):
        raise _err("invalid_provider_response", bad, "media url host is not a valid hostname")
    return host


def ip_is_public(ip_text: str) -> bool:
    try:
        ip = ipaddress.ip_address(ip_text.split("%", 1)[0])
    except ValueError:
        return False
    if isinstance(ip, ipaddress.IPv6Address):
        if ip.teredo is not None:
            return False
        embedded = ip.ipv4_mapped or ip.sixtofour
        if embedded is None and ip in ipaddress.ip_network("64:ff9b::/96"):
            embedded = ipaddress.IPv4Address(int(ip) & 0xFFFFFFFF)
        if embedded is not None:
            ip = embedded
    return not (
        ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_multicast
        or ip.is_reserved or ip.is_unspecified or not ip.is_global
    )


Resolver = Callable[[str, int], list[str]]


def system_resolver(host: str, port: int) -> list[str]:
    out: list[str] = []
    for info in socket.getaddrinfo(host, port, type=socket.SOCK_STREAM, proto=socket.IPPROTO_TCP):
        addr = str(info[4][0])
        if addr not in out:
            out.append(addr)
    return out


def vet_host(host: str, resolver: Resolver) -> str:
    """Resolve and return ONE vetted public IP; refuse if ANY address is non-public."""
    try:
        ips = resolver(host, 443)
    except (OSError, UnicodeError):
        raise _err("provider_unavailable", "Provider is unreachable.", "dns resolution failed", retryable=True) from None
    if not ips:
        raise _err("provider_unavailable", "Provider is unreachable.", "no dns results", retryable=True)
    if not all(ip_is_public(ip) for ip in ips):
        raise _err("provider_unavailable", "Provider address refused.", "resolved to non-public address")
    return ips[0]


# ---- transport ---------------------------------------------------------------
@dataclass
class RawResponse:
    status: int
    headers: dict[str, str]
    chunks: Iterator[bytes]
    close: Callable[[], None] = lambda: None


@dataclass
class OutboundRequest:
    method: str
    url: str
    host: str
    ip: str
    headers: dict[str, str] = field(default_factory=dict)
    body: bytes | None = None
    timeout_s: float = 30.0


class Transport(Protocol):
    def __call__(self, req: OutboundRequest) -> RawResponse: ...


class _PinnedBackend(httpcore.SyncBackend):
    """Connects only to the pre-vetted IP of the one expected host."""

    def __init__(self, host: str, ip: str):
        self._host, self._ip = host, ip

    def connect_tcp(self, host, port, timeout=None, local_address=None, socket_options=None):  # type: ignore[override]
        if str(host).lower().rstrip(".") != self._host or int(port) != 443:
            raise httpcore.ConnectError("unexpected connection target")
        return super().connect_tcp(self._ip, port, timeout=timeout, local_address=local_address, socket_options=socket_options)

    def connect_unix_socket(self, *a, **k):  # pragma: no cover - never allowed
        raise httpcore.ConnectError("unix sockets not allowed")


def tls_context() -> ssl.SSLContext:
    """Verifying TLS context over the certifi CA bundle (same trust store httpx uses by default).

    python.org macOS builds ship no system CA file, so ``create_default_context()`` alone yields an EMPTY
    trust store and every handshake fails (found in the first live run). Regression-tested.
    """
    return ssl.create_default_context(cafile=certifi.where())


def httpcore_transport(req: OutboundRequest) -> RawResponse:
    pool = httpcore.ConnectionPool(
        ssl_context=tls_context(),
        network_backend=_PinnedBackend(req.host, req.ip),
        max_connections=1,
        retries=0,
    )
    t = req.timeout_s
    cm = pool.stream(
        req.method,
        req.url,
        headers=[(k.encode("latin-1"), v.encode("latin-1")) for k, v in req.headers.items()],
        content=req.body,
        extensions={"timeout": {"connect": min(t, 10.0), "read": t, "write": t, "pool": t}},
    )
    try:
        resp = cm.__enter__()
    except BaseException:
        pool.close()
        raise

    def _close() -> None:
        try:
            cm.__exit__(None, None, None)
        finally:
            pool.close()

    headers = {k.decode("latin-1").lower(): v.decode("latin-1") for k, v in resp.headers}
    return RawResponse(resp.status, headers, resp.iter_stream(), _close)


# ---- client ------------------------------------------------------------------
@dataclass
class HttpResult:
    status: int
    url: str
    content_type: str
    headers: dict[str, str]
    body: bytes | None = None
    path: Path | None = None
    size: int = 0


# AttemptOutcome.kind values
OUTCOME_OK = "ok"  # complete response read (result is not None)
OUTCOME_NOT_SENT = "not_sent"  # connection never established: the provider cannot have billed it
OUTCOME_HTTP_STATUS = "http_status"  # provider answered with a non-200 status (redirects included)
OUTCOME_INCOMPLETE = "incomplete"  # request (maybe) processed, no usable response: timeout after sending,
#                                    broken/oversized/refused 200 body -> may have been billed


@dataclass(frozen=True)
class AttemptOutcome:
    """Passed to ``usage(result, outcome)`` so an adapter can settle each attempt correctly.

    ``reserved_cost_usd`` is what ``spend.authorize`` reserved for this attempt (0 for free calls and
    redirect hops). A paid adapter should settle ``incomplete`` at the reserved estimate (pessimistic).
    """

    kind: str
    reserved_cost_usd: float
    status_code: int | None = None


UsageFn = Callable[[HttpResult | None, AttemptOutcome], ProviderUsageRecord]

# F-032 (manager decision, conservative): server errors may have failed AFTER generation, so a paid
# attempt answered with one of these settles at its reservation. 4xx (incl. 408/429) and other 5xx such
# as Anthropic's 529 "overloaded" are rejections before generation -> $0. Any other non-200 status
# (1xx/2xx/3xx) settles at the reservation (F-039), see ``settles_at_zero``.
PESSIMISTIC_ERROR_STATUSES = frozenset({500, 502, 503, 504})


def settles_at_zero(outcome: AttemptOutcome) -> bool:
    """True when a paid attempt cannot have been billed. Shared by every paid adapter so they settle
    failures identically.

    Zero ONLY for: never sent; an HTTP 4xx refusal (incl. 408/429); a 5xx OUTSIDE
    ``PESSIMISTIC_ERROR_STATUSES`` (e.g. Anthropic 529 "overloaded": rejected before generation, F-032).
    Everything else settles at the reservation (F-039): an unexpected 1xx/2xx (201/202/204 may mean the
    provider ACCEPTED and will bill the job), a 3xx, 500/502/503/504, a missing status, and every
    non-HTTP-status outcome (ok/incomplete)."""
    if outcome.kind == OUTCOME_NOT_SENT:
        return True
    if outcome.kind != OUTCOME_HTTP_STATUS:
        return False
    status = outcome.status_code
    if not isinstance(status, int) or isinstance(status, bool):
        return False
    if 400 <= status < 500:
        return True
    return 500 <= status < 600 and status not in PESSIMISTIC_ERROR_STATUSES


class EgressClient:
    """Public API (stable):

    ``EgressClient(settings, allowed_hosts, transport=None, resolver=None)``

    ``request_json(method, url, *, headers=None, json=None, spend, capability, provider,
    estimated_cost_usd=0.0, paid=False, usage=None, max_bytes=MAX_JSON_BYTES, max_retries=None) -> Any``

    ``download(url, dst, *, spend, capability, provider, content_types, max_bytes=None,
    estimated_cost_usd=0.0, paid=False, max_retries=None) -> HttpResult``

    ``usage(result_or_None, outcome: AttemptOutcome) -> ProviderUsageRecord`` lets the caller report actual
    usage (e.g. tokens) for EVERY attempt. Without it: ``not_sent`` settles at 0, anything else at the reserved
    estimate (pessimistic). HTTP-status errors carry ``EngineError.status_code``.
    ``max_retries`` defaults to ``settings.http_max_retries`` for free calls and 0 for paid calls.
    """

    def __init__(
        self,
        settings: EngineSettings,
        allowed_hosts: Iterable[str],
        transport: Transport | None = None,
        *,
        resolver: Resolver | None = None,
        sleep: Callable[[float], None] = time.sleep,
    ):
        hosts = frozenset(h.lower().rstrip(".") for h in allowed_hosts)
        if not hosts or not hosts <= EGRESS_HOSTS:
            raise ValueError("allowed_hosts must be a non-empty subset of EGRESS_HOSTS")
        self.allowed_hosts = hosts
        self.timeout_s = float(settings.http_timeout_s)
        self.max_bytes = int(settings.max_download_bytes)
        self.default_retries = max(0, min(int(settings.http_max_retries), 5))
        self.max_redirects = 3
        self.resolver = resolver or system_resolver
        self.transport = transport or httpcore_transport
        self.sleep = sleep

    # -- public --
    def request_json(
        self,
        method: str,
        url: str,
        *,
        headers: dict[str, str] | None = None,
        json: Any = None,
        spend: SpendGuard | None,
        capability: str,
        provider: str,
        estimated_cost_usd: float = 0.0,
        paid: bool = False,
        usage: UsageFn | None = None,
        max_bytes: int = MAX_JSON_BYTES,
        max_retries: int | None = None,
    ) -> Any:
        body = None
        hdrs = dict(headers or {})
        if json is not None:
            body = _json.dumps(json, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
            hdrs.setdefault("Content-Type", "application/json")
        res = self._request(method, url, hdrs, body, spend=spend, capability=capability, provider=provider,
                            cost=estimated_cost_usd, paid=paid, usage=usage, content_types={"application/json"},
                            cap=max_bytes, dst=None, max_retries=max_retries)
        try:
            return _json.loads((res.body or b"").decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            raise _err("invalid_provider_response", "Provider returned invalid data.", "invalid json") from None

    def download(
        self,
        url: str,
        dst: Path,
        *,
        spend: SpendGuard | None,
        capability: str,
        provider: str,
        content_types: Iterable[str],
        max_bytes: int | None = None,
        estimated_cost_usd: float = 0.0,
        paid: bool = False,
        headers: dict[str, str] | None = None,
        max_retries: int | None = None,
    ) -> HttpResult:
        return self._request("GET", url, dict(headers or {}), None, spend=spend, capability=capability,
                             provider=provider, cost=estimated_cost_usd, paid=paid, usage=None,
                             content_types={c.lower() for c in content_types}, cap=max_bytes or self.max_bytes,
                             dst=Path(dst), max_retries=max_retries)

    # -- internals --
    def _request(self, method, url, headers, body, *, spend, capability, provider, cost, paid, usage,
                 content_types, cap, dst, max_retries) -> HttpResult:
        if spend is None:
            raise _err("consent_required", "External providers are not enabled for this campaign.", "no spend guard")
        method = method.upper()
        if method not in ("GET", "POST"):
            raise ValueError("unsupported method")
        retries = (0 if paid else self.default_retries) if max_retries is None else max(0, min(int(max_retries), 5))
        cap = min(int(cap), self.max_bytes) if dst is not None else int(cap)
        attempt = 0
        while True:
            try:
                return self._attempt(method, url, headers, body, spend, capability, provider, cost, paid, usage,
                                     content_types, cap, dst)
            except EngineError as exc:
                if not exc.retryable or attempt >= retries:
                    raise
                attempt += 1
                self.sleep(min(4.0, 0.5 * 2 ** (attempt - 1)))

    @staticmethod
    def _record(spend, usage, result, outcome: AttemptOutcome, capability, provider, paid) -> None:
        if usage is not None:
            rec = usage(result, outcome)
        elif outcome.kind == OUTCOME_NOT_SENT:
            rec = ProviderUsageRecord(capability=capability, provider=provider, units={"failed_requests": 1.0},
                                      estimated_cost_usd=0.0, paid=paid)
        else:  # unknown provider billing semantics: settle at the reservation (0 for free calls)
            rec = ProviderUsageRecord(capability=capability, provider=provider, units={"requests": 1.0},
                                      estimated_cost_usd=outcome.reserved_cost_usd if paid else 0.0, paid=paid)
        spend.record(rec)

    def _attempt(self, method, url, headers, body, spend, capability, provider, cost, paid, usage,
                 content_types, cap, dst) -> HttpResult:
        deadline = time.monotonic() + self.timeout_s * 2
        current, origin_host = validate_url(url, self.allowed_hosts)
        hop_headers = {"User-Agent": "soundseed-local/1.1", "Accept": ", ".join(sorted(content_types)), **headers}
        validate_headers(hop_headers)  # F-033: before spend.authorize, so nothing is reserved or sent
        for hop in range(self.max_redirects + 1):
            current, host = validate_url(current, self.allowed_hosts)
            if host != origin_host:
                hop_headers = {k: v for k, v in hop_headers.items() if k.lower() not in SENSITIVE_HEADERS}
            ip = vet_host(host, self.resolver)
            # F-003: authorize EVERY attempt/hop. The cost is reserved once (first hop); redirect hops are free.
            first = hop == 0
            hop_paid = paid and first
            reserved = float(cost) if hop_paid else 0.0
            spend.authorize(capability=capability, provider=provider, estimated_cost_usd=reserved, paid=hop_paid)

            def settle(kind: str, result: HttpResult | None = None, status: int | None = None,
                       _reserved: float = reserved, _paid: bool = hop_paid) -> None:
                self._record(spend, usage, result, AttemptOutcome(kind, _reserved, status), capability, provider,
                             _paid)

            raw: RawResponse | None = None
            try:
                raw = self.transport(OutboundRequest(method, current, host, ip, hop_headers, body, self.timeout_s))
            except EngineError:
                settle(OUTCOME_NOT_SENT)
                raise
            except _NOT_SENT_ERRORS:
                settle(OUTCOME_NOT_SENT)
                raise _err("provider_unavailable", "Provider is unreachable.", "connect failed", retryable=True) from None
            except (UnicodeError, ValueError, TypeError):  # F-033 backstop: request could not be encoded
                pass  # handled below, OUTSIDE the except block: the original (which may carry a header
                #       value in .object/.args) must not even survive as __context__
            except httpcore.TimeoutException:  # read/write timeout: the request may be processing -> billed
                settle(OUTCOME_INCOMPLETE)
                raise _err("provider_timeout", "Provider timed out.", "timeout", retryable=True) from None
            except (httpcore.NetworkError, httpcore.ProtocolError):  # broken after connecting
                settle(OUTCOME_INCOMPLETE)
                raise _err("provider_unavailable", "Provider is unreachable.", "network error", retryable=True) from None
            if raw is None:  # raised while building the request, before any byte was sent
                settle(OUTCOME_NOT_SENT)
                raise _err("provider_unavailable", "The provider request could not be built.",
                           "request encoding failed")
            result: HttpResult | None = None
            kind = OUTCOME_INCOMPLETE  # until a complete response or a non-200 status is seen
            try:
                if raw.status != 200:
                    kind = OUTCOME_HTTP_STATUS
                if raw.status in REDIRECT_CODES:
                    loc = raw.headers.get("location")
                    if not loc:
                        raise _err("invalid_provider_response", "Provider returned an invalid response.", "redirect without location")
                    if method != "GET":
                        raise _err("invalid_provider_response", "Provider returned an unexpected redirect.", "redirect on POST refused")
                    current = urljoin(current, loc.strip())
                    continue
                if raw.status in RETRY_STATUS:
                    raise _http_err(raw.status, "Provider is temporarily unavailable.", retryable=True)
                if raw.status != 200:
                    raise _http_err(raw.status, "Provider request failed.", retryable=False)
                ctype = raw.headers.get("content-type", "").split(";", 1)[0].strip().lower()
                if ctype not in content_types:
                    raise _err("invalid_provider_response", "Provider returned unexpected content.", "content-type refused")
                clen = raw.headers.get("content-length")
                if clen is not None:
                    if not clen.strip().isdigit():
                        raise _err("invalid_provider_response", "Provider returned an invalid response.", "bad content-length")
                    if int(clen) > cap:
                        raise _err("invalid_provider_response", "Provider content too large.", "content-length over cap")
                result = self._read_body(raw, current, ctype, cap, dst, deadline)
                result.status = raw.status
                kind = OUTCOME_OK
                return result
            finally:
                raw.close()
                settle(kind, result, raw.status)
        raise _err("invalid_provider_response", "Provider redirected too many times.", "too many redirects")

    def _read_body(self, raw: RawResponse, url: str, ctype: str, cap: int, dst: Path | None, deadline: float) -> HttpResult:
        size = 0
        buf = bytearray()
        fh = open(dst, "xb") if dst is not None else None  # noqa: SIM115 - closed in finally
        ok = False
        try:
            try:
                for chunk in raw.chunks:
                    size += len(chunk)
                    if size > cap:
                        raise _err("invalid_provider_response", "Provider content too large.", "body over cap")
                    if time.monotonic() > deadline:
                        raise _err("provider_timeout", "Provider timed out.", "download deadline exceeded", retryable=True)
                    if fh is not None:
                        fh.write(chunk)
                    else:
                        buf.extend(chunk)
            except httpcore.TimeoutException:
                raise _err("provider_timeout", "Provider timed out.", "read timeout", retryable=True) from None
            except (httpcore.NetworkError, httpcore.ProtocolError, OSError):
                raise _err("provider_unavailable", "Provider connection failed.", "read error", retryable=True) from None
            ok = True
        finally:
            if fh is not None:
                fh.close()
                if not ok:
                    Path(dst).unlink(missing_ok=True)
        return HttpResult(200, url, ctype, dict(raw.headers), body=None if dst else bytes(buf), path=dst, size=size)
