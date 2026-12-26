"""Run control, acceptance, participant mode, shock firing, report, WS, and SPA routes."""
from __future__ import annotations

import asyncio
import json
import logging
from pathlib import Path
import secrets
import time
from typing import Any, Callable, Optional
from urllib.parse import quote

from fastapi import FastAPI, Header, HTTPException, Query, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles

from agents.participant import ParticipantError
from engine.store import load_json
from observability import get_logger, log_event as operational_log
from server.app_helpers import (
    AdvanceOneBody,
    ParticipantActionBody,
    ParticipantControlBody,
    ParticipantReleaseBody,
    ShockBody,
    SpeedBody,
    _acceptance_document,
    _hosted_safe_document,
    _report_artifact_metadata,
    _same_origin,
)
from world.shocks import SHOCK_KINDS, TRIGGER_TYPES


logger = get_logger("server")


def install_control_and_ui_routes(
    app: FastAPI,
    world: Any,
    controller: Any,
    *,
    hosted_safe: bool,
    acceptance_ttls: Callable[[], tuple[float, float]],
) -> None:
    """Install run control, acceptance, participant, shock, report, WS, and local UI routes."""
    store = world.store
    hub = controller.hub
    acceptance_cache: dict[str, Any] = {"result": None, "evaluated_at": 0.0}
    acceptance_lock = asyncio.Lock()

    @app.post("/api/run/start")
    async def start_run(max_ticks: Optional[int] = Query(default=None, ge=1)):
        return await controller.start(max_ticks)

    @app.post("/api/run/pause")
    async def pause_run():
        return controller.pause()

    @app.post("/api/run/stop")
    async def stop_run():
        result = await controller.stop()
        return _hosted_safe_document(result) if hosted_safe else result

    @app.post("/api/run/step")
    async def step_once():
        return await controller.step()

    if not hosted_safe:

        @app.get("/api/run/diagnostics")
        async def diagnostic_state():
            return await asyncio.to_thread(controller.diagnostic_snapshot)

        @app.post("/api/run/advance-one")
        async def advance_one(body: AdvanceOneBody):
            return await controller.advance_one(body.expected_run_id, body.expected_tick)

        @app.post("/api/run/snapshot-for-replay")
        async def snapshot_for_replay(body: AdvanceOneBody):
            return await controller.snapshot_for_replay(body.expected_run_id, body.expected_tick)

        @app.post("/api/run/retry-failed")
        async def retry_failed_run(
            max_ticks: Optional[int] = Query(default=None, ge=1),
            x_csrf_token: Optional[str] = Header(default=None),
        ):
            expected_csrf = getattr(app.state, "operator_csrf_token", None)
            if (
                not expected_csrf
                or not x_csrf_token
                or not secrets.compare_digest(
                    x_csrf_token.encode("utf-8"), expected_csrf.encode("utf-8")
                )
            ):
                raise HTTPException(status_code=403, detail="valid CSRF token required")
            return await controller.retry_failed(max_ticks)

    @app.post("/api/run/speed")
    async def set_speed(body: SpeedBody):
        return controller.set_speed(body.delay_s)

    @app.get("/api/run/status")
    def run_status():
        payload = controller.status()
        payload["semantics_version"] = int(world.economy.engine_semantics_version)
        citizenship = getattr(app.state, "citizenship_service", None)
        if citizenship is not None and citizenship.enabled:
            from server.citizenship_api import navigation_document

            payload["navigation"] = navigation_document(citizenship)
        return payload

    @app.get("/api/acceptance/status")
    async def acceptance_status():
        cache_ttl, hosted_refresh = acceptance_ttls()
        meta = store.get_meta()
        config = load_json(meta["config_json"], {})
        if not config.get("acceptance"):
            result = {"configured": False, "passed": False, "checks": []}
            return _hosted_safe_document(result) if hosted_safe else result
        receipt_path = Path(str(config.get("report_dir", "reports/out"))) / (
            f"acceptance_{meta['run_id']}.json"
        )
        if receipt_path.exists():
            try:
                receipt = json.loads(receipt_path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                receipt = None
            if (
                isinstance(receipt, dict)
                and receipt.get("run", {}).get("run_id") == str(meta["run_id"])
                and int(receipt.get("progress", {}).get("completed_ticks", -1)) == int(meta["tick"])
            ):
                result = {
                    "configured": True,
                    **receipt,
                    "orchestration": controller.status()["acceptance_orchestration"],
                }
                return _hosted_safe_document(result) if hosted_safe else result

        def cached_response(*, stale: bool = False):
            age = time.monotonic() - acceptance_cache["evaluated_at"]
            retry_after = max(1, int(hosted_refresh - age) + 1)
            return _acceptance_document(
                acceptance_cache["result"],
                hosted_safe=hosted_safe,
                stale=stale,
                retry_after=retry_after,
            )

        now = time.monotonic()
        cached = acceptance_cache["result"]
        if cached is not None:
            age = now - acceptance_cache["evaluated_at"]
            if age < cache_ttl:
                return cached_response()
            if hosted_safe and age < hosted_refresh:
                return cached_response(stale=True)
        async with acceptance_lock:
            cache_ttl, hosted_refresh = acceptance_ttls()
            now = time.monotonic()
            cached = acceptance_cache["result"]
            if cached is not None:
                age = now - acceptance_cache["evaluated_at"]
                if age < cache_ttl:
                    return cached_response()
                if hosted_safe and age < hosted_refresh:
                    return cached_response(stale=True)
            from reports.acceptance import evaluate_acceptance

            result = {
                "configured": True,
                **await asyncio.to_thread(evaluate_acceptance, store.path),
            }
            result["orchestration"] = controller.status()["acceptance_orchestration"]
            acceptance_cache.update(result=result, evaluated_at=time.monotonic())
            return _acceptance_document(result, hosted_safe=hosted_safe)

    def participant_error(exc: ParticipantError) -> None:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail)

    def participant_public_receipt(item: Any) -> Any:
        if not item or not isinstance(item.get("result"), list):
            return item
        from server.projections.decisions import redact_firm_finance_action_result

        action_type = (item.get("action") or {}).get("type")
        return {
            **item,
            "result": [
                redact_firm_finance_action_result(store, action_type, result)
                for result in item["result"]
            ],
        }

    @app.get("/api/participant")
    def participant_status():
        with store.transaction_lock():
            status = controller.participant.status(running=controller.is_running())
        if status.get("last_result"):
            status = {**status, "last_result": participant_public_receipt(status["last_result"])}
        return status

    @app.get("/api/participant/history")
    def participant_history(
        agent_id: int,
        limit: int = Query(default=50, ge=1, le=100),
        before_id: Optional[int] = Query(default=None, ge=1),
    ):
        try:
            history = controller.participant.history(
                agent_id, limit=limit, before_id=before_id
            )
            return {
                **history,
                "items": [participant_public_receipt(item) for item in history["items"]],
            }
        except ParticipantError as exc:
            participant_error(exc)

    @app.post("/api/participant/control")
    async def participant_control(body: ParticipantControlBody):
        async with controller._control_lock:
            try:
                result = controller.participant.acquire(
                    body.agent_id, body.expected_tick, running=controller.is_running()
                )
                controller.projection_cache.clear()
                return result
            except ParticipantError as exc:
                participant_error(exc)

    @app.post("/api/participant/action")
    async def participant_action(body: ParticipantActionBody):
        async with controller._control_lock:
            try:
                result = controller.participant.queue_action(
                    body.expected_tick,
                    body.action,
                    body.reasoning,
                    running=controller.is_running(),
                )
                controller.projection_cache.clear()
                return result
            except ParticipantError as exc:
                participant_error(exc)

    @app.post("/api/participant/release")
    async def participant_release(body: ParticipantReleaseBody):
        async with controller._control_lock:
            try:
                result = controller.participant.release(
                    body.expected_tick, running=controller.is_running()
                )
                controller.projection_cache.clear()
                return result
            except ParticipantError as exc:
                participant_error(exc)

    @app.post("/api/shocks")
    async def fire_shock(body: ShockBody):
        async with controller._control_lock:
            controller._require_mutable("shock scheduling")
            if body.kind not in SHOCK_KINDS:
                operational_log(
                    logger,
                    logging.WARNING,
                    "shock.rejected",
                    run_id=world.gateway.run_id,
                    tick=store.tick,
                    kind=body.kind,
                    reason="unknown_kind",
                )
                return JSONResponse({"error": f"unknown kind {body.kind}"}, status_code=400)
            if body.trigger_type not in TRIGGER_TYPES:
                operational_log(
                    logger,
                    logging.WARNING,
                    "shock.rejected",
                    run_id=world.gateway.run_id,
                    tick=store.tick,
                    kind=body.kind,
                    trigger_type=body.trigger_type,
                    reason="unknown_trigger_type",
                )
                return JSONResponse(
                    {"error": f"unknown trigger type {body.trigger_type}"}, status_code=400
                )
            if body.duration_ticks < 0:
                operational_log(
                    logger,
                    logging.WARNING,
                    "shock.rejected",
                    run_id=world.gateway.run_id,
                    tick=store.tick,
                    kind=body.kind,
                    duration_ticks=body.duration_ticks,
                    reason="negative_duration",
                )
                return JSONResponse(
                    {"error": "duration_ticks must be non-negative"}, status_code=400
                )
            trigger = body.trigger or {"tick": store.tick + 1}
            try:
                sid = world.shocks.schedule(
                    body.kind,
                    body.trigger_type,
                    trigger,
                    duration_ticks=body.duration_ticks,
                    params=body.params,
                    label=body.label,
                )
            except ValueError as exc:
                operational_log(
                    logger,
                    logging.WARNING,
                    "shock.rejected",
                    run_id=world.gateway.run_id,
                    tick=store.tick,
                    kind=body.kind,
                    trigger_type=body.trigger_type,
                    reason="invalid_fields",
                )
                return JSONResponse({"error": str(exc)[:300]}, status_code=400)
            controller.projection_cache.clear()
            operational_log(
                logger,
                logging.INFO,
                "shock.scheduled",
                run_id=world.gateway.run_id,
                tick=store.tick,
                shock_id=sid,
                kind=body.kind,
                trigger_type=body.trigger_type,
            )
            return {"shock_id": sid, "scheduled": True}

    @app.post("/api/report")
    async def generate_report():
        path = await controller.generate_report()
        operational_log(
            logger,
            logging.INFO,
            "report.generated",
            run_id=world.gateway.run_id,
            tick=store.tick,
            path=path,
        )
        if hosted_safe:
            return {"artifact": _report_artifact_metadata(path, store.tick)}
        return {"path": path, "url": f"/reports/{Path(path).name}"}

    @app.websocket("/ws")
    async def websocket_endpoint(ws: WebSocket):
        origin = ws.headers.get("origin")
        allowed_origins = set(world.config.get("server", {}).get("allowed_origins", []))
        if origin is not None and origin not in allowed_origins and not _same_origin(ws, origin):
            operational_log(
                logger,
                logging.WARNING,
                "websocket.origin_denied",
                run_id=world.gateway.run_id,
            )
            await ws.close(code=1008)
            return
        await hub.connect(ws)
        try:
            await ws.send_text(
                json.dumps(controller.tick_payload(store.tick, {"tick": store.tick}))
            )
            if int(getattr(world, "engine_semantics_version", 1)) >= 8:
                from server.projections.transport import hello_message

                await ws.send_text(json.dumps(hello_message(store, status=world.status)))
            while True:
                raw = await ws.receive_text()
                if int(getattr(world, "engine_semantics_version", 1)) < 8:
                    continue
                try:
                    request = json.loads(raw)
                except (json.JSONDecodeError, TypeError):
                    continue
                if not isinstance(request, dict) or request.get("type") != "hello":
                    continue
                from server.projections.transport import recovery_messages

                try:
                    after_cursor = int(request.get("event_cursor", 0))
                except (TypeError, ValueError):
                    await ws.send_text(json.dumps({"type": "error", "code": "invalid_cursor"}))
                    continue
                for message in recovery_messages(store, after_cursor=after_cursor):
                    await ws.send_text(json.dumps(message))
        except WebSocketDisconnect:
            hub.disconnect(ws)
        except Exception as exc:
            operational_log(
                logger,
                logging.WARNING,
                "websocket.failed",
                run_id=world.gateway.run_id,
                error_type=type(exc).__name__,
                error=str(exc),
            )
            hub.disconnect(ws)

    if not hosted_safe:
        _install_local_static_routes(app, world)


