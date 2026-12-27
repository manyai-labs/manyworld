"""Shared SQL, tier-label, valuation, reconciliation, and communication helpers for Living Civilization."""
from __future__ import annotations

import os
import re
from typing import Any

from communications.policy import AccessBasis, CommunicationPolicy, Principal
from engine.store import load_json
from server.projections.envelope import ordinary_principal_for_store


_RING_RE = re.compile(r"r(?:ing)?(\d+)", re.IGNORECASE)

_RECIPIENT_ACCESS_BASES = {
    AccessBasis.SENDER,
    AccessBasis.DIRECT_DELIVERY,
    AccessBasis.PUBLIC_UNSEALING,
    AccessBasis.LEGAL_DISCLOSURE,
    AccessBasis.OPERATOR_TRUTH,
}


def _parcel_ring(parcel_key: str) -> int:
    m = _RING_RE.search(str(parcel_key or ""))
    return int(m.group(1)) if m else 0


def _has_table(store: Any, name: str) -> bool:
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


def _tier_display_label(
    config: dict[str, Any] | None, tier_key: str, default_label: str
) -> str:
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


def _resolve_tier_route_model(config: dict[str, Any] | None, tier_key: str) -> str:
    """Resolve the concrete tier/default model ID for citizens outside explicit cohort slots."""
    llm = (config or {}).get("llm") or {}
    tier_routes = llm.get("tier_routes") or {}
    route = tier_routes.get(tier_key)
    if isinstance(route, dict) and isinstance(route.get("primary"), dict):
        route = route["primary"]
    model = str(route.get("model") or "").strip() if isinstance(route, dict) else ""
    if model:
        return model
    default_route = llm.get("default_route") or {}
    if isinstance(default_route, dict) and default_route.get("model"):
        return str(default_route["model"]).strip()
    return "scripted"


def _resolve_tier_model(config: dict[str, Any] | None, tier_key: str) -> str:
    llm = (config or {}).get("llm") or {}
    cohorts = llm.get("citizen_model_cohorts")
    if isinstance(cohorts, list) and len(cohorts) > 0:
        return f"{tier_key}-cohort"
    tier_routes = llm.get("tier_routes") or {}
    route = tier_routes.get(tier_key)
    if isinstance(route, dict) and isinstance(route.get("primary"), dict):
        route = route["primary"]
    model = str(route.get("model") or "").strip() if isinstance(route, dict) else ""
    if model:
        return model
    default_route = llm.get("default_route") or {}
    if isinstance(default_route, dict) and default_route.get("model"):
        return str(default_route["model"]).strip()
    return "scripted"


def _citizen_cohort_map(
    config: dict[str, Any] | None, ordered_citizen_ids: list[int]
) -> dict[int, dict[str, str]]:
    """Deterministically map citizen IDs to configured llm.citizen_model_cohorts."""
    llm = (config or {}).get("llm") or {}
    cohorts = llm.get("citizen_model_cohorts")
    if not isinstance(cohorts, list) or not cohorts:
        return {}
    mapping: dict[int, dict[str, str]] = {}
    offset = 0
    for cohort in cohorts:
        if not isinstance(cohort, dict):
            continue
        count = int(cohort.get("count") or 0)
        if count <= 0:
            continue
        primary = cohort.get("primary") if isinstance(cohort.get("primary"), dict) else {}
        info = {
            "name": str(cohort.get("name") or "").strip(),
            "provider": str(primary.get("provider") or "").strip(),
            "model": str(primary.get("model") or "").strip(),
        }
        for aid in ordered_citizen_ids[offset : offset + count]:
            mapping[int(aid)] = info
        offset += count
    return mapping


def _cohort_name_for_model(config: dict[str, Any] | None, model: str | None) -> str | None:
    """Resolve a configured citizen cohort short name matching a primary model ID."""
    target = str(model or "").strip()
    if not target:
        return None
    llm = (config or {}).get("llm") or {}
    cohorts = llm.get("citizen_model_cohorts")
    if not isinstance(cohorts, list):
        return None
    for cohort in cohorts:
        if not isinstance(cohort, dict):
            continue
        primary = cohort.get("primary") if isinstance(cohort.get("primary"), dict) else {}
        if str(primary.get("model") or "").strip() == target:
            name = str(cohort.get("name") or "").strip()
            if name:
                return name
    return None


