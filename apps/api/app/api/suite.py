"""Suite route: one action button -> one small Gemini text call (see app.services.suite)."""
from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter
from pydantic import BaseModel, ConfigDict, Field, StringConstraints
from soundseed_contracts.engines import EngineError

from app.api.deps import RT
from app.services import suite
from app.utils.errors import AppError, engine_message, safe_code, validation_error

router = APIRouter()

_STATUS = {"spend_limit": 402, "provider_unavailable": 503, "provider_timeout": 504, "invalid_provider_response": 502}
Short = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=60)]


class SuiteRunIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    module: Short
    action: Short
    fields: dict[Annotated[str, StringConstraints(max_length=80)],
                 Annotated[str, StringConstraints(max_length=2000)]] = Field(default_factory=dict, max_length=60)


class SuiteRunOut(BaseModel):
    text: str
    provider: str = "gemini"
    model: str


@router.post("/suite/run", response_model=SuiteRunOut)
def run(body: SuiteRunIn, rt: RT):
    if body.module not in suite.MODULES:
        raise validation_error("Unknown suite module.")
    try:
        text = suite.run_action(rt.settings, rt.sf, body.module, body.action, body.fields)
    except EngineError as exc:
        code = safe_code(exc.code)
        raise AppError(_STATUS.get(code, 502), code, engine_message(code)) from None
    return SuiteRunOut(text=text, model=suite.MODEL)
