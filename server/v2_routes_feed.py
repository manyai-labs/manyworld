"""Public read-only City Feed and Agent Profile routes under `/api/v2/season/*`."""
from __future__ import annotations

import asyncio
from collections import OrderedDict
from copy import deepcopy
from threading import Lock
from typing import Any

from fastapi import APIRouter, Header, HTTPException, Path, Query

from server.projections import build_envelope
from server.projections.envelope import lineage
from server.projections.public_feed import (
    FEED_SORTS,
    FEED_TABS,
    build_public_agent_profile,
    build_public_season_feed,
)
from server.v2_schemas import V2RouteContext, parse_spectator_unseal_lag_header

_FEED_ERROR_RESPONSES: dict[int | str, dict[str, Any]] = {
    403: {"description": "Forbidden observer parameter (truth/agent_id/disclosure_case_id)"},
    422: {"description": "Invalid query or path parameter"},
}
_AGENT_ERROR_RESPONSES: dict[int | str, dict[str, Any]] = {
    **_FEED_ERROR_RESPONSES,
    404: {"description": "Citizen not found as of requested tick"},
}


def install_v2_feed_routes(router: APIRouter, ctx: V2RouteContext) -> None:
    """Install public read-only Moltbook/Clawstr-style city feed and agent profile routes."""
    store = ctx.store
    controller = ctx.controller
    feed_cache: OrderedDict[tuple[Any, ...], dict[str, Any]] = OrderedDict()
    feed_cache_lock = Lock()

    def _trusted_lag(raw: str | None) -> int | None:
        return parse_spectator_unseal_lag_header(
            raw,
            trusted_gateway=bool(getattr(controller, "allow_spectator_unseal_header", False)),
        )

    @router.get("/season/feed", responses=_FEED_ERROR_RESPONSES)
    async def season_public_feed(
        tick: str = Query("live"),
        fork_id: str | None = None,
        tab: str = Query("all"),
        sort: str = Query("new"),
        citizen_id: int | None = Query(default=None, gt=0),
        community: str | None = Query(default=None, max_length=80),
        q: str | None = Query(default=None, max_length=100),
        limit: int = Query(30, ge=1, le=100),
        offset: int = Query(0, ge=0, le=5_000),
        truth: bool = False,
        agent_id: int | None = Query(default=None, gt=0),
        disclosure_case_id: int | None = Query(default=None, gt=0),
        x_ae_spectator_unseal_lag: str | None = Header(default=None),
    ) -> dict[str, Any]:
        if truth or agent_id is not None or disclosure_case_id is not None:
            raise HTTPException(
                status_code=403,
                detail="public city feed only serves lag-authorized public disclosures",
            )
        if tab not in FEED_TABS:
            raise HTTPException(status_code=422, detail="unsupported feed tab")
        if sort not in FEED_SORTS:
            raise HTTPException(status_code=422, detail="unsupported feed sort")

        def _build() -> dict[str, Any]:
            as_of_tick = ctx.projection_tick(tick, fork_id)
            lag_override = _trusted_lag(x_ae_spectator_unseal_lag)
            principal, _ = ctx.projection_principal(
                as_of_tick=as_of_tick, unseal_lag_override=lag_override
            )
            run_lineage = lineage(store)
            changes = int(store.conn.total_changes)
            cache_key = (
                "feed",
                run_lineage["run_id"],
                run_lineage["fork_id"],
                int(as_of_tick),
                tab,
                sort,
                citizen_id,
                community,
                q,
                int(limit),
                int(offset),
                principal.unseal_lag_ticks,
                changes,
            )
            with feed_cache_lock:
                cached = feed_cache.get(cache_key)
                if cached is not None:
                    feed_cache.move_to_end(cache_key)
                    return deepcopy(cached)
            data = build_public_season_feed(
                store,
                principal,
                as_of_tick=as_of_tick,
                tab=tab,
                sort=sort,
                citizen_id=citizen_id,
                community=community,
                q=q,
                limit=limit,
                offset=offset,
            )
            envelope = build_envelope(
                store, principal, "season.feed", data, as_of_tick=as_of_tick
            )
            if int(store.conn.total_changes) == changes:
                with feed_cache_lock:
                    feed_cache[cache_key] = deepcopy(envelope)
                    feed_cache.move_to_end(cache_key)
                    while len(feed_cache) > 32:
                        feed_cache.popitem(last=False)
            return envelope

        return await asyncio.to_thread(_build)

    @router.get("/season/agents/{citizen_id}", responses=_AGENT_ERROR_RESPONSES)
    async def season_public_agent_profile(
        citizen_id: int = Path(..., gt=0),
        tick: str = Query("live"),
        fork_id: str | None = None,
        tab: str = Query("all"),
        limit: int = Query(30, ge=1, le=100),
        offset: int = Query(0, ge=0, le=5_000),
        truth: bool = False,
        agent_id: int | None = Query(default=None, gt=0),
        disclosure_case_id: int | None = Query(default=None, gt=0),
        x_ae_spectator_unseal_lag: str | None = Header(default=None),
    ) -> dict[str, Any]:
        if truth or agent_id is not None or disclosure_case_id is not None:
            raise HTTPException(
                status_code=403,
                detail="public agent profile only serves lag-authorized public disclosures",
            )
        if tab not in FEED_TABS:
            raise HTTPException(status_code=422, detail="unsupported feed tab")

        def _build() -> dict[str, Any] | None:
            as_of_tick = ctx.projection_tick(tick, fork_id)
            lag_override = _trusted_lag(x_ae_spectator_unseal_lag)
            principal, _ = ctx.projection_principal(
                as_of_tick=as_of_tick, unseal_lag_override=lag_override
            )
            run_lineage = lineage(store)
            changes = int(store.conn.total_changes)
            cache_key = (
                "agent",
                run_lineage["run_id"],
                run_lineage["fork_id"],
                int(as_of_tick),
                int(citizen_id),
                tab,
                int(limit),
                int(offset),
                principal.unseal_lag_ticks,
                changes,
            )
            with feed_cache_lock:
                cached = feed_cache.get(cache_key)
                if cached is not None:
                    feed_cache.move_to_end(cache_key)
                    return deepcopy(cached)
            data = build_public_agent_profile(
                store,
                principal,
                citizen_id=citizen_id,
                as_of_tick=as_of_tick,
                tab=tab,
                limit=limit,
                offset=offset,
            )
            if data is None:
                return None
            envelope = build_envelope(
                store, principal, "season.agent_profile", data, as_of_tick=as_of_tick
            )
            if int(store.conn.total_changes) == changes:
                with feed_cache_lock:
                    feed_cache[cache_key] = deepcopy(envelope)
                    feed_cache.move_to_end(cache_key)
                    while len(feed_cache) > 32:
                        feed_cache.popitem(last=False)
            return envelope

        envelope = await asyncio.to_thread(_build)
        if envelope is None:
            raise HTTPException(status_code=404, detail="citizen not found")
        return envelope
