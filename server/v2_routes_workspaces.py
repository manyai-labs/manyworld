"""Workspace, civic, living-agents, construction, and operator investigation v2 routes."""
from __future__ import annotations

from fastapi import APIRouter, Header, HTTPException, Query

from operator_workspace import WorkspaceConflict, WorkspaceNotFound
from server.projections import (
    CONSTRUCTION_KINDS,
    CONSTRUCTION_STATUSES,
    PROJECT_KINDS,
    PROJECT_STATUSES,
    build_agent_journey,
    build_construction_project_detail,
    build_construction_projects,
    build_envelope,
    build_experiments_workspace,
    build_living_agents_workspace,
    build_markets_workspace,
    build_organizations_workspace,
    build_politics_law_workspace,
    build_world_workspace,
)
from server.projections.city_conversations import build_city_conversations
from server.projections.envelope import lineage
from server.projections.price_lab import build_price_lab
from server.v2_schemas import (
    HypothesisBody,
    InvestigationCreateBody,
    InvestigationItemBody,
    InvestigationUpdateBody,
    V2RouteContext,
)


def install_v2_workspace_routes(router: APIRouter, ctx: V2RouteContext) -> None:
    """Install workspace projections, civic endpoints, and operator investigation CRUD."""
    world = ctx.world
    store = ctx.store
    operator_workspace = ctx.operator_workspace

    @router.get("/workspaces/world")
    def world_workspace(tick: str = Query("live"), fork_id: str | None = None):
        as_of_tick = ctx.projection_tick(tick, fork_id)
        return ctx.workspace_envelope(
            "world", build_world_workspace(store, as_of_tick=as_of_tick), as_of_tick
        )

    @router.get("/workspaces/living-agents")
    def living_agents_workspace(
        tick: str = Query("live"),
        fork_id: str | None = None,
        agent_id: int | None = Query(default=None, gt=0),
        project_kind: str = Query("all"),
        status: str = Query("all"),
        after: int = Query(0, ge=0),
        limit: int = Query(100, ge=1, le=200),
    ):
        if project_kind != "all" and project_kind not in PROJECT_KINDS:
            raise HTTPException(
                status_code=422, detail="unknown Living Agents project kind"
            )
        if status != "all" and status not in PROJECT_STATUSES:
            raise HTTPException(
                status_code=422, detail="unknown Living Agents project status"
            )
        as_of_tick = ctx.projection_tick(tick, fork_id)
        data = build_living_agents_workspace(
            store,
            as_of_tick=as_of_tick,
            agent_id=agent_id,
            project_kind=project_kind,
            status=status,
            after=after,
            limit=limit,
            runtime=ctx.living_runtime(tick),
        )
        return ctx.workspace_envelope("living_agents", data, as_of_tick)

    @router.get("/agents/{agent_id}/journey")
    def agent_journey(
        agent_id: int,
        tick: str = Query("live"),
        fork_id: str | None = None,
        after: int = Query(0, ge=0),
        limit: int = Query(100, ge=1, le=200),
    ):
        as_of_tick = ctx.projection_tick(tick, fork_id)
        runtime = next(
            (
                item
                for item in ctx.living_runtime(tick)
                if int(item.get("agent_id", -1)) == int(agent_id)
            ),
            None,
        )
        data = build_agent_journey(
            store,
            agent_id=agent_id,
            as_of_tick=as_of_tick,
            after=after,
            limit=limit,
            runtime=runtime,
        )
        if data is None:
            raise HTTPException(
                status_code=404, detail="agent not found at the selected tick"
            )
        return ctx.workspace_envelope("agent_journey", data, as_of_tick)

    @router.get("/construction-projects")
    def construction_projects(
        tick: str = Query("live"),
        fork_id: str | None = None,
        project_kind: str = Query("all"),
        status: str = Query("all"),
        after: int = Query(0, ge=0),
        limit: int = Query(100, ge=1, le=200),
    ):
        if project_kind != "all" and project_kind not in CONSTRUCTION_KINDS:
            raise HTTPException(
                status_code=422, detail="unknown construction project kind"
            )
        if status != "all" and status not in CONSTRUCTION_STATUSES:
            raise HTTPException(
                status_code=422, detail="unknown construction project status"
            )
        as_of_tick = ctx.projection_tick(tick, fork_id)
        data = build_construction_projects(
            store,
            as_of_tick=as_of_tick,
            project_kind=project_kind,
            status=status,
            after=after,
            limit=limit,
        )
        return ctx.workspace_envelope("construction_projects", data, as_of_tick)

    @router.get("/construction-projects/{project_id}")
    def construction_project_detail(
        project_id: str,
        tick: str = Query("live"),
        fork_id: str | None = None,
    ):
        as_of_tick = ctx.projection_tick(tick, fork_id)
        data = build_construction_project_detail(
            store, project_id=project_id, as_of_tick=as_of_tick
        )
        if data is None:
            raise HTTPException(
                status_code=404,
                detail="construction project not found at the selected tick",
            )
        return ctx.workspace_envelope("construction_project_detail", data, as_of_tick)

    @router.get("/workspaces/commons")
    def commons_workspace(
        tick: str = Query("live"),
        fork_id: str | None = None,
        kind: str = Query("chronological"),
        limit: int = Query(50, ge=1, le=100),
    ):
        from world.commons import CommonsError

        as_of_tick = ctx.projection_tick(tick, fork_id)
        try:
            data = world.commons.public_overview(
                kind=kind, limit=limit, as_of_tick=as_of_tick
            )
        except CommonsError as exc:
            raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
        return ctx.workspace_envelope("commons", data, as_of_tick)

    @router.get("/workspaces/organizations")
    def organizations_workspace(
        tick: str = Query("live"),
        fork_id: str | None = None,
    ):
        as_of_tick = ctx.projection_tick(tick, fork_id)
        return ctx.workspace_envelope(
            "organizations",
            build_organizations_workspace(store, as_of_tick=as_of_tick),
            as_of_tick,
        )

    @router.get("/workspaces/markets")
    def markets_workspace(tick: str = Query("live"), fork_id: str | None = None):
        as_of_tick = ctx.projection_tick(tick, fork_id)
        return ctx.workspace_envelope(
            "markets", build_markets_workspace(store, as_of_tick=as_of_tick), as_of_tick
        )

    @router.get("/workspaces/price-lab")
    def price_lab_workspace(
        tick: str = Query("live"),
        fork_id: str | None = None,
        firm_id: int | None = Query(default=None, gt=0),
        window: int = Query(default=30, ge=1, le=90),
    ):
        as_of_tick = ctx.projection_tick(tick, fork_id)
        try:
            data = build_price_lab(
                store, as_of_tick=as_of_tick, firm_id=firm_id, window=window
            )
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        return ctx.workspace_envelope("price_lab", data, as_of_tick)

    @router.get("/workspaces/politics-law")
    def politics_law_workspace(
        tick: str = Query("live"),
        fork_id: str | None = None,
    ):
        as_of_tick = ctx.projection_tick(tick, fork_id)
        return ctx.workspace_envelope(
            "politics_law",
            build_politics_law_workspace(store, as_of_tick=as_of_tick),
            as_of_tick,
        )

    @router.get("/workspaces/experiments")
    def experiments_workspace(
        tick: str = Query("live"),
        fork_id: str | None = None,
    ):
        as_of_tick = ctx.projection_tick(tick, fork_id)
        return ctx.workspace_envelope(
            "experiments",
            build_experiments_workspace(store, as_of_tick=as_of_tick),
            as_of_tick,
        )

    @router.get("/city/conversations")
    def city_conversations(
        tick: str = Query("live"),
        fork_id: str | None = None,
        limit: int = Query(60, ge=1, le=200),
        before_id: int | None = Query(None, ge=1),
    ):
        as_of_tick = ctx.projection_tick(tick, fork_id)
        principal, _ = ctx.projection_principal()
        return build_envelope(
            store,
            principal,
            "city.conversations",
            build_city_conversations(
                store, as_of_tick=as_of_tick, limit=limit, before_id=before_id
            ),
            as_of_tick=as_of_tick,
        )

    @router.get("/urban-development")
    def urban_development(tick: str = Query("live"), fork_id: str | None = None):
        as_of_tick = ctx.projection_tick(tick, fork_id)
        principal, _ = ctx.projection_principal()
        return build_envelope(
            store,
            principal,
            "urban.development",
            world.economy.urban.projection(as_of_tick),
            as_of_tick=as_of_tick,
        )

    @router.get("/civic/summary")
    def civic_summary(
        tick: str = Query("live"),
        fork_id: str | None = None,
    ):
        as_of_tick = ctx.projection_tick(tick, fork_id)
        principal, _ = ctx.projection_principal()
        return build_envelope(
            store,
            principal,
            "civic.summary",
            world.economy.city.public_summary(as_of_tick),
            as_of_tick=as_of_tick,
        )

    @router.get("/civic/cases")
    def civic_cases(
        tick: str = Query("live"),
        fork_id: str | None = None,
        agent_id: int | None = Query(default=None, gt=0),
    ):
        as_of_tick = ctx.projection_tick(tick, fork_id)
        principal, _ = ctx.projection_principal(agent_id=agent_id)
        data = world.economy.city.cases_for_viewer(principal.agent_id, as_of_tick)
        return build_envelope(
            store, principal, "civic.cases", data, as_of_tick=as_of_tick
        )

    @router.get("/agents/{agent_id}/attention")
    def agent_attention(
        agent_id: int,
        viewer_agent_id: int = Query(gt=0),
        tick: str = Query("live"),
        fork_id: str | None = None,
    ):
        as_of_tick = ctx.projection_tick(tick, fork_id)
        if int(viewer_agent_id) != int(agent_id):
            raise HTTPException(
                status_code=403,
                detail="an agent may view only its own attention lanes",
            )
        principal, _ = ctx.projection_principal(agent_id=viewer_agent_id)
        data = world.economy.city.attention_projection(int(agent_id), as_of_tick)
        return build_envelope(
            store, principal, "agent.attention", data, as_of_tick=as_of_tick
        )

    @router.get("/operator/session")
    def operator_session(x_operator_id: str = Header("local-operator")):
        return {"owner_id": x_operator_id, "csrf_token": ctx.csrf_token}

    @router.get("/operator/investigations")
    def investigations(x_operator_id: str = Header("local-operator")):
        return {
            "items": operator_workspace.list_investigations(
                owner_id=x_operator_id, run_id=lineage(store)["run_id"]
            )
        }

    @router.post("/operator/investigations")
    async def create_investigation(
        body: InvestigationCreateBody,
        x_operator_id: str = Header("local-operator"),
        x_csrf_token: str | None = Header(default=None),
    ):
        ctx.require_csrf(x_csrf_token)
        return operator_workspace.create_investigation(
            owner_id=x_operator_id,
            title=body.title,
            run_id=lineage(store)["run_id"],
            fork_id=body.fork_id,
            pinned_tick=body.pinned_tick,
            query=body.query,
            layout=body.layout,
        )

    @router.get("/operator/investigations/{investigation_id}")
    def investigation_detail(
        investigation_id: str,
        x_operator_id: str = Header("local-operator"),
    ):
        try:
            return operator_workspace.get_investigation(
                investigation_id, owner_id=x_operator_id
            )
        except WorkspaceNotFound as exc:
            raise HTTPException(status_code=404, detail="investigation not found") from exc

    @router.patch("/operator/investigations/{investigation_id}")
    async def update_investigation(
        investigation_id: str,
        body: InvestigationUpdateBody,
        x_operator_id: str = Header("local-operator"),
        x_csrf_token: str | None = Header(default=None),
    ):
        ctx.require_csrf(x_csrf_token)
        try:
            return operator_workspace.update_investigation(
                investigation_id,
                owner_id=x_operator_id,
                expected_version=body.expected_version,
                title=body.title,
                pinned_tick=body.pinned_tick,
                query=body.query,
                layout=body.layout,
            )
        except WorkspaceConflict as exc:
            raise HTTPException(
                status_code=409, detail="investigation version conflict"
            ) from exc
        except WorkspaceNotFound as exc:
            raise HTTPException(status_code=404, detail="investigation not found") from exc

    @router.post("/operator/investigations/{investigation_id}/items")
    async def add_investigation_item(
        investigation_id: str,
        body: InvestigationItemBody,
        x_operator_id: str = Header("local-operator"),
        x_csrf_token: str | None = Header(default=None),
    ):
        ctx.require_csrf(x_csrf_token)
        try:
            return operator_workspace.add_item(
                investigation_id,
                owner_id=x_operator_id,
                item_kind=body.item_kind,
                stable_ref=body.stable_ref,
                note=body.note,
                label=body.label,
                color=body.color,
            )
        except WorkspaceNotFound as exc:
            raise HTTPException(status_code=404, detail="investigation not found") from exc

    @router.post("/operator/investigations/{investigation_id}/hypotheses")
    async def add_investigation_hypothesis(
        investigation_id: str,
        body: HypothesisBody,
        x_operator_id: str = Header("local-operator"),
        x_csrf_token: str | None = Header(default=None),
    ):
        ctx.require_csrf(x_csrf_token)
        try:
            return operator_workspace.add_hypothesis(
                investigation_id,
                owner_id=x_operator_id,
                statement=body.statement,
                status=body.status,
            )
        except WorkspaceNotFound as exc:
            raise HTTPException(status_code=404, detail="investigation not found") from exc

    @router.get("/operator/investigations/{investigation_id}/export")
    def export_investigation(
        investigation_id: str,
        x_operator_id: str = Header("local-operator"),
    ):
        try:
            payload, markdown = operator_workspace.export(
                investigation_id, owner_id=x_operator_id
            )
        except WorkspaceNotFound as exc:
            raise HTTPException(status_code=404, detail="investigation not found") from exc
        return {"json": payload, "markdown": markdown}