def _build_curated_presets() -> list[dict[str, Any]]:
    has_venice = bool(os.environ.get("VENICE_API_KEY"))
    has_openai = bool(os.environ.get("OPENAI_API_KEY"))
    has_openrouter = bool(os.environ.get("OPENROUTER_API_KEY"))
    return [
        {
            "id": "openrouter-free-multi",
            "name": "OpenRouter 6-Model Free Civilization",
            "summary": "Six $0 OpenRouter free models running concurrently across Foundersburg citizens with LLM-to-LLM conversations and messaging.",
            "models": [
                "nvidia/nemotron-3.5-super-vl:free",
                "nvidia/nemotron-3.5-lightning:free",
                "nvidia/nemotron-3-nano-omni-30b-a3b-reasoning:free",
                "recursive/flint-v1.1:free",
                "liquid/lfm-3-1.7b:free",
                "openrouter/free",
            ],
            "required_env": "OPENROUTER_API_KEY",
            "env_configured": has_openrouter,
            "cli_command": ".venv/bin/python run.py --config runs/openrouter-free-multi.yaml --ticks 30 --serve --approve-live-inference --host 127.0.0.1 --port 8092",
        },
        {
            "id": "venice-multi-model",
            "name": "Venice 3-Way Model-IQ",
            "summary": "Head-to-head stratified tournament: Qwen 4 vs MiniMax M3.1 vs DeepSeek V4.1 with equalized starting wealth.",
            "models": ["qwen-4-35b-a3b", "minimax-m3-1-flash", "deepseek-v4-1-flash-1214"],
            "required_env": "VENICE_API_KEY",
            "env_configured": has_venice,
            "cli_command": ".venv/bin/python run.py --config runs/venice-multi-model.yaml --ticks 30 --serve --approve-live-inference --host 127.0.0.1 --port 8092",
        },
        {
            "id": "venice-deepseek-uncensored",
            "name": "Venice DeepSeek Uncensored",
            "summary": "All citizens & institutions powered by deepseek-v4-1-flash-uncensored with faster elections and food headroom.",
            "models": ["deepseek-v4-1-flash-uncensored"],
            "required_env": "VENICE_API_KEY",
            "env_configured": has_venice,
            "cli_command": ".venv/bin/python run.py --config runs/venice-deepseek-uncensored.yaml --ticks 30 --serve --approve-live-inference --host 127.0.0.1 --port 8092",
        },
        {
            "id": "local-inkling-360d",
            "name": "Local Ollama (Inkling Mini)",
            "summary": "Zero-API-cost local inference loop on Ollama for long-horizon 360-day civilization runs.",
            "models": ["inkling-2-mini:latest"],
            "required_env": None,
            "env_configured": True,
            "cli_command": ".venv/bin/python run.py --config runs/local-inkling-360d.yaml --ticks 30 --serve --approve-live-inference --host 127.0.0.1 --port 8092",
        },
        {
            "id": "founding-town",
            "name": "Scripted Free Baseline",
            "summary": "Deterministic provider-free mechanics profile for instant local demos and reproducible regression runs.",
            "models": ["scripted"],
            "required_env": None,
            "env_configured": True,
            "cli_command": ".venv/bin/python run.py --config runs/founding-town.yaml --ticks 30 --serve --host 127.0.0.1 --port 8092",
        },
        {
            "id": "mixed-openai-local-30d",
            "name": "Mixed OpenAI + Local",
            "summary": "Hybrid run pairing local baseline citizens with OpenAI frontier elites.",
            "models": ["local", "openai"],
            "required_env": "OPENAI_API_KEY",
            "env_configured": has_openai,
            "cli_command": ".venv/bin/python run.py --config runs/mixed-openai-local-30d.yaml --ticks 30 --serve --approve-live-inference --host 127.0.0.1 --port 8092",
        },
    ]


