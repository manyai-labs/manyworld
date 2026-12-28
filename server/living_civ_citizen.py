"""Citizen biography and city pulse projections for Living Civilization."""
from __future__ import annotations

import re
from typing import Any

from fastapi import HTTPException

from communications.policy import CommunicationPolicy, Principal
from engine.store import load_json
from server.living_civ_helpers import (
    _account_balances_by_agent,
    _active_model_tiers,
    _build_communications,
    _citizen_cohort_map,
    _cohort_name_for_model,
    _has_table,
    _latest_firm_prices,
    _normalize_model_tier,
    _resolve_comm_principal,
    _resolve_tier_route_model,
)


def build_citizen_biography(
    world: Any,
    agent_id: int,
    *,
    principal: Principal | None = None,
    truth_audit: Any = None,
    allowed_event_kinds: frozenset[str] | None = None,
) -> dict[str, Any]:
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
    world_cfg = getattr(world, "config", None) or {}
    citizen_ids = [
        int(r["id"])
        for r in store.query("SELECT id FROM agents WHERE kind='citizen' ORDER BY id")
    ]
    cohort_meta = _citizen_cohort_map(world_cfg, citizen_ids).get(aid)
    assigned_model = (
        cohort_meta["model"]
        if cohort_meta and cohort_meta.get("model")
        else _resolve_tier_route_model(world_cfg, tier)
    )
    model_cohort = (
        cohort_meta["name"]
        if cohort_meta and cohort_meta.get("name")
        else _cohort_name_for_model(world_cfg, assigned_model)
    )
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

    life_plan = (
        world.economy.life_plans.get(aid) if _has_table(store, "agent_life_plans") else None
    )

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
            store.query_one(
                "SELECT 1 FROM external_agent_connections WHERE actor_id=? LIMIT 1", (aid,)
            )
            is not None
        )

    if allowed_event_kinds is None:
        event_rows = store.query(
            "SELECT id, tick, phase, kind, payload_json FROM events "
            "WHERE subject_type='agent' AND subject_id=? ORDER BY id DESC LIMIT 20",
            (aid,),
        )
    elif allowed_event_kinds:
        sorted_kinds = sorted(allowed_event_kinds)
        placeholders = ",".join("?" for _ in sorted_kinds)
        event_rows = store.query(
            "SELECT id, tick, phase, kind, payload_json FROM events "
            f"WHERE subject_type='agent' AND subject_id=? AND kind IN ({placeholders}) "
            "ORDER BY id DESC LIMIT 20",
            (aid, *sorted_kinds),
        )
    else:
        event_rows = []
    recent_events = [
        {
            "id": int(r["id"]),
            "tick": int(r["tick"]),
            "phase": str(r["phase"]),
            "kind": str(r["kind"]),
            "payload": load_json(r["payload_json"], {}),
        }
        for r in event_rows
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

    current_place_name: str | None = None
    if _has_table(store, "effective_presence") and _has_table(store, "places"):
        p_row = store.query_one(
            "SELECT p.name FROM effective_presence ep JOIN places p ON p.id=ep.place_id "
            "WHERE ep.agent_id=? ORDER BY ep.tick DESC, (ep.slot='business') DESC LIMIT 1",
            (aid,),
        )
        if p_row is not None:
            current_place_name = (
                re.sub(r"\s+Workplace$", "", str(p_row["name"] or "")).strip() or None
            )

    bio_agent_names = {
        int(r["id"]): str(r["name"])
        for r in store.query("SELECT id, name FROM agents")
    }
    recent_conversations: list[dict[str, Any]] = []
    if _has_table(store, "messages") and _has_table(store, "conversations"):
        for mr in store.query(
            "SELECT m.id, m.conv_id, m.tick, m.agent_id, m.text, c.topic, c.participant_ids "
            "FROM messages m JOIN conversations c ON c.id=m.conv_id "
            "WHERE m.agent_id=? OR ("
            "  json_valid(c.participant_ids) AND EXISTS ("
            "    SELECT 1 FROM json_each(c.participant_ids) je WHERE CAST(je.value AS INTEGER)=?"
            "  )"
            ") "
            "ORDER BY m.tick DESC, m.id DESC LIMIT 10",
            (aid, aid),
        ):
            raw_pids = load_json(mr["participant_ids"], [])
            pids = [
                int(p)
                for p in raw_pids
                if isinstance(p, (int, float)) or str(p).isdigit()
            ]
            if aid not in pids and int(mr["agent_id"]) != aid:
                continue
            speaker_id = int(mr["agent_id"])
            partner_id = next((p for p in pids if p != aid), None)
            recent_conversations.append({
                "id": f"conv:{mr['conv_id']}:m:{mr['id']}",
                "source": "conversation",
                "tick": int(mr["tick"]),
                "topic": str(mr["topic"] or "Conversation"),
                "speaker_id": speaker_id,
                "speaker_name": bio_agent_names.get(speaker_id, f"Citizen #{speaker_id}"),
                "partner_id": partner_id,
                "partner_name": (
                    bio_agent_names.get(partner_id, f"Citizen #{partner_id}")
                    if partner_id
                    else None
                ),
                "text": str(mr["text"] or ""),
            })
    if _has_table(store, "comm_messages") and _has_table(store, "comm_threads"):
        current_tick = int(store.tick)
        comm_principal, comm_audit = _resolve_comm_principal(
            world, principal=principal, truth_audit=truth_audit
        )
        comm_policy = CommunicationPolicy(store, truth_audit=comm_audit)
        dm_added = 0
        for dm in store.query(
            "SELECT id FROM comm_messages "
            "WHERE sender_agent_id=? AND created_tick<=? "
            "ORDER BY created_tick DESC, id DESC LIMIT 48",
            (aid, current_tick),
        ):
            auth_msg = comm_policy.authorized_message(
                comm_principal,
                int(dm["id"]),
                as_of_tick=current_tick,
                include_body=True,
            )
            if auth_msg is None:
                continue
            recent_conversations.append({
                "id": f"dm:{auth_msg['id']}",
                "source": "direct_message",
                "tick": int(auth_msg["created_tick"]),
                "topic": str(auth_msg["subject"] or "Direct Message"),
                "visibility": str(auth_msg["visibility"] or "participants"),
                "access_basis": auth_msg.get("access_basis"),
                "speaker_id": aid,
                "speaker_name": agent_name,
                "partner_id": None,
                "partner_name": None,
                "text": str(auth_msg["body_text"] or ""),
            })
            dm_added += 1
            if dm_added >= 6:
                break
    recent_conversations.sort(key=lambda it: int(it["tick"]), reverse=True)
    recent_conversations = recent_conversations[:10]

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
            "assigned_model": assigned_model,
            "model_cohort": model_cohort,
            "is_external": is_external,
            "arrived_tick": int(agent["arrived_tick"] or 0),
            "died_tick": int(agent["died_tick"]) if agent["died_tick"] is not None else None,
            "current_place_name": current_place_name,
        },
        "finances": {
            "cash_cents": cash_cents,
            "savings_cents": savings_cents,
            "stock_value_cents": stock_value_cents,
            "net_worth_cents": cash_cents + savings_cents + stock_value_cents,
        },
        "credit_profile": (
            world.economy.credit_bureau.get_profile(aid)
            if hasattr(world.economy, "credit_bureau") and world.economy.credit_bureau.enabled
            else None
        ),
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
        "recent_conversations": recent_conversations,
        "news_mentions": news_mentions,
    }