def _install_local_static_routes(app: FastAPI, world: Any) -> None:
    @app.middleware("http")
    async def sandbox_generated_reports(request: Request, call_next):
        response = await call_next(request)
        if request.url.path == "/reports" or request.url.path.startswith("/reports/"):
            response.headers["Content-Security-Policy"] = "sandbox"
            response.headers["X-Content-Type-Options"] = "nosniff"
        return response

    static_dir = Path(__file__).parent / "static"
    if static_dir.exists():

        @app.get("/")
        @app.get("/observatory", include_in_schema=False)
        @app.get("/runs/{run_id}", include_in_schema=False)
        @app.get("/runs/{run_id}/{workspace_path:path}", include_in_schema=False)
        @app.get("/commons", include_in_schema=False)
        @app.get("/commons/{workspace_path:path}", include_in_schema=False)
        def index(
            request: Request,
            run_id: Optional[str] = None,
            workspace_path: Optional[str] = None,
        ):
            no_cache_headers = {"Cache-Control": "no-cache, no-store, must-revalidate"}
            semantics_version = int(
                getattr(getattr(world, "economy", None), "engine_semantics_version", 0) or 0
            )
            clean_path = (workspace_path or "").strip("/")

            def _safe_positive_int(raw: str) -> Optional[int]:
                if not raw or len(raw) > 18 or not (raw.isascii() and raw.isdigit()):
                    return None
                val = int(raw)
                return val if val > 0 else None

            tick_param = (request.query_params.get("tick") or "").strip()
            fork_param = (request.query_params.get("fork") or "").strip()
            world_only_params = (
                "firm",
                "place",
                "project",
                "household",
                "institution",
                "event",
                "deltaOverlay",
                "diffBase",
                "diffBranch",
                "diffTick",
                "cityType",
                "cityEntity",
            )
            has_scoped_view = (
                (bool(tick_param) and tick_param != "live")
                or bool(fork_param)
                or any((request.query_params.get(k) or "").strip() for k in world_only_params)
            )
            if semantics_version >= 29 and run_id and not has_scoped_view:
                agent_id = _safe_positive_int((request.query_params.get("agent") or "").strip())
                agent_qs = f"?agent={agent_id}" if agent_id is not None else ""
                if clean_path in ("world", "live-city"):
                    return RedirectResponse(
                        url=f"/runs/{quote(run_id, safe='')}/civilization{agent_qs}",
                        status_code=307,
                        headers=no_cache_headers,
                    )
                if clean_path == "people" or clean_path.startswith("people/"):
                    parts = clean_path.split("/")
                    path_agent_id = (
                        _safe_positive_int(parts[1].strip()) if len(parts) == 2 else None
                    )
                    resolved_agent_qs = (
                        f"?agent={path_agent_id}" if path_agent_id is not None else agent_qs
                    )
                    return RedirectResponse(
                        url=f"/runs/{quote(run_id, safe='')}/civilization{resolved_agent_qs}",
                        status_code=307,
                        headers=no_cache_headers,
                    )
            return FileResponse(str(static_dir / "index.html"), headers=no_cache_headers)

        app.mount("/static", StaticFiles(directory=str(static_dir)), name="static")
    reports_dir = Path(str(world.config.get("report_dir", "reports/out")))
    reports_dir.mkdir(parents=True, exist_ok=True)
    app.mount("/reports", StaticFiles(directory=str(reports_dir)), name="reports")
