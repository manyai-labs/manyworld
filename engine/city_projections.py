"""Read-only city snapshots, viewer projections, map data, and semantic event logs."""
from __future__ import annotations

from typing import Any

from .civic_authority import agency_leaders_before_death
from .city_models import (
    CityError,
    SLOTS,
)
from .store import load_json


class _CityProjectionsMixin:
    def _service_case_snapshot(
            self, tick: int, agency_id: int | None = None) -> dict[str, Any]:
        """Reconstruct public queue state without leaking later case outcomes."""
        as_of = int(tick)
        scope = "created_tick<=?"
        scope_params: list[Any] = [as_of]
        if agency_id is not None:
            scope += " AND agency_id=?"
            scope_params.append(int(agency_id))

        if as_of >= int(self.store.tick):
            counts = {
                str(row["status"]): int(row["count"])
                for row in self.store.query(
                    f"SELECT status,COUNT(*) AS count FROM service_cases "
                    f"WHERE {scope} GROUP BY status ORDER BY status",
                    tuple(scope_params),
                )
            }
            open_predicate = (
                f"{scope} AND status IN "
                "('applied','appointment_scheduled','submitted','under_review')"
            )
            open_params = tuple(scope_params)
            resolution = "exact"
        else:
            reconstructed_status = (
                "CASE "
                "WHEN status IN ('approved','denied') "
                "AND decided_tick IS NOT NULL AND decided_tick<=? THEN status "
                "WHEN status IN ('abandoned','withdrawn') "
                "AND updated_tick<=? THEN status "
                "ELSE 'open' END"
            )
            counts = {
                str(row["status"]): int(row["count"])
                for row in self.store.query(
                    f"SELECT {reconstructed_status} AS status,COUNT(*) AS count "
                    f"FROM service_cases WHERE {scope} "
                    "GROUP BY 1 ORDER BY 1",
                    (as_of, as_of, *scope_params),
                )
            }
            open_predicate = (
                f"{scope} AND NOT ("
                "(status IN ('approved','denied') "
                "AND decided_tick IS NOT NULL AND decided_tick<=?) OR "
                "(status IN ('abandoned','withdrawn') AND updated_tick<=?))"
            )
            open_params = (*scope_params, as_of, as_of)
            resolution = "terminal_and_open"

        depth = int(self.store.scalar(
            f"SELECT COUNT(*) FROM service_cases WHERE {open_predicate}",
            open_params,
            default=0,
        ))
        oldest = self.store.scalar(
            f"SELECT MIN(created_tick) FROM service_cases WHERE {open_predicate}",
            open_params,
            default=None,
        )
        return {
            "queue_depth": depth,
            "oldest_created_tick": int(oldest) if oldest is not None else None,
            "cases_by_status": counts,
            "case_status_resolution": resolution,
        }

    def public_summary(self, tick: int | None = None) -> dict[str, Any]:
        as_of = int(self.store.tick if tick is None else tick)
        if not self.enabled:
            return {
                "enabled": False,
                "tick": as_of,
                "queue": {"depth": 0, "oldest_age_ticks": 0},
                "cases_by_status": {},
                "case_status_resolution": "exact",
                "offices": [],
            }
        case_snapshot = self._service_case_snapshot(as_of)
        offices = []
        for office in self.store.query(
                "SELECT p.id,p.name,p.region_id,p.capacity,p.x,p.y,"
                "a.id AS agency_id,a.name AS agency_name "
                "FROM places p JOIN agencies a ON a.id=p.owner_id "
                "WHERE p.kind='licensing_office' AND p.created_tick<=? "
                "AND (p.closed_tick IS NULL OR p.closed_tick>?) ORDER BY p.id",
                (as_of, as_of)):
            office_snapshot = self._service_case_snapshot(
                as_of, int(office["agency_id"]))
            scheduled = int(self.store.scalar(
                "SELECT COUNT(*) FROM service_appointments "
                "WHERE place_id=? AND scheduled_tick=? "
                "AND status IN ('scheduled','attended','no_show')",
                (int(office["id"]), as_of), default=0))
            occupancy = int(self.store.scalar(
                "SELECT COUNT(*) FROM effective_presence WHERE tick=? "
                "AND place_id=? AND slot='business'",
                (as_of, int(office["id"])), default=0))
            offices.append({
                "place_id": int(office["id"]),
                "name": str(office["name"]),
                "region_id": int(office["region_id"]),
                "agency_id": int(office["agency_id"]),
                "agency_name": str(office["agency_name"]),
                "capacity": int(office["capacity"] or self.office_capacity),
                "scheduled_today": scheduled,
                "occupancy": occupancy,
                "queue_depth": office_snapshot["queue_depth"],
                "case_status_resolution": office_snapshot[
                    "case_status_resolution"],
                "x": float(office["x"]),
                "y": float(office["y"]),
            })
        return {
            "enabled": True,
            "tick": as_of,
            "queue": {
                "depth": case_snapshot["queue_depth"],
                "oldest_age_ticks": (
                    max(0, as_of - case_snapshot["oldest_created_tick"])
                    if case_snapshot["oldest_created_tick"] is not None else 0),
            },
            "cases_by_status": case_snapshot["cases_by_status"],
            "case_status_resolution": case_snapshot["case_status_resolution"],
            "offices": offices,
        }

    @staticmethod
    def _case_view(row) -> dict[str, Any]:
        return {
            "id": int(row["id"]),
            "case_type": str(row["case_type"]),
            "agency_id": int(row["agency_id"]),
            "applicant_agent_id": int(row["applicant_agent_id"]),
            "region_id": int(row["region_id"]),
            "priority": int(row["priority"]),
            "status": str(row["status"]),
            "created_tick": int(row["created_tick"]),
            "submitted_tick": (
                int(row["submitted_tick"])
                if row["submitted_tick"] is not None else None),
            "decided_tick": (
                int(row["decided_tick"])
                if row["decided_tick"] is not None else None),
            "no_show_count": int(row["no_show_count"]),
            "business_name": str(row["business_name"]),
            "sector": str(row["sector"]),
            "lawyer_agent_id": int(row["lawyer_agent_id"]),
            "opening_capital_cents": int(row["opening_capital_cents"]),
            "business_idea": load_json(row["business_idea_json"], {}) or {},
            "decision": row["decision"],
            "reason_code": row["reason_code"],
            "created_event_id": (
                int(row["created_event_id"])
                if row["created_event_id"] is not None else None),
            "outcome_event_id": (
                int(row["outcome_event_id"])
                if row["outcome_event_id"] is not None else None),
        }

    def cases_for_viewer(
        self, viewer_agent_id: int | None, tick: int | None = None,
    ) -> dict[str, Any]:
        as_of = int(self.store.tick if tick is None else tick)
        if not self.enabled or viewer_agent_id is None:
            return {
                "visibility": "public",
                "items": [],
                "summary": self.public_summary(as_of),
            }
        agent = self.store.query_one(
            "SELECT id,role FROM agents WHERE id=?", (int(viewer_agent_id),))
        if agent is None:
            raise CityError("viewer agent not found")
        leader = self.store.query_one(
            "SELECT id FROM agencies WHERE leader_agent_id=? ORDER BY id LIMIT 1",
            (int(viewer_agent_id),),
        )
        if leader is not None:
            return {
                "visibility": "agency_leader_aggregate",
                "items": [],
                "summary": self.public_summary(as_of),
            }
        staff = self.store.query_one(
            "SELECT agency_id FROM agency_staff WHERE agent_id=? "
            "AND role_key='permit_clerk' AND active=1",
            (int(viewer_agent_id),),
        )
        if staff is not None:
            rows = self.store.query(
                "SELECT c.* FROM service_cases c JOIN institution_tasks t "
                "ON t.source_case_id=c.id WHERE t.assigned_agent_id=? "
                "AND c.created_tick<=? ORDER BY c.priority DESC,c.created_tick,c.id",
                (int(viewer_agent_id), as_of),
            )
            return {
                "visibility": "assigned_clerk",
                "items": [self._case_view(row) for row in rows],
            }
        rows = self.store.query(
            "SELECT * FROM service_cases WHERE applicant_agent_id=? "
            "AND created_tick<=? ORDER BY created_tick DESC,id DESC",
            (int(viewer_agent_id), as_of),
        )
        return {
            "visibility": "applicant",
            "items": [self._case_view(row) for row in rows],
        }

    def attention_projection(
        self, agent_id: int, tick: int | None = None,
    ) -> dict[str, Any]:
        as_of = int(self.store.tick if tick is None else tick)
        lanes = self.attention_for_agent(agent_id, as_of)
        persisted = self.store.query_one(
            "SELECT id,context_key,tick,purpose,decision_id "
            "FROM attention_contexts WHERE agent_id=? AND tick<=? "
            "ORDER BY tick DESC,id DESC LIMIT 1",
            (int(agent_id), as_of),
        )
        return {
            "agent_id": int(agent_id),
            "tick": as_of,
            "lane_limit": self.lane_limit,
            "lanes": lanes,
            "last_decision_context": (
                {
                    "id": int(persisted["id"]),
                    "context_key": str(persisted["context_key"]),
                    "tick": int(persisted["tick"]),
                    "purpose": str(persisted["purpose"]),
                    "decision_id": (
                        int(persisted["decision_id"])
                        if persisted["decision_id"] is not None else None),
                }
                if persisted is not None else None
            ),
        }

    def place_detail(self, place_id: int, tick: int) -> dict[str, Any] | None:
        row = self.store.query_one(
            "SELECT * FROM places WHERE id=?", (int(place_id),))
        if (row is None
                or int(row["created_tick"]) > int(tick)
                or (row["closed_tick"] is not None
                    and int(row["closed_tick"]) <= int(tick))):
            return None
        occupancy = {
            slot: int(self.store.scalar(
                "SELECT COUNT(*) FROM effective_presence "
                "WHERE tick=? AND place_id=? AND slot=?",
                (int(tick), int(place_id), slot), default=0))
            for slot in SLOTS
        }
        detail = {
            **dict(row),
            "metadata": load_json(row["metadata_json"], {}) or {},
            "occupancy": occupancy,
        }
        detail.pop("metadata_json", None)
        if self.engine_semantics_version >= 22:
            school = self.e.education.school_at(place_id, tick)
            if school is not None:
                detail["education"] = school
        if self.engine_semantics_version >= 23 and row["kind"] == "firm_workplace" and row["owner_type"] == "firm":
            production = self.e.production_network.site_at(row["owner_id"], tick)
            if production is not None:
                detail["production_network"] = production
        if row["kind"] == "licensing_office":
            case_snapshot = self._service_case_snapshot(
                int(tick), int(row["owner_id"]))
            detail["queue_depth"] = case_snapshot["queue_depth"]
            detail["case_status_resolution"] = case_snapshot[
                "case_status_resolution"]
        return detail

    def agency_detail(self, agency_id: int, tick: int) -> dict[str, Any] | None:
        agency = self.store.query_one(
            "SELECT * FROM agencies WHERE id=?", (int(agency_id),))
        if agency is None:
            return None
        agency = dict(agency)
        if self.engine_semantics_version >= 20:
            prior_leaders = agency_leaders_before_death(self.store, tick)
            if agency_id in prior_leaders:
                agency["leader_agent_id"] = prior_leaders[agency_id]
        staff = int(self.store.scalar(
            "SELECT COUNT(*) FROM agency_staff WHERE agency_id=? "
            "AND effective_tick<=? AND (ended_tick IS NULL OR ended_tick>?)",
            (int(agency_id), int(tick), int(tick)), default=0))
        case_snapshot = self._service_case_snapshot(int(tick), int(agency_id))
        return {
            **dict(agency),
            "active_staff": staff,
            "queue_depth": case_snapshot["queue_depth"],
            "cases_by_status": case_snapshot["cases_by_status"],
            "case_status_resolution": case_snapshot["case_status_resolution"],
        }

    def map_places(self, tick: int) -> list[dict[str, Any]]:
        if not self.enabled:
            return []
        items = []
        for row in self.store.query(
                "SELECT * FROM places WHERE created_tick<=? "
                "AND (closed_tick IS NULL OR closed_tick>?) ORDER BY id",
                (int(tick), int(tick))):
            item = dict(row)
            item["metadata"] = load_json(item.pop("metadata_json", None), {}) or {}
            item["occupancy"] = {
                slot: int(self.store.scalar(
                    "SELECT COUNT(*) FROM effective_presence "
                    "WHERE tick=? AND place_id=? AND slot=?",
                    (int(tick), int(row["id"]), slot), default=0))
                for slot in SLOTS
            }
            if row["kind"] == "licensing_office":
                case_snapshot = self._service_case_snapshot(
                    int(tick), int(row["owner_id"]))
                item["queue_depth"] = case_snapshot["queue_depth"]
                item["case_status_resolution"] = case_snapshot[
                    "case_status_resolution"]
            if self.engine_semantics_version >= 22:
                school = self.e.education.school_at(row["id"], tick)
                if school is not None:
                    item["education"] = school
            if self.engine_semantics_version >= 23 and row["kind"] == "firm_workplace" and row["owner_type"] == "firm":
                production = self.e.production_network.site_at(row["owner_id"], tick)
                if production is not None:
                    item["production_network"] = production
            items.append(item)
        return items

    def map_presence(self, tick: int, *, public: bool = True) -> list[dict[str, Any]]:
        if not self.enabled:
            return []
        rows = self.store.query(
            "SELECT ep.tick,ep.slot,ep.agent_id,a.name,a.role,a.occupation,"
            "ep.place_id,p.name AS place_name,p.kind AS place_kind,p.x,p.y,"
            "ep.source_type,ep.priority "
            "FROM effective_presence ep JOIN agents a ON a.id=ep.agent_id "
            "JOIN places p ON p.id=ep.place_id "
            "WHERE ep.tick=? ORDER BY ep.slot,ep.place_id,ep.agent_id",
            (int(tick),),
        )
        if not public:
            return [dict(row) for row in rows]
        private_rental_presence: set[tuple[int, int]] = set()
        if self.engine_semantics_version >= 24:
            # Peripheral tenants remain represented by regional occupancy,
            # not named agent/place pairs in either public map endpoint.
            private_rental_presence = {(row["agent_id"], row["place_id"]) for row in self.store.query(
                "SELECT ep.agent_id,ep.place_id FROM effective_presence ep "
                "JOIN agents a ON a.id=ep.agent_id JOIN construction_projects p ON p.place_id=ep.place_id "
                "JOIN construction_material_terms t ON t.project_id=p.id "
                "WHERE ep.tick=? AND ep.slot='evening' AND t.daily_rent_cents IS NOT NULL "
                "AND COALESCE(a.population_tier,'periphery')<>'core' AND COALESCE(a.pinned_core,0)<>1", (tick,))}
        visible = [
            dict(row) for row in rows
            if row["place_kind"] != "licensing_office"
            and (row["agent_id"], row["place_id"]) not in private_rental_presence
        ]
        for row in self.store.query(
                "SELECT ep.slot,ep.place_id,p.name AS place_name,p.kind AS place_kind,"
                "p.x,p.y,COUNT(*) AS occupancy "
                "FROM effective_presence ep JOIN places p ON p.id=ep.place_id "
                "WHERE ep.tick=? AND p.kind='licensing_office' "
                "GROUP BY ep.slot,ep.place_id,p.name,p.kind,p.x,p.y "
                "ORDER BY ep.slot,ep.place_id",
                (int(tick),)):
            visible.append({
                "tick": int(tick),
                "slot": str(row["slot"]),
                "agent_id": None,
                "name": None,
                "role": None,
                "occupation": None,
                "place_id": int(row["place_id"]),
                "place_name": str(row["place_name"]),
                "place_kind": str(row["place_kind"]),
                "x": float(row["x"]),
                "y": float(row["y"]),
                "source_type": "privacy_aggregate",
                "priority": None,
                "occupancy": int(row["occupancy"]),
            })
        return visible

    def record_metrics(self, tick: int) -> None:
        queue = self.public_summary(tick)["queue"]
        self.store.record_metric(
            tick, "civic_queue_depth", float(queue["depth"]))
        self.store.record_metric(
            tick, "civic_oldest_queue_age_ticks",
            float(queue["oldest_age_ticks"]))
        self.store.record_metric(
            tick,
            "civic_peak_queue_age_ticks",
            max(
                float(queue["oldest_age_ticks"]),
                self.store.metric_latest(
                    "civic_peak_queue_age_ticks", 0.0),
            ),
        )
        self.store.record_metric(
            tick,
            "civic_peak_queue_depth",
            max(
                float(queue["depth"]),
                self.store.metric_latest("civic_peak_queue_depth", 0.0),
            ),
        )
        approval_latency = self.store.scalar(
            "SELECT AVG(decided_tick-created_tick) FROM service_cases "
            "WHERE status='approved' AND decided_tick IS NOT NULL",
            default=0.0)
        self.store.record_metric(
            tick,
            "civic_approval_latency_ticks",
            float(approval_latency or 0.0),
        )
        denials = int(self.store.scalar(
            "SELECT COUNT(*) FROM service_cases WHERE status='denied'",
            default=0))
        self.store.record_metric(
            tick, "civic_permit_denials", float(denials))
        lost = int(self.store.scalar(
            "SELECT COUNT(*) FROM effective_presence ep "
            "JOIN places p ON p.id=ep.place_id "
            "JOIN employments e ON e.agent_id=ep.agent_id AND e.status='active' "
            "WHERE ep.tick<=? AND ep.slot='business' "
            "AND p.kind='licensing_office'",
            (int(tick),), default=0))
        self.store.record_metric(
            tick, "civic_lost_production_worker_days", float(lost))
        entry_delay = self.store.scalar(
            "SELECT AVG(f.founded_tick-a.arrived_tick) FROM firms f "
            "JOIN agents a ON a.id=f.founder_agent_id "
            "WHERE f.founder_agent_id IS NOT NULL",
            default=0.0,
        )
        self.store.record_metric(
            tick,
            "civic_firm_entry_delay_ticks",
            float(entry_delay or 0.0),
        )
        used = int(self.store.scalar(
            "SELECT COUNT(*) FROM service_appointments "
            "WHERE scheduled_tick<=? "
            "AND status IN ('scheduled','attended','no_show')",
            (int(tick),), default=0))
        capacity = int(self.store.scalar(
            "SELECT COALESCE(SUM(capacity),0) FROM places "
            "WHERE kind='licensing_office' AND active=1",
            default=0))
        capacity_days = capacity * max(1, int(tick) + 1)
        utilization = float(used / capacity_days) if capacity_days else 0.0
        self.store.record_metric(
            tick, "civic_office_utilization", utilization)

    # -- event receipts ----------------------------------------------------
    def _log_semantic(
        self,
        tick: int,
        kind: str,
        *,
        actor_type: str,
        actor_id: int,
        verb: str,
        object_type: str,
        object_id: int,
        outcome: str,
        payload: dict[str, Any] | None = None,
        phase: str,
        subject_type: str | None = None,
        subject_id: int | None = None,
        importance: float = 1.0,
    ) -> int:
        body = dict(payload or {})
        body["semantic_receipt"] = {
            "actor": {"type": actor_type, "id": int(actor_id)},
            "verb": str(verb),
            "object": {"type": object_type, "id": int(object_id)},
            "outcome": str(outcome),
        }
        return self.store.log_event(
            int(tick),
            kind,
            body,
            phase=phase,
            subject_type=subject_type or object_type,
            subject_id=(
                int(subject_id) if subject_id is not None else int(object_id)),
            importance=float(importance),
        )