def build_civilization_pulse(
    world: Any,
    *,
    article_limit: int | None = 25,
    trial_limit: int | None = 20,
    principal: Principal | None = None,
    truth_audit: Any = None,
) -> dict[str, Any]:
    store = world.store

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

    pulse_plan_tiers = _active_model_tiers(store)
    pulse_world_cfg = getattr(world, "config", None) or {}
    pulse_all_agents = list(
        store.query("SELECT id, kind, name, occupation, model_tier FROM agents ORDER BY id")
    )
    pulse_cohort_map = _citizen_cohort_map(
        pulse_world_cfg,
        [int(r["id"]) for r in pulse_all_agents if str(r["kind"]) == "citizen"],
    )
    pulse_agent_info: dict[int, dict[str, Any]] = {}
    for r in pulse_all_agents:
        pid = int(r["id"])
        ptier = pulse_plan_tiers.get(pid) or _normalize_model_tier(None, r["model_tier"])
        cmeta = pulse_cohort_map.get(pid)
        passigned = (
            cmeta["model"]
            if cmeta and cmeta.get("model")
            else _resolve_tier_route_model(pulse_world_cfg, ptier)
        )
        pulse_agent_info[pid] = {
            "name": str(r["name"]),
            "occupation": str(r["occupation"] or "citizen"),
            "model_tier": ptier,
            "assigned_model": passigned,
            "model_cohort": (
                cmeta["name"]
                if cmeta and cmeta.get("name")
                else _cohort_name_for_model(pulse_world_cfg, passigned)
            ),
        }
    comm_principal, comm_audit = _resolve_comm_principal(
        world, principal=principal, truth_audit=truth_audit
    )
    communications = _build_communications(
        store,
        pulse_agent_info,
        world_config=getattr(world, "config", None),
        principal=comm_principal,
        truth_audit=comm_audit,
        conv_limit=24,
        dm_limit=24,
        total_limit=44,
    )

    return {
        "tick": int(store.tick),
        "articles": articles,
        "trials": trials,
        "precedents": precedents,
        "legislators": legislators,
        "bills": bills,
        "promises": promises,
        "communications": communications,
    }
