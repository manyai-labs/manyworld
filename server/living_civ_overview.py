"""Overview projection builder for Living Civilization (`GET /api/v2/civilization/overview`)."""
from __future__ import annotations

import statistics
from typing import Any

from communications.policy import Principal
from communications.projections import public_communication_summary
from engine.store import load_json
from server.living_civ_helpers import (
    _account_balances_by_agent,
    _active_model_tiers,
    _build_banks,
    _build_cities_stock_and_universities,
    _build_communications,
    _build_curated_presets,
    _cached_reconcile,
    _citizen_cohort_map,
    _cohort_name_for_model,
    _friendly_place_title,
    _has_table,
    _latest_firm_prices,
    _normalize_model_tier,
    _parcel_ring,
    _resolve_comm_principal,
    _resolve_tier_model,
    _resolve_tier_route_model,
    _share_values_by_agent,
    _tier_display_label,
)


def _build_parcels_and_buildings(
    store: Any,
    *,
    tick: int,
    world_cfg: dict[str, Any],
    regions_rows: list[dict[str, Any]],
    firm_names: dict[int, str],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], dict[int, dict[str, Any]]]:
    parcels: list[dict[str, Any]] = []
    buildings: list[dict[str, Any]] = []
    if _has_table(store, "urban_parcels"):
        for idx, row in enumerate(
            store.query("SELECT * FROM urban_parcels ORDER BY region_id, id")
        ):
            p = dict(row)
            p["ring"] = _parcel_ring(str(p.get("parcel_key") or ""))
            p["slot_index"] = idx % 12
            p["owner_firm_name"] = (
                firm_names.get(int(p["owner_firm_id"])) if p.get("owner_firm_id") else None
            )
            parcels.append(p)

    edu_school_firm_ids: set[int] = set()
    for sc in ((world_cfg.get("education") or {}).get("schools") or []):
        if isinstance(sc, dict) and sc.get("firm_id") is not None:
            edu_school_firm_ids.add(int(sc["firm_id"]))
    if _has_table(store, "education_schools"):
        for sc in store.query(
            "SELECT firm_id FROM education_schools WHERE firm_id IS NOT NULL AND closed_tick IS NULL"
        ):
            edu_school_firm_ids.add(int(sc["firm_id"]))

    firm_meta_by_id: dict[int, dict[str, Any]] = {}
    for frow in store.query("SELECT id, name, sector, status, inventory, region_id FROM firms"):
        firm_meta_by_id[int(frow["id"])] = {
            "name": str(frow["name"]),
            "sector": str(frow["sector"] or "services"),
            "status": str(frow["status"] or "private"),
            "inventory": int(frow["inventory"] or 0),
            "region_id": int(frow["region_id"]) if frow["region_id"] is not None else None,
        }
    firm_prices_early = _latest_firm_prices(store)
    auctions_by_firm: dict[int, dict[str, Any]] = {}
    if _has_table(store, "distressed_asset_auctions"):
        for arow in store.query(
            "SELECT id, firm_id, project_id, parcel_id, place_id, region_id, zone_key, "
            "building_type, x, y, status, reserve_price_cents, highest_bid_cents, auction_ends_tick "
            "FROM distressed_asset_auctions ORDER BY id"
        ):
            auctions_by_firm[int(arow["firm_id"])] = dict(arow)

    seen_place_ids: set[int] = set()
    if _has_table(store, "urban_construction_projects"):
        for idx, row in enumerate(store.query(
            "SELECT u.*, p.parcel_key, p.region_id, p.zone_key, p.x, p.y "
            "FROM urban_construction_projects u "
            "JOIN urban_parcels p ON p.id=u.parcel_id "
            "WHERE u.status IN ('building','completed') ORDER BY u.id"
        )):
            b = dict(row)
            fid = int(b["firm_id"])
            finfo = firm_meta_by_id.get(fid, {})
            auc = auctions_by_firm.get(fid)
            if auc is not None and str(auc.get("status")) in ("sold", "reclaimed"):
                # Superseded by auction sale (project ownership transferred or reclaimed).
                continue
            is_auctioning = (
                auc is not None
                and str(auc.get("status")) == "auctioning"
                and (
                    auc.get("project_id") is None
                    or int(auc["project_id"]) == int(b["id"])
                    or (b.get("place_id") is not None and auc.get("place_id") is not None and int(auc["place_id"]) == int(b["place_id"]))
                )
            )
            if b.get("place_id") is not None:
                seen_place_ids.add(int(b["place_id"]))
            is_univ = fid in edu_school_firm_ids
            btype = "university" if is_univ else str(b["template_key"])
            fname = finfo.get("name") or firm_names.get(fid)
            display_name, subtitle = _friendly_place_title(
                fname or btype, btype, fname, is_university=is_univ
            )
            status_val = "auction" if is_auctioning else str(b["status"])
            if is_auctioning and auc is not None:
                subtitle = f"Auction · Ends day {int(auc['auction_ends_tick'])}"
            req_tick = int(b["requested_tick"]) if b.get("requested_tick") is not None else None
            comp_tick = int(b["completion_tick"]) if b.get("completion_tick") is not None else None
            if status_val in ("completed", "auction"):
                construction_progress = 1.0
            elif req_tick is not None and comp_tick is not None:
                construction_progress = round(
                    max(0.08, min(0.95, (tick - req_tick) / max(1, comp_tick - req_tick))),
                    2,
                )
            else:
                construction_progress = 0.35
            project_entry: dict[str, Any] = {
                "id": f"project:{b['id']}",
                "project_id": int(b["id"]),
                "place_id": int(b["place_id"]) if b.get("place_id") is not None else None,
                "parcel_id": int(b["parcel_id"]),
                "region_id": int(b["region_id"]),
                "building_type": btype,
                "name": fname or str(b["template_key"]).replace("_", " ").title(),
                "display_name": display_name,
                "subtitle": subtitle,
                "firm_id": fid,
                "firm_name": fname,
                "firm_status": finfo.get("status"),
                "firm_sector": finfo.get("sector"),
                "firm_inventory": finfo.get("inventory"),
                "last_price_cents": firm_prices_early.get(fid),
                "is_university": is_univ,
                "status": status_val,
                "requested_tick": req_tick,
                "completion_tick": comp_tick,
                "construction_progress": construction_progress,
                "zone_key": str(b["zone_key"]),
                "ring": _parcel_ring(str(b.get("parcel_key") or "")),
                "slot_index": idx % 12,
                "x": float(b["x"]),
                "y": float(b["y"]),
                "occupant_count": 0,
                "occupant_ids": [],
            }
            if is_auctioning and auc is not None:
                project_entry["auction_id"] = int(auc["id"])
                project_entry["auction_ends_tick"] = int(auc["auction_ends_tick"])
                project_entry["reserve_price_cents"] = int(auc["reserve_price_cents"])
                project_entry["highest_bid_cents"] = int(auc["highest_bid_cents"] or 0)
            buildings.append(project_entry)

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
                if str(rdict.get("owner_type") or "") == "firm"
                and rdict.get("owner_id") is not None
                else None
            )
            finfo = firm_meta_by_id.get(firm_id, {}) if firm_id is not None else {}
            is_univ = bool(firm_id is not None and firm_id in edu_school_firm_ids)
            if firm_id is not None:
                sec = str(finfo.get("sector") or "").lower()
                if is_univ or sec == "education":
                    btype = "university"
                elif sec == "health":
                    btype = "hospital"
                elif sec == "media":
                    btype = "media_house"
                elif sec in {"retail", "consumer", "food", "grocery"}:
                    btype = "retail"
            fname = finfo.get("name") if firm_id is not None else None
            raw_name = str(rdict.get("name") or btype.replace("_", " ").title())
            display_name, subtitle = _friendly_place_title(
                raw_name, btype, fname, is_university=is_univ
            )
            auc = auctions_by_firm.get(firm_id) if firm_id is not None else None
            if auc is not None and str(auc.get("status")) in ("sold", "reclaimed"):
                continue
            if (
                auc is not None
                and str(auc.get("status")) == "auctioning"
                and auc.get("place_id") is not None
                and pid != int(auc["place_id"])
            ):
                continue
            is_auctioning = bool(auc is not None and str(auc.get("status")) == "auctioning")
            building_entry: dict[str, Any] = {
                "id": f"place:{pid}",
                "project_id": None,
                "place_id": pid,
                "parcel_id": int(auc["parcel_id"]) if is_auctioning and auc and auc.get("parcel_id") is not None else None,
                "region_id": (
                    int(rdict["region_id"])
                    if rdict.get("region_id") is not None
                    else (int(regions_rows[0]["id"]) if regions_rows else 1)
                ),
                "building_type": btype,
                "name": raw_name,
                "display_name": display_name,
                "subtitle": (
                    f"Auction · Ends day {int(auc['auction_ends_tick'])}"
                    if is_auctioning and auc is not None
                    else subtitle
                ),
                "firm_id": firm_id,
                "firm_name": fname,
                "firm_status": finfo.get("status") if firm_id is not None else None,
                "firm_sector": finfo.get("sector") if firm_id is not None else None,
                "firm_inventory": finfo.get("inventory") if firm_id is not None else None,
                "last_price_cents": firm_prices_early.get(firm_id) if firm_id is not None else None,
                "is_university": is_univ,
                "status": "auction" if is_auctioning else "completed",
                "zone_key": (
                    "civic"
                    if btype in {
                        "civic_hall",
                        "courthouse",
                        "hospital",
                        "university",
                        "public_commons",
                        "licensing_office",
                        "emergency_shelter",
                    }
                    else (
                        "residential"
                        if btype in {"housing", "residential_district"}
                        else "commercial"
                    )
                ),
                "ring": 0,
                "slot_index": pid % 12,
                "x": float(rdict["x"]) if rdict.get("x") is not None else 0.5,
                "y": float(rdict["y"]) if rdict.get("y") is not None else 0.5,
                "occupant_count": 0,
                "occupant_ids": [],
            }
            if is_auctioning and auc is not None:
                building_entry["auction_id"] = int(auc["id"])
                building_entry["auction_ends_tick"] = int(auc["auction_ends_tick"])
                building_entry["reserve_price_cents"] = int(auc["reserve_price_cents"])
                building_entry["highest_bid_cents"] = int(auc["highest_bid_cents"] or 0)
            buildings.append(building_entry)

    existing_firm_ids = {int(b["firm_id"]) for b in buildings if b.get("firm_id") is not None}
    for fid, finfo in firm_meta_by_id.items():
        if finfo["status"] == "bankrupt" and fid not in existing_firm_ids:
            auc = auctions_by_firm.get(fid)
            if auc is not None:
                if str(auc.get("status")) in ("sold", "reclaimed"):
                    continue
                if str(auc.get("status")) == "auctioning":
                    display_name, _subtitle = _friendly_place_title(
                        finfo["name"], str(auc.get("building_type") or "retail"), finfo["name"]
                    )
                    buildings.append({
                        "id": f"auction:{int(auc['id'])}",
                        "project_id": int(auc["project_id"]) if auc.get("project_id") is not None else None,
                        "place_id": int(auc["place_id"]) if auc.get("place_id") is not None else None,
                        "parcel_id": int(auc["parcel_id"]) if auc.get("parcel_id") is not None else None,
                        "region_id": int(auc["region_id"]),
                        "building_type": str(auc.get("building_type") or "retail"),
                        "name": f"{finfo['name']} (Auction)",
                        "display_name": display_name,
                        "subtitle": f"Auction · Ends day {int(auc['auction_ends_tick'])}",
                        "firm_id": fid,
                        "firm_name": finfo["name"],
                        "firm_status": "bankrupt",
                        "firm_sector": finfo["sector"],
                        "firm_inventory": 0,
                        "last_price_cents": firm_prices_early.get(fid),
                        "is_university": False,
                        "status": "auction",
                        "auction_id": int(auc["id"]),
                        "auction_ends_tick": int(auc["auction_ends_tick"]),
                        "reserve_price_cents": int(auc["reserve_price_cents"]),
                        "highest_bid_cents": int(auc["highest_bid_cents"] or 0),
                        "zone_key": str(auc.get("zone_key") or "commercial"),
                        "ring": 0,
                        "slot_index": fid % 12,
                        "x": float(auc["x"]),
                        "y": float(auc["y"]),
                        "occupant_count": 0,
                        "occupant_ids": [],
                    })
                    continue
            display_name, _subtitle = _friendly_place_title(
                finfo["name"], "retail", finfo["name"]
            )
            buildings.append({
                "id": f"bankrupt:{fid}",
                "project_id": None,
                "place_id": None,
                "parcel_id": None,
                "region_id": (
                    int(finfo["region_id"])
                    if finfo.get("region_id") is not None
                    else (int(regions_rows[0]["id"]) if regions_rows else 1)
                ),
                "building_type": (
                    "retail" if finfo["sector"] in {"retail", "food", "grocery"} else "office"
                ),
                "name": f"{finfo['name']} (Bankrupt)",
                "display_name": display_name,
                "subtitle": "Closed · Bankrupt",
                "firm_id": fid,
                "firm_name": finfo["name"],
                "firm_status": "bankrupt",
                "firm_sector": finfo["sector"],
                "firm_inventory": 0,
                "last_price_cents": firm_prices_early.get(fid),
                "is_university": False,
                "status": "bankrupt",
                "zone_key": "commercial",
                "ring": 0,
                "slot_index": fid % 12,
                "x": 0.35,
                "y": 0.45,
                "occupant_count": 0,
                "occupant_ids": [],
            })

    return parcels, buildings, firm_meta_by_id


