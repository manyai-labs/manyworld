"""Fail-closed HTTP composition for R22 hosted operation.

The simulation's existing FastAPI application is deliberately *not* exposed as
the public hosted application.  This module wires middleware, exception
handlers, shared app context, and delegates route registration to focused
route modules (`routes_auth`, `routes_external`, `routes_runs`, `routes_oauth`).
"""
from __future__ import annotations

import asyncio
from datetime import datetime
import time
from typing import Any, Awaitable, Callable, Mapping
from uuid import UUID

from fastapi import FastAPI, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from prometheus_client import CollectorRegistry

from hosted.metrics import _HostedMetrics, _SupervisorWorkerCollector
from hosted.routes_auth import install_auth_routes
from hosted.routes_external import install_external_agent_routes
from hosted.routes_oauth import install_oauth_and_protocol_routes
from hosted.routes_runs import install_run_routes
from hosted.schemas import (
    HostedAgentConnectionBody,
    HostedAgentConnectionUpdateBody,
    HostedAgentCredentialBody,
    HostedAgentPolicyBody,
    HostedOAuthAuthorizeBody,
    HostedOAuthClientRegistrationBody,
    InviteBody,
    InviteRegistrationBody,
    LoginBody,
    MemberUpdateBody,
    Principal,
    RevokeInviteBody,
    RunControlBody,
    RunCreateBody,
    RunUpdateBody,
    TenantAuthService,
)
from hosted.security import SecurityValidationError
from hosted.web_helpers import (
    ACTIVE_MEMBERSHIP,
    CSRF_HEADER_NAME,
    DEFAULT_READINESS_TIMEOUT_SECONDS,
    EXTERNAL_MUTATION_LOCK_COUNT,
    HostedAppContext,
    MAX_CONCURRENT_EXTERNAL_REQUESTS,
    MAX_CONCURRENT_WORLD_READS,
    MAX_PROXY_QUERY_BYTES,
    MAX_PROXY_QUERY_FIELDS,
    MAX_PROXY_RESPONSE_BYTES,
    MAX_REQUEST_BODY_BYTES,
    POLICY_CONTENT_SECURITY,
    ROLE_ADMIN,
    ROLE_AGENT_OWNER,
    ROLE_OBSERVER,
    _ProxyResponseLimitExceeded,
    _RequestBodyLimitMiddleware,
    _SAFE_SPECTATOR_PATHS,
    _SAFE_WORLD_PATHS,
    _SanitizingSocket,
    _external_connection_id_from_credential,
    _generic_error,
    _hash_external_credential,
    _invoke,
    _invoke_world,
    _oauth_redirect_uris,
    _public_external_agent,
    _public_membership,
    _public_run,
    _reject_cross_site_session_start,
    _safe_external_agent_path,
    _safe_spectator_path,
    _safe_world_path,
    _utc_now,
    logger,
    sanitize_public_payload,
)
from server.request_limits import (
    AuthRegisterLimitMiddleware,
    AuthSignupLimitMiddleware,
    ExternalConnectionLimitMiddleware,
    ExternalProtocolLimitMiddleware,
    LoginRateLimitMiddleware,
    OAuthRegistrationLimitMiddleware,
    SpectatorRateLimitMiddleware,
    parse_trusted_proxies,
)


def _bounded_world_response(run_app: Any) -> Any:
    """Cap ASGI response bytes before the in-process transport buffers them."""
    async def bounded(scope: Any, receive: Any, send: Any) -> None:
        total = 0

        async def capped_send(message: Any) -> None:
            nonlocal total
            if message["type"] == "http.response.body":
                total += len(message.get("body", b""))
                if total > MAX_PROXY_RESPONSE_BYTES:
                    raise _ProxyResponseLimitExceeded("upstream response exceeded byte limit")
            await send(message)

        await run_app(scope, receive, capped_send)

    return bounded


