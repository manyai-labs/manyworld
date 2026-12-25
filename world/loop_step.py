"""Single-tick phase execution, writer serialization, and safe pause handling."""
from __future__ import annotations

import asyncio
import json
import logging
import os
import time
from typing import Any, Optional


from engine.ledger import (
    ReconciliationError,
)
from engine.store import load_json
from llm.gateway import BudgetExceeded, GatewayInterrupted, ProviderUnavailable
from .startup_authorizations import capture_startup_authorizations, restore_startup_authorizations
from .phases import (
    LEGACY_PHASE_SPECS,
    STANDARD_PHASE_SPECS,
    SEMANTICS_8_PHASE_SPECS,
)
from observability import get_logger, log_event as operational_log
from engine.storage_policy import StorageBudgetExceeded

LEGACY_PHASES = tuple(spec.name for spec in LEGACY_PHASE_SPECS)
PHASES = tuple(spec.name for spec in STANDARD_PHASE_SPECS)
SEMANTICS_8_PHASES = tuple(spec.name for spec in SEMANTICS_8_PHASE_SPECS)
logger = get_logger("world")




class _CancelledAfterWriterCompleted(BaseException):
    """Internal signal that cancellation landed after an atomic writer call finished."""

    def __init__(self, result: Any) -> None:
        super().__init__()
        self.result = result


