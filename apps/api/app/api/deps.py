from __future__ import annotations

import re
from typing import Annotated

from fastapi import Depends, Request
from starlette.responses import Response

from app.services.campaigns.runtime import Runtime
from app.utils.errors import bad_request

_IDEM_RE = re.compile(r"^[A-Za-z0-9_.:-]{1,64}$")


def get_rt(request: Request) -> Runtime:
    return request.app.state.rt


def idempotency_key(request: Request) -> str | None:
    raw = request.headers.get("idempotency-key")
    if raw is None:
        return None
    if not _IDEM_RE.match(raw):
        raise bad_request("Idempotency-Key must be 1-64 characters of [A-Za-z0-9_.:-].")
    return raw


def set_status(response: Response, created: bool) -> None:
    response.status_code = 202 if created else 200


RT = Annotated[Runtime, Depends(get_rt)]
IdemKey = Annotated[str | None, Depends(idempotency_key)]
