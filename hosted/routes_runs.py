"""Tenant run lifecycle, world/spectator proxy, WebSocket, and SPA routes for hosted mode."""
from __future__ import annotations

import inspect
from pathlib import Path
from typing import Any, Mapping
from urllib.parse import urlencode
from uuid import UUID

from fastapi import (
    FastAPI,
    HTTPException,
    Path as FastAPIPath,
    Query,
    Request,
    Response,
    WebSocket,
    WebSocketDisconnect,
)
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles

from engine.storage_policy import StorageBudgetExceeded
from hosted.schemas import RunControlBody, RunCreateBody, RunUpdateBody
from hosted.web_helpers import (
    HostedAppContext,
    MAX_PROXY_QUERY_BYTES,
    MAX_PROXY_QUERY_FIELDS,
    ROLE_OBSERVER,
    _FORBIDDEN_SPECTATOR_QUERY_KEYS,
    _SanitizingSocket,
    _generic_error,
    _invoke,
    _public_run,
    _safe_spectator_path,
    _safe_world_path,
    sanitize_public_payload,
)
from server.request_limits import same_origin
from world.narrative_director import render_dossier_html


_FEED_REDIRECT_TABS = frozenset({"all", "posts", "press", "threads", "actions", "unsealed"})
_FEED_REDIRECT_SORTS = frozenset({"new", "hot", "discussed"})
_FEED_REDIRECT_AUTHORS = frozenset({"all", "external", "native"})
_FEED_REDIRECT_MAX_BYTES = 1024


def _build_safe_feed_redirect_params(query_params: Mapping[str, str]) -> list[tuple[str, str]]:
    pairs: list[tuple[str, str]] = []
    tab = (query_params.get("tab") or "").strip().lower()
    if tab in _FEED_REDIRECT_TABS and tab != "all":
        pairs.append(("tab", tab))
    sort = (query_params.get("sort") or "").strip().lower()
    if sort in _FEED_REDIRECT_SORTS and sort != "new":
        pairs.append(("sort", sort))
    author_type = (query_params.get("author_type") or "").strip().lower()
    if author_type in _FEED_REDIRECT_AUTHORS and author_type != "all":
        pairs.append(("author_type", author_type))
    community = (query_params.get("community") or "").strip()[:80]
    if community:
        pairs.append(("community", community))
    q = (query_params.get("q") or "").strip()[:100]
    if q:
        pairs.append(("q", q))
    citizen_raw = (query_params.get("citizen_id") or "").strip()
    if citizen_raw.isascii() and citizen_raw.isdigit() and len(citizen_raw) <= 20:
        citizen_num = int(citizen_raw)
        if 0 < citizen_num <= 10**15:
            pairs.append(("citizen_id", str(citizen_num)))
    day_raw = (query_params.get("day") or "").strip()
    if day_raw.isascii() and day_raw.isdigit() and len(day_raw) <= 20:
        day_num = int(day_raw)
        if day_num <= 10**9:
            pairs.append(("day", str(day_num)))
    post = (query_params.get("post") or "").strip()[:71]
    if post:
        pairs.append(("post", post))
    bounded: list[tuple[str, str]] = []
    for pair in pairs:
        candidate = [*bounded, pair]
        if len(urlencode(candidate).encode("utf-8")) <= _FEED_REDIRECT_MAX_BYTES:
            bounded = candidate
    return bounded


def _validate_proxy_query(request: Request, query_items: list[tuple[str, str]]) -> None:
    if (
        len(request.url.query.encode("utf-8")) > MAX_PROXY_QUERY_BYTES
        or len(query_items) > MAX_PROXY_QUERY_FIELDS
    ):
        raise _generic_error(413, "query_too_large")