class _WorldStepMixin:
    def _persist_phase(
        self, tick: int, next_phase: str, state: dict, *, state_json: Optional[str] = None
    ) -> None:
        meta_cols = {
            "active_tick": tick,
            "next_phase": next_phase,
            "phase": next_phase,
            "phase_state_json": state_json if state_json is not None else json.dumps(state),
            "legacy_partial": 0,
            **self._prng_meta_columns(),
        }
        self.store.set_meta(**meta_cols)
        self.store.commit()

    # ── one tick ─────────────────────────────────────────────────────────────
    async def step(self, *, pause_after_phase: str | None = None, entry_guard=None) -> dict:
        # Prepared validation holds all artifact writer exclusions through this
        # entry read. Release before any normal admission/provider writes. Other
        # callers retain the same behavior and need no checkpoint guard.
        from contextlib import nullcontext
        with entry_guard if entry_guard is not None else nullcontext():
            if pause_after_phase is not None and pause_after_phase not in self.phases:
                raise ValueError("unknown pause phase")
            meta = self.store.get_meta()
        if self.storage_policy is not None and not self.gateway.replay:
            try:
                self.storage_policy.check_run(self.store.path)
                if self.storage_guard is not None:
                    await asyncio.to_thread(self.storage_guard)
            except StorageBudgetExceeded as exc:
                # Pause before acquiring an external turn or starting another
                # phase. Storage telemetry is operational, never a world event.
                self.status = "paused"
                self._pause_requested = True
                self.last_pause_reason = {"reason": "storage", **exc.as_dict()}
                self.store.set_meta(status="paused")
                self.store.commit()
                operational_log(
                    logger, logging.WARNING, "world.storage.paused",
                    run_id=self.gateway.run_id, tick=self.store.tick,
                    **exc.as_dict())
                summary = {"tick": self.store.tick, "paused": "storage",
                           "pause_reason": self.last_pause_reason,
                           "governor": self.gateway.governor.status()}
                self._notify_tick(self.store.tick, summary)
                return summary
        tick = int(meta["active_tick"]) if meta["active_tick"] is not None else int(meta["tick"]) + 1
        phase = str(meta["next_phase"] or "NIGHT_CLOSE")
        if phase not in self.phases:
            phase = "NIGHT_CLOSE"
        state = load_json(meta["phase_state_json"], {}) or {}
        startup_settings = self.config.get('entrepreneurship', {})
        save_startup_menus = (
            (self.config.get("llm", {}).get("decision_policy") or {}).get("version") == "bounded-economic-choice-v4"
            and bool(startup_settings.get('enabled', False))
            and tick >= max(0, int(startup_settings.get('activation_tick', 0))))
        persisted_key: tuple[int, str] | None = None
        persisted_state_json: str | None = None
        state_dirty = True
        batch_inference_writes = self._can_batch_inference_phase_writes()
        use_tick_commit_batch = (
            batch_inference_writes
            and pause_after_phase is None
            and self.economy.world_state is not None
        )
        tick_commit_batch: str | None = None
        tick_finalized = False
        last_safe_prng = self._capture_prng_snapshot()

        def _flush_tick_commit_batch(*, persist_frontier: bool = False) -> None:
            nonlocal tick_commit_batch
            if tick_commit_batch is not None:
                name = tick_commit_batch
                try:
                    if persist_frontier:
                        self._persist_phase(tick, phase, state)
                    self.store.end_write_batch(name, rollback=False)
                    tick_commit_batch = None
                    self.store.commit()
                except BaseException:
                    if tick_commit_batch is not None:
                        tick_commit_batch = None
                        try:
                            self.store.end_write_batch(name, rollback=True)
                        except Exception as rb_exc:
                            operational_log(
                                logger,
                                logging.ERROR,
                                "world.loop.batch_rollback_failed",
                                tick=tick,
                                phase=phase,
                                batch=name,
                                error_type=type(rb_exc).__name__,
                                error=str(rb_exc),
                            )
                    try:
                        self.store.force_rollback_transaction()
                    except Exception as rb_exc:
                        operational_log(
                            logger,
                            logging.ERROR,
                            "world.loop.sql_rollback_failed",
                            tick=tick,
                            phase=phase,
                            error_type=type(rb_exc).__name__,
                            error=str(rb_exc),
                        )
                    raise

        async def _persist_if_changed(t: int, p: str, st: dict) -> None:
            nonlocal persisted_key, persisted_state_json, state_dirty
            if tick_commit_batch is not None:
                # Inside a single-tick commit batch, intermediate run_meta
                # checkpoints stay invisible until commit and are written once
                # on tick completion (or immediately in _flush_tick_commit_batch
                # if any exception/pause interrupts the tick).
                return
            key = (int(t), str(p))
            if not state_dirty and persisted_key == key:
                return
            if not state_dirty and persisted_state_json is not None:
                cached_json = persisted_state_json
                try:
                    await self._run_writer(
                        lambda: self._persist_phase(t, p, st, state_json=cached_json)
                    )
                except _CancelledAfterWriterCompleted:
                    persisted_key = key
                    raise asyncio.CancelledError() from None
                persisted_key = key
                return
            def _serialize_and_persist() -> str:
                sj = json.dumps(st)
                if persisted_key == key and persisted_state_json == sj:
                    return sj
                self._persist_phase(t, p, st, state_json=sj)
                return sj
            try:
                persisted_state_json = await self._run_writer(_serialize_and_persist)
            except _CancelledAfterWriterCompleted as completed:
                persisted_state_json = completed.result
                persisted_key = key
                state_dirty = False
                raise asyncio.CancelledError() from None
            persisted_key = key
            state_dirty = False

        # Collect online external turns BEFORE opening any tick write batch so
        # pre-loop errors or cancellations can never leak a SQLite savepoint.
        if meta["active_tick"] is None and self.engine_semantics_version >= 9:
            await self.runtime.external.collect_online_turns(tick)

        t0 = time.time()
        decisions_count = len(state.get("decisions", []))
        try:
            if use_tick_commit_batch:
                tick_commit_batch = self.store.begin_write_batch(
                    f"tick_{tick}_commit_batch"
                )
            if meta["active_tick"] is None:
                if tick_commit_batch is not None:
                    self.store.set_meta(active_tick=tick, next_phase=phase, phase=phase)
                else:
                    await _persist_if_changed(tick, phase, state)
            elif meta["legacy_partial"] and phase == "MEMORY":
                state["observations_captured"] = bool(self.store.scalar(
                    "SELECT COUNT(*) FROM memories WHERE tick=? AND kind='observation'",
                    (tick,), default=0))
                state_dirty = True
                await _persist_if_changed(tick, phase, state)

            for index in range(self.phases.index(phase), len(self.phases)):
                phase = self.phases[index]
                await _persist_if_changed(tick, phase, state)
                last_safe_prng = self._capture_prng_snapshot()
                cancel_after_phase = False
                phase_started = time.perf_counter()
                operational_log(
                    logger, logging.INFO, "world.phase.started",
                    run_id=self.gateway.run_id, tick=tick, phase=phase)
                if phase == "NIGHT_CLOSE":
                    def _run_night_close():
                        fp = getattr(getattr(self.economy, "gov", None), "fiscal_policy", None)
                        fp_cfg_snap = (
                            dict(fp.cfg)
                            if fp is not None and isinstance(getattr(fp, "cfg", None), dict)
                            else None
                        )
                        econ_cfg = getattr(self.economy, "config", None)
                        had_econ_fp = isinstance(econ_cfg, dict) and "fiscal_policy" in econ_cfg
                        econ_fp_snap = (
                            dict(econ_cfg["fiscal_policy"])
                            if had_econ_fp and isinstance(econ_cfg["fiscal_policy"], dict)
                            else None
                        )
                        try:
                            with self.store.savepoint(f"tick_{tick}_night_close"):
                                self._phase_night_close(tick)
                        except BaseException:
                            if fp is not None and fp_cfg_snap is not None:
                                fp.cfg.clear()
                                fp.cfg.update(fp_cfg_snap)
                            if isinstance(econ_cfg, dict):
                                if had_econ_fp and econ_fp_snap is not None:
                                    econ_cfg["fiscal_policy"] = econ_fp_snap
                                elif not had_econ_fp:
                                    econ_cfg.pop("fiscal_policy", None)
                            raise
                    try:
                        await self._run_writer(
                            _run_night_close,
                            force_offload=self._last_night_close_ms >= self._offload_threshold_ms,
                        )
                    except _CancelledAfterWriterCompleted:
                        cancel_after_phase = True
                    except ReconciliationError as exc:
                        # The savepoint rolled NIGHT_CLOSE back; restore PRNG
                        # state first, then flush any prior batched frontier and
                        # record the halt checkpoint.
                        self._restore_prng_snapshot(last_safe_prng)
                        _flush_tick_commit_batch(persist_frontier=True)
                        self.restore_prng_state()
                        self._record_reconciliation_halt(
                            tick, "NIGHT_CLOSE", getattr(exc, "diagnostic", {}))
                        raise
                    finally:
                        self._last_night_close_ms = (time.perf_counter() - phase_started) * 1000.0
                        self._invalidate_world_state()
                elif phase == "INBOX_DELIVERY":
                    try:
                        with self.store.savepoint(f"tick_{tick}_inbox_delivery"):
                            self.communication_delivery.deliver_due(tick)
                    finally:
                        self._invalidate_world_state()
                    try:
                        await asyncio.sleep(0)
                    except asyncio.CancelledError:
                        cancel_after_phase = True
                elif phase == "MORNING":
                    if self.gateway.replay:
                        self.gateway.sync_replay_retry_boundary(tick, phase="MORNING")
                    if self.gateway.governor.should_pause():
                        raise BudgetExceeded("world budget exhausted before MORNING")
                    batch_name = (
                        self.store.begin_write_batch(f"tick_{tick}_morning_batch")
                        if batch_inference_writes
                        else None
                    )
                    try:
                        if self.engine_semantics_version >= 7:
                            await self.runtime.enrich_pending_arrivals(tick)
                        decisions = await self.runtime.decide_all(tick)
                        if self.engine_semantics_version >= 9:
                            self.runtime.external.restore_replay_after_morning(tick)
                        state["decisions"] = decisions
                        if save_startup_menus:
                            state['startup_authorizations'] = capture_startup_authorizations(
                                tick, getattr(self.economy, '_startup_action_authorizations', {}))
                        state_dirty = True
                        decisions_count = len(decisions)
                    except BaseException as exc:
                        if batch_name is not None:
                            rollback = not isinstance(
                                exc, (BudgetExceeded, ProviderUnavailable, GatewayInterrupted)
                            )
                            self.store.end_write_batch(batch_name, rollback=rollback)
                        raise
                    else:
                        if batch_name is not None:
                            self.store.end_write_batch(batch_name, rollback=False)
                    finally:
                        self._invalidate_world_state()
                elif phase == "EXECUTION":
                    def _run_execution():
                        with self.store.savepoint(f"tick_{tick}_execution"):
                            if save_startup_menus:
                                self.economy._startup_action_authorizations = restore_startup_authorizations(
                                    tick, state.get('startup_authorizations'))
                            self.runtime.execute_decisions(tick, state.get("decisions", []))
                    try:
                        await self._run_writer(
                            _run_execution,
                            force_offload=len(state.get("decisions", [])) > 200,
                        )
                    except _CancelledAfterWriterCompleted:
                        cancel_after_phase = True
                    finally:
                        self._invalidate_world_state()
                elif phase == "MARKET":
                    try:
                        with self.store.savepoint(f"tick_{tick}_market"):
                            self._phase_market(tick)
                    finally:
                        self._invalidate_world_state()
                    try:
                        await asyncio.sleep(0)
                    except asyncio.CancelledError:
                        cancel_after_phase = True
                elif phase == "NEWSROOM":
                    if self.gateway.replay:
                        self.gateway.sync_replay_retry_boundary(tick, phase="NEWSROOM")
                    batch_name = (
                        self.store.begin_write_batch(f"tick_{tick}_newsroom_batch")
                        if batch_inference_writes
                        else None
                    )
                    try:
                        await self.newsroom.publish(tick)
                    except BaseException as exc:
                        if batch_name is not None:
                            rollback = not isinstance(
                                exc, (BudgetExceeded, ProviderUnavailable, GatewayInterrupted)
                            )
                            self.store.end_write_batch(batch_name, rollback=rollback)
                        raise
                    else:
                        if batch_name is not None:
                            self.store.end_write_batch(batch_name, rollback=False)
                    finally:
                        self._invalidate_world_state()
                elif phase == "EVENING":
                    if "conversation_pairs" not in state:
                        if self.engine_semantics_version >= 24:
                            with self.store.savepoint(f"tick_{tick}_rental_evening"):
                                self.economy.city.refresh_paid_evening_presence(tick)
                        planned_pairs = self.conversations.plan_pairs(tick)
                        state["conversation_pairs"] = [
                            list(pair) for pair in planned_pairs]
                        state_dirty = True
                        last_safe_prng = self._capture_prng_snapshot()
                        await _persist_if_changed(tick, phase, state)
                        await asyncio.sleep(0)
                    pairs = [tuple(pair) for pair in state["conversation_pairs"]]
                    if self.gateway.replay:
                        self.gateway.sync_replay_retry_boundary(tick, phase="EVENING")
                    batch_name = (
                        self.store.begin_write_batch(f"tick_{tick}_evening_batch")
                        if batch_inference_writes
                        else None
                    )
                    try:
                        await self.conversations.evening(tick, pairs=pairs)
                    except BaseException as exc:
                        if batch_name is not None:
                            rollback = not isinstance(
                                exc, (BudgetExceeded, ProviderUnavailable, GatewayInterrupted)
                            )
                            self.store.end_write_batch(batch_name, rollback=rollback)
                            if rollback:
                                self.conversations.reload_history()
                        raise
                    else:
                        if batch_name is not None:
                            self.store.end_write_batch(batch_name, rollback=False)
                    finally:
                        self._invalidate_world_state()
                elif phase == "MEMORY":
                    if self.gateway.replay:
                        self.gateway.sync_replay_retry_boundary(tick, phase="MEMORY")
                    if not state.get("observations_captured"):
                        with self.store.savepoint(f"tick_{tick}_observations"):
                            self.runtime.capture_event_observations(tick)
                        state["observations_captured"] = True
                        state_dirty = True
                        last_safe_prng = self._capture_prng_snapshot()
                        await _persist_if_changed(tick, phase, state)
                        await asyncio.sleep(0)
                    batch_name = (
                        self.store.begin_write_batch(f"tick_{tick}_memory_batch")
                        if batch_inference_writes
                        else None
                    )
                    try:
                        await self.runtime.compress_memories(tick)
                    except BaseException as exc:
                        if batch_name is not None:
                            rollback = not isinstance(
                                exc, (BudgetExceeded, ProviderUnavailable, GatewayInterrupted)
                            )
                            self.store.end_write_batch(batch_name, rollback=rollback)
                        raise
                    else:
                        if batch_name is not None:
                            self.store.end_write_batch(batch_name, rollback=False)
                    finally:
                        self._invalidate_world_state()
                elif phase == "FINALIZE":
                    if self.gateway.replay:
                        self.gateway.sync_replay_retry_boundary(tick, phase="FINALIZE")
                    try:
                        with self.store.savepoint(f"tick_{tick}_finalize"):
                            self._phase_finalize(tick)
                    except ReconciliationError as exc:
                        self._restore_prng_snapshot(last_safe_prng)
                        _flush_tick_commit_batch(persist_frontier=True)
                        self.restore_prng_state()
                        self._record_reconciliation_halt(
                            tick, "FINALIZE", getattr(exc, "diagnostic", {}))
                        raise
                    finally:
                        self._invalidate_world_state()
                    try:
                        await asyncio.sleep(0)
                    except asyncio.CancelledError:
                        cancel_after_phase = True

                # Phase completed atomically; advance safe PRNG & frontier
                # before honoring any deferred cancellation.
                last_safe_prng = self._capture_prng_snapshot()
                operational_log(
                    logger, logging.INFO, "world.phase.completed",
                    run_id=self.gateway.run_id, tick=tick, phase=phase,
                    duration_ms=round(
                        (time.perf_counter() - phase_started) * 1000.0, 2))
                if index + 1 < len(self.phases):
                    phase = self.phases[index + 1]
                    if cancel_after_phase:
                        if tick_commit_batch is not None:
                            _flush_tick_commit_batch(persist_frontier=True)
                        else:
                            self._persist_phase(tick, phase, state)
                        raise asyncio.CancelledError()
                    await _persist_if_changed(tick, phase, state)
                else:
                    self.store.set_meta(
                        tick=tick, active_tick=None, next_phase="NIGHT_CLOSE",
                        phase=self.phases[-1], phase_state_json="{}", legacy_partial=0,
                        **self._prng_meta_columns())
                    self.store.commit()
                    tick_finalized = True
                    persisted_key = None
                    persisted_state_json = None
                    state_dirty = True
                    if cancel_after_phase:
                        if tick_commit_batch is not None:
                            _flush_tick_commit_batch(persist_frontier=False)
                        raise asyncio.CancelledError()

                if self.phases[index] == pause_after_phase:
                    # Pause only after the atomic phase and its next frontier
                    # are committed. Queued decisions remain owned by that day.
                    self.request_pause()
                    if self.store.active_tick is not None:
                        return {"tick": self.store.tick, "active_tick": tick,
                                "phase": self.store.next_phase, "paused": "phase_boundary"}

            summary = {"tick": tick, "wall_s": round(time.time() - t0, 3),
                       "decisions": decisions_count,
                       "governor": self.gateway.governor.status()}
            self._record_runtime_tick(tick, summary)
            if tick_commit_batch is not None:
                wal_path = f"{self.store.path}-wal"
                try:
                    wal_near_checkpoint = os.path.getsize(wal_path) >= 64_000_000
                except OSError:
                    wal_near_checkpoint = False
                try:
                    await self._run_writer(
                        _flush_tick_commit_batch,
                        force_offload=wal_near_checkpoint,
                    )
                except _CancelledAfterWriterCompleted:
                    raise asyncio.CancelledError() from None
            if self.checkpoint_every and tick % self.checkpoint_every == 0:
                await self.checkpoint_async(tick)
            operational_log(logger, logging.INFO, "world.tick.completed",
                            run_id=self.gateway.run_id, tick=tick, phase=phase,
                            wall_s=summary["wall_s"], decisions=decisions_count)
            self._notify_tick(tick, summary)
            return summary
        except BudgetExceeded as exc:
            _flush_tick_commit_batch(persist_frontier=True)
            return await self._pause_safely(
                tick, phase, "budget", self.gateway.governor.status(), t0,
                detail=str(exc))
        except ProviderUnavailable as exc:
            _flush_tick_commit_batch(persist_frontier=True)
            return await self._pause_safely(
                tick, phase, "provider", exc.as_dict(), t0,
                detail=str(exc))
        except GatewayInterrupted as exc:
            _flush_tick_commit_batch(persist_frontier=True)
            summary = {
                "tick": self.store.tick,
                "active_tick": tick,
                "phase": phase,
                "interrupted": "stop" if self._stop_requested else "pause",
                "detail": str(exc),
                "governor": self.gateway.governor.status(),
            }
            self._notify_tick(self.store.tick, summary)
            return summary
        except BaseException:
            # A transactional phase rolled its database work back to the
            # phase-start snapshot, but the in-memory PRNGs kept the numbers
            # they had already drawn. Restore the phase-start PRNG snapshot
            # BEFORE flushing any batched frontier so neither in-memory PRNGs
            # nor run_meta retain post-rollback draws.
            self._restore_prng_snapshot(last_safe_prng)
            if tick_commit_batch is not None:
                _flush_tick_commit_batch(persist_frontier=not tick_finalized)
            else:
                self.restore_prng_state()
            raise

    def _record_runtime_tick(self, tick: int, summary: dict) -> None:
        """Persist host/provider timing as non-authoritative acceptance evidence."""
        if self.engine_semantics_version < 11:
            return
        attempts = self.store.query_one(
            "SELECT COUNT(*) attempts,"
            "SUM(CASE WHEN outcome='success' THEN 1 ELSE 0 END) successes,"
            "SUM(CASE WHEN outcome<>'success' THEN 1 ELSE 0 END) failures,"
            "SUM(fallback_used) fallbacks,SUM(rate_limited) rate_limits "
            "FROM llm_attempts WHERE tick=?", (int(tick),))
        runtime = self.gateway.runtime_status()
        global_runtime = runtime["global"]
        self.store.execute(
            "INSERT OR REPLACE INTO runtime_tick_stats("
            "tick,wall_ms,decisions,llm_attempts,llm_successes,llm_failures,"
            "fallbacks,rate_limits,peak_live_in_flight,peak_queue_depth) "
            "VALUES (?,?,?,?,?,?,?,?,?,?)",
            (
                int(tick), round(float(summary.get("wall_s", 0.0)) * 1000.0, 3),
                max(0, int(summary.get("decisions", 0))),
                int(attempts["attempts"] or 0), int(attempts["successes"] or 0),
                int(attempts["failures"] or 0), int(attempts["fallbacks"] or 0),
                int(attempts["rate_limits"] or 0),
                int(global_runtime["peak_in_flight"]),
                int(global_runtime["peak_queue_depth"]),
            ),
        )
        self.store.commit()

    def _notify_tick(self, tick: int, summary: dict) -> None:
        if self.on_tick:
            try:
                self.on_tick(tick, summary)
            except Exception as exc:
                operational_log(logger, logging.WARNING, "world.tick_callback.failed",
                                run_id=self.gateway.run_id, tick=tick,
                                error_type=type(exc).__name__, error=str(exc))

    async def _pause_safely(self, tick: int, phase: str, reason: str, payload: dict,
                      started_at: float, *, detail: str = "") -> dict:
        """Commit a consistent partial tick and a durable, resumable pause record."""
        ok, diag = self.economy.ledger.reconcile()
        if not ok:
            self.status = "halted"
            self.store.log_event(tick, "reconciliation_failure", diag,
                                 phase=phase, importance=5.0)
            self.store.set_meta(
                status="halted", active_tick=tick, next_phase=phase, phase=phase)
            self.store.commit()
            await self.checkpoint_async(self.store.tick, reason="halt")
            operational_log(logger, logging.CRITICAL, "world.reconciliation.failed",
                            run_id=self.gateway.run_id, tick=tick, phase=phase,
                            pause_reason=reason, diagnostic=diag)
            raise ReconciliationError(
                f"tick {tick}: books failed while pausing after {reason}: {diag}")

        event_kind = "budget_pause" if reason == "budget" else "provider_pause"
        event_payload = {**payload, "phase": phase, "detail": detail[:500]}
        self.status = "paused"
        self._pause_requested = True
        self.last_pause_reason = {"reason": reason, **event_payload}
        self.store.log_event(tick, event_kind, event_payload, phase=phase, importance=4.5)
        self.store.set_meta(
            status="paused", active_tick=tick, next_phase=phase, phase=phase)
        self._save_prng_state()
        self.store.commit()
        # Off-loop copy: this pause can happen inside a served run, where a
        # blocking copy would take every dashboard reader down with it.
        await self.checkpoint_async(self.store.tick, reason=event_kind)
        self._pause_checkpoint_tick = self.store.tick
        operational_log(logger, logging.WARNING, "world.pause.completed",
                        run_id=self.gateway.run_id, tick=tick, phase=phase,
                        reason=reason, detail=detail)
        summary = {
            "tick": self.store.tick, "active_tick": tick,
            "wall_s": round(time.time() - started_at, 3),
            "decisions": 0, "paused": reason, "phase": phase,
            "pause_reason": self.last_pause_reason,
            "governor": self.gateway.governor.status(),
        }
        self._notify_tick(self.store.tick, summary)
        return summary

    # ── phases ───────────────────────────────────────────────────────────────
    def _record_reconciliation_halt(self, tick: int, phase: str, diag: dict) -> None:
        self.status = "halted"
        self.store.log_event(
            tick, "reconciliation_failure", diag,
            phase=phase, importance=5.0)
        self.store.set_meta(
            status="halted", active_tick=tick,
            next_phase=phase, phase=phase)
        self.store.commit()
        self.checkpoint(self.store.tick, reason="halt")
