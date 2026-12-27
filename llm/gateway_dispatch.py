"""Live route-plan execution, per-target attempts, and adapter dispatch."""
from __future__ import annotations

import asyncio
import logging
import sqlite3
import time
from typing import Any, Optional

from .adapters import Adapter, AdapterHTTPError, AdapterTimeoutError
from .budget import (
    BudgetExceeded,
)
from .readiness import ProviderConfigurationError
from .router import (
    LLMRequest,
    RoutePlan,
    RouteTarget,
    sanitize_provider_error,
)
from .transport import (
    GatewayInterrupted,
    _RouteAttemptFailed,
    _RoutePlanExhausted,
    _transient_provider_error,
)
from observability import get_logger, log_event as operational_log



logger = get_logger("llm")


class _GatewayDispatchMixin:
    _MAX_LAST_TARGET_COOLDOWN_WAIT_S = 90.0
    _MAX_LAST_TARGET_RATE_LIMIT_RETRIES = 2

    async def _wait_for_rpm_slot(self, deadline: float | None = None) -> None:
        rpm = getattr(self, "max_requests_per_minute", None)
        if rpm is None or rpm <= 0:
            return
        interval = 60.0 / float(rpm)
        async with self._rpm_lock:
            now = time.monotonic()
            slot = max(now, self._next_rpm_slot)
            if deadline is not None and slot >= deadline:
                raise asyncio.TimeoutError(
                    f"logical call exceeded {self.logical_deadline_s:.0f}s deadline"
                )
            self._next_rpm_slot = slot + interval
            wait_s = slot - now
        if wait_s <= 0:
            return
        try:
            await asyncio.wait_for(self._interrupt_event.wait(), timeout=wait_s)
        except asyncio.TimeoutError:
            return
        raise GatewayInterrupted("operator interrupted request rate pacing")

    async def _call_route_plan(
            self, plan: RoutePlan, req: LLMRequest, messages: list[dict],
            temperature: float, provider_cache_key: str, deadline: float,
            *, targets: tuple[RouteTarget, ...] | None = None):
        attempt_ids: list[int] = []
        last_error: BaseException | None = None
        selected_targets = plan.targets if targets is None else targets
        for target_index, target in enumerate(selected_targets):
            now = time.monotonic()
            if now >= deadline:
                last_error = asyncio.TimeoutError(
                    f"logical call exceeded {self.logical_deadline_s:.0f}s deadline")
                break
            # A congested primary must not consume the fallback's entire
            # logical-call budget while waiting for a provider lane.  Reserve
            # each later target's configured timeout and bound this attempt to
            # the remaining primary window.  Single-target plans retain the
            # existing full-deadline behavior.
            later_targets = selected_targets[target_index + 1:]
            reserved_fallback_s = sum(
                max(0.0, float(later.timeout_s)) for later in later_targets)
            target_deadline = (
                max(now, deadline - reserved_fallback_s)
                if later_targets else deadline)
            state = self._rate_limits.get(target.provider)
            is_final_plan_target = not later_targets and (
                not plan.targets or target == plan.targets[-1]
            )
            if state:
                wait_s = max(0.0, float(state["retry_at_epoch"]) - time.time())
                remaining_s = max(0.0, target_deadline - time.monotonic())
                can_wait_last_target = (
                    is_final_plan_target
                    and wait_s <= self._MAX_LAST_TARGET_COOLDOWN_WAIT_S
                    and wait_s + 5.0 < remaining_s
                )
                if (req.evaluation is not None and wait_s < remaining_s) or can_wait_last_target:
                    await self._wait_for_provider(target.provider)
            if state and float(state["retry_at_epoch"]) > time.time():
                error = RuntimeError(
                    f"provider {target.provider} is in rate-limit cooldown")
                attempt_id = self._insert_attempt(
                    req, plan, target, outcome="rate_limited",
                    queue_wait_ms=0.0, provider_latency_ms=0.0,
                    active_at_start=self.provider_gates[target.provider].active,
                    queued_at_start=self.provider_gates[target.provider].queued,
                    global_active_at_start=self._live_in_flight,
                    global_queued_at_start=self._global_queue_depth(),
                    error=error, rate_limited=True)
                if attempt_id is not None:
                    attempt_ids.append(attempt_id)
                last_error = error
                continue
            retry_count = 0
            rate_limit_retries = 0
            while True:
                try:
                    result, attempt_id = await self._call_live_target(
                        plan, target, req, messages, temperature,
                        provider_cache_key, target_deadline)
                    if attempt_id is not None:
                        attempt_ids.append(attempt_id)
                    return result, len(attempt_ids), target, attempt_ids
                except _RouteAttemptFailed as failure:
                    if failure.attempt_id is not None:
                        attempt_ids.append(failure.attempt_id)
                    last_error = failure.error
                    if isinstance(last_error, GatewayInterrupted):
                        raise last_error from None
                    if (
                        is_final_plan_target
                        and req.evaluation is None
                        and isinstance(last_error, AdapterHTTPError)
                        and last_error.rate_limited
                        and rate_limit_retries < self._MAX_LAST_TARGET_RATE_LIMIT_RETRIES
                    ):
                        wait_s = max(
                            0.0,
                            float(
                                self._rate_limits.get(target.provider, {}).get(
                                    "retry_at_epoch", time.time()
                                )
                            )
                            - time.time(),
                        )
                        remaining_s = max(0.0, target_deadline - time.monotonic())
                        if (
                            wait_s <= self._MAX_LAST_TARGET_COOLDOWN_WAIT_S
                            and wait_s + 5.0 < remaining_s
                        ):
                            rate_limit_retries += 1
                            operational_log(
                                logger, logging.WARNING, "llm.request.retry",
                                run_id=self.run_id, provider=target.provider,
                                model=target.model, role=req.role,
                                purpose=req.purpose, agent_id=req.agent_id,
                                tick=req.tick, attempt=rate_limit_retries,
                                next_attempt=rate_limit_retries + 1,
                                error_type=type(last_error).__name__,
                                error=sanitize_provider_error(last_error))
                            if wait_s > 0:
                                try:
                                    await asyncio.wait_for(
                                        self._interrupt_event.wait(),
                                        timeout=wait_s,
                                    )
                                except asyncio.TimeoutError:
                                    pass
                                else:
                                    raise GatewayInterrupted(
                                        "operator interrupted "
                                        f"{target.provider} rate-limit retry")
                            continue
                    retryable_failure = (
                        isinstance(last_error, asyncio.TimeoutError)
                        or (
                            isinstance(last_error, AdapterHTTPError)
                            and (not last_error.rate_limited or req.evaluation is not None)
                            and (
                                last_error.status_code == 408
                                or (req.evaluation is not None and last_error.rate_limited)
                                or 500 <= last_error.status_code < 600
                            )
                        )
                    )
                    if (
                        retryable_failure
                        and retry_count < self.provider_retries
                        and time.monotonic() < target_deadline
                    ):
                        retry_count += 1
                        operational_log(
                            logger, logging.WARNING, "llm.request.retry",
                            run_id=self.run_id, provider=target.provider,
                            model=target.model, role=req.role,
                            purpose=req.purpose, agent_id=req.agent_id,
                            tick=req.tick, attempt=retry_count,
                            next_attempt=retry_count + 1,
                            error_type=type(last_error).__name__,
                            error=sanitize_provider_error(last_error))
                        retry_delay = min(
                            0.25 * (2 ** (retry_count - 1)), 2.0,
                            max(0.0, target_deadline - time.monotonic()))
                        if req.evaluation is not None and isinstance(last_error, AdapterHTTPError) and last_error.rate_limited:
                            retry_delay = max(retry_delay, float(self._rate_limits.get(target.provider, {}).get(
                                "retry_at_epoch", time.time())) - time.time())
                            if retry_delay >= target_deadline - time.monotonic():
                                break
                        if retry_delay > 0:
                            try:
                                await asyncio.wait_for(
                                    self._interrupt_event.wait(),
                                    timeout=retry_delay,
                                )
                            except asyncio.TimeoutError:
                                pass
                            else:
                                raise GatewayInterrupted(
                                    "operator interrupted "
                                    f"{target.provider} retry")
                        continue
                    operational_log(
                        logger, logging.WARNING, "llm.route.attempt_failed",
                        run_id=self.run_id, provider=target.provider,
                        model=target.model, role=req.role,
                        purpose=req.purpose, agent_id=req.agent_id,
                        tick=req.tick, route_index=target.route_index,
                        fallback_next=(
                            target.route_index == 0
                            and len(selected_targets) > 1),
                        error_type=type(last_error).__name__,
                        error=sanitize_provider_error(last_error))
                    break
        if last_error is None:
            last_error = RuntimeError("route plan contained no live targets")
        raise _RoutePlanExhausted(last_error, attempt_ids)

    async def _call_live_target(
            self, plan: RoutePlan, target: RouteTarget, req: LLMRequest,
            messages: list[dict], temperature: float, provider_cache_key: str,
            deadline: float):
        adapter = self.adapters.get(target.provider)
        if adapter is None:
            raise _RouteAttemptFailed(
                ProviderConfigurationError([
                    f"routed provider '{target.provider}' is unavailable"]), None)
        gate = self.provider_gates[target.provider]
        priority = self._request_priority(req)
        activity_token = self._begin_agent_activity(req, "queued")
        wait_started = time.perf_counter()
        queue_wait_ms = 0.0
        provider_latency_ms = 0.0
        active_at_start = gate.active
        queued_at_start = gate.queued
        global_active_at_start = self._live_in_flight
        global_queued_at_start = self._global_queue_depth()
        gate_acquired = False
        global_acquired = False
        provider_started: float | None = None
        outcome = "provider_error"
        failure: BaseException | None = None
        rate_limited = False
        try:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise asyncio.TimeoutError(
                    f"logical call exceeded {self.logical_deadline_s:.0f}s deadline")
            provider_wait_ms, active_at_start, queued_at_start = await asyncio.wait_for(
                gate.acquire(priority), timeout=remaining)
            gate_acquired = True
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise asyncio.TimeoutError(
                    f"logical call exceeded {self.logical_deadline_s:.0f}s deadline")
            global_queued_at_start = self._global_queue_depth()
            global_wait_ms, global_active_at_start, _global_lane_queued = (
                await asyncio.wait_for(
                    self.global_gate.acquire(priority), timeout=remaining))
            global_acquired = True
            queue_wait_ms = provider_wait_ms + global_wait_ms
            if self._interrupt_event.is_set():
                raise GatewayInterrupted(
                    f"operator interrupted {target.provider} request")
            rpm_wait_started = time.perf_counter()
            await self._wait_for_rpm_slot(deadline)
            queue_wait_ms += (time.perf_counter() - rpm_wait_started) * 1000.0
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise asyncio.TimeoutError(
                    f"logical call exceeded {self.logical_deadline_s:.0f}s deadline")
            timeout_s = min(target.timeout_s, remaining)
            active_task = asyncio.current_task()
            if active_task is not None:
                self._active_adapter_tasks.add(active_task)
            provider_started = time.perf_counter()
            self._set_agent_activity(activity_token, "thinking")
            self._live_in_flight += 1
            self._peak_live_in_flight = max(
                self._peak_live_in_flight, self._live_in_flight)
            try:
                self._live_dispatch_count += 1
                result = await asyncio.wait_for(
                    self._dispatch_completion(
                        target.provider, adapter, target.model, messages, purpose=req.purpose,
                        context=req.context, max_tokens=req.max_tokens,
                        temperature=temperature, cache_key=provider_cache_key),
                    timeout=timeout_s)
                outcome = "success"
            finally:
                provider_latency_ms = (
                    time.perf_counter() - provider_started) * 1000.0
                self._live_in_flight = max(0, self._live_in_flight - 1)
                if active_task is not None:
                    self._active_adapter_tasks.discard(active_task)
            self._clear_rate_limit(target.provider, target.model, req)
            attempt_id = self._insert_attempt(
                req, plan, target, outcome=outcome,
                queue_wait_ms=queue_wait_ms,
                provider_latency_ms=provider_latency_ms,
                active_at_start=active_at_start,
                queued_at_start=queued_at_start,
                global_active_at_start=global_active_at_start,
                global_queued_at_start=global_queued_at_start)
            return result, attempt_id
        except asyncio.CancelledError as exc:
            failure = (
                GatewayInterrupted(f"operator interrupted {target.provider} request")
                if self._interrupt_event.is_set() else exc)
            outcome = "cancelled"
        except asyncio.TimeoutError as exc:
            failure = exc
            outcome = "timeout"
        except AdapterHTTPError as exc:
            failure = exc
            rate_limited = bool(exc.rate_limited)
            if rate_limited:
                self._record_rate_limit(target.provider, target.model, req, exc)
                outcome = "rate_limited"
            else:
                outcome = "provider_error"
        except GatewayInterrupted as exc:
            failure = exc
            outcome = "cancelled"
        except BudgetExceeded:
            raise
        except Exception as exc:
            failure = exc
            outcome = "provider_error"
        finally:
            if provider_started is None and queue_wait_ms <= 0:
                queue_wait_ms = (time.perf_counter() - wait_started) * 1000.0
            release_kwargs: dict[str, Any] = (
                {
                    "latency_ms": max(0.0, provider_latency_ms),
                    "overloaded": outcome in {"rate_limited", "timeout"},
                }
                if provider_started is not None
                else {}
            )
            if global_acquired:
                await self.global_gate.release(**release_kwargs)
            if gate_acquired:
                await gate.release(**release_kwargs)
            self._end_agent_activity(activity_token)
        attempt_id = self._insert_attempt(
            req, plan, target, outcome=outcome,
            queue_wait_ms=max(0.0, queue_wait_ms),
            provider_latency_ms=max(0.0, provider_latency_ms),
            active_at_start=active_at_start,
            queued_at_start=queued_at_start,
            global_active_at_start=global_active_at_start,
            global_queued_at_start=global_queued_at_start,
            error=failure, rate_limited=rate_limited)
        if isinstance(failure, asyncio.CancelledError):
            raise failure
        raise _RouteAttemptFailed(
            failure or RuntimeError("provider attempt failed"), attempt_id)

    def _insert_attempt(
            self, req: LLMRequest, plan: RoutePlan, target: RouteTarget, *,
            outcome: str, queue_wait_ms: float, provider_latency_ms: float,
            active_at_start: int, queued_at_start: int,
            global_active_at_start: int | None = None,
            global_queued_at_start: int | None = None,
            error: BaseException | None = None, rate_limited: bool = False) -> int | None:
        try:
            gate = self.provider_gates.get(target.provider)
            return self.store.insert(
                "llm_attempts",
                request_key=self._cache_key(req, target.provider, target.model),
                llm_call_id=None, tick=max(0, int(req.tick)), phase="LLM",
                agent_id=req.agent_id, role=req.role, purpose=req.purpose,
                assigned_tier=plan.assigned_tier,
                route_reason=plan.reason, route_index=target.route_index,
                provider=target.provider, model=target.model,
                queue_wait_ms=round(max(0.0, queue_wait_ms), 3),
                provider_latency_ms=round(max(0.0, provider_latency_ms), 3),
                active_at_start=max(0, int(active_at_start)),
                queued_at_start=max(0, int(queued_at_start)),
                global_active_at_start=max(0, int(
                    self._live_in_flight
                    if global_active_at_start is None else global_active_at_start)),
                global_queued_at_start=max(0, int(
                    self._global_queue_depth()
                    if global_queued_at_start is None else global_queued_at_start)),
                provider_peak_observed=max(0, int(gate.peak_active if gate else 0)),
                global_peak_observed=max(0, int(self._peak_live_in_flight)),
                outcome=outcome,
                error_type=type(error).__name__ if error is not None else None,
                error_message=(sanitize_provider_error(error)[:500]
                               if error is not None else None),
                rate_limited=1 if rate_limited else 0,
                fallback_used=1 if target.route_index > 0 else 0,
            )
        except (sqlite3.OperationalError, AttributeError):
            # Compatibility for narrow third-party test stores. Real schema-15
            # run stores always persist this operational record.
            return None

    def _link_attempts(self, call_id: int, attempt_ids: list[int]) -> None:
        if not attempt_ids:
            return
        placeholders = ",".join("?" for _ in attempt_ids)
        self.store.execute(
            f"UPDATE llm_attempts SET llm_call_id=? WHERE id IN ({placeholders})",
            (int(call_id), *[int(value) for value in attempt_ids]))

    def _mark_attempt_invalid(self, attempt_id: int | None, message: str) -> None:
        if attempt_id is None:
            return
        self.store.execute(
            "UPDATE llm_attempts SET outcome='invalid_json',error_type='ContractError',"
            "error_message=? WHERE id=?", (str(message)[:500], int(attempt_id)))

    async def _call_adapter(self, provider: str, adapter: Adapter, model: str, req: LLMRequest,
                            messages: list[dict], temperature: float,
                            provider_cache_key: str, *,
                            plan: RoutePlan | None = None,
                            attempt_ids_out: list[int] | None = None):
        last_error: Optional[Exception] = None
        transient_attempt = 0
        total_attempts = 0
        track_runtime = provider not in ("scripted", "mock")
        gate = self.provider_gates.get(provider) if track_runtime else None
        priority = self._request_priority(req) if track_runtime else 1
        effective_target = (
            plan.targets[0]
            if plan is not None and plan.targets
            else RouteTarget(
                provider,
                model,
                float(self.provider_configs.get(provider, {}).get("timeout_s", 90.0)),
                0,
            )
        )
        effective_plan = (
            plan
            if plan is not None
            else RoutePlan(
                assigned_tier="legacy",
                reason="direct_route",
                targets=(effective_target,),
                tiered=False,
            )
        )
        while True:
            await self._wait_for_provider(provider)
            total_attempts += 1
            activity_token = (
                self._begin_agent_activity(req, "queued") if track_runtime else None
            )
            gate_acquired = False
            queue_wait_ms = 0.0
            provider_latency_ms = 0.0
            active_at_start = gate.active if gate is not None else 0
            queued_at_start = gate.queued if gate is not None else 0
            global_active_at_start = self._live_in_flight
            global_queued_at_start = self._global_queue_depth()
            provider_started: float | None = None
            attempt_recorded = False
            attempt_outcome = "provider_error"

            def _record_attempt(
                outcome: str,
                *,
                error: BaseException | None = None,
                rate_limited: bool = False,
            ) -> None:
                nonlocal attempt_recorded, attempt_outcome
                attempt_outcome = outcome
                if not track_runtime or attempt_recorded:
                    return
                attempt_recorded = True
                aid = self._insert_attempt(
                    req,
                    effective_plan,
                    effective_target,
                    outcome=outcome,
                    queue_wait_ms=queue_wait_ms,
                    provider_latency_ms=provider_latency_ms,
                    active_at_start=active_at_start,
                    queued_at_start=queued_at_start,
                    global_active_at_start=global_active_at_start,
                    global_queued_at_start=global_queued_at_start,
                    error=error,
                    rate_limited=rate_limited,
                )
                if aid is not None and attempt_ids_out is not None:
                    attempt_ids_out.append(aid)

            try:
                wait_started = time.perf_counter()
                if gate is not None:
                    provider_wait_ms, active_at_start, queued_at_start = await gate.acquire(priority)
                    gate_acquired = True
                else:
                    provider_wait_ms = 0.0
                sem_wait_started = time.perf_counter()
                async with self.semaphore:
                    sem_wait_ms = (time.perf_counter() - sem_wait_started) * 1000.0
                    queue_wait_ms = provider_wait_ms + sem_wait_ms
                    if self._interrupt_event.is_set():
                        raise GatewayInterrupted(
                            f"operator interrupted {provider} request")
                    if track_runtime:
                        rpm_wait_started = time.perf_counter()
                        await self._wait_for_rpm_slot()
                        queue_wait_ms += (time.perf_counter() - rpm_wait_started) * 1000.0
                    active_task = asyncio.current_task()
                    if active_task is not None:
                        self._active_adapter_tasks.add(active_task)
                    provider_started = time.perf_counter()
                    if track_runtime:
                        self._set_agent_activity(activity_token, "thinking")
                        self._live_in_flight += 1
                        self._peak_live_in_flight = max(
                            self._peak_live_in_flight, self._live_in_flight)
                    try:
                        self._live_dispatch_count += 1
                        result = await self._dispatch_completion(
                            provider, adapter, model, messages, purpose=req.purpose, context=req.context,
                            max_tokens=req.max_tokens, temperature=temperature,
                            cache_key=provider_cache_key)
                    finally:
                        provider_latency_ms = (
                            (time.perf_counter() - provider_started) * 1000.0
                            if provider_started is not None else 0.0
                        )
                        if track_runtime:
                            self._live_in_flight = max(0, self._live_in_flight - 1)
                        if active_task is not None:
                            self._active_adapter_tasks.discard(active_task)
                _record_attempt("success")
                self._clear_rate_limit(provider, model, req)
                return result, total_attempts
            except asyncio.CancelledError as exc:
                if provider_started is not None and provider_latency_ms == 0.0:
                    provider_latency_ms = (time.perf_counter() - provider_started) * 1000.0
                elif queue_wait_ms == 0.0:
                    queue_wait_ms = (time.perf_counter() - wait_started) * 1000.0
                _record_attempt("cancelled", error=exc)
                if self._interrupt_event.is_set():
                    raise GatewayInterrupted(
                        f"operator interrupted {provider} request")
                raise
            except AdapterHTTPError as exc:
                if exc.rate_limited:
                    _record_attempt("rate_limited", error=exc, rate_limited=True)
                    self._record_rate_limit(provider, model, req, exc)
                    continue
                _record_attempt("provider_error", error=exc)
                last_error = exc
                if not (exc.status_code == 408 or 500 <= exc.status_code < 600):
                    # Contract, authentication, and routing rejections do not
                    # heal on retry; re-sending would only bill the same error.
                    break
                transient_attempt += 1
            except (GatewayInterrupted, ProviderConfigurationError, BudgetExceeded) as exc:
                _record_attempt(
                    "cancelled" if isinstance(exc, GatewayInterrupted) else "provider_error",
                    error=exc,
                )
                raise
            except Exception as exc:
                _record_attempt(
                    "timeout" if isinstance(exc, (AdapterTimeoutError, TimeoutError, asyncio.TimeoutError))
                    else "provider_error",
                    error=exc,
                )
                last_error = exc
                if not _transient_provider_error(exc):
                    break
                transient_attempt += 1
            finally:
                if gate_acquired and gate is not None:
                    if provider_started is not None:
                        await gate.release(
                            latency_ms=max(0.0, provider_latency_ms),
                            overloaded=attempt_outcome in {"rate_limited", "timeout"},
                        )
                    else:
                        await gate.release()
                self._end_agent_activity(activity_token)
            if transient_attempt <= self.provider_retries:
                operational_log(logger, logging.WARNING, "llm.request.retry",
                                run_id=self.run_id, provider=provider, model=model,
                                role=req.role, purpose=req.purpose, agent_id=req.agent_id,
                                tick=req.tick, attempt=transient_attempt,
                                next_attempt=transient_attempt + 1,
                                error_type=type(last_error).__name__,
                                error=sanitize_provider_error(last_error))
                await asyncio.sleep(min(0.25 * (2 ** (transient_attempt - 1)), 2.0))
                continue
            break
        if last_error is None:
            raise RuntimeError("provider retry loop ended without a result or error")
        raise last_error
