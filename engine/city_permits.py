"""Nightly city reconciliation and business-permit intake, attendance, and decisions."""
from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from .city_models import (
    CityError,
    _canonical_json,
    _hash_json,
    canonical_application,
)
from .ledger import Leg, SYS_GOV


class _CityPermitsMixin:
    def run_nightly(self, tick: int) -> None:
        if not self.enabled:
            return
        self.store.execute(
            "UPDATE civic_authorizations SET status='expired' "
            "WHERE status='active' AND expiry_tick<?",
            (int(tick),),
        )
        expired = self.store.query(
            "SELECT id,holder_agent_id,case_id,expiry_tick FROM civic_authorizations "
            "WHERE status='expired' AND expiry_tick=? ORDER BY id",
            (int(tick) - 1,),
        )
        for authorization in expired:
            self._log_semantic(
                tick,
                "civic_authorization_expired",
                actor_type="government",
                actor_id=1,
                verb="expired",
                object_type="civic_authorization",
                object_id=int(authorization["id"]),
                outcome="expired",
                payload={
                    "holder_agent_id": int(authorization["holder_agent_id"]),
                    "case_id": int(authorization["case_id"]),
                    "expiry_tick": int(authorization["expiry_tick"]),
                },
                phase="NIGHT_CLOSE",
                subject_type="agent",
                subject_id=int(authorization["holder_agent_id"]),
                importance=2.0,
            )
        self._reconcile_applicants(tick)
        self._reconcile_staff(tick)
        self._sync_firm_workplaces(tick)
        self._sync_routine_leases(tick)
        self.establish_effective_presence(tick)

    def _reconcile_applicants(self, tick: int) -> None:
        deceased = self.store.query(
            "SELECT c.id,c.applicant_agent_id FROM service_cases c "
            "JOIN agents a ON a.id=c.applicant_agent_id "
            "WHERE a.alive=0 AND c.status IN "
            "('applied','appointment_scheduled','submitted','under_review') "
            "ORDER BY c.id")
        for case in deceased:
            self._abandon_case_after_death(tick, case)
        self.store.execute(
            "UPDATE civic_authorizations SET status='revoked' "
            "WHERE status='active' AND holder_agent_id IN "
            "(SELECT id FROM agents WHERE alive=0)")

        moved = self.store.query(
            "SELECT c.id,c.applicant_agent_id,c.region_id,a.region_id AS current_region,"
            "c.status FROM service_cases c JOIN agents a ON a.id=c.applicant_agent_id "
            "WHERE a.alive=1 AND a.region_id IS NOT NULL "
            "AND c.region_id<>a.region_id AND c.status IN "
            "('applied','appointment_scheduled','submitted','under_review') "
            "ORDER BY c.id")
        for case in moved:
            case_id = int(case["id"])
            region_id = int(case["current_region"])
            agency_id = self._agency_for_region(region_id)
            status = str(case["status"])
            if status == "appointment_scheduled":
                self._cancel_case_appointments(case_id, tick)
                status = "applied"
            self.store.execute(
                "UPDATE service_cases SET region_id=?,agency_id=?,status=?,updated_tick=? "
                "WHERE id=?",
                (region_id, agency_id, status, int(tick), case_id),
            )
            self.store.execute(
                "UPDATE institution_tasks SET agency_id=?,assigned_agent_id=NULL,"
                "assigned_tick=NULL,status='pending' "
                "WHERE source_case_id=? AND status='assigned'",
                (agency_id, case_id),
            )
            self._log_semantic(
                tick,
                "business_permit_case_transferred",
                actor_type="government",
                actor_id=1,
                verb="transferred",
                object_type="service_case",
                object_id=case_id,
                outcome="new_region",
                payload={
                    "applicant_agent_id": int(case["applicant_agent_id"]),
                    "from_region_id": int(case["region_id"]),
                    "to_region_id": region_id,
                    "agency_id": agency_id,
                },
                phase="NIGHT_CLOSE",
                subject_type="agent",
                subject_id=int(case["applicant_agent_id"]),
                importance=1.8,
            )

    def _abandon_case_after_death(self, tick: int, case, *, reason="applicant_deceased") -> None:
        self._abandon_personal_case(tick, case, reason=reason)

    def _abandon_personal_case(self, tick: int, case, *, reason: str) -> None:
        case_id = int(case["id"])
        self.store.execute(
            "UPDATE service_cases SET status='abandoned',updated_tick=?,"
            "decided_tick=?,decision='deny',reason_code=? "
            "WHERE id=?", (int(tick), int(tick), reason, case_id))
        self._cancel_case_appointments(case_id, tick)
        self.store.execute(
            "UPDATE institution_tasks SET status='cancelled',completed_tick=? "
            "WHERE source_case_id=? AND status IN ('pending','assigned')",
            (int(tick), case_id))
        event_id = self._log_semantic(
            tick, "business_permit_abandoned",
            actor_type="government", actor_id=1, verb="closed",
            object_type="service_case", object_id=case_id,
            outcome=reason,
            payload={"applicant_agent_id": int(case["applicant_agent_id"])},
            phase="NIGHT_CLOSE", subject_type="agent",
            subject_id=int(case["applicant_agent_id"]), importance=2.5)
        self.store.update("service_cases", case_id, outcome_event_id=event_id)

    def _revoke_authorization_after_death(self, tick: int, authorization, *, reason: str) -> None:
        self._revoke_personal_authorization(tick, authorization, reason=reason)

    def _revoke_personal_authorization(self, tick: int, authorization, *, reason: str) -> None:
        self.store.update("civic_authorizations", authorization["id"], status="revoked")
        self._log_semantic(
            tick, "civic_authorization_revoked", actor_type="government", actor_id=1,
            verb="revoked", object_type="civic_authorization", object_id=authorization["id"],
            outcome=reason, payload={"case_id": authorization["case_id"], "reason_code": reason},
            phase="NIGHT_CLOSE", subject_type="agent", subject_id=authorization["holder_agent_id"], importance=2.0)

    def _release_task_assignments(self, agent_id: int) -> None:
        self.store.execute(
            "UPDATE institution_tasks SET assigned_agent_id=NULL,"
            "assigned_tick=NULL,status='pending' "
            "WHERE assigned_agent_id=? AND status='assigned'", (int(agent_id),))

    def _end_staff_assignment(self, tick: int, staff) -> None:
        agent_id = int(staff["agent_id"])
        self.store.update("agency_staff", int(staff["id"]), active=0, ended_tick=int(tick))
        self._release_task_assignments(agent_id)
        self._log_semantic(
            tick, "agency_staff_ended",
            actor_type="agency", actor_id=int(staff["agency_id"]), verb="released",
            object_type="agent", object_id=agent_id, outcome="succession_required",
            payload={"region_id": int(staff["region_id"])}, phase="NIGHT_CLOSE",
            subject_type="agent", subject_id=agent_id, importance=2.0)

    def _first_local_candidate(self, sql, params, *, identity="id"):
        if self.e.engine_semantics_version != 21:
            return self.store.query_one(sql + " LIMIT 1", params)
        return next((row for row in self.store.query(sql, params)
                     if self.e.population.is_available(row[identity])), None)

    def _reconcile_staff(self, tick: int) -> None:
        invalid = self.store.query(
            "SELECT s.id,s.agent_id,s.agency_id,s.region_id "
            "FROM agency_staff s JOIN agents a ON a.id=s.agent_id "
            "WHERE s.active=1 AND (a.alive=0 OR a.region_id<>s.region_id "
            "OR COALESCE(a.role,'')<>'permit_clerk') ORDER BY s.id")
        for staff in invalid:
            self._end_staff_assignment(tick, staff)
        for region in self._region_rows():
            office = self._office_for_region(int(region["id"]))
            if office is not None:
                self._ensure_clerk(
                    region,
                    int(office["agency_id"]),
                    int(office["id"]),
                    tick=tick,
                    allow_promotion=True,
                )
        self._assign_tasks(tick, phase="NIGHT_CLOSE")

    # -- permit actions ----------------------------------------------------
    def _authorized_application(
        self, tick: int, actor_id: int, payload: dict[str, Any],
    ) -> bool:
        authorizations = getattr(
            self.e, "_business_permit_application_authorizations", {})
        expected = authorizations.get((int(tick), int(actor_id)))
        if (self.e.config.get("llm", {}).get("decision_policy") or {}).get("version") == "bounded-economic-choice-v4":
            choices = getattr(self.e, "_startup_action_authorizations", {}).get((int(tick), int(actor_id)), [])
            if any(option.get("type") == "apply_business_permit" and canonical_application(option) == payload for option in choices):
                return True
        return expected is not None and expected == payload

    def apply_business_permit(
        self, tick: int, actor_id: int, action: Mapping[str, Any],
    ) -> dict[str, Any]:
        if not self.enabled or not self.permits_required:
            return {"ok": False, "reason": "business permits are not enabled"}
        try:
            payload = canonical_application(action)
        except CityError as exc:
            return {"ok": False, "reason": str(exc)}
        if bool(self.e.config.get("entrepreneurship", {}).get("enabled", False)):
            if not self._authorized_application(tick, actor_id, payload):
                return {
                    "ok": False,
                    "reason": (
                        "apply_business_permit is available only from a supplied "
                        "entrepreneurship opportunity"),
                }
        agent = self.store.query_one(
            "SELECT * FROM agents WHERE id=?", (int(actor_id),))
        if agent is None or not bool(agent["alive"]):
            return {"ok": False, "reason": "applicant is not alive"}
        if agent["region_id"] is None:
            return {"ok": False, "reason": "applicant has no civic region"}
        if self.store.query_one(
                f"SELECT 1 FROM {self.e.business_control.table} WHERE {self.e.business_control.column}=? "
                "AND status<>'bankrupt' LIMIT 1", (int(actor_id),)):
            return {
                "ok": False,
                "reason": "founder already controls an active company",
            }
        if self.store.query_one(
                "SELECT 1 FROM service_cases WHERE applicant_agent_id=? "
                "AND status IN "
                "('applied','appointment_scheduled','submitted','under_review') "
                "LIMIT 1", (int(actor_id),)):
            return {"ok": False, "reason": "an active permit case already exists"}
        if self.store.query_one(
                "SELECT 1 FROM civic_authorizations WHERE holder_agent_id=? "
                "AND status='active' AND expiry_tick>=? LIMIT 1",
                (int(actor_id), int(tick))):
            return {
                "ok": False,
                "reason": "an active business permit authorization already exists",
            }
        checking_id = self.ledger.agent_checking_id(int(actor_id))
        if checking_id is None:
            return {"ok": False, "reason": "applicant has no checking account"}
        if self.ledger.balance(checking_id) < self.application_fee_cents:
            return {
                "ok": False,
                "reason": "insufficient funds for the non-refundable permit fee",
            }
        account = self.store.query_one(
            "SELECT currency_code FROM accounts WHERE id=?", (checking_id,))
        currency = str(account["currency_code"] or "USD")
        government_id = self.ledger.system_account(
            SYS_GOV, currency_code=currency)
        fee_transaction_id = self.ledger.post(
            int(tick),
            "business_permit_fee",
            [
                Leg(
                    checking_id,
                    -self.application_fee_cents,
                    "non-refundable business permit fee",
                ),
                Leg(
                    government_id,
                    self.application_fee_cents,
                    "business permit fee revenue",
                ),
            ],
            memo=f"agent {actor_id} business permit application",
        )
        region_id = int(agent["region_id"])
        agency_id = self._agency_for_region(region_id)
        payload_json = _canonical_json(payload)
        payload_hash = _hash_json(payload)
        case_id = self.store.insert(
            "service_cases",
            case_type="business_permit",
            agency_id=agency_id,
            applicant_agent_id=int(actor_id),
            region_id=region_id,
            priority=0,
            status="applied",
            created_tick=int(tick),
            updated_tick=int(tick),
            no_show_count=0,
            business_name=payload["name"],
            sector=payload["sector"],
            lawyer_agent_id=payload["lawyer_agent_id"],
            opening_capital_cents=payload["opening_capital"],
            business_idea_json=_canonical_json(payload["business_idea"]),
            application_payload_json=payload_json,
            application_payload_hash=payload_hash,
            fee_cents=self.application_fee_cents,
            fee_transaction_id=fee_transaction_id,
        )
        event_id = self._log_semantic(
            tick,
            "business_permit_applied",
            actor_type="agent",
            actor_id=int(actor_id),
            verb="applied_for",
            object_type="service_case",
            object_id=case_id,
            outcome="fee_paid",
            payload={
                "case_id": case_id,
                "agency_id": agency_id,
                "region_id": region_id,
                "fee_cents": self.application_fee_cents,
                "fee_transaction_id": fee_transaction_id,
                "business_name": payload["name"],
                "sector": payload["sector"],
                "application_payload_hash": payload_hash,
            },
            phase="EXECUTION",
            subject_type="agent",
            subject_id=int(actor_id),
            importance=2.5,
        )
        self.store.update(
            "service_cases", case_id, created_event_id=event_id)
        return {
            "ok": True,
            "case_id": case_id,
            "fee_cents": self.application_fee_cents,
            "status": "applied",
        }

    def attend_appointment(
        self, tick: int, actor_id: int, appointment_id: int,
    ) -> dict[str, Any]:
        if self.engine_semantics_version >= 18:
            return self.e.daily_time.attend(tick, actor_id, appointment_id,
                lambda: self._attend_appointment(tick, actor_id, appointment_id))
        return self._attend_appointment(tick, actor_id, appointment_id)

    def _attend_appointment(
        self, tick: int, actor_id: int, appointment_id: int,
    ) -> dict[str, Any]:
        if not self.enabled:
            return {"ok": False, "reason": "civic appointments are not enabled"}
        appointment = self.store.query_one(
            "SELECT ap.*,c.status AS case_status FROM service_appointments ap "
            "JOIN service_cases c ON c.id=ap.case_id WHERE ap.id=?",
            (int(appointment_id),),
        )
        if appointment is None:
            return {"ok": False, "reason": "appointment not found"}
        if int(appointment["applicant_agent_id"]) != int(actor_id):
            return {"ok": False, "reason": "appointment belongs to another applicant"}
        if appointment["status"] != "scheduled":
            return {"ok": False, "reason": "appointment is not scheduled"}
        if int(appointment["scheduled_tick"]) != int(tick):
            return {
                "ok": False,
                "reason": (
                    f"appointment is scheduled for tick "
                    f"{int(appointment['scheduled_tick'])}"),
            }
        if appointment["case_status"] != "appointment_scheduled":
            return {"ok": False, "reason": "permit case is not awaiting attendance"}
        case_id = int(appointment["case_id"])
        event_id = self._log_semantic(
            tick,
            "civic_appointment_attended",
            actor_type="agent",
            actor_id=int(actor_id),
            verb="attended",
            object_type="service_appointment",
            object_id=int(appointment_id),
            outcome="case_submitted",
            payload={
                "case_id": case_id,
                "agency_id": int(appointment["agency_id"]),
                "place_id": int(appointment["place_id"]),
                "attempt_number": int(appointment["attempt_number"]),
            },
            phase="EXECUTION",
            subject_type="agent",
            subject_id=int(actor_id),
            importance=2.5,
        )
        self.store.execute(
            "UPDATE service_appointments SET status='attended',attended_tick=?,"
            "outcome_event_id=? WHERE id=? AND status='scheduled'",
            (int(tick), event_id, int(appointment_id)),
        )
        self.store.execute(
            "UPDATE service_cases SET status='submitted',submitted_tick=?,"
            "updated_tick=? WHERE id=? AND status='appointment_scheduled'",
            (int(tick), int(tick), case_id),
        )
        return {
            "ok": True,
            "appointment_id": int(appointment_id),
            "case_id": case_id,
            "status": "submitted",
        }

    def decide_business_permit(
        self,
        tick: int,
        actor_id: int,
        case_id: int,
        decision: str,
        reason_code: str,
    ) -> dict[str, Any]:
        if not self.enabled:
            return {"ok": False, "reason": "business permits are not enabled"}
        decision = str(decision)
        reason_code = str(reason_code)
        valid_reasons = {
            "approve": {"market_capacity_supported"},
            "deny": {"market_capacity_constrained"},
        }
        if decision not in valid_reasons or reason_code not in valid_reasons[decision]:
            return {
                "ok": False,
                "reason": "decision and reason_code are not an allowed permit judgment",
            }
        task = self.store.query_one(
            "SELECT t.*,c.status AS case_status FROM institution_tasks t "
            "JOIN service_cases c ON c.id=t.source_case_id "
            "JOIN agency_staff s ON s.agent_id=t.assigned_agent_id "
            "AND s.agency_id=t.agency_id AND s.active=1 "
            "WHERE t.source_case_id=? AND t.task_type='decide_business_permit' "
            "AND t.status='assigned' AND t.assigned_agent_id=?",
            (int(case_id), int(actor_id)),
        )
        if task is None:
            return {"ok": False, "reason": "permit case is not assigned to this clerk"}
        if task["case_status"] != "under_review":
            return {"ok": False, "reason": "permit case is no longer under review"}
        if self.engine_semantics_version >= 20 and decision == "approve":
            case = self.store.query_one("SELECT * FROM service_cases WHERE id=?", (int(case_id),))
            failure = self._mechanical_failure(case)
            if failure is not None:
                return {"ok": False, "reason": failure}
        if decision == "approve":
            authorization_id, event_id = self._approve_case(
                tick, int(case_id), reason_code, actor_id=int(actor_id))
            result: dict[str, Any] = {
                "ok": True,
                "case_id": int(case_id),
                "decision": decision,
                "authorization_id": authorization_id,
            }
        else:
            event_id = self._deny_case(
                tick, int(case_id), reason_code, actor_id=int(actor_id))
            result = {
                "ok": True,
                "case_id": int(case_id),
                "decision": decision,
            }
        self.store.execute(
            "UPDATE institution_tasks SET status='completed',completed_tick=?,"
            "outcome_event_id=? WHERE id=? AND status='assigned'",
            (int(tick), event_id, int(task["id"])),
        )
        return result
