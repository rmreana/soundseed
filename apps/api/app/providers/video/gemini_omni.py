"""Google Gemini Omni AI-video adapter (``gemini-omni-1.2-flash``) over the single egress module.

Why not Veo: every Veo model id in the Gemini API is shut down (aistudio.google.com/docs/deprecations,
read 2026-12-12: veo-2.0/3.0-*-001 on 2026-06-30, veo-3.1-*-preview on 2026-10-22). Google names
``gemini-omni-1.2-flash`` as the replacement. The setting is still ``VIDEO_PROVIDER=veo`` (contracts v1.7.0)
but output is never labelled as Veo: provider ``gemini-omni``.

API (official docs read 2026-12-12: aistudio.google.com/docs/omni, /docs/interactions,
/api-reference/interactions-api, /docs/pricing; see docs/agent-reports/veo-media-round4.md):
- ``POST https://generativelanguage.googleapis.com/v1beta/interactions`` (Interactions API);
- body ``{"model", "input": <prompt>, "response_format": {"type": "video", "aspect_ratio": "9:16",
  "resolution": "720p", "duration": "<n>s", "delivery": "inline"}, "background": false, "store": false,
  "stream": false}`` — the Omni page's documented "synchronous unary generation" mode, so the request is
  not retained server-side and nothing has to be polled or fetched from another URL;
- the video comes back inline as base64 in ``steps[].content[]`` items ``{"type": "video",
  "mime_type": "video/mp4", "data"}``; ``status`` must be ``completed``; ``usage.total_output_tokens``;
- negative prompts are not a field ("put your negatives in the regular prompt"); there is no audio switch
  (the renderer drops the generated audio track); no person-generation field is documented.
- The key is sent ONLY in the ``x-goog-api-key`` header (shown in the Interactions / API-key examples).
  The Omni page's own examples use ``?key=``; header auth for Omni specifically is UNVERIFIED-LIVE.

Guarantees: ``paid=True``; ``spend.authorize`` before and ``spend.record`` after every HTTP attempt (done by
``EgressClient``); no retries; the JSON body and the decoded clip are size-capped; anything but an inline
``video/mp4`` is refused (a returned ``uri`` is never fetched). Untrusted text is prompt DATA only.
"""
from __future__ import annotations

import base64
import binascii
import json
import math
import re
from collections.abc import Callable
from typing import Any

from pydantic import SecretStr
from soundseed_contracts.engines import EngineError, EngineSettings, SpendGuard
from soundseed_contracts.models import ProviderUsageRecord
from soundseed_contracts.secrets import usable_secret

from app.providers.net import (
    OUTCOME_HTTP_STATUS,
    OUTCOME_NOT_SENT,
    OUTCOME_OK,
    AttemptOutcome,
    EgressClient,
    HttpResult,
    http_status_of,
    settles_at_zero,
)

from .prompt import MAX_PROMPT_CHARS, STYLE_PREFIX, build_prompt, clean_text  # noqa: F401 - re-exported

PROVIDER = "gemini-omni"
CAPABILITY = "video"
API_HOST = "generativelanguage.googleapis.com"
ALLOWED_HOSTS = (API_HOST,)
URL = f"https://{API_HOST}/v1beta/interactions"
API_REVISION = "2026-05-20"  # the revision shown in the Interactions / API-key / background-execution examples
LICENSE = "AI-generated (Google Gemini Omni video model); review provider terms before commercial use"

DEFAULT_VIDEO_MODEL = "gemini-omni-1.2-flash"  # stable id, docs "Models" page; the only priced Omni model read
ASPECT_RATIO = "9:16"
RESOLUTION = "720p"  # docs default; "For videos larger than 4MB (>720p ...) use delivery=uri" -> 720p is inline
MIN_CLIP_S, MAX_CLIP_S = 3, 15  # docs: "any whole second from 3 to 15 seconds"

# Explicit caps for ONE clip (manager condition 4). A 720p clip of <= 12 s is a few MB.
MAX_CLIP_BYTES = 24 * 1024 * 1024
MAX_RESPONSE_BYTES = (MAX_CLIP_BYTES * 4) // 3 + 1024 * 1024  # base64 + JSON envelope
_MODEL_RE = re.compile(r"^[a-z0-9][a-z0-9.\-]{0,79}$")

