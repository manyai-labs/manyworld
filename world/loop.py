"""The world loop: ticks and phases in fixed order (TECH-SPEC §3).

Phase order per tick T (determinism requires ordered execution):
  1 NIGHT_CLOSE   interest, loan payments, payroll, production, lifecycle draws,
                  shock evaluation, pre-decision reconciliation check
  2 INBOX_DELIVERY due asynchronous mail resolves (Semantics 8 only)
  3 MORNING       scheduled agents perceive + decide (LLM, concurrent)
  4 EXECUTION     validator + engine apply queued actions (deterministic order)
  5 MARKET        order book matches; session closes
  6 NEWSROOM      outlets write stories from the day's true events
  7 EVENING       conversation pairs
  8 MEMORY        nightly compression, belief extraction
  9 FINALIZE      post-action metrics, Oracle resolution, reconciliation check

A failed reconciliation halts the run with a diagnostic dump (PRD R1). The budget
governor is consulted every tick; at 100% the run pauses cleanly (PRD R7).
"""
from __future__ import annotations

import asyncio
import logging
import random
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import suppress
import functools
from pathlib import Path
from typing import Callable, Optional

import psutil
from llm.completion_guard import CompletionGuard

from engine.core import Economy
from engine.checkpoint_manifest import (
    finalize_sqlite_artifact,
    publish_checkpoint,
    write_checkpoint_manifest,
)
from engine.ledger import (
    ReconciliationError,
)
from engine.semantics import (
    semantics_version,
)
from engine.store import Store
from llm.gateway import Gateway
from agents.runtime import AgentRuntime
from communications.delivery import CommunicationDelivery
from agents.personas.library import (
    sample_persona,
)
from .genesis import Genesis
from .metrics import Metrics
from .newsroom import Newsroom, Conversations
from .commons import CommonsService
from .shocks import Shocks
from .phases import (
    LEGACY_PHASE_SPECS,
    STANDARD_PHASE_SPECS,
    SEMANTICS_8_PHASE_SPECS,
    phase_names_for_semantics,
)
from oracle.analyst import Oracle
from observability import get_logger, log_event as operational_log, scrub_error_text
from engine.storage_policy import StoragePolicy

LEGACY_PHASES = tuple(spec.name for spec in LEGACY_PHASE_SPECS)
PHASES = tuple(spec.name for spec in STANDARD_PHASE_SPECS)
SEMANTICS_8_PHASES = tuple(spec.name for spec in SEMANTICS_8_PHASE_SPECS)
logger = get_logger("world")


from .loop_checkpoints import (
    _WorldCheckpointsMixin,
    _from_state,
    _prng_state,
    _prng_state_from_raw,
    new_run_id,
)
from .loop_phases import _WorldPhasesMixin
from .loop_step import _CancelledAfterWriterCompleted, _WorldStepMixin


__all__ = [
    "LEGACY_PHASES",
    "PHASES",
    "SEMANTICS_8_PHASES",
    "World",
    "_CancelledAfterWriterCompleted",
    "_from_state",
    "_prng_state",
    "_prng_state_from_raw",
    "finalize_sqlite_artifact",
    "logger",
    "new_run_id",
    "sample_persona",
    "write_checkpoint_manifest",
]


