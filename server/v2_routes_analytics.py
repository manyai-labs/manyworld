"""Domain analytics, legal/political/market projections, causal trace, and God-mode v2 routes."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException, Query

from engine.actions import ActionExecutor
from engine.store import load_json
from server.projections import build_envelope
from server.projections.construction import hidden_home_place_ids, redact_hidden_home_locations
from server.v2_schemas import ForkBody, GodActionBody, V2RouteContext, _page


def install_v2_analytics_routes(router: APIRouter, ctx: V2RouteContext) -> None:
    """Install map, network, legal, politics, constitutional, info, startups, markets, datasets, causal, and god routes."""
    world = ctx.world
    store = ctx.store
    controller = ctx.controller

    @router.get("/map")
    def economic_map():
        regions = world.economy.regions.region_state()
        hidden_homes = hidden_home_place_ids(store, store.tick)
        core_agents = [
            dict(row)
            for row in store.query(
                "SELECT a.id,a.name,a.role,a.occupation,a.population_tier,a.region_id,"
                "CASE WHEN p.kind='licensing_office' THEN NULL ELSE ep.place_id END "
                "AS place_id,"
                "CASE WHEN p.kind='licensing_office' THEN NULL ELSE p.name END "
                "AS place_name,"
                "CASE WHEN p.kind='licensing_office' THEN r.x "
                "ELSE COALESCE(p.x,r.x) END AS x,"
                "CASE WHEN p.kind='licensing_office' THEN r.y "
                "ELSE COALESCE(p.y,r.y) END AS y "
                "FROM agents a LEFT JOIN regions r ON r.id=a.region_id "
                "LEFT JOIN effective_presence ep ON ep.agent_id=a.id "
                "AND ep.tick=? AND ep.slot='business' "
                "LEFT JOIN places p ON p.id=ep.place_id "
                "WHERE a.alive=1 AND "
                "(a.population_tier='core' OR a.pinned_core=1) ORDER BY a.id",
                (store.tick,),
            )
        ]
        redact_hidden_home_locations(store, core_agents, hidden_homes)
        firms = [
            dict(row)
            for row in store.query(
                "SELECT f.id,f.name,f.sector,f.status,f.region_id,f.currency_code,"
                "p.id AS place_id,p.name AS place_name,"
                "COALESCE(p.x,r.x) AS x,COALESCE(p.y,r.y) AS y "
                "FROM firms f LEFT JOIN regions r ON r.id=f.region_id "
                "LEFT JOIN places p ON p.owner_type='firm' AND p.owner_id=f.id "
                "AND p.kind='workplace' AND p.active=1 "
                "WHERE f.status<>'bankrupt' ORDER BY f.id"
            )
        ]
        flows = []
        for row in store.query(
            "SELECT id,origin_region_id AS source_region_id,destination_region_id AS target_region_id,"
            "'trade' AS kind,quantity AS magnitude,status FROM trade_shipments ORDER BY id DESC LIMIT 100"
        ):
            flows.append(dict(row))
        for row in store.query(
            "SELECT id,origin_region_id AS source_region_id,destination_region_id AS target_region_id,"
            "'migration' AS kind,1 AS magnitude,status FROM migrations ORDER BY id DESC LIMIT 100"
        ):
            flows.append(dict(row))
        return {
            "enabled": bool(world.economy.regions.enabled),
            "regions": regions,
            "core_agents": core_agents,
            "firms": firms,
            "flows": flows,
            "places": [
                place
                for place in world.economy.city.map_places(store.tick)
                if place["id"] not in hidden_homes
            ],
            "presence": [
                item
                for item in world.economy.city.map_presence(store.tick, public=True)
                if item.get("place_id") not in hidden_homes
            ],
            "civic": world.economy.city.public_summary(store.tick),
        }

    @router.get("/network")
    def interaction_network(limit: int = Query(150, ge=1, le=500)):
        nodes = [
            dict(row)
            for row in store.query(
                "SELECT id,name,role,occupation,region_id,population_tier FROM agents "
                "WHERE alive=1 AND population_tier='core' ORDER BY id"
            )
        ]
        node_ids = {int(node["id"]) for node in nodes}
        edges = []
        for row in store.query(
            "SELECT agent_a,agent_b,weight FROM social_ties ORDER BY weight DESC LIMIT ?",
            (limit * 4,),
        ):
            if int(row["agent_a"]) in node_ids and int(row["agent_b"]) in node_ids:
                edges.append({
                    "source": int(row["agent_a"]),
                    "target": int(row["agent_b"]),
                    "kind": "social",
                    "weight": float(row["weight"]),
                })
                if len(edges) >= limit:
                    break
        return {"nodes": nodes, "edges": edges}

    @router.get("/legal")
    def legal_projection(
        after_id: int = Query(0, ge=0),
        limit: int = Query(50, ge=1, le=200),
    ):
        with store.transaction_lock():
            as_of_tick = int(store.committed_tick)
            matters = store.query(
                "SELECT m.*,c.ruleset_key FROM legal_matters m "
                "LEFT JOIN contracts c ON c.id=m.contract_id "
                "WHERE m.id>? ORDER BY m.id LIMIT ?",
                (after_id, limit),
            )
            page = _page(matters, limit)
            for item in page["items"]:
                item["requested_remedy"] = load_json(
                    item.pop("requested_remedy_json", None), {}
                )
                item["settlement"] = load_json(item.pop("settlement_json", None), None)
                item["metadata"] = load_json(item.pop("metadata_json", None), {})
                relief = ctx.monetary_relief_as_of_fn(store, item["id"], as_of_tick)
                if relief is not None:
                    item["monetary_relief"] = relief
                    if relief.get("visibility") == "withheld":
                        item["requested_remedy"] = None
                        item["settlement"] = None
                        item["metadata"] = {}
                        item["contract_id"] = None
                        item["ruleset_key"] = None
                        item["claim_type"] = None
                        item["claimant_id"] = None
                        item["respondent_id"] = None
                        item["counsel_agent_id"] = None
            page["contracts"] = [
                dict(row)
                for row in store.query(
                    "SELECT id,contract_type,title,status,ruleset_key,jurisdiction,offered_tick,executed_tick "
                    "FROM contracts ORDER BY id DESC LIMIT 100"
                )
            ]
            page["obligations"] = [
                dict(row)
                for row in store.query(
                    "SELECT * FROM obligations WHERE status NOT IN ('performed','expired') "
                    "ORDER BY due_tick,id LIMIT 100"
                )
            ]
        page["enabled"] = bool(world.economy.legal.enabled)
        return page

    @router.get("/politics")
    def political_projection(
        after_id: int = Query(0, ge=0),
        limit: int = Query(50, ge=1, le=200),
    ):
        from server.projections.workspaces import filter_public_bill_metadata

        state = world.economy.politics.state()
        current_tick = int(store.tick or 0)
        for bill in state.get("bills") or []:
            raw_meta = load_json(bill.get("metadata_json"), {})
            if isinstance(raw_meta, dict) and "lobbying_message_ids" in raw_meta:
                filtered = filter_public_bill_metadata(
                    store,
                    raw_meta,
                    config=getattr(world, "config", None),
                    as_of_tick=current_tick,
                )
                bill["metadata_json"] = json.dumps(filtered, sort_keys=True)
        activities = store.query(
            "SELECT * FROM lobbying_activities WHERE id>? ORDER BY id LIMIT ?",
            (after_id, limit),
        )
        state["lobbying"] = _page(activities, limit)
        state["active_rules"] = [
            dict(row)
            for row in store.query(
                "SELECT * FROM policy_rules WHERE effective_tick<=? AND status='active' "
                "ORDER BY rule_key,effective_tick DESC",
                (store.tick,),
            )
        ]
        state["enabled"] = bool(world.economy.politics.enabled)
        state["institutional_actions_enabled"] = bool(
            world.config.get("llm", {}).get("institutional_role_purposes", False)
        )
        return state

    @router.get("/constitutional/revisions")
    def constitutional_revisions_projection(
        tick: str = Query("live"),
        fork_id: str | None = None,
    ):
        from engine.packs.constitutional_rules import (
            GovernableParameterRegistry,
            build_rule_revision_markers,
        )
        from server.projections.workspaces import build_public_rule_revisions

        as_of_tick = ctx.projection_tick(tick, fork_id)
        principal, _ = ctx.projection_principal(as_of_tick=as_of_tick)
        revisions = build_public_rule_revisions(
            store,
            config=getattr(world, "config", None),
            as_of_tick=as_of_tick,
            principal=principal,
        )
        markers = build_rule_revision_markers(revisions)
        eco = getattr(world, "economy", None)
        sandbox = getattr(eco, "constitutional_sandbox", None) if eco is not None else None
        if sandbox is not None and hasattr(sandbox, "registry"):
            registry = sandbox.registry.describe()
        else:
            raw_sem = (getattr(world, "config", None) or {}).get("engine_semantics_version")
            sem_ver = int(raw_sem) if raw_sem is not None else None
            registry = GovernableParameterRegistry(
                engine_semantics_version=sem_ver
            ).describe()
        pol_cfg = (getattr(world, "config", None) or {}).get("political_model") or {}
        data = {
            "constitutional_sandbox_enabled": bool(
                pol_cfg.get("constitutional_sandbox", False) or bool(revisions)
            ),
            "revisions": revisions,
            "markers": markers,
            "registry": registry,
        }
        return build_envelope(
            store, principal, "constitutional.revisions", data, as_of_tick=as_of_tick
        )

    @router.get("/information")
    def information_projection(
        after_id: int = Query(0, ge=0),
        limit: int = Query(50, ge=1, le=200),
    ):
        items = store.query(
            "SELECT i.*,a.name AS author_name FROM information_items i "
            "LEFT JOIN agents a ON a.id=i.author_agent_id "
            "WHERE i.id>? ORDER BY i.id LIMIT ?",
            (after_id, limit),
        )
        page = _page(items, limit)
        page["claims"] = [
            {**dict(row), "value": load_json(row["value_json"], None)}
            for row in store.query("SELECT * FROM claims ORDER BY id DESC LIMIT 100")
        ]
        page["exposure_count"] = int(
            store.scalar("SELECT COUNT(*) FROM information_exposures", default=0)
        )
        return page

    @router.get("/startups")
    def startup_projection():
        return {
            "term_sheets": [
                dict(row)
                for row in store.query("SELECT * FROM term_sheets ORDER BY id DESC LIMIT 100")
            ],
            "funding_rounds": [
                dict(row)
                for row in store.query(
                    "SELECT * FROM funding_rounds ORDER BY id DESC LIMIT 100"
                )
            ],
            "ip_assets": [
                dict(row)
                for row in store.query("SELECT * FROM ip_assets ORDER BY id DESC LIMIT 100")
            ],
            "mergers": [
                dict(row)
                for row in store.query("SELECT * FROM mergers ORDER BY id DESC LIMIT 100")
            ],
            "disclosures": [
                dict(row)
                for row in store.query(
                    "SELECT * FROM firm_disclosures ORDER BY id DESC LIMIT 100"
                )
            ],
        }

    @router.get("/markets")
    def market_projection():
        return {
            "orders": [
                dict(row)
                for row in store.query("SELECT * FROM orders ORDER BY id DESC LIMIT 100")
            ],
            "trades": [
                dict(row)
                for row in store.query("SELECT * FROM trades ORDER BY id DESC LIMIT 100")
            ],
            "fx_orders": [
                dict(row)
                for row in store.query("SELECT * FROM fx_orders ORDER BY id DESC LIMIT 100")
            ],
            "fx_trades": [
                dict(row)
                for row in store.query("SELECT * FROM fx_trades ORDER BY id DESC LIMIT 100")
            ],
            "circuit_breakers": [
                dict(row)
                for row in store.query(
                    "SELECT * FROM events WHERE kind LIKE '%circuit%' ORDER BY id DESC LIMIT 50"
                )
            ],
        }

    @router.get("/datasets")
    def dataset_provenance():
        manifests = [
            dict(row)
            for row in store.query("SELECT * FROM dataset_manifests ORDER BY dataset_key")
        ]
        for item in manifests:
            item["metadata"] = load_json(item.pop("metadata_json", None), {})
        targets = []
        for row in store.query(
            "SELECT c.id,c.dataset_manifest_id,c.target_key,c.unit,"
            "c.dimensions_json,d.dataset_key,"
            "json_type(c.value_json) AS value_type,"
            "CASE WHEN json_type(c.value_json) IN "
            "('integer','real','text','true','false','null') "
            "THEN json_extract(c.value_json,'$') END AS scalar_value,"
            "json_extract(c.value_json,'$.record_count') AS record_count,"
            "json_extract(c.value_json,'$.class_count') AS class_count,"
            "json_extract(c.value_json,'$.total_firms') AS total_firms "
            "FROM calibration_targets c "
            "JOIN dataset_manifests d ON d.id=c.dataset_manifest_id "
            "ORDER BY d.dataset_key,c.target_key,c.id"
        ):
            item = dict(row)
            value_type = str(item.pop("value_type") or "unknown")
            scalar_value = item.pop("scalar_value")
            summary: dict[str, Any] = {"type": value_type}
            if value_type in {"integer", "real", "text", "true", "false", "null"}:
                summary["value"] = scalar_value
            for key in ("record_count", "class_count", "total_firms"):
                value = item.pop(key)
                if value is not None:
                    summary[key] = int(value)
            item["dimensions"] = load_json(item.pop("dimensions_json", None), {})
            item["value_summary"] = summary
            targets.append(item)
        calibration = store.query_one(
            "SELECT id,tick,payload_json FROM events "
            "WHERE kind='r21_calibration_applied' ORDER BY id DESC LIMIT 1"
        )
        return {
            "manifests": manifests,
            "targets": targets,
            "scenarios": [
                dict(row) for row in store.query("SELECT * FROM scenario_packs ORDER BY id")
            ],
            "r21_calibration": (
                {
                    "event_id": int(calibration["id"]),
                    "tick": int(calibration["tick"]),
                    **load_json(calibration["payload_json"], {}),
                }
                if calibration
                else None
            ),
        }

    @router.get("/causal/{event_id}")
    def causal_trace(event_id: int):
        from server.projections.decisions import (
            VISIBLE_FIRM_FINANCE_EVENT,
            is_private_bank_funding_event,
            is_private_firm_finance_event,
            observer_event_payload,
            redact_firm_finance_action_result,
        )
        from server.projections.education import (
            HOUSING_PRIVATE_ACTION_TYPES,
            PRIVATE_ACTION_TYPES,
            PRIVATE_EVENT_TYPES,
            is_private_education_event,
            is_private_housing_event,
            private_action_receipt,
        )

        with store.transaction_lock():
            committed = store.committed_tick
            source = store.query_one(
                f"SELECT * FROM events WHERE id=? AND {VISIBLE_FIRM_FINANCE_EVENT}",
                (event_id, committed),
            )
            if not source:
                raise HTTPException(status_code=404, detail="event not found")
            claims = [
                dict(row)
                for row in store.query(
                    "SELECT * FROM claims "
                    "WHERE CASE WHEN json_valid(source_event_ids_json) "
                    "  AND json_type(source_event_ids_json)='array' "
                    "  THEN EXISTS (SELECT 1 FROM json_each(source_event_ids_json) "
                    "               WHERE type='integer' AND value=?) "
                    "  ELSE 0 END "
                    "ORDER BY id",
                    (int(event_id),),
                )
            ]
            claim_ids = [int(row["id"]) for row in claims]
            exposures = []
            if claim_ids:
                marks = ",".join("?" for _ in claim_ids)
                exposures = [
                    dict(row)
                    for row in store.query(
                        f"SELECT e.* FROM information_exposures e JOIN information_items i ON i.id=e.item_id "
                        f"WHERE i.claim_id IN ({marks}) ORDER BY e.id",
                        tuple(claim_ids),
                    )
                ]
            proposals = []
            for row in store.query(
                "SELECT * FROM action_proposals "
                "WHERE CASE WHEN json_valid(evidence_event_ids_json) "
                "  AND json_type(evidence_event_ids_json)='array' "
                "  THEN EXISTS (SELECT 1 FROM json_each(evidence_event_ids_json) "
                "               WHERE type='integer' AND value=?) "
                "  ELSE 0 END "
                "ORDER BY id",
                (int(event_id),),
            ):
                item = dict(row)
                item.pop("payload_json", None)
                proposals.append(item)
            outcomes = [
                dict(row)
                for row in store.query(
                    "SELECT id,tick,phase,kind,subject_type,subject_id,importance,payload_json FROM events "
                    f"WHERE id>? AND tick<=? AND {VISIBLE_FIRM_FINANCE_EVENT} ORDER BY id LIMIT 100",
                    (event_id, int(source["tick"]) + 30, committed),
                )
            ]
        source_item = dict(source)
        source_payload = load_json(source["payload_json"], {})
        private_housing_source = is_private_housing_event(source["kind"], source_payload)
        private_bank_source = is_private_bank_funding_event(source["kind"], source_payload)
        if (
            source["kind"] == "typed_decision"
            or is_private_education_event(source["kind"], source_payload)
            or private_housing_source
            or private_bank_source
            or is_private_firm_finance_event(source["kind"], source_payload)
        ):
            source_payload = observer_event_payload(source["kind"], source_payload)
            source_item.pop("payload_json", None)
        if source["kind"] in PRIVATE_EVENT_TYPES or private_housing_source:
            source_item.update(subject_id=None, subject_type=None)
        if private_housing_source or private_bank_source:
            return {
                "source_event": {**source_item, "payload": source_payload},
                "claims": [],
                "exposures": [],
                "actions": [],
                "outcomes": [],
            }
        for outcome in outcomes:
            outcome_payload = load_json(outcome.pop("payload_json"), {})
            if outcome["kind"] in PRIVATE_EVENT_TYPES or is_private_housing_event(
                outcome["kind"], outcome_payload
            ):
                outcome.update(subject_id=None, subject_type=None)
        for proposal in proposals:
            if proposal["action_type"] in {"close_merger", "publish_disclosure"}:
                raw_result = load_json(proposal["result_json"], None)
                result = redact_firm_finance_action_result(
                    store, proposal["action_type"], raw_result
                )
                if result is not raw_result:
                    proposal["result_json"] = json.dumps(result)
            if proposal["action_type"] in PRIVATE_ACTION_TYPES:
                _, result = private_action_receipt(
                    proposal["action_type"], load_json(proposal["result_json"], None)
                )
                proposal.update(result_json=json.dumps(result), rationale_summary=None)
                if proposal["action_type"] in HOUSING_PRIVATE_ACTION_TYPES:
                    proposal.update(actor_id=None)
        return {
            "source_event": {**source_item, "payload": source_payload},
            "claims": claims,
            "exposures": exposures,
            "actions": proposals,
            "outcomes": outcomes,
        }

    @router.post("/god/action")
    async def god_action(body: GodActionBody):
        async with controller._control_lock:
            controller._require_mutable("God-mode action")
            if controller.is_running():
                raise HTTPException(
                    status_code=409, detail="pause the run before injecting an action"
                )
            if body.expected_tick != store.tick:
                raise HTTPException(status_code=409, detail=f"tick advanced to {store.tick}")
            action = dict(body.action)
            if body.rationale_summary:
                action["rationale_summary"] = body.rationale_summary[:500]
            executor = getattr(getattr(world, "runtime", None), "executor", None) or ActionExecutor(
                world.economy
            )
            try:
                with store.savepoint("god_mode_action"):
                    result = executor.execute_action(
                        store.tick, body.actor_id, action, phase="GOD_MODE"
                    )
                    ok, diag = world.economy.ledger.reconcile()
                    if not ok:
                        raise RuntimeError(
                            f"god-mode action failed reconciliation: {diag}"
                        )
            except RuntimeError as exc:
                raise HTTPException(status_code=500, detail=str(exc)) from None
            store.commit()
            controller.projection_cache.clear()
            return {"tick": store.tick, "result": result}

    @router.post("/god/fork")
    async def god_fork(body: ForkBody):
        controller._require_mutable("God-mode fork")
        if controller.is_running() or body.expected_tick != store.tick:
            raise HTTPException(
                status_code=409, detail="pause at the expected tick before forking"
            )
        checkpoint = await world.checkpoint_async(store.tick, reason="god_mode_fork")
        if not checkpoint:
            raise HTTPException(status_code=500, detail="checkpoint failed")
        from world.bootstrap import fork_run

        run_id = fork_run(str(checkpoint), data_dir=Path(store.path).parent)
        return {
            "parent_run_id": store.get_meta()["run_id"],
            "fork_tick": store.tick,
            "run_id": run_id,
            "checkpoint": checkpoint,
        }
