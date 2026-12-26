"""FastAPI app: run controls, world queries, Oracle chat, shock console, WS stream.

The world loop runs as an asyncio task inside this process; each completed tick is
broadcast over WebSocket so the dashboard updates within 2s of tick completion
(PRD R8 acceptance).
"""
from __future__ import annotations

import asyncio
import logging
import time
from typing import Any

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from observability import get_logger, log_event as operational_log
from server.app_helpers import (
    AdvanceOneBody,
    AskBody,
    MAX_LOCAL_REQUEST_BODY_BYTES,
    ParticipantActionBody,
    ParticipantControlBody,
    ParticipantReleaseBody,
    ShockBody,
    SpeedBody,
    _FILESYSTEM_PATH_VALUE,
    _HOSTED_PATH_KEYS,
    _HOSTED_PATH_KEY_SUFFIXES,
    _acceptance_document,
    _agent_execution_document,
    _hosted_path_key,
    _hosted_safe_document,
    _report_artifact_metadata,
    _same_origin,
    _utc_time,
    build_agent_execution_maps,
    query_agent_output_counts,
    query_agent_output_page,
    query_external_activity,
)
from server.app_routes_control import install_control_and_ui_routes
from server.app_routes_read import install_read_routes
from server.controller import RunController
from server.request_limits import RequestBodyLimitMiddleware
from world.loop import World


logger = get_logger("server")

ACCEPTANCE_CACHE_TTL_SECONDS = 2.0
ACCEPTANCE_HOSTED_REFRESH_SECONDS = 30.0


def create_app(
    world: World,
    *,
    served_ticks: int | None = None,
    hosted_safe: bool = False,
    allow_spectator_unseal_header: bool = False,
    passport_repository: Any = None,
    operator_workspace: Any = None,
) -> FastAPI:
    controller = RunController(
        world,
        served_ticks=served_ticks,
        hosted_safe=hosted_safe,
        allow_spectator_unseal_header=allow_spectator_unseal_header,
    )
    store = world.store
    app = FastAPI(title="Manyworld Observatory", lifespan=controller.lifespan)
    app.add_middleware(
        RequestBodyLimitMiddleware, max_bytes=MAX_LOCAL_REQUEST_BODY_BYTES
    )
    if hosted_safe:

        @app.middleware("http")
        async def storage_admission(request: Request, call_next):
            policy = getattr(world, "storage_policy", None)
            if (
                policy is not None
                and request.method in {"POST", "PUT", "PATCH"}
                and request.url.path.startswith("/api/run/")
                and request.url.path not in {"/api/run/pause", "/api/run/stop"}
            ):
                from engine.storage_policy import StorageBudgetExceeded

                try:
                    await asyncio.to_thread(policy.check_run, store.path)
                    guard = getattr(world, "storage_guard", None)
                    if guard is not None:
                        await asyncio.to_thread(guard)
                except StorageBudgetExceeded:
                    return JSONResponse(
                        status_code=507, content={"error": "storage_capacity_reached"}
                    )
            return await call_next(request)

    app.state.run_controller = controller
    from server.v2_api import install_v2_routes

    install_v2_routes(app, world, controller, operator_workspace=operator_workspace)
    from server.living_civ_api import install_living_civ_routes

    install_living_civ_routes(app, world, hosted_safe=hosted_safe)
    from server.external_api import install_external_routes

    install_external_routes(
        app, world, hosted_safe=hosted_safe, passport_repository=passport_repository
    )

    @app.middleware("http")
    async def log_http_request(request: Request, call_next):
        started = time.perf_counter()
        logged_path = (
            "/claim/[REDACTED]"
            if request.url.path.startswith("/claim/")
            else request.url.path
        )
        operational_log(
            logger,
            logging.DEBUG,
            "http.request.started",
            method=request.method,
            path=logged_path,
        )
        try:
            response = await call_next(request)
        except Exception as exc:
            operational_log(
                logger,
                logging.ERROR,
                "http.request.failed",
                method=request.method,
                path=logged_path,
                duration_ms=round((time.perf_counter() - started) * 1000, 2),
                error_type=type(exc).__name__,
                error=str(exc),
            )
            raise
        level = (
            logging.WARNING
            if response.status_code >= 400
            else logging.DEBUG
            if request.method in {"GET", "HEAD"}
            else logging.INFO
        )
        operational_log(
            logger,
            level,
            "http.request.completed",
            method=request.method,
            path=logged_path,
            status_code=response.status_code,
            duration_ms=round((time.perf_counter() - started) * 1000, 2),
        )
        return response

    install_read_routes(app, world, controller, hosted_safe=hosted_safe)
    install_control_and_ui_routes(
        app,
        world,
        controller,
        hosted_safe=hosted_safe,
        acceptance_ttls=lambda: (
            ACCEPTANCE_CACHE_TTL_SECONDS,
            ACCEPTANCE_HOSTED_REFRESH_SECONDS,
        ),
    )

    return app


__all__ = [
    "ACCEPTANCE_CACHE_TTL_SECONDS",
    "ACCEPTANCE_HOSTED_REFRESH_SECONDS",
    "AdvanceOneBody",
    "AskBody",
    "MAX_LOCAL_REQUEST_BODY_BYTES",
    "ParticipantActionBody",
    "ParticipantControlBody",
    "ParticipantReleaseBody",
    "ShockBody",
    "SpeedBody",
    "_FILESYSTEM_PATH_VALUE",
    "_HOSTED_PATH_KEYS",
    "_HOSTED_PATH_KEY_SUFFIXES",
    "_acceptance_document",
    "_agent_execution_document",
    "_hosted_path_key",
    "_hosted_safe_document",
    "_report_artifact_metadata",
    "_same_origin",
    "_utc_time",
    "build_agent_execution_maps",
    "create_app",
    "logger",
    "query_agent_output_counts",
    "query_agent_output_page",
    "query_external_activity",
]