def _friendly_place_title(
    raw_name: str,
    btype: str,
    firm_name: str | None,
    *,
    is_university: bool = False,
) -> tuple[str, str]:
    if is_university:
        return ("Foundersburg University", firm_name or "Academic Campus")
    cleaned = re.sub(r"\s+Workplace$", "", str(raw_name or "")).strip()
    cleaned = re.sub(r"^Foundersburg\s+", "", cleaned).strip()
    if btype == "residential_district" or cleaned.startswith("Residential District"):
        return (cleaned or "Residential Block", "Housing Quarter")
    if btype == "public_commons":
        return ("Public Commons", "Civic Park & Plaza")
    if btype == "licensing_office":
        return ("Permit Office", "City Hall & Registry")
    if btype == "hospital":
        return (cleaned or firm_name or "Hospital", "Healthcare District")
    if btype == "courthouse":
        return (cleaned or "City Courthouse", "Judicial District")
    if firm_name:
        return (firm_name, btype.replace("_", " ").title())
    return (cleaned or raw_name or "City Landmark", btype.replace("_", " ").title())


def _trim_quote(text: object, max_len: int = 180) -> str:
    clean = " ".join(str(text or "").split())
    if len(clean) <= max_len:
        return clean
    return clean[: max_len - 1].rstrip() + "…"


def _resolve_comm_principal(
    world: Any,
    *,
    principal: Principal | None = None,
    truth_audit: Any = None,
) -> tuple[Principal, Any]:
    if principal is not None:
        return principal, truth_audit
    store = world.store
    return (
        ordinary_principal_for_store(
            store, getattr(world, "config", None), as_of_tick=int(store.tick)
        ),
        None,
    )