# ---- pricing (USD) ----------------------------------------------------------------------------------
# docs /pricing, "Gemini Omni 1.2 Flash" (paid tier only; free tier "Not available"): video output
# $12.00 / 1M tokens, 5,792 tokens per second of 720p video (~$0.07/s); input $1.50 / 1M tokens.
VIDEO_TOKENS_PER_S_720P = 5792
PRICES: dict[str, tuple[float, float]] = {  # model -> (input $/1M tokens, video output $/1M tokens)
    "gemini-omni-1.2-flash": (1.50, 12.00),
}
# Unknown / unpriced model (e.g. gemini-omni-1.1-flash, previews): NOT a documented price — a deliberately
# pessimistic rate (2x the known one) so the spend guard reserves more than any plausible bill.
UNKNOWN_PRICE = (3.00, 24.00)
PROMPT_TOKEN_ALLOWANCE = 600  # conservative upper bound for a <=1400-char prompt
TEXT_OUTPUT_ALLOWANCE_TOKENS = 1000  # any text/thinking tokens an interaction may bill
TEXT_OUTPUT_PRICE = 9.00  # $/1M, docs: text output incl. thinking (unknown model -> 2x)


def price_for(model: str) -> tuple[float, float]:
    return PRICES.get(model, UNKNOWN_PRICE)


def estimate_cost_usd(model: str, seconds: int) -> float:
    inp, vid = price_for(model)
    text_rate = TEXT_OUTPUT_PRICE * (1 if model in PRICES else 2)
    cost = (seconds * VIDEO_TOKENS_PER_S_720P * vid + PROMPT_TOKEN_ALLOWANCE * inp
            + TEXT_OUTPUT_ALLOWANCE_TOKENS * text_rate) / 1e6
    return math.ceil(cost * 1e6) / 1e6


def resolve_model(settings: EngineSettings) -> str:
    model = (settings.gemini_video_model or "").strip() or DEFAULT_VIDEO_MODEL
    if not _MODEL_RE.match(model):
        raise EngineError("provider_unavailable", "The configured AI video model is invalid.",
                          detail="invalid gemini video model id")
    return model


def clip_seconds(scene_s: float, max_clip_s: int) -> int:
    """Whole seconds to request for a scene: enough to cover it, within the configured and documented caps."""
    want = math.ceil(max(0.0, scene_s) - 1e-6)
    return int(max(MIN_CLIP_S, min(want, int(max_clip_s), MAX_CLIP_S)))


# ---- prompt (shared with every AI-video adapter) -------------------------------------------------------
_clean = clean_text

# ---- errors / refusals -----------------------------------------------------------------------------
# HTTP statuses meaning "this key/model will not work in this render": stop further AI-video attempts.
STOP_STATUS = frozenset({401, 403, 404, 429})
_REFUSAL_ERROR_CODES = ("resource_exhausted", "permission_denied", "unauthenticated", "not_found",
                        "invalid_argument", "failed_precondition")


def _fail(detail: str, message: str = "The AI video provider returned no usable clip.", *,
          refused: bool = False) -> EngineError:
    exc = EngineError("invalid_provider_response", message, detail=detail)
    exc.provider_refused = refused  # type: ignore[attr-defined]
    return exc


def is_stop_error(exc: BaseException) -> bool:
    """True when retrying other scenes cannot help (key/quota/billing/model refused)."""
    return http_status_of(exc) in STOP_STATUS or bool(getattr(exc, "provider_refused", False))


def _error_codes(data: Any) -> list[str]:
    errs = data.get("errors") if isinstance(data, dict) else None
    out: list[str] = []
    if isinstance(errs, list):
        for e in errs[:10]:
            if isinstance(e, dict) and isinstance(e.get("code"), str):
                out.append(e["code"][:200].lower())
    return out


def _is_refusal(codes: list[str]) -> bool:
    return any(any(r in c for r in _REFUSAL_ERROR_CODES) for c in codes)


# ---- usage / settlement ------------------------------------------------------------------------------
def _int(v: object) -> int:
    return int(v) if isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) and v >= 0 else 0


def _count(v: object) -> int | None:
    """A usable token count: a positive finite int (or integral float). Anything else is "not reported"."""
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) or v <= 0 or v != int(v):
        return None
    return int(v)


