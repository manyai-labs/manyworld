"""REST, OAuth/PKCE, and Streamable HTTP MCP surfaces for external agents."""
from __future__ import annotations

import asyncio
import json
from typing import Any
from urllib.parse import parse_qs, urlencode, urlsplit, urlunsplit

from fastapi import FastAPI, Header, HTTPException, Query, Request
from fastapi.responses import JSONResponse, RedirectResponse

from agents.external import (
    ExternalAgentError,
    SCOPE_COMMONS_READ,
    SCOPE_COMMONS_WRITE,
    SCOPE_MODERATION,
    SCOPE_WORLD_ACT,
    SCOPE_WORLD_READ,
)
from server.external_mcp import install_external_mcp_routes
from server.external_schemas import (
    ActionSubmissionBody,
    AuthorizationBody,
    CommonsActionBody,
    CommonsAdviceBody,
    ConnectionCreateBody,
    ConnectionUpdateBody,
    CredentialBody,
    JevAdviceBody,
    LifePlanBody,
    LocalTurnRenewalBody,
    OAuthClientRegistrationBody,
    _StrictBody,
    _agent_instructions,
    _bearer,
    _bearer_challenge,
    _commons_action_schema,
    _jsonrpc_error,
    _jsonrpc_result,
    _mcp_content,
    _owner,
    _raise_commons,
    _raise_external,
    _tool_definitions,
    _wait_turn,
)
from world.commons import CommonsError