def _build_communications(
    store: Any,
    agent_info: dict[int, dict[str, Any]],
    *,
    world_config: dict[str, Any] | None = None,
    principal: Principal | None = None,
    truth_audit: Any = None,
    conv_limit: int = 20,
    dm_limit: int = 28,
    total_limit: int = 40,
) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    current_tick = int(store.tick)

    if _has_table(store, "conversations") and _has_table(store, "messages"):
        convs = store.query(
            "SELECT id, tick, participant_ids, topic FROM conversations "
            "ORDER BY tick DESC, id DESC LIMIT ?",
            (int(conv_limit),),
        )
        conv_ids = [int(c["id"]) for c in convs]
        turns_by_conv: dict[int, list[dict[str, Any]]] = {}
        if conv_ids:
            placeholders = ",".join("?" for _ in conv_ids)
            for m in store.query(
                f"SELECT id, conv_id, tick, agent_id, text, seq FROM messages "
                f"WHERE conv_id IN ({placeholders}) ORDER BY conv_id, seq, id",
                tuple(conv_ids),
            ):
                aid = int(m["agent_id"])
                info = agent_info.get(aid, {})
                turn_entry = {
                    "id": int(m["id"]),
                    "agent_id": aid,
                    "name": str(info.get("name") or f"Citizen #{aid}"),
                    "tier": str(info.get("model_tier") or "local"),
                    "occupation": str(info.get("occupation") or "citizen"),
                    "text": str(m["text"] or ""),
                    "excerpt": _trim_quote(m["text"], 170),
                    "tick": int(m["tick"]),
                    "seq": int(m["seq"] or 0),
                }
                if info.get("assigned_model"):
                    turn_entry["model"] = str(info["assigned_model"])
                if info.get("model_cohort"):
                    turn_entry["cohort"] = str(info["model_cohort"])
                turns_by_conv.setdefault(int(m["conv_id"]), []).append(turn_entry)
        for c in convs:
            cid = int(c["id"])
            raw_pids = load_json(c["participant_ids"], [])
            pids = [
                int(p)
                for p in raw_pids
                if isinstance(p, (int, float)) or str(p).isdigit()
            ]
            participants = []
            for pid in pids:
                pinfo = agent_info.get(pid, {})
                p_entry = {
                    "id": pid,
                    "name": str(pinfo.get("name") or f"Citizen #{pid}"),
                    "tier": str(pinfo.get("model_tier") or "local"),
                    "occupation": str(pinfo.get("occupation") or "citizen"),
                }
                if pinfo.get("assigned_model"):
                    p_entry["model"] = str(pinfo["assigned_model"])
                if pinfo.get("model_cohort"):
                    p_entry["cohort"] = str(pinfo["model_cohort"])
                participants.append(p_entry)
            turns = turns_by_conv.get(cid, [])
            if not turns:
                continue
            items.append({
                "id": f"conv:{cid}",
                "sort_id": cid,
                "source": "conversation",
                "tick": int(c["tick"]),
                "topic": str(c["topic"] or "City Conversation"),
                "visibility": "public",
                "participants": participants,
                "turns": turns,
                "excerpt": turns[-1]["excerpt"],
            })

    if _has_table(store, "comm_messages") and _has_table(store, "comm_threads"):
        effective_principal = (
            principal
            if principal is not None
            else ordinary_principal_for_store(store, world_config, as_of_tick=current_tick)
        )
        comm_policy = CommunicationPolicy(store, truth_audit=truth_audit)
        scan_limit = max(int(dm_limit) * 8, 200)
        candidate_rows = store.query(
            "SELECT id FROM comm_messages WHERE created_tick<=? "
            "ORDER BY created_tick DESC, id DESC LIMIT ?",
            (current_tick, scan_limit),
        )
        dm_rows: list[dict[str, Any]] = []
        for crow in candidate_rows:
            auth_msg = comm_policy.authorized_message(
                effective_principal,
                int(crow["id"]),
                as_of_tick=current_tick,
                include_body=True,
            )
            if auth_msg is None:
                continue
            dm_rows.append(auth_msg)
            if len(dm_rows) >= int(dm_limit):
                break
        recipient_allowed_ids = [
            int(r["id"])
            for r in dm_rows
            if r.get("access_basis")
            and AccessBasis(str(r["access_basis"])) in _RECIPIENT_ACCESS_BASES
        ]
        operator_truth_ids = {
            int(r["id"])
            for r in dm_rows
            if r.get("access_basis") == AccessBasis.OPERATOR_TRUTH.value
        }
        recipients_by_msg: dict[int, list[int]] = {}
        if recipient_allowed_ids and _has_table(store, "comm_deliveries"):
            placeholders = ",".join("?" for _ in recipient_allowed_ids)
            for dr in store.query(
                f"SELECT message_id, recipient_agent_id, delivery_tick FROM comm_deliveries "
                f"WHERE message_id IN ({placeholders}) AND delivery_tick<=? ORDER BY id",
                (*recipient_allowed_ids, current_tick),
            ):
                recipients_by_msg.setdefault(int(dr["message_id"]), []).append(
                    int(dr["recipient_agent_id"])
                )
        if recipient_allowed_ids and _has_table(store, "comm_audiences"):
            placeholders = ",".join("?" for _ in recipient_allowed_ids)
            for ar in store.query(
                f"SELECT message_id, audience_agent_id, resolved_tick FROM comm_audiences "
                f"WHERE message_id IN ({placeholders}) AND audience_agent_id IS NOT NULL ORDER BY id",
                tuple(recipient_allowed_ids),
            ):
                mid = int(ar["message_id"])
                resolved_tick = ar["resolved_tick"]
                if mid not in operator_truth_ids and (
                    resolved_tick is None or int(resolved_tick) > current_tick
                ):
                    continue
                aid = int(ar["audience_agent_id"])
                existing = recipients_by_msg.setdefault(mid, [])
                if aid not in existing:
                    existing.append(aid)

        for r in dm_rows:
            mid = int(r["id"])
            sid = int(r["sender_agent_id"])
            recs = recipients_by_msg.get(mid, [])
            part_ids = [sid] + [rid for rid in recs if rid != sid][:3]
            participants = []
            for pid in part_ids:
                pinfo = agent_info.get(pid, {})
                p_entry = {
                    "id": pid,
                    "name": str(pinfo.get("name") or f"Citizen #{pid}"),
                    "tier": str(pinfo.get("model_tier") or "local"),
                    "occupation": str(pinfo.get("occupation") or "citizen"),
                }
                if pinfo.get("assigned_model"):
                    p_entry["model"] = str(pinfo["assigned_model"])
                if pinfo.get("model_cohort"):
                    p_entry["cohort"] = str(pinfo["model_cohort"])
                participants.append(p_entry)
            s_info = agent_info.get(sid, {})
            body = str(r["body_text"] or "")
            dm_turn = {
                "id": mid,
                "agent_id": sid,
                "name": str(s_info.get("name") or f"Citizen #{sid}"),
                "tier": str(s_info.get("model_tier") or "local"),
                "occupation": str(s_info.get("occupation") or "citizen"),
                "text": body,
                "excerpt": _trim_quote(body, 170),
                "tick": int(r["created_tick"]),
                "seq": 0,
            }
            if s_info.get("assigned_model"):
                dm_turn["model"] = str(s_info["assigned_model"])
            if s_info.get("model_cohort"):
                dm_turn["cohort"] = str(s_info["model_cohort"])
            items.append({
                "id": f"dm:{mid}",
                "sort_id": mid,
                "source": "direct_message",
                "tick": int(r["created_tick"]),
                "topic": str(r["subject"] or "Direct Message"),
                "visibility": str(r["visibility"] or "participants"),
                "access_basis": r.get("access_basis"),
                "participants": participants,
                "turns": [dm_turn],
                "excerpt": _trim_quote(body, 170),
            })

    items.sort(
        key=lambda it: (
            int(it["tick"]),
            int(it["source"] == "conversation"),
            int(it["sort_id"]),
        ),
        reverse=True,
    )
    for it in items:
        it.pop("sort_id", None)
    return items[: int(total_limit)]


