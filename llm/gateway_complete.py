"""Primary Gateway.complete request orchestration across replay, cache, and live routes."""
from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import replace
from datetime import timezone
from typing import Any, Callable, Optional

from .adapters import AdapterResult
from .budget import (
    ADVISORY_SELECTION_PURPOSES,
    BudgetExceeded,
    BudgetReservation,
)
from .readiness import ProviderConfigurationError
from .decisions import canonical_json
from .router import (
    LLMRequest,
    LLMResponse,
    _canonical_noop_text,
    _sanitize_json_text,
)
from .transport import (
    GatewayInterrupted,
    ProviderUnavailable,
    _RoutePlanExhausted,
    finalize_provider_failure,
)
from observability import get_logger, log_event as operational_log



logger = get_logger("llm")


class _GatewayCompleteMixin:
    async def complete(
            self, req: LLMRequest, *, schema_hint: str = "",
            parsed_transform: Optional[Callable[[Any], Any]] = None,
            parsed_validator: Optional[Callable[[Any], Optional[str]]] = None,
            _budget_reservation: Optional[BudgetReservation] = None,
            ) -> LLMResponse:
        plan = self.route_plan(req)
        selected_target = plan.targets[0]
        provider, model = selected_target.provider, selected_target.model
        strict_contract = self.config.get("llm", {}).get("response_contract") == "required-json-v2"
        if strict_contract and req.evaluation is None:
            floor = max(self.config.get("llm", {}).get("providers", {}).get(
                target.provider, {}).get("minimum_output_tokens", 0) for target in plan.targets)
            req = replace(req, max_tokens=max(req.max_tokens, floor))
            if schema_hint:
                req = replace(req, system=req.system + "\nReturn only a complete JSON object matching "
                    "this response contract. Keep prose concise; do not use Markdown fences.\n" + schema_hint)
        adapter = self.adapters.get(provider)
        if adapter is None:
            operational_log(logger, logging.ERROR, "llm.route.unavailable",
                            run_id=self.run_id, provider=provider, model=model,
                            role=req.role, purpose=req.purpose, tick=req.tick)
            raise ProviderConfigurationError([f"routed provider '{provider}' is unavailable"])
        cache_key = self._cache_key(req, provider, model)
        # Share provider KV-cache routing buckets across citizens of the same
        # run, role, and purpose instead of sharding by agent_id.
        provider_cache_key = f"{self.run_id}:{req.role}:{req.purpose}"
        attempt_ids: list[int] = []
        logical_deadline = time.monotonic() + self.logical_deadline_s
        operational_log(logger, logging.DEBUG, "llm.request.started",
                        run_id=self.run_id, provider=provider, model=model,
                        role=req.role, purpose=req.purpose, agent_id=req.agent_id,
                        tick=req.tick, replay=self.replay,
                        assigned_tier=plan.assigned_tier,
                        effective_tier=plan.effective_tier,
                        route_reason=plan.reason)

        if self.replay:
            replayed = self._replay_lookup(
                cache_key, req, schema_hint, parsed_transform, parsed_validator,
                alternate_keys=tuple(
                    self._cache_key(req, target.provider, target.model)
                    for target in plan.targets[1:]),
                allowed_models=tuple(target.model for target in plan.targets))
            if replayed is not None:
                response, source_row = replayed
                source_id = int(source_row["id"])
                prelogged_id = self._replay_prelogged_call_ids.pop(source_id, None)
                if prelogged_id is not None:
                    response.call_id = prelogged_id
                else:
                    response.call_id = self._log_replay_call(req, cache_key, source_row)
                    self._replay_accounted_call_ids.add(source_id)
                operational_log(logger, logging.DEBUG, "llm.replay.hit",
                                run_id=self.run_id, model=model, role=req.role,
                                purpose=req.purpose, agent_id=req.agent_id, tick=req.tick)
                if (plan.tiered or req.evaluation is not None or strict_contract) and not response.ok:
                    raise ProviderUnavailable(
                        "replay", response.model, req.purpose,
                        "recorded live response failed its JSON contract", attempts=0)
                return response
            operational_log(logger, logging.ERROR, "llm.replay.missing",
                            run_id=self.run_id, model=model, role=req.role,
                            purpose=req.purpose, agent_id=req.agent_id, tick=req.tick)
            raise ProviderUnavailable(
                "replay", model, req.purpose,
                f"stored response missing for cache key {cache_key}", attempts=0)

        resumed = None
        tick_key = int(req.tick)
        tick_seen = self._tick_durable_keys.get(tick_key)
        if tick_seen is None and tick_key not in self._tick_durable_keys:
            has_prior = self.store.query_one(
                "SELECT 1 FROM llm_calls WHERE tick=? LIMIT 1", (tick_key,)
            ) is not None
            tick_seen = None if has_prior else set()
            if len(self._tick_durable_keys) >= 16:
                self._tick_durable_keys.clear()
            self._tick_durable_keys[tick_key] = tick_seen
        for durable_target in plan.targets:
            durable_key = (
                cache_key
                if durable_target.provider == provider and durable_target.model == model
                else self._cache_key(req, durable_target.provider, durable_target.model)
            )
            if tick_seen is not None and durable_key not in tick_seen:
                continue
            resumed = self._durable_lookup(
                durable_key, schema_hint, parsed_validator)
            if resumed is not None:
                break
        if resumed is not None:
            if (plan.tiered or req.evaluation is not None or strict_contract) and not resumed.ok:
                # Mirror the replay branch: a stored live completion that failed
                # its contract must pause the tiered run again, not resume as a
                # silent no-op decision.
                raise ProviderUnavailable(
                    "resume", resumed.model, req.purpose,
                    "stored live response failed its JSON contract", attempts=0)
            if parsed_transform is not None:
                resumed.parsed = parsed_transform(resumed.parsed)
            operational_log(
                logger, logging.DEBUG, "llm.resume.hit",
                run_id=self.run_id, provider=resumed.provider, model=resumed.model,
                role=req.role, purpose=req.purpose, agent_id=req.agent_id,
                tick=req.tick)
            return resumed

        # Atomic pre-flight cost reservation eliminates concurrent in-flight overshoot.
        pricing = self.pricing.get(model, {"in": 0, "out": 0, "cache": 0})
        est_cost = max(
            self._estimate_cost(
                req, self.pricing.get(
                    target.model, {"in": 0, "out": 0, "cache": 0}))
            for target in plan.targets)
        budget_reservations: list[BudgetReservation] = []
        if _budget_reservation is not None:
            budget_reservations.append(_budget_reservation)
        elif est_cost > 0 or req.purpose in ADVISORY_SELECTION_PURPOSES:
            try:
                initial_res = self.governor.reserve_cost(est_cost, req.purpose)
                if initial_res is not None:
                    budget_reservations.append(initial_res)
            except BudgetExceeded:
                operational_log(logger, logging.WARNING, "llm.budget.rejected",
                                run_id=self.run_id, model=model, purpose=req.purpose,
                                tick=req.tick, estimated_cost_usd=est_cost,
                                spend_usd=self.governor.total_spend(),
                                reserved_usd=self.governor.reserved_spend(),
                                cap_usd=self.governor.cap_usd)
                raise

        def reserve_followup(
            spent_so_far: float,
            next_req: LLMRequest,
            next_pricing: dict,
            *,
            min_next_est: float = 0.0,
        ) -> None:
            next_est = max(
                self._estimate_cost(next_req, next_pricing) / 2.0,
                max(0.0, float(min_next_est)),
            )
            if next_est <= 0.0:
                return
            currently_reserved = sum(
                res.amount_usd for res in budget_reservations if not res.settled
            )
            extra_needed = (float(spent_so_far) + next_est) - currently_reserved
            if extra_needed > 1e-12:
                extra = self.governor.reserve_cost(extra_needed, req.purpose)
                if extra is not None:
                    budget_reservations.append(extra)

        started = self._datetime_cls().now(timezone.utc)
        try:
            try:
                if plan.tiered:
                    result, attempts, selected_target, attempt_ids = await self._call_route_plan(
                        plan, req, req.messages(), self._sampling_temperature("primary", req.temperature),
                        provider_cache_key, logical_deadline)
                    provider, model = selected_target.provider, selected_target.model
                    adapter = self.adapters[provider]
                    cache_key = self._cache_key(req, provider, model)
                    pricing = self.pricing.get(
                        model, {"in": 0, "out": 0, "cache": 0})
                else:
                    result, attempts = await self._call_adapter(
                        provider, adapter, model, req, req.messages(), self._sampling_temperature("primary", req.temperature),
                        provider_cache_key, plan=plan, attempt_ids_out=attempt_ids)
            except (GatewayInterrupted, BudgetExceeded):
                raise
            except _RoutePlanExhausted as exhausted:
                attempt_ids = exhausted.attempt_ids
                exc = exhausted.error
                latency_ms = int((self._datetime_cls().now(timezone.utc) - started).total_seconds() * 1000)
                failure = finalize_provider_failure(
                    self.store, self.run_id, req,
                    provider=provider, model=model,
                    message=f"{type(exc).__name__}: {exc}",
                    latency_ms=latency_ms, attempts=max(1, len(attempt_ids)),
                    log_event_name="llm.request.failed", error_type=type(exc).__name__,
                )
                raise failure from None
            except Exception as exc:
                latency_ms = int((self._datetime_cls().now(timezone.utc) - started).total_seconds() * 1000)
                failure = finalize_provider_failure(
                    self.store, self.run_id, req,
                    provider=provider, model=model,
                    message=f"{type(exc).__name__}: {exc}",
                    latency_ms=latency_ms, attempts=self.provider_retries + 1,
                    log_event_name="llm.request.failed", error_type=type(exc).__name__,
                )
                raise failure from None
            latency_ms = int((self._datetime_cls().now(timezone.utc) - started).total_seconds() * 1000)
            cost_override: float | None = result.reported_cost_usd if req.evaluation is not None else None

            if req.evaluation is not None and getattr(adapter, "name", None) not in {"openrouter_decisions", "typesafe_decisions"}:
                answer, valid = self._parse(result.text)
                result.text = canonical_json({
                    "answers": answer.get("answers") if valid and isinstance(answer, dict) else None,
                    "model": str(result.raw.get("model") or model),
                    "usage": {"input_tokens": result.in_tokens, "output_tokens": result.out_tokens},
                })
                result.raw["cost_basis"] = "provider_reported" if cost_override is not None else "declared_tariff"

            raw_text = result.text or ""
            if not (
                provider == "scripted"
                and result.raw == {"scripted": True}
                and "<" not in raw_text
                and "think" not in raw_text.lower()
                and "reasoning_" not in raw_text.lower()
                and "sk-" not in raw_text
            ):
                result.text = _sanitize_json_text(
                    raw_text, preserve_root_reasoning=True)
            parsed, ok = self._parse(result.text)
            if ok and schema_hint:
                ok = self._matches_schema(parsed, schema_hint)
            validation_error = (
                self._parsed_validation_error(parsed, parsed_validator) if ok else None)
            if validation_error is not None:
                ok = False
            if not ok and attempt_ids:
                self._mark_attempt_invalid(
                    attempt_ids[-1], validation_error or "invalid JSON contract")
            if not ok and provider not in ("scripted", "mock") and req.evaluation is None:
                operational_log(logger, logging.WARNING, "llm.repair.started",
                                run_id=self.run_id, provider=provider, model=model,
                                role=req.role, purpose=req.purpose, agent_id=req.agent_id,
                                tick=req.tick)
                initial_result = result
                repair = LLMRequest(
                    role=req.role, purpose=req.purpose, system=req.system,
                    user=(req.user
                          + "\n\nYour previous reply did not match the required JSON contract. "
                            "Reply ONLY with the JSON object."
                          + (f" Required shape: {schema_hint}" if schema_hint else "")
                          + (f" Contract error: {validation_error}"
                             if validation_error else "")),
                    context=req.context, agent_id=req.agent_id, tick=req.tick,
                    max_tokens=req.max_tokens, temperature=0.2)

                def persist_initial_completion(reason: str) -> None:
                    """Meter the billable first completion even if repair cannot finish."""
                    partial = AdapterResult(
                        text=(initial_result.text if plan.tiered else _canonical_noop_text()),
                        in_tokens=initial_result.in_tokens,
                        out_tokens=initial_result.out_tokens,
                        cached_in_tokens=initial_result.cached_in_tokens,
                        raw={
                            "provider_calls": 1,
                            "initial": initial_result.raw,
                            "repair_failed": reason[:120],
                        },
                    )
                    cached_p, cost_p = self._price(
                        model, partial.in_tokens, partial.out_tokens,
                        partial.cached_in_tokens, pricing)
                    partial_latency_ms = int(
                        (self._datetime_cls().now(timezone.utc) - started).total_seconds() * 1000)
                    partial_call_id = self._log_call(
                        req, provider, model, cache_key, partial, cost_p, cached_p,
                        partial_latency_ms, reservations=budget_reservations)
                    self._link_attempts(partial_call_id, attempt_ids)

                try:
                    _, initial_cost = self._price(
                        model, initial_result.in_tokens, initial_result.out_tokens,
                        initial_result.cached_in_tokens, pricing)
                    reserve_followup(
                        initial_cost, repair, pricing, min_next_est=initial_cost)
                    if plan.tiered:
                        (repaired_result, repair_attempts, _repair_target,
                         repair_attempt_ids) = await self._call_route_plan(
                            plan, repair, repair.messages(), self._sampling_temperature("repair", 0.2),
                            provider_cache_key, logical_deadline,
                            targets=(selected_target,))
                        attempt_ids.extend(repair_attempt_ids)
                    else:
                        repaired_result, repair_attempts = await self._call_adapter(
                            provider, adapter, model, repair, repair.messages(), self._sampling_temperature("repair", 0.2),
                            provider_cache_key, plan=plan, attempt_ids_out=attempt_ids)
                    repaired_result.text = _sanitize_json_text(
                        repaired_result.text, preserve_root_reasoning=True)
                    attempts += repair_attempts
                except (GatewayInterrupted, BudgetExceeded) as exc:
                    persist_initial_completion(type(exc).__name__)
                    raise
                except asyncio.CancelledError:
                    persist_initial_completion("CancelledError")
                    raise
                except Exception as exc:
                    if isinstance(exc, _RoutePlanExhausted):
                        attempt_ids.extend(exc.attempt_ids)
                        exc = exc.error
                    if plan.tiered and selected_target.route_index == 0 and len(plan.targets) > 1:
                        result = AdapterResult(
                            text=initial_result.text,
                            in_tokens=initial_result.in_tokens,
                            out_tokens=initial_result.out_tokens,
                            cached_in_tokens=initial_result.cached_in_tokens,
                            raw={
                                "provider_calls": 1,
                                "initial": initial_result.raw,
                                "repair_failed": type(exc).__name__[:120],
                            },
                        )
                        operational_log(
                            logger, logging.WARNING, "llm.repair.fallback_next",
                            run_id=self.run_id, provider=provider, model=model,
                            role=req.role, purpose=req.purpose, agent_id=req.agent_id,
                            tick=req.tick, error_type=type(exc).__name__,
                        )
                    else:
                        persist_initial_completion(type(exc).__name__)
                        latency_ms = int((self._datetime_cls().now(timezone.utc) - started).total_seconds() * 1000)
                        failure = finalize_provider_failure(
                            self.store, self.run_id, req,
                            provider=provider, model=model,
                            message=f"repair {type(exc).__name__}: {exc}",
                            latency_ms=latency_ms, attempts=attempts + self.provider_retries + 1,
                            log_event_name="llm.repair.failed", error_type=type(exc).__name__,
                        )
                        raise failure from None
                else:
                    result = AdapterResult(
                        text=repaired_result.text,
                        in_tokens=initial_result.in_tokens + repaired_result.in_tokens,
                        out_tokens=initial_result.out_tokens + repaired_result.out_tokens,
                        cached_in_tokens=(initial_result.cached_in_tokens
                                          + repaired_result.cached_in_tokens),
                        raw={"provider_calls": 2, "repair": {
                            "initial": initial_result.raw, "final": repaired_result.raw}},
                    )
                    parsed, ok = self._parse(result.text)
                    if ok and schema_hint:
                        ok = self._matches_schema(parsed, schema_hint)
                    validation_error = (
                        self._parsed_validation_error(parsed, parsed_validator)
                        if ok else None)
                    if validation_error is not None:
                        ok = False
                    if not ok and attempt_ids:
                        self._mark_attempt_invalid(
                            attempt_ids[-1], validation_error or "invalid JSON contract")
                    operational_log(logger, logging.INFO, "llm.repair.completed",
                                    run_id=self.run_id, provider=provider, model=model,
                                    role=req.role, purpose=req.purpose, agent_id=req.agent_id,
                                    tick=req.tick, valid=ok)
            if (not ok and plan.tiered and selected_target.route_index == 0
                    and len(plan.targets) > 1):
                failed_result = result
                failed_provider, failed_model = provider, model
                failed_pricing = pricing
                failed_cached, failed_cost = self._price(
                    failed_model, failed_result.in_tokens, failed_result.out_tokens,
                    failed_result.cached_in_tokens, failed_pricing)
                fallback_target = plan.targets[1]
                operational_log(
                    logger, logging.WARNING, "llm.contract.fallback_started",
                    run_id=self.run_id, provider=failed_provider, model=failed_model,
                    fallback_provider=fallback_target.provider,
                    fallback_model=fallback_target.model, role=req.role,
                    purpose=req.purpose, agent_id=req.agent_id, tick=req.tick)
                try:
                    fallback_pricing = self.pricing.get(
                        fallback_target.model, {"in": 0, "out": 0, "cache": 0})
                    reserve_followup(failed_cost, req, fallback_pricing)
                    (fallback_result, fallback_attempts, selected_target,
                     fallback_attempt_ids) = await self._call_route_plan(
                        plan, req, req.messages(), self._sampling_temperature("primary", req.temperature),
                        provider_cache_key, logical_deadline,
                        targets=(fallback_target,))
                    attempt_ids.extend(fallback_attempt_ids)
                    attempts += fallback_attempts
                except GatewayInterrupted:
                    raise
                except asyncio.CancelledError:
                    raise
                except Exception as exc:
                    if isinstance(exc, _RoutePlanExhausted):
                        attempt_ids.extend(exc.attempt_ids)
                        exc = exc.error
                    latency_ms = int(
                        (self._datetime_cls().now(timezone.utc) - started).total_seconds() * 1000)
                    call_id = self._log_call(
                        req, failed_provider, failed_model,
                        self._cache_key(req, failed_provider, failed_model),
                        failed_result, failed_cost, failed_cached, latency_ms,
                        reservations=budget_reservations)
                    self._link_attempts(call_id, attempt_ids)
                    if isinstance(exc, BudgetExceeded):
                        raise
                    failure = finalize_provider_failure(
                        self.store, self.run_id, req,
                        provider=fallback_target.provider, model=fallback_target.model,
                        message=f"contract fallback {type(exc).__name__}: {exc}",
                        latency_ms=latency_ms, attempts=max(1, len(attempt_ids)),
                        log_event_name="llm.contract.fallback_failed",
                        error_type=type(exc).__name__,
                    )
                    raise failure from None

                provider, model = selected_target.provider, selected_target.model
                adapter = self.adapters[provider]
                cache_key = self._cache_key(req, provider, model)
                pricing = self.pricing.get(
                    model, {"in": 0, "out": 0, "cache": 0})
                fallback_result.text = _sanitize_json_text(
                    fallback_result.text, preserve_root_reasoning=True)
                parsed, ok = self._parse(fallback_result.text)
                if ok and schema_hint:
                    ok = self._matches_schema(parsed, schema_hint)
                validation_error = (
                    self._parsed_validation_error(parsed, parsed_validator)
                    if ok else None)
                if validation_error is not None:
                    ok = False
                if not ok and attempt_ids:
                    self._mark_attempt_invalid(
                        attempt_ids[-1],
                        validation_error or "invalid JSON contract")

                if not ok and provider not in ("scripted", "mock"):
                    operational_log(
                        logger, logging.WARNING, "llm.repair.started",
                        run_id=self.run_id, provider=provider, model=model,
                        role=req.role, purpose=req.purpose, agent_id=req.agent_id,
                        tick=req.tick)
                    fallback_initial = fallback_result
                    fallback_repair = LLMRequest(
                        role=req.role, purpose=req.purpose, system=req.system,
                        user=(
                            req.user
                            + "\n\nYour previous reply did not match the required "
                              "JSON contract. Reply ONLY with the JSON object."
                            + (f" Required shape: {schema_hint}"
                               if schema_hint else "")
                            + (f" Contract error: {validation_error}"
                               if validation_error else "")),
                        context=req.context, agent_id=req.agent_id, tick=req.tick,
                        max_tokens=req.max_tokens, temperature=0.2)
                    try:
                        _, fallback_initial_cost = self._price(
                            model, fallback_initial.in_tokens,
                            fallback_initial.out_tokens,
                            fallback_initial.cached_in_tokens, pricing)
                        reserve_followup(
                            failed_cost + fallback_initial_cost,
                            fallback_repair,
                            pricing,
                            min_next_est=fallback_initial_cost,
                        )
                        (repaired_fallback, repair_attempts, _repair_target,
                         repair_attempt_ids) = await self._call_route_plan(
                            plan, fallback_repair, fallback_repair.messages(), self._sampling_temperature("repair", 0.2),
                            provider_cache_key, logical_deadline,
                            targets=(selected_target,))
                        attempt_ids.extend(repair_attempt_ids)
                        attempts += repair_attempts
                    except GatewayInterrupted:
                        raise
                    except asyncio.CancelledError:
                        raise
                    except Exception as exc:
                        if isinstance(exc, _RoutePlanExhausted):
                            attempt_ids.extend(exc.attempt_ids)
                            exc = exc.error
                        fallback_result = AdapterResult(
                            text=fallback_initial.text,
                            in_tokens=fallback_initial.in_tokens,
                            out_tokens=fallback_initial.out_tokens,
                            cached_in_tokens=fallback_initial.cached_in_tokens,
                            raw={
                                "provider_calls": 1,
                                "initial": fallback_initial.raw,
                                "repair_failed": type(exc).__name__,
                            },
                        )
                        fallback_cached, fallback_cost = self._price(
                            model, fallback_result.in_tokens,
                            fallback_result.out_tokens,
                            fallback_result.cached_in_tokens, pricing)
                        combined = AdapterResult(
                            text=fallback_result.text,
                            in_tokens=(
                                failed_result.in_tokens + fallback_result.in_tokens),
                            out_tokens=(
                                failed_result.out_tokens + fallback_result.out_tokens),
                            cached_in_tokens=(
                                failed_result.cached_in_tokens
                                + fallback_result.cached_in_tokens),
                            raw={
                                "provider_calls": 3,
                                "contract_fallback": {
                                    "failed": {
                                        "provider": failed_provider,
                                        "model": failed_model,
                                        "raw": failed_result.raw,
                                    },
                                    "final": {
                                        "provider": provider,
                                        "model": model,
                                        "raw": fallback_result.raw,
                                    },
                                },
                            },
                        )
                        latency_ms = int(
                            (self._datetime_cls().now(timezone.utc) - started).total_seconds()
                            * 1000)
                        call_id = self._log_call(
                            req, provider, model, cache_key, combined,
                            round(failed_cost + fallback_cost, 8),
                            failed_cached or fallback_cached, latency_ms,
                            reservations=budget_reservations)
                        self._link_attempts(call_id, attempt_ids)
                        if isinstance(exc, BudgetExceeded):
                            raise
                        failure = finalize_provider_failure(
                            self.store, self.run_id, req,
                            provider=provider, model=model,
                            message=f"fallback repair {type(exc).__name__}: {exc}",
                            latency_ms=latency_ms, attempts=max(1, len(attempt_ids)),
                            log_event_name=None,
                        )
                        raise failure from None
                    repaired_fallback.text = _sanitize_json_text(
                        repaired_fallback.text, preserve_root_reasoning=True)
                    fallback_result = AdapterResult(
                        text=repaired_fallback.text,
                        in_tokens=(
                            fallback_initial.in_tokens + repaired_fallback.in_tokens),
                        out_tokens=(
                            fallback_initial.out_tokens
                            + repaired_fallback.out_tokens),
                        cached_in_tokens=(
                            fallback_initial.cached_in_tokens
                            + repaired_fallback.cached_in_tokens),
                        raw={"provider_calls": 2, "repair": {
                            "initial": fallback_initial.raw,
                            "final": repaired_fallback.raw}},
                    )
                    parsed, ok = self._parse(fallback_result.text)
                    if ok and schema_hint:
                        ok = self._matches_schema(parsed, schema_hint)
                    validation_error = (
                        self._parsed_validation_error(parsed, parsed_validator)
                        if ok else None)
                    if validation_error is not None:
                        ok = False
                    if not ok and attempt_ids:
                        self._mark_attempt_invalid(
                            attempt_ids[-1],
                            validation_error or "invalid JSON contract")
                    operational_log(
                        logger, logging.INFO, "llm.repair.completed",
                        run_id=self.run_id, provider=provider, model=model,
                        role=req.role, purpose=req.purpose,
                        agent_id=req.agent_id, tick=req.tick, valid=ok)

                fallback_cached, fallback_cost = self._price(
                    model, fallback_result.in_tokens, fallback_result.out_tokens,
                    fallback_result.cached_in_tokens, pricing)
                failed_calls = int(
                    failed_result.raw.get("provider_calls", 1)
                    if isinstance(failed_result.raw, dict) else 1)
                fallback_calls = int(
                    fallback_result.raw.get("provider_calls", 1)
                    if isinstance(fallback_result.raw, dict) else 1)
                result = AdapterResult(
                    text=fallback_result.text,
                    in_tokens=failed_result.in_tokens + fallback_result.in_tokens,
                    out_tokens=failed_result.out_tokens + fallback_result.out_tokens,
                    cached_in_tokens=(
                        failed_result.cached_in_tokens
                        + fallback_result.cached_in_tokens),
                    raw={
                        "provider_calls": failed_calls + fallback_calls,
                        "contract_fallback": {
                            "failed": {
                                "provider": failed_provider,
                                "model": failed_model,
                                "raw": failed_result.raw,
                            },
                            "final": {
                                "provider": provider,
                                "model": model,
                                "raw": fallback_result.raw,
                            },
                        },
                    },
                )
                cost_override = round(failed_cost + fallback_cost, 8)
                latency_ms = int(
                    (self._datetime_cls().now(timezone.utc) - started).total_seconds() * 1000)
                operational_log(
                    logger, logging.INFO, "llm.contract.fallback_completed",
                    run_id=self.run_id, provider=provider, model=model,
                    role=req.role, purpose=req.purpose, agent_id=req.agent_id,
                    tick=req.tick, valid=ok)
            if not ok:
                if (plan.tiered or req.evaluation is not None or strict_contract
                        or self.config.get("llm", {}).get("research_response_contract") == "required-json-v1"):
                    if cost_override is None:
                        cached, cost = self._price(
                            model, result.in_tokens, result.out_tokens,
                            result.cached_in_tokens, pricing)
                    else:
                        cached = result.cached_in_tokens > 0
                        cost = cost_override
                    call_id = self._log_call(
                        req, provider, model, cache_key, result, cost, cached, latency_ms,
                        reservations=budget_reservations)
                    self._link_attempts(call_id, attempt_ids)
                    failure = finalize_provider_failure(
                        self.store, self.run_id, req,
                        provider=provider, model=model,
                        message=validation_error or "live provider returned invalid JSON after repair",
                        latency_ms=latency_ms, attempts=max(1, len(attempt_ids)),
                        log_event_name=None,
                    )
                    raise failure
                parsed = {"reasoning": "unparseable output; no-op", "actions": [{"type": "do_nothing"}]}
                result.text = _canonical_noop_text()
                operational_log(logger, logging.WARNING, "llm.contract.invalid",
                                run_id=self.run_id, provider=provider, model=model,
                                role=req.role, purpose=req.purpose, agent_id=req.agent_id,
                                tick=req.tick)

            if cost_override is None:
                cached, cost = self._price(
                    model, result.in_tokens, result.out_tokens,
                    result.cached_in_tokens, pricing)
            else:
                cached = result.cached_in_tokens > 0
                cost = cost_override
            call_id = self._log_call(
                req, provider, model, cache_key, result, cost, cached, latency_ms,
                reservations=budget_reservations)
            self._link_attempts(call_id, attempt_ids)
            if parsed_transform is not None:
                parsed = parsed_transform(parsed)
            operational_log(logger, logging.DEBUG, "llm.request.completed",
                            run_id=self.run_id, provider=provider, model=model,
                            role=req.role, purpose=req.purpose, agent_id=req.agent_id,
                            tick=req.tick, attempts=attempts, latency_ms=latency_ms,
                            in_tokens=result.in_tokens, out_tokens=result.out_tokens,
                            cached_in_tokens=result.cached_in_tokens, cost_usd=cost,
                            valid=ok)

            return LLMResponse(text=result.text, parsed=parsed, provider=provider, model=model,
                               in_tokens=result.in_tokens, out_tokens=result.out_tokens,
                               cost_usd=cost, cached=cached, ok=ok, call_id=call_id)
        finally:
            for res in budget_reservations:
                self.governor.release_reservation(res)
