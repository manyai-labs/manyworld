"""Read-only Living Civilization API projections (Semantics 29, MW-56).

Serves unified views for the Living Civilization UI:
- `GET /api/v2/civilization/overview`: cities, corridors, typed buildings & street-grid
  parcels, citizens with coordinates/model-tiers/wealth, Model-IQ leaderboard
  (`local` vs `flash` vs `premium`), stock market, and universities/scholarships.
- `GET /api/v2/civilization/citizen/{agent_id}`: full Citizen Life Biography drawer
  (profile, balance sheet, stock holdings, degrees, LifePlan, court history, promises,
  recent life events, newspaper mentions).
- `GET /api/v2/civilization/pulse`: Newspaper Front Page with grounding/distortion scores,
  adversarial courtroom trial transcripts & precedents, and City Hall bills/promises.
"""
from __future__ import annotations

import re
import statistics
from typing import Any

from fastapi import APIRouter, HTTPException

from engine.store import load_json


_RING_RE = re.compile(r"r(?:ing)?(\d+)", re.IGNORECASE)


def _parcel_ring(parcel_key: str) -> int:
    m = _RING_RE.search(str(parcel_key or ""))
    return int(m.group(1)) if m else 0


def _has_table(store, name: str) -> bool:
    return (
        store.query_one(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)
        )
        is not None
    )


def _normalize_model_tier(plan_tier: str | None, agent_tier: str | None) -> str:
    raw = str(plan_tier or agent_tier or "local").strip().lower()
    if raw in {"premium", "strong", "frontier"}:
        return "premium"
    if raw in {"flash", "medium", "standard"}:
        return "flash"
    return "local"


def _tier_display_label(config: dict[str, Any] | None, tier_key: str, default_label: str) -> str:
    llm = (config or {}).get("llm") or {}
    cohorts = llm.get("citizen_model_cohorts")
    if isinstance(cohorts, list) and len(cohorts) > 0:
        return f"{tier_key.capitalize()} (mixed cohorts)"
    tier_routes = llm.get("tier_routes") or {}
    route = tier_routes.get(tier_key)
    if isinstance(route, dict) and isinstance(route.get("primary"), dict):
        route = route["primary"]
    model = str(route.get("model") or "").strip() if isinstance(route, dict) else ""
    if model and model.lower() not in {"scripted", "mock"}:
        return f"{tier_key.capitalize()} ({model})"
    return default_label


def _active_model_tiers(store) -> dict[int, str]:
    out: dict[int, str] = {}
    if _has_table(store, "compute_subscriptions"):
        for row in store.query(
            "SELECT agent_id, tier FROM compute_subscriptions WHERE status='active' ORDER BY id DESC"
        ):
            aid = int(row["agent_id"])
            if aid not in out:
                out[aid] = _normalize_model_tier(str(row["tier"]), None)
    return out


def _latest_firm_prices(store) -> dict[int, int]:
    """Return observed share prices ONLY from executed stock trades or cleared IPOs.

    Unlisted or untraded firms remain explicitly unpriced rather than conflating
    goods unit prices (`product_json`) with equity valuations.
    """
    prices: dict[int, int] = {}
    if _has_table(store, "trades"):
        for row in store.query(
            "SELECT t.firm_id, t.price_cents FROM trades t "
            "JOIN (SELECT firm_id, MAX(id) AS max_id FROM trades GROUP BY firm_id) latest "
            "ON latest.max_id=t.id"
        ):
            p = int(row["price_cents"] or 0)
            if p > 0:
                prices[int(row["firm_id"])] = p
    if _has_table(store, "ipo_offerings"):
        for row in store.query(
            "SELECT firm_id, clearing_price_cents FROM ipo_offerings "
            "WHERE status='closed' AND clearing_price_cents IS NOT NULL AND clearing_price_cents > 0 "
            "ORDER BY id DESC"
        ):
            fid = int(row["firm_id"])
            if fid not in prices:
                prices[fid] = int(row["clearing_price_cents"])
    return prices


def _share_values_by_agent(store) -> dict[int, int]:
    out: dict[int, int] = {}
    if not _has_table(store, "shares"):
        return out
    prices = _latest_firm_prices(store)
    for row in store.query(
        "SELECT holder_id, firm_id, qty FROM shares WHERE holder_type='agent' AND qty > 0"
    ):
        aid = int(row["holder_id"])
        out[aid] = out.get(aid, 0) + int(row["qty"]) * prices.get(int(row["firm_id"]), 0)
    return out


def _account_balances_by_agent(store) -> tuple[dict[int, int], dict[int, int]]:
    checking: dict[int, int] = {}
    savings: dict[int, int] = {}
    for row in store.query(
        "SELECT owner_id, kind, balance_cents FROM accounts WHERE owner_type='agent' AND owner_id IS NOT NULL"
    ):
        aid = int(row["owner_id"])
        bal = int(row["balance_cents"] or 0)
        if str(row["kind"]) == "savings":
            savings[aid] = savings.get(aid, 0) + bal
        else:
            checking[aid] = checking.get(aid, 0) + bal
    return checking, savings