class World(
    _WorldStepMixin,
    _WorldPhasesMixin,
    _WorldCheckpointsMixin,
):
    @staticmethod
    def _sample_persona(rng, *, n_outlets: int):
        return sample_persona(rng, n_outlets=n_outlets)

    def __init__(self, store: Store, config: dict, *, replay: bool = False,
                 completion_guard: CompletionGuard | None = None,
                 extra_packs=()):
        self.store = store
        self.config = config
        from engine.checkpoint_formats import checkpoint_format
        self.checkpoint_format = checkpoint_format(config)
        self.storage_policy = StoragePolicy.from_mapping(config.get("storage_policy"))
        self.storage_guard = None  # optional hosted tenant-budget check
        self.engine_semantics_version = semantics_version(config, default=2)
        self.phases = phase_names_for_semantics(self.engine_semantics_version)
        seed = int(config.get("seed", 42))
        self.engine_prng = random.Random(seed)
        self.lifecycle_prng = random.Random(seed ^ 0x5F5E5F)
        self.persona_prng = random.Random(seed ^ 0xA11CE)

        cfg = dict(config)
        cfg["replay"] = replay
        self.economy = Economy(
            store, config, self.engine_prng, self.lifecycle_prng,
            extra_packs=extra_packs,
        )
        ws_cfg = config.get("world_state") or {}
        raw_offload = ws_cfg.get("offload_writer", "auto")
        if isinstance(raw_offload, str):
            offload_mode = raw_offload.strip().lower()
            if offload_mode in ("true", "1", "yes", "always"):
                self._offload_mode = "always"
            elif offload_mode in ("false", "0", "no", "never"):
                self._offload_mode = "never"
            else:
                self._offload_mode = "auto"
        else:
            self._offload_mode = "always" if bool(raw_offload) else "never"
        self._offload_writer = self._offload_mode != "never"
        self._offload_threshold_ms = float(ws_cfg.get("offload_threshold_ms", 80.0))
        self._last_night_close_ms: float = 0.0
        self._writer_executor: Optional[ThreadPoolExecutor] = (
            ThreadPoolExecutor(max_workers=1, thread_name_prefix="manyworld-writer")
            if self._offload_mode == "always"
            else None
        )
        self.population_scenario = None
        self.gateway = Gateway(store, cfg, completion_guard=completion_guard)
        self.gateway._world_state = self.economy.world_state
        self.runtime = AgentRuntime(
            self.economy, self.gateway, config,
            commons_factory=CommonsService,
            writer_executor=self._writer_executor,
        )
        self.commons = CommonsService(self.economy, self.runtime.mem)
        self.communication_delivery = CommunicationDelivery(store, config)
        self.metrics = Metrics(
            self.economy, semantics_version=self.engine_semantics_version)
        self.shocks = Shocks(self.economy, config)
        self.newsroom = Newsroom(self.economy, self.gateway, config, self.shocks)
        self.conversations = Conversations(self.economy, self.gateway, config)
        self.oracle = Oracle(self.economy, self.gateway, config)

        self.status = "created"      # created|running|paused|halted|finished
        self.speed_delay_s = float(config.get("speed_delay_s", 0.0))
        self.checkpoint_every = int(config.get("checkpoint_every", 10))
        self.resource_guard = dict(config.get("resource_guard", {}) or {})
        self._pause_requested = False
        self._stop_requested = False
        self._shared_store_server = False
        self._last_engine_prng_raw = None
        self._last_persona_prng_raw = None
        self._last_lifecycle_prng_raw = None
        self._last_engine_prng_json: Optional[str] = None
        self._last_lifecycle_prng_json: Optional[str] = None
        # Pause and Stop must be able to wake the world out of its inter-tick
        # speed delay instead of waiting for the whole delay to elapse.
        self._wake_event = asyncio.Event()
        # Tick whose pause checkpoint ``_pause_safely`` already wrote, so the
        # run loop's teardown does not copy the database a second time.
        self._pause_checkpoint_tick: Optional[int] = None
        self.last_report_path: Optional[str] = None
        self.last_pause_reason: Optional[dict] = None
        self.on_tick: Optional[Callable[[int, dict], None]] = None  # dashboard hook
        self.on_event: Optional[Callable[[dict], None]] = None

    # ── lifecycle of a run ───────────────────────────────────────────────────
    def initialize(self) -> None:
        """Genesis for a fresh run (no-op if already initialised)."""
        if self.store.scalar("SELECT COUNT(*) FROM agents", default=0):
            self.economy.production_network.validate_existing()
            self.economy.housing.check_invariants()
            if 12 <= self.engine_semantics_version < 20:
                # Preserve legacy replay. New semantics resume the committed
                # city; recalculating it here can apply later ownership to the
                # previous day's work and occupancy.
                self.economy.city.initialize(self.store.tick)
                self.economy.urban.initialize(self.store.tick)
                self.store.commit()
            operational_log(logger, logging.DEBUG, "world.initialize.skipped",
                            run_id=self.gateway.run_id, tick=self.store.tick)
            return
        with self.store.savepoint("world_initialize"):
            # Fresh R21 runs ingest verified supports before genesis. Replays remove
            # the mutable manifest path and restore these rows from the source DB.
            if self.config.get("dataset_manifest"):
                from research.datasets import ingest_manifest
                ingest_manifest(self.store, self.config["dataset_manifest"])
            from research.r21 import R21Calibration
            calibration = R21Calibration(
                self.store, self.config, int(self.config.get("seed", 42)))
            Genesis(
                self.economy, self.config, self.persona_prng,
                calibration=calibration).build()
            if self.config.get("behavioral_fixture", {}).get("enabled"):
                from world.behavioral_fixture import BehavioralFixtureSeeder
                BehavioralFixtureSeeder(self.economy, self.config).seed()
            if self.config.get("spec_closure_fixture", {}).get("enabled"):
                from world.spec_closure_fixture import SpecClosureFixtureSeeder
                SpecClosureFixtureSeeder(self.economy, self.config).seed()
            from engine.personal_names import assign_personal_names
            assign_personal_names(self.store, self.config, 0)
            self.economy.cognition.seed_world(0)
            self.economy.education.initialize()
            self.economy.production_network.initialize()
            self.shocks.load_from_config()
            self.economy.packs.run_phase_hook("on_initialize", self.economy)
            ok, diag = self.economy.ledger.reconcile()
            if not ok:
                raise ReconciliationError(f"genesis does not reconcile: {diag}")
            self.metrics.snapshot(0)
            self.store.set_meta(status="paused", tick=0)
            if self.engine_semantics_version >= 7:
                # Genesis consumes the persona stream. Persist it immediately so a
                # resume before tick 1 cannot reset arrival identities.
                self._save_prng_state()
        self.store.commit()
        operational_log(logger, logging.INFO, "world.initialized",
                        run_id=self.gateway.run_id, seed=self.config.get("seed", 42),
                        agents=self.store.scalar("SELECT COUNT(*) FROM agents", default=0))

    def close(self) -> None:
        """Release the run, writer executor, and any recorded-source handles idempotently."""
        executor = getattr(self, "_writer_executor", None)
        if executor is not None:
            self._writer_executor = None
            executor.shutdown(wait=True)
        telemetry_cfg = (self.config.get("llm") or {}).get("telemetry") or {}
        if (
            bool(telemetry_cfg.get("enabled", False))
            and not getattr(self.store, "read_only", False)
            and str(getattr(self.store, "path", ":memory:")) != ":memory:"
            and hasattr(self.gateway, "telemetry_stats_filename")
        ):
            try:
                from pathlib import Path
                from llm.gateway import write_llm_stats_json
                write_llm_stats_json(
                    self.store.conn,
                    Path(self.store.path).with_suffix(""),
                    self.gateway.telemetry_stats_filename,
                )
            except Exception:
                logger.warning("Failed to write LLM telemetry stats on close", exc_info=True)
        self.gateway.close()
        self.store.close()

    def _invalidate_world_state(self) -> None:
        ws = getattr(self.economy, "world_state", None)
        if ws is not None:
            ws.invalidate()

    def _ensure_writer_executor(self) -> Optional[ThreadPoolExecutor]:
        if self._offload_mode == "never":
            return None
        executor = getattr(self, "_writer_executor", None)
        if executor is None:
            executor = ThreadPoolExecutor(
                max_workers=1, thread_name_prefix="manyworld-writer"
            )
            self._writer_executor = executor
            if hasattr(self, "runtime"):
                self.runtime._writer_executor = executor
        return executor

    async def _run_writer(self, fn, *args, force_offload: bool = False, **kwargs):
        use_executor = self._offload_mode == "always" or (
            self._offload_mode == "auto" and force_offload
        )
        executor = self._ensure_writer_executor() if use_executor else None
        if executor is None:
            res = fn(*args, **kwargs)
            try:
                await asyncio.sleep(0)
            except asyncio.CancelledError:
                raise _CancelledAfterWriterCompleted(res) from None
            return res
        loop = asyncio.get_running_loop()
        fut = (
            loop.run_in_executor(executor, functools.partial(fn, *args, **kwargs))
            if kwargs
            else loop.run_in_executor(executor, fn, *args)
        )
        try:
            return await asyncio.shield(fut)
        except asyncio.CancelledError:
            # Wait for the worker thread to finish before returning to the event
            # loop so the main thread never races on SQLite or WorldState.
            while not fut.done():
                try:
                    await asyncio.shield(fut)
                except asyncio.CancelledError:
                    pass
                except BaseException:
                    break
            if fut.cancelled():
                raise
            exc = fut.exception()
            if exc is not None:
                # Worker failed before committing; propagate its error (e.g.
                # ReconciliationError) rather than masking it with CancelledError.
                raise exc
            # Worker committed its savepoint before cancellation could interrupt it.
            raise _CancelledAfterWriterCompleted(fut.result()) from None

    def _can_batch_inference_phase_writes(self) -> bool:
        if getattr(self, "_shared_store_server", False):
            return False
        ws_cfg = self.config.get("world_state") or {}
        if not bool(ws_cfg.get("batched_commits", True)):
            return False
        if self.gateway.replay:
            return True
        from llm.adapters import MockAdapter, ScriptedAdapter
        adapters = self.gateway.adapters
        if not adapters:
            return False
        # Require EVERY registered adapter (including any unlisted fallback) to
        # be local/in-memory so a live network adapter can never be awaited
        # while a write batch savepoint is open.
        return all(
            isinstance(adapter, (ScriptedAdapter, MockAdapter))
            for adapter in adapters.values()
        )

    async def run(self, max_ticks: Optional[int] = None, *, pause_after_phase: str | None = None) -> None:
        if pause_after_phase is not None and pause_after_phase not in self.phases:
            raise ValueError("unknown pause phase")
        self.status = "running"
        self.store.set_meta(status="running")
        start_tick = self.store.tick
        # ``--ticks 0`` means "run nothing", not "run unbounded".
        end_tick = (start_tick + max_ticks) if max_ticks is not None else None
        operational_log(logger, logging.INFO, "world.run.started",
                        run_id=self.gateway.run_id, start_tick=start_tick,
                        max_ticks=max_ticks, replay=self.gateway.replay)
        resource_task = (
            asyncio.create_task(self._monitor_resources())
            if self.resource_guard.get("enabled") and not self.gateway.replay
            else None
        )
        try:
            while not self._stop_requested:
                if end_tick is not None and self.store.tick >= end_tick:
                    break
                if self._pause_requested:
                    break
                summary = (await self.step(pause_after_phase=pause_after_phase)
                           if pause_after_phase is not None else await self.step())
                if summary.get("paused"):
                    break
                if self.speed_delay_s > 0:
                    await self._sleep_between_ticks(self.speed_delay_s)
        finally:
            if resource_task is not None:
                resource_task.cancel()
                with suppress(asyncio.CancelledError):
                    await resource_task
            new_status = "halted" if self.status == "halted" else "paused"
            if self._stop_requested and new_status != "halted":
                # A Stop that raced a reconciliation halt must not relabel the
                # halted run as finished; the halt is the authoritative state.
                new_status = "finished"
            self.status = new_status
            self.store.set_meta(status=new_status)
            self._save_prng_state()
            self.store.commit()
            if self._stop_requested or self._pause_checkpoint_tick != self.store.tick:
                await self.checkpoint_async(
                    self.store.tick,
                    reason="stop" if self._stop_requested else "pause")
            self._pause_checkpoint_tick = None
            if self._stop_requested:
                meta = self.store.get_meta()
                if meta["active_tick"] is not None:
                    self.last_report_path = None
                    self.last_pause_reason = {
                        "reason": "report_deferred_partial_tick",
                        "active_tick": int(meta["active_tick"]),
                        "phase": str(meta["next_phase"] or meta["phase"] or "unknown"),
                        "detail": "finish the partial tick before generating an end-of-run report",
                    }
                    operational_log(
                        logger, logging.WARNING, "world.report.deferred",
                        run_id=self.gateway.run_id, tick=self.store.tick,
                        active_tick=int(meta["active_tick"]),
                        phase=self.last_pause_reason["phase"])
                else:
                    try:
                        from reports.generate import generate_report_async
                        # The run loop has exited and owns the only active provider
                        # workflow here, so the Stop interrupt can be retired before
                        # the separately bounded report request.
                        self.gateway.clear_interrupt()
                        self.last_report_path = await generate_report_async(
                            self.store, self,
                            out_dir=str(self.config.get("report_dir", "reports/out")))
                        operational_log(logger, logging.INFO, "world.report.generated",
                                        run_id=self.gateway.run_id, tick=self.store.tick,
                                        path=self.last_report_path)
                    except Exception as exc:
                        self.store.log_event(
                            self.store.tick, "report_failed",
                            {"error": scrub_error_text(exc)}, importance=3.0)
                        self.store.commit()
                        operational_log(logger, logging.ERROR, "world.report.failed",
                                        run_id=self.gateway.run_id, tick=self.store.tick,
                                        error_type=type(exc).__name__, error=str(exc))
            self._pause_requested = False
            operational_log(logger, logging.INFO, "world.run.finished",
                            run_id=self.gateway.run_id, start_tick=start_tick,
                            end_tick=self.store.tick, status=new_status,
                            stop_requested=self._stop_requested)

    def _resource_snapshot(self) -> dict:
        memory = psutil.virtual_memory()
        swap = psutil.swap_memory()
        process = psutil.Process()
        return {
            "system_cpu_percent": round(float(psutil.cpu_percent(interval=None)), 1),
            "system_memory_percent": round(float(memory.percent), 1),
            "available_memory_gb": round(float(memory.available) / (1024 ** 3), 2),
            "system_swap_percent": round(float(swap.percent), 1),
            "available_swap_gb": round(float(swap.free) / (1024 ** 3), 2),
            "process_rss_mb": round(float(process.memory_info().rss) / (1024 ** 2), 1),
            "global_in_flight": int(self.gateway._live_in_flight),
            "global_queue_depth": int(self.gateway._global_queue_depth()),
            "provider_in_flight": {
                name: int(gate.active)
                for name, gate in sorted(self.gateway.provider_gates.items())
            },
            "provider_queue_depth": {
                name: int(gate.queued)
                for name, gate in sorted(self.gateway.provider_gates.items())
            },
        }

    def _resource_breaches(self, sample: dict) -> list[str]:
        breaches = []
        if (float(self.resource_guard.get("max_cpu_percent", 0)) > 0
                and sample["system_cpu_percent"]
                >= float(self.resource_guard["max_cpu_percent"])):
            breaches.append("system_cpu")
        if (float(self.resource_guard.get("max_memory_percent", 0)) > 0
                and sample["system_memory_percent"]
                >= float(self.resource_guard["max_memory_percent"])):
            breaches.append("system_memory")
        if (float(self.resource_guard.get("min_available_memory_gb", 0)) > 0
                and sample["available_memory_gb"]
                <= float(self.resource_guard["min_available_memory_gb"])):
            breaches.append("available_memory")
        if (float(self.resource_guard.get("max_swap_percent", 0)) > 0
                and sample["system_swap_percent"]
                >= float(self.resource_guard["max_swap_percent"])):
            breaches.append("system_swap")
        return breaches

    async def _monitor_resources(self) -> None:
        interval_s = max(
            0.1, float(self.resource_guard.get("sample_interval_s", 5.0)))
        required = max(
            1, int(self.resource_guard.get("consecutive_breaches", 3)))
        consecutive = 0
        while self.status == "running" and not self._pause_requested:
            try:
                sample = self._resource_snapshot()
                breaches = self._resource_breaches(sample)
                consecutive = consecutive + 1 if breaches else 0
                operational_log(
                    logger, logging.INFO, "runtime.resource.sample",
                    run_id=self.gateway.run_id, tick=self.store.tick,
                    breaches=breaches, consecutive_breaches=consecutive,
                    **sample)
                if consecutive >= required:
                    self.last_pause_reason = {
                        "reason": "resource_guard",
                        "breaches": breaches,
                        **sample,
                    }
                    operational_log(
                        logger, logging.CRITICAL, "runtime.resource.limit_reached",
                        run_id=self.gateway.run_id, tick=self.store.tick,
                        consecutive_breaches=consecutive, **self.last_pause_reason)
                    self.request_pause()
                    return
            except Exception as exc:
                operational_log(
                    logger, logging.WARNING, "runtime.resource.sample_failed",
                    run_id=self.gateway.run_id, tick=self.store.tick,
                    error_type=type(exc).__name__, error=str(exc))
            await asyncio.sleep(interval_s)

    def request_pause(self) -> None:
        self._pause_requested = True
        self._wake_event.set()
        self.gateway.interrupt_pending()
        operational_log(logger, logging.INFO, "world.pause.requested",
                        run_id=self.gateway.run_id, tick=self.store.tick)

    def request_stop(self) -> None:
        self._stop_requested = True
        self._wake_event.set()
        self.gateway.interrupt_pending()
        operational_log(logger, logging.INFO, "world.stop.requested",
                        run_id=self.gateway.run_id, tick=self.store.tick)

    async def _sleep_between_ticks(self, seconds: float) -> None:
        """Honour the speed setting, but return as soon as Pause or Stop is asked."""
        self._wake_event.clear()
        if self._pause_requested or self._stop_requested:
            return
        try:
            await asyncio.wait_for(self._wake_event.wait(), timeout=seconds)
        except asyncio.TimeoutError:
            pass

    @staticmethod
    def _checkpoint_write(
        source_path: str, dest: Path, *, phase_timings: dict[str, float] | None = None,
    ) -> None:
        """Copy the database page by page — the expensive half of a checkpoint.

        Touches no shared state: its own source and destination connections,
        both opened and closed here. That is what makes it safe to hand to a
        worker thread, which matters because this is a full copy of the run
        database and took 27-78 s of a *serving* event loop when it ran inline.
        Validation can collect nested writer timings in its own dictionary;
        ordinary checkpoints incur no clock reads or persisted observations.
        """
        import sqlite3
        dest = Path(dest).resolve()
        # A fresh destination avoids journaling the previous same-tick snapshot.
        # Keep both old artifacts until backup and manifest validation succeed.
        with tempfile.TemporaryDirectory(prefix=f".{dest.name}.", dir=dest.parent) as directory:
            staged = Path(directory) / dest.name
            started = time.perf_counter() if phase_timings is not None else None
            try:
                src = sqlite3.connect(f"{Path(source_path).resolve().as_uri()}?mode=ro", uri=True)
                try:
                    dst = sqlite3.connect(str(staged))
                    try:
                        with dst:
                            src.backup(dst)
                    finally:
                        dst.close()
                finally:
                    src.close()
            finally:
                if started is not None:
                    phase_timings["write_backup"] = round(time.perf_counter() - started, 6)
            started = time.perf_counter() if phase_timings is not None else None
            try:
                finalize_sqlite_artifact(staged)
            finally:
                if started is not None:
                    phase_timings["write_finalize"] = round(time.perf_counter() - started, 6)
            started = time.perf_counter() if phase_timings is not None else None
            try:
                write_checkpoint_manifest(staged)
                publish_checkpoint(staged, dest)
            finally:
                if started is not None:
                    phase_timings["write_manifest"] = round(time.perf_counter() - started, 6)