def _build_citizens_and_leaderboard(
    world: Any,
    *,
    tick: int,
    world_cfg: dict[str, Any],
    regions_rows: list[dict[str, Any]],
    region_names: dict[int, str],
    firm_names: dict[int, str],
    firm_meta_by_id: dict[int, dict[str, Any]],
    buildings: list[dict[str, Any]],
    include_deceased: bool,
    comm_principal: Principal,
    comm_audit: Any,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    store = world.store
    plan_tiers = _active_model_tiers(store)
    checking_map, savings_map = _account_balances_by_agent(store)
    share_map = _share_values_by_agent(store)

    degrees_by_agent: dict[int, list[str]] = {}
    if _has_table(store, "education_credentials") and _has_table(store, "education_curricula"):
        for row in store.query(
            "SELECT ec.student_id, c.curriculum_key FROM education_credentials ec "
            "JOIN education_curricula c ON c.id=ec.curriculum_id"
        ):
            degrees_by_agent.setdefault(int(row["student_id"]), []).append(
                str(row["curriculum_key"])
            )

    legislator_ids: set[int] = set()
    if _has_table(store, "legislators"):
        legislator_ids = {
            int(r["agent_id"])
            for r in store.query("SELECT agent_id FROM legislators WHERE active=1")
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
        for row in store.query(
            "SELECT agent_id, career_goal, education_target_major, civic_priority, autopilot_enabled "
            "FROM agent_life_plans"
        ):
            life_plans_by_agent[int(row["agent_id"])] = dict(row)

    firms_founded_by_agent: dict[int, int] = {}
    for row in store.query("SELECT founder_agent_id FROM firms WHERE founder_agent_id IS NOT NULL"):
        fid = int(row["founder_agent_id"])
        firms_founded_by_agent[fid] = firms_founded_by_agent.get(fid, 0) + 1

    court_stats_by_agent: dict[int, list[int]] = {}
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

    home_place_by_agent: dict[int, int] = {}
    biz_place_by_agent: dict[int, tuple[int, str]] = {}
    if _has_table(store, "effective_presence"):
        latest_ep_tick = store.scalar("SELECT MAX(tick) FROM effective_presence", default=None)
        if latest_ep_tick is not None:
            for epr in store.query(
                "SELECT agent_id, slot, place_id, source_type FROM effective_presence WHERE tick=?",
                (int(latest_ep_tick),),
            ):
                ep_aid = int(epr["agent_id"])
                ep_slot = str(epr["slot"] or "")
                ep_pid = int(epr["place_id"])
                if ep_slot in {"morning", "evening"} and ep_aid not in home_place_by_agent:
                    home_place_by_agent[ep_aid] = ep_pid
                elif ep_slot == "business":
                    biz_place_by_agent[ep_aid] = (
                        ep_pid,
                        str(epr["source_type"] or "public_commons"),
                    )

    work_place_by_firm: dict[int, int] = {}
    for b in buildings:
        if b.get("firm_id") is not None and b.get("place_id") is not None:
            work_place_by_firm.setdefault(int(b["firm_id"]), int(b["place_id"]))

    active_enrollment_agents: set[int] = set()
    if _has_table(store, "education_enrollments"):
        for er in store.query(
            "SELECT DISTINCT student_id FROM education_enrollments WHERE status='active'"
        ):
            active_enrollment_agents.add(int(er["student_id"]))

    open_litigant_ids: set[int] = set()
    if _has_table(store, "legal_matters"):
        for lr in store.query(
            "SELECT claimant_type, claimant_id, respondent_type, respondent_id FROM legal_matters "
            "WHERE status IN ('filed','pleading','hearing','settlement_offered')"
        ):
            if str(lr["claimant_type"]) == "agent" and lr["claimant_id"] is not None:
                open_litigant_ids.add(int(lr["claimant_id"]))
            if str(lr["respondent_type"]) == "agent" and lr["respondent_id"] is not None:
                open_litigant_ids.add(int(lr["respondent_id"]))

    all_citizens_rows = store.query(
        "SELECT id, name, kind, occupation, role, age, health, retired, alive, region_id, "
        "employer_id, model_tier, arrived_tick, died_tick "
        "FROM agents WHERE kind='citizen' ORDER BY id"
    )
    cohort_by_agent = _citizen_cohort_map(
        world_cfg, [int(r["id"]) for r in all_citizens_rows]
    )
    agent_info_map: dict[int, dict[str, Any]] = {}
    for row in all_citizens_rows:
        aid = int(row["id"])
        tier = plan_tiers.get(aid) or _normalize_model_tier(None, row["model_tier"])
        cohort_meta = cohort_by_agent.get(aid)
        assigned_m = (
            cohort_meta["model"]
            if cohort_meta and cohort_meta.get("model")
            else _resolve_tier_route_model(world_cfg, tier)
        )
        agent_info_map[aid] = {
            "name": str(row["name"]),
            "occupation": str(row["occupation"] or "citizen"),
            "model_tier": tier,
            "assigned_model": assigned_m,
            "model_cohort": (
                cohort_meta["name"]
                if cohort_meta and cohort_meta.get("name")
                else _cohort_name_for_model(world_cfg, assigned_m)
            ),
        }
    for row in store.query("SELECT id, name, occupation, model_tier FROM agents WHERE kind<>'citizen'"):
        aid = int(row["id"])
        inst_tier = plan_tiers.get(aid) or _normalize_model_tier(None, row["model_tier"])
        inst_model = _resolve_tier_route_model(world_cfg, inst_tier)
        agent_info_map[aid] = {
            "name": str(row["name"]),
            "occupation": str(row["occupation"] or "staff"),
            "model_tier": inst_tier,
            "assigned_model": inst_model,
            "model_cohort": _cohort_name_for_model(world_cfg, inst_model),
        }

    active_conversations = _build_communications(
        store,
        agent_info_map,
        world_config=getattr(world, "config", None),
        principal=comm_principal,
        truth_audit=comm_audit,
        conv_limit=10,
        dm_limit=10,
        total_limit=16,
    )
    recent_speaker_ids: set[int] = set()
    last_quote_by_agent: dict[int, dict[str, Any]] = {}
    for conv in active_conversations:
        is_fresh = int(conv["tick"]) >= max(0, tick - 2)
        parts = conv["participants"]
        for turn in reversed(conv["turns"]):
            tid = int(turn["agent_id"])
            if is_fresh:
                recent_speaker_ids.add(tid)
                for p in parts:
                    recent_speaker_ids.add(int(p["id"]))
            if tid not in last_quote_by_agent:
                partner = next((p for p in parts if int(p["id"]) != tid), None)
                last_quote_by_agent[tid] = {
                    "text": turn["excerpt"],
                    "tick": int(turn["tick"]),
                    "partner_id": int(partner["id"]) if partner else None,
                    "partner_name": str(partner["name"]) if partner else None,
                    "source": conv["source"],
                }

    citizens: list[dict[str, Any]] = []
    tier_buckets: dict[str, list[dict[str, Any]]] = {"local": [], "flash": [], "premium": []}
    cohort_buckets: dict[str, list[dict[str, Any]]] = {}
    place_occupants: dict[int, list[int]] = {}

    for row in all_citizens_rows:
        aid = int(row["id"])
        tier = plan_tiers.get(aid) or _normalize_model_tier(None, row["model_tier"])
        cash_cents = checking_map.get(aid, 0)
        sav_cents = savings_map.get(aid, 0)
        stock_cents = share_map.get(aid, 0)
        net_worth = cash_cents + sav_cents + stock_cents
        rid = (
            int(row["region_id"])
            if row["region_id"] is not None
            else (int(regions_rows[0]["id"]) if regions_rows else 1)
        )
        emp_id = int(row["employer_id"]) if row["employer_id"] is not None else None
        lp = life_plans_by_agent.get(aid)
        wins, cases = court_stats_by_agent.get(aid, [0, 0])
        degs = degrees_by_agent.get(aid, [])
        health_str = str(row["health"] or "healthy")
        emp_status = firm_meta_by_id.get(emp_id, {}).get("status") if emp_id is not None else None

        home_pid = home_place_by_agent.get(aid)
        biz_entry = biz_place_by_agent.get(aid)
        work_pid = (
            biz_entry[0]
            if biz_entry and biz_entry[1] in {"routine_work", "agency_assignment"}
            else (work_place_by_firm.get(emp_id) if emp_id is not None else None)
        )
        current_pid = biz_entry[0] if biz_entry else (work_pid or home_pid)
        presence_src = (
            biz_entry[1] if biz_entry else ("routine_work" if work_pid else "routine_home")
        )

        if aid in recent_speaker_ids:
            activity = "conversing"
        elif aid in open_litigant_ids:
            activity = "litigating"
        elif health_str != "healthy" or emp_status == "bankrupt" or cash_cents < 5000:
            activity = "distressed"
        elif aid in active_enrollment_agents:
            activity = "studying"
        elif aid in legislator_ids:
            activity = "governing"
        elif firms_founded_by_agent.get(aid, 0) > 0:
            activity = "founder"
        elif emp_id is not None and emp_status != "bankrupt":
            activity = "working"
        else:
            activity = "commons"

        if bool(row["alive"]) and current_pid is not None:
            place_occupants.setdefault(current_pid, []).append(aid)

        cohort_meta = cohort_by_agent.get(aid)
        assigned_model = (
            cohort_meta["model"]
            if cohort_meta and cohort_meta.get("model")
            else _resolve_tier_route_model(world_cfg, tier)
        )
        resolved_cohort = (
            cohort_meta["name"]
            if cohort_meta and cohort_meta.get("name")
            else _cohort_name_for_model(world_cfg, assigned_model)
        )
        entry = {
            "id": aid,
            "name": str(row["name"]),
            "occupation": str(row["occupation"] or "citizen"),
            "role": str(row["role"] or "citizen"),
            "age": int(row["age"] or 0),
            "health": health_str,
            "retired": bool(row["retired"]),
            "alive": bool(row["alive"]),
            "arrived_tick": int(row["arrived_tick"] or 0),
            "region_id": rid,
            "city_name": region_names.get(rid, f"City #{rid}"),
            "model_tier": tier,
            "assigned_model": assigned_model,
            "model_cohort": resolved_cohort,
            "cash_cents": cash_cents,
            "savings_cents": sav_cents,
            "stock_value_cents": stock_cents,
            "net_worth_cents": net_worth,
            "employer_id": emp_id,
            "employer_name": firm_names.get(emp_id) if emp_id is not None else None,
            "degrees": degs,
            "degree_count": len(degs),
            "firms_founded": firms_founded_by_agent.get(aid, 0),
            "court_wins": wins,
            "court_cases": cases,
            "is_legislator": aid in legislator_ids,
            "is_external": aid in external_ids,
            "has_life_plan": lp is not None,
            "career_goal": str(lp["career_goal"]) if lp else None,
            "home_place_id": home_pid,
            "work_place_id": work_pid,
            "current_place_id": current_pid,
            "presence_source": presence_src,
            "activity_state": activity,
            "last_quote": last_quote_by_agent.get(aid),
        }
        tier_buckets[tier].append(entry)
        if resolved_cohort:
            cohort_buckets.setdefault(resolved_cohort, []).append(entry)
        if entry["alive"] or include_deceased:
            citizens.append(entry)

    for b in buildings:
        pid = b.get("place_id")
        if pid is not None:
            occ = place_occupants.get(int(pid), [])
            b["occupant_count"] = len(occ)
            b["occupant_ids"] = occ[:16]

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

    model_cohorts: list[dict[str, Any]] = []
    for raw_cohort in ((world_cfg.get("llm") or {}).get("citizen_model_cohorts") or []):
        if not isinstance(raw_cohort, dict):
            continue
        cname = str(raw_cohort.get("name") or "").strip()
        if not cname:
            continue
        primary = raw_cohort.get("primary") if isinstance(raw_cohort.get("primary"), dict) else {}
        group = cohort_buckets.get(cname, [])
        living = [c for c in group if c["alive"]]
        n_total = len(group)
        n_living = len(living)
        nw_list = [c["net_worth_cents"] for c in living]
        cash_list = [c["cash_cents"] for c in living]
        total_cases = sum(c["court_cases"] for c in group)
        total_wins = sum(c["court_wins"] for c in group)
        model_cohorts.append({
            "name": cname,
            "provider": str(primary.get("provider") or ""),
            "model": str(primary.get("model") or ""),
            "configured_count": int(raw_cohort.get("count") or 0),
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

    return citizens, active_conversations, leaderboard, model_cohorts


def build_civilization_overview(
    world: Any,
    *,
    firm_limit: int | None = 30,
    include_deceased: bool = False,
    principal: Principal | None = None,
    truth_audit: Any = None,
) -> dict[str, Any]:
    store = world.store
    e = world.economy
    tick = int(store.tick)
    meta_row = store.get_meta()
    run_id = str(meta_row["run_id"] if meta_row else "")
    reconciled_ok, grand_sum_cents = _cached_reconcile(world)

    regions_rows = [dict(r) for r in store.query("SELECT * FROM regions ORDER BY id")]
    region_names = {int(r["id"]): str(r["name"]) for r in regions_rows}
    corridors: list[dict[str, Any]] = []
    if _has_table(store, "city_corridors"):
        for row in store.query("SELECT * FROM city_corridors ORDER BY id"):
            item = dict(row)
            item["origin_name"] = region_names.get(
                int(item["origin_region_id"]), f"City #{item['origin_region_id']}"
            )
            item["destination_name"] = region_names.get(
                int(item["destination_region_id"]), f"City #{item['destination_region_id']}"
            )
            corridors.append(item)

    firm_names = {int(r["id"]): str(r["name"]) for r in store.query("SELECT id, name FROM firms")}
    world_cfg = getattr(world, "config", None) or {}
    parcels, buildings, firm_meta_by_id = _build_parcels_and_buildings(
        store,
        tick=tick,
        world_cfg=world_cfg,
        regions_rows=regions_rows,
        firm_names=firm_names,
    )

    comm_principal, comm_audit = _resolve_comm_principal(
        world, principal=principal, truth_audit=truth_audit
    )
    citizens, active_conversations, leaderboard, model_cohorts = _build_citizens_and_leaderboard(
        world,
        tick=tick,
        world_cfg=world_cfg,
        regions_rows=regions_rows,
        region_names=region_names,
        firm_names=firm_names,
        firm_meta_by_id=firm_meta_by_id,
        buildings=buildings,
        include_deceased=include_deceased,
        comm_principal=comm_principal,
        comm_audit=comm_audit,
    )
    cities, stock_market, universities = _build_cities_stock_and_universities(
        store,
        regions_rows=regions_rows,
        region_names=region_names,
        citizens=citizens,
        buildings=buildings,
        parcels=parcels,
        firm_limit=firm_limit,
    )

    open_court_cases = (
        int(
            store.scalar(
                "SELECT COUNT(*) FROM legal_matters "
                "WHERE status IN ('filed','pleading','hearing','settlement_offered')",
                default=0,
            )
        )
        if _has_table(store, "legal_matters")
        else 0
    )
    enacted_bills = (
        int(store.scalar("SELECT COUNT(*) FROM bills WHERE status='enacted'", default=0))
        if _has_table(store, "bills")
        else 0
    )
    total_firms = int(
        store.scalar("SELECT COUNT(*) FROM firms WHERE status<>'bankrupt'", default=0)
    )
    total_spend_usd = (
        round(
            float(store.scalar("SELECT COALESCE(SUM(cost_usd), 0) FROM llm_calls", default=0.0)),
            4,
        )
        if _has_table(store, "llm_calls")
        else 0.0
    )
    total_conversations = (
        int(store.scalar("SELECT COUNT(*) FROM conversations", default=0))
        if _has_table(store, "conversations")
        else 0
    )
    if _has_table(store, "comm_messages") and _has_table(store, "comm_audiences"):
        comm_summary = public_communication_summary(
            store,
            as_of_tick=tick,
            unseal_lag_ticks=comm_principal.unseal_lag_ticks,
        )
        public_dm_count = int(comm_summary["published"]) + int(
            comm_summary.get("unsealed_total", 0)
        )
        authorized_dm_count = sum(
            1 for item in active_conversations if item["source"] == "direct_message"
        )
        total_direct_messages = max(public_dm_count, authorized_dm_count)
    else:
        total_direct_messages = 0
    routed_models = {
        tier_key: _resolve_tier_model(world_cfg, tier_key)
        for tier_key in ("local", "flash", "premium")
    }

    return {
        "meta": {
            "run_id": run_id,
            "tick": tick,
            "status": str(getattr(world, "status", "idle")),
            "pause_reason": getattr(world, "last_pause_reason", None),
            "semantics_version": int(e.engine_semantics_version),
            "living_citizens": sum(1 for c in citizens if c["alive"]),
            "cities_count": len(cities),
            "corridors_count": len(corridors),
            "firms_count": total_firms,
            "hospitals_count": sum(c["hospitals_count"] for c in cities),
            "universities_count": len(universities),
            "open_court_cases": open_court_cases,
            "enacted_bills": enacted_bills,
            "total_conversations": total_conversations,
            "total_direct_messages": total_direct_messages,
            "total_spend_usd": total_spend_usd,
            "routed_models": routed_models,
            "presets": _build_curated_presets(),
            "ledger_conserved": bool(reconciled_ok and grand_sum_cents == 0),
            "grand_sum_cents": grand_sum_cents,
        },
        "cities": cities,
        "corridors": corridors,
        "parcels": parcels,
        "buildings": buildings,
        "citizens": citizens,
        "active_conversations": active_conversations,
        "model_iq_leaderboard": leaderboard,
        "model_cohorts": model_cohorts,
        "banks": _build_banks(store, region_names=region_names),
        "stock_market": stock_market,
        "universities": universities,
        "city_pressures": (
            e.city_growth.latest_pressures()
            if hasattr(e, "city_growth") and e.city_growth.enabled
            else []
        ),
        "bankrupt_auctions": (
            e.distress.open_auctions(limit=12)
            if hasattr(e, "distress") and e.distress.enabled
            else []
        ),
    }