def create_hosted_app(
    *,
    catalog: Any,
    auth: TenantAuthService,
    supervisor: Any,
    clock: Callable[[], datetime] = _utc_now,
    readiness_checks: Mapping[str, Callable[[], Any]] | None = None,
    metrics_registry: CollectorRegistry | None = None,
    readiness_timeout_seconds: float = DEFAULT_READINESS_TIMEOUT_SECONDS,
    lifespan: Any = None,
    public_base_url: str | None = None,
    trusted_proxies: Any = (),
    spectator: Any = None,
) -> FastAPI:
    """Build the authenticated R22 hosted API from injected service boundaries."""

    if catalog is None or auth is None or supervisor is None:
        raise ValueError("catalog, auth, and supervisor are required")
    if not (0.01 <= float(readiness_timeout_seconds) <= 30.0):
        raise ValueError("readiness_timeout_seconds must be between 0.01 and 30")
    configured_public_base = (
        str(public_base_url).strip().rstrip("/")
        if public_base_url is not None and str(public_base_url).strip()
        else None
    )
    trusted_proxy_networks = parse_trusted_proxies(trusted_proxies)

    registry = metrics_registry or CollectorRegistry(auto_describe=True)
    metrics = _HostedMetrics(registry)
    if callable(getattr(supervisor, "worker_metrics_snapshot", None)):
        registry.register(_SupervisorWorkerCollector(supervisor))
    checks = dict(readiness_checks or {})
    app = FastAPI(
        title="Manyworld Hosted Control Plane",
        version="2",
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
        lifespan=lifespan,
    )
    app.state.catalog = catalog
    app.state.auth = auth
    app.state.supervisor = supervisor
    app.state.metrics_registry = registry
    app.state.world_proxy_slots = asyncio.Semaphore(MAX_CONCURRENT_WORLD_READS)
    app.state.external_proxy_slots = asyncio.Semaphore(MAX_CONCURRENT_EXTERNAL_REQUESTS)
    app.state.external_mutation_locks = tuple(
        asyncio.Lock() for _ in range(EXTERNAL_MUTATION_LOCK_COUNT)
    )
    app.state.readiness_tasks = {}

    spectator_enabled = bool(spectator is not None and getattr(spectator, "enabled", False))
    spectator_tenant_id = UUID(str(spectator.tenant_id)) if spectator_enabled else None
    spectator_run_id = UUID(str(spectator.run_id)) if spectator_enabled else None
    spectator_title = (
        str(getattr(spectator, "season_title", "AgentsCity Live Season"))
        if spectator_enabled
        else ""
    )
    spectator_cache_max_age = (
        int(getattr(spectator, "cache_max_age_seconds", 10)) if spectator_enabled else 0
    )
    spectator_unlimited_agents = bool(
        spectator_enabled and getattr(spectator, "unlimited_external_agents", False)
    )
    spectator_max_agents = (
        None
        if spectator_unlimited_agents
        else (getattr(spectator, "max_external_agents_per_season", None) if spectator_enabled else None)
    )
    spectator_unseal_lag_ticks = (
        getattr(spectator, "unseal_lag_ticks", None) if spectator_enabled else None
    )
    spectator_public_signup_enabled = bool(
        spectator_enabled and getattr(spectator, "public_signup_enabled", False)
    )
    raw_per_user = (
        getattr(spectator, "max_external_agents_per_user", None)
        if spectator_enabled
        else None
    )
    spectator_max_agents_per_user = (
        None
        if spectator_unlimited_agents
        else (
            int(raw_per_user)
            if raw_per_user is not None
            else (2 if spectator_public_signup_enabled else None)
        )
    )

    ctx = HostedAppContext(
        app=app,
        catalog=catalog,
        auth=auth,
        supervisor=supervisor,
        clock=clock,
        metrics=metrics,
        registry=registry,
        readiness_checks=checks,
        readiness_timeout_seconds=readiness_timeout_seconds,
        configured_public_base=configured_public_base,
        trusted_proxy_networks=trusted_proxy_networks,
        spectator_enabled=spectator_enabled,
        spectator_tenant_id=spectator_tenant_id,
        spectator_run_id=spectator_run_id,
        spectator_title=spectator_title,
        spectator_cache_max_age=spectator_cache_max_age,
        spectator_max_agents=spectator_max_agents,
        spectator_unseal_lag_ticks=spectator_unseal_lag_ticks,
        spectator_public_signup_enabled=spectator_public_signup_enabled,
        spectator_max_agents_per_user=spectator_max_agents_per_user,
        spectator_unlimited_agents=spectator_unlimited_agents,
        max_proxy_response_bytes=lambda: MAX_PROXY_RESPONSE_BYTES,
        bounded_world_response=lambda run_app: _bounded_world_response(run_app),
    )

    app.add_middleware(_RequestBodyLimitMiddleware, max_bytes=MAX_REQUEST_BODY_BYTES)
    if spectator_enabled:
        app.add_middleware(
            SpectatorRateLimitMiddleware,
            global_limit=int(getattr(spectator, "global_rate_limit_per_minute", 1_200)),
            client_limit=int(getattr(spectator, "rate_limit_per_minute", 120)),
            window_seconds=60,
            trusted_proxies=trusted_proxy_networks,
        )
    app.add_middleware(
        ExternalProtocolLimitMiddleware,
        trusted_proxies=trusted_proxy_networks,
    )
    app.add_middleware(
        ExternalConnectionLimitMiddleware,
        trusted_proxies=trusted_proxy_networks,
    )
    app.add_middleware(
        OAuthRegistrationLimitMiddleware,
        trusted_proxies=trusted_proxy_networks,
    )
    app.add_middleware(
        AuthRegisterLimitMiddleware,
        trusted_proxies=trusted_proxy_networks,
    )
    if spectator_public_signup_enabled:
        app.add_middleware(
            AuthSignupLimitMiddleware,
            trusted_proxies=trusted_proxy_networks,
        )
    app.add_middleware(
        LoginRateLimitMiddleware,
        trusted_proxies=trusted_proxy_networks,
    )

    @app.exception_handler(RequestValidationError)
    async def validation_error(_request: Request, _exc: RequestValidationError) -> JSONResponse:
        # Pydantic error input can contain a submitted credential. Never reflect it.
        return JSONResponse(status_code=422, content={"detail": {"code": "invalid_request"}})

    @app.exception_handler(SecurityValidationError)
    async def security_validation_error(_request: Request, _exc: SecurityValidationError) -> JSONResponse:
        return JSONResponse(status_code=400, content={"detail": {"code": "invalid_request"}})

    @app.exception_handler(Exception)
    async def unhandled_error(_request: Request, _exc: Exception) -> JSONResponse:
        ctx.log_error("hosted.app.unhandled_error", request=_request, exc=_exc)
        return JSONResponse(status_code=503, content={"detail": {"code": "service_unavailable"}})

    @app.middleware("http")
    async def hosted_policy_headers(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        started = time.perf_counter()
        response = await call_next(request)
        route = request.scope.get("route")
        route_label = getattr(route, "path", "unmatched")
        if not isinstance(route_label, str) or not route_label.startswith("/"):
            route_label = "unmatched"
        status = str(response.status_code)
        metrics.requests.labels(request.method, route_label, status).inc()
        metrics.latency.labels(request.method, route_label).observe(time.perf_counter() - started)
        response.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
        if "Content-Security-Policy" not in response.headers:
            response.headers["Content-Security-Policy"] = POLICY_CONTENT_SECURITY
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=()"
        is_public_spectator_ok = (
            spectator_enabled
            and request.method in {"GET", "HEAD"}
            and request.url.path.startswith("/api/v2/public/")
            and response.status_code == 200
            and "cache-control" in response.headers
            and response.headers["cache-control"].startswith("public,")
        )
        is_immutable_static_asset = (
            request.method in {"GET", "HEAD"}
            and request.url.path.startswith("/static/assets/")
            and response.status_code == 200
        )
        if is_immutable_static_asset:
            response.headers["Cache-Control"] = "public, max-age=31536000, immutable"
        elif not is_public_spectator_ok:
            response.headers["Cache-Control"] = "no-store"
        return response

    install_auth_routes(app, ctx)
    install_external_agent_routes(app, ctx)
    install_run_routes(app, ctx)
    install_oauth_and_protocol_routes(app, ctx)

    return app


# Conventional alias for deployment entrypoints.
create_app = create_hosted_app


__all__ = [
    "ACTIVE_MEMBERSHIP",
    "CSRF_HEADER_NAME",
    "DEFAULT_READINESS_TIMEOUT_SECONDS",
    "EXTERNAL_MUTATION_LOCK_COUNT",
    "HostedAgentConnectionBody",
    "HostedAgentConnectionUpdateBody",
    "HostedAgentCredentialBody",
    "HostedAgentPolicyBody",
    "HostedOAuthAuthorizeBody",
    "HostedOAuthClientRegistrationBody",
    "InviteBody",
    "InviteRegistrationBody",
    "LoginBody",
    "MAX_CONCURRENT_EXTERNAL_REQUESTS",
    "MAX_CONCURRENT_WORLD_READS",
    "MAX_PROXY_QUERY_BYTES",
    "MAX_PROXY_QUERY_FIELDS",
    "MAX_PROXY_RESPONSE_BYTES",
    "MAX_REQUEST_BODY_BYTES",
    "MemberUpdateBody",
    "POLICY_CONTENT_SECURITY",
    "Principal",
    "ROLE_ADMIN",
    "ROLE_AGENT_OWNER",
    "ROLE_OBSERVER",
    "RevokeInviteBody",
    "RunControlBody",
    "RunCreateBody",
    "RunUpdateBody",
    "TenantAuthService",
    "_ProxyResponseLimitExceeded",
    "_RequestBodyLimitMiddleware",
    "_SAFE_SPECTATOR_PATHS",
    "_SAFE_WORLD_PATHS",
    "_SanitizingSocket",
    "_bounded_world_response",
    "_external_connection_id_from_credential",
    "_generic_error",
    "_hash_external_credential",
    "_invoke",
    "_invoke_world",
    "_oauth_redirect_uris",
    "_public_external_agent",
    "_public_membership",
    "_public_run",
    "_reject_cross_site_session_start",
    "_safe_external_agent_path",
    "_safe_spectator_path",
    "_safe_world_path",
    "_utc_now",
    "create_app",
    "create_hosted_app",
    "logger",
    "sanitize_public_payload",
]
