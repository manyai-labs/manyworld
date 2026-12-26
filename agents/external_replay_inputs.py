"""Recorded replay restoration of external actor requests, commons inputs, and negative inputs."""
from __future__ import annotations

from pathlib import Path
from typing import Any

from engine.store import load_json, open_read_only_connection



class _ExternalReplayInputsMixin:
    def restore_replay_after_morning(self, tick: int) -> None:
        """Restore control-plane writes recorded after MORNING but before EXECUTION."""
        if self.config.get("replay_source_path"):
            self._restore_replay_actor_requests(int(tick) + 1)

    def _replay_commons_precedes_control(self, tick: int) -> bool:
        """Preserve the source order of between-tick Commons and action writes."""
        source_path = self.config.get("replay_source_path")
        completed_tick = int(tick) - 1
        if completed_tick < 0 or not source_path or not Path(str(source_path)).exists():
            return False
        conn = open_read_only_connection(str(source_path), require_closed=self.config.get("replay_source_closed") is True)
        try:
            row = conn.execute(
                "SELECT "
                "MIN(CASE WHEN kind IN "
                "('commons_entry_published','commons_reaction_changed') "
                "THEN id END) AS commons_event_id,"
                "MIN(CASE WHEN kind='external_action_queued' THEN id END) "
                "AS control_event_id "
                "FROM events WHERE tick=?",
                (completed_tick,),
            ).fetchone()
            return (
                row is not None
                and row["commons_event_id"] is not None
                and row["control_event_id"] is not None
                and int(row["commons_event_id"]) < int(row["control_event_id"])
            )
        finally:
            conn.close()

    def _restore_replay_actor_requests(self, tick: int, *, request_ids=None, validate_only=False) -> None:
        """Recreate external-citizen arrivals at their recorded spawn boundary."""
        source_path = self.config.get("replay_source_path")
        if not source_path or not Path(str(source_path)).exists():
            return
        conn = open_read_only_connection(str(source_path), require_closed=self.config.get("replay_source_closed") is True)
        try:
            required = {"external_agent_connections", "external_actor_requests", "events"}
            tables = {
                str(row[0]) for row in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                ).fetchall()
            }
            if not required.issubset(tables):
                return
            connection_columns = {
                str(column[1])
                for column in conn.execute(
                    "PRAGMA table_info(external_agent_connections)"
                ).fetchall()
            }
            passport_select = (
                ",c.passport_id" if "passport_id" in connection_columns
                else ",NULL AS passport_id"
            )
            selection = 'r.spawned_tick=?'
            parameters = (int(tick),)
            if request_ids is not None:
                if not request_ids:
                    return
                selection = 'r.id IN (' + ','.join('?' for _ in request_ids) + ')'
                parameters = tuple(sorted(request_ids))
            rows = conn.execute(
                "SELECT r.*,c.tenant_id,c.owner_id_hash,c.display_name,"
                "c.biography AS connection_biography,"
                "c.preferred_occupation AS connection_occupation,"
                "c.tier,c.scopes_json,c.wake_interval_ticks,c.created_tick,"
                "c.created_at,c.id AS source_connection_id"
                + passport_select + " "
                "FROM external_actor_requests r "
                "JOIN external_agent_connections c ON c.id=r.connection_id "
                'WHERE ' + selection + ' ORDER BY r.id', parameters,
            ).fetchall()
            if request_ids is not None and len(rows) != len(request_ids):
                raise RuntimeError('recorded external arrival request is missing')
            for row in rows:
                connection_id = str(row["source_connection_id"])
                if not validate_only and self.store.query_one(
                    "SELECT id FROM external_agent_connections WHERE id=?",
                    (connection_id,),
                ) is not None:
                    continue
                source_event = conn.execute(
                    "SELECT tick,phase,kind,subject_type,subject_id,importance,"
                    "payload_json FROM events WHERE id=?",
                    (int(row["schedule_event_id"]),),
                ).fetchone()
                if source_event is None or str(source_event["kind"]) != "arrival_scheduled":
                    raise RuntimeError(
                        "recorded external actor request has no arrival_scheduled event"
                    )
                if validate_only:
                    continue
                self.store.execute(
                    "INSERT INTO external_agent_connections("
                    "id,tenant_id,owner_id_hash,display_name,biography,"
                    "preferred_occupation,tier,scopes_json,status,actor_id,"
                    "actor_schedule_event_id,wake_interval_ticks,last_seen_at,"
                    "lease_expires_at,created_tick,created_at,updated_at,passport_id"
                    ") VALUES(?,?,?,?,?,?,?,?,'pending_actor',NULL,NULL,?,NULL,NULL,?,?,?,?)",
                    (
                        connection_id,
                        str(row["tenant_id"]),
                        str(row["owner_id_hash"]),
                        str(row["display_name"]),
                        str(row["connection_biography"]),
                        str(row["connection_occupation"]),
                        str(row["tier"]),
                        str(row["scopes_json"]),
                        int(row["wake_interval_ticks"]),
                        int(row["created_tick"]),
                        str(row["created_at"]),
                        str(row["created_at"]),
                        row["passport_id"],
                    ),
                )
                local_schedule_id = self.store.log_event(
                    int(source_event["tick"]),
                    str(source_event["kind"]),
                    load_json(source_event["payload_json"], {}) or {},
                    phase=source_event["phase"],
                    subject_type=source_event["subject_type"],
                    subject_id=source_event["subject_id"],
                    importance=float(source_event["importance"]),
                )
                self.store.execute(
                    "UPDATE external_agent_connections "
                    "SET actor_schedule_event_id=? WHERE id=?",
                    (local_schedule_id, connection_id),
                )
                self.store.execute(
                    "INSERT INTO external_actor_requests("
                    "id,connection_id,schedule_event_id,requested_tick,due_tick,"
                    "public_name,biography,preferred_occupation,status,actor_id,"
                    "spawned_tick) VALUES(?,?,?,?,?,?,?,?,'scheduled',NULL,NULL)",
                    (
                        int(row["id"]),
                        connection_id,
                        local_schedule_id,
                        int(row["requested_tick"]),
                        int(row["due_tick"]),
                        str(row["public_name"]),
                        str(row["biography"]),
                        str(row["preferred_occupation"]),
                    ),
                )
                self.store.set_meta(external_agent_influenced=1)
        finally:
            conn.close()

    def _restore_replay_commons(self, tick: int) -> None:
        """Replay recorded external Commons writes and feed deliveries offline."""
        self._restore_replay_commons_inputs(tick)

    def _restore_replay_commons_inputs(self, tick: int, *, ordered_control=False) -> None:
        source_path = self.config.get("replay_source_path")
        completed_tick = int(tick) - 1
        if completed_tick < 0 or not source_path or not Path(str(source_path)).exists():
            return
        conn = open_read_only_connection(str(source_path), require_closed=self.config.get("replay_source_closed") is True)
        try:
            required = {
                "commons_entries", "commons_feed_impressions", "commons_reactions",
            }
            tables = {
                str(row[0]) for row in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                ).fetchall()
            }
            if not required.issubset(tables):
                return
            entry_rows = conn.execute(
                "SELECT * FROM commons_entries WHERE created_tick=? ORDER BY id",
                (completed_tick,),
            ).fetchall()
            impression_groups = conn.execute(
                "SELECT viewer_agent_id,feed_kind,candidate_set_hash,policy_id,"
                "COUNT(*) AS delivered_count "
                "FROM commons_feed_impressions WHERE delivered_tick=? "
                "GROUP BY viewer_agent_id,feed_kind,candidate_set_hash,policy_id "
                "ORDER BY MIN(id)",
                (completed_tick,),
            ).fetchall()
            reaction_rows = conn.execute(
                "SELECT * FROM commons_reactions WHERE created_tick=? "
                "ORDER BY entry_id,agent_id,reaction",
                (completed_tick,),
            ).fetchall()
            if self._commons_factory is None:
                raise RuntimeError("commons_factory is required to replay recorded Commons inputs")
            commons = self._commons_factory(self.economy)
            if not ordered_control and not entry_rows and not impression_groups and not reaction_rows:
                return

            def source_entry(source_entry_id: int):
                source_entry = conn.execute(
                    "SELECT * FROM commons_entries WHERE id=?",
                    (int(source_entry_id),),
                ).fetchone()
                if source_entry is None:
                    raise RuntimeError(
                        f"recorded Commons entry {source_entry_id} is unavailable"
                    )
                return source_entry

            def local_entry_id(source_entry_id: int) -> int:
                recorded = source_entry(source_entry_id)
                matches = self.store.query(
                    "SELECT id FROM commons_entries WHERE author_agent_id=? "
                    "AND entry_type=? AND body_text=? AND created_tick=? ORDER BY id",
                    (
                        int(recorded["author_agent_id"]),
                        str(recorded["entry_type"]),
                        str(recorded["body_text"]),
                        int(recorded["created_tick"]),
                    ),
                )
                if len(matches) != 1:
                    raise RuntimeError(
                        f"recorded Commons entry {source_entry_id} has "
                        f"{len(matches)} local matches"
                    )
                return int(matches[0]["id"])

            def ensure_local_entry(source_entry_id: int) -> int:
                row = source_entry(source_entry_id)
                existing = self.store.query_one(
                    "SELECT id FROM commons_entries WHERE author_agent_id=? "
                    "AND entry_type=? AND body_text=? AND created_tick=?",
                    (
                        int(row["author_agent_id"]),
                        str(row["entry_type"]),
                        str(row["body_text"]),
                        int(row["created_tick"]),
                    ),
                )
                if existing is not None:
                    return int(existing["id"])
                if int(row["created_tick"]) > completed_tick:
                    raise RuntimeError(
                        f"recorded Commons entry {source_entry_id} is from a "
                        "future replay boundary"
                    )
                parent_entry_id = (
                    ensure_local_entry(int(row["parent_entry_id"]))
                    if row["parent_entry_id"] is not None else None
                )
                commons.publish(
                    int(row["author_agent_id"]),
                    body=str(row["body_text"]),
                    community_id=(
                        int(row["community_id"])
                        if row["community_id"] is not None else None
                    ),
                    parent_entry_id=parent_entry_id,
                    entry_type=str(row["entry_type"]),
                    claim_id=(
                        int(row["claim_id"]) if row["claim_id"] is not None else None
                    ),
                )
                return local_entry_id(source_entry_id)

            if ordered_control:
                entry_by_event = {int(row["created_event_id"]): int(row["id"]) for row in entry_rows}
                for event in conn.execute(
                    "SELECT * FROM events WHERE tick=? AND phase='COMMONS' "
                    "AND kind IN ('commons_entry_published','commons_reaction_changed','commons_feed_delivered') ORDER BY id",
                    (completed_tick,)):
                    data = load_json(event["payload_json"], {})
                    existing = self.store.query_one("SELECT kind,payload_json FROM events WHERE id=?",
                                                    (event["id"],))
                    if (existing and existing["kind"] == event["kind"]
                            and load_json(existing["payload_json"], {}) == data):
                        continue
                    self._replay_decisions(tick, before_night=True, before_event_id=event["id"])
                    if event["kind"] == "commons_entry_published":
                        ensure_local_entry(entry_by_event[int(event["id"])])
                    elif event["kind"] == "commons_reaction_changed":
                        commons.react(int(data["agent_id"]), local_entry_id(int(data["entry_id"])),
                                      str(data["reaction"]), active=data["status"] == "active")
                    else:
                        result = commons.feed(int(data["viewer_agent_id"]),kind=str(data["feed_kind"]),
                                               community_id=data["community_id"],limit=int(data["limit"]))
                        if (result["candidate_set_hash"] != data["candidate_set_hash"]
                                or [int(row["id"]) for row in result["entries"]] != data["entry_ids"]):
                            raise RuntimeError("recorded Commons feed frontier differs")
                return

            for group in impression_groups:
                source_impressions = conn.execute(
                    "SELECT entry_id,position FROM commons_feed_impressions "
                    "WHERE delivered_tick=? AND viewer_agent_id=? AND feed_kind=? "
                    "AND candidate_set_hash=? AND policy_id=? ORDER BY position,id",
                    (
                        completed_tick,
                        int(group["viewer_agent_id"]),
                        str(group["feed_kind"]),
                        str(group["candidate_set_hash"]),
                        int(group["policy_id"]),
                    ),
                ).fetchall()
                expected_entries = [
                    ensure_local_entry(int(row["entry_id"]))
                    for row in source_impressions
                ]
                delivered = commons.feed(
                    int(group["viewer_agent_id"]),
                    kind=str(group["feed_kind"]),
                    limit=max(1, int(group["delivered_count"])),
                )
                actual_entries = [int(row["id"]) for row in delivered["entries"]]
                if (
                    str(delivered["candidate_set_hash"])
                    != str(group["candidate_set_hash"])
                    or actual_entries != expected_entries
                ):
                    raise RuntimeError(
                        "recorded Commons feed cannot be reconstructed exactly"
                    )

            # A citizen may read the feed and then publish within the same
            # completed tick. Defer entries absent from the recorded feed until
            # after that delivery; entries present in a delivery are materialized
            # above just before the corresponding feed call.
            for row in entry_rows:
                ensure_local_entry(int(row["id"]))

            for row in reaction_rows:
                entry_id = local_entry_id(int(row["entry_id"]))
                existing = self.store.query_one(
                    "SELECT status FROM commons_reactions "
                    "WHERE entry_id=? AND agent_id=? AND reaction=?",
                    (entry_id, int(row["agent_id"]), str(row["reaction"])),
                )
                if existing is not None and str(existing["status"]) == str(row["status"]):
                    continue
                commons.react(
                    int(row["agent_id"]),
                    entry_id,
                    str(row["reaction"]),
                    active=str(row["status"]) == "active",
                )
        finally:
            conn.close()

    @staticmethod
    def _unwrap_stored_actions(raw_payload: Any) -> list[dict[str, Any]]:
        """Decode either legacy single-action JSON or Semantics-29 multi-action `{\"actions\": [...]}`."""
        if (
            isinstance(raw_payload, dict)
            and isinstance(raw_payload.get("actions"), list)
            and raw_payload.get("type") is None
        ):
            items = [a for a in raw_payload["actions"] if isinstance(a, dict)]
            return items or [{"type": "do_nothing"}]
        if isinstance(raw_payload, dict):
            return [raw_payload]
        return [{"type": "do_nothing"}]

    def _restore_replay_negative_inputs(self, source, *, before_event_id=None) -> None:
        """Restore rejected boundary inputs and CONTROL life-plan updates in exact event order."""
        boundary = " AND id<?" if before_event_id is not None else ""
        params = (self.store.tick, before_event_id) if before_event_id is not None else (self.store.tick,)
        events = source.execute(
            "SELECT * FROM events WHERE tick=? AND phase='CONTROL' "
            "AND kind IN ('external_action_rejected','external_action_stale'"
            + (",'external_connection_status_changed'" if self.economy.engine_semantics_version >= 23 else "")
            + (",'life_plan_updated','lab_healthcare_intervention_applied'" if self.economy.engine_semantics_version >= 29 else "")
            + ")" + boundary + " ORDER BY id", params).fetchall()
        with self.store.savepoint('external_negative_inputs'):
            for event in events:
                data = load_json(event['payload_json'], {})
                if event["kind"] == "lab_healthcare_intervention_applied":
                    from engine.healthcare_intervention import apply_healthcare_intervention
                    apply_healthcare_intervention(self.store, event, data)
                    continue
                if event["kind"] == "life_plan_updated":
                    existing = self.store.query_one("SELECT kind,payload_json FROM events WHERE id=?", (event["id"],))
                    if (existing and existing["kind"] == event["kind"]
                            and load_json(existing["payload_json"], {}) == data):
                        continue
                    agent_id = int(data.get("agent_id", 0))
                    if agent_id <= 0 or agent_id != int(event["subject_id"] or 0):
                        raise RuntimeError("recorded life_plan_updated binding is invalid")
                    res = self.economy.life_plans.upsert(int(event["tick"]), agent_id, data, phase="CONTROL")
                    if not res.get("ok"):
                        raise RuntimeError(f"recorded life_plan_updated replay failed: {res.get('reason')}")
                    continue
                if event["kind"] == "external_connection_status_changed":
                    existing = self.store.query_one("SELECT kind,payload_json FROM events WHERE id=?", (event["id"],))
                    if (existing and existing["kind"] == event["kind"]
                            and load_json(existing["payload_json"], {}) == data):
                        continue
                    connection = self.store.query_one(
                        "SELECT actor_id FROM external_agent_connections WHERE id=?", (data["connection_id"],))
                    if (not connection or connection["actor_id"] != data["actor_id"]
                            or event["subject_id"] != data["actor_id"]
                            or data["status"] not in {"active","suspended","revoked"}):
                        raise RuntimeError("recorded connection status binding is invalid")
                    self.store.execute("UPDATE external_agent_connections SET status=?,updated_at=? WHERE id=?",
                                       (data["status"],self._current_iso(),data["connection_id"]))
                    self.store.log_event(event["tick"],event["kind"],data,phase=event["phase"],
                        subject_type=event["subject_type"],subject_id=event["subject_id"],importance=event["importance"])
                    continue
                row = source.execute('SELECT * FROM external_action_submissions WHERE id=?',
                                     (data.get('submission_id'),)).fetchone()
                if (row is None or event['kind'] != f"external_action_{row['status']}"
                        or row['connection_id'] != data.get('connection_id')
                        or row['actor_id'] != data.get('actor_id')
                        or row['actor_id'] != event['subject_id']
                        or row['target_tick'] != data.get('target_tick')):
                    raise RuntimeError('recorded negative external input binding is invalid')
                existing = self.store.query_one('SELECT status FROM external_action_submissions WHERE id=?', (row['id'],))
                if existing:
                    if self.economy.engine_semantics_version < 22 or existing['status'] == row['status']:
                        continue
                    if existing['status'] != 'queued':
                        raise RuntimeError('recorded negative external input conflicts with prior receipt')
                    self.store.execute(
                        'UPDATE external_action_submissions SET status=?,validator_results_json=?,result_json=?,'
                        'event_ids_json=?,resulting_state_hash=?,completed_at=? WHERE id=?',
                        (row['status'],row['validator_results_json'],row['result_json'],row['event_ids_json'],
                         row['resulting_state_hash'],row['completed_at'],row['id']))
                    self.store.log_event(event['tick'], event['kind'], data, phase=event['phase'],
                        subject_type=event['subject_type'], subject_id=event['subject_id'],importance=event['importance'])
                    continue
                # A stale request may name an older or future target tick. Its
                # CONTROL event determines when it occurred, not that bad target.
                for table, identity in [('external_agent_connections', row['connection_id']),
                                        ('external_agent_turns', row['turn_id']),
                                        ('external_action_submissions', row['id'])]:
                    if identity is None or self.store.query_one(f'SELECT 1 FROM {table} WHERE id=?', (identity,)):
                        continue
                    recorded = source.execute(f'SELECT * FROM {table} WHERE id=?', (identity,)).fetchone()
                    if recorded is None:
                        raise RuntimeError('recorded negative external input dependency is missing')
                    self.store.insert(table, **dict(recorded))
                self.store.log_event(event['tick'], event['kind'], data, phase=event['phase'],
                    subject_type=event['subject_type'], subject_id=event['subject_id'],
                    importance=event['importance'])