def install_run_routes(app: FastAPI, ctx: HostedAppContext) -> None:
    """Install tenant run management, world read proxy, public spectator, WS, and SPA routes."""

    @app.get("/api/v2/tenants/{tenant_id}/runs")
    async def list_runs(
        tenant_id: UUID,
        request: Request,
        limit: int = Query(default=100, ge=1, le=500),
    ) -> dict[str, Any]:
        await ctx.authorize(request, tenant_id)
        try:
            records = await _invoke(ctx.catalog.list_runs, tenant_id, limit=limit)
        except Exception:
            raise _generic_error(503, "service_unavailable") from None
        return {"runs": [_public_run(record) for record in records]}

    @app.post("/api/v2/tenants/{tenant_id}/runs", status_code=201)
    async def create_run(tenant_id: UUID, body: RunCreateBody, request: Request) -> dict[str, Any]:
        principal = await ctx.authorize_mutation(request, tenant_id, admin=True)
        try:
            handle = await _invoke(
                ctx.supervisor.create_run,
                tenant_id,
                principal.user_id,
                body.profile_slug,
                body.display_name,
            )
            status_method = getattr(handle, "status", None)
            payload = await _invoke(status_method) if status_method is not None else handle
        except StorageBudgetExceeded:
            raise _generic_error(507, "storage_capacity_reached") from None
        except Exception:
            raise _generic_error(503, "service_unavailable") from None
        return sanitize_public_payload(payload)

    @app.get("/api/v2/tenants/{tenant_id}/runs/{run_id}")
    async def get_run(tenant_id: UUID, run_id: UUID, request: Request) -> dict[str, Any]:
        await ctx.authorize(request, tenant_id)
        record = await ctx.tenant_run(tenant_id, run_id)
        payload = _public_run(record)
        try:
            handle = await _invoke(ctx.supervisor.get_handle, tenant_id, run_id, load=False)
            if handle is not None and getattr(handle, "status", None) is not None:
                payload["runtime"] = sanitize_public_payload(await _invoke(handle.status))
        except Exception:
            payload["runtime"] = None
        return payload

    @app.patch("/api/v2/tenants/{tenant_id}/runs/{run_id}")
    async def update_run(
        tenant_id: UUID, run_id: UUID, body: RunUpdateBody, request: Request
    ) -> dict[str, Any]:
        await ctx.authorize_mutation(request, tenant_id, admin=True)
        if body.status is not None:
            raise _generic_error(409, "run_status_control_required")
        record = await ctx.tenant_run(tenant_id, run_id)
        try:
            if body.owner_user_id is not None:
                record = await _invoke(
                    ctx.catalog.transfer_run_owner, tenant_id, run_id, body.owner_user_id
                )
                if record is None:
                    raise _generic_error(409, "owner_not_active")
        except HTTPException:
            raise
        except Exception:
            raise _generic_error(503, "service_unavailable") from None
        return _public_run(record)

    @app.post("/api/v2/tenants/{tenant_id}/runs/{run_id}/control")
    async def control_run(
        tenant_id: UUID, run_id: UUID, body: RunControlBody, request: Request
    ) -> Any:
        await ctx.authorize_mutation(request, tenant_id, admin=True)
        handle = await ctx.run_handle(tenant_id, run_id)
        if body.action not in {"pause", "stop"}:
            await ctx.admit_run_write(handle)
        if body.action == "snapshot":
            snapshot = getattr(ctx.supervisor, "snapshot_boundary", None)
            if snapshot is None:
                raise _generic_error(503, "service_unavailable")
            try:
                result = snapshot(handle, "pause", manual=True)
                if inspect.isawaitable(result):
                    result = await result
            except Exception as exc:
                ctx.log_error(
                    "hosted.run.snapshot_failed",
                    request=request,
                    exc=exc,
                    tenant_id=str(tenant_id),
                    run_id=str(run_id),
                )
                raise _generic_error(409, "run_control_rejected") from None
            return sanitize_public_payload(result)
        controller = getattr(handle, "controller", None)
        if controller is None:
            raise _generic_error(503, "service_unavailable")
        action = getattr(controller, body.action, None)
        if action is None:
            action = getattr(controller, "set_speed", None) if body.action == "speed" else None
        if action is None:
            raise _generic_error(503, "service_unavailable")
        try:
            if body.action == "start":
                result = action(body.max_ticks)
            elif body.action == "speed":
                result = action(body.delay_s)
            else:
                result = action()
            if inspect.isawaitable(result):
                result = await result
            observe_control = getattr(ctx.supervisor, "observe_control", None)
            if observe_control is not None:
                inner_path = {
                    "start": "/api/run/start",
                    "pause": "/api/run/pause",
                    "stop": "/api/run/stop",
                    "step": "/api/run/step",
                    "speed": "/api/run/speed",
                }[body.action]
                observed = observe_control(handle, inner_path, "POST")
                if inspect.isawaitable(observed):
                    await observed
        except HTTPException:
            raise
        except Exception as exc:
            ctx.log_error(
                "hosted.run.control_failed",
                request=request,
                exc=exc,
                tenant_id=str(tenant_id),
                run_id=str(run_id),
                action=body.action,
            )
            raise _generic_error(409, "run_control_rejected") from None
        return sanitize_public_payload(result)

    @app.api_route(
        "/api/v2/tenants/{tenant_id}/runs/{run_id}/world/{world_path:path}",
        methods=["GET", "HEAD", "POST", "PUT", "PATCH", "DELETE"],
    )
    async def proxy_world(
        tenant_id: UUID,
        run_id: UUID,
        world_path: str,
        request: Request,
    ) -> Response:
        principal = await ctx.authorize(request, tenant_id)
        if request.method not in {"GET", "HEAD"}:
            if principal.role == ROLE_OBSERVER:
                raise _generic_error(403, "read_only_role")
            raise _generic_error(405, "world_mutation_not_allowed")
        upstream_path = _safe_world_path(world_path)
        if upstream_path is None:
            raise _generic_error(404, "not_found")
        query_items = list(request.query_params.multi_items())
        if upstream_path.startswith("/api/v2/civilization/"):
            for key, _val in query_items:
                if key.lower() == "truth":
                    raise _generic_error(403, "hosted_truth_forbidden")
        if upstream_path == "/api/agents" and "limit" not in request.query_params:
            query_items.append(("limit", "100"))
        _validate_proxy_query(request, query_items)
        handle = await ctx.run_handle(tenant_id, run_id)
        extra_headers = (
            {"x-ae-spectator-unseal-lag": str(ctx.spectator_unseal_lag_ticks)}
            if (
                ctx.spectator_enabled
                and ctx.spectator_unseal_lag_ticks is not None
                and tenant_id == ctx.spectator_tenant_id
                and run_id == ctx.spectator_run_id
            )
            else None
        )
        upstream_status, payload = await ctx.fetch_world_json(
            handle,
            upstream_path,
            query_items,
            method=request.method,
            extra_headers=extra_headers,
        )
        if request.method == "HEAD":
            return Response(status_code=upstream_status, media_type="application/json")
        return JSONResponse(status_code=upstream_status, content=payload)

    @app.api_route(
        "/api/v2/tenants/{tenant_id}/runs/{run_id}/season/dossier.html",
        methods=["GET", "HEAD"],
    )
    async def tenant_season_dossier_html(
        tenant_id: UUID,
        run_id: UUID,
        request: Request,
    ) -> Response:
        await ctx.authorize(request, tenant_id)
        query_items = [
            (k, v)
            for k, v in request.query_params.multi_items()
            if k.lower() != "format"
        ]
        _validate_proxy_query(request, query_items)
        handle = await ctx.run_handle(tenant_id, run_id)
        extra_headers = (
            {"x-ae-spectator-unseal-lag": str(ctx.spectator_unseal_lag_ticks)}
            if (
                ctx.spectator_enabled
                and ctx.spectator_unseal_lag_ticks is not None
                and tenant_id == ctx.spectator_tenant_id
                and run_id == ctx.spectator_run_id
            )
            else None
        )
        upstream_status, data = await ctx.fetch_world_json(
            handle,
            "/api/v2/season/dossier",
            query_items,
            method="GET",
            extra_headers=extra_headers,
        )
        if upstream_status != 200 or not isinstance(data, dict):
            raise _generic_error(502, "upstream_unavailable")
        dossier_data = data.get("data") if isinstance(data.get("data"), dict) else data
        html_doc = render_dossier_html(dossier_data)
        private_headers = {"Cache-Control": "private, no-store"}
        if request.method == "HEAD":
            return Response(status_code=200, media_type="text/html", headers=private_headers)
        return HTMLResponse(content=html_doc, headers=private_headers)

    if ctx.spectator_enabled:
        _install_spectator_routes(app, ctx)

    @app.websocket("/api/v2/tenants/{tenant_id}/runs/{run_id}/ws")
    async def hosted_websocket(websocket: WebSocket, tenant_id: UUID, run_id: UUID) -> None:
        origin = websocket.headers.get("origin")
        if origin is not None and not same_origin(origin, websocket.url):
            await websocket.close(code=1008)
            return
        try:
            await ctx.authorize(websocket, tenant_id)
        except HTTPException as exc:
            await websocket.close(code=4401 if exc.status_code == 401 else 4403)
            return
        try:
            record = await _invoke(ctx.catalog.get_run, tenant_id, run_id)
            if record is None:
                await websocket.close(code=4404)
                return
            handle = await _invoke(ctx.supervisor.get_handle, tenant_id, run_id, load=True)
            if handle is None or getattr(handle, "controller", None) is None:
                await websocket.close(code=4404)
                return
        except Exception:
            await websocket.close(code=1013)
            return
        controller = handle.controller
        hub = getattr(controller, "hub", None)
        if hub is None:
            await websocket.close(code=1013)
            return
        wrapped = _SanitizingSocket(websocket)
        try:
            await hub.connect(wrapped)
            ctx.metrics.websocket_connections.inc()
            status = getattr(handle, "status", None)
            if status is not None:
                raw_status = await _invoke(status)
                status_payload = sanitize_public_payload(raw_status)
                if not isinstance(status_payload, Mapping):
                    status_payload = {"status": str(status_payload)}
                await websocket.send_json({"type": "run_status", **dict(status_payload)})
            while True:
                message = await websocket.receive_text()
                if message == "ping":
                    await websocket.send_json({"type": "pong"})
                    continue
                await websocket.close(code=1008)
                break
        except WebSocketDisconnect:
            pass
        finally:
            hub.disconnect(wrapped)

    static_root = Path(__file__).resolve().parents[1] / "server" / "static"
    index_path = static_root / "index.html"
    if index_path.is_file() and (static_root / "assets").is_dir():
        @app.get("/", include_in_schema=False)
        async def hosted_dashboard() -> FileResponse:
            return FileResponse(index_path)

        @app.get("/feed", include_in_schema=False)
        async def hosted_public_feed_redirect(request: Request) -> RedirectResponse:
            safe_params = _build_safe_feed_redirect_params(request.query_params)
            suffix = f"?{urlencode(safe_params)}" if safe_params else ""
            return RedirectResponse(url=f"/#feed{suffix}", status_code=302)

        @app.get("/agents/{citizen_id}", include_in_schema=False)
        async def hosted_public_agent_redirect(
            citizen_id: int = FastAPIPath(..., gt=0, le=10**15),
        ) -> RedirectResponse:
            return RedirectResponse(url=f"/#agent/{citizen_id}", status_code=302)

        app.mount(
            "/static",
            StaticFiles(directory=static_root, check_dir=True),
            name="hosted-static",
        )


