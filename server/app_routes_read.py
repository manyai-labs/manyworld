"""Read-only observatory, Oracle, institution, replay, and shock-listing routes."""
from __future__ import annotations

import asyncio
from typing import Any, Literal, Optional

from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import JSONResponse

from engine.store import load_json
from server.app_helpers import (
    AskBody,
    build_agent_execution_maps,
    query_agent_output_counts,
    query_agent_output_page,
    query_external_activity,
)
from server.projections.metric_series import metric_series_for_display
from server.projections.population import population_at, resident_regions_at
from world.shocks import SHOCK_KINDS, TRIGGER_TYPES


def install_read_routes(
    app: FastAPI, world: Any, controller: Any, *, hosted_safe: bool
) -> None:
    """Install observatory read/query, Oracle, institution, and replay routes."""
    store = world.store
    hub = controller.hub

    @app.get("/api/commons")
    def commons_public_projection(
        kind: str = Query(default="chronological"),
        limit: int = Query(default=50, ge=1, le=100),
    ):
        from world.commons import CommonsError

        try:
            return world.commons.public_overview(kind=kind, limit=limit)
        except CommonsError as exc:
            raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc

    @app.get("/api/metrics")
    def metrics(
        names: str = Query(
            default="gdp_proxy,gdp_proxy_30d,labor_income,cpi,inflation_30d,cpi_yoy,unemployment,index,policy_rate,money_supply,gini,sentiment",
            max_length=1000,
        )
    ):
        requested = [name.strip() for name in names.split(",")[:50] if name.strip()]
        with store.transaction_lock():
            return metric_series_for_display(store.conn, requested)

    @app.get("/api/agents")
    def agents(
        limit: Optional[int] = Query(default=None, ge=1, le=200),
        after_id: Optional[int] = Query(default=None, ge=0),
        q: str = Query(default="", max_length=120),
        population_tier: Optional[Literal["core", "periphery"]] = None,
    ):
        columns = (
            "a.id, a.name, a.kind, a.role, a.occupation, a.age, a.health, "
            "a.alive, a.retired, a.employer_id, a.model_tier, a.population_tier, "
            "a.region_id, r.region_key"
        )
        base = " FROM agents a LEFT JOIN regions r ON r.id=a.region_id"
        filters: list[str] = []
        filter_params: list[object] = []
        needle = q.strip()
        if population_tier:
            filters.append("a.population_tier=?")
            filter_params.append(population_tier)
        if needle:
            escaped = (
                needle.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
            )
            pattern = f"%{escaped}%"
            searchable = (
                "a.name",
                "a.occupation",
                "a.role",
                "a.kind",
                "a.health",
                "a.population_tier",
                "r.region_key",
            )
            filters.append(
                "("
                + " OR ".join(
                    f"COALESCE({field}, '') LIKE ? ESCAPE '\\'" for field in searchable
                )
                + ")"
            )
            filter_params.extend([pattern] * len(searchable))
        filter_sql = " WHERE " + " AND ".join(filters) if filters else ""

        execution, _connection_ids = build_agent_execution_maps(world, store)
        cohort = population_at(store, int(store.tick))

        def project_people(rows):
            items = [{**dict(row), "execution": execution[int(row["id"])]} for row in rows]
            if cohort is not None:
                living = [row for row in items if row["id"] in cohort]
                regions = resident_regions_at(store, living, int(store.tick), cohort)
                keys = {
                    row["id"]: row["region_key"]
                    for row in store.query("SELECT id,region_key FROM regions")
                }
                for row in items:
                    residence = cohort.get(row["id"])
                    row.update(modeled_residence=residence, as_of_tick=int(store.tick))
                    row["region_id"] = regions.get(row["id"])
                    row["region_key"] = keys.get(row["region_id"])
                    if residence is not None and residence["state"] == "outside":
                        row["employer_id"] = None
            return items

        paged = bool(limit is not None or after_id is not None or needle or population_tier)
        if not paged:
            rows = store.query("SELECT " + columns + base + " ORDER BY a.id")
            return project_people(rows)

        page_limit = int(limit or 100)
        page_filters = list(filters)
        page_params = list(filter_params)
        if after_id is not None:
            page_filters.append("a.id>?")
            page_params.append(after_id)
        page_where = " WHERE " + " AND ".join(page_filters) if page_filters else ""
        rows = store.query(
            "SELECT " + columns + base + page_where + " ORDER BY a.id LIMIT ?",
            (*page_params, page_limit + 1),
        )
        items = project_people(rows[:page_limit])
        matched_total = int(
            store.scalar("SELECT COUNT(*)" + base + filter_sql, filter_params, default=0)
        )
        population_total = int(store.scalar("SELECT COUNT(*) FROM agents", default=0))
        return {
            "items": items,
            "total": matched_total,
            "population_total": population_total,
            "limit": page_limit,
            "next_after_id": items[-1]["id"] if len(rows) > page_limit else None,
        }

    @app.get("/api/agents/{agent_id}")
    def agent_detail(agent_id: int):
        a = store.query_one("SELECT * FROM agents WHERE id=?", (agent_id,))
        if not a:
            return JSONResponse({"error": "not found"}, status_code=404)
        execution, connection_ids = build_agent_execution_maps(world, store)
        accounts = [
            dict(r)
            for r in store.query(
                "SELECT id, kind, bank_id, balance_cents FROM accounts "
                "WHERE owner_type='agent' AND owner_id=?",
                (agent_id,),
            )
        ]
        loans = [
            dict(r)
            for r in store.query(
                "SELECT * FROM loans WHERE borrower_type='agent' AND borrower_id=?",
                (agent_id,),
            )
        ]
        beliefs = {
            r["key"]: r["value"]
            for r in store.query(
                "SELECT key, value FROM beliefs WHERE agent_id=?", (agent_id,)
            )
        }
        belief_history = [
            {
                "event_id": int(r["id"]),
                "tick": int(r["tick"]),
                "kind": r["kind"],
                **load_json(r["payload_json"], {}),
            }
            for r in store.query(
                "SELECT id, tick, kind, payload_json FROM events "
                "WHERE subject_type='agent' AND subject_id=? AND kind IN "
                "('belief_updated','belief_update_normalized','belief_update_rejected') "
                "ORDER BY id DESC LIMIT 100",
                (agent_id,),
            )
        ]
        from communications.policy import CommunicationPolicy, MessageField
        from server.projections.envelope import ordinary_principal_for_store

        effective_hosted_safe = bool(getattr(controller, "hosted_safe", hosted_safe))
        comm_policy = CommunicationPolicy(store)
        comm_principal = ordinary_principal_for_store(store, getattr(world, "config", None))
        current_tick = int(store.tick)
        raw_memories = store.query(
            "SELECT id, tick, kind, text, importance FROM memories WHERE agent_id=? "
            "ORDER BY id DESC LIMIT 60",
            (agent_id,),
        )
        memories = []
        for r in raw_memories:
            kind = str(r["kind"] or "")
            text = str(r["text"] or "")
            if kind == "communication":
                msg_id = store.scalar(
                    "SELECT message_id FROM comm_deliveries WHERE memory_id=?",
                    (int(r["id"]),),
                    default=None,
                )
                if msg_id is None or not comm_policy.can_read_field(
                    comm_principal, int(msg_id), MessageField.BODY, current_tick
                ).allowed:
                    continue
            if effective_hosted_safe and (
                text.startswith("I decided:") or kind in {"summary", "weekly_summary"}
            ):
                continue
            memories.append(
                {
                    "tick": int(r["tick"]),
                    "kind": kind,
                    "text": text,
                    "importance": float(r["importance"]),
                }
            )
            if len(memories) >= 30:
                break
        shares = [
            dict(r)
            for r in store.query(
                "SELECT firm_id, qty FROM shares WHERE holder_type='agent' AND holder_id=?",
                (agent_id,),
            )
        ]
        model_outputs = query_agent_output_page(
            world, store, agent_id, "model", 20, hosted_safe=hosted_safe
        )
        actions = query_agent_output_page(
            world, store, agent_id, "action", 20, hosted_safe=hosted_safe
        )
        persona = {
            k: load_json(a[k], None)
            for k in ("personality_json", "media_diet_json", "cadence_json")
        }
        calibration_event = store.query_one(
            "SELECT id,tick,payload_json FROM events "
            "WHERE kind='r21_household_sampled' AND subject_type='agent' "
            "AND subject_id=? ORDER BY id DESC LIMIT 1",
            (agent_id,),
        )
        calibration_profile = None
        if calibration_event:
            payload = load_json(calibration_event["payload_json"], {})
            if not isinstance(payload, dict):
                payload = {}
            calibration_profile = dict(payload)
            if (
                "non_liquid_net_worth_cents" not in calibration_profile
                and "net_worth_cents" in calibration_profile
                and "liquid_wealth_cents" in calibration_profile
            ):
                calibration_profile["non_liquid_net_worth_cents"] = int(
                    calibration_profile["net_worth_cents"]
                ) - int(calibration_profile["liquid_wealth_cents"])
            calibration_profile["event_id"] = int(calibration_event["id"])
            calibration_profile["tick"] = int(calibration_event["tick"])
        cognition = world.economy.cognition.agent_projection(agent_id)
        latest_route = store.query_one(
            "SELECT provider,model,purpose,tick FROM llm_calls WHERE agent_id=? "
            "ORDER BY id DESC LIMIT 1",
            (agent_id,),
        )
        cognition["latest_route"] = dict(latest_route) if latest_route else None
        return {
            "agent": dict(a),
            "persona": persona,
            "accounts": accounts,
            "loans": loans,
            "beliefs": beliefs,
            "belief_history": belief_history,
            "memories": memories,
            "shares": shares,
            "recent_decisions": model_outputs["items"],
            "recent_actions": actions["items"],
            "output_counts": query_agent_output_counts(store, agent_id),
            "output_cursors": {
                "model": model_outputs["next_before_id"],
                "action": actions["next_before_id"],
            },
            "calibration_profile": calibration_profile,
            "cognition": cognition,
            "execution": execution[agent_id],
            "external_activity": query_external_activity(store, connection_ids.get(agent_id)),
        }

    @app.get("/api/agents/{agent_id}/outputs")
    def agent_outputs(
        agent_id: int,
        kind: Literal["model", "action"] = "model",
        limit: int = Query(default=20, ge=1, le=100),
        before_id: Optional[int] = Query(default=None, ge=1),
    ):
        if not store.query_one("SELECT id FROM agents WHERE id=?", (agent_id,)):
            raise HTTPException(status_code=404, detail="agent not found")
        return query_agent_output_page(
            world, store, agent_id, kind, limit, before_id, hosted_safe=hosted_safe
        )

    @app.get("/api/banks")
    def banks():
        out = []
        for b in store.query("SELECT * FROM banks"):
            bid = int(b["id"])
            trust = store.scalar(
                "SELECT AVG(value) FROM beliefs WHERE key=?",
                (f"trust:bank:{bid}",),
                default=None,
            )
            out.append(
                {
                    "id": bid,
                    "name": b["name"],
                    "status": b["status"],
                    "deposits_cents": world.economy.bank.deposits(bid),
                    "reserves_cents": world.economy.bank.reserves(bid),
                    "reserve_ratio": world.economy.bank.reserve_ratio(bid),
                    "loans_outstanding_cents": world.economy.bank.outstanding_loans(bid),
                    "avg_trust": round(float(trust), 4) if trust is not None else None,
                }
            )
        return out

    @app.get("/api/firms")
    def firms():
        rows = store.query("SELECT * FROM firms ORDER BY id")
        out = []
        for f in rows:
            prod = load_json(f["product_json"], {}) or {}
            employees = int(
                store.scalar(
                    "SELECT COUNT(*) FROM employments WHERE firm_id=? AND status='active'",
                    (int(f["id"]),),
                    default=0,
                )
            )
            out.append(
                {
                    "id": int(f["id"]),
                    "name": f["name"],
                    "sector": f["sector"],
                    "status": f["status"],
                    "inventory": int(f["inventory"]),
                    "price_cents": prod.get("unit_price_cents"),
                    "product": prod.get("product"),
                    "employees": employees,
                    "last_stock_price": world.economy.exchange.last_price(int(f["id"])),
                    "cash_cents": world.economy.ledger.balance(int(f["account_id"]))
                    if f["account_id"]
                    else None,
                }
            )
        return out

    @app.get("/api/news")
    def news(limit: int = Query(default=30, ge=1, le=200)):
        rows = store.query("SELECT * FROM news_articles ORDER BY id DESC LIMIT ?", (limit,))
        meta = store.get_meta()
        enforcement_tick = (
            int(meta["active_tick"]) if meta["active_tick"] is not None else int(meta["tick"])
        )
        return [
            world.newsroom.public_article_projection(row, enforcement_tick=enforcement_tick)
            for row in rows
        ]

    @app.get("/api/conversations")
    def conversations(
        limit: int = Query(default=20, ge=1, le=200),
        q: Optional[str] = Query(default=None, max_length=200),
        agent_id: Optional[int] = Query(default=None, ge=1),
        tick_from: Optional[int] = Query(default=None, ge=0),
        tick_to: Optional[int] = Query(default=None, ge=0),
        before_id: Optional[int] = Query(default=None, ge=1),
    ):
        if tick_from is not None and tick_to is not None and tick_from > tick_to:
            raise HTTPException(status_code=422, detail="tick_from must be <= tick_to")

        clauses = []
        params: list[object] = []
        search = (q or "").strip()
        if search:
            escaped = (
                search.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
            )
            pattern = f"%{escaped}%"
            clauses.append(
                "(COALESCE(c.topic,'') COLLATE NOCASE LIKE ? ESCAPE '\\' OR EXISTS ("
                "SELECT 1 FROM messages sm LEFT JOIN agents sa ON sa.id=sm.agent_id "
                "WHERE sm.conv_id=c.id AND (sm.text COLLATE NOCASE LIKE ? ESCAPE '\\' "
                "OR COALESCE(sa.name,'') COLLATE NOCASE LIKE ? ESCAPE '\\')))"
            )
            params.extend((pattern, pattern, pattern))
        if agent_id is not None:
            clauses.append(
                "(EXISTS (SELECT 1 FROM json_each(c.participant_ids) "
                "WHERE CAST(json_each.value AS INTEGER)=?) OR EXISTS ("
                "SELECT 1 FROM messages am WHERE am.conv_id=c.id AND am.agent_id=?))"
            )
            params.extend((agent_id, agent_id))
        if tick_from is not None:
            clauses.append("c.tick>=?")
            params.append(tick_from)
        if tick_to is not None:
            clauses.append("c.tick<=?")
            params.append(tick_to)
        if before_id is not None:
            clauses.append("c.id<?")
            params.append(before_id)

        where = " WHERE " + " AND ".join(clauses) if clauses else ""
        convs = store.query(
            f"SELECT c.* FROM conversations c{where} ORDER BY c.id DESC LIMIT ?",
            (*params, limit),
        )
        out = []
        for c in convs:
            msgs = store.query(
                "SELECT m.agent_id, a.name, m.text, m.seq FROM messages m "
                "LEFT JOIN agents a ON a.id=m.agent_id WHERE m.conv_id=? ORDER BY m.seq",
                (int(c["id"]),),
            )
            out.append(
                {
                    "id": int(c["id"]),
                    "tick": int(c["tick"]),
                    "participants": load_json(c["participant_ids"], []),
                    "topic": c["topic"],
                    "messages": [dict(m) for m in msgs],
                }
            )
        return out

    @app.get("/api/events")
    def events(
        limit: int = Query(default=80, ge=1, le=500),
        min_importance: float = Query(default=0.0, ge=0.0, le=1.0),
    ):
        from server.projections.decisions import (
            VISIBLE_FIRM_FINANCE_EVENT,
            is_private_bank_funding_event,
            is_private_firm_finance_event,
            observer_event_payload,
        )
        from server.projections.education import is_private_education_event

        with store.transaction_lock():
            rows = store.query(
                f"SELECT * FROM events WHERE importance>=? AND {VISIBLE_FIRM_FINANCE_EVENT} ORDER BY id DESC LIMIT ?",
                (min_importance, store.committed_tick, limit),
            )
        out = []
        for r in rows:
            raw_payload = load_json(r["payload_json"], {})
            payload = (
                observer_event_payload(
                    r["kind"], raw_payload if isinstance(raw_payload, dict) else {}
                )
                if hosted_safe
                or is_private_education_event(r["kind"], raw_payload)
                or is_private_bank_funding_event(r["kind"], raw_payload)
                or is_private_firm_finance_event(r["kind"], raw_payload)
                else raw_payload
            )
            out.append(
                {
                    "id": int(r["id"]),
                    "tick": int(r["tick"]),
                    "phase": r["phase"],
                    "kind": r["kind"],
                    "importance": r["importance"],
                    "payload": payload,
                }
            )
        return out

    @app.get("/api/trades")
    def trades(limit: int = Query(default=50, ge=1, le=500)):
        rows = store.query("SELECT * FROM trades ORDER BY id DESC LIMIT ?", (limit,))
        return [dict(r) for r in rows]

    @app.get("/api/cost")
    def cost():
        by_provider = [
            dict(r)
            for r in store.query(
                "SELECT provider, COUNT(*) AS calls, SUM(in_tokens) AS in_tokens, "
                "SUM(out_tokens) AS out_tokens, SUM(cost_usd) AS cost_usd "
                "FROM llm_calls GROUP BY provider ORDER BY cost_usd DESC"
            )
        ]
        by_model = [
            dict(r)
            for r in store.query(
                "SELECT model, COUNT(*) AS calls, SUM(in_tokens) AS in_tokens, "
                "SUM(out_tokens) AS out_tokens, SUM(cost_usd) AS cost_usd "
                "FROM llm_calls GROUP BY model"
            )
        ]
        by_purpose = [
            dict(r)
            for r in store.query(
                "SELECT purpose, COUNT(*) AS calls, SUM(cost_usd) AS cost_usd "
                "FROM llm_calls GROUP BY purpose"
            )
        ]
        by_agent = [
            dict(r)
            for r in store.query(
                "SELECT c.agent_id, COALESCE(a.name, 'Shared / system') AS agent_name, "
                "COALESCE(c.role, 'shared') AS role, COUNT(*) AS calls, "
                "SUM(c.in_tokens) AS in_tokens, SUM(c.out_tokens) AS out_tokens, "
                "SUM(c.cost_usd) AS cost_usd FROM llm_calls c "
                "LEFT JOIN agents a ON a.id=c.agent_id "
                "GROUP BY c.agent_id, a.name, c.role ORDER BY cost_usd DESC, calls DESC LIMIT 12"
            )
        ]
        return {
            "governor": world.gateway.governor.status(),
            "runtime": world.gateway.runtime_status(),
            "by_provider": by_provider,
            "by_model": by_model,
            "by_purpose": by_purpose,
            "by_agent": by_agent,
        }

    @app.get("/api/llm/runtime")
    def llm_runtime():
        from server.projections.envelope import lineage as runtime_lineage

        context = runtime_lineage(store)
        return JSONResponse(
            {
                **world.gateway.runtime_status(),
                "context": {
                    "run_id": context["run_id"],
                    "fork_id": context["fork_id"],
                    "tick": "live",
                },
            },
            headers={"Cache-Control": "private, no-store"},
        )

    @app.post("/api/oracle/ask")
    async def oracle_ask(body: AskBody):
        answer = await world.oracle.ask(body.question)
        await hub.broadcast({"type": "oracle", "question": body.question, "answer": answer})
        return answer

    @app.get("/api/oracle/predictions")
    def oracle_predictions():
        rows = store.query("SELECT * FROM predictions ORDER BY id DESC")
        preds = []
        for r in rows:
            d = dict(r)
            d["resolution_rule"] = load_json(r["resolution_rule_json"], {})
            d["drivers"] = load_json(r["drivers_json"], [])
            d["evidence"] = load_json(r["evidence_json"], [])
            preds.append(d)
        return {"predictions": preds, "scorecard": world.oracle.scorecard()}

    @app.get("/api/oracle/calibration")
    async def oracle_calibration(scope: str = "run"):
        from oracle.calibration import aggregate_calibration, run_calibration

        if scope == "all":
            if hosted_safe:
                raise HTTPException(
                    status_code=403,
                    detail="pooled cross-run calibration is disabled in hosted run apps",
                )
            return await asyncio.to_thread(aggregate_calibration)

        def _locked_run_calibration():
            with store.transaction_lock():
                return run_calibration(store)

        return await asyncio.to_thread(_locked_run_calibration)

    @app.get("/api/institutions")
    def institutions():
        e = world.economy
        gov: dict[str, Any] = {"enabled": e.gov.enabled}
        if e.gov.enabled:
            last_election = store.query_one(
                "SELECT payload_json FROM events WHERE kind='election_held' ORDER BY id DESC"
            )
            gov.update(
                {
                    "tax_rate_bps": e.gov.tax_rate_bps(),
                    "unemployment_benefit_cents": e.gov.benefit_cents(),
                    "treasury_cents": e.gov.treasury_balance(),
                    "last_election": load_json(last_election["payload_json"], None)
                    if last_election
                    else None,
                }
            )
        vc_row = store.query_one("SELECT id FROM agents WHERE role='vc_partner' AND alive=1")
        vc: dict[str, Any] = {"exists": vc_row is not None}
        if vc_row:
            acct = e.ledger.agent_checking_id(int(vc_row["id"]))
            vc.update(
                {
                    "fund_cents": e.ledger.balance(acct) if acct else 0,
                    "portfolio": e.vc.portfolio(int(vc_row["id"])),
                }
            )
        hospital = store.query_one(
            "SELECT id, name, status FROM firms WHERE sector='health' ORDER BY id LIMIT 1"
        )
        insurer = store.query_one(
            "SELECT id, name, status FROM firms WHERE sector='insurance' ORDER BY id LIMIT 1"
        )
        health = {
            "hospital": dict(hospital) if hospital else None,
            "insurer": dict(insurer) if insurer else None,
            "insured_count": int(
                store.scalar(
                    "SELECT COUNT(*) FROM insurance_policies WHERE status='active'", default=0
                )
            ),
            "epidemic_multiplier": store.metric_latest("epidemic_multiplier", 1.0),
        }
        outlets = world.config.get("outlets", [])
        return {"government": gov, "vc": vc, "health": health, "outlets": outlets}

    if not hosted_safe:
        from server.replay import ReplayReader

        reader = ReplayReader()
        app.state.replay_reader = reader

        @app.get("/api/replay/runs")
        def replay_runs():
            return reader.list_runs()

        @app.get("/api/replay/{run_id}/summary")
        def replay_summary(run_id: str):
            s = reader.summary(run_id)
            return s if s else JSONResponse({"error": "run not found"}, status_code=404)

        @app.get("/api/replay/{run_id}/metrics")
        def replay_metrics(run_id: str, names: Optional[str] = None):
            m = reader.metrics(run_id, names)
            return m if m is not None else JSONResponse({"error": "run not found"}, status_code=404)

        @app.get("/api/replay/{run_id}/tick/{tick}")
        def replay_tick(run_id: str, tick: int):
            v = reader.tick_view(run_id, tick)
            return v if v else JSONResponse({"error": "run not found"}, status_code=404)

    @app.get("/api/shocks")
    def list_shocks():
        return {
            "library": {"kinds": SHOCK_KINDS, "trigger_types": TRIGGER_TYPES},
            "scheduled": [dict(r) for r in store.query("SELECT * FROM shocks ORDER BY id")],
        }
