"""Gateway response parsing, pricing, caching, activity tracking, and SQLite persistence."""
from __future__ import annotations

import hashlib
import json
import time
from datetime import timezone
from functools import lru_cache
from typing import Any, Callable, Optional

from engine.semantics import semantics_version
from .budget import (
    BudgetReservation,
    REPLAY_OPERATIONAL_PURPOSES,
)
from .decisions import DECISIONS_CONTRACT, decision_hash
from .replay_store import (
    PROMPT_REF_SENTINEL,
    copy_prompt_blobs_for_request,
    event_payload_identity,
    inflate_prompt_refs,
    local_event_id_for_replay,
    localize_replay_event_references,
    lookup_recorded_call,
    store_prompt_blob,
)
from .router import (
    LLMRequest,
    LLMResponse,
    sanitize_provider_raw,
)
from observability import get_logger



logger = get_logger("llm")


class _GatewayPersistenceMixin:
    @staticmethod
    def _percentile(values: list[float], fraction: float) -> float | None:
        if not values:
            return None
        ordered = sorted(float(value) for value in values)
        index = min(len(ordered) - 1, max(0, int((len(ordered) - 1) * fraction + 0.999999)))
        return round(ordered[index], 3)

    def _global_queue_depth(self) -> int:
        return max(0, int(self.global_gate.queued)) + sum(
            max(0, int(gate.queued)) for gate in self.provider_gates.values())

    def _begin_agent_activity(
            self, req: LLMRequest, state: str) -> int | None:
        """Start one non-canonical, public-safe agent activity observation."""
        if req.agent_id is None:
            return None
        with self._agent_activity_lock:
            self._agent_activity_sequence += 1
            token = self._agent_activity_sequence
            self._agent_activity_tokens[token] = {
                "agent_id": int(req.agent_id),
                "state": state,
                "tick": int(req.tick),
                "started_monotonic": time.perf_counter(),
            }
            self._agent_activity_revision += 1
            return token

    def _set_agent_activity(self, token: int | None, state: str) -> None:
        if token is None:
            return
        with self._agent_activity_lock:
            activity = self._agent_activity_tokens.get(token)
            if activity is None or activity["state"] == state:
                return
            activity["state"] = state
            self._agent_activity_revision += 1

    def _end_agent_activity(self, token: int | None) -> None:
        if token is None:
            return
        with self._agent_activity_lock:
            if token not in self._agent_activity_tokens:
                return
            del self._agent_activity_tokens[token]
            self._agent_activity_revision += 1

    def _snapshot_agent_activity(self) -> tuple[int, list[dict[str, Any]]]:
        """Atomically snapshot active agent activity revision and records."""
        now = time.perf_counter()
        precedence = {"queued": 0, "thinking": 1}
        with self._agent_activity_lock:
            revision = self._agent_activity_revision
            activities = [dict(a) for a in self._agent_activity_tokens.values()]
        grouped: dict[int, dict[str, Any]] = {}
        for activity in activities:
            agent_id = int(activity["agent_id"])
            current = grouped.get(agent_id)
            if current is None:
                grouped[agent_id] = {
                    "agent_id": agent_id,
                    "state": str(activity["state"]),
                    "active_calls": 1,
                    "tick": int(activity["tick"]),
                    "oldest_started": float(activity["started_monotonic"]),
                }
                continue
            current["active_calls"] += 1
            current["tick"] = max(current["tick"], int(activity["tick"]))
            current["oldest_started"] = min(
                current["oldest_started"], float(activity["started_monotonic"]))
            if precedence.get(str(activity["state"]), -1) > precedence.get(
                    str(current["state"]), -1):
                current["state"] = str(activity["state"])
        return revision, [{
            "agent_id": agent_id,
            "state": item["state"],
            "active_calls": item["active_calls"],
            "tick": item["tick"],
            "oldest_elapsed_ms": max(
                0, int(round((now - item["oldest_started"]) * 1000.0))),
        } for agent_id, item in sorted(grouped.items())]

    def active_agent_status(self) -> list[dict[str, Any]]:
        """Aggregate active calls without exposing prompts, models, or errors."""
        _, active_agents = self._snapshot_agent_activity()
        return active_agents

    def runtime_status(self) -> dict[str, Any]:
        now = time.time()
        providers = []
        for provider in sorted(self.provider_gates):
            gate = self.provider_gates[provider]
            rows = self.store.query(
                "SELECT queue_wait_ms,provider_latency_ms,outcome,rate_limited,fallback_used,"
                "provider_peak_observed "
                "FROM llm_attempts WHERE provider=? ORDER BY id DESC LIMIT 1000",
                (provider,))
            queue_values = [float(row["queue_wait_ms"]) for row in rows]
            response_values = [float(row["provider_latency_ms"]) for row in rows]
            cooldown = self._rate_limits.get(provider)
            providers.append({
                "provider": provider,
                "capacity": gate.capacity,
                "in_flight": gate.active,
                "queue_depth": gate.queued,
                "peak_in_flight": max(
                    gate.peak_active,
                    max((int(row["provider_peak_observed"]) for row in rows), default=0)),
                "p50_queue_ms": self._percentile(queue_values, 0.50),
                "p95_queue_ms": self._percentile(queue_values, 0.95),
                "p50_response_ms": self._percentile(response_values, 0.50),
                "p95_response_ms": self._percentile(response_values, 0.95),
                "attempts": len(rows),
                "failures": sum(1 for row in rows if row["outcome"] != "success"),
                "rate_limits": sum(int(row["rate_limited"]) for row in rows),
                "fallbacks": sum(int(row["fallback_used"]) for row in rows),
                "cooldown_remaining_s": (
                    round(max(0.0, float(cooldown["retry_at_epoch"]) - now), 3)
                    if cooldown else 0.0),
            })
        global_row = self.store.query_one(
            "SELECT COALESCE(MAX(global_peak_observed),0) peak,"
            "COALESCE(MAX(global_queued_at_start),0) queued FROM llm_attempts")
        tick_rows = self.store.query(
            "SELECT wall_ms FROM runtime_tick_stats ORDER BY tick DESC LIMIT 1000")
        tick_wall_ms = [float(row["wall_ms"]) for row in tick_rows]
        persisted_queue_peak = int(self.store.scalar(
            "SELECT COALESCE(MAX(peak_queue_depth),0) FROM runtime_tick_stats",
            default=0))
        activity_revision, active_agents = self._snapshot_agent_activity()
        return {
            "live_only": bool(self.config.get("llm", {}).get("live_only", False)),
            "activity_revision": activity_revision,
            "active_agents": active_agents,
            "global": {
                "capacity": self.max_in_flight,
                "in_flight": self._live_in_flight,
                "queue_depth": self._global_queue_depth(),
                "peak_in_flight": max(
                    self._peak_live_in_flight, int(global_row["peak"] if global_row else 0)),
                "peak_queue_depth": max(
                    self.global_gate.peak_queued,
                    max((gate.peak_queued for gate in self.provider_gates.values()),
                        default=0),
                    int(global_row["queued"] if global_row else 0),
                    persisted_queue_peak),
                "logical_deadline_s": self.logical_deadline_s,
            },
            "providers": providers,
            "citizen_model_cohorts": self.citizen_model_assignment_status(),
            "simulated_days": {
                "samples": len(tick_wall_ms),
                "p50_wall_ms": self._percentile(tick_wall_ms, 0.50),
                "p95_wall_ms": self._percentile(tick_wall_ms, 0.95),
            },
        }

    @staticmethod
    def _parse(text: str) -> tuple[dict, bool]:
        text = (text or "").strip()
        if not text:
            return {}, False
        # Tolerate code fences / prose around the JSON object.
        try:
            return json.loads(text), True
        except json.JSONDecodeError:
            pass
        start, end = text.find("{"), text.rfind("}")
        if start != -1 and end != -1 and end > start:
            try:
                return json.loads(text[start:end + 1]), True
            except json.JSONDecodeError:
                return {}, False
        return {}, False

    @staticmethod
    @lru_cache(maxsize=64)
    def _schema_hint_keys(schema_hint: str) -> Optional[tuple[bool, tuple[str, ...]]]:
        """Return ``None`` for non-JSON hints, ``(False, ())`` for non-dict JSON, else ``(True, keys)``."""
        try:
            expected = json.loads(schema_hint)
        except (TypeError, ValueError, json.JSONDecodeError):
            return None
        if not isinstance(expected, dict):
            return False, ()
        return True, tuple(expected.keys())

    @classmethod
    def _matches_schema(cls, parsed: dict, schema_hint: str) -> bool:
        """Validate required top-level keys from a JSON example schema hint."""
        spec = cls._schema_hint_keys(schema_hint)
        if spec is None:
            return True
        is_dict_schema, keys = spec
        if not is_dict_schema or not isinstance(parsed, dict):
            return False
        return all(key in parsed for key in keys)

    @staticmethod
    def _parsed_validation_error(
            parsed: Any,
            parsed_validator: Optional[Callable[[Any], Optional[str]]],
            ) -> Optional[str]:
        """Return one bounded semantic-contract error for gateway repair."""
        if parsed_validator is None:
            return None
        error = parsed_validator(parsed)
        if error is None:
            return None
        if not isinstance(error, str) or not error.strip():
            return "response failed semantic contract validation"
        return error.strip()[:500]

    # ── caching + cost ───────────────────────────────────────────────────────
    def _price(self, model: str, in_tok: int, out_tok: int, cached_in: int,
               pricing: dict) -> tuple[bool, float]:
        cached_in = max(0, min(int(cached_in or 0), in_tok))
        cached = cached_in > 0
        noncached_in = in_tok - cached_in
        cost = (noncached_in / 1e6) * float(pricing.get("in", 0.0)) \
            + (cached_in / 1e6) * float(pricing.get("cache", 0.0)) \
            + (out_tok / 1e6) * float(pricing.get("out", 0.0))
        return cached, round(cost, 8)

    def _estimate_cost(self, req: LLMRequest, pricing: dict) -> float:
        in_rate = float(pricing.get("in", 0.0))
        out_rate = float(pricing.get("out", 0.0))
        if in_rate == 0.0 and out_rate == 0.0:
            return 0.0
        # UTF-8 bytes are a conservative tokenizer-independent upper bound for
        # normal byte/BPE tokenizers. Include message framing and reserve a second
        # full call because invalid JSON may trigger one repair completion.
        prompt_bytes = (sum(len(m["content"].encode("utf-8")) for m in req.messages())
                        if req.evaluation is not None else
                        len(req.system.encode("utf-8")) + len(req.user.encode("utf-8")))
        in_tok = max(1, prompt_bytes + 256)
        one_call = (in_tok / 1e6) * in_rate + (max(0, req.max_tokens) / 1e6) * out_rate
        return one_call * 2

    def _cache_key(self, req: LLMRequest, provider: str, model: str) -> str:
        identity = {"t": req.tick, "a": req.agent_id, "p": req.purpose,
                    "m": model, "msgs": req.messages()}
        if req.evaluation is not None:
            context_identity = req.context
            if self.decision_policy and self.decision_policy["version"] == "bounded-economic-choice-v4":
                from agents.decision_references import normalize_references, BINDINGS_KEY
                context_identity = normalize_references(req.context, req.context.get(BINDINGS_KEY, []))
            identity.update({"contract": DECISIONS_CONTRACT, "evaluation": req.evaluation,
                             "provider": provider, "decision_policy": self.decision_policy,
                             "evaluation_route": req.evaluation_route,
                             "context_hash": decision_hash(context_identity),
                             "provider_config_hash": decision_hash(self.provider_configs.get(provider, {})),
                             "max_tokens": req.max_tokens,
                             "temperature": self._sampling_temperature("primary", req.temperature)})
        if self.config.get("llm", {}).get("research_sampling") is not None:
            identity["research_sampling"] = self.config["llm"]["research_sampling"]
            identity["research_provider"] = provider
        if semantics_version(self.config, default=2) >= 16:
            # Scripted contexts can have the same rendered text but distinct
            # random calls (e.g. two outlets after their desk agents die).
            # Bind that seed so durable reuse cannot collapse their evidence.
            identity["daily_random_seed"] = (req.context or {}).get("rng_seed")
        blob = json.dumps(identity, sort_keys=True)
        return hashlib.sha1(blob.encode(), usedforsecurity=False).hexdigest()

    @staticmethod
    def _event_payload_identity(payload_json: str | None) -> str:
        return event_payload_identity(payload_json)

    def _local_event_id_for_replay(self, source_event_id: int) -> int:
        """Translate a source SQLite event ID to the same logical local event."""
        return local_event_id_for_replay(
            self.replay_conn, self.store, self._replay_event_id_map, source_event_id)

    def _localize_replay_event_references(self, value):
        """Localize event provenance embedded in a recorded model response."""
        return localize_replay_event_references(value, self._local_event_id_for_replay)

    def sync_replay_retry_boundary(self, tick: int, *, phase: Optional[str] = None) -> None:
        """Restore retry-boundary spend & accounting in source order at its phase boundary."""
        if not self.replay or self.replay_conn is None:
            return
        from .replay_store import sync_replay_retry_boundary
        sync_replay_retry_boundary(self, int(tick), phase=phase)

    def _replay_lookup(
            self, cache_key: str, req: LLMRequest, schema_hint: str = "",
            parsed_transform: Optional[Callable[[Any], Any]] = None,
            parsed_validator: Optional[Callable[[Any], Optional[str]]] = None,
            alternate_keys: tuple[str, ...] = (),
            allowed_models: tuple[str, ...] = ()):
        return lookup_recorded_call(
            self, cache_key, req, schema_hint,
            parsed_transform, parsed_validator, alternate_keys,
            allowed_models=allowed_models)

    def clear_failed_active_tick_calls(self, active_tick: int) -> int:
        """Invalidate ONLY failed/unparseable llm_calls rows on an uncommitted active_tick.

        Non-destructively re-keys ``cache_key`` (``invalidated:<id>:<key>``) so
        durable lookup skips failed responses on retry while preserving
        immutable ``llm_calls`` spend accounting (Governor) and
        ``llm_attempts.llm_call_id`` provenance without FK violations.

        Preserves valid and repaired cached calls on the same tick and refuses
        to touch any committed historical tick (active_tick must be strictly >
        store.tick).
        """
        if active_tick is None or int(active_tick) <= int(self.store.tick):
            raise ValueError(
                "can only clear failed calls on an uncommitted active_tick > committed tick"
            )
        target_tick = int(active_tick)
        rows = self.store.query(
            "SELECT id, cache_key, response_json FROM llm_calls "
            "WHERE tick=? AND COALESCE(cache_key, '') NOT LIKE 'invalidated:%' ORDER BY id",
            (target_tick,),
        )
        invalid_attempt_call_ids: set[int] = set()
        try:
            has_attempts_table = self.store.query_one(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='llm_attempts'"
            ) is not None
            if has_attempts_table:
                for arow in self.store.query(
                    "SELECT llm_call_id FROM llm_attempts "
                    "WHERE tick=? AND llm_call_id IS NOT NULL "
                    "GROUP BY llm_call_id "
                    "HAVING SUM(CASE WHEN outcome='success' THEN 1 ELSE 0 END) = 0 "
                    "AND SUM(CASE WHEN outcome='invalid_json' OR error_type='ContractError' THEN 1 ELSE 0 END) > 0",
                    (target_tick,),
                ):
                    invalid_attempt_call_ids.add(int(arow["llm_call_id"]))
        except Exception:
            pass

        ids_to_invalidate: list[int] = []
        for row in rows:
            call_id = int(row["id"])
            raw = row["response_json"]
            try:
                resp = json.loads(raw) if raw else {}
            except (TypeError, ValueError):
                ids_to_invalidate.append(call_id)
                continue
            text = resp.get("text", "{}") if isinstance(resp, dict) else "{}"
            _, ok = self._parse(text)
            if not ok or call_id in invalid_attempt_call_ids:
                ids_to_invalidate.append(call_id)

        if ids_to_invalidate:
            placeholders = ",".join("?" for _ in ids_to_invalidate)
            self.store.execute(
                f"UPDATE llm_calls "
                f"SET cache_key = 'invalidated:' || id || ':' || COALESCE(cache_key, '') "
                f"WHERE id IN ({placeholders}) "
                f"AND COALESCE(cache_key, '') NOT LIKE 'invalidated:%'",
                tuple(ids_to_invalidate),
            )
        settled_max_call_id = int(
            self.store.scalar(
                "SELECT COALESCE(MAX(id), 0) FROM llm_calls WHERE tick=?",
                (target_tick,),
                default=0,
            )
            or 0
        )
        paused_phase = str(getattr(self.store, "next_phase", "") or "").strip().upper()
        self._tick_durable_keys.pop(target_tick, None)
        self.store.log_event(
            int(self.store.tick),
            "llm_retry_cleared",
            {
                "active_tick": target_tick,
                "cleared_count": len(ids_to_invalidate),
                "settled_max_call_id": settled_max_call_id,
                "resume_phase": paused_phase or None,
            },
            importance=2.0,
        )
        self.store.commit()
        return len(ids_to_invalidate)

    def _durable_lookup(
            self, cache_key: str, schema_hint: str = "",
            parsed_validator: Optional[Callable[[Any], Optional[str]]] = None,
            ) -> Optional[LLMResponse]:
        """Reuse a completed same-run call when an interrupted phase is retried."""
        row = self.store.query_one(
            "SELECT * FROM llm_calls WHERE cache_key=? ORDER BY id LIMIT 1",
            (cache_key,))
        if not row:
            return None
        resp = json.loads(row["response_json"]) if row["response_json"] else {}
        parsed, ok = self._parse(resp.get("text", "{}"))
        if ok and schema_hint:
            ok = self._matches_schema(parsed, schema_hint)
        if ok and self._parsed_validation_error(parsed, parsed_validator) is not None:
            ok = False
        if not ok:
            parsed = {"reasoning": "unparseable output; no-op",
                      "actions": [{"type": "do_nothing"}]}
        return LLMResponse(
            text=resp.get("text", ""), parsed=parsed,
            provider=row["provider"], model=row["model"],
            in_tokens=int(row["in_tokens"]), out_tokens=int(row["out_tokens"]),
            cost_usd=float(row["cost_usd"]), cached=bool(row["cached"]), ok=ok,
            call_id=int(row["id"]))

    def _log_replay_call(self, req: LLMRequest, cache_key: str, row) -> int:
        """Copy original accounting so governor stages and scheduling replay exactly."""
        level_before = self.governor.level()
        request_json = row["request_json"]
        copied_refs: list[tuple[str, str]] = []
        is_oracle = req.role == "oracle" or req.purpose in ("oracle", "oracle_plan")
        if request_json and f'"{PROMPT_REF_SENTINEL}"' in str(request_json):
            if not is_oracle and self._has_prompt_dedup_tables():
                copied_refs = copy_prompt_blobs_for_request(
                    self.replay_conn, self.store.conn, str(request_json),
                )
            elif self.replay_conn is not None:
                request_json = inflate_prompt_refs(
                    self.replay_conn, str(request_json), has_blob_table=True,
                )
        insert_kwargs: dict[str, Any] = dict(
            tick=req.tick, agent_id=req.agent_id, role=req.role,
            provider=row["provider"], model=row["model"], purpose=req.purpose,
            cache_key=row["cache_key"] or cache_key, request_json=request_json,
            response_json=row["response_json"], in_tokens=int(row["in_tokens"]),
            out_tokens=int(row["out_tokens"]), cached=int(row["cached"]),
            cost_usd=float(row["cost_usd"]), latency_ms=int(row["latency_ms"] or 0),
            created_at=row["created_at"] or self._datetime_cls().now(timezone.utc).isoformat(),
        )
        if self._has_cached_in_tokens_col():
            row_keys = row.keys() if hasattr(row, "keys") else ()
            if "cached_in_tokens" in row_keys:
                insert_kwargs["cached_in_tokens"] = max(0, int(row["cached_in_tokens"] or 0))
        call_id = self.store.insert("llm_calls", **insert_kwargs)
        if copied_refs:
            self.store.executemany(
                "INSERT OR REPLACE INTO prompt_blob_refs(llm_call_id, field_path, sha256) "
                "VALUES (?,?,?)",
                [(call_id, fp, digest) for fp, digest in copied_refs],
            )
        self.governor.record_cost(call_id, float(row["cost_usd"]), req.purpose)
        self._log_governor_transitions(req.tick, level_before)
        return call_id

    def _request_envelope_dict(
        self, req: LLMRequest, *, system: Any = None, user: Any = None
    ) -> dict[str, Any]:
        request: dict[str, Any] = {
            "system": req.system if system is None else system,
            "user": req.user if user is None else user,
            "context": req.context,
        }
        if req.evaluation is not None:
            request.update({
                "contract": DECISIONS_CONTRACT, "evaluation": req.evaluation,
                "evaluation_route": req.evaluation_route,
                "decision_policy": self.decision_policy,
            })
        return request

    def _encode_request_json(self, req: LLMRequest) -> str:
        """Byte-identical ``json.dumps(request)`` reusing cached pinned context sections."""
        ws = self._world_state
        if req.evaluation is not None or ws is None or not ws.valid or not isinstance(req.context, dict):
            return json.dumps(self._request_envelope_dict(req))
        sys_str = req.system
        sys_json = self._system_json_cache.get(sys_str)
        if sys_json is None:
            sys_json = json.dumps(sys_str)
            if len(self._system_json_cache) >= 32:
                del self._system_json_cache[next(iter(self._system_json_cache))]
            self._system_json_cache[sys_str] = sys_json
        pinned = ws.numeric_claims_cache
        dj_cache = ws.default_json_cache
        key_cache = self._key_json_cache
        ctx_parts: list[str] = []
        dumps = json.dumps
        for k, v in req.context.items():
            if type(k) is not str:
                return dumps({"system": req.system, "user": req.user, "context": req.context})
            kj = key_cache.get(k)
            if kj is None:
                kj = dumps(k)
                if len(key_cache) >= 256:
                    del key_cache[next(iter(key_cache))]
                key_cache[k] = kj
            if v is None:
                vj = "null"
            else:
                tv = type(v)
                if tv is int:
                    vj = str(v)
                elif tv is bool:
                    vj = "true" if v else "false"
                elif tv is list and not v:
                    vj = "[]"
                elif tv is dict and not v:
                    vj = "{}"
                else:
                    vid = id(v)
                    if vid in pinned:
                        vj = dj_cache.get(vid)
                        if vj is None:
                            vj = dumps(v)
                            dj_cache[vid] = vj
                    else:
                        vj = dumps(v)
            ctx_parts.append(f"{kj}: {vj}")
        return f'{{"system": {sys_json}, "user": {dumps(req.user)}, "context": {{{", ".join(ctx_parts)}}}}}'

    def _has_prompt_dedup_tables(self) -> bool:
        cached = getattr(self, "_prompt_dedup_tables_ok", None)
        if cached is None:
            cached = (
                self.store.query_one(
                    "SELECT 1 FROM sqlite_master WHERE type='table' AND name='prompt_blobs'"
                ) is not None
                and self.store.query_one(
                    "SELECT 1 FROM sqlite_master WHERE type='table' AND name='prompt_blob_refs'"
                ) is not None
            )
            self._prompt_dedup_tables_ok = cached
        return cached

    def _has_cached_in_tokens_col(self) -> bool:
        cached = getattr(self, "_cached_in_tokens_col_ok", None)
        if cached is None:
            cols = {str(r[1]) for r in self.store.query("PRAGMA table_info(llm_calls)")}
            cached = "cached_in_tokens" in cols
            self._cached_in_tokens_col_ok = cached
        return cached

    def _log_call(self, req: LLMRequest, provider: str, model: str, cache_key: str,
                  result, cost: float, cached: bool, latency_ms: int,
                  *, reservation: Optional[BudgetReservation] = None,
                  reservations: list[BudgetReservation] | tuple[BudgetReservation, ...] = ()) -> int:
        level_before = self.governor.level() if cost > 0.0 else 0
        blob_refs: list[tuple[str, str]] = []
        # Keep governed Oracle call envelopes inline so replay evidence, acceptance,
        # and campaign verifiers always inspect canonical string system/user prompts.
        is_oracle = req.role == "oracle" or req.purpose in ("oracle", "oracle_plan")
        request_json: str | None = None
        if self.prompt_dedup_enabled and not is_oracle and self._has_prompt_dedup_tables():
            dedup_fields: dict[str, Any] = {}
            for field_name, val in (("system", req.system), ("user", req.user)):
                if isinstance(val, str):
                    stored = store_prompt_blob(
                        self.store.conn, val,
                        min_chunk_length=self.prompt_dedup_min_chunk_length,
                    )
                    if isinstance(stored, dict) and PROMPT_REF_SENTINEL in stored:
                        dedup_fields[field_name] = stored
                        blob_refs.append((field_name, stored[PROMPT_REF_SENTINEL]))
            if dedup_fields:
                doc = self._request_envelope_dict(
                    req,
                    system=dedup_fields.get("system"),
                    user=dedup_fields.get("user"),
                )
                request_json = json.dumps(doc, ensure_ascii=False, separators=(",", ":"))
        if request_json is None:
            request_json = self._encode_request_json(req)
        safe_raw = (
            result.raw
            if provider == "scripted" and result.raw == {"scripted": True}
            else sanitize_provider_raw(result.raw)
        )
        insert_kwargs: dict[str, Any] = dict(
            tick=req.tick, agent_id=req.agent_id, role=req.role, provider=provider,
            model=model, purpose=req.purpose, cache_key=cache_key,
            request_json=request_json,
            response_json=json.dumps({"text": result.text, "raw": safe_raw,
                                      "cached_in_tokens": result.cached_in_tokens}),
            in_tokens=result.in_tokens, out_tokens=result.out_tokens, cached=1 if cached else 0,
            cost_usd=cost, latency_ms=latency_ms,
            created_at=self._datetime_cls().now(timezone.utc).isoformat(),
        )
        if self._has_cached_in_tokens_col():
            insert_kwargs["cached_in_tokens"] = max(0, int(result.cached_in_tokens or 0))
        call_id = self.store.insert("llm_calls", **insert_kwargs)
        if blob_refs:
            self.store.executemany(
                "INSERT OR REPLACE INTO prompt_blob_refs(llm_call_id, field_path, sha256) "
                "VALUES (?,?,?)",
                [(call_id, fp, digest) for fp, digest in blob_refs],
            )
        tick_seen = self._tick_durable_keys.get(int(req.tick))
        if tick_seen is not None:
            tick_seen.add(cache_key)
        all_reservations = list(reservations)
        if reservation is not None and reservation not in all_reservations:
            all_reservations.append(reservation)
        if all_reservations:
            self.governor.settle_reservations(all_reservations, call_id, cost, req.purpose)
        else:
            self.governor.record_cost(call_id, cost, req.purpose)
        # End-of-run narration is an operational artifact: meter it against the
        # hard cap, but do not append simulated-world degradation events after
        # the final tick. Replay intentionally regenerates reports via the
        # deterministic engine fallback without dispatching a provider.
        if req.purpose not in REPLAY_OPERATIONAL_PURPOSES and cost > 0.0:
            self._log_governor_transitions(req.tick, level_before)
        return call_id

    def _log_governor_transitions(self, tick: int, level_before: int) -> None:
        """Persist every newly crossed budget stage for UI visibility and replay."""
        level_after = self.governor.level()
        for level in range(level_before + 1, level_after + 1):
            threshold = (self.governor.thresholds[level - 1]
                         if level <= len(self.governor.thresholds) else 1.0)
            self.store.log_event(tick, "budget_degradation", {
                "from_level": level - 1,
                "to_level": level,
                "threshold": threshold,
                "world_fraction": round(
                    self.governor.world_spend() / self.governor.world_budget, 6),
                "conversation_pairs": self.governor.conversation_pairs(),
                "cadence_multiplier": self.governor.cadence_multiplier(),
                "citizens_enabled": self.governor.citizens_enabled(),
                "paused": self.governor.should_pause(),
            }, phase="LLM", importance=3.0)
