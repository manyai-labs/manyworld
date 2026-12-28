"""Places, offices, clerk staffing, firm workplaces, and routine occupancy leases."""
from __future__ import annotations

import hashlib
from typing import Any

from .city_models import (
    CityError,
    LONG_LEASE_END,
    SLOTS,
    _PAID_EVENING_MEMBERS,
    _canonical_json,
    _hash_json,
)
from .keyed_random import person_key
from .ledger import SYS_EXTERNAL
from .semantics import DISTRESS_CREDIT_GROWTH_SEMANTICS_VERSION


class _CityPlacesMixin:
    @staticmethod
    def _stable_fraction(*parts: Any) -> float:
        digest = hashlib.sha256(
            "|".join(str(part) for part in parts).encode("utf-8")).digest()
        return int.from_bytes(digest[:8], "big") / float(2**64 - 1)

    def _coordinates(self, region, place_key: str) -> tuple[float, float]:
        base_x = float(region["x"])
        base_y = float(region["y"])
        x = base_x + (self._stable_fraction(place_key, "x") - 0.5) * 0.18
        y = base_y + (self._stable_fraction(place_key, "y") - 0.5) * 0.18
        return round(max(0.02, min(0.98, x)), 6), round(
            max(0.02, min(0.98, y)), 6)

    def _ensure_place(
        self,
        *,
        place_key: str,
        region,
        name: str,
        kind: str,
        owner_type: str,
        owner_id: int | None,
        capacity: int | None,
        tick: int,
        metadata: dict | None = None,
    ) -> int:
        row = self.store.query_one(
            "SELECT id FROM places WHERE place_key=?", (place_key,))
        if row is not None:
            place_id = int(row["id"])
            self.store.update(
                "places", place_id, active=1, closed_tick=None,
                capacity=capacity, metadata_json=_canonical_json(metadata or {}))
            return place_id
        x, y = self._coordinates(region, place_key)
        return self.store.insert(
            "places",
            place_key=place_key,
            region_id=int(region["id"]),
            name=name,
            kind=kind,
            owner_type=owner_type,
            owner_id=owner_id,
            x=x,
            y=y,
            capacity=capacity,
            active=1,
            created_tick=int(tick),
            metadata_json=_canonical_json(metadata or {}),
        )

    def _region_rows(self) -> list:
        return self.store.query("SELECT * FROM regions ORDER BY id")

    def _office_for_region(self, region_id: int):
        return self.store.query_one(
            "SELECT p.*,a.id AS agency_id,a.name AS agency_name "
            "FROM places p JOIN agencies a "
            "ON p.owner_type='agency' AND p.owner_id=a.id "
            "WHERE p.region_id=? AND p.kind='licensing_office' AND p.active=1 "
            "ORDER BY p.id LIMIT 1",
            (int(region_id),),
        )

    def _agency_for_region(self, region_id: int) -> int:
        office = self._office_for_region(region_id)
        if office is None:
            raise CityError(f"region {region_id} has no licensing office")
        return int(office["agency_id"])

    # -- genesis and routine leases ---------------------------------------
    def initialize(self, tick: int = 0) -> None:
        if not self.enabled:
            return
        regions = self._region_rows()
        if not regions:
            raise CityError("city initialization requires at least one region")
        district_count = max(
            1, int(self.config.get("residential_districts_per_region", 4)))
        for region in regions:
            region_id = int(region["id"])
            region_key = str(region["region_key"])
            for index in range(district_count):
                self._ensure_place(
                    place_key=f"region:{region_key}:residential:{index + 1}",
                    region=region,
                    name=f"{region['name']} Residential District {index + 1}",
                    kind="residential_district",
                    owner_type="region",
                    owner_id=region_id,
                    capacity=None,
                    tick=tick,
                    metadata={"district_number": index + 1},
                )
            self._ensure_place(
                place_key=f"region:{region_key}:commons",
                region=region,
                name=f"{region['name']} Public Commons",
                kind="public_commons",
                owner_type="region",
                owner_id=region_id,
                capacity=None,
                tick=tick,
            )
            agency_name = f"{region['name']} Business Licensing Agency"
            agency = self.store.query_one(
                "SELECT id FROM agencies WHERE name=?", (agency_name,))
            if agency is None:
                leader = self.store.scalar(
                    "SELECT id FROM agents WHERE alive=1 AND role='gov_official' "
                    "AND region_id=? ORDER BY id LIMIT 1",
                    (region_id,),
                    default=None,
                )
                agency_id = self.store.insert(
                    "agencies",
                    name=agency_name,
                    mandate="Review and issue business operating permits.",
                    capacity=float(self.office_capacity),
                    leader_agent_id=int(leader) if leader is not None else None,
                )
            else:
                agency_id = int(agency["id"])
            office_id = self._ensure_place(
                place_key=f"region:{region_key}:licensing-office",
                region=region,
                name=f"{region['name']} Permit Office",
                kind="licensing_office",
                owner_type="agency",
                owner_id=agency_id,
                capacity=self.office_capacity,
                tick=tick,
                metadata={"service": "business_permit"},
            )
            self._ensure_clerk(
                region, agency_id, office_id, tick=tick, allow_promotion=False)
            if self.engine_semantics_version >= DISTRESS_CREDIT_GROWTH_SEMANTICS_VERSION:
                self._ensure_emergency_shelter(region, tick)
        self._sync_firm_workplaces(tick)
        self._sync_routine_leases(tick)
        self.establish_effective_presence(tick)
        if not self.store.query_one(
                "SELECT 1 FROM events WHERE kind='civic_city_initialized' LIMIT 1"):
            self._log_semantic(
                tick,
                "civic_city_initialized",
                actor_type="government",
                actor_id=1,
                verb="opened",
                object_type="city_service",
                object_id=1,
                outcome="ready",
                payload={
                    "places": int(self.store.scalar(
                        "SELECT COUNT(*) FROM places", default=0)),
                    "permit_offices": int(self.store.scalar(
                        "SELECT COUNT(*) FROM places "
                        "WHERE kind='licensing_office'", default=0)),
                    "permit_clerks": int(self.store.scalar(
                        "SELECT COUNT(*) FROM agency_staff "
                        "WHERE role_key='permit_clerk' AND active=1", default=0)),
                },
                phase="NIGHT_CLOSE",
                importance=3.0,
            )

    def _create_clerk(
        self, region, agency_id: int, office_id: int, tick: int,
    ) -> int:
        region_id = int(region["id"])
        sequence = int(self.store.scalar(
            "SELECT COUNT(*) FROM agency_staff WHERE region_id=? AND role_key='permit_clerk'",
            (region_id,), default=0)) + 1
        name = f"Permit Clerk {region['name']} {sequence}"
        age = 32 + int(self._stable_fraction(
            region["region_key"], "permit-clerk", sequence) * 24)
        agent_id = self.store.insert(
            "agents",
            name=name,
            kind="staff",
            occupation="permit clerk",
            role="permit_clerk",
            employer_id=None,
            age=age,
            health="healthy",
            dependents=0,
            personality_json=_canonical_json({
                "agency_id": agency_id,
                "region_id": region_id,
                "service": "business_permit",
            }),
            political_lean=0.0,
            media_diet_json="[]",
            risk_tolerance=0.5,
            cadence_json='{"act":1}',
            model_tier="strong",
            alive=1,
            retired=0,
            arrived_tick=int(tick),
            region_id=region_id,
            population_tier="core",
            pinned_core=1,
        )
        bank_id = self.store.scalar(
            "SELECT id FROM banks WHERE region_id=? AND status='open' ORDER BY id LIMIT 1",
            (region_id,), default=None)
        if bank_id is None:
            bank_id = self.store.scalar(
                "SELECT id FROM banks WHERE status='open' ORDER BY id LIMIT 1",
                default=None)
        currency = str(region["currency_code"] or "USD")
        checking_id = self.ledger.create_account(
            "agent",
            agent_id,
            "checking",
            bank_id=int(bank_id) if bank_id is not None else None,
            label=f"agent:{agent_id}:checking",
            opening_cents=150_000,
            funding_label=SYS_EXTERNAL,
            currency_code=currency,
        )
        self.store.update(
            "agents", agent_id, checking_account_id=checking_id)
        self.store.insert(
            "agency_staff",
            agency_id=int(agency_id),
            agent_id=agent_id,
            place_id=int(office_id),
            region_id=region_id,
            role_key="permit_clerk",
            effective_tick=int(tick),
            active=1,
            created_tick=int(tick),
        )
        self._log_semantic(
            tick,
            "agency_staff_appointed",
            actor_type="agency",
            actor_id=agency_id,
            verb="appointed",
            object_type="agent",
            object_id=agent_id,
            outcome="active",
            payload={
                "role_key": "permit_clerk",
                "region_id": region_id,
                "place_id": office_id,
            },
            phase="NIGHT_CLOSE",
            subject_type="agent",
            subject_id=agent_id,
            importance=2.0,
        )
        return agent_id

    def _promote_successor(
        self, region, agency_id: int, office_id: int, tick: int,
    ) -> int | None:
        adult_clause = "AND a.age>=18 " if self.engine_semantics_version >= 15 else ""
        if self.engine_semantics_version >= 20:
            adult_clause += (
                "AND a.retired=0 AND NOT EXISTS (SELECT 1 FROM employments e "
                "WHERE e.agent_id=a.id AND e.status='active') "
                "AND NOT EXISTS (SELECT 1 FROM firm_operations f "
                "WHERE f.operator_agent_id=a.id AND f.status IN ('private','listed')) ")
        row = self._first_local_candidate(
            "SELECT a.id FROM agents a "
            "LEFT JOIN agency_staff s ON s.agent_id=a.id AND s.active=1 "
            "WHERE a.alive=1 AND a.region_id=? AND a.employer_id IS NULL "
            "AND a.role IS NULL AND a.kind='citizen' AND s.id IS NULL "
            + adult_clause +
            "ORDER BY a.id",
            (int(region["id"]),),
        )
        if row is None:
            return None
        agent_id = int(row["id"])
        self.store.update(
            "agents",
            agent_id,
            kind="staff",
            occupation="permit clerk",
            role="permit_clerk",
            model_tier="strong",
            population_tier="core",
            pinned_core=1,
        )
        self.store.insert(
            "agency_staff",
            agency_id=int(agency_id),
            agent_id=agent_id,
            place_id=int(office_id),
            region_id=int(region["id"]),
            role_key="permit_clerk",
            effective_tick=int(tick),
            active=1,
            created_tick=int(tick),
        )
        self._log_semantic(
            tick,
            "agency_staff_succeeded",
            actor_type="agency",
            actor_id=agency_id,
            verb="reassigned",
            object_type="agent",
            object_id=agent_id,
            outcome="active",
            payload={
                "role_key": "permit_clerk",
                "region_id": int(region["id"]),
                "place_id": office_id,
            },
            phase="NIGHT_CLOSE",
            subject_type="agent",
            subject_id=agent_id,
            importance=2.5,
        )
        return agent_id

    def _ensure_clerk(
        self,
        region,
        agency_id: int,
        office_id: int,
        *,
        tick: int,
        allow_promotion: bool,
    ) -> int | None:
        row = self._first_local_candidate(
            "SELECT s.agent_id FROM agency_staff s JOIN agents a ON a.id=s.agent_id "
            "WHERE s.agency_id=? AND s.region_id=? AND s.role_key='permit_clerk' "
            "AND s.active=1 AND a.alive=1 AND a.region_id=? "
            "ORDER BY s.agent_id",
            (int(agency_id), int(region["id"]), int(region["id"])),
            identity="agent_id",
        )
        if row is not None:
            return int(row["agent_id"])
        promoted = (
            self._promote_successor(
                region, agency_id, office_id, tick)
            if allow_promotion else None
        )
        if promoted is not None:
            return promoted
        if self.engine_semantics_version >= 20 and (allow_promotion or tick > 0):
            # Post-genesis vacancies wait for an existing eligible adult; a
            # death must not manufacture a worker or an external cash grant.
            return None
        return self._create_clerk(
            region, agency_id, office_id, tick)

    def _sync_firm_workplaces(self, tick: int) -> None:
        firms = [] if self.construction_enabled else self.store.query(
                "SELECT f.*,r.id AS place_region_id,r.region_key,"
                "r.name AS region_name,r.x,r.y "
                "FROM firms f JOIN regions r ON r.id=f.region_id "
                "WHERE f.status<>'bankrupt' ORDER BY f.id")
        for firm in firms:
            if (self.e.engine_semantics_version >= 13
                    and self.e.config.get("urban_development", {}).get("enabled") and self.store.scalar(
                    "SELECT COUNT(*) FROM urban_construction_projects WHERE firm_id=? AND place_id IS NOT NULL",
                    (int(firm["id"]),), default=0)):
                continue

            region = dict(firm)
            region["id"] = int(firm["place_region_id"])
            self._ensure_place(
                place_key=f"firm:{int(firm['id'])}:workplace",
                region=region,
                name=f"{firm['name']} Workplace",
                kind="firm_workplace",
                owner_type="firm",
                owner_id=int(firm["id"]),
                capacity=None,
                tick=tick,
                metadata={"sector": str(firm["sector"] or "")},
            )
        if self.e.engine_semantics_version >= DISTRESS_CREDIT_GROWTH_SEMANTICS_VERSION and self.store.scalar(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='distressed_asset_auctions'"
        ):
            self.store.execute(
                "UPDATE places SET active=0,closed_tick=? "
                "WHERE kind='firm_workplace' AND active=1 AND owner_id IN "
                "(SELECT id FROM firms WHERE status='bankrupt') "
                "AND id NOT IN (SELECT place_id FROM distressed_asset_auctions "
                "WHERE status='auctioning' AND place_id IS NOT NULL)",
                (int(tick),),
            )
        else:
            self.store.execute(
                "UPDATE places SET active=0,closed_tick=? "
                "WHERE kind='firm_workplace' AND active=1 AND owner_id IN "
                "(SELECT id FROM firms WHERE status='bankrupt')",
                (int(tick),),
            )

    def register_firm_workplace(self, firm_id: int, tick: int) -> int | None:
        if not self.enabled:
            return None
        if self.construction_enabled:
            existing = self.store.scalar(
                "SELECT id FROM places WHERE owner_type='firm' AND owner_id=? "
                "AND kind='firm_workplace' AND active=1 ORDER BY id LIMIT 1",
                (int(firm_id),), default=None)
            return int(existing) if existing is not None else None
        firm = self.store.query_one(
            "SELECT f.*,r.id AS place_region_id,r.region_key,"
            "r.name AS region_name,r.x,r.y "
            "FROM firms f JOIN regions r ON r.id=f.region_id WHERE f.id=?",
            (int(firm_id),),
        )
        if firm is None:
            return None
        region = dict(firm)
        region["id"] = int(firm["place_region_id"])
        place_id = self._ensure_place(
            place_key=f"firm:{int(firm_id)}:workplace",
            region=region,
            name=f"{firm['name']} Workplace",
            kind="firm_workplace",
            owner_type="firm",
            owner_id=int(firm_id),
            capacity=None,
            tick=tick,
            metadata={"sector": str(firm["sector"] or "")},
        )
        self._sync_routine_leases(tick)
        return place_id

    def _lease_key(
        self,
        agent_id: int,
        place_id: int,
        slot: str,
        start_tick: int,
        end_tick: int,
        priority: int,
        source_type: str,
        source_id: int | None,
    ) -> str:
        return _hash_json({
            "agent_id": int(agent_id),
            "place_id": int(place_id),
            "slot": slot,
            "start_tick": int(start_tick),
            "end_tick": int(end_tick),
            "priority": int(priority),
            "source_type": source_type,
            "source_id": int(source_id) if source_id is not None else None,
        })

    def _check_population_lease_reuse(self, lease_id: int) -> None:
        if self.e.engine_semantics_version != 21:
            return
        if self.store.query_one(
                "SELECT 1 FROM population_commitment_endings "
                "WHERE kind='local_occupancy' AND source_id=? LIMIT 1", (lease_id,)):
            raise CityError("occupancy ended by departure requires a new interval")

    def _ensure_lease(
        self,
        *,
        agent_id: int,
        place_id: int,
        slot: str,
        start_tick: int,
        end_tick: int,
        priority: int,
        source_type: str,
        source_id: int | None,
        created_tick: int,
    ) -> int:
        if slot not in SLOTS:
            raise CityError(f"unsupported city slot: {slot}")
        if end_tick == LONG_LEASE_END and source_type != "appointment":
            existing = self.store.query_one(
                "SELECT id FROM occupancy_leases WHERE agent_id=? AND place_id=? "
                "AND slot=? AND source_type=? "
                "AND ((source_id IS NULL AND ? IS NULL) OR source_id=?) "
                "AND status='active' AND end_tick=? ORDER BY id DESC LIMIT 1",
                (
                    int(agent_id), int(place_id), slot, source_type,
                    int(source_id) if source_id is not None else None,
                    int(source_id) if source_id is not None else None,
                    LONG_LEASE_END,
                ),
            )
            if existing is not None:
                self._check_population_lease_reuse(int(existing["id"]))
                return int(existing["id"])
        dedupe = self._lease_key(
            agent_id, place_id, slot, start_tick, end_tick, priority,
            source_type, source_id)
        self.store.execute(
            "INSERT OR IGNORE INTO occupancy_leases "
            "(dedupe_key,agent_id,place_id,slot,start_tick,end_tick,priority,"
            "source_type,source_id,status,created_tick) "
            "VALUES (?,?,?,?,?,?,?,?,?,'active',?)",
            (
                dedupe, int(agent_id), int(place_id), slot, int(start_tick),
                int(end_tick), int(priority), source_type,
                int(source_id) if source_id is not None else None,
                int(created_tick),
            ),
        )
        row = self.store.query_one(
            "SELECT id,status FROM occupancy_leases WHERE dedupe_key=?",
            (dedupe,))
        lease_id = int(row["id"])
        if row["status"] != "active":
            self.store.update(
                "occupancy_leases", lease_id,
                status="active", ended_tick=None)
        return lease_id

    def _cancel_routine_except(
        self,
        agent_id: int,
        slot: str,
        desired_place_id: int,
        tick: int,
    ) -> None:
        self.store.execute(
            "UPDATE occupancy_leases SET status='cancelled',ended_tick=? "
            "WHERE agent_id=? AND slot=? AND status='active' "
            "AND source_type IN "
            "('routine_home','routine_work','agency_assignment','public_commons') "
            "AND place_id<>?",
            (int(tick), int(agent_id), slot, int(desired_place_id)),
        )

    def _ensure_emergency_shelter(self, region, tick: int) -> int:
        region_id = int(region["id"])
        region_key = str(region["region_key"])
        return self._ensure_place(
            place_key=f"region:{region_key}:shelter",
            region=region,
            name=f"{region['name']} Civic Emergency Shelter",
            kind="public_commons",
            owner_type="region",
            owner_id=region_id,
            capacity=None,
            tick=tick,
            metadata={"building_type": "emergency_shelter"},
        )

    def _emergency_shelter_place(self, region_id: int, tick: int) -> int | None:
        place_id = self.store.scalar(
            "SELECT id FROM places WHERE region_id=? AND kind='public_commons' "
            "AND active=1 AND metadata_json LIKE '%\"building_type\":\"emergency_shelter\"%' "
            "ORDER BY id LIMIT 1",
            (int(region_id),),
            default=None,
        )
        if place_id is not None:
            return int(place_id)
        region = self.store.query_one("SELECT * FROM regions WHERE id=?", (int(region_id),))
        if region is None:
            return None
        return self._ensure_emergency_shelter(region, tick)

    def _home_place(self, region_id: int, agent_id: int, tick=None, *, include_rental=True):
        if self.engine_semantics_version >= 24 and include_rental:
            rented = self.e.housing.home(self.store.tick if tick is None else tick, region_id, agent_id)
            if rented is not None:
                return int(rented)
        if self.engine_semantics_version >= 20 and self.construction_enabled:
            home = self.e.project_rights.household_home(region_id, agent_id)
            if home is not None:
                return int(home)
        if self.engine_semantics_version >= 15:
            # The household keeps its original district anchor. This is a
            # routine placement, not ownership of a newly granted dwelling.
            anchor = self.store.scalar(
                "SELECT original.agent_id FROM household_memberships current "
                "JOIN household_memberships original ON original.household_id=current.household_id "
                "WHERE current.agent_id=? AND current.left_tick IS NULL "
                "ORDER BY original.joined_tick,original.id LIMIT 1", (agent_id,))
            if anchor is not None:
                agent_id = int(anchor)
        if self.construction_enabled and self.engine_semantics_version < 20:
            completed = self.store.scalar(
                "SELECT place_id FROM construction_projects "
                "WHERE owner_type='agent' AND owner_id=? "
                "AND target_place_type='private_home' AND status='completed' "
                "AND place_id IS NOT NULL ORDER BY completed_tick DESC,id DESC LIMIT 1",
                (int(agent_id),), default=None)
            if completed is not None:
                return int(completed)
        rows = self.store.query(
            "SELECT id FROM places WHERE region_id=? "
            "AND kind='residential_district' AND active=1 "
            + ("AND NOT EXISTS (SELECT 1 FROM construction_projects cp WHERE cp.place_id=places.id "
               "AND cp.target_place_type='private_home') " if self.engine_semantics_version >= 20 else "")
            + "ORDER BY id",
            (int(region_id),),
        )
        if not rows:
            return None
        identity = person_key(self.store, agent_id) if self.engine_semantics_version >= 16 else agent_id
        index = int(self._stable_fraction(
            "home", region_id, identity) * len(rows)) % len(rows)
        return int(rows[index]["id"])

    def _business_place(self, agent, tick=None) -> tuple[int, str, int | None] | None:
        agent_id = int(agent["id"])
        if self.engine_semantics_version >= 15 and int(agent["age"]) < 18:
            home = self._home_place(int(agent["region_id"]), agent_id, tick, include_rental=False)
            return (home, "routine_home", int(agent["region_id"])) if home is not None else None
        staff = self.store.query_one(
            "SELECT place_id,agency_id FROM agency_staff "
            "WHERE agent_id=? AND active=1 ORDER BY id DESC LIMIT 1",
            (agent_id,),
        )
        if staff is not None:
            return (
                int(staff["place_id"]),
                "agency_assignment",
                int(staff["agency_id"]),
            )
        firm_id = None
        if agent["employer_id"] is not None:
            firm_id = int(agent["employer_id"])
        else:
            founded = self.store.scalar(
                f"SELECT id FROM {self.e.business_control.table} WHERE {self.e.business_control.column}=? "
                "AND status<>'bankrupt' ORDER BY id LIMIT 1",
                (agent_id,), default=None)
            if founded is not None:
                firm_id = int(founded)
        if self.engine_semantics_version >= 18 and tick is not None:
            work = self.e.daily_time.selected_work(agent_id, tick)
            firm_id = work["firm_id"] if work else None
        if firm_id is not None:
            workplace = self.store.scalar(
                "SELECT id FROM places WHERE owner_type='firm' AND owner_id=? "
                "AND kind='firm_workplace' AND active=1 ORDER BY id LIMIT 1",
                (firm_id,), default=None)
            if workplace is not None:
                return int(workplace), "routine_work", firm_id
        commons = self.store.scalar(
            "SELECT id FROM places WHERE region_id=? AND kind='public_commons' "
            "AND active=1 AND COALESCE(json_extract(metadata_json, '$.building_type'), '')<>'emergency_shelter' "
            "ORDER BY id LIMIT 1",
            (int(agent["region_id"]),), default=None)
        if commons is None:
            return None
        return int(commons), "public_commons", int(agent["region_id"])

    def _sync_routine_leases(self, tick: int, *, paid_evening_only=False) -> None:
        if not self.enabled:
            return
        member_filter = " AND id IN (" + _PAID_EVENING_MEMBERS + ")" if paid_evening_only else ""
        agents = self.store.query(
            "SELECT * FROM agents WHERE alive=1 AND region_id IS NOT NULL" + member_filter + " ORDER BY id",
            (int(tick),) if paid_evening_only else (),
        )
        if not paid_evening_only:
            self.store.execute(
                "UPDATE occupancy_leases SET status='cancelled',ended_tick=? "
                "WHERE status='active' AND agent_id IN "
                "(SELECT id FROM agents WHERE alive=0)",
                (int(tick),),
            )
        for agent in agents:
            agent_id = int(agent["id"])
            home_id = self._home_place(int(agent["region_id"]), agent_id, tick, include_rental=False)
            rental_home = (self.e.housing.home(tick, int(agent["region_id"]), agent_id)
                           if self.engine_semantics_version >= 24 else None)
            for slot in (("evening",) if paid_evening_only else ("morning", "evening")):
                # The rent decision occurs after morning/business presence
                # and delivered work were already recorded.
                rented = slot == "evening" and rental_home is not None
                evicted_to_shelter = (
                    slot == "evening"
                    and not rented
                    and self.engine_semantics_version >= DISTRESS_CREDIT_GROWTH_SEMANTICS_VERSION
                    and getattr(self, "credit_bureau", None) is not None
                    and self.credit_bureau.shelter_status(agent_id) == "emergency_shelter"
                )
                if evicted_to_shelter:
                    shelter_id = self._emergency_shelter_place(int(agent["region_id"]), tick)
                    if shelter_id is not None:
                        self._cancel_routine_except(agent_id, slot, shelter_id, tick)
                        self._ensure_lease(
                            agent_id=agent_id,
                            place_id=shelter_id,
                            slot=slot,
                            start_tick=int(tick),
                            end_tick=int(tick),
                            priority=10,
                            source_type="public_commons",
                            source_id=int(agent["region_id"]),
                            created_tick=int(tick),
                        )
                        continue
                desired_home = rental_home if rented else home_id
                if desired_home is not None:
                    self._cancel_routine_except(
                        agent_id, slot, desired_home, tick)
                    self._ensure_lease(
                        agent_id=agent_id,
                        place_id=desired_home,
                        slot=slot,
                        start_tick=int(tick),
                        end_tick=int(tick) if rented else LONG_LEASE_END,
                        priority=10,
                        source_type="routine_home",
                        source_id=int(agent["region_id"]),
                        created_tick=int(tick),
                    )
            if paid_evening_only:
                continue
            business = self._business_place(agent, tick)
            if business is not None:
                place_id, source_type, source_id = business
                self._cancel_routine_except(
                    agent_id, "business", place_id, tick)
                self._ensure_lease(
                    agent_id=agent_id,
                    place_id=place_id,
                    slot="business",
                    start_tick=int(tick),
                    end_tick=LONG_LEASE_END,
                    priority=60 if source_type == "agency_assignment" else (
                        50 if source_type == "routine_work" else 5),
                    source_type=source_type,
                    source_id=source_id,
                    created_tick=int(tick),
                )

    def cancel_local_occupancy(self, tick: int, agent_id: int) -> None:
        """End geographic occupancy without changing any property ownership."""
        self.store.execute(
            "UPDATE occupancy_leases SET status='cancelled',ended_tick=? "
            "WHERE agent_id=? AND status='active'", (int(tick), int(agent_id)))

    def establish_effective_presence(self, tick: int, *, paid_evening_only=False) -> None:
        if not self.enabled:
            return
        member_query = _PAID_EVENING_MEMBERS if paid_evening_only else ""
        scope = " AND l.slot='evening' AND l.agent_id IN (" + member_query + ")" if member_query else ""
        selection = (
            "SELECT ?,slot,agent_id,place_id,id,priority,source_type FROM ("
            " SELECT l.*,ROW_NUMBER() OVER ("
            "  PARTITION BY l.agent_id,l.slot "
            "  ORDER BY l.priority DESC,l.start_tick DESC,l.id DESC"
            " ) AS rn "
            " FROM occupancy_leases l "
            " JOIN agents a ON a.id=l.agent_id AND a.alive=1 "
            " JOIN places p ON p.id=l.place_id AND p.active=1 "
            " WHERE l.status='active' AND l.start_tick<=? AND l.end_tick>=?" + scope +
            ") ranked WHERE rn=1 ORDER BY agent_id,slot"
        )
        parameters = (int(tick), int(tick), int(tick))
        if paid_evening_only:
            self.store.execute("DELETE FROM effective_presence WHERE tick=? AND slot='evening' "
                               "AND agent_id IN (" + member_query + ")", (int(tick), int(tick)))
            parameters += (int(tick),)
        else:
            self.store.execute("DELETE FROM effective_presence WHERE tick=?", (int(tick),))
        insert = ("INSERT INTO effective_presence "
                  "(tick,slot,agent_id,place_id,lease_id,priority,source_type) ")
        self.store.execute(insert + selection, parameters)