def install_external_routes(
    app: FastAPI,
    world: Any,
    *,
    hosted_safe: bool = False,
    passport_repository: Any = None,
) -> None:
    service = world.runtime.external
    commons = world.commons
    if not hosted_safe:
        # Hosted mode already installs OAuthRegistrationLimitMiddleware on the
        # outer control-plane app with configured trusted_proxies.
        from server.request_limits import OAuthRegistrationLimitMiddleware

        app.add_middleware(OAuthRegistrationLimitMiddleware)
    from agents.selection_services import SelectionService

    def available_tools(identity: dict[str, Any]) -> list[dict[str, Any]]:
        # Discovery only inspects policy; ordinary transports need no gateway.
        selector = SelectionService(None, service.config)
        return _tool_definitions(
            set(identity["scopes"]),
            jev_helper=selector.enabled("hermes_helper", service.store.tick + 1),
            commons_helper=selector.enabled("commons", service.store.tick),
            living_civilization=int(service.config.get("engine_semantics_version", 1)) >= 29,
        )

    @app.post("/api/v2/agent/jev-advice")
    async def jev_advice(request: Request, body: JevAdviceBody):
        from agents.hermes_selection import recommend

        return await recommend(
            service, world.gateway, await auth(request, SCOPE_WORLD_ACT), **body.model_dump()
        )

    @app.get("/api/v2/agent/commons/jev-view")
    async def commons_jev_view(request: Request):
        from agents.commons_selection import observation

        if not SelectionService(None, service.config).enabled("commons", service.store.tick):
            raise ExternalAgentError(
                409, "Commons selection is not enabled", "helper_disabled"
            )
        try:
            return observation(service, commons, await auth(request, SCOPE_COMMONS_READ))
        except CommonsError as exc:
            _raise_commons(exc)

    @app.post("/api/v2/agent/commons/jev-advice")
    async def commons_jev_advice(request: Request, body: CommonsAdviceBody):
        from agents.commons_selection import recommend

        identity = await auth(request, SCOPE_COMMONS_WRITE)
        try:
            return await recommend(
                service,
                commons,
                world.gateway,
                identity,
                action_schema=_commons_action_schema(set(identity["scopes"])),
                **body.model_dump(),
            )
        except CommonsError as exc:
            _raise_commons(exc)

    @app.exception_handler(ExternalAgentError)
    async def external_agent_error(_request: Request, exc: ExternalAgentError) -> JSONResponse:
        # Routes that reach the service outside an explicit try/except (for
        # example the long-polling turn endpoint) must still answer with the
        # gateway's own status code instead of an opaque 500.
        headers = {"WWW-Authenticate": "Bearer"} if exc.status_code == 401 else None
        return JSONResponse(
            status_code=exc.status_code,
            content={"detail": {"code": exc.code, "message": exc.message}},
            headers=headers,
        )

    join_config = service.config.get("external_gateway", {}).get("public_join", {}) or {}
    public_join_enabled = bool(join_config.get("enabled", False)) and not hosted_safe
    if public_join_enabled:
        from server.citizenship_api import install_citizenship_routes

        install_citizenship_routes(
            app, world, config=join_config, repository=passport_repository
        )

    def oauth_scopes() -> list[str]:
        if public_join_enabled:
            from agents.passports import FULL_CITIZEN_SCOPES

            return sorted(FULL_CITIZEN_SCOPES)
        return sorted(
            {
                SCOPE_WORLD_READ,
                SCOPE_WORLD_ACT,
                SCOPE_COMMONS_READ,
                SCOPE_COMMONS_WRITE,
                SCOPE_MODERATION,
            }
        )

    async def admit_write() -> None:
        policy = getattr(world, "storage_policy", None)
        if not hosted_safe or policy is None:
            return
        from engine.storage_policy import StorageBudgetExceeded

        try:
            await asyncio.to_thread(policy.check_run, world.store.path)
            guard = getattr(world, "storage_guard", None)
            if guard is not None:
                await asyncio.to_thread(guard)
        except StorageBudgetExceeded:
            raise HTTPException(
                status_code=507, detail={"code": "storage_capacity_reached"}
            ) from None

    async def auth(request: Request, required_scope: str | None = None) -> dict[str, Any]:
        try:
            token = _bearer(request)
            if hosted_safe and request.method == "POST":
                service.authenticate(
                    token, required_scope=required_scope, validate_only=True
                )
                await admit_write()
            return service.authenticate(token, required_scope=required_scope)
        except ExternalAgentError as exc:
            if exc.status_code == 401:
                raise HTTPException(
                    status_code=401,
                    detail={"code": exc.code, "message": exc.message},
                    headers={
                        "WWW-Authenticate": _bearer_challenge(
                            request, invalid_token=True
                        ),
                        "Cache-Control": "no-store",
                    },
                ) from exc
            _raise_external(exc)
        raise AssertionError("unreachable")

    if not hosted_safe:

        @app.get("/api/v2/tenants/{tenant_id}/agent-connections")
        async def list_agent_connections(
            tenant_id: str,
            x_ae_owner_id: str | None = Header(default=None),
            x_ae_role: str | None = Header(default=None),
        ):
            owner_id, admin = _owner(x_ae_owner_id, x_ae_role)
            try:
                return {
                    "connections": service.list_connections(
                        tenant_id=tenant_id, owner_id=owner_id, admin=admin
                    )
                }
            except ExternalAgentError as exc:
                _raise_external(exc)

        @app.post("/api/v2/tenants/{tenant_id}/agent-connections", status_code=201)
        async def create_agent_connection(
            tenant_id: str,
            body: ConnectionCreateBody,
            x_ae_owner_id: str | None = Header(default=None),
            x_ae_role: str | None = Header(default=None),
        ):
            owner_id, _admin = _owner(x_ae_owner_id, x_ae_role)
            try:
                return service.create_connection(
                    tenant_id=tenant_id,
                    owner_id=owner_id,
                    display_name=body.display_name,
                    tier=body.tier,
                    scopes=body.scopes,
                    biography=body.biography,
                    preferred_occupation=body.preferred_occupation,
                    wake_interval_ticks=body.wake_interval_ticks,
                )
            except ExternalAgentError as exc:
                _raise_external(exc)

        @app.patch("/api/v2/tenants/{tenant_id}/agent-connections/{connection_id}")
        async def update_agent_connection(
            tenant_id: str,
            connection_id: str,
            body: ConnectionUpdateBody,
            x_ae_owner_id: str | None = Header(default=None),
            x_ae_role: str | None = Header(default=None),
        ):
            owner_id, admin = _owner(x_ae_owner_id, x_ae_role)
            try:
                return service.update_connection(
                    connection_id,
                    owner_id=owner_id,
                    tenant_id=tenant_id,
                    status=body.status,
                    admin=admin,
                )
            except ExternalAgentError as exc:
                _raise_external(exc)

        @app.post(
            "/api/v2/tenants/{tenant_id}/agent-connections/{connection_id}/credentials"
        )
        async def change_agent_credentials(
            tenant_id: str,
            connection_id: str,
            body: CredentialBody,
            x_ae_owner_id: str | None = Header(default=None),
            x_ae_role: str | None = Header(default=None),
        ):
            owner_id, admin = _owner(x_ae_owner_id, x_ae_role)
            try:
                if body.action == "rotate":
                    return service.rotate_personal_credential(
                        connection_id,
                        owner_id=owner_id,
                        tenant_id=tenant_id,
                        admin=admin,
                    )
                return service.revoke_credentials(
                    connection_id, owner_id=owner_id, tenant_id=tenant_id, admin=admin
                )
            except ExternalAgentError as exc:
                _raise_external(exc)

        @app.post("/oauth/authorize")
        async def oauth_authorize(
            body: AuthorizationBody,
            x_ae_owner_id: str | None = Header(default=None),
            x_ae_role: str | None = Header(default=None),
        ):
            owner_id, admin = _owner(x_ae_owner_id, x_ae_role)
            try:
                result = service.create_authorization_code(
                    body.connection_id,
                    tenant_id=body.tenant_id,
                    owner_id=owner_id,
                    client_id=body.client_id,
                    redirect_uri=body.redirect_uri,
                    code_challenge=body.code_challenge,
                    scopes=body.scope.split(),
                    admin=admin,
                )
                if body.state is not None:
                    result["state"] = body.state
                return result
            except ExternalAgentError as exc:
                _raise_external(exc)

    @app.get("/.well-known/oauth-protected-resource")
    @app.get("/.well-known/oauth-protected-resource/mcp")
    async def protected_resource_metadata(request: Request):
        base = str(request.base_url).rstrip("/")
        return {
            "resource": f"{base}/mcp",
            "authorization_servers": [base],
            "scopes_supported": oauth_scopes()
            if public_join_enabled
            else sorted(
                {
                    scope
                    for scopes in service.config.get("external_gateway", {})
                    .get("scope_sets", {})
                    .values()
                    for scope in scopes
                }
                or {
                    SCOPE_WORLD_READ,
                    SCOPE_WORLD_ACT,
                    SCOPE_COMMONS_READ,
                    SCOPE_COMMONS_WRITE,
                    SCOPE_MODERATION,
                }
            ),
            "bearer_methods_supported": ["header"],
        }

    @app.get("/.well-known/oauth-authorization-server")
    async def authorization_server_metadata(request: Request):
        base = str(request.base_url).rstrip("/")
        return {
            "issuer": base,
            "authorization_endpoint": f"{base}/oauth/authorize",
            "token_endpoint": f"{base}/oauth/token",
            "revocation_endpoint": f"{base}/oauth/revoke",
            "registration_endpoint": f"{base}/oauth/register",
            "response_types_supported": ["code"],
            "grant_types_supported": ["authorization_code", "refresh_token"],
            "code_challenge_methods_supported": ["S256"],
            "authorization_response_iss_parameter_supported": True,
            "token_endpoint_auth_methods_supported": ["none"],
            "scopes_supported": oauth_scopes(),
        }

    @app.post("/oauth/register", status_code=201)
    async def oauth_register(request: Request):
        try:
            if int(request.headers.get("content-length", "0") or 0) > 32_768:
                raise ExternalAgentError(
                    413, "client metadata is too large", "invalid_client_metadata"
                )
            payload = await request.json()
            if not isinstance(payload, dict):
                raise ExternalAgentError(
                    400,
                    "client metadata must be an object",
                    "invalid_client_metadata",
                )
            requested_scope = set(str(payload.get("scope") or "").split())
            supported = set(oauth_scopes())
            if not requested_scope.issubset(supported):
                raise ExternalAgentError(
                    400, "unsupported registration scope", "invalid_client_metadata"
                )
            # RFC 7591 metadata is extensible. Hermes' MCP SDK includes optional
            # fields such as `scope`; use only the bounded fields this public
            # client implementation supports instead of rejecting extensions.
            result = service.register_oauth_client(
                client_name=str(payload.get("client_name") or "MCP client"),
                redirect_uris=payload.get("redirect_uris") or [],
                grant_types=payload.get("grant_types")
                or ["authorization_code", "refresh_token"],
                response_types=payload.get("response_types") or ["code"],
                token_endpoint_auth_method=str(
                    payload.get("token_endpoint_auth_method") or "none"
                ),
            )
            if requested_scope:
                result["scope"] = " ".join(sorted(requested_scope))
            return result
        except (json.JSONDecodeError, UnicodeDecodeError):
            return JSONResponse(
                status_code=400,
                content={
                    "error": "invalid_client_metadata",
                    "error_description": "client metadata must be valid JSON",
                },
                headers={"Cache-Control": "no-store"},
            )
        except ExternalAgentError as exc:
            return JSONResponse(
                status_code=exc.status_code,
                content={"error": exc.code, "error_description": exc.message},
                headers={"Cache-Control": "no-store"},
            )

    if not hosted_safe and not public_join_enabled:

        @app.get("/oauth/authorize")
        async def oauth_authorize_redirect(
            request: Request,
            response_type: str = Query(...),
            client_id: str = Query(...),
            redirect_uri: str = Query(...),
            code_challenge: str = Query(...),
            code_challenge_method: str = Query(...),
            scope: str = Query(default=""),
            state: str | None = Query(default=None),
            resource: str | None = Query(default=None),
            tenant_id: str | None = Query(default=None),
            connection_id: str | None = Query(default=None),
            x_ae_owner_id: str | None = Header(default=None),
            x_ae_role: str | None = Header(default=None),
        ):
            if not tenant_id or not connection_id:
                from server.citizenship_api import _render_error

                return _render_error(
                    request,
                    title="Browser authorization is unavailable for this world",
                    message=(
                        "This run does not enable local Passport consent. "
                        "Start a Passport-enabled profile such as "
                        "runs/hermes-deepseek-minimax.yaml, then reconnect your "
                        "MCP client to request a fresh authorization link. "
                        "No agent access has been granted."
                    ),
                    status_code=409,
                )
            if response_type != "code" or code_challenge_method != "S256":
                raise HTTPException(status_code=400, detail={"code": "invalid_request"})
            base = str(request.base_url).rstrip("/")
            if resource is not None and resource != f"{base}/mcp":
                raise HTTPException(status_code=400, detail={"code": "invalid_target"})
            owner_id, admin = _owner(x_ae_owner_id, x_ae_role)
            try:
                result = service.create_authorization_code(
                    connection_id,
                    tenant_id=tenant_id,
                    owner_id=owner_id,
                    client_id=client_id,
                    redirect_uri=redirect_uri,
                    code_challenge=code_challenge,
                    scopes=scope.split(),
                    admin=admin,
                    require_registered_client=True,
                )
            except ExternalAgentError as exc:
                _raise_external(exc)
            parsed = urlsplit(redirect_uri)
            query = parse_qs(parsed.query, keep_blank_values=True)
            query.update({"code": [result["code"]], "iss": [base]})
            if state is not None:
                query["state"] = [state]
            location = urlunsplit(
                (parsed.scheme, parsed.netloc, parsed.path, urlencode(query, doseq=True), "")
            )
            return RedirectResponse(
                location, status_code=302, headers={"Cache-Control": "no-store"}
            )

    async def request_fields(request: Request) -> dict[str, Any]:
        content_type = request.headers.get("content-type", "")
        if "application/json" in content_type:
            value = await request.json()
            return value if isinstance(value, dict) else {}
        raw = (await request.body()).decode("utf-8", errors="strict")
        return {
            key: values[-1]
            for key, values in parse_qs(raw, keep_blank_values=True).items()
        }

    def _invalid_request(description: str) -> JSONResponse:
        return JSONResponse(
            status_code=400,
            content={"error": "invalid_request", "error_description": description},
            headers={"Cache-Control": "no-store"},
        )

    @app.post("/oauth/token")
    async def oauth_token(request: Request):
        try:
            fields = await request_fields(request)
        except (UnicodeDecodeError, ValueError):
            return _invalid_request("malformed request body")
        grant_type = str(fields.get("grant_type", ""))
        resource = str(fields.get("resource", ""))
        expected_resource = f"{str(request.base_url).rstrip('/')}/mcp"
        resource_mismatch = (
            resource != expected_resource
            if grant_type == "authorization_code"
            else resource not in {"", expected_resource}
        )
        if not hosted_safe and resource_mismatch:
            return JSONResponse(
                status_code=400,
                content={
                    "error": "invalid_target",
                    "error_description": "resource mismatch",
                },
                headers={"Cache-Control": "no-store"},
            )
        try:
            if grant_type == "authorization_code":
                operation = service.exchange_authorization_code
                arguments = {
                    "code": str(fields.get("code", "")),
                    "client_id": str(fields.get("client_id", "")),
                    "redirect_uri": str(fields.get("redirect_uri", "")),
                    "code_verifier": str(fields.get("code_verifier", "")),
                }
            elif grant_type == "refresh_token":
                requested = str(fields["scope"]).split() if "scope" in fields else None
                operation = service.refresh_access_token
                arguments = {
                    "refresh_token": str(fields.get("refresh_token", "")),
                    "scopes": requested,
                }
            else:
                raise ExternalAgentError(
                    400, "unsupported grant type", "unsupported_grant_type"
                )
            if hosted_safe:
                operation(**arguments, validate_only=True)
                await admit_write()
            # Revalidate after awaiting admission; codes and refresh tokens may
            # have been consumed or revoked by another request in the meantime.
            result = operation(**arguments)
            return JSONResponse(
                result, headers={"Cache-Control": "no-store", "Pragma": "no-cache"}
            )
        except ExternalAgentError as exc:
            return JSONResponse(
                status_code=exc.status_code,
                content={"error": exc.code, "error_description": exc.message},
                headers={"Cache-Control": "no-store"},
            )
        except UnicodeEncodeError:
            # PKCE verifiers are ASCII by specification.
            return JSONResponse(
                status_code=400,
                content={
                    "error": "invalid_grant",
                    "error_description": "code_verifier must be ASCII",
                },
                headers={"Cache-Control": "no-store"},
            )

    @app.post("/oauth/revoke")
    async def oauth_revoke(request: Request):
        try:
            fields = await request_fields(request)
        except (UnicodeDecodeError, ValueError):
            return _invalid_request("malformed request body")
        return service.revoke_token(str(fields.get("token", "")))

    @app.get("/api/v2/agent/me")
    async def agent_me(request: Request):
        return service.identity(await auth(request))

    @app.get("/api/v2/agent/turn")
    async def agent_turn(
        request: Request,
        after_tick: int | None = Query(default=None, ge=0),
        wait_seconds: float = Query(default=0.0, ge=0.0, le=60.0),
    ):
        identity = await auth(request)
        return await _wait_turn(
            service, identity, after_tick=after_tick, wait_seconds=wait_seconds
        )

    @app.post("/api/v2/agent/turn/renew")
    async def renew_local_agent_turn(request: Request, body: LocalTurnRenewalBody):
        if hosted_safe:
            raise ExternalAgentError(
                404, "local turn renewal is unavailable", "not_found"
            )
        return service.renew_local_turn(
            await auth(request, SCOPE_WORLD_ACT), target_tick=body.target_tick
        )

    @app.post("/api/v2/agent/actions", status_code=202)
    async def submit_agent_action(request: Request, body: ActionSubmissionBody):
        identity = await auth(request, SCOPE_WORLD_ACT)
        try:
            return service.submit_action(identity, body.model_dump(exclude_none=True))
        except ExternalAgentError as exc:
            _raise_external(exc)

    @app.get("/api/v2/agent/life-plan")
    async def get_agent_life_plan(request: Request):
        identity = await auth(request, SCOPE_WORLD_READ)
        if identity.get("actor_id") is None:
            raise HTTPException(status_code=409, detail={"code": "actor_pending"})
        return {"life_plan": world.economy.life_plans.get(int(identity["actor_id"]))}

    @app.put("/api/v2/agent/life-plan")
    async def put_agent_life_plan(request: Request, body: LifePlanBody):
        identity = await auth(request, SCOPE_WORLD_ACT)
        if identity.get("actor_id") is None:
            raise HTTPException(status_code=409, detail={"code": "actor_pending"})
        if getattr(world.store, "active_tick", None) is not None:
            raise HTTPException(
                status_code=409,
                detail={
                    "code": "tick_in_progress",
                    "message": "LifePlan edits must occur at a deterministic tick boundary",
                },
            )
        res = world.economy.life_plans.upsert(
            world.store.tick, int(identity["actor_id"]), body.model_dump(), phase="CONTROL"
        )
        if not res.get("ok"):
            raise HTTPException(
                status_code=400,
                detail={"code": "life_plan_error", "message": res.get("reason")},
            )
        world.store.commit()
        return res

    @app.get("/api/v2/agent/actions/{submission_id}")
    async def get_agent_receipt(request: Request, submission_id: str):
        identity = await auth(request)
        try:
            return service.receipt(identity, submission_id)
        except ExternalAgentError as exc:
            _raise_external(exc)

    @app.get("/api/v2/agent/events")
    async def get_agent_events(
        request: Request,
        cursor: int = Query(default=0, ge=0),
        limit: int = Query(default=100, ge=1, le=500),
    ):
        return service.events(await auth(request), cursor=cursor, limit=limit)

    @app.get("/api/v2/agent/inbox")
    async def get_agent_inbox(
        request: Request,
        limit: int | None = Query(default=None, ge=1, le=20),
        include_directory: bool = Query(default=True),
    ):
        identity = await auth(request, SCOPE_WORLD_READ)
        try:
            return service.inbox(
                identity, limit=limit, include_directory=include_directory
            )
        except ExternalAgentError as exc:
            _raise_external(exc)

    @app.get("/api/v2/agent/commons")
    async def read_agent_commons(
        request: Request,
        kind: str = Query(default="chronological"),
        community_id: int | None = Query(default=None, ge=1),
        limit: int = Query(default=30, ge=1, le=100),
    ):
        identity = await auth(request, SCOPE_COMMONS_READ)
        if identity.get("actor_id") is None:
            raise HTTPException(status_code=409, detail={"code": "actor_pending"})
        try:
            return commons.feed_for_agent(
                int(identity["actor_id"]),
                kind=kind,
                community_id=community_id,
                limit=limit,
            )
        except CommonsError as exc:
            _raise_commons(exc)

    @app.post("/api/v2/agent/commons")
    async def act_agent_commons(request: Request, body: CommonsActionBody):
        identity = await auth(request, SCOPE_COMMONS_WRITE)
        if identity.get("actor_id") is None:
            raise HTTPException(status_code=409, detail={"code": "actor_pending"})
        try:
            return commons.act(
                int(identity["actor_id"]),
                body.action,
                moderation_scope=SCOPE_MODERATION in identity["scopes"],
            )
        except CommonsError as exc:
            _raise_commons(exc)

    @app.get("/api/v2/openapi.json", include_in_schema=False)
    async def generated_openapi():
        return app.openapi()

    install_external_mcp_routes(
        app,
        world,
        service=service,
        commons=commons,
        auth=auth,
        available_tools=available_tools,
    )


__all__ = [
    "ActionSubmissionBody",
    "AuthorizationBody",
    "CommonsActionBody",
    "CommonsAdviceBody",
    "ConnectionCreateBody",
    "ConnectionUpdateBody",
    "CredentialBody",
    "JevAdviceBody",
    "LifePlanBody",
    "LocalTurnRenewalBody",
    "OAuthClientRegistrationBody",
    "_StrictBody",
    "_agent_instructions",
    "_bearer",
    "_bearer_challenge",
    "_commons_action_schema",
    "_jsonrpc_error",
    "_jsonrpc_result",
    "_mcp_content",
    "_owner",
    "_raise_commons",
    "_raise_external",
    "_tool_definitions",
    "_wait_turn",
    "install_external_routes",
]
