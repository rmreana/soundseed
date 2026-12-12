#!/usr/bin/env python3
"""Does my Gemini API key work? Readiness check for the three Google capabilities Soundseed can use.

Run by the owner / manager only (never by tests). Settings are loaded exactly like the app does
(environment + the repo ``.env`` via ``app.config.Settings``); the key is never printed.

    PYTHONPATH=apps/api:packages/contracts python scripts/check_google_ai.py            # dry run (free)
    PYTHONPATH=apps/api:packages/contracts python scripts/check_google_ai.py --live text --budget 0.01
    PYTHONPATH=apps/api:packages/contracts python scripts/check_google_ai.py --live image --budget 0.05
    PYTHONPATH=apps/api:packages/contracts python scripts/check_google_ai.py --live video --budget 0.30

Dry run: ONE free ``ListModels`` call (``GET /v1beta/models``, paginated) and, per capability, the model id
the app would use and whether it is listed for this key.
``--live text|image|video`` (repeatable): additionally ONE minimal paid call through the app's own adapter
(text: a tiny structured generateContent; image: one 1K 9:16 image; video: one 3 s 720p 9:16 clip,
~$0.21 at the documented gemini-omni-1.2-flash rate). Prints only the outcome, the provider's error
status/message (redacted, truncated; never the key, never response bodies) and, on success, the output file
path under a fresh temp dir.

All HTTP goes through ``EgressClient`` (allowlisted host, HTTPS, header-only key) with a local spend guard
capped at ``--budget`` USD (default 0: any paid call is refused before it is sent). Exit code is non-zero if
any requested check fails.
"""
from __future__ import annotations

import argparse
import json
import sys
import tempfile
import unicodedata
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(REPO / "apps" / "api"), str(REPO / "packages" / "contracts")]

from app.config import Settings, build_engine_settings
from app.providers.net import EgressClient
from app.providers.net.safe_http import OutboundRequest, RawResponse, httpcore_transport
from soundseed_contracts.engines import EngineError
from soundseed_contracts.secrets import redact

HOST = "generativelanguage.googleapis.com"
MAX_ERROR_BODY = 16 * 1024


def safe_text(text: object, limit: int) -> str:
    """F-037: provider text is untrusted. Drop every Unicode control/format/unassigned character (category C*:
    ESC, BEL, C1 such as CSI U+009B, bidi overrides...), collapse whitespace and bound the length, so nothing
    printed can drive the terminal."""
    s = "".join(" " if unicodedata.category(ch).startswith("C") else ch for ch in str(text)[: limit * 4])
    return " ".join(s.split())[:limit]


class BudgetSpend:
    """Permissive local spend guard: allows any provider, caps the total reserved paid cost at ``budget``."""

    def __init__(self, budget_usd: float):
        self.budget = max(0.0, float(budget_usd))
        self.reserved = 0.0
        self.settled = 0.0
        self.attempts = 0

    def authorize(self, *, capability, provider, estimated_cost_usd, paid=True):
        cost = float(estimated_cost_usd) if paid else 0.0
        if self.reserved + cost > self.budget + 1e-12:
            raise EngineError("spend_limit", f"Estimated cost ${cost:.4f} exceeds the remaining --budget.",
                              detail="local budget")
        self.reserved += cost
        self.attempts += 1

    def record(self, usage):
        self.settled += float(usage.estimated_cost_usd or 0.0)


class ErrorCapture:
    """Transport wrapper: for a non-200 answer keeps the provider's ``error.status`` / ``error.message``
    (JSON only, redacted, truncated) so the owner sees WHY; the body itself is never printed."""

    def __init__(self, key: str):
        self.key = key
        self.last: str | None = None

    def __call__(self, req: OutboundRequest) -> RawResponse:
        raw = httpcore_transport(req)
        if raw.status == 200:
            return raw
        buf = bytearray()
        try:
            for chunk in raw.chunks:
                buf.extend(chunk)
                if len(buf) > MAX_ERROR_BODY:
                    break
        finally:
            raw.close()
        self.last = self._summary(raw.status, bytes(buf[:MAX_ERROR_BODY]))
        return RawResponse(raw.status, raw.headers, iter([bytes(buf[:MAX_ERROR_BODY])]))

    def _summary(self, status: int, body: bytes) -> str:
        text = f"HTTP {status}"
        try:
            err = json.loads(body.decode("utf-8")).get("error")
        except (UnicodeDecodeError, ValueError, AttributeError):
            err = None
        if isinstance(err, dict):
            if isinstance(err.get("status"), str):
                text += f" {safe_text(err['status'], 60)}"
            if isinstance(err.get("message"), str):
                text += f": {safe_text(err['message'], 300)}"
        return safe_text(redact(text, (self.key,)), 400)