def _active_model_tiers(store: Any) -> dict[int, str]:
    out: dict[int, str] = {}
    if _has_table(store, "compute_subscriptions"):
        for row in store.query(
            "SELECT agent_id, tier FROM compute_subscriptions WHERE status='active' ORDER BY id DESC"
        ):
            aid = int(row["agent_id"])
            if aid not in out:
                out[aid] = _normalize_model_tier(str(row["tier"]), None)
    return out


def _latest_firm_prices(store: Any) -> dict[int, int]:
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


def _share_values_by_agent(store: Any) -> dict[int, int]:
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


def _account_balances_by_agent(store: Any) -> tuple[dict[int, int], dict[int, int]]:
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


def _cached_reconcile(world: Any) -> tuple[bool, int]:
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


def _build_cities_stock_and_universities(
    store: Any,
    *,
    regions_rows: list[dict[str, Any]],
    region_names: dict[int, str],
    citizens: list[dict[str, Any]],
    buildings: list[dict[str, Any]],
    parcels: list[dict[str, Any]],
    firm_limit: int | None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    cities: list[dict[str, Any]] = []
    for r in regions_rows:
        rid = int(r["id"])
        r_citizens = [c for c in citizens if c["region_id"] == rid and c["alive"]]
        r_buildings = [b for b in buildings if b["region_id"] == rid]
        r_parcels = [p for p in parcels if int(p["region_id"]) == rid]
        r_firms = int(
            store.scalar(
                "SELECT COUNT(*) FROM firms WHERE region_id=? AND status<>'bankrupt'",
                (rid,),
                default=0,
            )
        )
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
        emps = int(
            store.scalar(
                "SELECT COUNT(*) FROM employments WHERE firm_id=? AND status='active'",
                (fid,),
                default=0,
            )
        )
        price = firm_prices.get(fid)
        shares = int(row["shares_outstanding"] or 0)
        stock_market.append({
            "id": fid,
            "name": str(row["name"]),
            "sector": str(row["sector"] or "services"),
            "status": str(row["status"]),
            "region_id": int(row["region_id"]) if row["region_id"] is not None else None,
            "city_name": (
                region_names.get(int(row["region_id"]), "")
                if row["region_id"] is not None
                else ""
            ),
            "last_price_cents": price,
            "priced": price is not None,
            "shares_outstanding": shares,
            "market_cap_cents": (price * shares) if price is not None else None,
            "cash_cents": int(row["cash_cents"] or 0),
            "employees": emps,
        })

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
            enrolled = int(
                store.scalar(
                    "SELECT COUNT(*) FROM education_enrollments WHERE program_id=? AND status='active'",
                    (pid,),
                    default=0,
                )
            )
            grads = int(
                store.scalar(
                    "SELECT COUNT(*) FROM education_credentials ec "
                    "JOIN education_enrollments ee ON ee.id=ec.enrollment_id WHERE ee.program_id=?",
                    (pid,),
                    default=0,
                )
            )
            sch_rem = 0
            if _has_table(store, "education_scholarships"):
                sch_rem = int(
                    store.scalar(
                        "SELECT COALESCE(SUM(remaining_cents), 0) FROM education_scholarships "
                        "WHERE program_id=? AND status='active'",
                        (pid,),
                        default=0,
                    )
                )
            tuition = (
                int(row["required_minutes"]) // max(1, int(row["session_minutes"]))
            ) * int(row["fee_per_session_cents"])
            school_key_raw = str(row["school_key"] or "").strip()
            school_label = (
                " ".join(
                    part.capitalize()
                    for part in school_key_raw.replace("-", " ").replace("_", " ").split()
                )
                if school_key_raw
                else str(row["firm_name"])
            )
            universities.append({
                "program_id": pid,
                "school_id": int(row["school_id"]),
                "school_key": school_key_raw,
                "name": school_label,
                "operator_name": str(row["firm_name"]),
                "region_id": int(row["region_id"]) if row["region_id"] is not None else None,
                "major": str(row["curriculum_key"]).removeprefix("major_"),
                "seats": int(row["seats"]),
                "enrolled": enrolled,
                "graduates": grads,
                "tuition_cents": tuition,
                "scholarship_remaining_cents": sch_rem,
            })

    return cities, stock_market, universities


def _build_banks(
    store: Any, *, region_names: dict[int, str]
) -> list[dict[str, Any]]:
    """Build public bank summary rows for the Living Civilization Economy tab."""
    if not _has_table(store, "banks"):
        return []
    banks: list[dict[str, Any]] = []
    for row in store.query(
        "SELECT b.id, b.name, b.status, b.region_id, b.currency_code, "
        "b.reserve_requirement_bps, "
        "COALESCE(ra.balance_cents, 0) AS reserves_cents "
        "FROM banks b "
        "LEFT JOIN accounts ra ON ra.id = b.reserve_account_id "
        "ORDER BY b.id"
    ):
        bid = int(row["id"])
        deposits = int(
            store.scalar(
                "SELECT COALESCE(SUM(balance_cents), 0) FROM accounts "
                "WHERE bank_id=? AND kind IN ('checking', 'savings')",
                (bid,),
                default=0,
            )
        )
        reserves = int(row["reserves_cents"] or 0)
        ratio_bps = (
            int(round((reserves * 10_000) / deposits))
            if deposits > 0
            else None
        )
        active_loans = (
            int(
                store.scalar(
                    "SELECT COUNT(*) FROM loans WHERE bank_id=? AND status='active'",
                    (bid,),
                    default=0,
                )
            )
            if _has_table(store, "loans")
            else 0
        )
        rid = int(row["region_id"]) if row["region_id"] is not None else None
        banks.append({
            "id": bid,
            "name": str(row["name"]),
            "status": str(row["status"] or "open"),
            "region_id": rid,
            "city_name": region_names.get(rid, "") if rid is not None else "",
            "currency_code": str(row["currency_code"] or "NSD"),
            "reserves_cents": reserves,
            "deposits_cents": deposits,
            "reserve_ratio_bps": ratio_bps,
            "reserve_requirement_bps": int(row["reserve_requirement_bps"] or 1000),
            "active_loans_count": active_loans,
        })
    return banks