def _cached_reconcile(world) -> tuple[bool, int]:
    """Cache ledger reconciliation per (tick, max_event_id) to avoid repeated full scans on 4s UI polls."""
    store = world.store
    tick = int(store.tick)
    max_ev = int(store.scalar("SELECT COALESCE(MAX(id), 0) FROM events", default=0))
    cache_key = (tick, max_ev)
    cached = getattr(world, "_living_civ_reconcile_cache", None)
    if isinstance(cached, tuple) and len(cached) == 3 and cached[0] == cache_key:
        return bool(cached[1]), int(cached[2])
    reconciled_ok, rec_report = world.economy.ledger.reconcile()
    grand_sum_cents = int(rec_report.get("grand_sum_cents", 0))
    try:
        world._living_civ_reconcile_cache = (cache_key, bool(reconciled_ok), grand_sum_cents)
    except AttributeError:
        pass
    return bool(reconciled_ok), grand_sum_cents


def build_civilization_overview(
    world,
    *,
    firm_limit: int | None = 30,
    include_deceased: bool = False,
) -> dict[str, Any]:
    store = world.store
    e = world.economy
    tick = int(store.tick)
    meta_row = store.get_meta()
    run_id = str(meta_row["run_id"] if meta_row else "")

    reconciled_ok, grand_sum_cents = _cached_reconcile(world)

    # 1. Regions / Cities
    regions_rows = [dict(r) for r in store.query("SELECT * FROM regions ORDER BY id")]
    region_names = {int(r["id"]): str(r["name"]) for r in regions_rows}

    corridors: list[dict[str, Any]] = []
    if _has_table(store, "city_corridors"):
        for row in store.query("SELECT * FROM city_corridors ORDER BY id"):
            item = dict(row)
            item["origin_name"] = region_names.get(int(item["origin_region_id"]), f"City #{item['origin_region_id']}")
            item["destination_name"] = region_names.get(int(item["destination_region_id"]), f"City #{item['destination_region_id']}")
            corridors.append(item)

    # 2. Urban Parcels & Typed Buildings
    parcels: list[dict[str, Any]] = []
    buildings: list[dict[str, Any]] = []
    firm_names = {int(r["id"]): str(r["name"]) for r in store.query("SELECT id, name FROM firms")}
    if _has_table(store, "urban_parcels"):
        for idx, row in enumerate(store.query("SELECT * FROM urban_parcels ORDER BY region_id, id")):
            p = dict(row)
            p["ring"] = _parcel_ring(str(p.get("parcel_key") or ""))
            p["slot_index"] = idx % 12
            p["owner_firm_name"] = firm_names.get(int(p["owner_firm_id"])) if p.get("owner_firm_id") else None
            parcels.append(p)

    # Merge completed/building urban projects + active places for full typed building inventory.
    seen_place_ids: set[int] = set()
    if _has_table(store, "urban_construction_projects"):
        for idx, row in enumerate(store.query(
            "SELECT u.*, p.parcel_key, p.region_id, p.zone_key, p.x, p.y "
            "FROM urban_construction_projects u "
            "JOIN urban_parcels p ON p.id=u.parcel_id "
            "WHERE u.status IN ('building','completed') ORDER BY u.id"
        )):
            b = dict(row)
            if b.get("place_id") is not None:
                seen_place_ids.add(int(b["place_id"]))
            buildings.append({
                "id": f"project:{b['id']}",
                "project_id": int(b["id"]),
                "place_id": int(b["place_id"]) if b.get("place_id") is not None else None,
                "parcel_id": int(b["parcel_id"]),
                "region_id": int(b["region_id"]),
                "building_type": str(b["template_key"]),
                "name": firm_names.get(int(b["firm_id"]), str(b["template_key"]).replace("_", " ").title()),
                "firm_id": int(b["firm_id"]),
                "firm_name": firm_names.get(int(b["firm_id"])),
                "status": str(b["status"]),
                "zone_key": str(b["zone_key"]),
                "ring": _parcel_ring(str(b.get("parcel_key") or "")),
                "slot_index": idx % 12,
                "x": float(b["x"]),
                "y": float(b["y"]),
            })

    if _has_table(store, "places"):
        for row in store.query("SELECT * FROM places WHERE active=1 ORDER BY id"):
            rdict = dict(row)
            pid = int(rdict["id"])
            if pid in seen_place_ids:
                continue
            raw_pmeta = load_json(rdict.get("metadata_json"), {})
            pmeta = raw_pmeta if isinstance(raw_pmeta, dict) else {}
            btype = str(pmeta.get("building_type") or rdict.get("kind") or "workplace")
            firm_id = (
                int(rdict["owner_id"])
                if str(rdict.get("owner_type") or "") == "firm" and rdict.get("owner_id") is not None
                else None
            )
            if firm_id is not None:
                f_row = store.query_one("SELECT sector FROM firms WHERE id=?", (firm_id,))
                if f_row is not None:
                    sec = str(f_row["sector"] or "").lower()
                    if sec == "health":
                        btype = "hospital"
                    elif sec == "education":
                        btype = "university"
                    elif sec == "media":
                        btype = "media_house"
                    elif sec in {"retail", "consumer", "food", "grocery"}:
                        btype = "retail"
            buildings.append({
                "id": f"place:{pid}",
                "project_id": None,
                "place_id": pid,
                "parcel_id": None,
                "region_id": int(rdict["region_id"]) if rdict.get("region_id") is not None else (int(regions_rows[0]["id"]) if regions_rows else 1),
                "building_type": btype,
                "name": str(rdict.get("name") or btype.replace("_", " ").title()),
                "firm_id": firm_id,
                "firm_name": firm_names.get(firm_id) if firm_id is not None else None,
                "status": "completed",
                "zone_key": "civic" if btype in {"civic_hall", "courthouse", "hospital", "university", "public_commons"} else ("residential" if btype in {"housing", "residential_district"} else "commercial"),
                "ring": 0,
                "slot_index": pid % 12,
                "x": float(rdict["x"]) if rdict.get("x") is not None else 0.5,
                "y": float(rdict["y"]) if rdict.get("y") is not None else 0.5,
            })

    # 3. Citizens & Model-IQ Leaderboard
    plan_tiers = _active_model_tiers(store)
    checking_map, savings_map = _account_balances_by_agent(store)
    share_map = _share_values_by_agent(store)

    degrees_by_agent: dict[int, list[str]] = {}
    if _has_table(store, "education_credentials") and _has_table(store, "education_curricula"):
        for row in store.query(
            "SELECT ec.student_id, c.curriculum_key FROM education_credentials ec "
            "JOIN education_curricula c ON c.id=ec.curriculum_id"
        ):
            degrees_by_agent.setdefault(int(row["student_id"]), []).append(str(row["curriculum_key"]))

    legislator_ids: set[int] = set()
    if _has_table(store, "legislators"):
        legislator_ids = {
            int(r["agent_id"]) for r in store.query("SELECT agent_id FROM legislators WHERE active=1")
        }

    external_ids: set[int] = set()
    if _has_table(store, "external_agent_connections"):
        external_ids = {
            int(r["actor_id"])
            for r in store.query(
                "SELECT actor_id FROM external_agent_connections WHERE actor_id IS NOT NULL"
            )
        }

    life_plans_by_agent: dict[int, dict[str, Any]] = {}
    if _has_table(store, "agent_life_plans"):
        for row in store.query("SELECT agent_id, career_goal, education_target_major, civic_priority, autopilot_enabled FROM agent_life_plans"):
            life_plans_by_agent[int(row["agent_id"])] = dict(row)

    firms_founded_by_agent: dict[int, int] = {}
    for row in store.query("SELECT founder_agent_id FROM firms WHERE founder_agent_id IS NOT NULL"):
        fid = int(row["founder_agent_id"])
        firms_founded_by_agent[fid] = firms_founded_by_agent.get(fid, 0) + 1

    court_stats_by_agent: dict[int, list[int]] = {}  # [wins, total]
    if _has_table(store, "legal_decisions") and _has_table(store, "legal_matters"):
        for row in store.query(
            "SELECT m.claimant_type, m.claimant_id, m.respondent_type, m.respondent_id, d.outcome "
            "FROM legal_decisions d JOIN legal_matters m ON m.id=d.matter_id"
        ):
            outcome = str(row["outcome"])
            if str(row["claimant_type"]) == "agent":
                aid = int(row["claimant_id"])
                st = court_stats_by_agent.setdefault(aid, [0, 0])
                st[1] += 1
                if outcome == "claimant":
                    st[0] += 1
            if str(row["respondent_type"]) == "agent":
                aid = int(row["respondent_id"])
                st = court_stats_by_agent.setdefault(aid, [0, 0])
                st[1] += 1
                if outcome == "respondent":
                    st[0] += 1

    all_citizens_rows = store.query(
        "SELECT id, name, kind, occupation, role, age, health, retired, alive, region_id, "
        "employer_id, model_tier, arrived_tick, died_tick "
        "FROM agents WHERE kind='citizen' ORDER BY id"
    )
    citizens: list[dict[str, Any]] = []
    tier_buckets: dict[str, list[dict[str, Any]]] = {"local": [], "flash": [], "premium": []}

    for row in all_citizens_rows:
        aid = int(row["id"])
        tier = plan_tiers.get(aid) or _normalize_model_tier(None, row["model_tier"])
        cash_cents = checking_map.get(aid, 0)
        sav_cents = savings_map.get(aid, 0)
        stock_cents = share_map.get(aid, 0)
        net_worth = cash_cents + sav_cents + stock_cents
        rid = int(row["region_id"]) if row["region_id"] is not None else (int(regions_rows[0]["id"]) if regions_rows else 1)
        emp_id = int(row["employer_id"]) if row["employer_id"] is not None else None
        lp = life_plans_by_agent.get(aid)
        wins, cases = court_stats_by_agent.get(aid, [0, 0])
        entry = {
            "id": aid,
            "name": str(row["name"]),
            "occupation": str(row["occupation"] or "citizen"),
            "role": str(row["role"] or "citizen"),
            "age": int(row["age"] or 0),
            "health": str(row["health"] or "healthy"),
            "retired": bool(row["retired"]),
            "alive": bool(row["alive"]),
            "arrived_tick": int(row["arrived_tick"] or 0),
            "region_id": rid,
            "city_name": region_names.get(rid, f"City #{rid}"),
            "model_tier": tier,
            "cash_cents": cash_cents,
            "savings_cents": sav_cents,
            "stock_value_cents": stock_cents,
            "net_worth_cents": net_worth,
            "employer_id": emp_id,
            "employer_name": firm_names.get(emp_id) if emp_id is not None else None,
            "degrees": degrees_by_agent.get(aid, []),
            "firms_founded": firms_founded_by_agent.get(aid, 0),
            "court_wins": wins,
            "court_cases": cases,
            "is_legislator": aid in legislator_ids,
            "is_external": aid in external_ids,
            "has_life_plan": lp is not None,
            "career_goal": str(lp["career_goal"]) if lp else None,
        }
        tier_buckets[tier].append(entry)
        if entry["alive"] or include_deceased:
            citizens.append(entry)

    # Model-IQ Leaderboard summary
    world_cfg = getattr(world, "config", None)
    leaderboard: list[dict[str, Any]] = []
    for tier_key, default_label in (
        ("local", "Local (Ollama)"),
        ("flash", "Flash (DeepSeek)"),
        ("premium", "Premium (OpenAI / Frontier)"),
    ):
        label = _tier_display_label(world_cfg, tier_key, default_label)
        group = tier_buckets[tier_key]
        living = [c for c in group if c["alive"]]
        n_total = len(group)
        n_living = len(living)
        nw_list = [c["net_worth_cents"] for c in living]
        cash_list = [c["cash_cents"] for c in living]
        total_cases = sum(c["court_cases"] for c in group)
        total_wins = sum(c["court_wins"] for c in group)
        leaderboard.append({
            "tier": tier_key,
            "label": label,
            "citizens_total": n_total,
            "citizens_living": n_living,
            "survival_rate": round(n_living / n_total, 4) if n_total else 0.0,
            "avg_cash_cents": int(round(sum(cash_list) / n_living)) if n_living else 0,
            "avg_net_worth_cents": int(round(sum(nw_list) / n_living)) if n_living else 0,
            "median_net_worth_cents": int(round(statistics.median(nw_list))) if nw_list else 0,
            "firms_founded": sum(c["firms_founded"] for c in group),
            "degrees_earned": sum(len(c["degrees"]) for c in group),
            "court_wins": total_wins,
            "court_cases": total_cases,
            "court_win_rate": round(total_wins / total_cases, 4) if total_cases else 0.0,
            "legislator_seats": sum(1 for c in living if c["is_legislator"]),
        })

    # 4. City aggregates
    cities: list[dict[str, Any]] = []
    for r in regions_rows:
        rid = int(r["id"])
        r_citizens = [c for c in citizens if c["region_id"] == rid and c["alive"]]
        r_buildings = [b for b in buildings if b["region_id"] == rid]
        r_parcels = [p for p in parcels if int(p["region_id"]) == rid]
        r_firms = int(store.scalar("SELECT COUNT(*) FROM firms WHERE region_id=? AND status<>'bankrupt'", (rid,), default=0))
        cities.append({
            "id": rid,
            "region_key": str(r["region_key"]),
            "name": str(r["name"]),
            "currency_code": str(r["currency_code"]),
            "x": float(r["x"] or 0.5),
            "y": float(r["y"] or 0.5),
            "specialization": load_json(r["specialization_json"], []),
            "population": len(r_citizens),
            "firms_count": r_firms,
            "hospitals_count": sum(1 for b in r_buildings if b["building_type"] == "hospital"),
            "universities_count": sum(1 for b in r_buildings if b["building_type"] == "university"),
            "buildings_count": len(r_buildings),
            "parcels_total": len(r_parcels),
            "parcels_occupied": sum(1 for p in r_parcels if p.get("owner_firm_id") is not None),
            "max_ring": max((int(p["ring"]) for p in r_parcels), default=0),
        })

    # 5. Stock Market
    firm_prices = _latest_firm_prices(store)
    stock_market: list[dict[str, Any]] = []
    firm_sql = (
        "SELECT f.id, f.name, f.sector, f.status, f.shares_outstanding, "
        "f.region_id, COALESCE(a.balance_cents, 0) AS cash_cents "
        "FROM firms f LEFT JOIN accounts a ON a.id=f.account_id "
        "WHERE f.status IN ('listed','private') ORDER BY (f.status='listed') DESC, f.id"
    )
    firm_params: tuple[Any, ...] = ()
    if firm_limit is not None:
        firm_sql += " LIMIT ?"
        firm_params = (int(firm_limit),)
    for row in store.query(firm_sql, firm_params):
        fid = int(row["id"])
        emps = int(store.scalar("SELECT COUNT(*) FROM employments WHERE firm_id=? AND status='active'", (fid,), default=0))
        price = firm_prices.get(fid)
        shares = int(row["shares_outstanding"] or 0)
        stock_market.append({
            "id": fid,
            "name": str(row["name"]),
            "sector": str(row["sector"] or "services"),
            "status": str(row["status"]),
            "region_id": int(row["region_id"]) if row["region_id"] is not None else None,
            "city_name": region_names.get(int(row["region_id"]), "") if row["region_id"] is not None else "",
            "last_price_cents": price,
            "priced": price is not None,
            "shares_outstanding": shares,
            "market_cap_cents": (price * shares) if price is not None else None,
            "cash_cents": int(row["cash_cents"] or 0),
            "employees": emps,
        })

    # 6. Universities & Scholarships
    universities: list[dict[str, Any]] = []
    if _has_table(store, "education_programs") and _has_table(store, "education_schools"):
        for row in store.query(
            "SELECT p.id AS program_id, s.id AS school_id, s.school_key, f.name AS firm_name, f.region_id, "
            "c.curriculum_key, p.seats, p.fee_per_session_cents, c.required_minutes, c.session_minutes "
            "FROM education_programs p "
            "JOIN education_schools s ON s.id=p.school_id "
            "JOIN education_curricula c ON c.id=p.curriculum_id "
            "JOIN firms f ON f.id=s.firm_id "
            "WHERE s.closed_tick IS NULL ORDER BY p.id"
        ):
            pid = int(row["program_id"])
            enrolled = int(store.scalar("SELECT COUNT(*) FROM education_enrollments WHERE program_id=? AND status='active'", (pid,), default=0))
            grads = int(store.scalar(
                "SELECT COUNT(*) FROM education_credentials ec "
                "JOIN education_enrollments ee ON ee.id=ec.enrollment_id WHERE ee.program_id=?",
                (pid,), default=0,
            ))
            sch_rem = 0
            if _has_table(store, "education_scholarships"):
                sch_rem = int(store.scalar(
                    "SELECT COALESCE(SUM(remaining_cents), 0) FROM education_scholarships WHERE program_id=? AND status='active'",
                    (pid,), default=0,
                ))
            tuition = (int(row["required_minutes"]) // max(1, int(row["session_minutes"]))) * int(row["fee_per_session_cents"])
            universities.append({
                "program_id": pid,
                "school_id": int(row["school_id"]),
                "school_key": str(row["school_key"]),
                "name": str(row["firm_name"]),
                "region_id": int(row["region_id"]) if row["region_id"] is not None else None,
                "major": str(row["curriculum_key"]).removeprefix("major_"),
                "seats": int(row["seats"]),
                "enrolled": enrolled,
                "graduates": grads,
                "tuition_cents": tuition,
                "scholarship_remaining_cents": sch_rem,
            })

    open_court_cases = (
        int(store.scalar("SELECT COUNT(*) FROM legal_matters WHERE status IN ('filed','pleading','hearing','settlement_offered')", default=0))
        if _has_table(store, "legal_matters")
        else 0
    )
    enacted_bills = (
        int(store.scalar("SELECT COUNT(*) FROM bills WHERE status='enacted'", default=0))
        if _has_table(store, "bills")
        else 0
    )
    total_firms = int(store.scalar("SELECT COUNT(*) FROM firms WHERE status<>'bankrupt'", default=0))

    return {
        "meta": {
            "run_id": run_id,
            "tick": tick,
            "status": str(getattr(world, "status", "idle")),
            "semantics_version": int(e.engine_semantics_version),
            "living_citizens": sum(1 for c in citizens if c["alive"]),
            "cities_count": len(cities),
            "corridors_count": len(corridors),
            "firms_count": total_firms,
            "hospitals_count": sum(c["hospitals_count"] for c in cities),
            "universities_count": len(universities),
            "open_court_cases": open_court_cases,
            "enacted_bills": enacted_bills,
            "ledger_conserved": bool(reconciled_ok and grand_sum_cents == 0),
            "grand_sum_cents": grand_sum_cents,
        },
        "cities": cities,
        "corridors": corridors,
        "parcels": parcels,
        "buildings": buildings,
        "citizens": citizens,
        "model_iq_leaderboard": leaderboard,
        "stock_market": stock_market,
        "universities": universities,
    }


def build_citizen_biography(world, agent_id: int) -> dict[str, Any]:
    store = world.store
    if agent_id < 1 or agent_id > 9_223_372_036_854_775_807:
        raise HTTPException(status_code=404, detail=f"Citizen #{agent_id} not found")
    agent = store.query_one("SELECT * FROM agents WHERE id=?", (int(agent_id),))
    if agent is None:
        raise HTTPException(status_code=404, detail=f"Citizen #{agent_id} not found")

    aid = int(agent["id"])
    region_name = ""
    if agent["region_id"] is not None:
        r = store.query_one("SELECT name FROM regions WHERE id=?", (int(agent["region_id"]),))
        if r:
            region_name = str(r["name"])

    plan_tiers = _active_model_tiers(store)
    tier = plan_tiers.get(aid) or _normalize_model_tier(None, agent["model_tier"])
    checking_map, savings_map = _account_balances_by_agent(store)
    cash_cents = checking_map.get(aid, 0)
    savings_cents = savings_map.get(aid, 0)

    firm_prices = _latest_firm_prices(store)
    portfolio: list[dict[str, Any]] = []
    stock_value_cents = 0
    if _has_table(store, "shares"):
        for row in store.query(
            "SELECT s.firm_id, s.qty, f.name, f.sector "
            "FROM shares s JOIN firms f ON f.id=s.firm_id "
            "WHERE s.holder_type='agent' AND s.holder_id=? AND s.qty > 0 ORDER BY s.qty DESC",
            (aid,),
        ):
            price = firm_prices.get(int(row["firm_id"]))
            val = (int(row["qty"]) * price) if price is not None else None
            if val is not None:
                stock_value_cents += val
            portfolio.append({
                "firm_id": int(row["firm_id"]),
                "firm_name": str(row["name"]),
                "sector": str(row["sector"] or ""),
                "qty": int(row["qty"]),
                "price_cents": price,
                "priced": price is not None,
                "value_cents": val,
            })

    employment = None
    emp_row = store.query_one(
        "SELECT e.firm_id, e.wage_cents, e.start_tick, f.name AS firm_name, f.sector "
        "FROM employments e JOIN firms f ON f.id=e.firm_id "
        "WHERE e.agent_id=? AND e.status='active' ORDER BY e.id DESC LIMIT 1",
        (aid,),
    )
    if emp_row is not None:
        employment = dict(emp_row)

    founded_firms = [
        dict(r)
        for r in store.query(
            "SELECT id, name, sector, status FROM firms WHERE founder_agent_id=? ORDER BY id",
            (aid,),
        )
    ]

    degrees: list[dict[str, Any]] = []
    enrollments: list[dict[str, Any]] = []
    if _has_table(store, "education_credentials") and _has_table(store, "education_enrollments"):
        degrees = [
            dict(r)
            for r in store.query(
                "SELECT c.curriculum_key, ec.awarded_tick, s.school_key "
                "FROM education_credentials ec "
                "JOIN education_curricula c ON c.id=ec.curriculum_id "
                "JOIN education_enrollments ee ON ee.id=ec.enrollment_id "
                "JOIN education_programs p ON p.id=ee.program_id "
                "JOIN education_schools s ON s.id=p.school_id "
                "WHERE ec.student_id=? ORDER BY ec.awarded_tick DESC",
                (aid,),
            )
        ]
    if _has_table(store, "education_enrollments"):
        enrollments = [
            dict(r)
            for r in store.query(
                "SELECT c.curriculum_key, ee.status, ee.delivered_minutes AS completed_minutes, c.required_minutes "
                "FROM education_enrollments ee "
                "JOIN education_programs p ON p.id=ee.program_id "
                "JOIN education_curricula c ON c.id=p.curriculum_id "
                "WHERE ee.student_id=? ORDER BY ee.id DESC LIMIT 10",
                (aid,),
            )
        ]

    household_members: list[dict[str, Any]] = []
    if _has_table(store, "household_memberships"):
        hh_row = store.query_one(
            "SELECT household_id FROM household_memberships WHERE agent_id=? AND left_tick IS NULL LIMIT 1",
            (aid,),
        )
        if hh_row is not None:
            household_members = [
                dict(r)
                for r in store.query(
                    "SELECT hm.agent_id, a.name, a.age, hm.role "
                    "FROM household_memberships hm JOIN agents a ON a.id=hm.agent_id "
                    "WHERE hm.household_id=? AND hm.left_tick IS NULL ORDER BY hm.agent_id",
                    (int(hh_row["household_id"]),),
                )
            ]

    life_plan = world.economy.life_plans.get(aid) if _has_table(store, "agent_life_plans") else None

    court_matters: list[dict[str, Any]] = []
    if _has_table(store, "legal_matters"):
        court_matters = [
            dict(r)
            for r in store.query(
                "SELECT m.id, m.claim_type, m.status, m.filed_tick, m.resolved_tick, "
                "d.outcome, d.rationale_summary "
                "FROM legal_matters m LEFT JOIN legal_decisions d ON d.matter_id=m.id "
                "WHERE (m.claimant_type='agent' AND m.claimant_id=?) "
                "   OR (m.respondent_type='agent' AND m.respondent_id=?) "
                "ORDER BY m.id DESC LIMIT 15",
                (aid, aid),
            )
        ]

    legislator = None
    if _has_table(store, "legislators"):
        leg_row = store.query_one(
            "SELECT l.id, l.chamber, l.seat_number, l.term_start_tick, l.term_end_tick, p.name AS party_name "
            "FROM legislators l JOIN political_parties p ON p.id=l.party_id "
            "WHERE l.agent_id=? AND l.active=1 LIMIT 1",
            (aid,),
        )
        if leg_row is not None:
            legislator = dict(leg_row)

    promises: list[dict[str, Any]] = []
    if _has_table(store, "political_promises"):
        promises = [
            dict(r)
            for r in store.query(
                "SELECT id, target_rule, direction, target_value, summary, status, promised_tick, evaluated_tick, evaluated_bill_id "
                "FROM political_promises WHERE agent_id=? ORDER BY id DESC LIMIT 15",
                (aid,),
            )
        ]

    is_external = False
    if _has_table(store, "external_agent_connections"):
        is_external = (
            store.query_one("SELECT 1 FROM external_agent_connections WHERE actor_id=? LIMIT 1", (aid,))
            is not None
        )

    recent_events = [
        {
            "id": int(r["id"]),
            "tick": int(r["tick"]),
            "phase": str(r["phase"]),
            "kind": str(r["kind"]),
            "payload": load_json(r["payload_json"], {}),
        }
        for r in store.query(
            "SELECT id, tick, phase, kind, payload_json FROM events "
            "WHERE subject_type='agent' AND subject_id=? ORDER BY id DESC LIMIT 20",
            (aid,),
        )
    ]

    news_mentions: list[dict[str, Any]] = []
    agent_name = str(agent["name"])
    if _has_table(store, "news_articles"):
        escaped_name = agent_name.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        like_pat = f"%{escaped_name}%"
        news_mentions = [
            dict(r)
            for r in store.query(
                "SELECT id, tick, outlet_name, headline FROM news_articles "
                "WHERE headline LIKE ? ESCAPE '\\' OR body LIKE ? ESCAPE '\\' ORDER BY id DESC LIMIT 8",
                (like_pat, like_pat),
            )
        ]

    return {
        "profile": {
            "id": aid,
            "name": agent_name,
            "occupation": str(agent["occupation"] or "citizen"),
            "role": str(agent["role"] or "citizen"),
            "age": int(agent["age"] or 0),
            "health": str(agent["health"] or "healthy"),
            "alive": bool(agent["alive"]),
            "retired": bool(agent["retired"]),
            "region_id": int(agent["region_id"]) if agent["region_id"] is not None else None,
            "city_name": region_name,
            "model_tier": tier,
            "is_external": is_external,
            "arrived_tick": int(agent["arrived_tick"] or 0),
            "died_tick": int(agent["died_tick"]) if agent["died_tick"] is not None else None,
        },
        "finances": {
            "cash_cents": cash_cents,
            "savings_cents": savings_cents,
            "stock_value_cents": stock_value_cents,
            "net_worth_cents": cash_cents + savings_cents + stock_value_cents,
        },
        "portfolio": portfolio,
        "employment": employment,
        "founded_firms": founded_firms,
        "education": {
            "degrees": degrees,
            "enrollments": enrollments,
        },
        "household": household_members,
        "life_plan": life_plan,
        "court_matters": court_matters,
        "legislator": legislator,
        "promises": promises,
        "recent_events": recent_events,
        "news_mentions": news_mentions,
    }


def build_civilization_pulse(
    world,
    *,
    article_limit: int | None = 25,
    trial_limit: int | None = 20,
) -> dict[str, Any]:
    store = world.store

    # 1. Newspaper Front Page + Grounding/Distortion Audits
    articles: list[dict[str, Any]] = []
    if _has_table(store, "news_articles"):
        has_audits = _has_table(store, "news_distortion_audits")
        if has_audits:
            art_sql = (
                "SELECT a.id, a.tick, a.outlet_name, a.headline, a.body, a.tone, "
                "a.source_event_ids, a.slant_tags, "
                "au.beat, au.distortion_score, au.cited_event_count, "
                "au.verified_entity_count, au.ungrounded_numeric_count "
                "FROM news_articles a "
                "LEFT JOIN news_distortion_audits au ON au.article_id=a.id "
                "ORDER BY a.id DESC"
            )
        else:
            art_sql = (
                "SELECT id, tick, outlet_name, headline, body, tone, source_event_ids, slant_tags "
                "FROM news_articles ORDER BY id DESC"
            )
        art_params: tuple[Any, ...] = ()
        if article_limit is not None:
            art_sql += " LIMIT ?"
            art_params = (int(article_limit),)
        rows = store.query(art_sql, art_params)
        for row in rows:
            item = dict(row)
            item["source_event_ids"] = load_json(item.get("source_event_ids"), [])
            item["slant_tags"] = load_json(item.get("slant_tags"), [])
            item["beat"] = str(item.get("beat") or "economy")
            item["distortion_score"] = (
                float(item["distortion_score"])
                if item.get("distortion_score") is not None
                else 0.0
            )
            articles.append(item)

    # 2. Adversarial Court Trials & Precedents
    trials: list[dict[str, Any]] = []
    if _has_table(store, "legal_matters"):
        has_turns = _has_table(store, "court_trial_turns")
        trial_sql = (
            "SELECT m.id, m.claim_type, m.status, m.venue, m.filed_tick, m.resolved_tick, "
            "m.claimant_type, m.claimant_id, m.respondent_type, m.respondent_id, "
            "d.outcome, d.rationale_summary, d.remedy_json "
            "FROM legal_matters m LEFT JOIN legal_decisions d ON d.matter_id=m.id "
            "ORDER BY m.id DESC"
        )
        trial_params: tuple[Any, ...] = ()
        if trial_limit is not None:
            trial_sql += " LIMIT ?"
            trial_params = (int(trial_limit),)
        matters = store.query(trial_sql, trial_params)
        for m in matters:
            item = dict(m)
            item["remedy"] = load_json(item.pop("remedy_json", "{}"), {})
            item["transcript"] = (
                world.economy.courts.trial_transcript(int(m["id"])) if has_turns else []
            )
            trials.append(item)

    precedents: list[dict[str, Any]] = []
    if _has_table(store, "legal_precedents"):
        precedents = [
            dict(r)
            for r in store.query(
                "SELECT p.*, a.name AS judge_name "
                "FROM legal_precedents p LEFT JOIN agents a ON a.id=p.judge_agent_id "
                "ORDER BY p.decided_tick DESC, p.id DESC LIMIT 20"
            )
        ]

    # 3. City Hall: Legislators, Bills & Verifiable Promises
    legislators: list[dict[str, Any]] = []
    if _has_table(store, "legislators"):
        legislators = [
            dict(r)
            for r in store.query(
                "SELECT l.id, l.agent_id, a.name, a.kind, l.chamber, l.seat_number, "
                "p.name AS party_name, l.term_start_tick, l.term_end_tick "
                "FROM legislators l "
                "JOIN agents a ON a.id=l.agent_id "
                "JOIN political_parties p ON p.id=l.party_id "
                "WHERE l.active=1 ORDER BY (a.kind='citizen') DESC, l.chamber, l.seat_number"
            )
        ]

    bills: list[dict[str, Any]] = []
    if _has_table(store, "bills"):
        for r in store.query("SELECT * FROM bills ORDER BY id DESC LIMIT 20"):
            b = dict(r)
            b["policy_changes"] = load_json(b.pop("policy_changes_json", "{}"), {})
            bills.append(b)

    promises: list[dict[str, Any]] = []
    if _has_table(store, "political_promises"):
        promises = [
            dict(r)
            for r in store.query(
                "SELECT pp.*, a.name AS agent_name "
                "FROM political_promises pp JOIN agents a ON a.id=pp.agent_id "
                "ORDER BY pp.id DESC LIMIT 30"
            )
        ]

    return {
        "tick": int(store.tick),
        "articles": articles,
        "trials": trials,
        "precedents": precedents,
        "legislators": legislators,
        "bills": bills,
        "promises": promises,
    }


def install_living_civ_routes(app, world, *, hosted_safe: bool = False) -> None:
    """Install local Living Civilization observatory endpoints.

    Fails closed in hosted_safe mode because overview and citizen biography
    projections expose private account balances, portfolios, and LifePlans.
    """
    if hosted_safe:
        return

    router = APIRouter(prefix="/api/v2/civilization", tags=["living-civilization"])

    @router.get("/overview")
    async def civilization_overview():
        return build_civilization_overview(world)

    @router.get("/citizen/{agent_id}")
    async def civilization_citizen_biography(agent_id: int):
        return build_citizen_biography(world, agent_id)

    @router.get("/pulse")
    async def civilization_pulse():
        return build_civilization_pulse(world)

    app.include_router(router)
