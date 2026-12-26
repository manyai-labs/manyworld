"""End-of-day city finalization, permit case resolution, tasks, and appointments."""
from __future__ import annotations

from typing import Any

from .city_models import (
    CityError,
    _canonical_json,
)


class _CityResolutionMixin:
    def finalize(self, tick: int) -> None:
        if not self.enabled:
            return
        self._record_no_shows(tick)
        self._resolve_submitted_cases(tick)
        self._assign_tasks(tick)
        self._schedule_appointments(tick)
        self._sync_firm_workplaces(tick)
        self._sync_routine_leases(tick)
        self.record_metrics(tick)

    def refresh_paid_evening_presence(self, tick: int) -> bool:
        """Refresh paid household evening slots without changing other slots."""
        if (self.engine_semantics_version < 24 or not self.e.housing.enabled
                or not self.store.query_one("SELECT 1 FROM housing_rent_days WHERE tick=?", (tick,))):
            return False
        self._sync_routine_leases(tick, paid_evening_only=True)
        self.establish_effective_presence(tick, paid_evening_only=True)
        return True

    def finalize_housing(self, tick: int) -> None:
        """Settle only paid evening slots after final household reconciliation."""
        if self.refresh_paid_evening_presence(tick):
            self.e.housing.settle_day(tick)

    def _cancel_case_appointments(self, case_id: int, tick: int) -> None:
        appointments = self.store.query(
            "SELECT id,lease_id FROM service_appointments "
            "WHERE case_id=? AND status='scheduled' ORDER BY id",
            (int(case_id),),
        )
        for appointment in appointments:
            self.store.update(
                "service_appointments", int(appointment["id"]),
                status="cancelled")
            if appointment["lease_id"] is not None:
                self.store.execute(
                    "UPDATE occupancy_leases SET status='cancelled',ended_tick=? "
                    "WHERE id=? AND status='active'",
                    (int(tick), int(appointment["lease_id"])),
                )

    def _record_no_shows(self, tick: int) -> None:
        appointments = self.store.query(
            "SELECT ap.*,c.no_show_count,c.applicant_agent_id,c.status AS case_status "
            "FROM service_appointments ap JOIN service_cases c ON c.id=ap.case_id "
            "WHERE ap.status='scheduled' AND ap.scheduled_tick<=? "
            "ORDER BY ap.scheduled_tick,ap.capacity_rank,ap.case_id,ap.id",
            (int(tick),),
        )
        for appointment in appointments:
            case_id = int(appointment["case_id"])
            applicant_id = int(appointment["applicant_agent_id"])
            count = int(appointment["no_show_count"]) + 1
            abandoned = count >= self.max_no_shows
            event_id = self._log_semantic(
                tick,
                "civic_appointment_no_show",
                actor_type="agent",
                actor_id=applicant_id,
                verb="missed",
                object_type="service_appointment",
                object_id=int(appointment["id"]),
                outcome="case_abandoned" if abandoned else "reschedule_required",
                payload={
                    "case_id": case_id,
                    "attempt_number": int(appointment["attempt_number"]),
                    "no_show_count": count,
                    "max_no_shows": self.max_no_shows,
                },
                phase="FINALIZE",
                subject_type="agent",
                subject_id=applicant_id,
                importance=2.5 if abandoned else 1.8,
            )
            self.store.execute(
                "UPDATE service_appointments SET status='no_show',outcome_event_id=? "
                "WHERE id=?",
                (event_id, int(appointment["id"])),
            )
            if appointment["lease_id"] is not None:
                self.store.execute(
                    "UPDATE occupancy_leases SET status='expired',ended_tick=? "
                    "WHERE id=? AND status='active'",
                    (int(tick), int(appointment["lease_id"])),
                )
            if abandoned:
                self.store.execute(
                    "UPDATE service_cases SET status='abandoned',no_show_count=?,"
                    "updated_tick=?,decided_tick=?,decision='deny',"
                    "reason_code='three_no_shows',outcome_event_id=? WHERE id=?",
                    (count, int(tick), int(tick), event_id, case_id),
                )
            else:
                self.store.execute(
                    "UPDATE service_cases SET status='applied',no_show_count=?,"
                    "updated_tick=? WHERE id=?",
                    (count, int(tick), case_id),
                )

    def _mechanical_failure(self, case) -> str | None:
        case_id = int(case["id"])
        active_approval = (
            "AND (status<>'approved' OR EXISTS (SELECT 1 FROM civic_authorizations ca "
            "WHERE ca.case_id=service_cases.id AND ca.status IN ('active','consumed'))) "
            if self.engine_semantics_version >= 20 else "")
        earlier = self.store.query_one(
            "SELECT id FROM service_cases WHERE id<>? "
            "AND business_name=? COLLATE NOCASE "
            "AND status IN "
            "('applied','appointment_scheduled','submitted','under_review','approved') "
            + active_approval + "AND (created_tick<? OR (created_tick=? AND id<?)) "
            "ORDER BY created_tick,id LIMIT 1",
            (
                case_id,
                str(case["business_name"]),
                int(case["created_tick"]),
                int(case["created_tick"]),
                case_id,
            ),
        )
        firm = self.store.query_one(
            "SELECT id FROM firms WHERE name=? COLLATE NOCASE "
            "AND status<>'bankrupt' ORDER BY id LIMIT 1",
            (str(case["business_name"]),),
        )
        if earlier is not None or firm is not None:
            return "duplicate_name"
        if str(case["sector"]).lower() in self.prohibited_sectors:
            return "prohibited_sector"
        failure = self._lawyer_failure(int(case["lawyer_agent_id"]))
        if failure is not None:
            return failure
        checking_id = self.ledger.agent_checking_id(
            int(case["applicant_agent_id"]))
        if (
            checking_id is None
            or self.ledger.balance(checking_id)
            < int(case["opening_capital_cents"])
        ):
            return "insufficient_capital"
        return None

    def _lawyer_failure(self, agent_id: int) -> str | None:
        lawyer = self.store.query_one(
            "SELECT alive,age,occupation FROM agents WHERE id=?", (int(agent_id),))
        if (lawyer is None or not bool(lawyer["alive"])
                or str(lawyer["occupation"] or "").lower() != "lawyer"):
            return "dead_or_unqualified_lawyer"
        return None

    def _market_facts(self, case) -> dict[str, Any]:
        competitors = int(self.store.scalar(
            "SELECT COUNT(*) FROM firms WHERE status IN ('private','listed') "
            "AND lower(COALESCE(sector,''))=lower(?) AND region_id=?",
            (str(case["sector"]), int(case["region_id"])),
            default=0,
        ))
        inventory = int(self.store.scalar(
            "SELECT COALESCE(SUM(inventory),0) FROM firms "
            "WHERE status IN ('private','listed') "
            "AND lower(COALESCE(sector,''))=lower(?) AND region_id=?",
            (str(case["sector"]), int(case["region_id"])),
            default=0,
        ))
        return {
            "competitors": competitors,
            "inventory": inventory,
            "discretionary_competitor_floor": (
                self.discretionary_competitor_floor),
            "borderline": competitors >= self.discretionary_competitor_floor,
        }

    def _resolve_submitted_cases(self, tick: int) -> None:
        pending_status = "status IN ('submitted','under_review')" if self.engine_semantics_version >= 20 else "status='submitted'"
        cases = self.store.query(
            f"SELECT * FROM service_cases WHERE {pending_status} "
            "ORDER BY priority DESC,created_tick,id")
        for case in cases:
            case_id = int(case["id"])
            failure = self._mechanical_failure(case)
            if failure is not None:
                event_id = self._deny_case(tick, case_id, failure, actor_id=None)
                if self.engine_semantics_version >= 20:
                    self.store.execute("UPDATE institution_tasks SET status='cancelled',completed_tick=?,outcome_event_id=? "
                                       "WHERE source_case_id=? AND status IN ('pending','assigned')", (tick, event_id, case_id))
                continue
            if case["status"] == "under_review":
                continue
            facts = self._market_facts(case)
            if not bool(facts["borderline"]):
                self._approve_case(
                    tick, case_id, "clearly_compliant", actor_id=None)
                continue
            self.store.execute(
                "UPDATE service_cases SET status='under_review',updated_tick=? "
                "WHERE id=? AND status='submitted'",
                (int(tick), case_id),
            )
            self.store.execute(
                "INSERT OR IGNORE INTO institution_tasks "
                "(agency_id,task_type,source_case_id,priority,created_tick,due_tick,"
                "status,payload_json) VALUES "
                "(?,'decide_business_permit',?,?,?,?, 'pending',?)",
                (
                    int(case["agency_id"]),
                    case_id,
                    int(case["priority"]),
                    int(tick),
                    int(tick) + self.decision_sla_ticks,
                    _canonical_json({
                        "case_id": case_id,
                        "business_name": str(case["business_name"]),
                        "sector": str(case["sector"]),
                        "opening_capital_cents": int(
                            case["opening_capital_cents"]),
                        "market": facts,
                    }),
                ),
            )
            self._log_semantic(
                tick,
                "business_permit_referred",
                actor_type="agency",
                actor_id=int(case["agency_id"]),
                verb="referred",
                object_type="service_case",
                object_id=case_id,
                outcome="institutional_judgment_required",
                payload={
                    "applicant_agent_id": int(case["applicant_agent_id"]),
                    "market": facts,
                },
                phase="FINALIZE",
                subject_type="agent",
                subject_id=int(case["applicant_agent_id"]),
                importance=2.0,
            )

    def _approve_case(
        self,
        tick: int,
        case_id: int,
        reason_code: str,
        *,
        actor_id: int | None,
    ) -> tuple[int, int]:
        case = self.store.query_one(
            "SELECT * FROM service_cases WHERE id=?", (int(case_id),))
        if case is None or case["status"] not in {"submitted", "under_review"}:
            raise CityError("permit case cannot be approved from its current state")
        authorization_id = self.store.insert(
            "civic_authorizations",
            authorization_type="business_permit",
            holder_agent_id=int(case["applicant_agent_id"]),
            case_id=int(case_id),
            application_payload_json=str(case["application_payload_json"]),
            application_payload_hash=str(case["application_payload_hash"]),
            issued_tick=int(tick),
            expiry_tick=int(tick) + self.authorization_ttl_ticks,
            status="active",
        )
        event_id = self._log_semantic(
            tick,
            "business_permit_approved",
            actor_type="agent" if actor_id is not None else "agency",
            actor_id=(
                int(actor_id) if actor_id is not None
                else int(case["agency_id"])),
            verb="approved",
            object_type="service_case",
            object_id=int(case_id),
            outcome="authorization_issued",
            payload={
                "applicant_agent_id": int(case["applicant_agent_id"]),
                "authorization_id": authorization_id,
                "expiry_tick": int(tick) + self.authorization_ttl_ticks,
                "reason_code": reason_code,
                "decision_mode": (
                    "permit_clerk" if actor_id is not None else "mechanical"),
                "application_payload_hash": str(
                    case["application_payload_hash"]),
            },
            phase="EXECUTION" if actor_id is not None else "FINALIZE",
            subject_type="agent",
            subject_id=int(case["applicant_agent_id"]),
            importance=3.0,
        )
        self.store.execute(
            "UPDATE civic_authorizations SET issued_event_id=? WHERE id=?",
            (event_id, authorization_id),
        )
        self.store.execute(
            "UPDATE service_cases SET status='approved',updated_tick=?,decided_tick=?,"
            "decision='approve',reason_code=?,outcome_event_id=? WHERE id=?",
            (
                int(tick), int(tick), reason_code, event_id, int(case_id),
            ),
        )
        return authorization_id, event_id

    def _deny_case(
        self,
        tick: int,
        case_id: int,
        reason_code: str,
        *,
        actor_id: int | None,
    ) -> int:
        case = self.store.query_one(
            "SELECT * FROM service_cases WHERE id=?", (int(case_id),))
        if case is None or case["status"] not in {"submitted", "under_review"}:
            raise CityError("permit case cannot be denied from its current state")
        event_id = self._log_semantic(
            tick,
            "business_permit_denied",
            actor_type="agent" if actor_id is not None else "agency",
            actor_id=(
                int(actor_id) if actor_id is not None
                else int(case["agency_id"])),
            verb="denied",
            object_type="service_case",
            object_id=int(case_id),
            outcome=reason_code,
            payload={
                "applicant_agent_id": int(case["applicant_agent_id"]),
                "reason_code": reason_code,
                "decision_mode": (
                    "permit_clerk" if actor_id is not None else "mechanical"),
            },
            phase="EXECUTION" if actor_id is not None else "FINALIZE",
            subject_type="agent",
            subject_id=int(case["applicant_agent_id"]),
            importance=3.0,
        )
        self.store.execute(
            "UPDATE service_cases SET status='denied',updated_tick=?,decided_tick=?,"
            "decision='deny',reason_code=?,outcome_event_id=? WHERE id=?",
            (
                int(tick), int(tick), reason_code, event_id, int(case_id),
            ),
        )
        return event_id

    def _assign_tasks(self, tick: int, *, phase: str = "FINALIZE") -> None:
        tasks = self.store.query(
            "SELECT * FROM institution_tasks WHERE status='pending' "
            "ORDER BY priority DESC,created_tick,source_case_id,id")
        for task in tasks:
            clerk = self._first_local_candidate(
                "SELECT s.agent_id,COUNT(t.id) AS open_tasks "
                "FROM agency_staff s JOIN agents a ON a.id=s.agent_id "
                "LEFT JOIN institution_tasks t ON t.assigned_agent_id=s.agent_id "
                "AND t.status='assigned' "
                "WHERE s.agency_id=? AND s.role_key='permit_clerk' "
                "AND s.active=1 AND a.alive=1 "
                "GROUP BY s.agent_id ORDER BY open_tasks,s.agent_id",
                (int(task["agency_id"]),),
                identity="agent_id",
            )
            if clerk is None:
                continue
            agent_id = int(clerk["agent_id"])
            event_id = self._log_semantic(
                tick,
                "institution_task_assigned",
                actor_type="agency",
                actor_id=int(task["agency_id"]),
                verb="assigned",
                object_type="institution_task",
                object_id=int(task["id"]),
                outcome="permit_clerk_wake_required",
                payload={
                    "case_id": int(task["source_case_id"]),
                    "assigned_agent_id": agent_id,
                    "due_tick": int(task["due_tick"]),
                },
                phase=phase,
                subject_type="agent",
                subject_id=agent_id,
                importance=2.2,
            )
            self.store.execute(
                "UPDATE institution_tasks SET assigned_agent_id=?,assigned_tick=?,"
                "status='assigned',assigned_event_id=? WHERE id=? AND status='pending'",
                (agent_id, int(tick), event_id, int(task["id"])),
            )

    def _earliest_capacity(
        self, place_id: int, first_tick: int,
    ) -> tuple[int, int]:
        capacity = int(self.store.scalar(
            "SELECT capacity FROM places WHERE id=?", (int(place_id),),
            default=self.office_capacity))
        candidate = int(first_tick)
        while True:
            used = int(self.store.scalar(
                "SELECT COUNT(*) FROM service_appointments "
                "WHERE place_id=? AND scheduled_tick=? "
                "AND status IN ('scheduled','attended','no_show')",
                (int(place_id), candidate),
                default=0,
            ))
            if used < capacity:
                return candidate, used + 1
            candidate += 1

    def _schedule_appointments(self, tick: int) -> None:
        cases = self.store.query(
            "SELECT c.*,p.id AS place_id FROM service_cases c "
            "JOIN places p ON p.owner_type='agency' AND p.owner_id=c.agency_id "
            "AND p.kind='licensing_office' AND p.active=1 "
            "WHERE c.status='applied' "
            "ORDER BY c.priority DESC,c.created_tick,c.id")
        for case in cases:
            case_id = int(case["id"])
            attempt = int(case["no_show_count"]) + 1
            if attempt > self.max_no_shows:
                continue
            schedule_sequence = int(self.store.scalar(
                "SELECT COALESCE(MAX(schedule_sequence),0)+1 "
                "FROM service_appointments WHERE case_id=?",
                (case_id,),
                default=1,
            ))
            scheduled_tick, capacity_rank = self._earliest_capacity(
                int(case["place_id"]),
                int(tick) + self.appointment_lead_ticks,
            )
            lease_id = self._ensure_lease(
                agent_id=int(case["applicant_agent_id"]),
                place_id=int(case["place_id"]),
                slot="business",
                start_tick=scheduled_tick,
                end_tick=scheduled_tick,
                priority=100,
                source_type="appointment",
                source_id=case_id,
                created_tick=int(tick),
            )
            appointment_id = self.store.insert(
                "service_appointments",
                case_id=case_id,
                agency_id=int(case["agency_id"]),
                place_id=int(case["place_id"]),
                applicant_agent_id=int(case["applicant_agent_id"]),
                scheduled_tick=scheduled_tick,
                slot="business",
                attempt_number=attempt,
                schedule_sequence=schedule_sequence,
                capacity_rank=capacity_rank,
                lease_id=lease_id,
                status="scheduled",
                created_tick=int(tick),
            )
            event_id = self._log_semantic(
                tick,
                "civic_appointment_scheduled",
                actor_type="agency",
                actor_id=int(case["agency_id"]),
                verb="scheduled",
                object_type="service_appointment",
                object_id=appointment_id,
                outcome="applicant_wake_required",
                payload={
                    "case_id": case_id,
                    "applicant_agent_id": int(case["applicant_agent_id"]),
                    "place_id": int(case["place_id"]),
                    "scheduled_tick": scheduled_tick,
                    "slot": "business",
                    "attempt_number": attempt,
                    "schedule_sequence": schedule_sequence,
                    "capacity_rank": capacity_rank,
                },
                phase="FINALIZE",
                subject_type="agent",
                subject_id=int(case["applicant_agent_id"]),
                importance=2.5,
            )
            self.store.execute(
                "UPDATE service_appointments SET scheduled_event_id=? WHERE id=?",
                (event_id, appointment_id),
            )
            self.store.execute(
                "UPDATE service_cases SET status='appointment_scheduled',"
                "updated_tick=? WHERE id=? AND status='applied'",
                (int(tick), case_id),
            )