def _usage_tokens(data: Any) -> dict[str, int] | None:
    """Token counts, or None when the response carries no usable output count (F-036: a 0/null/string
    ``total_output_tokens`` means "not reported", never "free")."""
    u = data.get("usage") if isinstance(data, dict) else None
    if not isinstance(u, dict) or _count(u.get("total_output_tokens")) is None:
        return None
    video = 0
    by = u.get("output_tokens_by_modality")
    if isinstance(by, list):
        for d in by[:10]:
            if isinstance(d, dict) and str(d.get("modality", "")).lower() == "video":
                video += _int(d.get("tokens"))
    return {"input_tokens": _int(u.get("total_input_tokens")), "output_tokens": _int(u.get("total_output_tokens")),
            "thinking_tokens": _int(u.get("total_thought_tokens")), "video_tokens": video}


def usage_cost(model: str, t: dict[str, int]) -> float:
    inp, vid = price_for(model)
    text_rate = TEXT_OUTPUT_PRICE * (1 if model in PRICES else 2)
    video = t["video_tokens"] or t["output_tokens"]  # no modality breakdown: price all output as video
    other = max(0, t["output_tokens"] - video)
    cost = (t["input_tokens"] * inp + video * vid + (other + t["thinking_tokens"]) * text_rate) / 1e6
    return math.ceil(cost * 1e6) / 1e6


def clip_floor_usd(model: str, seconds: int) -> float:
    """F-036: the documented price of the video part of a returned clip of ``seconds`` (720p)."""
    return math.ceil(int(seconds) * VIDEO_TOKENS_PER_S_720P * price_for(model)[1]) / 1e6


def usage_recorder(model: str, seconds: int | None = None
                   ) -> Callable[[HttpResult | None, AttemptOutcome], ProviderUsageRecord]:
    """Settlement for every attempt:

    - connection never made -> 0;
    - definite refusal: HTTP 4xx (incl. 429) or a 5xx other than 500/502/503/504 -> 0, ``failed_requests``
      (``settles_at_zero``, shared with the image and LLM adapters);
    - HTTP 500/502/503/504 -> the reserved estimate (pessimistic: generation may have run);
    - any other unexpected HTTP status (1xx, 201/202/204, 3xx) -> the reserved estimate (F-039: the
      provider may have accepted and billed the job);
    - complete 200 with ``usage`` -> cost from the reported tokens; when a clip WAS returned (F-036) all
      output tokens are priced at the video rate and the cost is floored at the documented per-second
      video price of the requested ``seconds``; a returned clip without usable counts -> the reservation;
    - complete 200 ``failed`` whose ``errors`` name a refusal (quota/permission/argument) -> 0;
    - anything else (timeout after sending, broken/oversized body, 200 without usage) -> the reservation.
    """

    def rec(units: dict[str, float], cost: float) -> ProviderUsageRecord:
        return ProviderUsageRecord(capability=CAPABILITY, provider=PROVIDER, model=model, units=units,
                                   estimated_cost_usd=cost, paid=True)

    def _usage(result: HttpResult | None, outcome: AttemptOutcome) -> ProviderUsageRecord:
        if outcome.kind in (OUTCOME_NOT_SENT, OUTCOME_HTTP_STATUS):
            cost = 0.0 if settles_at_zero(outcome) else float(outcome.reserved_cost_usd)
            return rec({"failed_requests": 1.0}, cost)
        data = None
        if outcome.kind == OUTCOME_OK and result is not None and result.body:
            try:
                data = json.loads(result.body.decode("utf-8"))
            except (UnicodeDecodeError, ValueError):
                data = None
        tokens = _usage_tokens(data)
        returned = False
        if data is not None:
            try:
                extract_video(data)
                returned = True
            except EngineError:
                returned = False
        if tokens is not None:
            if returned:  # F-036: a returned clip is video output, never cheaper than its documented price
                tokens = {**tokens, "video_tokens": tokens["output_tokens"]}
                cost = usage_cost(model, tokens)
                if seconds is not None:
                    cost = max(cost, clip_floor_usd(model, seconds))
                return rec({"requests": 1.0, **{k: float(v) for k, v in tokens.items()}}, cost)
            return rec({"requests": 1.0, **{k: float(v) for k, v in tokens.items()}}, usage_cost(model, tokens))
        if isinstance(data, dict) and data.get("status") == "failed" and _is_refusal(_error_codes(data)):
            return rec({"failed_requests": 1.0}, 0.0)
        return rec({"requests": 1.0}, float(outcome.reserved_cost_usd))

    return _usage


