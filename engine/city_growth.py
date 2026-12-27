"""Organic city pressure metrics, scarcity rent multipliers, and expansion signals (Semantics 31+).

Computes per-region housing occupancy, scarcity rent multipliers, hospital and
university capacity load, commercial vacancy, and outer parcel ring index so
native LLM/scripted founders and external agents see actionable signals to build
housing/clinics/campuses, connect corridors, or charter satellite cities.
"""
from __future__ import annotations

import json
import re
from typing import Any

from .semantics import DISTRESS_CREDIT_GROWTH_SEMANTICS_VERSION
from .store import Store

_RING_RE = re.compile(r":ring:(\d+):")

DEFAULT_BASE_UNITS_PER_DISTRICT = 16
DEFAULT_CHARTER_POPULATION_THRESHOLD = 90
DEFAULT_CHARTER_RING_THRESHOLD = 2


def _parcel_ring(parcel_key: str) -> int:
    match = _RING_RE.search(str(parcel_key or ""))
    return int(match.group(1)) if match else 0


class CityGrowthAdvisor:
    """Deterministic city-growth telemetry and expansion advisor (Semantics 31+)."""

    def __init__(self, economy: Any) -> None:
        self.e = economy
        self.store: Store = economy.store
        self.engine_semantics_version = int(economy.engine_semantics_version)
        cfg = economy.config.get("city_growth")
        cfg = cfg if isinstance(cfg, dict) else {}
        self.enabled = (
            self.engine_semantics_version >= DISTRESS_CREDIT_GROWTH_SEMANTICS_VERSION
            and bool(cfg.get("enabled", True))
        )
        self.base_units_per_district = max(
            1, int(cfg.get("base_units_per_district", DEFAULT_BASE_UNITS_PER_DISTRICT))
        )
        self.charter_population_threshold = max(
            20, int(cfg.get("charter_population_threshold", DEFAULT_CHARTER_POPULATION_THRESHOLD))
        )
        self.charter_ring_threshold = max(
            1, int(cfg.get("charter_ring_threshold", DEFAULT_CHARTER_RING_THRESHOLD))
        )

    def _has_tables(self) -> bool:
        return bool(
            self.store.scalar(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='city_pressure_snapshots'"
            )
        )

    def _require_tables(self) -> None:
        if self.enabled and not self._has_tables():
            raise RuntimeError(
                "Semantics 31 city growth advisor requires v042 city_pressure_snapshots table"
            )

    def compute_region_pressure(self, region_id: int, tick: int) -> dict[str, Any]:
        """Compute deterministic infrastructure and land pressure metrics for one region."""
        rid = int(region_id)
        population = int(
            self.store.scalar(
                "SELECT COUNT(*) FROM agents WHERE alive=1 AND region_id=?",
                (rid,),
                default=0,
            )
            or 0
        )

        district_count = int(
            self.store.scalar(
                "SELECT COUNT(*) FROM places WHERE active=1 AND region_id=? "
                "AND kind='residential_district' "
                "AND COALESCE(json_extract(metadata_json, '$.building_type'), '') "
                "NOT IN ('residential_housing','housing','private_home') "
                "AND COALESCE(json_extract(metadata_json, '$.template_key'), '') "
                "NOT IN ('housing','private_home')",
                (rid,),
                default=0,
            )
            or 0
        )
        housing_place_cap = int(
            self.store.scalar(
                "SELECT COALESCE(SUM(COALESCE(capacity, 16)), 0) FROM places "
                "WHERE active=1 AND region_id=? "
                "AND (kind='residential_housing' "
                "OR json_extract(metadata_json, '$.building_type') IN ('residential_housing','housing') "
                "OR json_extract(metadata_json, '$.template_key')='housing')",
                (rid,),
                default=0,
            )
            or 0
        )
        private_homes = int(
            self.store.scalar(
                "SELECT COUNT(*) FROM construction_projects "
                "WHERE region_id=? AND target_place_type='private_home' AND status='completed'",
                (rid,),
                default=0,
            )
            or 0
        )
        housing_capacity = max(
            1,
            district_count * self.base_units_per_district + housing_place_cap + private_homes * 4,
        )
        raw_occ_bps = int(round((population * 10_000) / housing_capacity))
        housing_occupancy_bps = max(0, min(10_000, raw_occ_bps))
        market_rent_multiplier_bps = max(
            10_000,
            min(25_000, 10_000 + max(0, raw_occ_bps - 7_500) * 2),
        )

        sick_count = int(
            self.store.scalar(
                "SELECT COUNT(*) FROM agents WHERE alive=1 AND region_id=? "
                "AND health IN ('sick','critical')",
                (rid,),
                default=0,
            )
            or 0
        )
        hospital_place_beds = int(
            self.store.scalar(
                "SELECT COALESCE(SUM(COALESCE(capacity, 20)), 0) FROM places "
                "WHERE active=1 AND region_id=? "
                "AND (kind='hospital' OR json_extract(metadata_json, '$.building_type')='hospital' "
                "OR json_extract(metadata_json, '$.template_key')='hospital')",
                (rid,),
                default=0,
            )
            or 0
        )
        health_firms = int(
            self.store.scalar(
                "SELECT COUNT(*) FROM firms WHERE region_id=? AND sector='health' AND status<>'bankrupt'",
                (rid,),
                default=0,
            )
            or 0
        )
        hospital_beds = max(hospital_place_beds, health_firms * 8)
        hospital_demand = sick_count * 4 + max(0, population // 15)
        if hospital_beds <= 0:
            hospital_load_bps = 10_000 if population > 0 else 0
        else:
            hospital_load_bps = max(0, min(10_000, int(round((hospital_demand * 10_000) / hospital_beds))))

        program_seats = int(
            self.store.scalar(
                "SELECT COALESCE(SUM(p.seats), 0) FROM education_programs p "
                "JOIN education_schools s ON s.id=p.school_id "
                "JOIN places pl ON pl.id=s.place_id "
                "WHERE s.closed_tick IS NULL AND pl.region_id=?",
                (rid,),
                default=0,
            )
            or 0
        )
        uni_place_cap = int(
            self.store.scalar(
                "SELECT COALESCE(SUM(COALESCE(capacity, 24)), 0) FROM places "
                "WHERE active=1 AND region_id=? "
                "AND (kind='university' OR json_extract(metadata_json, '$.building_type')='university' "
                "OR json_extract(metadata_json, '$.template_key')='university')",
                (rid,),
                default=0,
            )
            or 0
        )
        uni_seats = max(program_seats, uni_place_cap)
        learner_demand = max(0, population // 5)
        if uni_seats <= 0:
            university_load_bps = 10_000 if population >= 15 else 0
        else:
            university_load_bps = max(0, min(10_000, int(round((learner_demand * 10_000) / uni_seats))))

        total_comm = int(
            self.store.scalar(
                "SELECT COUNT(*) FROM urban_parcels WHERE region_id=? AND zone_key='commercial' AND blocked=0",
                (rid,),
                default=0,
            )
            or 0
        )
        vacant_comm = int(
            self.store.scalar(
                "SELECT COUNT(*) FROM urban_parcels "
                "WHERE region_id=? AND zone_key='commercial' AND blocked=0 AND owner_firm_id IS NULL",
                (rid,),
                default=0,
            )
            or 0
        )
        auction_comm = 0
        if self.store.scalar(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='distressed_asset_auctions'"
        ):
            auction_comm = int(
                self.store.scalar(
                    "SELECT COUNT(*) FROM distressed_asset_auctions "
                    "WHERE region_id=? AND zone_key='commercial' AND status='auctioning'",
                    (rid,),
                    default=0,
                )
                or 0
            )
        if total_comm <= 0:
            commercial_vacancy_bps = 0
        else:
            commercial_vacancy_bps = max(
                0,
                min(10_000, int(round(((vacant_comm + auction_comm) * 10_000) / total_comm))),
            )

        parcel_keys = [
            str(r["parcel_key"])
            for r in self.store.query(
                "SELECT parcel_key FROM urban_parcels WHERE region_id=?",
                (rid,),
            )
        ]
        outer_ring_index = max((_parcel_ring(k) for k in parcel_keys), default=0)

        recommended: list[str] = []
        if housing_occupancy_bps >= 8_000:
            recommended.append("housing")
        if hospital_load_bps >= 7_500:
            recommended.append("hospital")
        if university_load_bps >= 7_500:
            recommended.append("university")
        if len(recommended) < 3 and commercial_vacancy_bps <= 3_000 and population >= 20:
            recommended.append("retail")

        other_regions = [
            int(r["id"])
            for r in self.store.query("SELECT id FROM regions WHERE id<>? ORDER BY id", (rid,))
        ]
        has_unlinked_peer = False
        if other_regions:
            linked = {
                int(c["destination_region_id"] if int(c["origin_region_id"]) == rid else c["origin_region_id"])
                for c in self.store.query(
                    "SELECT origin_region_id, destination_region_id FROM city_corridors "
                    "WHERE status='active' AND (origin_region_id=? OR destination_region_id=?)",
                    (rid, rid),
                )
            }
            has_unlinked_peer = any(peer not in linked for peer in other_regions)

        if has_unlinked_peer and (population >= 40 or outer_ring_index >= 1):
            expansion_signal = "build_corridor"
        elif (
            (outer_ring_index >= self.charter_ring_threshold or population >= self.charter_population_threshold)
            and housing_occupancy_bps >= 8_500
        ):
            expansion_signal = "charter_city"
        elif recommended:
            expansion_signal = "construct"
        else:
            expansion_signal = "stable"

        return {
            "tick": int(tick),
            "region_id": rid,
            "population": population,
            "housing_occupancy_bps": housing_occupancy_bps,
            "market_rent_multiplier_bps": market_rent_multiplier_bps,
            "hospital_load_bps": hospital_load_bps,
            "university_load_bps": university_load_bps,
            "commercial_vacancy_bps": commercial_vacancy_bps,
            "outer_ring_index": outer_ring_index,
            "recommended_templates": recommended[:3],
            "expansion_signal": expansion_signal,
        }

    def snapshot(self, tick: int) -> list[dict[str, Any]]:
        """Persist per-region pressure snapshots for ``tick``."""
        if not self.enabled:
            return []
        self._require_tables()
        rows: list[dict[str, Any]] = []
        for region in self.store.query("SELECT id FROM regions ORDER BY id"):
            rid = int(region["id"])
            snap = self.compute_region_pressure(rid, tick)
            self.store.execute(
                "INSERT OR REPLACE INTO city_pressure_snapshots("
                "tick,region_id,population,housing_occupancy_bps,market_rent_multiplier_bps,"
                "hospital_load_bps,university_load_bps,commercial_vacancy_bps,"
                "outer_ring_index,recommended_templates_json,expansion_signal"
                ") VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                (
                    snap["tick"],
                    snap["region_id"],
                    snap["population"],
                    snap["housing_occupancy_bps"],
                    snap["market_rent_multiplier_bps"],
                    snap["hospital_load_bps"],
                    snap["university_load_bps"],
                    snap["commercial_vacancy_bps"],
                    snap["outer_ring_index"],
                    json.dumps(snap["recommended_templates"], separators=(",", ":")),
                    snap["expansion_signal"],
                ),
            )
            if (
                snap["expansion_signal"] in ("charter_city", "build_corridor")
                and int(tick) > 0
                and int(tick) % 10 == 0
            ):
                self.store.log_event(
                    tick,
                    "city_expansion_signal",
                    {
                        "region_id": rid,
                        "expansion_signal": snap["expansion_signal"],
                        "population": snap["population"],
                        "housing_occupancy_bps": snap["housing_occupancy_bps"],
                        "outer_ring_index": snap["outer_ring_index"],
                        "recommended_templates": snap["recommended_templates"],
                    },
                    phase="FINALIZE",
                    subject_type="region",
                    subject_id=rid,
                    importance=1.5,
                )
            rows.append(snap)
        return rows

    def latest_pressures(self, *, region_id: int | None = None) -> list[dict[str, Any]]:
        if not self.enabled:
            return []
        self._require_tables()
        params: list[Any] = []
        where = ""
        if region_id is not None:
            where = " WHERE s.region_id=?"
            params.append(int(region_id))
        rows = self.store.query(
            "SELECT s.*, r.name AS region_name, r.region_key "
            "FROM city_pressure_snapshots s "
            "JOIN (SELECT region_id, MAX(tick) AS max_tick FROM city_pressure_snapshots GROUP BY region_id) latest "
            "ON latest.region_id=s.region_id AND latest.max_tick=s.tick "
            "JOIN regions r ON r.id=s.region_id"
            f"{where} ORDER BY s.region_id",
            params,
        )
        out: list[dict[str, Any]] = []
        for row in rows:
            try:
                templates = json.loads(str(row["recommended_templates_json"] or "[]"))
                if not isinstance(templates, list):
                    templates = []
            except (TypeError, ValueError):
                templates = []
            out.append({
                "tick": int(row["tick"]),
                "region_id": int(row["region_id"]),
                "region_key": str(row["region_key"]),
                "region_name": str(row["region_name"]),
                "population": int(row["population"]),
                "housing_occupancy_bps": int(row["housing_occupancy_bps"]),
                "market_rent_multiplier_bps": int(row["market_rent_multiplier_bps"]),
                "hospital_load_bps": int(row["hospital_load_bps"]),
                "university_load_bps": int(row["university_load_bps"]),
                "commercial_vacancy_bps": int(row["commercial_vacancy_bps"]),
                "outer_ring_index": int(row["outer_ring_index"]),
                "recommended_templates": templates,
                "expansion_signal": str(row["expansion_signal"]),
            })
        return out

    def latest_rent_multiplier_bps(self, region_id: int) -> int:
        if not self.enabled or not self._has_tables():
            return 10_000
        value = self.store.scalar(
            "SELECT market_rent_multiplier_bps FROM city_pressure_snapshots "
            "WHERE region_id=? ORDER BY tick DESC LIMIT 1",
            (int(region_id),),
            default=10_000,
        )
        return max(10_000, min(25_000, int(value or 10_000)))

    def suggested_daily_rent_cents(self, region_id: int, base_rent_cents: int) -> int:
        base = max(0, int(base_rent_cents))
        return (base * self.latest_rent_multiplier_bps(region_id)) // 10_000
