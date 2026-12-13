"""`CreativeEngine` implementation: format library + deterministic demo templates + an optional live LLM
(Anthropic or Google Gemini, selected by `settings.llm_provider`; see `providers.py`)."""
from __future__ import annotations

import json
import logging
import random
import time
from collections.abc import Callable, Collection

from soundseed_contracts.engines import EngineError, EngineSettings, SpendGuard
from soundseed_contracts.enums import Capability, ProviderMode
from soundseed_contracts.models import (
    AudienceHypothesis,
    CampaignBrief,
    ContentFormat,
    CreativeConcept,
    MusicAnalysisResult,
    ProviderCapability,
    SegmentCandidate,
)
from soundseed_contracts.secrets import redact

from ...providers.llm.base import LLMCallError
from ...providers.net import EgressClient
from ...providers.net.safe_http import Resolver, Transport
from ..audience.generator import generate_audiences as _generate_audiences
from .demo import DEMO_PROVIDER, DemoConceptGenerator
from .library import FormatEntry, load_library
from .llm import LLMOutputError, build_request, parse_concepts
from .palette import palette_options
from .providers import DISPLAY, LiveLLM, select_llm
from .traits import build_context, segment_key, stable_seed
from .validation import check_distinct, validate_concept

log = logging.getLogger("soundseed.creative")

MAX_CONCEPTS_PER_CALL = 5
BACKOFF_BASE_S = 0.5
DEMO_LANGUAGE_NOTE = ("Local demo templates write copy in English and Romanian; campaigns in other languages "
                      "get English copy.")