def list_models(es, key: str, spend: BudgetSpend, cap: ErrorCapture) -> set[str]:
    client = EgressClient(es, {HOST}, cap)
    names: set[str] = set()
    token = ""
    for _ in range(10):
        url = f"https://{HOST}/v1beta/models?pageSize=1000" + (f"&pageToken={token}" if token else "")
        data = client.request_json("GET", url, headers={"x-goog-api-key": key}, spend=spend, capability="models",
                                   provider="gemini", estimated_cost_usd=0.0, paid=False, max_retries=0)
        for m in data.get("models", []) if isinstance(data, dict) else []:
            if isinstance(m, dict) and isinstance(m.get("name"), str):
                names.add(m["name"].removeprefix("models/"))
        token = data.get("nextPageToken") if isinstance(data, dict) else None
        if not token or not isinstance(token, str) or not token.replace("-", "").replace("_", "").isalnum():
            break
    return names


def live_text(es, spend, cap, out: Path) -> str:
    from app.providers.llm import gemini as g

    model = g.resolve_model(es.gemini_text_model)
    schema = {"type": "object", "properties": {"ok": {"type": "boolean"}}, "required": ["ok"]}
    body = g.build_body(model=model, system="You are a connectivity check.", user='Answer {"ok": true}.',
                        schema=schema, max_output_tokens=32)
    est = g.estimate_cost_usd(model, 200, g.reserved_output_tokens(body))
    resp = g.send_generate_request(client=g.build_client(es, cap), api_key=es.gemini_api_key, model=model,
                                   body=body, spend=spend, estimated_cost_usd=est)
    if resp.problem:
        raise RuntimeError(f"answer unusable: {resp.problem}")
    dst = out / "text.json"
    dst.write_text(resp.text[:2000], encoding="utf-8")
    return str(dst)


def live_image(es, spend, cap, out: Path) -> str:
    from app.providers.image import build_client, build_prompt

    client = build_client(es, spend, cap)
    data = client.generate(build_prompt("soft abstract gradient of warm light", None, []))
    dst = out / "image.bin"
    dst.write_bytes(data)
    return str(dst)


def live_video(es, spend, cap, out: Path) -> str:
    from app.providers.video import build_client, build_prompt

    client = build_client(es, spend, cap)
    data = client.generate(build_prompt("slow drift through soft abstract coloured light", None), 3)
    dst = out / "clip.mp4"
    dst.write_bytes(data)
    return str(dst)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n", 1)[0])
    ap.add_argument("--live", action="append", choices=["text", "image", "video"], default=[],
                    help="perform ONE minimal paid call for this capability (repeatable)")
    ap.add_argument("--budget", type=float, default=0.0, help="max total USD the live calls may reserve (default 0)")
    args = ap.parse_args(argv)

    settings = Settings()
    es = build_engine_settings(settings)
    if es.gemini_api_key is None:
        print("GEMINI_API_KEY: not configured (unset or placeholder). Nothing was sent.")
        return 1
    key = es.gemini_api_key.get_secret_value()
    print("GEMINI_API_KEY: configured (value not shown)")
    print(f"selected: LLM_PROVIDER={es.llm_provider} IMAGE_PROVIDER={es.image_provider} "
          f"VIDEO_PROVIDER={es.video_provider} DEMO_MODE={es.demo_mode}")

    from app.providers.image import resolve_model as image_model
    from app.providers.llm import gemini as llm_gemini
    from app.providers.video import resolve_model as video_model

    models: dict[str, str] = {"text": llm_gemini.resolve_model(es.gemini_text_model)}
    for name, fn in (("image", image_model), ("video", video_model)):
        try:
            models[name] = fn(es)
        except EngineError:
            models[name] = "<invalid model id>"

    spend = BudgetSpend(args.budget)
    cap = ErrorCapture(key)
    failed = False
    try:
        listed = list_models(es, key, spend, cap)
    except EngineError as exc:
        print(f"ListModels: FAILED ({exc.code}; {cap.last or exc.message})")
        return 1
    print(f"ListModels: OK ({len(listed)} models)")
    for name in ("text", "image", "video"):
        ok = models[name] in listed
        print(f"  {name:5s} model {models[name]}: {'listed' if ok else 'NOT listed for this key'}")
        if name in args.live and not ok:
            failed = True
    video_family = sorted(m for m in listed if m.startswith(("gemini-omni", "veo")))
    print(f"  video-capable models listed: {', '.join(video_family) or 'none'}")

    if args.live:
        out = Path(tempfile.mkdtemp(prefix="soundseed-check-"))
        runners = {"text": live_text, "image": live_image, "video": live_video}
        for name in dict.fromkeys(args.live):
            cap.last = None
            try:
                path = runners[name](es, spend, cap, out)
                print(f"live {name}: OK -> {path}")
            except EngineError as exc:
                failed = True
                print(f"live {name}: FAILED ({exc.code}; {cap.last or exc.message})")
            except Exception as exc:  # noqa: BLE001 - LLMCallError etc.; messages are secret-free
                failed = True
                print(f"live {name}: FAILED ({cap.last or safe_text(redact(str(exc), (key,)), 300)})")
        print(f"spend: {spend.attempts} authorized attempts, ${spend.settled:.4f} estimated settled "
              f"(budget ${spend.budget:.2f})")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
