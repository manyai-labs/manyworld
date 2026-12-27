"""The LLM gateway: routing, governor, caching, parsing, cost accounting, replay.

No LLM output ever writes state directly (TECH-SPEC §1). This layer turns a role +
context into a validated decision envelope, meters every dollar against the run
cap, and records the full request/response so a run can be replayed for free.
"""
from __future__ import annotations

import asyncio
import os
import sqlite3
import threading
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Optional

from engine.store import ReadOnlyReplaySnapshot, open_read_only_connection
from engine.storage_policy import StoragePolicy
from .adapters import Adapter, AdapterHTTPError, AdapterResult, AdapterTimeoutError, build_adapters
from .budget import (
    ADVISORY_SELECTION_PURPOSES,
    BudgetExceeded,
    BudgetReservation,
    Governor,
    PriorityProviderGate,
    REPLAY_OPERATIONAL_PURPOSES,
)
from .completion_guard import CompletionGuard
from .decision_config import decision_policy
from .gateway_complete import _GatewayCompleteMixin
from .gateway_dispatch import _GatewayDispatchMixin
from .gateway_persistence import _GatewayPersistenceMixin
from .gateway_routing import _GatewayRoutingMixin
from .gateway_stats import build_llm_stats, compute_cache_hit_rate, write_llm_stats_json
from .gateway_undo import _UndoDict, _UndoSet
from .readiness import ProviderConfigurationError, openrouter_route_error, validate_llm_config
from .replay_attestation import ReplayCallJournal
from .replay_store import (
    PROMPT_REF_SENTINEL,
    _logical_replay_call,
    _logical_replay_digest,
    compute_replay_execution_stats,
    init_replay_inherited_prefix,
)
from .router import (
    DEFAULT_PRICING,
    LLMRequest,
    LLMResponse,
    PRIVATE_REASONING_FIELDS,
    PRIVATE_REASONING_TAGS,
    RoutePlan,
    RouteTarget,
    _canonical_noop_text,
    _has_private_reasoning_marker,
    _json_fragments,
    _parse_exact_json,
    _sanitize_json_text,
    _sanitize_json_value,
    _sanitize_private_value,
    resolve_request_priority,
    resolve_route_target,
    sanitize_provider_error,
    sanitize_provider_raw,
    sanitize_provider_text,
)
from .transport import (
    GatewayInterrupted,
    ProviderUnavailable,
    ReplayReferenceError,
    _RouteAttemptFailed,
    _RoutePlanExhausted,
    _transient_provider_error,
    finalize_provider_failure,
)
from observability import get_logger


logger = get_logger("llm")


__all__ = [
    "ADVISORY_SELECTION_PURPOSES",
    "Adapter",
    "AdapterHTTPError",
    "AdapterResult",
    "AdapterTimeoutError",
    "BudgetExceeded",
    "BudgetReservation",
    "DEFAULT_PRICING",
    "Gateway",
    "GatewayInterrupted",
    "Governor",
    "LLMRequest",
    "LLMResponse",
    "PRIVATE_REASONING_FIELDS",
    "PRIVATE_REASONING_TAGS",
    "PROMPT_REF_SENTINEL",
    "PriorityProviderGate",
    "ProviderConfigurationError",
    "ProviderUnavailable",
    "REPLAY_OPERATIONAL_PURPOSES",
    "ReplayReferenceError",
    "RoutePlan",
    "RouteTarget",
    "_RouteAttemptFailed",
    "_RoutePlanExhausted",
    "_UndoDict",
    "_UndoSet",
    "_canonical_noop_text",
    "_has_private_reasoning_marker",
    "_json_fragments",
    "_logical_replay_call",
    "_logical_replay_digest",
    "_parse_exact_json",
    "_sanitize_json_text",
    "_sanitize_json_value",
    "_sanitize_private_value",
    "_transient_provider_error",
    "build_llm_stats",
    "compute_cache_hit_rate",
    "compute_replay_execution_stats",
    "datetime",
    "finalize_provider_failure",
    "logger",
    "openrouter_route_error",
    "resolve_request_priority",
    "resolve_route_target",
    "sanitize_provider_error",
    "sanitize_provider_raw",
    "sanitize_provider_text",
    "timezone",
    "write_llm_stats_json",
]


