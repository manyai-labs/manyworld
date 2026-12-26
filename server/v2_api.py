"""Cursor-paginated Legal-Political Economy projections and God-mode actions.

Composes focused v2 route modules (`v2_schemas`, `v2_routes_broadcast`,
`v2_routes_workspaces`, `v2_routes_analytics`) behind ``install_v2_routes``
while preserving module-level monkeypatch seams (`build_season_broadcast`,
`build_daily_dossier`, `build_backfill`).
"""
from __future__ import annotations

from pathlib import Path
import secrets
from typing import Any

from fastapi import APIRouter
from fastapi.responses import JSONResponse

from operator_workspace import OperatorWorkspace
from server.projections.cache import ProjectionSnapshotCache
from server.projections.events import build_backfill
from server.projections.legal_relief import monetary_relief_as_of
from server.projections.population import PopulationProjectionError
from server.v2_routes_analytics import install_v2_analytics_routes
from server.v2_routes_broadcast import install_v2_broadcast_routes
from server.v2_routes_feed import install_v2_feed_routes
from server.v2_routes_workspaces import install_v2_workspace_routes
from server.v2_schemas import (
    ForkBody,
    GodActionBody,
    HypothesisBody,
    InvestigationCreateBody,
    InvestigationItemBody,
    InvestigationUpdateBody,
    V2RouteContext,
    _page,
)
from world.narrative_director import (
    build_daily_dossier,
    build_season_broadcast,
    render_dossier_html,
)


def install_v2_routes(
    app: Any,
    world: Any,
    controller: Any,
    *,
    operator_workspace: Any = None,
) -> None:
    router = APIRouter(prefix="/api/v2", tags=["legal-political-economy-v2"])
    store = world.store

    @app.exception_handler(PopulationProjectionError)
    async def population_history_unavailable(_request, exc):
        return JSONResponse(status_code=409, content={"detail": str(exc)})

    projection_cache = getattr(controller, "projection_cache", None)
    if projection_cache is None:
        projection_cache = ProjectionSnapshotCache()
    workspace_config = world.config.get("operator_workspace", {})
    workspace_path = Path(
        workspace_config.get("path", Path(store.path).parent / "operator-workspace.db")
    )
    if operator_workspace is None:
        operator_workspace = OperatorWorkspace(workspace_path, world_path=store.path)
    else:
        workspace_path = operator_workspace.path
    app.state.operator_workspace = operator_workspace
    # Local mode has no login; rotate the CSRF secret per process/run instead
    # of publishing a shared default. Browsers still cannot attach the custom
    # header cross-origin without a successful preflight.
    csrf_token = str(workspace_config.get("csrf_token") or secrets.token_urlsafe(32))
    app.state.operator_csrf_token = csrf_token

    from server.city_observations_api import install_city_observation_routes

    install_city_observation_routes(
        app, world, controller, operator_workspace, csrf_token=csrf_token
    )
    from server.research_api import install_research_routes

    install_research_routes(
        app, world, controller, csrf_token=csrf_token, workspace_path=workspace_path
    )
    from server.household_finances_api import install_household_finance_routes

    install_household_finance_routes(app, world, controller, csrf_token=csrf_token)
    from server.multiverse_api import install_multiverse_routes

    install_multiverse_routes(app, world, controller, csrf_token=csrf_token)

    ctx = V2RouteContext(
        app=app,
        world=world,
        store=store,
        controller=controller,
        operator_workspace=operator_workspace,
        projection_cache=projection_cache,
        csrf_token=csrf_token,
        build_season_broadcast_fn=lambda *a, **kw: build_season_broadcast(*a, **kw),
        build_daily_dossier_fn=lambda *a, **kw: build_daily_dossier(*a, **kw),
        render_dossier_html_fn=lambda *a, **kw: render_dossier_html(*a, **kw),
        build_backfill_fn=lambda *a, **kw: build_backfill(*a, **kw),
        monetary_relief_as_of_fn=lambda *a, **kw: monetary_relief_as_of(*a, **kw),
    )

    install_v2_broadcast_routes(router, ctx)
    install_v2_feed_routes(router, ctx)
    install_v2_workspace_routes(router, ctx)
    install_v2_analytics_routes(router, ctx)

    app.include_router(router)


__all__ = [
    "ForkBody",
    "GodActionBody",
    "HypothesisBody",
    "InvestigationCreateBody",
    "InvestigationItemBody",
    "InvestigationUpdateBody",
    "V2RouteContext",
    "_page",
    "build_backfill",
    "build_daily_dossier",
    "build_season_broadcast",
    "install_v2_routes",
    "monetary_relief_as_of",
    "render_dossier_html",
]
