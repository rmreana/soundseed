"""Pexels stock-photo adapter (free API; license and attribution tracked).

Used only when STOCK_PROVIDER=pexels, a real key is configured, the campaign
granted ``external_providers_consent`` and a SpendGuard is present (checked by
the caller; the egress client refuses without a guard). All HTTP goes through
``app.providers.net.EgressClient``. Responses are validated with Pydantic; media
URLs must be on ``images.pexels.com``; attribution page links must be https on
pexels.com. Any failure raises ``EngineError`` so the caller falls back.

Only photos are supported: Pexels' documented video file links are hosted on
player.vimeo.com and redirect to CDN hosts that are not documented, so they
cannot be allowlisted honestly.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlencode, urlsplit

from pydantic import BaseModel, ConfigDict, Field, SecretStr, ValidationError
from soundseed_contracts.engines import EngineError, SpendGuard
from soundseed_contracts.secrets import usable_secret

from app.providers.net import EgressClient

PROVIDER = "pexels"
CAPABILITY = "stock"
LICENSE = "Pexels License"
API_HOST = "api.pexels.com"
MEDIA_HOST = "images.pexels.com"
ALLOWED_HOSTS = (API_HOST, MEDIA_HOST)
PAGE_HOSTS = ("www.pexels.com", "pexels.com")
MAX_JSON_BYTES = 2 * 1024 * 1024
IMAGE_TYPES = ("image/jpeg", "image/png", "image/webp")

_STOPWORDS = frozenset(
    ["a", "an", "the", "and", "or", "of", "in", "on", "at", "to", "for", "with", "by", "from", "into", "over", "under", "is", "are", "be", "as", "it", "its", "this", "that", "shot", "scene", "close", "up", "closeup", "wide", "slow", "motion", "camera", "vertical", "video", "footage", "image"]
)


def sanitize_query(text: str | None, max_len: int = 80) -> str:
    """Letters, digits and single spaces only; stopwords removed; <= max_len chars."""
    if not text:
        return ""
    cleaned = "".join(ch if ch.isalnum() else " " for ch in text)
    words = [w for w in cleaned.lower().split() if w not in _STOPWORDS and len(w) > 1][:8]
    out = ""
    for w in words:
        cand = f"{out} {w}" if out else w
        if len(cand) > max_len:
            break
        out = cand
    return out


class _Src(BaseModel):
    model_config = ConfigDict(extra="ignore")
    portrait: str | None = Field(default=None, max_length=2048)
    large2x: str | None = Field(default=None, max_length=2048)
    large: str | None = Field(default=None, max_length=2048)


class _Photo(BaseModel):
    model_config = ConfigDict(extra="ignore", allow_inf_nan=False)
    id: int
    width: int = Field(ge=1, le=100_000)
    height: int = Field(ge=1, le=100_000)
    url: str = Field(max_length=2048)
    photographer: str = Field(default="", max_length=200)
    src: _Src


class _PhotoPage(BaseModel):
    model_config = ConfigDict(extra="ignore")
    photos: list[_Photo] = Field(default_factory=list, max_length=80)


@dataclass
class StockHit:
    kind: str  # "image"
    provider_id: str
    media_url: str
    attribution: str
    source_url: str | None


_NAME_DROP = re.compile(r"[^\w .'\-]+", re.UNICODE)


def _clean_name(name: str) -> str:
    # \w excludes control and bidi-format characters.
    return " ".join(_NAME_DROP.sub(" ", name).split())[:80] or "Unknown"


def page_url(url: str) -> str | None:
    """https pexels.com page link suitable for UsedAsset.source_url, else None."""
    try:
        parts = urlsplit(url)
    except ValueError:
        return None
    if (
        parts.scheme == "https"
        and (parts.hostname or "").lower() in PAGE_HOSTS
        and parts.port is None
        and not parts.username
        and len(url) <= 500
        and re.fullmatch(r"https://[A-Za-z0-9.-]+(?:/[^\s<>\"'\\]*)?", url)
    ):
        return url
    return None


def _media_ok(url: str | None) -> bool:
    if not url:
        return False
    try:
        parts = urlsplit(url)
    except ValueError:
        return False
    return parts.scheme == "https" and (parts.hostname or "").lower() == MEDIA_HOST


class PexelsStock:
    def __init__(self, api_key: SecretStr | None, client: EgressClient, spend: SpendGuard):
        key = usable_secret(api_key)
        if key is None:
            raise EngineError("provider_unavailable", "Stock provider is not configured.", detail="pexels key missing")
        self._key = key
        self._client = client
        self._spend = spend
        self._cache: dict[str, list[StockHit]] = {}

    def search_photos(self, query: str) -> list[StockHit]:
        q = sanitize_query(query)
        if not q:
            return []
        if q in self._cache:
            return self._cache[q]
        url = f"https://{API_HOST}/v1/search?" + urlencode({"query": q, "orientation": "portrait", "per_page": 8})
        data = self._client.request_json(
            "GET", url, headers={"Authorization": self._key.get_secret_value()}, spend=self._spend,
            capability=CAPABILITY, provider=PROVIDER, estimated_cost_usd=0.0, paid=False, max_bytes=MAX_JSON_BYTES,
        )
        try:
            page = _PhotoPage.model_validate(data)
        except ValidationError:
            raise EngineError("invalid_provider_response", "Stock provider returned invalid data.", detail="schema validation failed") from None
        hits = []
        for p in page.photos:
            if p.height < p.width:
                continue
            media = next((u for u in (p.src.portrait, p.src.large2x, p.src.large) if _media_ok(u)), None)
            if media:
                hits.append(StockHit("image", str(p.id), media, f"Photo by {_clean_name(p.photographer)} on Pexels", page_url(p.url)))
        self._cache[q] = hits
        return hits

    def download(self, hit: StockHit, dst: Path, max_bytes: int) -> Path:
        res = self._client.download(
            hit.media_url, dst, spend=self._spend, capability=CAPABILITY, provider=PROVIDER,
            content_types=IMAGE_TYPES, max_bytes=max_bytes,
        )
        if res.path is None:
            raise EngineError("invalid_provider_response", "Stock download failed.", detail="no file")
        return res.path
