"""Agent runtime — the perceive → decide → execute loop (PRD R2, TECH-SPEC §3).

Decisions for a tick are computed concurrently (LLM calls parallelise), then the
executor applies them in deterministic agent-id order so replay is exact. This
module also captures engine events as agent observations, and runs nightly memory
compression + belief extraction.
"""
from __future__ import annotations

import asyncio
import logging
from typing import Any, Optional

from engine.actions import ActionExecutor
from engine.core import Economy
from engine.inventory_audit import InventoryAudit
from engine.semantics import AGENT_HARNESS_SEMANTICS_VERSION
from causal import CausalLinkService
from llm.gateway import (
    BudgetExceeded, Gateway, GatewayInterrupted, LLMRequest, ProviderUnavailable,
)
from llm.readiness import ProviderConfigurationError
from .memory import Memory
from .personas.library import (
    PERSONA_SCHEMA_HINT,
    configured_outlet_ids,
    persona_request,
    scripted_persona_enrichment,
    validate_persona_enrichment,
)
from .prompts import ContextBuilder
from .policies import (
    register_scripted_policies,
)
from .scheduler import Scheduler
from .participant import ParticipantService
from .external import ExternalAgentService
from .typed_policy import TypedDecisionPolicy
from observability import get_logger, log_event as operational_log


logger = get_logger("agents")


from .runtime_execution import _RuntimeExecutionMixin
from .runtime_helpers import (
    PreparedDecision,
    RecoveryHiringState,
    _bounded,
    _decision_numeric_sources,
    _decision_output_budget,
    _gather_fail_fast,
    _maximum_candidate_job_matching,
    _normalize_model_action,
)
from .runtime_memory import _RuntimeMemoryMixin
from .runtime_recovery import _RuntimeRecoveryMixin


__all__ = [
    "AgentRuntime",
    "PreparedDecision",
    "RecoveryHiringState",
    "_bounded",
    "_decision_numeric_sources",
    "_decision_output_budget",
    "_gather_fail_fast",
    "_maximum_candidate_job_matching",
    "_normalize_model_action",
    "logger",
]