class Gateway(
    _GatewayCompleteMixin,
    _GatewayRoutingMixin,
    _GatewayDispatchMixin,
    _GatewayPersistenceMixin,
):
    @staticmethod
    def _datetime_cls():
        return datetime

    def __init__(self, store, config: dict, *, completion_guard: CompletionGuard | None = None):
        self.store = store
        self.config = config
        storage_policy = StoragePolicy.from_mapping(config.get("storage_policy"))
        if storage_policy is not None:
            storage_policy.apply(store)
        llm_cfg = config.get("llm", {})
        sampling = llm_cfg.get("research_sampling")
        if sampling is not None and (not isinstance(sampling, dict)
                or set(sampling) != {"primary", "repair", "preflight"}
                or any(type(value) not in {int, float} or not 0 <= value <= 2 for value in sampling.values())
                or sampling["preflight"] != 0):
            raise ValueError("research sampling requires explicit bounded primary, repair and zero-temperature preflight values")
        self.replay = bool(config.get("replay", False))
        # Strict exact-key replay by default; fuzzy (tick, agent_id, role, purpose)
        # compatibility fallback is strictly opt-in (--allow-fuzzy-replay).
        self.allow_compatibility_fallback = bool(
            llm_cfg.get(
                "allow_compatibility_fallback",
                config.get("allow_compatibility_fallback", False),
            )
        )
        if completion_guard is not None:
            if self.replay:
                raise ValueError("recorded replay cannot attach a live completion budget")
            completion_guard.validate_config(config)
        self._completion_guard = completion_guard
        self.readiness_report = validate_llm_config(
            config, require_secrets=not self.replay, raise_on_error=True)
        self.routes: dict[str, dict] = llm_cfg.get("routes", {})
        self.default_route = llm_cfg.get("default_route", {"provider": "scripted", "model": "scripted"})
        self.tier_routes: dict[str, dict] = llm_cfg.get("tier_routes", {}) or {}
        self.premium_routes: dict[str, dict] = llm_cfg.get("premium_routes", {}) or {}
        self.citizen_model_cohorts: tuple[dict, ...] = tuple(
            dict(cohort) for cohort in (
                llm_cfg.get("citizen_model_cohorts", []) or []))
        self._citizen_model_assignments: dict[int, dict] | None = None
        self.role_tiers: dict[str, str] = llm_cfg.get("role_tiers", {}) or {}
        self.background_flash_purposes = set(llm_cfg.get(
            "background_flash_purposes",
            ["conversation", "memory", "newsroom", "report_narrative"]))
        self.provider_configs: dict[str, dict] = llm_cfg.get("providers", {}) or {}
        self.decision_policy = decision_policy(config)
        self._typed_completion_guard = None
        self._typed_reserved_usd = 0.0
        self.pricing = {**DEFAULT_PRICING, **llm_cfg.get("pricing", {})}
        self.adapters: dict[str, Adapter] = build_adapters(llm_cfg)
        self.governor = Governor(store, config.get("budget", {}))
        prompt_dedup_raw = llm_cfg.get("prompt_dedup") or {}
        self.prompt_dedup_enabled = bool(prompt_dedup_raw.get("enabled", False))
        min_chunk = prompt_dedup_raw.get("min_chunk_length", 50)
        if isinstance(min_chunk, bool) or not isinstance(min_chunk, int) or not (32 <= min_chunk <= 4096):
            raise ValueError("llm.prompt_dedup.min_chunk_length must be an int in [32, 4096]")
        self.prompt_dedup_min_chunk_length = min_chunk

        telemetry_raw = llm_cfg.get("telemetry") or {}
        self.telemetry_enabled = bool(telemetry_raw.get("enabled", True))
        stats_filename = str(telemetry_raw.get("stats_filename", "LLM_STATS.json"))
        if (
            not stats_filename
            or Path(stats_filename).name != stats_filename
            or ".." in stats_filename
            or "/" in stats_filename
            or "\\" in stats_filename
            or not stats_filename.endswith(".json")
        ):
            raise ValueError(f"invalid llm.telemetry.stats_filename: {stats_filename!r}")
        self.telemetry_stats_filename = stats_filename

        adaptive_cfg = llm_cfg.get("adaptive_concurrency")
        self.max_in_flight = max(1, int(
            llm_cfg.get("max_in_flight", llm_cfg.get("concurrency", 8))))
        self.semaphore = asyncio.Semaphore(self.max_in_flight)
        self.global_gate = PriorityProviderGate(self.max_in_flight, adaptive_cfg=adaptive_cfg)
        routed_providers = {
            target.provider for target in self._all_configured_targets()
        }
        self.provider_gates = {
            provider: PriorityProviderGate(int(
                self.provider_configs.get(provider, {}).get(
                    "concurrency", self.max_in_flight)),
                adaptive_cfg=adaptive_cfg,
            )
            for provider in self.adapters if provider in routed_providers
        }
        self.logical_deadline_s = max(
            1.0, float(llm_cfg.get("logical_deadline_s", 150.0)))
        raw_rpm = llm_cfg.get("max_requests_per_minute")
        self.max_requests_per_minute: Optional[float] = (
            float(raw_rpm)
            if raw_rpm is not None and not isinstance(raw_rpm, bool) and float(raw_rpm) > 0
            else None
        )
        self._rpm_lock = asyncio.Lock()
        self._next_rpm_slot: float = 0.0
        self._live_in_flight = 0
        self._peak_live_in_flight = 0
        # Observer telemetry only: these records never enter the store,
        # replay inputs, or canonical world state.
        self._agent_activity_lock = threading.Lock()
        self._agent_activity_sequence = 0
        self._agent_activity_revision = 0
        self._agent_activity_tokens: dict[int, dict[str, Any]] = {}
        self.provider_retries = max(0, int(llm_cfg.get("provider_retries", 1)))
        raw_backoff = llm_cfg.get("rate_limit_backoff_s", [15, 30, 60, 120, 300])
        self.rate_limit_backoff_s = tuple(
            max(0.01, float(value)) for value in raw_backoff) or (15.0, 30.0, 60.0, 120.0, 300.0)
        self._rate_limits: dict[str, dict] = {}
        self._interrupt_event = asyncio.Event()
        self._active_adapter_tasks: set[asyncio.Task] = set()
        meta = store.get_meta()
        self.run_id = str(meta["run_id"]) if meta else "uninitialized"
        self.replay_conn: Optional[sqlite3.Connection] = None
        self._replay_snapshot: ReadOnlyReplaySnapshot | None = None
        self._replay_undo_stack: list[list[Callable[[], None]]] = []
        self._replay_positions: dict[str, int] = _UndoDict(self._replay_undo_stack)
        self._replay_used_call_ids: set[int] = _UndoSet(self._replay_undo_stack)
        self._replay_event_id_map: dict[int, int] = _UndoDict(self._replay_undo_stack)
        self._replay_exact_key_count = 0
        self._replay_compatibility_fallback_count = 0
        replay_path = getattr(store, "path", None) if self.replay else None
        journal_directory = (
            Path(replay_path).parent
            if replay_path and str(replay_path) != ":memory:" else None)
        self._replay_consumed_calls = ReplayCallJournal(journal_directory)
        self._live_dispatch_count = 0
        # Per-tick durable-lookup shortcut: when a tick starts with zero prior
        # llm_calls rows, track keys inserted this tick so fresh calls skip
        # redundant SQLite B-tree probes while resume/duplicates stay exact.
        self._tick_durable_keys: dict[int, Optional[set[str]]] = {}
        self._world_state: Any = None
        self._system_json_cache: dict[str, str] = {}
        self._key_json_cache: dict[str, str] = {}
        self._replay_invalidated_max_id_by_tick: Optional[dict[tuple[int, int], int]] = None
        self._replay_boundary_synced_id: int = 0
        self._replay_accounted_call_ids: set[int] = _UndoSet(self._replay_undo_stack)
        self._replay_prelogged_call_ids: dict[int, int] = _UndoDict(self._replay_undo_stack)
        if self.replay:
            source = str(config.get("replay_source_path", "")).strip()
            if not source:
                raise ProviderConfigurationError(["replay_source_path is required for exact replay"])
            if os.name == "nt":
                # Windows CPython 3.11 can retain the recorded source handle
                # after close.  Query a private SQLite backup instead so the
                # source remains immediately rotatable and archivable.
                self._replay_snapshot = ReadOnlyReplaySnapshot(
                    source, require_closed=config.get("replay_source_closed") is True)
                self.replay_conn = self._replay_snapshot.conn
            else:
                self.replay_conn = open_read_only_connection(
                    source, check_same_thread=False,
                    require_closed=config.get("replay_source_closed") is True)
            init_replay_inherited_prefix(self)

    def close(self) -> None:
        """Release replay resources and pooled adapter clients; safe to call repeatedly."""
        replay_conn = self.replay_conn
        self.replay_conn = None
        replay_snapshot = self._replay_snapshot
        self._replay_snapshot = None
        try:
            if replay_snapshot is not None:
                replay_snapshot.close()
            elif replay_conn is not None:
                replay_conn.close()
        finally:
            self._replay_consumed_calls.close()
            for adapter in self.adapters.values():
                close_fn = getattr(adapter, "close", None)
                if callable(close_fn):
                    try:
                        close_fn()
                    except Exception:
                        pass

    @contextmanager
    def replay_admission(self, name: str):
        """Roll back one replay operation in O(changes) when downstream validation pauses."""
        if not self.replay:
            yield
            return
        undo_frame: list[Callable[[], None]] = []
        self._replay_undo_stack.append(undo_frame)
        snapshot = {
            "exact": self._replay_exact_key_count,
            "fallback": self._replay_compatibility_fallback_count,
            "consumed": len(self._replay_consumed_calls),
            "boundary_synced_id": self._replay_boundary_synced_id,
            "governor": (
                self.governor._last_call_id,
                self.governor._total_spend_usd,
                self.governor._oracle_spend_usd,
                self.governor._report_spend_usd,
                self.governor._helper_spend_usd,
                self.governor._world_spend_usd,
                self.governor._level,
            ),
        }
        try:
            with self.store.savepoint(name):
                yield
        except BaseException:
            self._replay_undo_stack.pop()
            for undo_fn in reversed(undo_frame):
                undo_fn()
            self._replay_exact_key_count = snapshot["exact"]
            self._replay_compatibility_fallback_count = snapshot["fallback"]
            self._replay_consumed_calls.truncate(snapshot["consumed"])
            self._replay_boundary_synced_id = snapshot["boundary_synced_id"]
            (
                self.governor._last_call_id,
                self.governor._total_spend_usd,
                self.governor._oracle_spend_usd,
                self.governor._report_spend_usd,
                self.governor._helper_spend_usd,
                self.governor._world_spend_usd,
                self.governor._level,
            ) = snapshot["governor"]
            raise
        else:
            self._replay_undo_stack.pop()
            if self._replay_undo_stack and undo_frame:
                self._replay_undo_stack[-1].extend(undo_frame)

    def replay_execution_stats(self) -> dict[str, Any]:
        """Attest what this replay execution consumed without retaining its payloads in RAM."""
        return compute_replay_execution_stats(self)

    @property
    def scripted(self):
        return self.adapters["scripted"]