def _install_spectator_routes(app: FastAPI, ctx: HostedAppContext) -> None:
    assert ctx.spectator_tenant_id is not None and ctx.spectator_run_id is not None
    spec_tid = ctx.spectator_tenant_id
    spec_rid = ctx.spectator_run_id
    spec_cache = (
        f"public, max-age={ctx.spectator_cache_max_age}, "
        f"stale-while-revalidate={ctx.spectator_cache_max_age}"
        if ctx.spectator_cache_max_age > 0
        else "no-store"
    )

    async def _spectator_proxy_json(
        upstream_path: str, query_items: list[tuple[str, str]], *, method: str = "GET"
    ) -> tuple[int, Any]:
        for key, _val in query_items:
            if key.lower() in _FORBIDDEN_SPECTATOR_QUERY_KEYS:
                raise _generic_error(403, "spectator_forbidden_query")
        handle = await ctx.run_handle(spec_tid, spec_rid)
        extra_headers = (
            {"x-ae-spectator-unseal-lag": str(ctx.spectator_unseal_lag_ticks)}
            if ctx.spectator_unseal_lag_ticks is not None
            else None
        )
        return await ctx.fetch_world_json(
            handle, upstream_path, query_items, method=method, extra_headers=extra_headers
        )

    @app.api_route("/api/v2/public/season", methods=["GET", "HEAD"])
    async def public_season_broadcast(request: Request) -> Response:
        query_items = list(request.query_params.multi_items())
        _validate_proxy_query(request, query_items)
        status_code, payload = await _spectator_proxy_json(
            "/api/v2/season/broadcast", query_items, method=request.method
        )
        if isinstance(payload, dict) and isinstance(payload.get("data"), dict):
            season_block = payload["data"].get("season")
            if isinstance(season_block, dict):
                season_block["title"] = ctx.spectator_title
        if request.method == "HEAD":
            return Response(
                status_code=status_code,
                media_type="application/json",
                headers={"Cache-Control": spec_cache},
            )
        return JSONResponse(
            status_code=status_code,
            content=payload,
            headers={"Cache-Control": spec_cache},
        )

    @app.api_route("/api/v2/public/season/dossier.html", methods=["GET", "HEAD"])
    async def public_season_dossier_html(request: Request) -> Response:
        query_items = [
            (k, v)
            for k, v in request.query_params.multi_items()
            if k.lower() != "format"
        ]
        _validate_proxy_query(request, query_items)
        status_code, payload = await _spectator_proxy_json(
            "/api/v2/season/dossier", query_items, method=request.method
        )
        if status_code != 200 or not isinstance(payload, dict):
            raise _generic_error(502, "upstream_unavailable")
        dossier_data = payload.get("data") if isinstance(payload.get("data"), dict) else payload
        html_doc = render_dossier_html(dossier_data)
        if request.method == "HEAD":
            return Response(
                status_code=200,
                media_type="text/html",
                headers={"Cache-Control": spec_cache},
            )
        return HTMLResponse(content=html_doc, headers={"Cache-Control": spec_cache})

    @app.api_route(
        "/api/v2/public/season/world/{world_path:path}",
        methods=["GET", "HEAD", "POST", "PUT", "PATCH", "DELETE"],
    )
    async def public_season_world_proxy(world_path: str, request: Request) -> Response:
        if request.method not in {"GET", "HEAD"}:
            raise _generic_error(405, "spectator_read_only")
        upstream_path = _safe_spectator_path(world_path)
        if upstream_path is None:
            raise _generic_error(404, "not_found")
        query_items = list(request.query_params.multi_items())
        if upstream_path == "/api/v2/season/dossier":
            query_items = [(k, v) for k, v in query_items if k.lower() != "format"]
        _validate_proxy_query(request, query_items)
        status_code, payload = await _spectator_proxy_json(
            upstream_path, query_items, method=request.method
        )
        if request.method == "HEAD":
            return Response(
                status_code=status_code,
                media_type="application/json",
                headers={"Cache-Control": spec_cache},
            )
        return JSONResponse(
            status_code=status_code,
            content=payload,
            headers={"Cache-Control": spec_cache},
        )

    @app.api_route(
        "/api/v2/public/{rest:path}",
        methods=["POST", "PUT", "PATCH", "DELETE"],
    )
    async def public_spectator_reject_mutations(rest: str) -> Response:
        raise _generic_error(405, "spectator_read_only")
