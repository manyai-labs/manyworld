"""Permit authorizations, clerk work queues, and bounded citizen attention context."""
from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from .city_models import (
    APPLICATION_FIELDS,
    CityError,
    _canonical_json,
    _hash_json,
    canonical_application,
)
from .store import load_json


class _CityAttentionMixin:
    def active_authorization(
        self, agent_id: int, tick: int,
    ):
        return self.store.query_one(
            "SELECT ca.*,c.business_name,c.sector,c.lawyer_agent_id,"
            "c.opening_capital_cents,c.business_idea_json "
            "FROM civic_authorizations ca JOIN service_cases c ON c.id=ca.case_id "
            "WHERE ca.holder_agent_id=? AND ca.authorization_type='business_permit' "
            "AND ca.status='active' AND ca.issued_tick<=? AND ca.expiry_tick>=? "
            "ORDER BY ca.issued_tick,ca.id LIMIT 1",
            (int(agent_id), int(tick), int(tick)),
        )

    def founding_opportunity(
        self, agent_id: int, tick: int,
    ) -> dict[str, Any] | None:
        if not self.enabled or not self.permits_required:
            return None
        authorization = self.active_authorization(agent_id, tick)
        if authorization is None:
            return None
        payload = load_json(
            authorization["application_payload_json"], {}) or {}
        return {
            "review_tick": int(tick),
            "permit": {
                "authorization_id": int(authorization["id"]),
                "case_id": int(authorization["case_id"]),
                "issued_tick": int(authorization["issued_tick"]),
                "expiry_tick": int(authorization["expiry_tick"]),
                "application_payload_hash": str(
                    authorization["application_payload_hash"]),
            },
            "business_idea": payload.get("business_idea", {}),
            "action": {"type": "found_company", **payload},
        }

    def has_open_case(self, agent_id: int) -> bool:
        if not self.enabled:
            return False
        return self.store.query_one(
            "SELECT 1 FROM service_cases WHERE applicant_agent_id=? "
            "AND status IN "
            "('applied','appointment_scheduled','submitted','under_review') "
            "LIMIT 1",
            (int(agent_id),),
        ) is not None

    def reserve_authorization(
        self,
        tick: int,
        actor_id: int,
        action: Mapping[str, Any],
    ) -> tuple[int | None, str | None]:
        if not self.enabled or not self.permits_required:
            return None, None
        extras = set(action).difference({
            "type",
            *APPLICATION_FIELDS,
            "evidence_event_ids",
            "model_call_id",
            "rationale_summary",
        })
        if extras:
            return None, (
                "found_company has fields not authorized by the permit: "
                f"{sorted(extras)}")
        try:
            payload = canonical_application(action)
        except CityError as exc:
            return None, str(exc)
        payload_hash = _hash_json(payload)
        matching = self.store.query_one(
            "SELECT * FROM civic_authorizations WHERE holder_agent_id=? "
            "AND authorization_type='business_permit' AND status='active' "
            "AND expiry_tick>=? AND application_payload_hash=? "
            "ORDER BY issued_tick,id LIMIT 1",
            (int(actor_id), int(tick), payload_hash),
        )
        if matching is None:
            any_active = self.store.query_one(
                "SELECT 1 FROM civic_authorizations WHERE holder_agent_id=? "
                "AND authorization_type='business_permit' AND status='active' "
                "AND expiry_tick>=? LIMIT 1",
                (int(actor_id), int(tick)),
            )
            return None, (
                "business permit authorization payload mismatch"
                if any_active is not None
                else "an active business permit authorization is required")
        authorization_id = int(matching["id"])
        cursor = self.store.execute(
            "UPDATE civic_authorizations SET status='consumed',consumed_tick=? "
            "WHERE id=? AND status='active' AND expiry_tick>=?",
            (int(tick), authorization_id, int(tick)),
        )
        if cursor.rowcount != 1:
            return None, "business permit authorization was already consumed"
        return authorization_id, None

    def complete_authorization_consumption(
        self,
        tick: int,
        authorization_id: int,
        firm_id: int,
    ) -> int:
        authorization = self.store.query_one(
            "SELECT * FROM civic_authorizations WHERE id=?",
            (int(authorization_id),),
        )
        if (
            authorization is None
            or authorization["status"] != "consumed"
            or int(authorization["consumed_tick"]) != int(tick)
        ):
            raise CityError("business permit consumption is not reserved")
        event_id = self._log_semantic(
            tick,
            "civic_authorization_consumed",
            actor_type="agent",
            actor_id=int(authorization["holder_agent_id"]),
            verb="consumed",
            object_type="civic_authorization",
            object_id=int(authorization_id),
            outcome="firm_founded",
            payload={
                "case_id": int(authorization["case_id"]),
                "firm_id": int(firm_id),
                "application_payload_hash": str(
                    authorization["application_payload_hash"]),
            },
            phase="EXECUTION",
            subject_type="firm",
            subject_id=int(firm_id),
            importance=3.0,
        )
        self.store.execute(
            "UPDATE civic_authorizations SET consumed_by_firm_id=?,"
            "consumed_event_id=? WHERE id=?",
            (int(firm_id), event_id, int(authorization_id)),
        )
        case = self.store.query_one(
            "SELECT created_tick FROM service_cases WHERE id=?",
            (int(authorization["case_id"]),),
        )
        if case is not None:
            self.store.record_metric(
                tick,
                "civic_firm_entry_delay_ticks",
                int(tick) - int(case["created_tick"]),
            )
        self.register_firm_workplace(firm_id, tick)
        return event_id

    # -- decision context and attention -----------------------------------
    def required_appointment_action(
        self, agent_id: int, tick: int,
    ) -> dict[str, Any] | None:
        if not self.enabled:
            return None
        row = self.store.query_one(
            "SELECT id,case_id,place_id,scheduled_tick,slot,attempt_number "
            "FROM service_appointments WHERE applicant_agent_id=? "
            "AND scheduled_tick=? AND status='scheduled' "
            "ORDER BY id LIMIT 1",
            (int(agent_id), int(tick)),
        )
        if row is None:
            return None
        return {
            "type": "attend_civic_appointment",
            "appointment_id": int(row["id"]),
        }

    def clerk_work(self, agent_id: int, tick: int) -> dict[str, Any]:
        staff = self.store.query_one(
            "SELECT s.*,a.name AS agency_name,p.name AS place_name "
            "FROM agency_staff s JOIN agencies a ON a.id=s.agency_id "
            "JOIN places p ON p.id=s.place_id "
            "WHERE s.agent_id=? AND s.active=1 AND s.role_key='permit_clerk'",
            (int(agent_id),),
        )
        if staff is None:
            return {"role": "permit_clerk", "eligible_actions": []}
        rows = self.store.query(
            "SELECT t.id AS task_id,t.due_tick,t.priority,t.payload_json,"
            "c.id AS case_id,c.business_name,c.sector,c.opening_capital_cents,"
            "c.created_tick,c.submitted_tick "
            "FROM institution_tasks t JOIN service_cases c ON c.id=t.source_case_id "
            "WHERE t.assigned_agent_id=? AND t.status='assigned' "
            "ORDER BY CASE WHEN t.due_tick<=? THEN 0 ELSE 1 END,"
            "t.due_tick,t.priority DESC,t.created_tick,t.source_case_id,t.id LIMIT 8",
            (int(agent_id), int(tick)),
        )
        cases = []
        eligible: list[dict[str, Any]] = []
        for index, row in enumerate(rows):
            item = {
                "task_id": int(row["task_id"]),
                "case_id": int(row["case_id"]),
                "business_name": str(row["business_name"]),
                "sector": str(row["sector"]),
                "opening_capital_cents": int(row["opening_capital_cents"]),
                "created_tick": int(row["created_tick"]),
                "submitted_tick": (
                    int(row["submitted_tick"])
                    if row["submitted_tick"] is not None else None),
                "due_tick": int(row["due_tick"]),
                "overdue": int(row["due_tick"]) <= int(tick),
                "review_record": load_json(row["payload_json"], {}) or {},
            }
            cases.append(item)
            if index == 0:
                eligible.extend([
                    {
                        "type": "decide_business_permit",
                        "case_id": int(row["case_id"]),
                        "decision": "approve",
                        "reason_code": "market_capacity_supported",
                    },
                    {
                        "type": "decide_business_permit",
                        "case_id": int(row["case_id"]),
                        "decision": "deny",
                        "reason_code": "market_capacity_constrained",
                    },
                ])
        return {
            "role": "permit_clerk",
            "agency": {
                "id": int(staff["agency_id"]),
                "name": str(staff["agency_name"]),
                "place_id": int(staff["place_id"]),
                "place_name": str(staff["place_name"]),
                "region_id": int(staff["region_id"]),
            },
            "assigned_cases": cases,
            "eligible_actions": eligible,
        }

    def attention_for_agent(
        self, agent_id: int, tick: int,
    ) -> dict[str, list[dict[str, Any]]]:
        lanes: dict[str, list[dict[str, Any]]] = {
            "mentions": [],
            "needs_action": [],
            "activity": [],
        }
        if not self.enabled:
            return lanes

        def event_item(
            event_id: int | None,
            *,
            title: str,
            summary: str,
            subject_type: str | None = None,
            subject_id: int | None = None,
            action: dict | None = None,
            occurred_tick: int | None = None,
        ) -> dict[str, Any]:
            event = (
                self.store.query_one(
                    "SELECT id,tick,kind,payload_json FROM events WHERE id=?",
                    (int(event_id),))
                if event_id is not None else None
            )
            return {
                "source_event_id": (
                    int(event["id"]) if event is not None else None),
                "event_kind": (
                    str(event["kind"]) if event is not None else None),
                "subject_type": subject_type,
                "subject_id": int(subject_id) if subject_id is not None else None,
                "title": title,
                "summary": summary,
                "action": action,
                "occurred_tick": (
                    int(event["tick"]) if event is not None
                    else int(occurred_tick if occurred_tick is not None else tick)),
            }

        appointments = self.store.query(
            "SELECT ap.*,p.name AS place_name FROM service_appointments ap "
            "JOIN places p ON p.id=ap.place_id "
            "WHERE ap.applicant_agent_id=? AND ap.status='scheduled' "
            "AND ap.scheduled_tick>=? ORDER BY ap.scheduled_tick,ap.id LIMIT 8",
            (int(agent_id), int(tick)),
        )
        for appointment in appointments:
            action = {
                "type": "attend_civic_appointment",
                "appointment_id": int(appointment["id"]),
            }
            item = event_item(
                (
                    int(appointment["scheduled_event_id"])
                    if appointment["scheduled_event_id"] is not None else None),
                title="Business permit appointment",
                summary=(
                    f"Attend {appointment['place_name']} on tick "
                    f"{int(appointment['scheduled_tick'])}."),
                subject_type="service_appointment",
                subject_id=int(appointment["id"]),
                action=action,
                occurred_tick=int(appointment["created_tick"]),
            )
            lanes["mentions"].append(item)
            if int(appointment["scheduled_tick"]) <= int(tick):
                lanes["needs_action"].append(item)

        authorization = self.active_authorization(agent_id, tick)
        if authorization is not None:
            payload = load_json(
                authorization["application_payload_json"], {}) or {}
            lanes["needs_action"].append(event_item(
                (
                    int(authorization["issued_event_id"])
                    if authorization["issued_event_id"] is not None else None),
                title="Business permit approved",
                summary=(
                    f"Incorporate before tick "
                    f"{int(authorization['expiry_tick'])}."),
                subject_type="civic_authorization",
                subject_id=int(authorization["id"]),
                action={"type": "found_company", **payload},
                occurred_tick=int(authorization["issued_tick"]),
            ))

        outcomes = self.store.query(
            "SELECT id,status,reason_code,outcome_event_id,updated_tick "
            "FROM service_cases WHERE applicant_agent_id=? "
            "AND outcome_event_id IS NOT NULL AND updated_tick<=? "
            "ORDER BY updated_tick DESC,id DESC LIMIT 8",
            (int(agent_id), int(tick)),
        )
        for case in outcomes:
            lanes["mentions"].append(event_item(
                int(case["outcome_event_id"]),
                title=f"Permit case {str(case['status']).replace('_', ' ')}",
                summary=(
                    str(case["reason_code"]).replace("_", " ")
                    if case["reason_code"] else "The permit office recorded an outcome."),
                subject_type="service_case",
                subject_id=int(case["id"]),
                occurred_tick=int(case["updated_tick"]),
            ))

        tasks = self.store.query(
            "SELECT id,source_case_id,due_tick,assigned_event_id,assigned_tick "
            "FROM institution_tasks WHERE assigned_agent_id=? AND status='assigned' "
            "ORDER BY CASE WHEN due_tick<=? THEN 0 ELSE 1 END,due_tick,id LIMIT 8",
            (int(agent_id), int(tick)),
        )
        for task in tasks:
            item = event_item(
                (
                    int(task["assigned_event_id"])
                    if task["assigned_event_id"] is not None else None),
                title="Permit decision required",
                summary=(
                    f"Review case {int(task['source_case_id'])} by tick "
                    f"{int(task['due_tick'])}."),
                subject_type="institution_task",
                subject_id=int(task["id"]),
                action=None,
                occurred_tick=int(task["assigned_tick"] or tick),
            )
            lanes["needs_action"].append(item)
            lanes["mentions"].append(item)

        source_ids: set[int] = set()
        for lane in ("mentions", "needs_action"):
            for item in lanes[lane]:
                if item["source_event_id"] is not None:
                    source_ids.add(int(item["source_event_id"]))
        recent = self.store.query(
            "SELECT id,tick,kind,payload_json FROM events "
            "WHERE tick<=? AND kind IN "
            "('business_permit_applied','civic_appointment_scheduled',"
            "'civic_appointment_attended','civic_appointment_no_show',"
            "'business_permit_referred','business_permit_approved',"
            "'business_permit_denied','business_permit_abandoned',"
            "'institution_task_assigned','civic_authorization_consumed',"
            "'civic_authorization_expired') "
            "AND (subject_type='agent' AND subject_id=? "
            "OR CAST(json_extract(payload_json,'$.applicant_agent_id') AS INTEGER)=? "
            "OR CAST(json_extract(payload_json,'$.assigned_agent_id') AS INTEGER)=?) "
            "ORDER BY tick DESC,id DESC LIMIT 16",
            (int(tick), int(agent_id), int(agent_id), int(agent_id)),
        )
        for event in recent:
            source_ids.add(int(event["id"]))
            lanes["activity"].append(event_item(
                int(event["id"]),
                title=str(event["kind"]).replace("_", " "),
                summary="A committed civic event changed the city record.",
                occurred_tick=int(event["tick"]),
            ))

        def newest(item: dict[str, Any]) -> tuple[int, int, str]:
            return (
                -int(item["occurred_tick"]),
                -int(item["source_event_id"] or 0),
                str(item["title"]),
            )

        lanes["mentions"] = sorted(
            lanes["mentions"], key=newest)[:self.lane_limit]
        lanes["activity"] = sorted(
            lanes["activity"], key=newest)[:self.lane_limit]
        lanes["needs_action"] = lanes["needs_action"][:self.lane_limit]
        return lanes

    def persist_attention_context(
        self,
        agent_id: int,
        tick: int,
        purpose: str,
        lanes: dict[str, list[dict[str, Any]]],
    ) -> tuple[str, list[int]]:
        if not self.enabled:
            return "", []
        snapshot = {
            lane: list(lanes.get(lane, []))[:self.lane_limit]
            for lane in ("mentions", "needs_action", "activity")
        }
        identity = {
            "agent_id": int(agent_id),
            "tick": int(tick),
            "purpose": str(purpose),
            "lanes": snapshot,
        }
        if self.engine_semantics_version >= 13 and self.e.config.get("urban_development", {}).get("enabled"):
            # Operational UI events may shift physical event IDs during replay.
            # The context identity describes its attention content; persisted
            # source references are separately validated against logical events.
            identity["lanes"] = {
                lane: [{key: value for key, value in item.items() if key != "source_event_id"}
                       for item in items]
                for lane, items in snapshot.items()
            }
        context_key = _hash_json(identity)
        snapshot_json = _canonical_json(snapshot)
        self.store.execute(
            "INSERT OR IGNORE INTO attention_contexts "
            "(context_key,agent_id,tick,purpose,lane_limit,snapshot_json,created_tick) "
            "VALUES (?,?,?,?,?,?,?)",
            (
                context_key, int(agent_id), int(tick), str(purpose),
                self.lane_limit, snapshot_json, int(tick),
            ),
        )
        context = self.store.query_one(
            "SELECT id,context_key,snapshot_json FROM attention_contexts "
            "WHERE agent_id=? AND tick=? AND purpose=?",
            (int(agent_id), int(tick), str(purpose)),
        )
        if context is None:
            raise RuntimeError("attention context failed to persist")
        if (
            str(context["context_key"]) != context_key
            or str(context["snapshot_json"]) != snapshot_json
        ):
            raise RuntimeError("attention context replay identity mismatch")
        context_id = int(context["id"])
        source_event_ids: list[int] = []
        for lane in ("mentions", "needs_action", "activity"):
            for ordinal, item in enumerate(snapshot[lane]):
                action = item.get("action")
                event_id = item.get("source_event_id")
                if event_id is not None:
                    source_event_ids.append(int(event_id))
                self.store.execute(
                    "INSERT OR IGNORE INTO attention_context_items "
                    "(context_id,lane,ordinal,source_event_id,subject_type,subject_id,"
                    "title,summary,action_type,action_payload_json,occurred_tick) "
                    "VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                    (
                        context_id,
                        lane,
                        ordinal,
                        int(event_id) if event_id is not None else None,
                        item.get("subject_type"),
                        (
                            int(item["subject_id"])
                            if item.get("subject_id") is not None else None),
                        str(item.get("title") or ""),
                        str(item.get("summary") or ""),
                        (
                            str(action.get("type"))
                            if isinstance(action, dict) and action.get("type")
                            else None),
                        (
                            _canonical_json(action)
                            if isinstance(action, dict) else None),
                        int(item.get("occurred_tick", tick)),
                    ),
                )
        return context_key, sorted(set(source_event_ids))

    def bind_attention_decision(
        self, context_key: str | None, decision_id: int,
    ) -> None:
        if not self.enabled or not context_key:
            return
        self.store.execute(
            "UPDATE attention_contexts SET decision_id=? "
            "WHERE context_key=? AND decision_id IS NULL",
            (int(decision_id), str(context_key)),
        )
