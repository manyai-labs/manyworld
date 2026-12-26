"""Route planning, citizen model assignment, rate-limit tracking, and preflight checks."""
from __future__ import annotations

import asyncio
import json
import logging
import time
from dataclasses import replace
from datetime import timezone
from typing import Any, Optional

from engine.store import load_json
from .adapters import Adapter, AdapterHTTPError, AdapterResult
from .budget import (
    ADVISORY_SELECTION_PURPOSES,
    BudgetExceeded,
    BudgetReservation,
)
from .readiness import ProviderConfigurationError, openrouter_route_error, validate_llm_config
from .decisions import DECISIONS_CONTRACT, response_error, validate_evaluation
from .router import (
    LLMRequest,
    LLMResponse,
    RoutePlan,
    RouteTarget,
    _sanitize_json_text,
    resolve_request_priority,
    resolve_route_target,
    sanitize_provider_error,
    sanitize_provider_raw,
)
from .transport import (
    GatewayInterrupted,
)
from observability import get_logger, log_event as operational_log, safe_fields



logger = get_logger("llm")


class _GatewayRoutingMixin:
    def route(self, role: str, purpose: str) -> tuple[str, str]:
        if self.tier_routes:
            plan = self.route_plan(LLMRequest(role=role, purpose=purpose))
            return plan.targets[0].provider, plan.targets[0].model
        r = self.routes.get(role) or self.routes.get(purpose) or self.default_route
        return r.get("provider", "scripted"), r.get("model", "scripted")

    def route_plan(self, req: LLMRequest) -> RoutePlan:
        if req.evaluation is not None:
            if self.decision_policy is None or req.evaluation_route not in {"primary", "escalation"}:
                raise ProviderConfigurationError(["typed evaluation requires its declared policy route"])
            route = self.decision_policy.get(req.evaluation_route)
            if not isinstance(route, dict):
                raise ProviderConfigurationError(["typed escalation route is not declared"])
            target = self._route_target(route, 0)
            tier = self._assigned_model_tier(req) if self.tier_routes else "legacy"
            return RoutePlan(tier, tier, "declared typed decision " + req.evaluation_route,
                             (target,), tiered=target.provider not in {"scripted", "mock"})
        cohort = self._citizen_model_cohort(req.agent_id)
        if cohort is not None:
            assigned = (
                self._assigned_model_tier(req) if self.tier_routes else "legacy")
            targets = self._live_route_targets(
                cohort, "citizen model cohorts")
            return RoutePlan(
                assigned_tier=assigned,
                effective_tier=assigned,
                reason=(
                    f"deterministic citizen model cohort {cohort['name']}; "
                    f"agent compute plan {assigned}"),
                targets=tuple(targets[:2]),
                tiered=True,
            )
        if not self.tier_routes:
            r = self.routes.get(req.role) or self.routes.get(req.purpose) or self.default_route
            return RoutePlan(
                assigned_tier="legacy", effective_tier="legacy",
                reason="legacy role/purpose route",
                targets=(self._route_target(r, 0),), tiered=False)

        assigned = self._assigned_model_tier(req)
        effective = assigned
        reason = f"agent compute plan {assigned}"
        if assigned == "premium" and req.purpose in self.background_flash_purposes:
            effective = "flash"
            reason = f"premium agent background purpose {req.purpose} uses flash"
        route_cfg: Any
        if effective == "premium":
            route_cfg = (
                self.premium_routes.get(req.role)
                or self.premium_routes.get(req.purpose)
                or self.tier_routes.get("premium"))
            if req.role in self.premium_routes or req.purpose in self.premium_routes:
                reason += f"; premium specialization for {req.role or req.purpose}"
        else:
            route_cfg = self.tier_routes.get(effective)
        if not isinstance(route_cfg, dict):
            raise ProviderConfigurationError([
                f"no tier route configured for {effective}"])
        targets = self._live_route_targets(route_cfg, "tiered live routes")
        return RoutePlan(
            assigned_tier=assigned, effective_tier=effective,
            reason=reason, targets=tuple(targets[:2]), tiered=True)

    def _live_route_targets(self, route_cfg: dict, label: str) -> list[RouteTarget]:
        targets = [self._route_target(route_cfg.get("primary", route_cfg), 0)]
        fallback_cfg = route_cfg.get("fallback")
        if isinstance(fallback_cfg, dict):
            fallback = self._route_target(fallback_cfg, 1)
            if (fallback.provider, fallback.model) != (
                    targets[0].provider, targets[0].model):
                targets.append(fallback)
        if any(target.provider in {"scripted", "mock"} for target in targets):
            raise ProviderConfigurationError([
                f"{label} cannot use scripted or mock providers"])
        return targets

    def _assigned_model_tier(self, req: LLMRequest) -> str:
        value: object = self.role_tiers.get(req.role, "flash")
        if req.agent_id is not None:
            value = self.store.scalar(
                "SELECT model_tier FROM agents WHERE id=?", (req.agent_id,),
                default=value)
        tier = str(value or "local").lower().strip()
        if tier == "strong":
            tier = "premium"
        elif tier == "citizen":
            tier = "local"
        return tier if tier in {"local", "flash", "premium"} else "local"

    def _citizen_model_assignment_map(self) -> dict[int, dict]:
        if self._citizen_model_assignments is not None:
            return self._citizen_model_assignments
        required = sum(int(cohort["count"])
                       for cohort in self.citizen_model_cohorts)
        if required <= 0:
            self._citizen_model_assignments = {}
            return self._citizen_model_assignments
        rows = self.store.query(
            "SELECT id FROM agents WHERE kind='citizen' ORDER BY id LIMIT ?",
            (required,),
        )
        if len(rows) < required:
            # Gateway construction precedes genesis. Do not freeze a partial
            # assignment if a route is inspected before all citizens exist.
            return {}
        assignments: dict[int, dict] = {}
        offset = 0
        for cohort in self.citizen_model_cohorts:
            count = int(cohort["count"])
            for row in rows[offset:offset + count]:
                assignments[int(row["id"])] = cohort
            offset += count
        self._citizen_model_assignments = assignments
        return assignments

    def _citizen_model_cohort(self, agent_id: int | None) -> dict | None:
        if agent_id is None or not self.citizen_model_cohorts:
            return None
        return self._citizen_model_assignment_map().get(int(agent_id))

    def citizen_model_assignment_status(self) -> list[dict[str, Any]]:
        assignments = self._citizen_model_assignment_map()
        status: list[dict[str, Any]] = []
        for cohort in self.citizen_model_cohorts:
            name = str(cohort["name"])
            primary = self._route_target(cohort["primary"], 0)
            agent_ids = sorted(
                agent_id for agent_id, assigned in assignments.items()
                if str(assigned["name"]) == name)
            status.append({
                "name": name,
                "configured_count": int(cohort["count"]),
                "assigned_count": len(agent_ids),
                "agent_ids": agent_ids,
                "provider": primary.provider,
                "model": primary.model,
            })
        return status

    def _route_target(self, route: Any, route_index: int) -> RouteTarget:
        return resolve_route_target(route, route_index, self.provider_configs)

    @staticmethod
    def _request_priority(req: LLMRequest) -> int:
        return resolve_request_priority(req)

    def _all_configured_targets(self) -> tuple[RouteTarget, ...]:
        route_configs: list[Any] = [self.default_route, *self.routes.values()]
        if self.decision_policy is not None:
            route_configs.extend(self.decision_policy[key] for key in ("primary", "escalation")
                                 if self.decision_policy.get(key) is not None)
        for group in (self.tier_routes, self.premium_routes):
            for route in group.values():
                if isinstance(route, dict) and (
                        "primary" in route or "fallback" in route):
                    if route.get("primary") is not None:
                        route_configs.append(route["primary"])
                    if route.get("fallback") is not None:
                        route_configs.append(route["fallback"])
                else:
                    route_configs.append(route)
        for cohort in self.citizen_model_cohorts:
            route_configs.append(cohort["primary"])
            if cohort.get("fallback") is not None:
                route_configs.append(cohort["fallback"])
        targets: list[RouteTarget] = []
        seen: set[tuple[str, str]] = set()
        for route in route_configs:
            if not isinstance(route, dict):
                continue
            target = self._route_target(route, 0)
            pair = (target.provider, target.model)
            if pair not in seen:
                seen.add(pair)
                targets.append(target)
        return tuple(targets)

    def readiness(self) -> dict:
        return self.readiness_report

    def interrupt_pending(self) -> None:
        self._interrupt_event.set()
        for task in tuple(self._active_adapter_tasks):
            task.cancel()

    def clear_interrupt(self) -> None:
        self._interrupt_event.clear()

    def rate_limit_status(self) -> Optional[dict]:
        active = []
        now = time.time()
        for state in self._rate_limits.values():
            remaining = max(0.0, float(state["retry_at_epoch"]) - now)
            if remaining > 0:
                active.append({**state, "cooldown_remaining_s": round(remaining, 3)})
        if not active:
            return None
        return max(active, key=lambda item: item["retry_at_epoch"])

    async def _wait_for_provider(self, provider: str) -> None:
        state = self._rate_limits.get(provider)
        if not state:
            return
        remaining = float(state["retry_at_epoch"]) - time.time()
        if remaining <= 0:
            return
        try:
            await asyncio.wait_for(self._interrupt_event.wait(), timeout=remaining)
        except asyncio.TimeoutError:
            return
        raise GatewayInterrupted(f"operator interrupted {provider} rate-limit cooldown")

    def _record_rate_limit(self, provider: str, model: str, req: LLMRequest,
                           exc: AdapterHTTPError) -> dict:
        previous = self._rate_limits.get(provider)
        attempt = int(previous["attempts"]) + 1 if previous else 1
        fallback = self.rate_limit_backoff_s[
            min(attempt - 1, len(self.rate_limit_backoff_s) - 1)]
        delay = float(exc.retry_after_s) if exc.retry_after_s is not None else fallback
        retry_at_epoch = max(
            float(previous["retry_at_epoch"]) if previous else 0.0,
            time.time() + max(0.01, delay))
        state = {
            "provider": provider,
            "model": model,
            "attempts": attempt,
            "cooldown_s": round(max(0.01, delay), 3),
            "retry_at_epoch": retry_at_epoch,
            "next_retry_at": self._datetime_cls().fromtimestamp(
                retry_at_epoch, timezone.utc).isoformat(),
            "status_code": exc.status_code,
            "detail": sanitize_provider_error(exc.detail),
        }
        self._rate_limits[provider] = state
        operational_log(
            logger, logging.WARNING, "llm.rate_limit.waiting",
            run_id=self.run_id, provider=provider, model=model,
            role=req.role, purpose=req.purpose, agent_id=req.agent_id,
            tick=req.tick, attempts=attempt, cooldown_s=state["cooldown_s"],
            next_retry_at=state["next_retry_at"])
        return state

    def _clear_rate_limit(self, provider: str, model: str, req: LLMRequest) -> None:
        state = self._rate_limits.pop(provider, None)
        if state:
            operational_log(
                logger, logging.INFO, "llm.rate_limit.recovered",
                run_id=self.run_id, provider=provider, model=model,
                role=req.role, purpose=req.purpose, agent_id=req.agent_id,
                tick=req.tick, attempts=state["attempts"])

    def _sampling_temperature(self, stage: str, default: float) -> float:
        sampling = self.config.get("llm", {}).get("research_sampling")
        return float(sampling[stage]) if sampling is not None else default

    async def _dispatch_completion(self, provider: str, adapter: Adapter, model: str,
                                   messages: list[dict], **kwargs: Any) -> AdapterResult:
        """Guard every physical completion, including preflight and repairs."""
        if provider not in ("scripted", "mock"):
            route_error = openrouter_route_error(self.provider_configs.get(provider, {}), model)
            if route_error:
                raise ProviderConfigurationError([route_error])
        guard = self._completion_guard
        if (guard is None and self.decision_policy and not self.replay
                and (kwargs.get("context") or {}).get("_evaluation") is not None
                and provider not in {"scripted", "mock"}):
            if self._typed_completion_guard is None:
                from .decision_budget import open_run_budget
                self._typed_completion_guard = open_run_budget(self.store, self.config, self.pricing)
            guard = self._typed_completion_guard
        if guard is None:
            return await adapter.complete(model, messages, **kwargs)
        # Detect accidental in-process routing/config edits before transport.
        guard.validate_config(self.config)
        if provider in {"scripted", "mock"}:
            return await adapter.complete(model, messages, **kwargs)
        return await guard.complete(provider, adapter, model, messages, **kwargs)

    async def preflight(self, *, live: bool = False, strict_contract: bool = False) -> dict:
        """Return config readiness and optionally authenticate/list routed models."""
        report = validate_llm_config(
            self.config, require_secrets=not self.replay, raise_on_error=False)
        if not live or not report["ready"] or (self.replay and self.decision_policy is not None):
            operational_log(logger, logging.INFO if report["ready"] else logging.WARNING,
                            "llm.preflight.completed", run_id=self.run_id,
                            live_requested=live, ready=report["ready"],
                            live_checked=False, errors=report.get("errors", []))
            return {**report, "live_checked": False}

        checks = []
        for target in self._all_configured_targets():
            provider = target.provider
            model = target.model
            adapter = self.adapters[provider]
            try:
                if getattr(adapter, "name", None) in {"openrouter_decisions", "typesafe_decisions"}:
                    route = next(key for key in ("primary", "escalation")
                                 if (self.decision_policy.get(key) or {}).get("provider") == provider
                                 and (self.decision_policy.get(key) or {}).get("model") == model)
                    smoke = await self.evaluate(LLMRequest(
                        role="preflight", purpose="preflight", tick=self.store.tick,
                        max_tokens=256), {
                            "state": {"expected": "pass"}, "questions": {"check": {
                                "type": "choice", "instructions": "Select the value of expected.",
                                "criteria": {"pass": "expected is pass", "fail": "expected is fail"}}}},
                        route=route)
                    valid = smoke.parsed["answers"]["check"]["choice"] == "pass"
                    checks.append({"provider": provider, "model": model, "ok": valid,
                                   "contract_ok": valid, "live": True, "capability": "decisions",
                                   "resolved_model": smoke.parsed["model"],
                                   "smoke_in_tokens": smoke.in_tokens, "smoke_out_tokens": smoke.out_tokens,
                                   "smoke_cost_usd": smoke.cost_usd})
                    continue
                health = sanitize_provider_raw(
                    safe_fields(await adapter.healthcheck(model)))
                if health.get("model_available") is False:
                    result = {
                        **health,
                        "provider": provider, "model": model,
                        "ok": False,
                        "contract_ok": False,
                        "reason": "model_not_in_catalog",
                    }
                    checks.append(result)
                    operational_log(
                        logger, logging.ERROR, "llm.preflight.model_unavailable",
                        run_id=self.run_id, provider=provider, model=model,
                        models_returned=health.get("models_returned", 0),
                        suggested_models=health.get("suggested_models", []),
                    )
                    continue
                provider_config = (
                    self.config.get("llm", {})
                    .get("providers", {})
                    .get(provider, {})
                )
                preflight_max_tokens = max(
                    256,
                    int(provider_config.get("preflight_max_tokens", 256)),
                )
                smoke_result = await asyncio.wait_for(
                    self._dispatch_completion(
                        provider, adapter, model,
                        [{"role": "system", "content": (
                            "Return only valid JSON with keys ok and provider.")},
                         {"role": "user", "content": (
                            "Return {\"ok\":true,\"provider\":\"live\"} now.")}],
                        purpose="preflight", context={"preflight": True},
                        max_tokens=preflight_max_tokens, temperature=self._sampling_temperature("preflight", 0.0),
                        cache_key=f"{self.run_id}:preflight:{provider}"),
                    timeout=target.timeout_s,
                )
                smoke_text = _sanitize_json_text(
                    smoke_result.text, preserve_root_reasoning=True)
                smoke_json, smoke_ok = self._parse(smoke_text)
                contract_ok = bool(smoke_ok and isinstance(smoke_json, dict))
                if strict_contract:
                    contract_ok = bool(contract_ok and smoke_json.get("ok") is True
                                       and smoke_json.get("provider") == "live")
                result = {
                    **health, "provider": provider, "model": model,
                    "ok": bool(health.get("ok", False) and contract_ok),
                    "contract_ok": contract_ok,
                    "smoke_max_tokens": preflight_max_tokens,
                    "smoke_in_tokens": int(smoke_result.in_tokens),
                    "smoke_out_tokens": int(smoke_result.out_tokens),
                }
                checks.append(result)
                operational_log(logger, logging.INFO, "llm.preflight.provider_completed",
                                run_id=self.run_id, provider=provider, model=model,
                                ok=result.get("ok", False))
            except BudgetExceeded:
                raise
            except Exception as exc:
                provider_error = sanitize_provider_error(exc)
                checks.append({"provider": provider, "model": model, "ok": False,
                               "live": True, "error": provider_error})
                operational_log(logger, logging.ERROR, "llm.preflight.provider_failed",
                                run_id=self.run_id, provider=provider, model=model,
                                error_type=type(exc).__name__, error=provider_error)
        live_ready = all(c["ok"] for c in checks)
        operational_log(logger, logging.INFO if live_ready else logging.ERROR,
                        "llm.preflight.completed", run_id=self.run_id,
                        live_requested=True, ready=report["ready"],
                        live_checked=True, live_ready=live_ready,
                        providers_checked=len(checks))
        return {**report, "live_checked": True,
                "live_ready": live_ready, "checks": checks}

    async def evaluate(self, req: LLMRequest, evaluation: dict, *, route: str = "primary") -> LLMResponse:
        """Typed capability with strict replay and the ordinary accounted dispatch."""
        payload = validate_evaluation(evaluation, legacy_score_rubric=self.replay)
        typed = replace(req, evaluation=payload, evaluation_route=route,
                        context={**req.context, "_evaluation": payload})
        target = self.route_plan(typed).targets[0]
        adapter = self.adapters[target.provider]

        def validate(value):
            expected = getattr(adapter, "expected_models", ())
            error = response_error(value, payload, expected_models=expected,
                                   expected_provider=getattr(adapter, "expected_provider", None))
            if error:
                return error
            # Bind the upstream revision across restarts, not just one process.
            # Read request_json through Store so compressed BLOB payloads decode
            # transparently instead of failing SQL json_extract.
            if target.provider not in {"scripted", "mock"}:
                for row in self.store.query(
                        "SELECT request_json, response_json FROM llm_calls "
                        "WHERE provider=? AND model=? ORDER BY id",
                        (target.provider, target.model)):
                    request_doc = load_json(row["request_json"], None)
                    if not (isinstance(request_doc, dict)
                            and request_doc.get("contract") == DECISIONS_CONTRACT):
                        continue
                    recorded = json.loads(row["response_json"] or "{}")
                    previous, valid = self._parse(recorded.get("text", ""))
                    if valid and previous.get("model") != value["model"]:
                        return "resolved evaluation model changed during the run"
                    break
            return None

        typed_reservation: Optional[BudgetReservation] = None
        already_recorded = self.store.query_one("SELECT id FROM llm_calls WHERE cache_key=? LIMIT 1",
            (self._cache_key(typed, target.provider, target.model),))
        if not self.replay and already_recorded is None:
            reservation = self._estimate_cost(typed, self.pricing.get(target.model, {}))
            reservation *= max(1, self.provider_retries + 1)
            if reservation > 0.0 or req.purpose in ADVISORY_SELECTION_PURPOSES:
                typed_reservation = self.governor.reserve_cost(reservation, req.purpose)
        try:
            return await self.complete(
                typed, parsed_validator=validate, _budget_reservation=typed_reservation
            )
        finally:
            self.governor.release_reservation(typed_reservation)