# ---- response parsing ----------------------------------------------------------------------------------
def extract_video(data: Any) -> bytes:
    """Return the inline MP4 bytes of a completed interaction, or raise."""
    if not isinstance(data, dict):
        raise _fail("response is not an object")
    status = data.get("status")
    if status != "completed":
        codes = _error_codes(data)
        refused = _is_refusal(codes)
        msg = ("The AI video provider refused the request." if refused
               else "The AI video provider did not finish this clip.")
        raise _fail(f"interaction status {str(status)[:40]!r}", msg, refused=refused)
    steps = data.get("steps")
    if not isinstance(steps, list):
        raise _fail("no steps")
    for step in steps[:32]:
        if not isinstance(step, dict) or step.get("type") != "model_output":
            continue
        content = step.get("content")
        if not isinstance(content, list):
            continue
        for item in content[:32]:
            if not isinstance(item, dict) or item.get("type") != "video":
                continue
            mime = str(item.get("mime_type") or "").split(";", 1)[0].strip().lower()
            raw = item.get("data")
            if mime != "video/mp4" or not isinstance(raw, str):
                continue  # a "uri" is never fetched; other containers are refused
            if len(raw) > (MAX_CLIP_BYTES * 4) // 3 + 4:
                raise _fail("inline video over cap")
            try:
                clip = base64.b64decode(raw, validate=True)
            except (binascii.Error, ValueError):
                raise _fail("invalid base64") from None
            if not clip or len(clip) > MAX_CLIP_BYTES:
                raise _fail("inline video empty or over cap")
            return clip
    raise _fail("no inline mp4 video in response")


# ---- client ----------------------------------------------------------------------------------------------
class GeminiOmniVideoClient:
    """One paid Interactions call per ``generate()``. Thread-safe (no shared mutable state).

    Implements the renderer's AI-video client interface (``app.services.video.ai_video.AIVideoClient``)."""

    provider = PROVIDER
    license = LICENSE

    def __init__(self, api_key: SecretStr | None, client: EgressClient, spend: SpendGuard, model: str):
        key = usable_secret(api_key)
        if key is None:
            raise EngineError("provider_unavailable", "Gemini API key is not configured.", detail="no gemini key")
        if spend is None:
            raise EngineError("consent_required", "External providers are not enabled for this campaign.",
                              detail="no spend guard")
        self._key = key
        self.client = client
        self.spend = spend
        self.model = model

    def body(self, prompt: str, seconds: int) -> dict[str, Any]:
        return {
            "model": self.model,
            "input": prompt,
            "response_format": {"type": "video", "aspect_ratio": ASPECT_RATIO, "resolution": RESOLUTION,
                                "duration": f"{int(seconds)}s", "delivery": "inline"},
            "background": False,
            "store": False,
            "stream": False,
        }

    def estimate(self, seconds: int) -> float:
        return estimate_cost_usd(self.model, seconds)

    @staticmethod
    def clip_seconds(scene_s: float, max_clip_s: int) -> int:
        return clip_seconds(scene_s, max_clip_s)

    @staticmethod
    def is_stop_error(exc: BaseException) -> bool:
        return is_stop_error(exc)

    def generate(self, prompt: str, seconds: int, should_stop: Callable[[], bool] | None = None) -> bytes:
        # One synchronous call: nothing to poll, so ``should_stop`` is not consulted mid-request.
        seconds = int(max(MIN_CLIP_S, min(MAX_CLIP_S, seconds)))
        data = self.client.request_json(
            "POST", URL,
            headers={"x-goog-api-key": self._key.get_secret_value(), "Api-Revision": API_REVISION},
            json=self.body(prompt, seconds),
            spend=self.spend, capability=CAPABILITY, provider=PROVIDER,
            estimated_cost_usd=self.estimate(seconds), paid=True,
            usage=usage_recorder(self.model, seconds), max_bytes=MAX_RESPONSE_BYTES, max_retries=0,
        )
        return extract_video(data)


def build_client(settings: EngineSettings, spend: SpendGuard, transport=None, *, resolver=None) -> GeminiOmniVideoClient:
    # One synchronous call may legitimately wait minutes for the clip: the read timeout is the configured
    # AI-video timeout (not the 30 s default used for JSON APIs).
    s = settings.model_copy(update={"http_timeout_s": float(settings.ai_video_poll_timeout_s)})
    egress = EgressClient(s, ALLOWED_HOSTS, transport, resolver=resolver)
    return GeminiOmniVideoClient(settings.gemini_api_key, egress, spend, resolve_model(settings))
