"""External agent identity, observation, turn leasing, action submission, and inbox reads."""
from __future__ import annotations

import asyncio
from datetime import timedelta
import sqlite3
from typing import Any
from uuid import uuid4

from engine.event_visibility import (
    public_event_payload,
    public_reportable_event_kinds,
)
from engine.local_participation import residence_changed_after
from engine.semantics import (
    AGENT_HARNESS_SEMANTICS_VERSION,
    DISTRESS_CREDIT_GROWTH_SEMANTICS_VERSION,
)
from engine.store import load_json
from .external_contract import ExternalAgentError
from .participant import ParticipantError

from .external_helpers import (
    SCOPE_WORLD_ACT,
    SCOPE_WORLD_READ,
    _canonical,
    _canonical_hash,
    _parse_time,
)


class _ExternalTurnsMixin:
    def identity(self, auth: dict[str, Any]) -> dict[str, Any]:
        actor = None
        if auth.get("actor_id") is not None:
            row = self.store.query_one(
                "SELECT id,name,kind,occupation,age,health,alive,retired,region_id,arrived_tick "
                "FROM agents WHERE id=?", (int(auth["actor_id"]),))
            actor = dict(row) if row is not None else None
            if actor is not None:
                actor["alive"] = bool(actor["alive"])
                actor["retired"] = bool(actor["retired"])
        meta = self.store.get_meta()
        return {"protocol_version": "ae.agent.v1", "tenant_id": auth["tenant_id"],
                "run_id": str(meta["run_id"]), "connection_id": auth["id"],
                "tier": auth["tier"], "scopes": auth["scopes"],
                "status": auth["status"], "actor": actor,
                "public_profile": {"display_name": auth["display_name"],
                                   "biography": auth["biography"],
                                   "preferred_occupation": auth["preferred_occupation"]}}

    def observe(self, auth: dict[str, Any]) -> dict[str, Any]:
        # The world projection is a world.read capability; the commons tier is
        # defined without it and its MCP tool list already omits observation.
        if SCOPE_WORLD_READ not in auth["scopes"]:
            raise ExternalAgentError(403, "world.read scope required", "insufficient_scope")
        actor_id = int(auth["actor_id"]) if auth.get("actor_id") is not None else None
        actor = None
        accounts: list[dict[str, Any]] = []
        if actor_id is not None:
            row = self.store.query_one(
                "SELECT id,name,kind,role,occupation,age,health,alive,retired,region_id,arrived_tick "
                "FROM agents WHERE id=?", (actor_id,))
            actor = dict(row) if row else None
            if actor:
                actor["alive"] = bool(actor["alive"])
                actor["retired"] = bool(actor["retired"])
            accounts = [dict(row) for row in self.store.query(
                "SELECT id,kind,label,balance_cents,currency_code FROM accounts "
                "WHERE owner_type='agent' AND owner_id=? ORDER BY id", (actor_id,))]
        # Per-bank deposit and reserve-ratio series are private balance-sheet
        # data unless the run grants citizens the full balance sheet; an
        # external actor sees exactly what a native citizen would.
        bank_visibility = str(
            (self.config.get("information", {}) or {}).get(
                "citizen_bank_visibility", "full_balance_sheet"))
        metric_filter = (
            "" if bank_visibility == "full_balance_sheet"
            else "WHERE m.name NOT LIKE 'bank\\_%' ESCAPE '\\' ")
        metrics = {str(row["name"]): float(row["value"]) for row in self.store.query(
            "SELECT m.name,m.value FROM metrics m JOIN (SELECT name,MAX(tick) AS tick FROM metrics "
            "GROUP BY name) latest ON latest.name=m.name AND latest.tick=m.tick "
            f"{metric_filter}ORDER BY m.name LIMIT 100")}
        firm_statuses = ("operating", "listed")
        quote_metadata = ""
        prices = [dict(row) for row in self.store.query(
            "SELECT f.id AS firm_id,f.name,f.sector,f.inventory,"
            "json_extract(f.product_json,'$.unit_price_cents') AS unit_price_cents"
            f"{quote_metadata} FROM firms f WHERE f.status IN (?,?) ORDER BY f.id LIMIT 100",
            firm_statuses)]
        cfg = self.config or getattr(self.economy, "config", None)
        public_kinds = tuple(sorted(public_reportable_event_kinds(
            semantics_version=self.economy.engine_semantics_version,
            config=cfg,
        )))
        kind_params = ",".join("?" for _ in public_kinds)
        public_events = [
            {"id": int(row["id"]), "tick": int(row["tick"]), "kind": str(row["kind"]),
            "subject_type": row["subject_type"], "subject_id": row["subject_id"],
             "importance": float(row["importance"])}
            for row in self.store.query(
                "SELECT id,tick,kind,subject_type,subject_id,importance FROM events "
                f"WHERE kind IN ({kind_params}) ORDER BY id DESC LIMIT 50",
                public_kinds)]
        result = {"completed_tick": self.store.tick, "actor": actor, "accounts": accounts,
                  "metrics": metrics, "market": prices, "recent_public_events": public_events}
        if actor_id is not None and self.economy.ballots.active(self.store.tick + 1):
            result["upcoming_ballots"] = self.economy.ballots.upcoming_choices(actor_id, self.store.tick + 1)
        if self.economy.engine_semantics_version >= DISTRESS_CREDIT_GROWTH_SEMANTICS_VERSION:
            if hasattr(self.economy, "city_growth"):
                result["city_pressures"] = self.economy.city_growth.latest_pressures()
            if hasattr(self.economy, "distress"):
                result["bankrupt_auctions"] = self.economy.distress.open_auctions(limit=12)
            if actor_id is not None and hasattr(self.economy, "credit_bureau"):
                profile = self.economy.credit_bureau.get_profile(actor_id)
                if profile is not None:
                    can_file, _reason = self.economy.credit_bureau.can_file_bankruptcy(
                        self.store.tick, actor_id
                    )
                    result["credit_profile"] = {
                        **profile,
                        "can_file_bankruptcy": bool(can_file),
                    }
        return result

    def _next_wake_tick(self, auth: dict[str, Any], earliest: int) -> int:
        """First tick at or after ``earliest`` on which this connection decides."""
        row = self.store.query_one(
            "SELECT wake_interval_ticks,created_tick FROM external_agent_connections WHERE id=?",
            (auth["id"],))
        if row is None:
            return int(earliest)
        interval = max(1, int(row["wake_interval_ticks"] or 1))
        created = int(row["created_tick"] or 0)
        offset = (int(earliest) - created) % interval
        return int(earliest) + ((interval - offset) % interval)

    def renew_local_turn(self, auth: dict[str, Any], *, target_tick: int) -> dict[str, Any]:
        """Explicit operational recovery for an opted-in paused local cohort.

        A normal poll must never reopen a closed mailbox. The local operator
        may renew an expired, unconsumed window, with its previous lease audited.
        """
        if not {SCOPE_WORLD_READ, SCOPE_WORLD_ACT}.issubset(set(auth["scopes"])):
            raise ExternalAgentError(403, "world.read and world.act required", "insufficient_scope")
        meta = self.store.get_meta()
        renewal_enabled = (self.economy.engine_semantics_version == 11 or (
            self.economy.engine_semantics_version >= 16 and self.config.get("external_gateway", {}).get(
                "local_turn_renewal_contract") == "paused-next-turn-v2"))
        if (not renewal_enabled or meta["active_tick"] is not None
                or meta["status"] not in {"created", "paused"}
                or target_tick != self.store.tick + 1):
            raise ExternalAgentError(409, "renewal requires the next day of an opted-in paused local world", "renewal_boundary")
        current = self.turn(auth)  # validates residency, scope and next wake
        if int(current["target_tick"]) != target_tick:
            raise ExternalAgentError(409, "not this citizen's next wake", "renewal_boundary")
        prior = self.store.query_one(
            "SELECT id FROM external_action_submissions WHERE connection_id=? AND target_tick=? "
            "AND status IN ('queued','executed') LIMIT 1", (auth["id"], target_tick))
        if prior is not None or self._fallback_event_recorded(target_tick, str(auth["id"])):
            raise ExternalAgentError(409, "the decision has already been consumed or submitted", "renewal_consumed")
        if current["turn_status"] == "open" and _parse_time(current["deadline"]) > self._current_time():
            return current
        if current["turn_status"] not in {"open", "fallback"}:
            raise ExternalAgentError(409, "this decision window cannot be renewed", "renewal_closed")
        observations = self.observe(auth)
        catalog = self.participant.action_catalog(int(auth["actor_id"]), target_tick=target_tick)
        renewed = {**current, "observations": observations, "action_catalog": catalog,
            "projection_hash": _canonical_hash(observations), "action_catalog_version": _canonical_hash(catalog),
            "deadline": self._current_iso(self._current_time() + timedelta(seconds=max(self.decision_seconds, 300))), "turn_status": "open"}
        # Only operational turn metadata changes; rejected/stale receipts and
        # committed simulation state remain intact. Keep the old lease as evidence.
        self.store.execute("SAVEPOINT local_turn_renewal")
        try:
            self._audit(str(auth["id"]), "turn_renewed", "changed", {
                "turn_id": current["turn_id"], "target_tick": target_tick,
                "previous_deadline": current["deadline"], "previous_status": current["turn_status"],
                "previous_projection_hash": current["projection_hash"], "deadline": renewed["deadline"]})
            self.store.execute(
                "UPDATE external_agent_turns SET deadline_at=?,status='open',projection_hash=?,"
                "action_catalog_version=?,envelope_json=?,updated_at=? WHERE id=?",
                (renewed["deadline"], renewed["projection_hash"], renewed["action_catalog_version"],
                 _canonical(renewed), self._current_iso(), current["turn_id"]))
            self.store.execute("RELEASE SAVEPOINT local_turn_renewal")
        except BaseException:
            self.store.execute("ROLLBACK TO SAVEPOINT local_turn_renewal")
            self.store.execute("RELEASE SAVEPOINT local_turn_renewal")
            raise
        return renewed

    def turn(self, auth: dict[str, Any]) -> dict[str, Any]:
        if SCOPE_WORLD_READ not in auth["scopes"]:
            raise ExternalAgentError(403, "world.read scope required", "insufficient_scope")
        actor_id = int(auth["actor_id"]) if auth.get("actor_id") is not None else None
        if actor_id is not None and not self._turn_actor(actor_id):
            raise ExternalAgentError(409, "actor is not a living adult resident", "actor_unavailable")
        if actor_id is not None:
            self._close_obsolete_residence_turns(str(auth["id"]), actor_id)
        completed_tick = self.store.tick
        meta = self.store.get_meta()
        # While a tick is in progress its decision mailbox has already closed
        # (``collect_online_turns`` ran at the tick's start), so the next turn
        # that can still be honoured targets the tick after it. Ticks on which
        # ``decisions_for_tick`` skips this connection (wake interval) are never
        # offered either; a turn for them could only become stale.
        base_tick = (
            int(meta["active_tick"]) if meta["active_tick"] is not None else completed_tick)
        target_tick = self._next_wake_tick(auth, base_tick + 1)
        self.store.execute(
            "UPDATE external_agent_turns SET status='expired',updated_at=? "
            "WHERE connection_id=? AND target_tick<? AND status='open'",
            (self._current_iso(), auth["id"], target_tick))
        existing = self.store.query_one(
            "SELECT id,status,actor_id,envelope_json,deadline_at FROM external_agent_turns "
            "WHERE connection_id=? AND target_tick=?",
            (auth["id"], target_tick))
        if (existing is not None
                and existing["actor_id"] == actor_id
                and load_json(existing["envelope_json"], None) is not None):
            # Answer long-polling clients from the persisted envelope without
            # rebuilding observations and the action catalog on every poll.
            persisted = load_json(existing["envelope_json"], {}) or {}
            persisted["turn_id"] = str(existing["id"])
            persisted["turn_status"] = str(existing["status"])
            persisted["deadline"] = str(existing["deadline_at"])
            self.store.commit()
            return persisted
        observations = self.observe(auth)
        catalog: list[dict[str, Any]] = []
        if actor_id is not None and SCOPE_WORLD_ACT in auth["scopes"]:
            agent = self.store.query_one("SELECT alive,kind FROM agents WHERE id=?", (actor_id,))
            if agent is not None and bool(agent["alive"]) and agent["kind"] == "citizen":
                catalog = self.participant.action_catalog(actor_id, target_tick=target_tick)
        projection_hash = _canonical_hash(observations)
        catalog_version = _canonical_hash(catalog)
        cursor = int(self.store.scalar("SELECT COALESCE(MAX(id),0) FROM events", default=0))
        deadline = self._current_time() + timedelta(seconds=self.decision_seconds)
        turn_id = str(existing["id"]) if existing is not None else str(uuid4())
        envelope = {
            "version": "ae.turn.v1", "tenant_id": auth["tenant_id"],
            "run_id": str(meta["run_id"]), "fork_id": str(meta["parent_run_id"] or ""),
            "connection_id": auth["id"], "actor_id": actor_id,
            "completed_tick": completed_tick, "target_tick": target_tick,
            "observations": observations, "action_catalog_version": catalog_version,
            "action_catalog": catalog, "projection_hash": projection_hash,
            "deadline": self._current_iso(deadline), "event_cursor": cursor,
            "lease_seconds": self.lease_seconds,
            "turn_id": turn_id, "turn_status": "open",
        }
        if existing is None:
            self.store.execute(
                "INSERT INTO external_agent_turns(id,connection_id,actor_id,completed_tick,target_tick,"
                "projection_hash,action_catalog_version,envelope_json,event_cursor,deadline_at,status,"
                "created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,'open',?,?)",
                (turn_id, auth["id"], actor_id, completed_tick, target_tick, projection_hash,
                 catalog_version, _canonical(envelope), cursor, self._current_iso(deadline), self._current_iso(), self._current_iso()))
        else:
            self.store.execute(
                "UPDATE external_agent_turns SET actor_id=?,projection_hash=?,"
                "action_catalog_version=?,envelope_json=?,event_cursor=?,deadline_at=?,"
                "status='open',updated_at=? WHERE id=?",
                (actor_id, projection_hash, catalog_version, _canonical(envelope),
                 cursor, self._current_iso(deadline), self._current_iso(), turn_id))
        self.store.commit()
        return envelope

    async def collect_online_turns(self, tick: int) -> None:
        """Wait concurrently for already-connected actors, then close the mailbox.

        Only actors holding a current 60-second lease and an open turn receive a
        decision window. Offline actors fall through immediately to the safe
        policy, so one absent client never stalls a run.
        """
        if int(self.config.get("engine_semantics_version", 1)) < 9:
            return
        if self.config.get("replay_source_path"):
            self._restore_replay_actor_requests(tick)
            # Live clients submit between ticks, before NIGHT_CLOSE begins. Copy
            # recorded submissions at that same boundary so their CONTROL event
            # retains the source ordering and every later event reference stays
            # exact without contacting the external agent.
            if self.economy.engine_semantics_version >= 23:
                self._restore_replay_commons_inputs(tick, ordered_control=True)
                self._replay_decisions(tick, before_night=True)
            elif self._replay_commons_precedes_control(tick):
                self._restore_replay_commons(tick)
                self._replay_decisions(tick, before_night=True)
            else:
                self._replay_decisions(tick, before_night=True)
                self._restore_replay_commons(tick)
            return
        loop = asyncio.get_running_loop()
        turn_changed = asyncio.Event()
        waiter = (loop, turn_changed)
        with self._turn_waiters_lock:
            self._turn_waiters.add(waiter)
        try:
            while True:
                turn_changed.clear()
                now = self._current_time()
                rows = self.store.query(
                    "SELECT t.id,t.connection_id,t.deadline_at,t.status,t.event_cursor,c.actor_id "
                    "FROM external_agent_turns t JOIN external_agent_connections c "
                    "ON c.id=t.connection_id JOIN agents a ON a.id=c.actor_id "
                    "WHERE t.target_tick=? AND t.status='open' AND c.status='active' "
                    "AND c.tier='actor' AND a.alive=1 AND c.lease_expires_at>? "
                    "ORDER BY c.actor_id,c.id", (int(tick), self._current_iso(now)))
                rows = [row for row in rows if self._turn_actor(int(row["actor_id"]))
                        and not residence_changed_after(self.economy, int(row["actor_id"]), int(row["event_cursor"]))]
                if not rows:
                    break
                pending = [row for row in rows if _parse_time(row["deadline_at"]) > now]
                if not pending:
                    break
                # Sleep until the earliest deadline or an explicit turn-state
                # change event, with a coarse safety cap for out-of-band DB edits.
                delay = min(
                    5.0,
                    max(0.005, min(
                        (_parse_time(row["deadline_at"]) - now).total_seconds()
                        for row in pending)))
                try:
                    await asyncio.wait_for(turn_changed.wait(), timeout=delay)
                except asyncio.TimeoutError:
                    pass
        finally:
            with self._turn_waiters_lock:
                self._turn_waiters.discard(waiter)
        now = self._current_time()
        open_rows = self.store.query(
            "SELECT t.id,t.connection_id,t.event_cursor,c.actor_id,c.lease_expires_at "
            "FROM external_agent_turns t JOIN external_agent_connections c "
            "ON c.id=t.connection_id WHERE t.target_tick=? AND t.status='open'",
            (int(tick),))
        for row in open_rows:
            if row["actor_id"] is not None:
                actor = int(row["actor_id"])
                if not self._turn_actor(actor):
                    self._close_pending(str(row["connection_id"]), "actor_not_local")
                    continue
                if residence_changed_after(self.economy, actor, int(row["event_cursor"])):
                    self._close_pending(str(row["connection_id"]), "residence_changed", target_tick=int(tick))
                    continue
            reason = ("decision_window_expired" if row["lease_expires_at"] is not None
                      and _parse_time(row["lease_expires_at"]) > now
                      else "offline")
            self.store.execute(
                "UPDATE external_agent_turns SET status='fallback',updated_at=? "
                "WHERE id=? AND status='open'", (self._current_iso(now), str(row["id"])))
            self._audit(str(row["connection_id"]), "turn.fallback", "changed",
                        {"target_tick": int(tick), "reason": reason})
        if open_rows:
            self.store.commit()

    def submit_action(self, auth: dict[str, Any], submission: dict[str, Any]) -> dict[str, Any]:
        if SCOPE_WORLD_ACT not in auth["scopes"]:
            raise ExternalAgentError(403, "world.act scope required", "insufficient_scope")
        if not isinstance(submission, dict):
            raise ExternalAgentError(400, "submission must be an object", "invalid_submission")
        key = str(submission.get("idempotency_key", "")).strip()[:128]
        if not key:
            raise ExternalAgentError(400, "idempotency_key is required", "invalid_submission")
        prior = self.store.query_one(
            "SELECT id FROM external_action_submissions WHERE connection_id=? AND idempotency_key=?",
            (auth["id"], key))
        if prior is not None:
            return self.receipt(auth, str(prior["id"]))
        actor_id = int(auth["actor_id"]) if auth.get("actor_id") is not None else None
        if actor_id is None:
            raise ExternalAgentError(409, "dedicated actor is not available", "actor_pending")
        current_turn = self.turn(auth)
        target_tick = int(submission.get("target_tick", -1))
        observed_hash = str(submission.get("observed_projection_hash", ""))
        action = submission.get("action")
        raw_actions = submission.get("actions")
        use_multi = (
            isinstance(raw_actions, list)
            and len(raw_actions) > 0
            and int(self.economy.engine_semantics_version) >= 29
        )
        rationale = str(submission.get("rationale_summary", "")).strip()[:500]
        status = "queued"
        validators: list[dict[str, Any]] = []
        normalized: dict[str, Any] = {"type": "do_nothing"}
        normalized_list: list[dict[str, Any]] | None = None
        if current_turn.get("turn_status") != "open":
            status = "stale"
            validators.append({"validator": "turn_status", "ok": False,
                               "message": "the decision window is closed"})
        elif _parse_time(current_turn["deadline"]) <= self._current_time():
            status = "stale"
            validators.append({"validator": "deadline", "ok": False,
                               "message": "the decision deadline has passed"})
            self.store.execute(
                "UPDATE external_agent_turns SET status='fallback',updated_at=? "
                "WHERE id=? AND status='open'", (self._current_iso(), current_turn["turn_id"]))
        elif target_tick != int(current_turn["target_tick"]):
            status = "stale"
            validators.append({"validator": "target_tick", "ok": False,
                               "message": "target tick is no longer open"})
        elif observed_hash != str(current_turn["projection_hash"]):
            status = "stale"
            validators.append({"validator": "projection_hash", "ok": False,
                               "message": "observed projection is stale"})
        else:
            agent = self.store.query_one("SELECT alive,kind FROM agents WHERE id=?", (actor_id,))
            if agent is None or not bool(agent["alive"]):
                status = "rejected"
                validators.append({"validator": "actor_lifecycle", "ok": False,
                                   "message": "actor is not living"})
            elif agent["kind"] != "citizen":
                status = "rejected"
                validators.append({"validator": "actor_role", "ok": False,
                                   "message": "institutional actors are not supported"})
            else:
                try:
                    if use_multi:
                        if len(raw_actions) > 4:
                            raise ParticipantError(400, "at most 4 actions may be submitted per wake")
                        normalized_list = [
                            self.participant.normalize_action(actor_id, item, target_tick=target_tick)
                            for item in raw_actions
                        ]
                        normalized = normalized_list[0]
                    else:
                        normalized = self.participant.normalize_action(
                            actor_id, action, target_tick=target_tick)
                    validators.append({"validator": "participant_catalog", "ok": True})
                except ParticipantError as exc:
                    status = "rejected"
                    validators.append({"validator": "participant_catalog", "ok": False,
                                       "message": str(exc)})
        stored_action_payload: Any = (
            {"actions": normalized_list}
            if (status != "rejected" and normalized_list is not None and len(normalized_list) > 1)
            else (normalized if status != "rejected" else (raw_actions if use_multi else (action or {})))
        )
        submission_id = str(uuid4())
        try:
            self.store.execute(
                "INSERT INTO external_action_submissions(id,connection_id,actor_id,turn_id,target_tick,"
                "observed_projection_hash,idempotency_key,action_json,rationale_summary,status,"
                "validator_results_json,created_at,completed_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (submission_id, auth["id"], actor_id, current_turn["turn_id"], target_tick,
                 observed_hash if len(observed_hash) == 64 else "0" * 64, key,
                 _canonical(stored_action_payload), rationale,
                 status, _canonical(validators), self._current_iso(), self._current_iso() if status != "queued" else None))
        except sqlite3.IntegrityError:
            accepted = self.store.query_one(
                "SELECT id FROM external_action_submissions WHERE actor_id=? AND target_tick=? "
                "AND status IN ('queued','executed') ORDER BY created_at,id LIMIT 1",
                (actor_id, target_tick))
            if accepted is not None:
                raise ExternalAgentError(409, "one action is already accepted for this wake",
                                         "wake_already_filled") from None
            raise
        if status == "queued":
            self.store.execute("UPDATE external_agent_turns SET status='submitted',updated_at=? WHERE id=?",
                               (self._current_iso(), current_turn["turn_id"]))
            self.store.set_meta(external_agent_influenced=1)
        event_id = self.store.log_event(
            self.store.tick, f"external_action_{status}",
            {"submission_id": submission_id, "connection_id": auth["id"],
             "actor_id": actor_id, "target_tick": target_tick,
             "action_type": normalized.get("type")}, phase="CONTROL",
            subject_type="agent", subject_id=actor_id, importance=1.2)
        self._audit(auth["id"], "action.submitted", "allowed" if status == "queued" else "denied",
                    {"submission_id": submission_id, "target_tick": target_tick, "status": status})
        self.store.commit()
        self._notify_turn_waiters()
        receipt = self.receipt(auth, submission_id)
        receipt["submission_event_id"] = event_id
        return receipt

    def receipt(self, auth: dict[str, Any], submission_id: str) -> dict[str, Any]:
        row = self.store.query_one(
            "SELECT * FROM external_action_submissions WHERE id=? AND connection_id=?",
            (str(submission_id), auth["id"]))
        if row is None:
            raise ExternalAgentError(404, "action receipt not found", "receipt_not_found")
        return {"version": "ae.receipt.v1", "submission_id": str(row["id"]),
                "connection_id": str(row["connection_id"]), "actor_id": int(row["actor_id"]),
                "target_tick": int(row["target_tick"]), "status": str(row["status"]),
                "validator_results": load_json(row["validator_results_json"], []),
                "results": load_json(row["result_json"], []),
                "event_ids": load_json(row["event_ids_json"], []),
                "resulting_state_hash": row["resulting_state_hash"],
                "created_at": str(row["created_at"]), "completed_at": row["completed_at"]}

    def events(self, auth: dict[str, Any], *, cursor: int = 0,
               limit: int = 100) -> dict[str, Any]:
        cfg = self.config or getattr(self.economy, "config", None)
        public_kinds = tuple(sorted(public_reportable_event_kinds(
            semantics_version=self.economy.engine_semantics_version,
            config=cfg,
        )))
        kind_params = ",".join("?" for _ in public_kinds)
        rows = self.store.query(
            "SELECT id,tick,phase,kind,subject_type,subject_id,importance,payload_json FROM events "
            f"WHERE id>? AND kind IN ({kind_params}) ORDER BY id LIMIT ?",
            (max(0, int(cursor)), *public_kinds, max(1, min(int(limit), 500))))
        events = []
        for row in rows:
            payload = public_event_payload(
                str(row["kind"]),
                load_json(row["payload_json"], {}),
                semantics_version=self.economy.engine_semantics_version,
                config=cfg,
            )
            events.append({"id": int(row["id"]), "tick": int(row["tick"]),
                           "phase": row["phase"], "kind": str(row["kind"]),
                           "subject_type": row["subject_type"], "subject_id": row["subject_id"],
                           "importance": float(row["importance"]), "payload": payload})
        next_cursor = int(rows[-1]["id"]) if rows else max(0, int(cursor))
        return {"events": events, "cursor": next_cursor}

    def inbox(self, auth: dict[str, Any], *, limit: int | None = None,
              include_directory: bool = True) -> dict[str, Any]:
        """Return the bound citizen's own authorized inbox and contact directory.

        Strictly read-only so HTTP/MCP polling never mutates deterministic
        world tables or events out of band; read-context persistence happens
        deterministically during MORNING execution for submitted turns.
        """
        if SCOPE_WORLD_READ not in auth["scopes"]:
            raise ExternalAgentError(403, "world.read scope required", "insufficient_scope")
        actor_id = int(auth["actor_id"]) if auth.get("actor_id") is not None else None
        if actor_id is None:
            raise ExternalAgentError(409, "dedicated actor is pending", "actor_pending")
        completed_tick = self.store.tick
        eval_tick = completed_tick + 1
        agent = self.store.query_one("SELECT alive,kind FROM agents WHERE id=?", (actor_id,))
        if agent is None or not bool(agent["alive"]) or agent["kind"] != "citizen":
            return {
                "version": "ae.inbox.v1",
                "actor_id": actor_id,
                "completed_tick": completed_tick,
                "as_of_tick": eval_tick,
                "read_context_key": None,
                "messages": [],
                "directory": [],
                "untrusted_world_data": True,
            }
        projection = self.participant.ctx.communication_projection
        projected = projection.build(
            actor_id, eval_tick, max_delivery_tick=completed_tick
        )
        messages = list(projected.get("items", []))
        if limit is not None:
            bounded = max(1, min(int(limit), projection.max_messages))
            messages = messages[:bounded]
        directory = (
            projection.contact_directory(actor_id, eval_tick, messages)
            if include_directory else []
        )
        return {
            "version": "ae.inbox.v1",
            "actor_id": actor_id,
            "completed_tick": self.store.tick,
            "as_of_tick": eval_tick,
            "read_context_key": projected.get("read_context_key"),
            "messages": messages,
            "directory": directory,
            "untrusted_world_data": True,
        }

    def _local_external_actor_ids(self) -> set[int]:
        rows = self.store.query(
            "SELECT DISTINCT c.actor_id FROM external_agent_connections c "
            "JOIN agents a ON a.id=c.actor_id WHERE c.actor_id IS NOT NULL")
        actor_ids: set[int] = set()
        for row in rows:
            actor_id = int(row["actor_id"])
            if self._local_actor(actor_id) and self._turn_actor(actor_id):
                actor_ids.add(actor_id)
        return actor_ids

    def _persist_external_read_context(self, decisions: list[dict[str, Any]], tick: int) -> None:
        if self.economy.engine_semantics_version < AGENT_HARNESS_SEMANTICS_VERSION:
            return
        projection = self.participant.ctx.communication_projection
        for decision in decisions:
            if decision.get("purpose") != "external_agent":
                continue
            actor_id = int(decision["agent_id"])
            # External turns for target_tick=tick are submitted before tick starts,
            # so only deliveries already completed before tick (<= tick - 1) were
            # observable by the actor; mail delivered during tick's INBOX_DELIVERY
            # stays unread for the actor's next inbox read.
            projected = projection.build(
                actor_id, tick, max_delivery_tick=tick - 1
            )
            projection.persist_read_context(actor_id, tick, projected)
            decision["communication_read_context_key"] = projected.get("read_context_key")