class SoundseedCreativeEngine:
    """Implements `soundseed_contracts.engines.CreativeEngine`.

    All outbound HTTP goes through `app.providers.net.EgressClient` (F-008). `transport`, `resolver` and
    `sleep` are injection points for tests (EgressClient transport/resolver hooks, no-op sleep).
    """

    def __init__(self, settings: EngineSettings, *, transport: Transport | None = None,
                 resolver: Resolver | None = None, sleep: Callable[[float], None] = time.sleep):
        self._settings = settings
        self._library: dict[str, FormatEntry] = load_library(settings.assets_dir)
        self._demo = DemoConceptGenerator(self._library)
        self._sleep = sleep
        # max_retries=0 per request: the engine owns retries, so one EgressClient call == one HTTP attempt.
        self._llm: LiveLLM | None
        self._llm, self._llm_reason = select_llm(settings)
        self._egress: EgressClient | None = None
        if self._llm is not None:
            try:
                self._egress = self._llm.build_client(settings, transport, resolver, sleep)
            except ValueError:  # provider host not in the frozen egress allowlist (F-008)
                name = DISPLAY.get(self._llm.name, self._llm.name)
                self._llm, self._llm_reason = None, (
                    f"{name} is selected but its API host is not in the egress allowlist; "
                    "concepts use local demo templates.")

    # ---- protocol ----------------------------------------------------------------------------
    def list_formats(self) -> list[ContentFormat]:
        return [e.format for e in self._library.values()]

    def generate_audiences(self, brief: CampaignBrief, analysis: MusicAnalysisResult, count: int = 3,
                           spend: SpendGuard | None = None) -> list[AudienceHypothesis]:
        # Audience hypotheses are always produced locally (no external call, nothing to authorize).
        ctx = build_context(brief, analysis)
        rng = random.Random(stable_seed(ctx.seed_material, "audiences", str(count)))
        return _generate_audiences(ctx, self.list_formats(), count, rng)

    def generate_concepts(self, brief: CampaignBrief, analysis: MusicAnalysisResult,
                          segments: list[SegmentCandidate], audiences: list[AudienceHypothesis], count: int,
                          avoid: list[CreativeConcept] | None = None,
                          spend: SpendGuard | None = None) -> list[CreativeConcept]:
        if not (1 <= count <= MAX_CONCEPTS_PER_CALL):
            raise EngineError("invalid_request", f"Between 1 and {MAX_CONCEPTS_PER_CALL} concepts can be generated at once.")
        if not segments or not audiences:
            raise EngineError("invalid_request", "Concepts need at least one excerpt and one audience.")
        avoid = list(avoid or [])
        avoid_formats = {c.format_id for c in avoid}
        if len(self._library) - len(avoid_formats & set(self._library)) < count:
            raise EngineError("no_distinct_concept", "No further distinct content format is available for this campaign.")

        concepts = self._try_llm(brief, analysis, segments, audiences, count, avoid_formats, spend)
        if concepts is None:
            ctx = build_context(brief, analysis)
            # content only (format ids, segment bounds, audience labels): entity ids are random UUIDs, and
            # seeding from them made the demo output differ between identical runs (round 9 flaky test).
            attempt = json.dumps({"avoid": sorted(avoid_formats),
                                  "segments": sorted(segment_key(s) for s in segments),
                                  "audiences": sorted(a.label for a in audiences), "count": count})
            rng = random.Random(stable_seed(ctx.seed_material, "concepts", attempt))
            concepts = self._demo.generate(ctx, segments, audiences, count, avoid_formats, list(analysis.beats), rng)
        concepts = [self.validate_concept(c, segments, audiences) for c in concepts]
        check_distinct(concepts, avoid)
        return concepts

    def validate_concept(self, concept: CreativeConcept, segments: list[SegmentCandidate],
                         audiences: list[AudienceHypothesis], *,
                         asset_ids: Collection[str] | None = None) -> CreativeConcept:
        """`asset_ids`: the campaign's validated user-asset ids. A scene `asset_id` outside it is an error
        (with the default `None`, any pinned asset is rejected)."""
        return validate_concept(concept, self._library, segments, audiences, asset_ids)

    def capabilities(self) -> list[ProviderCapability]:
        if self._llm is not None:
            return [ProviderCapability(capability=Capability.LLM, provider=self._llm.name, mode=ProviderMode.LIVE,
                                       available=True, reason=None, paid=True)]
        if self._llm_reason is not None:  # a live provider is selected but cannot be used
            return [ProviderCapability(capability=Capability.LLM, provider=self._settings.llm_provider,
                                       mode=ProviderMode.LIVE, available=False, reason=self._llm_reason, paid=True)]
        return [ProviderCapability(capability=Capability.LLM, provider=DEMO_PROVIDER, mode=ProviderMode.LOCAL,
                                   available=True, paid=False, reason=DEMO_LANGUAGE_NOTE)]

    # ---- live LLM ------------------------------------------------------------------------------
    def _llm_ready(self, brief: CampaignBrief, spend: SpendGuard | None) -> bool:
        return (self._llm is not None and self._egress is not None
                and brief.external_providers_consent and spend is not None)

    def _try_llm(self, brief, analysis, segments, audiences, count, avoid_formats, spend) -> list[CreativeConcept] | None:
        """Return validated LLM concepts, or None to fall back to demo templates. Never raises for
        provider problems; no HTTP request is made unless every precondition holds."""
        if not self._llm_ready(brief, spend):
            return None
        llm, client = self._llm, self._egress
        if llm is None or client is None:  # pragma: no cover - guarded by _llm_ready
            return None
        secrets = (llm.api_key.get_secret_value(),)
        plan = build_request(brief=brief, analysis=analysis, segments=segments,
                             audiences=audiences, library=self._library, count=count, avoid_formats=avoid_formats)
        body = llm.build_body(plan)
        # conservative: ~3 chars per input token; full output (+ thinking) cap reserved
        estimate = llm.estimate_cost_usd(body)
        attempts = 1 + max(0, self._settings.http_max_retries)
        for attempt in range(attempts):
            if attempt:
                self._sleep(BACKOFF_BASE_S * (2 ** (attempt - 1)))
            # The EgressClient authorizes this attempt (paid=True, reservation from the output caps) and
            # records real token usage afterwards; the engine never authorizes on its own.
            try:
                resp = llm.send(client, body, spend, estimate)
            except LLMCallError as exc:
                log.warning("creative: LLM attempt %d/%d failed: %s", attempt + 1, attempts, redact(str(exc), secrets))
                if not exc.retryable:
                    break
                continue
            except EngineError as exc:
                log.info("creative: LLM call not authorized (%s); using demo templates", exc.code)
                return None
            except Exception as exc:  # noqa: BLE001 - e.g. a failing usage sink must never break generation
                log.error("creative: LLM attempt failed unexpectedly (%s); using demo templates",
                          exc.__class__.__name__)
                return None
            try:
                if resp.problem is not None:  # refusal, truncation, safety block, no candidates...
                    raise LLMOutputError(resp.problem)
                ctx = build_context(brief, analysis)
                lang = "ro" if ctx.is_ro else "en"
                concepts = parse_concepts(
                    resp.text, plan, library=self._library, brief=brief, beats=list(analysis.beats), count=count,
                    provider=llm.name,
                    palette_for=lambda fid, ctx=ctx, lang=lang: palette_options(
                        ctx.affect, ctx.user_cue, stable_seed(ctx.seed_material, "palette", fid), lang))
                concepts = [self.validate_concept(c, segments, audiences) for c in concepts]
                check_distinct(concepts, [])
                if avoid_formats & {c.format_id for c in concepts}:
                    raise LLMOutputError("model reused an avoided format")
                return concepts
            except (LLMOutputError, EngineError) as exc:
                msg = exc.message if isinstance(exc, EngineError) else str(exc)
                log.warning("creative: LLM attempt %d/%d rejected: %s", attempt + 1, attempts, redact(msg, secrets))
        log.warning("creative: LLM unavailable after %d attempt(s); falling back to demo templates", attempts)
        return None
