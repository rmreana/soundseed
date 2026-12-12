"""The one small interface between the shared concept flow and a live LLM provider.

Everything provider-neutral — prompt text, output schema, reference/id mapping, parsing, validation,
retries and demo fallback — lives in `llm.py` / `engine.py`. A `LiveLLM` only knows how to wrap the shared
prompt into its provider's request body, estimate the reservation, and send ONE attempt through the
egress client. `select_llm(settings)` picks it from `settings.llm_provider` and explains truthfully why
no live provider is usable.
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any, Protocol

from pydantic import SecretStr
from soundseed_contracts.engines import EngineSettings, SpendGuard

from ...providers.llm import anthropic as anthropic_api
from ...providers.llm import gemini as gemini_api
from ...providers.llm.base import LLMResponse
from ...providers.net import EgressClient
from .llm import PromptPlan

CHARS_PER_TOKEN = 3  # conservative input-token estimate from request size


class LiveLLM(Protocol):
    name: str  # provider id recorded on concepts / usage ("anthropic", "gemini")
    model: str
    api_key: SecretStr

    def build_client(self, settings: EngineSettings, transport, resolver, sleep) -> EgressClient: ...

    def build_body(self, plan: PromptPlan) -> dict[str, Any]: ...

    def estimate_cost_usd(self, body: dict[str, Any]) -> float: ...

    def send(self, client: EgressClient, body: dict[str, Any], spend: SpendGuard,
             estimated_cost_usd: float) -> LLMResponse: ...


def _input_tokens(body: dict[str, Any]) -> float:
    return len(json.dumps(body)) / CHARS_PER_TOKEN


@dataclass(frozen=True)
class AnthropicLLM:
    model: str
    api_key: SecretStr
    name: str = anthropic_api.PROVIDER

    def build_client(self, settings, transport, resolver, sleep) -> EgressClient:
        return anthropic_api.build_client(settings, transport, resolver=resolver, sleep=sleep)

    def build_body(self, plan: PromptPlan) -> dict[str, Any]:
        return {
            "model": self.model,
            "max_tokens": plan.max_output_tokens,
            "system": plan.system,
            "messages": [{"role": "user", "content": plan.user}],
            "output_config": {"format": {"type": "json_schema", "schema": plan.schema}},
        }

    def estimate_cost_usd(self, body: dict[str, Any]) -> float:
        return anthropic_api.estimate_cost_usd(self.model, _input_tokens(body), body["max_tokens"])

    def send(self, client, body, spend, estimated_cost_usd) -> LLMResponse:
        return anthropic_api.send_messages_request(client=client, api_key=self.api_key, body=body, model=self.model,
                                                   spend=spend, estimated_cost_usd=estimated_cost_usd)


@dataclass(frozen=True)
class GeminiLLM:
    model: str
    api_key: SecretStr
    name: str = gemini_api.PROVIDER

    def build_client(self, settings, transport, resolver, sleep) -> EgressClient:
        return gemini_api.build_client(settings, transport, resolver=resolver, sleep=sleep)

    def build_body(self, plan: PromptPlan) -> dict[str, Any]:
        return gemini_api.build_body(model=self.model, system=plan.system, user=plan.user, schema=plan.schema,
                                     max_output_tokens=plan.max_output_tokens)

    def estimate_cost_usd(self, body: dict[str, Any]) -> float:
        # output reservation = maxOutputTokens + the thinking reserve (thinking is billed as output)
        return gemini_api.estimate_cost_usd(self.model, _input_tokens(body), gemini_api.reserved_output_tokens(body))

    def send(self, client, body, spend, estimated_cost_usd) -> LLMResponse:
        return gemini_api.send_generate_request(client=client, api_key=self.api_key, model=self.model, body=body,
                                                spend=spend, estimated_cost_usd=estimated_cost_usd)


DISPLAY = {"anthropic": "Anthropic", "gemini": "Google Gemini"}


def select_llm(settings: EngineSettings) -> tuple[LiveLLM | None, str | None]:
    """(provider, None) when a live provider is configured, else (None, reason) — reason is None for demo."""
    choice = settings.llm_provider
    if choice == "demo":
        return None, None
    name = DISPLAY.get(choice, choice)
    if settings.demo_mode:
        return None, f"{name} is selected but demo mode is on; concepts use local demo templates."
    if choice == "anthropic":
        if settings.anthropic_api_key is None:
            return None, "Anthropic is selected but no API key is configured; concepts use local demo templates."
        return AnthropicLLM(model=settings.anthropic_model, api_key=settings.anthropic_api_key), None
    if choice == "gemini":
        if settings.gemini_api_key is None:
            return None, "Google Gemini is selected but no API key is configured; concepts use local demo templates."
        model = gemini_api.resolve_model(settings.gemini_text_model)
        if not gemini_api.valid_model(model):
            return None, "The configured Gemini text model id is not valid; concepts use local demo templates."
        return GeminiLLM(model=model, api_key=settings.gemini_api_key), None
    return None, "The selected LLM provider is not supported; concepts use local demo templates."
