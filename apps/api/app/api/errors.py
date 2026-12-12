"""Contract error envelope for every error (framework validation, 404/405, app errors, crashes)."""
from __future__ import annotations

import logging
import uuid
from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from soundseed_contracts.api import ErrorBody, ErrorResponse
from soundseed_contracts.engines import EngineError
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.services.campaigns.operations import engine_http_error
from app.utils.errors import AppError

log = logging.getLogger("soundseed.api")

_STATUS_CODES = {
    400: ("bad_request", "Bad request"),
    401: ("unauthorized", "Unauthorized"),
    403: ("forbidden", "Forbidden"),
    404: ("not_found", "Not found"),
    405: ("method_not_allowed", "Method not allowed"),
    406: ("not_acceptable", "Not acceptable"),
    409: ("conflict", "Conflict"),
    413: ("payload_too_large", "Payload too large"),
    415: ("unsupported_media_type", "Unsupported media type"),
    416: ("range_not_satisfiable", "Requested range not satisfiable"),
    422: ("validation_error", "Invalid request"),
    429: ("rate_limited", "Too many requests"),
}


def request_id_of(scope_or_request: Any) -> str:
    scope = getattr(scope_or_request, "scope", scope_or_request)
    state = scope.setdefault("state", {})
    rid = state.get("request_id")
    if not rid:
        rid = uuid.uuid4().hex
        state["request_id"] = rid
    return rid


def envelope(status: int, code: str, message: str, request_id: str, details: list[dict] | None = None,
             headers: dict[str, str] | None = None) -> JSONResponse:
    body = ErrorResponse(error=ErrorBody(code=code, message=message[:500], details=details, request_id=request_id))
    return JSONResponse(body.model_dump(exclude_none=True), status_code=status, headers=headers)


def _clean_details(errors: list[dict]) -> list[dict]:
    """F-015: only {loc, msg, type}; never the rejected input, ctx or docs URLs."""
    out = []
    for e in errors[:20]:
        out.append({"loc": [str(p)[:64] for p in e.get("loc", ())][:8], "msg": str(e.get("msg", ""))[:200],
                    "type": str(e.get("type", ""))[:64]})
    return out


def install_error_handlers(app: FastAPI) -> None:
    @app.exception_handler(AppError)
    async def _app_error(request: Request, exc: AppError):
        return envelope(exc.status, exc.code, exc.message, request_id_of(request), exc.details, exc.headers)

    @app.exception_handler(EngineError)
    async def _engine_error(request: Request, exc: EngineError):
        err = engine_http_error(exc)
        return envelope(err.status, err.code, err.message, request_id_of(request))

    @app.exception_handler(RequestValidationError)
    async def _validation(request: Request, exc: RequestValidationError):
        return envelope(422, "validation_error", "Invalid request", request_id_of(request),
                        _clean_details(list(exc.errors())))

    @app.exception_handler(StarletteHTTPException)
    async def _http(request: Request, exc: StarletteHTTPException):
        code, message = _STATUS_CODES.get(exc.status_code, ("error", "Request failed"))
        if exc.status_code >= 500:
            code, message = "internal_error", "Internal server error"
        headers = {k: v for k, v in (exc.headers or {}).items() if k.lower() in ("allow", "retry-after",
                                                                                   "content-range")}
        return envelope(exc.status_code, code, message, request_id_of(request), headers=headers or None)