class AgentRuntime(
    _RuntimeRecoveryMixin,
    _RuntimeExecutionMixin,
    _RuntimeMemoryMixin,
):
    def __init__(
        self,
        economy: Economy,
        gateway: Gateway,
        config: dict,
        *,
        commons_factory=None,
        writer_executor=None,
    ):
        self.e = economy
        self.store = economy.store
        self.gw = gateway
        self.config = config
        self._writer_executor = writer_executor
        self.inventory_audit = InventoryAudit.from_config(self.store, config)
        self.e.firms.inventory_audit = self.inventory_audit
        self.mem = Memory(self.store, config, world_state=getattr(economy, "world_state", None))
        self.ctx = ContextBuilder(economy, self.mem, config)
        self.participant = ParticipantService(self.store, self.ctx, config)
        self.external = ExternalAgentService(
            economy, self.participant, config, commons_factory=commons_factory
        )
        gateway_width = max(1, int(getattr(gateway, "max_in_flight", 8)))
        llm_config = config.get("llm", {})
        self.decision_preparation_width = max(1, int(
            llm_config.get("decision_preparation_concurrency", gateway_width)))
        pipeline_buffer = max(0, int(
            llm_config.get(
                "decision_pipeline_buffer",
                self.decision_preparation_width,
            )
        ))
        self.decision_pipeline_width = gateway_width + pipeline_buffer
        self._decision_pipeline_active = 0
        self._decision_pipeline_peak = 0
        self._decision_preparing = 0
        self._decision_preparing_peak = 0
        self._recovery_hire_tick: int | None = None
        self._recovery_completed_hires: dict[int, int] = {}
        self._recovery_approved_hires: dict[
            tuple[int, int, str, str, int], int
        ] = {}
        self.executor = ActionExecutor(
            economy,
            pre_action_hook=self._pre_recovery_employment_action,
            post_action_hook=self._post_recovery_employment_action,
        )
        self.causal = CausalLinkService(self.store)
        self.scheduler = Scheduler(self.store, config)
        register_scripted_policies(self.gw.scripted)
        self.gw.scripted.register("persona", scripted_persona_enrichment)
        self.typed_policy = TypedDecisionPolicy(gateway, config)

    async def enrich_pending_arrivals(self, tick: int) -> None:
        """Run each semantics-7 arrival's one governed persona enrichment call.

        Completion is marked by a logical public event, while the gateway owns
        private call provenance and durable same-run reuse.  If a process stops
        after the call is recorded but before the marker is written, retrying
        this phase reuses the stored response and applies the update once.
        """
        arrivals = self.store.query(
            "SELECT a.* FROM agents a WHERE a.arrived_tick=? AND a.kind='citizen' "
            "AND NOT EXISTS ("
            "  SELECT 1 FROM events e WHERE e.subject_type='agent' "
            "  AND e.subject_id=a.id AND e.kind IN "
            "  ('persona_enriched','persona_enrichment_fallback')"
            ") ORDER BY a.id",
            (tick,),
        )
        if not arrivals:
            return

        outlet_ids = configured_outlet_ids(
            self.config.get("outlets", [{"id": 1}, {"id": 2}]))
        for agent in arrivals:
            agent_id = int(agent["id"])
            if int(self.config.get("engine_semantics_version", 1)) >= 15:
                origin = self.store.scalar("SELECT origin FROM person_lifecycle WHERE agent_id=?", (agent_id,))
                if origin != "arrival" or int(agent["age"]) < 18:
                    continue
            system, user, context = persona_request(agent, outlet_ids)
            request = LLMRequest(
                role="persona",
                purpose="persona",
                system=system,
                user=user,
                context=context,
                agent_id=agent_id,
                tick=tick,
                max_tokens=int(self.config.get("llm", {}).get(
                    "persona_max_tokens", 350)),
                temperature=0.4,
            )
            # Budget/provider/replay failures deliberately propagate to World,
            # which pauses the partial tick instead of silently skipping a call.
            response = await self.gw.complete(
                request, schema_hint=PERSONA_SCHEMA_HINT)
            enrichment, error = validate_persona_enrichment(
                response.parsed, outlet_ids)
            if not response.ok or enrichment is None:
                reason = "gateway_contract_invalid" if not response.ok else str(error)
                with self.store.savepoint(
                        f"persona_fallback_{tick}_{agent_id}"):
                    self.store.log_event(
                        tick,
                        "persona_enrichment_fallback",
                        {"agent_id": agent_id, "reason": reason,
                         "source": "deterministic_base_persona"},
                        phase="MORNING",
                        subject_type="agent",
                        subject_id=agent_id,
                        importance=1.0,
                    )
                continue

            # The state update and its completion marker must commit together.
            # The preceding gateway row is already durable, so a process stop
            # before this savepoint releases retries against the unchanged base
            # prompt and reuses that one logical call.
            from engine.arrivals import apply_persona_enrichment
            apply_persona_enrichment(
                self.store,
                tick=tick,
                agent_id=agent_id,
                enrichment=enrichment,
            )

    async def _run_sync_writer(self, fn, *args, **kwargs):
        executor = getattr(self, "_writer_executor", None)
        if executor is None:
            res = fn(*args, **kwargs)
            await asyncio.sleep(0)
            return res
        loop = asyncio.get_running_loop()
        fut = (
            loop.run_in_executor(executor, lambda: fn(*args, **kwargs))
            if kwargs
            else loop.run_in_executor(executor, fn, *args)
        )
        try:
            return await asyncio.shield(fut)
        except asyncio.CancelledError:
            # Wait for the worker thread to finish before returning to the event
            # loop so cleanup on the main thread never races with an active
            # SQLite / WorldState / Memory writer call.
            while not fut.done():
                try:
                    await asyncio.shield(fut)
                except asyncio.CancelledError:
                    pass
                except BaseException:
                    break
            raise

    # ── MORNING: decide (concurrent) ─────────────────────────────────────────
    async def decide_all(self, tick: int) -> list[dict]:
        gov = self.gw.governor
        cadence = max(1, gov.cadence_multiplier())
        citizens_enabled = gov.citizens_enabled()

        def _prepare_cohort_sync():
            scheduled = self.scheduler.scheduled_agents(
                tick, cadence_multiplier=cadence, citizens_enabled=citizens_enabled)
            if self.e.ballots.active(tick) and citizens_enabled:
                by_id = {int(a["id"]): a for a in scheduled}
                for aid in self.e.ballots.pending_actors(tick):
                    # Ballot wakes cannot undo governor throttling. Stable phases
                    # preserve replay and leave undispatched voters as nonvotes.
                    if aid not in by_id and aid % cadence == tick % cadence:
                        by_id[aid] = self.store.query_one("SELECT * FROM agents WHERE id=?", (aid,))
                scheduled = [by_id[aid] for aid in sorted(by_id)]
            self.ctx.prepare_decision_cohort(scheduled, tick)
            if self.inventory_audit is not None:
                self.inventory_audit.record_cohort(tick, scheduled)
            part_decision = self.participant.decision_for_tick(tick)
            ext_ids, ext_decisions = self.external.decisions_for_tick(tick)
            return scheduled, part_decision, ext_ids, ext_decisions

        agents, participant_decision, external_agent_ids, external_decisions = (
            await self._run_sync_writer(_prepare_cohort_sync)
        )
        participant_agent_id = (
            int(participant_decision["agent_id"]) if participant_decision is not None else None)
        if participant_agent_id is not None:
            agents = [a for a in agents if int(a["id"]) != participant_agent_id]
        if external_agent_ids:
            agents = [a for a in agents if int(a["id"]) not in external_agent_ids]
        # Context construction is synchronous and SQL-heavy, while provider
        # completion is remote I/O.  Keep the preparation batch small enough
        # for the serving loop to poll, but allow one bounded prepared batch to
        # wait behind the gateway so a provider slot can refill immediately.
        preparation_gate = asyncio.Semaphore(self.decision_preparation_width)
        dispatch_gate = asyncio.Semaphore(max(
            1, int(getattr(self.gw, "max_in_flight", 8))))
        pipeline_gate = asyncio.Semaphore(self.decision_pipeline_width)
        with self.mem.batch_access_updates():
            semantics = int(self.config.get("engine_semantics_version", 1))
            lod_cfg = self.config.get("lod_minds") or {}
            can_lod_minds = (
                semantics >= 29
                and bool(lod_cfg.get("enabled", False))
                and getattr(self._decide_one, "__func__", None) is AgentRuntime._decide_one
            )
            can_fast_periphery = (
                semantics == 7
                and getattr(self._decide_one, "__func__", None) is AgentRuntime._decide_one
            )
            if can_lod_minds:
                indexed_results: list[Any] = [None] * len(agents)
                habit_entries: list[tuple[int, Any]] = []
                strategic_entries: list[tuple[int, Any, str]] = []
                review_interval = max(1, int(lod_cfg.get("review_interval_ticks", 14)))

                def _partition_lod():
                    habits = []
                    strategics = []
                    wake_state = self.scheduler._wake_state(tick)
                    event_triggered_ids = wake_state["event_triggered"]
                    unpriced_holder_ids = wake_state["unpriced_holders"]
                    city_enabled = bool(getattr(self.e, "city", None) and self.e.city.enabled)
                    for idx, ag in enumerate(agents):
                        is_plain_citizen = (
                            str(ag["kind"] or "") == "citizen"
                            and str(ag["role"] or "") in ("", "citizen")
                        )
                        if not is_plain_citizen:
                            strategics.append((idx, ag, "institutional_role"))
                            continue
                        if city_enabled and self.e.city.required_appointment_action(int(ag["id"]), tick) is not None:
                            strategics.append((idx, ag, "required_civic_appointment"))
                            continue
                        salient, reason = self.e.life_plans.is_salient_wake(
                            ag,
                            tick,
                            event_triggered_ids=event_triggered_ids,
                            unpriced_holder_ids=unpriced_holder_ids,
                        )
                        if salient:
                            strategics.append((idx, ag, reason))
                        else:
                            habits.append((idx, ag))
                    return habits, strategics

                habit_entries, strategic_entries = await self._run_sync_writer(_partition_lod)

                def _run_habit_chunk(chunk):
                    chunk_out = []
                    for idx, ag in chunk:
                        try:
                            aid = int(ag["id"])
                            habit_actions = self.e.life_plans.compile_habit_actions(
                                aid, tick, max_actions=2
                            )
                            res = {
                                "agent_id": aid,
                                "purpose": "life_plan_habit",
                                "envelope": {"actions": habit_actions, "belief_updates": []},
                                "reasoning": "Routine daily habit compiled from active LifePlan (LOD fast-path).",
                                "llm_call_id": None,
                                "communication_sources": [],
                                "communication_read_context_key": None,
                                "attention_context_key": None,
                                "attention_source_event_ids": [],
                            }
                        except Exception as exc:
                            res = exc
                        chunk_out.append((idx, res))
                    return chunk_out

                for start in range(0, len(habit_entries), 64):
                    chunk = habit_entries[start:start + 64]
                    chunk_results = await self._run_sync_writer(_run_habit_chunk, chunk)
                    for idx, res in chunk_results:
                        indexed_results[idx] = res

                if strategic_entries:
                    strat_tasks = [
                        self._decide_pipelined_guarded(
                            tick,
                            agent,
                            preparation_gate=preparation_gate,
                            dispatch_gate=dispatch_gate,
                            pipeline_gate=pipeline_gate,
                        )
                        for _, agent, _ in strategic_entries
                    ]
                    strat_results = await _gather_fail_fast(strat_tasks)
                    to_refresh = []
                    for (idx, ag, reason), res in zip(strategic_entries, strat_results):
                        indexed_results[idx] = res
                        if (
                            reason in {"initial_life_plan", "periodic_strategic_review"}
                            and isinstance(res, dict)
                            and str(ag["kind"] or "") == "citizen"
                        ):
                            emitted = [
                                a.get("type")
                                for a in ((res.get("envelope") or {}).get("actions") or [])
                                if isinstance(a, dict)
                            ]
                            if "set_life_plan" not in emitted:
                                to_refresh.append(ag)
                    if to_refresh:
                        def _refresh_plans():
                            for ag in to_refresh:
                                self.e.life_plans.ensure_baseline_reviewed(
                                    tick, ag, review_interval_ticks=review_interval
                                )
                        await self._run_sync_writer(_refresh_plans)
                results = indexed_results
            elif can_fast_periphery:
                indexed_results: list[Any] = [None] * len(agents)
                core_entries = []
                periphery_entries = []
                for idx, agent in enumerate(agents):
                    if agent["population_tier"] != "core":
                        periphery_entries.append((idx, agent))
                    else:
                        core_entries.append((idx, agent))

                def _run_periphery_chunk(chunk):
                    chunk_out = []
                    for idx, ag in chunk:
                        try:
                            prepared = self._prepare_decision(tick, ag)
                            env = prepared.scripted_envelope
                            res = {
                                "agent_id": prepared.agent_id,
                                "purpose": prepared.purpose,
                                "envelope": env,
                                "reasoning": env.get("reasoning", ""),
                                "llm_call_id": None,
                                "communication_sources": prepared.context.get("communication_sources", []),
                                "communication_read_context_key": prepared.context.get(
                                    "communication_read_context_key"),
                                "attention_context_key": prepared.attention_context_key or None,
                                "attention_source_event_ids": prepared.attention_source_event_ids,
                            }
                        except Exception as exc:
                            res = exc
                        chunk_out.append((idx, res))
                    return chunk_out

                for start in range(0, len(periphery_entries), 64):
                    chunk = periphery_entries[start:start + 64]
                    chunk_results = await self._run_sync_writer(_run_periphery_chunk, chunk)
                    for idx, res in chunk_results:
                        indexed_results[idx] = res

                if core_entries:
                    core_tasks = [
                        self._decide_pipelined_guarded(
                            tick,
                            agent,
                            preparation_gate=preparation_gate,
                            dispatch_gate=dispatch_gate,
                            pipeline_gate=pipeline_gate,
                        )
                        for _, agent in core_entries
                    ]
                    core_results = await _gather_fail_fast(core_tasks)
                    for (idx, _), res in zip(core_entries, core_results):
                        indexed_results[idx] = res
                results = indexed_results
            else:
                tasks = [
                    self._decide_pipelined_guarded(
                        tick,
                        agent,
                        preparation_gate=preparation_gate,
                        dispatch_gate=dispatch_gate,
                        pipeline_gate=pipeline_gate,
                    )
                    for agent in agents
                ]
                results = await _gather_fail_fast(tasks)
        decisions = []
        errors = 0
        for a, res in zip(agents, results):
            if isinstance(
                res,
                (BudgetExceeded, GatewayInterrupted, ProviderUnavailable, ProviderConfigurationError),
            ):
                raise res
            if isinstance(res, Exception):
                errors += 1
                self.store.log_event(tick, "decision_error", {
                    "agent_id": int(a["id"]), "error": str(res)}, phase="MORNING", importance=0.5)
                operational_log(logger, logging.WARNING, "agent.decision.failed",
                                run_id=self.gw.run_id, tick=tick, agent_id=int(a["id"]),
                                role=a["role"] or "citizen",
                                error_type=type(res).__name__, error=str(res))
                continue
            if res is not None:
                # Parallel provider completion must not reorder the event spine.
                # Prepared context effects precede service receipts in actor order.
                from .selection_services import SelectionService
                for receipt in res.pop("selection_receipts", []):
                    SelectionService(self.gw, self.config).record_receipt(receipt)
                decisions.append(res)
        if participant_decision is not None:
            self._attach_civic_decision_context(tick, participant_decision)
            decisions.append(participant_decision)
        for decision in external_decisions:
            self._attach_civic_decision_context(tick, decision)
        decisions.extend(external_decisions)
        # An LLM outage pauses the sim rather than skipping agents silently (§8).
        if agents and errors > len(agents) // 2:
            operational_log(logger, logging.ERROR, "agent.decision.outage_suspected",
                            run_id=self.gw.run_id, tick=tick, errors=errors,
                            scheduled_agents=len(agents))
            raise RuntimeError(
                f"LLM outage suspected: {errors}/{len(agents)} decisions failed at tick {tick}")
        recovery_excluded_ids = (
            set(external_agent_ids)
            if int(self.config.get("engine_semantics_version", 1)) >= AGENT_HARNESS_SEMANTICS_VERSION
            else set()
        )
        self._replace_operational_workforce_actions(
            tick,
            decisions,
            participant_agent_id=participant_agent_id,
            excluded_agent_ids=recovery_excluded_ids,
        )
        decisions.extend(self._workforce_recovery_decisions(
            tick,
            decisions,
            participant_agent_id=participant_agent_id,
            excluded_agent_ids=recovery_excluded_ids,
        ))
        decisions.extend(self._workforce_recovery_candidate_decisions(
            tick,
            decisions,
            participant_agent_id=participant_agent_id,
            excluded_agent_ids=recovery_excluded_ids,
        ))
        self._coordinate_workforce_recovery_candidate_acceptances(
            tick,
            decisions,
            participant_agent_id=participant_agent_id,
            excluded_agent_ids=recovery_excluded_ids,
        )
        # deterministic execution order
        decisions.sort(key=lambda d: d["agent_id"])
        return decisions

    async def _decide_guarded(self, tick: int, agent):
        try:
            return await self._decide_one(tick, agent)
        except (BudgetExceeded, GatewayInterrupted, ProviderUnavailable,
                ProviderConfigurationError):
            # A route/configuration failure is not one citizen's bad luck; it
            # must pause the run visibly like any other provider failure.
            raise
        except Exception as exc:
            return exc

    async def _decide_pipelined_guarded(
        self,
        tick: int,
        agent,
        *,
        preparation_gate: asyncio.Semaphore,
        dispatch_gate: asyncio.Semaphore,
        pipeline_gate: asyncio.Semaphore,
    ):
        """Prepare ahead of dispatch without creating an unbounded cohort."""
        try:
            async with pipeline_gate:
                self._decision_pipeline_active += 1
                self._decision_pipeline_peak = max(
                    self._decision_pipeline_peak,
                    self._decision_pipeline_active,
                )
                try:
                    # Preserve the long-standing _decide_one override seam used
                    # by replay fault injection and specialized runtimes.  Only
                    # the built-in implementation is safe to split in two.
                    if (
                        getattr(self._decide_one, "__func__", None)
                        is not AgentRuntime._decide_one
                    ):
                        async with dispatch_gate:
                            await asyncio.sleep(0)
                            return await self._decide_one(tick, agent)
                    async with preparation_gate:
                        # This unconditional yield is the serving-loop boundary
                        # retained from _bounded: only one configured batch may
                        # perform synchronous SQL before I/O is polled again.
                        await asyncio.sleep(0)
                        self._decision_preparing += 1
                        self._decision_preparing_peak = max(
                            self._decision_preparing_peak,
                            self._decision_preparing,
                        )
                        try:
                            prepared = self._prepare_decision(tick, agent)
                        finally:
                            self._decision_preparing -= 1
                    # FIFO semaphore admission preserves the old cohort order.
                    # Gateway gates remain authoritative for provider capacity.
                    async with dispatch_gate:
                        return await self._complete_prepared_decision(prepared)
                finally:
                    self._decision_pipeline_active -= 1
        except (BudgetExceeded, GatewayInterrupted, ProviderUnavailable,
                ProviderConfigurationError):
            # A route/configuration failure is not one citizen's bad luck; it
            # must pause the run visibly like any other provider failure.
            raise
        except Exception as exc:
            return exc

    def decision_pipeline_status(self) -> dict[str, int]:
        """Return content-free scheduling telemetry for the operator view."""
        return {
            "preparation_width": self.decision_preparation_width,
            "pipeline_width": self.decision_pipeline_width,
            "active": self._decision_pipeline_active,
            "peak_active": self._decision_pipeline_peak,
            "preparing": self._decision_preparing,
            "peak_preparing": self._decision_preparing_peak,
        }

    async def _decide_one(self, tick: int, a) -> Optional[dict]:
        prepared = self._prepare_decision(tick, a)
        return await self._complete_prepared_decision(prepared)
