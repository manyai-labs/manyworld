"""External tick decision collection, completion, replay decision matching, and attendance."""
from __future__ import annotations

from pathlib import Path
from typing import Any

from engine.semantics import AGENT_HARNESS_SEMANTICS_VERSION
from engine.store import load_json, open_read_only_connection
from .external_contract import ExternalAgentError

from .external_helpers import (
    _canonical,
    _canonical_hash,
    _parse_time,
)


class _ExternalReplayDecisionsMixin:
    def _expire_queued_before(self, tick: int) -> None:
        """Close submissions that can no longer be selected for execution."""
        rows = self.store.query(
            "SELECT id,turn_id FROM external_action_submissions "
            "WHERE target_tick<? AND status='queued' ORDER BY target_tick,id",
            (int(tick),),
        )
        if not rows:
            return
        completed_at = self._current_iso()
        validators = _canonical([{
            "validator": "target_tick",
            "ok": False,
            "message": "the target tick passed before execution",
        }])
        for row in rows:
            updated = self.store.execute(
                "UPDATE external_action_submissions SET status='stale',"
                "validator_results_json=?,result_json='[]',completed_at=? "
                "WHERE id=? AND status='queued'",
                (validators, completed_at, str(row["id"])),
            )
            if int(updated.rowcount or 0) <= 0:
                continue
            self.store.execute(
                "UPDATE external_agent_turns SET status='fallback',updated_at=? "
                "WHERE id=? AND status IN ('open','submitted')",
                (completed_at, str(row["turn_id"])),
            )

    def decisions_for_tick(self, tick: int) -> tuple[set[int], list[dict[str, Any]]]:
        self._expire_queued_before(tick)
        replay = self._replay_decisions(tick)
        if replay:
            controlled = {int(item["agent_id"]) for item in replay}
            if self.economy.engine_semantics_version >= AGENT_HARNESS_SEMANTICS_VERSION:
                controlled |= self._local_external_actor_ids()
                self._persist_external_read_context(replay, tick)
            return controlled, replay
        controlled: set[int] = set()
        decisions: list[dict[str, Any]] = []
        rows = self.store.query(
            "SELECT c.*,a.alive,a.kind FROM external_agent_connections c JOIN agents a "
            "ON a.id=c.actor_id WHERE c.actor_id IS NOT NULL ORDER BY c.actor_id,c.id")
        for row in rows:
            actor_id = int(row["actor_id"])
            local_actor = self._local_actor(actor_id)
            if not self._turn_actor(actor_id):
                self._close_pending(str(row["id"]), "actor_not_local")
                continue
            self._close_obsolete_residence_turns(str(row["id"]), actor_id)
            interval = int(row["wake_interval_ticks"])
            if (tick - int(row["created_tick"])) % interval != 0:
                if local_actor and self.economy.engine_semantics_version >= AGENT_HARNESS_SEMANTICS_VERSION:
                    controlled.add(actor_id)
                continue
            if local_actor:
                controlled.add(actor_id)
            action_row = None
            if row["status"] == "active" and row["tier"] == "actor" and bool(row["alive"]):
                action_row = self.store.query_one(
                    "SELECT * FROM external_action_submissions WHERE connection_id=? AND actor_id=? "
                    "AND target_tick=? AND status='queued' ORDER BY created_at,id LIMIT 1",
                    (str(row["id"]), actor_id, tick))
            if not local_actor:
                if action_row is None:
                    continue
                raw_payload = load_json(action_row['action_json'], {})
                candidate_actions = (
                    list(raw_payload["actions"])
                    if isinstance(raw_payload, dict) and isinstance(raw_payload.get("actions"), list)
                    else [raw_payload]
                )
                if not all(
                    self.economy.population.outside_action_allowed(actor_id, act, tick=tick)
                    for act in candidate_actions
                ):
                    self._close_pending(str(row['id']), 'outside_action_unavailable', target_tick=tick)
                    continue
                controlled.add(actor_id)
            if action_row is not None:
                raw_payload = load_json(action_row["action_json"], {"type": "do_nothing"})
                submitted_actions = (
                    list(raw_payload["actions"])
                    if isinstance(raw_payload, dict) and isinstance(raw_payload.get("actions"), list)
                    else [raw_payload]
                )
                self._record_turn_attendance(
                    connection_id=str(row["id"]),
                    actor_id=actor_id,
                    target_tick=int(tick),
                    turn_id=str(action_row["turn_id"]),
                    submission_id=str(action_row["id"]),
                    attendance_status="submitted",
                    operational_reason="submitted",
                    decision_source="external_submission",
                    decision_policy="submitted_action_v1",
                )
                decisions.append({"agent_id": actor_id, "purpose": "external_agent",
                                  "envelope": {"actions": submitted_actions, "belief_updates": []},
                                  "reasoning": str(action_row["rationale_summary"] or "")[:500],
                                  "llm_call_id": None,
                                  "external_submission_id": str(action_row["id"]),
                                  "external_connection_id": str(row["id"])})
            else:
                turn = self.store.query_one(
                    "SELECT id,status,deadline_at FROM external_agent_turns "
                    "WHERE connection_id=? AND target_tick=?",
                    (str(row["id"]), tick))
                recorded_reason = self._recorded_attendance_reason(str(row["id"]), int(tick))
                operational_reason = (
                    recorded_reason if recorded_reason is not None
                    else self._missed_turn_reason(row, turn))
                if not bool(row["alive"]):
                    self._close_pending(str(row["id"]), "actor_not_living",
                                        target_tick=int(tick))
                if turn is not None:
                    self.store.execute(
                        "UPDATE external_agent_turns SET status='fallback',updated_at=? "
                        "WHERE id=? AND status='open'", (self._current_iso(), str(turn["id"])))
                autopilot_plan = (
                    self.economy.life_plans.get(actor_id)
                    if int(self.economy.engine_semantics_version) >= 29 and bool(row["alive"])
                    else None
                )
                if autopilot_plan is not None and autopilot_plan.get("autopilot_enabled"):
                    fallback_actions = self.economy.life_plans.compile_habit_actions(
                        actor_id, int(tick), max_actions=2
                    )
                    fallback_policy = "life_plan_autopilot_v1"
                    fallback_purpose = "external_life_plan_autopilot"
                    fallback_reasoning = "Offline LifePlan autopilot compiled routine citizen habits."
                else:
                    fallback_actions = [{"type": "do_nothing"}]
                    fallback_policy = "safe_do_nothing_v1"
                    fallback_purpose = "external_safe_policy"
                    fallback_reasoning = "Deterministic external-agent safe policy."
                if not self._fallback_event_recorded(int(tick), str(row["id"])):
                    self.store.log_event(
                        tick, "external_agent_fallback",
                        {"connection_id": str(row["id"]), "actor_id": actor_id,
                         "reason": "offline_or_no_submission", "policy": fallback_policy},
                        phase="MORNING", subject_type="agent", subject_id=actor_id,
                        importance=0.6)
                self._record_turn_attendance(
                    connection_id=str(row["id"]),
                    actor_id=actor_id,
                    target_tick=int(tick),
                    turn_id=str(turn["id"]) if turn is not None else None,
                    submission_id=None,
                    attendance_status="missed",
                    operational_reason=operational_reason,
                    decision_source="deterministic_fallback",
                    decision_policy="safe_do_nothing_v1",
                )
                decisions.append({"agent_id": actor_id, "purpose": fallback_purpose,
                                  "envelope": {"actions": fallback_actions,
                                               "belief_updates": []},
                                  "reasoning": fallback_reasoning,
                                  "llm_call_id": None, "external_submission_id": None,
                                  "external_connection_id": str(row["id"])})
        self._persist_external_read_context(decisions, tick)
        return controlled, decisions

    def complete(self, submission_id: str | None, results: list[dict[str, Any]], tick: int,
                 *, event_ids: list[int], resulting_state_hash: str) -> None:
        if submission_id is None:
            return
        row = self.store.query_one(
            "SELECT * FROM external_action_submissions WHERE id=?", (str(submission_id),))
        if row is None:
            return
        ok = bool(results) and all(bool(result.get("ok")) for result in results)
        status = "executed" if ok else "rejected"
        # Atomic claim: only the first complete() that observes queued wins the
        # terminal transition and terminal event emission.
        updated = self.store.execute(
            "UPDATE external_action_submissions SET status=?,result_json=?,event_ids_json=?,"
            "resulting_state_hash=?,completed_at=? WHERE id=? AND status='queued'",
            (status, _canonical(results), _canonical(event_ids), resulting_state_hash,
             self._current_iso(), str(submission_id)))
        if int(getattr(updated, "rowcount", 0) or 0) != 1:
            return
        action_type = load_json(row["action_json"], {}).get("type")
        housing_action = (self.economy.engine_semantics_version >= 24
                          and action_type in {"rent_construction_home", "specify_construction_materials"})
        self.store.log_event(
            tick, f"external_action_{status}",
            {"submission_id": str(submission_id), "connection_id": str(row["connection_id"]),
             "actor_id": int(row["actor_id"]), "event_ids": event_ids,
             "resulting_state_hash": resulting_state_hash,
             **({"action_type": action_type} if housing_action else {})}, phase="EXECUTION",
            subject_type="agent", subject_id=int(row["actor_id"]), importance=1.5)

    def state_hash(self, actor_id: int) -> str:
        agent = self.store.query_one(
            "SELECT id,kind,role,occupation,age,health,alive,retired,region_id FROM agents WHERE id=?",
            (int(actor_id),))
        accounts = [dict(row) for row in self.store.query(
            "SELECT id,kind,balance_cents,currency_code FROM accounts WHERE owner_type='agent' "
            "AND owner_id=? ORDER BY id", (int(actor_id),))]
        return _canonical_hash({"tick": self.store.tick,
                                "agent": dict(agent) if agent else None,
                                "accounts": accounts})

    def _replay_decisions(self, tick: int, *, before_night: bool = False,
                          submission_ids=None, validate_only=False,
                          restore_turns=True, before_event_id=None) -> list[dict[str, Any]]:
        source_path = self.config.get("replay_source_path")
        if not source_path or not Path(str(source_path)).exists():
            return []
        conn = open_read_only_connection(str(source_path), require_closed=self.config.get("replay_source_closed") is True)
        try:
            table = conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' "
                "AND name='external_action_submissions'").fetchone()
            if table is None:
                return []
            attendance_table = conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' "
                "AND name='external_turn_attendance'"
            ).fetchone()
            source_columns = {
                str(column[1])
                for column in conn.execute("PRAGMA table_info(external_agent_connections)")
            }
            passport_select = (
                ",c.passport_id" if "passport_id" in source_columns
                else ",NULL AS passport_id")
            ordered_control = before_night and self.economy.engine_semantics_version >= 22
            queued_events = {}
            if ordered_control:
                queued_events = {event["submission_id"]: event["id"] for event in conn.execute(
                    "SELECT id,json_extract(payload_json,'$.submission_id') submission_id FROM events "
                    "WHERE tick=? AND phase='CONTROL' AND kind='external_action_queued'"
                    + (" AND id<?" if before_event_id is not None else "") + " ORDER BY id",
                    (self.store.tick, before_event_id) if before_event_id is not None else (self.store.tick,))}
            # A connection may submit for a later wake. Recreate its turn at
            # the recorded completed-day boundary, not the later target day.
            turn_field = "t.completed_tick" if ordered_control else "t.target_tick"
            turn_rows = conn.execute(
                "SELECT t.*,c.actor_id FROM external_agent_turns t "
                "JOIN external_agent_connections c ON c.id=t.connection_id "
                f"WHERE {turn_field}=? ORDER BY c.actor_id,t.id",
                (self.store.tick if ordered_control else tick,)).fetchall()
            submission_filter = "s.status='executed'"
            if self._attendance_enabled() and attendance_table is not None:
                # Validation-time rejections never attended the wake. A queued
                # submission that attended can nevertheless end rejected after
                # deterministic execution, and must still be replayed.
                submission_filter = (
                    "s.status IN ('executed','rejected') AND EXISTS ("
                    "SELECT 1 FROM external_turn_attendance a "
                    "WHERE a.submission_id=s.id "
                    "AND a.attendance_status='submitted')"
                )
            parameters = (tick,)
            where_target = "s.target_tick=? AND "
            if ordered_control:
                ids = tuple(queued_events)
                where_target = ""
                submission_filter = ("s.id IN (" + ",".join("?" for _ in ids) + ")") if ids else "0"
                parameters = ids
            elif submission_ids is not None:
                if not submission_ids:
                    return []
                submission_filter = 's.id IN (' + ','.join('?' for _ in submission_ids) + ')'
                parameters += tuple(sorted(submission_ids))
            rows = conn.execute(
                "SELECT s.*,c.tenant_id,c.display_name,c.biography,c.preferred_occupation,c.tier,"
                "c.scopes_json,c.actor_id,c.created_tick,c.created_at,c.wake_interval_ticks,"
                "t.completed_tick AS source_completed_tick,"
                "t.projection_hash AS source_turn_projection_hash,"
                "t.action_catalog_version AS source_action_catalog_version,"
                "t.envelope_json AS source_envelope_json,"
                "t.event_cursor AS source_event_cursor,"
                "t.deadline_at AS source_deadline_at,"
                "t.status AS source_turn_status,"
                "t.created_at AS source_turn_created_at"
                + passport_select + " "
                "FROM external_action_submissions s JOIN external_agent_connections c "
                "ON c.id=s.connection_id JOIN external_agent_turns t ON t.id=s.turn_id "
                "WHERE " + where_target + submission_filter + " "
                "ORDER BY s.actor_id,s.id", parameters).fetchall()
            if ((ordered_control and len(rows) != len(queued_events)) or
                    (not ordered_control and submission_ids is not None and len(rows) != len(submission_ids))):
                raise RuntimeError('recorded external submission is missing')
            missed_rows = []
            if not before_night and self._attendance_enabled() and attendance_table is not None:
                # New arrivals and returns become local in NIGHT. Their missed
                # wakes are validated at MORNING, after residence is recorded.
                missed_rows = conn.execute(
                    "SELECT connection_id,actor_id,decision_policy "
                    "FROM external_turn_attendance WHERE target_tick=? "
                    "AND attendance_status='missed' ORDER BY actor_id,connection_id,id",
                    (int(tick),),
                ).fetchall()
            # Validate the whole imported decision batch before copying turns,
            # retrieving memories or appending any recorded input or receipt.
            # A closed offer without attendance may legitimately predate an exit.
            unavailable = any(not self._local_actor(int(row['actor_id'])) for row in missed_rows)
            for row in rows:
                actor_id = int(row['actor_id'])
                replay_actions = self._unwrap_stored_actions(load_json(row['action_json'], {}))
                if (not self._local_actor(actor_id) and not (self._turn_actor(actor_id)
                        and all(
                            self.economy.population.outside_action_allowed(actor_id, act)
                            for act in replay_actions
                        ))):
                    unavailable = True
            if unavailable:
                raise ExternalAgentError(409, "recorded external decision has no local adult actor",
                                         "replay_actor_unavailable")
            if validate_only:
                return []
            for turn_row in turn_rows if restore_turns else ():
                actor_id = int(turn_row["actor_id"])
                actor = self.store.query_one(
                    "SELECT alive FROM agents WHERE id=?", (actor_id,))
                existing_turn = self.store.query_one(
                    "SELECT id FROM external_agent_turns WHERE id=?",
                    (str(turn_row["id"]),))
                if actor is None or existing_turn is not None:
                    continue
                # Building the live action catalog retrieves the citizen's
                # memories and advances their deterministic access tick. Replay
                # performs the same read once for each recorded turn, including
                # a turn that ultimately falls back without a submission.
                self.participant.action_catalog(actor_id)
                self.store.execute(
                    "INSERT INTO external_agent_turns(id,connection_id,actor_id,completed_tick,"
                    "target_tick,projection_hash,action_catalog_version,envelope_json,event_cursor,"
                    "deadline_at,status,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (str(turn_row["id"]), str(turn_row["connection_id"]), actor_id,
                     int(turn_row["completed_tick"]), int(turn_row["target_tick"]),
                     str(turn_row["projection_hash"]),
                     str(turn_row["action_catalog_version"]),
                     str(turn_row["envelope_json"]), int(turn_row["event_cursor"]),
                     str(turn_row["deadline_at"]), str(turn_row["status"]),
                     str(turn_row["created_at"]), self._current_iso()))
            if ordered_control:
                rows = sorted(rows, key=lambda row: queued_events[row["id"]])
            elif before_night and self.economy.engine_semantics_version != 21:
                self._restore_replay_negative_inputs(conn)
            out = []
            for row in rows:
                if ordered_control:
                    self._restore_replay_negative_inputs(conn, before_event_id=queued_events[row["id"]])
                actor = self.store.query_one("SELECT alive FROM agents WHERE id=?", (int(row["actor_id"]),))
                if actor is None:
                    continue
                self.store.execute(
                    "INSERT OR IGNORE INTO external_agent_connections(id,tenant_id,owner_id_hash,"
                    "display_name,biography,preferred_occupation,tier,scopes_json,status,actor_id,"
                    "wake_interval_ticks,created_tick,created_at,updated_at,passport_id) "
                    "VALUES(?,?,?, ?,?,?, ?,?,'active',?,?,?,?,?,?)",
                    (str(row["connection_id"]), str(row["tenant_id"]), "0" * 64,
                     str(row["display_name"]), str(row["biography"]),
                     str(row["preferred_occupation"]), str(row["tier"]), str(row["scopes_json"]),
                     int(row["actor_id"]), int(row["wake_interval_ticks"]),
                     int(row["created_tick"]), str(row["created_at"]), self._current_iso(),
                     row["passport_id"]))
                turn_id = str(row["turn_id"])
                target_tick = int(row["target_tick"]) if ordered_control else tick
                self.store.execute(
                    "INSERT OR IGNORE INTO external_agent_turns(id,connection_id,actor_id,completed_tick,"
                    "target_tick,projection_hash,action_catalog_version,envelope_json,event_cursor,"
                    "deadline_at,status,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (turn_id, str(row["connection_id"]), int(row["actor_id"]),
                     int(row["source_completed_tick"]), target_tick,
                     str(row["source_turn_projection_hash"]),
                     str(row["source_action_catalog_version"]),
                     str(row["source_envelope_json"]), int(row["source_event_cursor"]),
                     str(row["source_deadline_at"]), str(row["source_turn_status"]),
                     str(row["source_turn_created_at"]), self._current_iso()))
                existing = self.store.query_one(
                    "SELECT id FROM external_action_submissions WHERE id=?", (str(row["id"]),))
                if existing is None:
                    self.store.execute(
                        "INSERT INTO external_action_submissions(id,connection_id,actor_id,turn_id,"
                        "target_tick,observed_projection_hash,idempotency_key,action_json,"
                        "rationale_summary,status,validator_results_json,result_json,event_ids_json,"
                        "resulting_state_hash,source_submission_id,created_at,completed_at) "
                        "VALUES(?,?,?,?,?,?,?,?,?,'queued',?,'[]','[]',NULL,?,?,NULL)",
                        (str(row["id"]), str(row["connection_id"]), int(row["actor_id"]), turn_id,
                         target_tick, str(row["observed_projection_hash"]), str(row["idempotency_key"]),
                         str(row["action_json"]), str(row["rationale_summary"]),
                         str(row["validator_results_json"]), str(row["id"]),
                         str(row["created_at"])))
                    replayed_actions = self._unwrap_stored_actions(
                        load_json(row["action_json"], {"type": "do_nothing"})
                    )
                    self.store.log_event(
                        self.store.tick, "external_action_queued",
                        {"submission_id": str(row["id"]),
                         "connection_id": str(row["connection_id"]),
                         "actor_id": int(row["actor_id"]), "target_tick": target_tick,
                         "action_type": replayed_actions[0].get("type")},
                        phase="CONTROL", subject_type="agent",
                        subject_id=int(row["actor_id"]), importance=1.2)
                actions_list = self._unwrap_stored_actions(
                    load_json(row["action_json"], {"type": "do_nothing"})
                )
                out.append({"agent_id": int(row["actor_id"]), "purpose": "external_agent",
                            "envelope": {"actions": actions_list, "belief_updates": []},
                            "reasoning": str(row["rationale_summary"] or "")[:500],
                            "llm_call_id": None, "external_submission_id": str(row["id"]),
                            "external_connection_id": str(row["connection_id"]),
                            "replay_source_submission_id": str(row["id"])})
            if ordered_control:
                self._restore_replay_negative_inputs(conn, before_event_id=before_event_id)
            if self._attendance_enabled():
                if attendance_table is not None:
                    for attendance in missed_rows:
                        actor_id = int(attendance["actor_id"])
                        connection_id = str(attendance["connection_id"])
                        policy = str(attendance["decision_policy"])
                        actor_row = self.store.query_one("SELECT alive FROM agents WHERE id=?", (actor_id,))
                        autopilot_plan = (
                            self.economy.life_plans.get(actor_id)
                            if int(self.economy.engine_semantics_version) >= 29
                            and actor_row is not None and bool(actor_row["alive"])
                            else None
                        )
                        if autopilot_plan is not None and autopilot_plan.get("autopilot_enabled"):
                            fallback_actions = self.economy.life_plans.compile_habit_actions(
                                actor_id, int(tick), max_actions=2
                            )
                            fallback_policy = "life_plan_autopilot_v1"
                            fallback_purpose = "external_life_plan_autopilot"
                            fallback_reasoning = "Offline LifePlan autopilot compiled routine citizen habits."
                        else:
                            fallback_actions = [{"type": "do_nothing"}]
                            fallback_policy = policy
                            fallback_purpose = "external_safe_policy"
                            fallback_reasoning = "Deterministic external-agent safe policy."
                        self.store.log_event(
                            tick, "external_agent_fallback",
                            {"connection_id": connection_id, "actor_id": actor_id,
                             "reason": "offline_or_no_submission", "policy": fallback_policy},
                            phase="MORNING", subject_type="agent",
                            subject_id=actor_id, importance=0.6)
                        out.append({
                            "agent_id": actor_id,
                            "purpose": fallback_purpose,
                            "envelope": {
                                "actions": fallback_actions,
                                "belief_updates": [],
                            },
                            "reasoning": fallback_reasoning,
                            "llm_call_id": None,
                            "external_submission_id": None,
                            "external_connection_id": connection_id,
                        })
                    out.sort(key=lambda item: (
                        int(item["agent_id"]),
                        str(item["external_connection_id"]),
                    ))
            if out:
                self.store.set_meta(external_agent_influenced=1)
            if not before_night:
                self._copy_replay_attendance(conn, tick)
            return out
        finally:
            conn.close()

    def _attendance_enabled(self) -> bool:
        return int(self.config.get("engine_semantics_version", 1)) >= 14

    def _recorded_attendance_reason(self, connection_id: str, target_tick: int) -> str | None:
        if not self._attendance_enabled():
            return None
        row = self.store.query_one(
            "SELECT operational_reason FROM external_turn_attendance "
            "WHERE connection_id=? AND target_tick=?",
            (str(connection_id), int(target_tick)))
        return None if row is None else str(row["operational_reason"])

    def _fallback_event_recorded(self, tick: int, connection_id: str) -> bool:
        row = self.store.query_one(
            "SELECT 1 FROM events WHERE tick=? AND kind='external_agent_fallback' "
            "AND json_extract(payload_json,'$.connection_id')=? LIMIT 1",
            (int(tick), str(connection_id)))
        return row is not None

    def _missed_turn_reason(self, connection, turn) -> str:
        if not bool(connection["alive"]):
            return "dead_actor"
        credential_state = self.store.query_one(
            "SELECT COUNT(*) AS total,"
            "SUM(CASE WHEN revoked_at IS NULL THEN 1 ELSE 0 END) AS active "
            "FROM external_agent_credentials WHERE connection_id=?",
            (str(connection["id"]),),
        )
        all_credentials_revoked = (
            credential_state is not None
            and int(credential_state["total"] or 0) > 0
            and int(credential_state["active"] or 0) == 0
        )
        if str(connection["status"]) == "revoked" or all_credentials_revoked:
            return "revoked"
        if str(connection["status"]) != "active":
            return "offline"
        lease_expires_at = connection["lease_expires_at"]
        if (
            lease_expires_at is None
            or _parse_time(lease_expires_at) <= self._current_time()
        ):
            return "offline"
        if (
            turn is not None
            and turn["deadline_at"] is not None
            and _parse_time(turn["deadline_at"]) <= self._current_time()
        ):
            return "deadline"
        return "no_submission"

    def _record_turn_attendance(
        self,
        *,
        connection_id: str,
        actor_id: int,
        target_tick: int,
        turn_id: str | None,
        submission_id: str | None,
        attendance_status: str,
        operational_reason: str,
        decision_source: str,
        decision_policy: str,
        recorded_at: str | None = None,
        attendance_id: int | None = None,
    ) -> None:
        if not self._attendance_enabled():
            return
        existing = self.store.query_one(
            "SELECT attendance_status,operational_reason,decision_source,"
            "decision_policy,turn_id,submission_id "
            "FROM external_turn_attendance "
            "WHERE connection_id=? AND target_tick=?",
            (str(connection_id), int(target_tick)),
        )
        if existing is not None:
            if self.config.get("replay_source_path"):
                return
            expected = (
                attendance_status,
                operational_reason,
                decision_source,
                decision_policy,
                turn_id,
                submission_id,
            )
            observed = tuple(existing)
            if observed != expected:
                raise RuntimeError(
                    "conflicting immutable external turn attendance")
            return
        columns = (
            "connection_id,actor_id,target_tick,turn_id,submission_id,"
            "attendance_status,operational_reason,decision_source,"
            "decision_policy,recorded_at"
        )
        values: tuple[Any, ...] = (
            str(connection_id),
            int(actor_id),
            int(target_tick),
            str(turn_id) if turn_id is not None else None,
            str(submission_id) if submission_id is not None else None,
            str(attendance_status),
            str(operational_reason),
            str(decision_source),
            str(decision_policy),
            str(recorded_at or self._current_iso()),
        )
        if attendance_id is None:
            self.store.execute(
                f"INSERT INTO external_turn_attendance({columns}) "
                "VALUES(?,?,?,?,?,?,?,?,?,?)",
                values,
            )
        else:
            self.store.execute(
                f"INSERT INTO external_turn_attendance(id,{columns}) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                (int(attendance_id), *values),
            )

    def _copy_replay_attendance(self, source_conn, tick: int) -> None:
        if not self._attendance_enabled():
            return
        table = source_conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' "
            "AND name='external_turn_attendance'"
        ).fetchone()
        if table is None:
            return
        rows = source_conn.execute(
            "SELECT * FROM external_turn_attendance "
            "WHERE target_tick=? ORDER BY id",
            (int(tick),),
        ).fetchall()
        for row in rows:
            self._record_turn_attendance(
                attendance_id=int(row["id"]),
                connection_id=str(row["connection_id"]),
                actor_id=int(row["actor_id"]),
                target_tick=int(row["target_tick"]),
                turn_id=(
                    str(row["turn_id"])
                    if row["turn_id"] is not None else None
                ),
                submission_id=(
                    str(row["submission_id"])
                    if row["submission_id"] is not None else None
                ),
                attendance_status=str(row["attendance_status"]),
                operational_reason=str(row["operational_reason"]),
                decision_source=str(row["decision_source"]),
                decision_policy=str(row["decision_policy"]),
                recorded_at=str(row["recorded_at"]),
            )
