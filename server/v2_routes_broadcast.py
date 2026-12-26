"""Core v2 mode, snapshot, events, communications, season broadcast, entity, and world-map routes."""
from __future__ import annotations

import asyncio
from contextlib import closing
from copy import deepcopy
from typing import Any, Literal

from fastapi import APIRouter, Header, HTTPException, Query
from fastapi.responses import HTMLResponse

from engine.store import open_read_only_connection
from server.projections import (
    SEARCH_KINDS,
    build_causal_projection,
    build_envelope,
    build_events,
    build_message,
    build_search,
    build_threads,
    build_unsealing_feed,
    build_world_flows,
    build_world_map_geography,
    build_world_map_organizations,
    construction_projects_as_of,
)
from server.projections.city_activity import CATEGORIES, build_city_activity
from server.projections.city_news import build_city_news
from server.projections.city_society import build_city_households, build_city_institutions
from server.projections.construction import (
    hidden_home_place_ids,
    housing_supply_as_of,
    redact_hidden_home_locations,
)
from server.projections.envelope import lineage
from server.projections.population import (
    local_ids,
    population_at,
    population_counts,
    resident_presence_at,
)
from server.v2_schemas import V2RouteContext, parse_spectator_unseal_lag_header


def install_v2_broadcast_routes(router: APIRouter, ctx: V2RouteContext) -> None:
    """Install core v2 snapshot, activity, communications, season, entity, and world-map routes."""
    app = ctx.app
    world = ctx.world
    store = ctx.store
    controller = ctx.controller
    projection_cache = ctx.projection_cache

    def _spectator_principal(as_of_tick: int, lag_header: str | None):
        lag = parse_spectator_unseal_lag_header(
            lag_header,
            trusted_gateway=bool(getattr(controller, "allow_spectator_unseal_header", False)),
        )
        return ctx.projection_principal(as_of_tick=as_of_tick, unseal_lag_override=lag)

    @router.get("/mode")
    def local_mode():
        hosted = bool(controller.hosted_safe)
        citizenship = getattr(app.state, "citizenship_service", None)
        navigation = None
        if not hosted and citizenship is not None and citizenship.enabled:
            from server.citizenship_api import navigation_document

            navigation = navigation_document(citizenship)
        return {
            "mode": "hosted" if hosted else "local",
            "hosted": hosted,
            "api_base": "/api/v2",
            "navigation": navigation,
            "semantics_version": int(
                getattr(
                    getattr(controller.world, "economy", None),
                    "engine_semantics_version",
                    0,
                )
                or 0
            ),
        }

    @router.get("/snapshot")
    def world_snapshot(
        tick: str = Query("live"),
        fork_id: str | None = None,
        domains: str = Query("summary,alerts,communications,events"),
        agent_id: int | None = Query(default=None, gt=0),
    ):
        as_of_tick = ctx.projection_tick(tick, fork_id)
        principal, _ = ctx.projection_principal(agent_id=agent_id, as_of_tick=as_of_tick)
        selected = tuple(sorted({item.strip() for item in domains.split(",") if item.strip()}))
        data = projection_cache.snapshot(
            store, principal, as_of_tick=as_of_tick, domains=selected
        )
        return build_envelope(
            store, principal, "world.snapshot", data, as_of_tick=as_of_tick
        )

    @router.get("/events")
    def event_projection(
        tick: str = Query("live"),
        fork_id: str | None = None,
        after: int = Query(0, ge=0),
        limit: int = Query(100, ge=1, le=500),
        filters: str = Query(""),
        agent_id: int | None = Query(default=None, gt=0),
    ):
        as_of_tick = ctx.projection_tick(tick, fork_id)
        principal, _ = ctx.projection_principal(agent_id=agent_id)
        kinds = tuple(sorted({item.strip() for item in filters.split(",") if item.strip()}))
        if len(kinds) > 50:
            raise HTTPException(
                status_code=422, detail="at most 50 event kind filters are accepted"
            )
        data = build_events(
            store, as_of_tick=as_of_tick, after_id=after, limit=limit, kinds=kinds
        )
        return build_envelope(store, principal, "events.page", data, as_of_tick=as_of_tick)

    @router.get("/city/activity")
    def city_activity(
        tick: str = Query("live"),
        fork_id: str | None = None,
        offset: int = Query(0, ge=0),
        limit: int = Query(40, ge=1, le=200),
        actor_id: int | None = Query(default=None, gt=0),
        category: str = Query("all"),
        through_id: int | None = Query(default=None, ge=0),
    ):
        as_of_tick = ctx.projection_tick(tick, fork_id)
        if category not in CATEGORIES:
            raise HTTPException(status_code=422, detail="unsupported activity category")
        data = build_city_activity(
            store,
            as_of_tick=as_of_tick,
            offset=offset,
            limit=limit,
            actor_id=actor_id,
            category=category,
            through_id=through_id,
        )
        principal, _ = ctx.projection_principal()
        return build_envelope(
            store, principal, "city.activity", data, as_of_tick=as_of_tick
        )

    @router.get("/city/news")
    def city_news(
        tick: str = Query("live"),
        fork_id: str | None = None,
        limit: int = Query(30, ge=1, le=100),
        before_id: int | None = Query(None, ge=1),
    ):
        as_of_tick = ctx.projection_tick(tick, fork_id)
        principal, _ = ctx.projection_principal()
        data = build_city_news(
            store, as_of_tick=as_of_tick, limit=limit, before_id=before_id
        )
        return build_envelope(store, principal, "city.news", data, as_of_tick=as_of_tick)

    @router.get("/search")
    def search_projection(
        q: str = Query(),
        tick: str = Query("live"),
        fork_id: str | None = None,
        kinds: str = Query(",".join(SEARCH_KINDS)),
        limit: int = Query(8, ge=1, le=20),
    ):
        query = q.strip()
        if not 2 <= len(query) <= 100:
            raise HTTPException(
                status_code=422, detail="search query must contain 2-100 characters"
            )
        requested = tuple(item.strip() for item in kinds.split(",") if item.strip())
        requested = requested or SEARCH_KINDS
        unknown = sorted(set(requested) - set(SEARCH_KINDS))
        if unknown:
            raise HTTPException(status_code=422, detail="unsupported search kind")
        selected = tuple(kind for kind in SEARCH_KINDS if kind in set(requested))
        as_of_tick = ctx.projection_tick(tick, fork_id)
        principal, _ = ctx.projection_principal(as_of_tick=as_of_tick)
        data = build_search(
            store,
            principal,
            query=query,
            as_of_tick=as_of_tick,
            kinds=selected,
            limit=limit,
        )
        return build_envelope(
            store, principal, "search.results", data, as_of_tick=as_of_tick
        )

    @router.get("/communications/summary")
    def communication_summary(
        tick: str = Query("live"),
        fork_id: str | None = None,
        x_ae_spectator_unseal_lag: str | None = Header(default=None),
    ):
        as_of_tick = ctx.projection_tick(tick, fork_id)
        principal, _ = _spectator_principal(as_of_tick, x_ae_spectator_unseal_lag)
        data = projection_cache.snapshot(
            store, principal, as_of_tick=as_of_tick, domains=("communications",)
        )["communications"]
        return build_envelope(
            store, principal, "communications.summary", data, as_of_tick=as_of_tick
        )

    @router.get("/communications/unsealing")
    def communication_unsealing(
        tick: str = Query("live"),
        fork_id: str | None = None,
        limit: int = Query(50, ge=1, le=100),
        before_id: int | None = Query(default=None, ge=1),
        truth: bool = False,
        agent_id: int | None = Query(default=None, gt=0),
        disclosure_case_id: int | None = Query(default=None, gt=0),
        x_ae_spectator_unseal_lag: str | None = Header(default=None),
    ):
        if truth or agent_id is not None or disclosure_case_id is not None:
            raise HTTPException(
                status_code=403,
                detail="unsealing feed only serves lag-authorized public disclosures",
            )
        as_of_tick = ctx.projection_tick(tick, fork_id)
        principal, _ = _spectator_principal(as_of_tick, x_ae_spectator_unseal_lag)
        run_lineage = lineage(store)
        cache_key = (
            run_lineage["run_id"],
            run_lineage["fork_id"],
            int(as_of_tick),
            int(limit),
            before_id,
            principal.unseal_lag_ticks,
            int(store.conn.total_changes),
        )
        with ctx.unsealing_cache_lock:
            cached = ctx.unsealing_cache.get(cache_key)
            if cached is not None:
                ctx.unsealing_cache.move_to_end(cache_key)
                return deepcopy(cached)
        data = build_unsealing_feed(
            store, principal, as_of_tick=as_of_tick, limit=limit, before_id=before_id
        )
        envelope = build_envelope(
            store, principal, "communications.unsealing", data, as_of_tick=as_of_tick
        )
        if int(store.conn.total_changes) == cache_key[-1]:
            with ctx.unsealing_cache_lock:
                ctx.unsealing_cache[cache_key] = deepcopy(envelope)
                ctx.unsealing_cache.move_to_end(cache_key)
                while len(ctx.unsealing_cache) > 32:
                    ctx.unsealing_cache.popitem(last=False)
        return envelope

    @router.get("/season/broadcast")
    async def season_broadcast(
        tick: str = Query("live"),
        fork_id: str | None = None,
        story_limit: int = Query(12, ge=1, le=50),
        leaderboard_limit: int = Query(50, ge=1, le=100),
        include_canonical_hash: bool = Query(False),
        truth: bool = False,
        agent_id: int | None = Query(default=None, gt=0),
        disclosure_case_id: int | None = Query(default=None, gt=0),
        x_ae_spectator_unseal_lag: str | None = Header(default=None),
    ):
        if truth or agent_id is not None or disclosure_case_id is not None:
            raise HTTPException(
                status_code=403,
                detail="season broadcast only serves lag-authorized public observer data",
            )
        def _build_broadcast_envelope() -> dict[str, Any]:
            as_of_tick = ctx.projection_tick(tick, fork_id)
            principal, _ = _spectator_principal(as_of_tick, x_ae_spectator_unseal_lag)
            run_lineage = lineage(store)
            changes = int(store.conn.total_changes)
            cache_key = (
                "broadcast", run_lineage["run_id"], run_lineage["fork_id"],
                int(as_of_tick), int(story_limit), int(leaderboard_limit),
                bool(include_canonical_hash), principal.unseal_lag_ticks, changes,
            )
            with ctx.season_cache_lock:
                cached = ctx.season_cache.get(cache_key)
                if cached is not None:
                    ctx.season_cache.move_to_end(cache_key)
                    return deepcopy(cached)
            data = ctx.build_season_broadcast_fn(
                store,
                as_of_tick=as_of_tick,
                unseal_lag_ticks=principal.unseal_lag_ticks,
                story_limit=story_limit,
                leaderboard_limit=leaderboard_limit,
                include_canonical_hash=include_canonical_hash,
                include_citizen_standings=not bool(controller.hosted_safe),
            )
            envelope = build_envelope(
                store, principal, "season.broadcast", data, as_of_tick=as_of_tick
            )
            if int(store.conn.total_changes) == changes:
                with ctx.season_cache_lock:
                    ctx.season_cache[cache_key] = deepcopy(envelope)
                    ctx.season_cache.move_to_end(cache_key)
                    while len(ctx.season_cache) > 32:
                        ctx.season_cache.popitem(last=False)
            return envelope

        return await asyncio.to_thread(_build_broadcast_envelope)

    @router.get("/season/dossier")
    async def season_dossier(
        tick: str = Query("live"),
        fork_id: str | None = None,
        limit: int = Query(12, ge=1, le=50),
        format: Literal["json", "html"] = Query("json"),
        include_canonical_hash: bool = Query(False),
        truth: bool = False,
        agent_id: int | None = Query(default=None, gt=0),
        disclosure_case_id: int | None = Query(default=None, gt=0),
        x_ae_spectator_unseal_lag: str | None = Header(default=None),
    ):
        if truth or agent_id is not None or disclosure_case_id is not None:
            raise HTTPException(
                status_code=403,
                detail="daily unsealing dossier only serves lag-authorized public disclosures",
            )
        def _build_dossier():
            as_of_tick = ctx.projection_tick(tick, fork_id)
            principal, _ = _spectator_principal(as_of_tick, x_ae_spectator_unseal_lag)
            run_lineage = lineage(store)
            changes = int(store.conn.total_changes)
            cache_key = (
                "dossier", run_lineage["run_id"], run_lineage["fork_id"],
                int(as_of_tick), int(limit), str(format),
                bool(include_canonical_hash), principal.unseal_lag_ticks, changes,
            )
            with ctx.season_cache_lock:
                cached = ctx.season_cache.get(cache_key)
                if cached is not None:
                    ctx.season_cache.move_to_end(cache_key)
                    return str(cached) if format == "html" else deepcopy(cached)
            data = ctx.build_daily_dossier_fn(
                store,
                as_of_tick=as_of_tick,
                unseal_lag_ticks=principal.unseal_lag_ticks,
                limit=limit,
                include_canonical_hash=include_canonical_hash,
            )
            result = (
                ctx.render_dossier_html_fn(data)
                if format == "html"
                else build_envelope(
                    store, principal, "season.dossier", data, as_of_tick=as_of_tick
                )
            )
            if int(store.conn.total_changes) == changes:
                with ctx.season_cache_lock:
                    ctx.season_cache[cache_key] = (
                        result if format == "html" else deepcopy(result)
                    )
                    ctx.season_cache.move_to_end(cache_key)
                    while len(ctx.season_cache) > 32:
                        ctx.season_cache.popitem(last=False)
            return result

        result = await asyncio.to_thread(_build_dossier)
        return HTMLResponse(content=str(result)) if format == "html" else result

    @router.get("/communications/threads")
    def communication_threads(
        tick: str = Query("live"),
        fork_id: str | None = None,
        agent_id: int | None = Query(default=None, gt=0),
        disclosure_case_id: int | None = Query(default=None, gt=0),
        truth: bool = False,
        after: int = Query(0, ge=0),
        limit: int = Query(50, ge=1, le=200),
        x_operator_id: str = Header("local-operator"),
    ):
        as_of_tick = ctx.projection_tick(tick, fork_id)
        principal, audit = ctx.projection_principal(
            agent_id=agent_id,
            disclosure_case_id=disclosure_case_id,
            truth=truth,
            owner_id=x_operator_id,
            as_of_tick=as_of_tick,
        )
        data = build_threads(
            store,
            principal,
            as_of_tick=as_of_tick,
            after_thread_id=after,
            limit=limit,
            truth_audit=audit,
        )
        return build_envelope(
            store, principal, "communications.threads", data, as_of_tick=as_of_tick
        )

    @router.get("/communications/messages/{message_id}")
    def communication_message(
        message_id: int,
        tick: str = Query("live"),
        fork_id: str | None = None,
        agent_id: int | None = Query(default=None, gt=0),
        disclosure_case_id: int | None = Query(default=None, gt=0),
        truth: bool = False,
        x_operator_id: str = Header("local-operator"),
    ):
        as_of_tick = ctx.projection_tick(tick, fork_id)
        principal, audit = ctx.projection_principal(
            agent_id=agent_id,
            disclosure_case_id=disclosure_case_id,
            truth=truth,
            owner_id=x_operator_id,
            as_of_tick=as_of_tick,
        )
        data = build_message(
            store,
            principal,
            int(message_id),
            as_of_tick=as_of_tick,
            include_body=True,
            truth_audit=audit,
        )
        if data is None:
            raise HTTPException(status_code=404, detail="message not found")
        return build_envelope(
            store, principal, "communications.message", data, as_of_tick=as_of_tick
        )

    @router.get("/causal/{kind}/{object_id}")
    def causal_projection_v1(
        kind: str,
        object_id: int,
        tick: str = Query("live"),
        fork_id: str | None = None,
        depth: int = Query(3, ge=0, le=6),
        relations: str = Query(""),
        authority: str = Query(""),
        agent_id: int | None = Query(default=None, gt=0),
        truth: bool = False,
        x_operator_id: str = Header("local-operator"),
    ):
        as_of_tick = ctx.projection_tick(tick, fork_id)
        principal, audit = ctx.projection_principal(
            agent_id=agent_id,
            truth=truth,
            owner_id=x_operator_id,
            as_of_tick=as_of_tick,
        )
        try:
            data = build_causal_projection(
                store,
                principal,
                kind,
                object_id,
                as_of_tick=as_of_tick,
                depth=depth,
                relations=tuple(sorted({item for item in relations.split(",") if item})),
                authorities=tuple(
                    sorted({item for item in authority.split(",") if item})
                ),
                truth_audit=audit,
            )
        except ValueError as exc:
            raise HTTPException(status_code=404, detail="causal reference not found") from exc
        if data["root"] is None:
            raise HTTPException(status_code=404, detail="causal reference not found")
        return build_envelope(
            store, principal, "causal.neighborhood", data, as_of_tick=as_of_tick
        )

    @router.get("/backfill")
    def projection_backfill(
        after: int = Query(0, ge=0),
        limit: int = Query(100, ge=1, le=500),
        fork_id: str | None = None,
        agent_id: int | None = Query(default=None, gt=0),
    ):
        as_of_tick = ctx.projection_tick("live", fork_id)
        principal, _ = ctx.projection_principal(agent_id=agent_id)
        data = ctx.build_backfill_fn(
            store, after_cursor=after, limit=limit, as_of_tick=as_of_tick
        )
        return build_envelope(
            store, principal, "projection.backfill", data, as_of_tick=as_of_tick
        )

    @router.get("/entities/{kind}/{object_id}")
    def entity_projection(
        kind: str,
        object_id: int,
        tick: str = Query("live"),
        fork_id: str | None = None,
    ):
        as_of_tick = ctx.projection_tick(tick, fork_id)
        principal, _ = ctx.projection_principal()
        if kind == "place":
            data = world.economy.city.place_detail(object_id, as_of_tick)
            if data is None:
                raise HTTPException(status_code=404, detail="entity not found")
            return build_envelope(
                store,
                principal,
                "entity.detail",
                {"kind": kind, **data},
                as_of_tick=as_of_tick,
            )
        if kind == "agency":
            data = world.economy.city.agency_detail(object_id, as_of_tick)
            if data is None:
                raise HTTPException(status_code=404, detail="entity not found")
            return build_envelope(
                store,
                principal,
                "entity.detail",
                {"kind": kind, **data},
                as_of_tick=as_of_tick,
            )
        table_and_fields = {
            "agent": ("agents", "id,name,role,occupation,population_tier,region_id,alive"),
            "firm": ("firms", "id,name,sector,status,region_id,inventory"),
            "bank": ("banks", "id,name,status,reserve_requirement_bps"),
        }
        definition = table_and_fields.get(kind)
        if definition is None:
            raise HTTPException(status_code=404, detail="entity not found")
        sql = f"SELECT {definition[1]} FROM {definition[0]} WHERE id=?"
        with store.transaction_lock():
            if tick == "live":
                as_of_tick = store.committed_tick
            if as_of_tick == store.committed_tick and store.conn.in_transaction:
                if store.path == ":memory:":
                    raise HTTPException(
                        status_code=409,
                        detail="entity detail available after the day commits",
                    )
                with closing(open_read_only_connection(store.path)) as reader:
                    reader.execute("BEGIN")
                    if (
                        reader.execute("SELECT active_tick FROM run_meta WHERE id=1").fetchone()[0]
                        is not None
                    ):
                        raise HTTPException(
                            status_code=409,
                            detail="entity detail available after the day commits",
                        )
                    row = reader.execute(sql, (int(object_id),)).fetchone()
            elif store.active_tick is not None:
                raise HTTPException(
                    status_code=409, detail="entity detail available after the day commits"
                )
            elif as_of_tick != store.tick:
                raise HTTPException(
                    status_code=409,
                    detail=(
                        f"historical entity detail for '{kind}' at tick {as_of_tick} is "
                        f"unavailable from mutable live tables (current tick is {store.tick})"
                    ),
                )
            else:
                row = store.query_one(sql, (int(object_id),))
        if row is None:
            raise HTTPException(status_code=404, detail="entity not found")
        return build_envelope(
            store,
            principal,
            "entity.detail",
            {"kind": kind, **dict(row)},
            as_of_tick=as_of_tick,
        )

    @router.get("/world-map")
    def world_map_projection(
        tick: str = Query("live"),
        fork_id: str | None = None,
        layers: str = Query(
            "regions,agents,organizations,banks,places,presence,construction_projects"
        ),
        population: Literal["core", "all", "clusters"] = Query("core"),
    ):
        as_of_tick = ctx.projection_tick(tick, fork_id)
        principal, _ = ctx.projection_principal()
        selected = {item.strip() for item in layers.split(",") if item.strip()}
        data: dict[str, Any] = {}
        visible_construction = construction_projects_as_of(store, as_of_tick=as_of_tick)
        hidden_homes = hidden_home_place_ids(store, as_of_tick, visible_construction)
        geography = (
            build_world_map_geography(store, as_of_tick=as_of_tick)
            if selected.intersection({"regions", "agents"})
            else None
        )
        cohort = (
            geography.get("population")
            if geography is not None
            else population_at(store, as_of_tick)
        )
        residents = local_ids(cohort) if cohort is not None else None
        if "regions" in selected:
            data["regions"] = geography["regions"]
        if "agents" in selected:
            population_row = store.query_one(
                "SELECT COUNT(*) AS total,"
                "SUM(CASE WHEN population_tier='core' OR COALESCE(pinned_core,0)=1 "
                "THEN 1 ELSE 0 END) AS core "
                "FROM agents WHERE arrived_tick<=? "
                "AND (died_tick IS NULL OR died_tick>?)",
                (as_of_tick, as_of_tick),
            )
            total_population = int(population_row["total"] or 0)
            core_population = int(population_row["core"] or 0)
            if residents is not None:
                total_population = len(residents)
                core_population = sum(
                    row["id"] in residents
                    for row in store.query(
                        "SELECT id FROM agents WHERE population_tier='core' OR COALESCE(pinned_core,0)=1"
                    )
                )
            live_active_ids = (
                sorted({int(item["agent_id"]) for item in world.gateway.active_agent_status()})
                if tick == "live"
                else []
            )
            if residents is not None:
                live_active_ids = [aid for aid in live_active_ids if aid in residents]
            agent_scope_params: tuple[int, ...] = ()
            agent_scope = ""
            if population in {"core", "clusters"}:
                active_clause = ""
                if live_active_ids:
                    placeholders = ",".join("?" for _ in live_active_ids)
                    active_clause = f" OR a.id IN ({placeholders})"
                    agent_scope_params = tuple(live_active_ids)
                agent_scope = (
                    "AND (a.population_tier='core' OR COALESCE(a.pinned_core,0)=1"
                    f"{active_clause}) "
                )
            data["agents"] = [
                dict(row)
                for row in store.query(
                    "SELECT a.id,a.name,a.role,a.occupation,a.region_id,"
                    "a.population_tier,ep.slot,"
                    "CASE WHEN (COALESCE(a.population_tier,'periphery')<>'core' "
                    "AND COALESCE(a.pinned_core,0)<>1) "
                    "OR p.kind='licensing_office' THEN NULL ELSE ep.place_id END "
                    "AS place_id,"
                    "CASE WHEN (COALESCE(a.population_tier,'periphery')<>'core' "
                    "AND COALESCE(a.pinned_core,0)<>1) "
                    "OR p.kind='licensing_office' THEN NULL ELSE p.name END "
                    "AS place_name,"
                    "CASE WHEN (COALESCE(a.population_tier,'periphery')<>'core' "
                    "AND COALESCE(a.pinned_core,0)<>1) "
                    "THEN NULL WHEN p.kind='licensing_office' THEN r.x "
                    "ELSE COALESCE(p.x,r.x) END AS x,"
                    "CASE WHEN (COALESCE(a.population_tier,'periphery')<>'core' "
                    "AND COALESCE(a.pinned_core,0)<>1) "
                    "THEN NULL WHEN p.kind='licensing_office' THEN r.y "
                    "ELSE COALESCE(p.y,r.y) END AS y "
                    "FROM agents a LEFT JOIN regions r ON r.id=a.region_id "
                    "LEFT JOIN effective_presence ep ON ep.agent_id=a.id "
                    "AND ep.tick=? AND ep.slot='business' "
                    "LEFT JOIN places p ON p.id=ep.place_id "
                    "WHERE a.arrived_tick<=? "
                    "AND (a.died_tick IS NULL OR a.died_tick>?) "
                    f"{agent_scope}ORDER BY a.id",
                    (as_of_tick, as_of_tick, as_of_tick, *agent_scope_params),
                )
            ]
            if residents is not None:
                data["agents"] = [
                    {**agent, "modeled_residence": cohort[agent["id"]]}
                    for agent in data["agents"]
                    if agent["id"] in residents
                ]
            region_by_id = {row["id"]: row for row in geography["regions"]}
            for agent in data["agents"]:
                agent["region_id"] = geography["agent_regions"].get(int(agent["id"]))
                if agent["place_id"] is None and agent["x"] is not None:
                    region = region_by_id.get(agent["region_id"], {})
                    agent["x"], agent["y"] = region.get("x"), region.get("y")
            redact_hidden_home_locations(store, data["agents"], hidden_homes)
            clusters = []
            if population == "clusters":
                cluster_exclusion = ""
                cluster_params: tuple[int, ...] = ()
                if live_active_ids:
                    placeholders = ",".join("?" for _ in live_active_ids)
                    cluster_exclusion = f"AND a.id NOT IN ({placeholders}) "
                    cluster_params = tuple(live_active_ids)
                regional_clusters: dict[int | None, int] = {}
                for row in store.query(
                    "SELECT a.id FROM agents a "
                    "WHERE a.arrived_tick<=? "
                    "AND (a.died_tick IS NULL OR a.died_tick>?) "
                    "AND NOT (COALESCE(a.population_tier,'periphery')='core' "
                    "OR COALESCE(a.pinned_core,0)=1) "
                    f"{cluster_exclusion}ORDER BY a.id",
                    (as_of_tick, as_of_tick, *cluster_params),
                ):
                    if residents is not None and row["id"] not in residents:
                        continue
                    region_id = geography["agent_regions"].get(int(row["id"]))
                    regional_clusters[region_id] = regional_clusters.get(region_id, 0) + 1
                for region_id in sorted(
                    regional_clusters, key=lambda value: -1 if value is None else value
                ):
                    region = region_by_id.get(region_id, {})
                    clusters.append({
                        "id": f"region-{region_id if region_id is not None else 'unassigned'}-periphery",
                        "region_id": int(region_id) if region_id is not None else None,
                        "label": str(region.get("name") or "Unassigned residents"),
                        "count": regional_clusters[region_id],
                        "x": region.get("x"),
                        "y": region.get("y"),
                    })
                data["population_clusters"] = clusters
            data["population_mode"] = population
            data["population_summary"] = {
                **population_counts(cohort),
                "total": total_population,
                "core": core_population,
                "periphery": max(0, total_population - core_population),
                "rendered_agents": len(data["agents"]),
                "clustered_agents": sum(item["count"] for item in clusters),
            }
        if "organizations" in selected:
            data["organizations"] = build_world_map_organizations(
                store, as_of_tick=as_of_tick
            )
        if "households" in selected:
            data["households"] = build_city_households(store, as_of_tick=as_of_tick)
        if "institutions" in selected:
            data["institutions"] = build_city_institutions(store, as_of_tick=as_of_tick)
        if "banks" in selected:
            data["banks"] = [
                dict(row)
                for row in store.query(
                    "SELECT id,name,region_id,CASE WHEN failed_tick IS NOT NULL "
                    "AND failed_tick<=? THEN 'failed' ELSE 'open' END AS status "
                    "FROM banks ORDER BY id",
                    (as_of_tick,),
                )
            ]
        if "places" in selected:
            data["places"] = [
                place
                for place in world.economy.city.map_places(as_of_tick)
                if place["id"] not in hidden_homes
            ]
        if "construction_projects" in selected:
            data["construction_projects"] = visible_construction
            housing_supply = housing_supply_as_of(store, as_of_tick)
            if housing_supply is not None:
                data["housing_supply"] = housing_supply
        if "presence" in selected:
            core_agent_ids = {
                int(row["id"])
                for row in store.query(
                    "SELECT id FROM agents WHERE arrived_tick<=? "
                    "AND (died_tick IS NULL OR died_tick>?) "
                    "AND (population_tier='core' OR COALESCE(pinned_core,0)=1)",
                    (as_of_tick, as_of_tick),
                )
            }
            presence_rows = (
                resident_presence_at(store, as_of_tick, cohort)
                if cohort is not None
                else world.economy.city.map_presence(as_of_tick, public=True)
            )
            data["presence"] = [
                item
                for item in presence_rows
                if item.get("place_id") not in hidden_homes
                and (
                    item.get("agent_id") is None
                    or int(item["agent_id"]) in core_agent_ids
                )
            ]
        if "flows" in selected:
            data["flows"] = build_world_flows(store, as_of_tick=as_of_tick)
        return build_envelope(
            store, principal, "world.map", data, as_of_tick=as_of_tick
        )
