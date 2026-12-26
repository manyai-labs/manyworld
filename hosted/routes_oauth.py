"""Hosted OAuth 2.1, MCP, and external-agent REST protocol proxy routes."""
from __future__ import annotations

import asyncio
from dataclasses import asdict
from html import escape
from typing import Any, Mapping
from urllib.parse import parse_qs, urlencode, urlsplit, urlunsplit
from uuid import UUID

import httpx
from fastapi import FastAPI, HTTPException, Query, Request, Response
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse

from agents.external_contract import hash_external_credential
from hosted.auth import AuthFailure
from hosted.schemas import HostedOAuthAuthorizeBody, HostedOAuthClientRegistrationBody
from hosted.security import SecurityValidationError
from hosted.web_helpers import (
    HostedAppContext,
    POLICY_CONTENT_SECURITY,
    ROLE_ADMIN,
    ROLE_AGENT_OWNER,
    _OAUTH_ELIGIBLE_STATUSES,
    _OAUTH_SUPPORTED_SCOPES,
    _PKCE_CHALLENGE_RE,
    _ProxyResponseLimitExceeded,
    _SAFE_CSP_ORIGIN_RE,
    _attribute,
    _authenticated_tenant,
    _csrf_cookie,
    _external_connection_id_from_credential,
    _generic_error,
    _invoke,
    _oauth_redirect_uris,
    _safe_external_agent_path,
    _session_cookie,
    _uuid_attribute,
)
from hosted.worker_client import WorkerResponseTooLarge


async def _oauth_fields(request: Request) -> dict[str, Any]:
    content_type = request.headers.get("content-type", "")
    if "application/json" in content_type:
        value = await request.json()
        return value if isinstance(value, dict) else {}
    raw = (await request.body()).decode("utf-8", errors="strict")
    return {
        key: values[-1]
        for key, values in parse_qs(raw, keep_blank_values=True).items()
    }


def install_oauth_and_protocol_routes(app: FastAPI, ctx: HostedAppContext) -> None:
    """Install hosted OAuth 2.1 metadata/authorization/token, MCP, and agent REST proxy routes."""

    async def proxy_external_protocol(
        request: Request, connection_id: UUID, upstream_path: str
    ) -> Response:
        try:
            record = await _invoke(ctx.catalog.lookup_external_agent_by_id, connection_id)
        except Exception:
            raise _generic_error(503, "service_unavailable") from None
        if record is None or str(_attribute(record, "status", default="")) in {"revoked", "suspended"}:
            raise HTTPException(
                status_code=401,
                detail={"code": "invalid_token"},
                headers={"WWW-Authenticate": "Bearer"},
            )
        record_tenant = _uuid_attribute(record, "tenant_id")
        record_run = _uuid_attribute(record, "run_id")
        authorization = request.headers.get("authorization", "")
        scheme, _, raw_token = authorization.partition(" ")
        normalized_token = raw_token.strip()
        if scheme.lower() == "bearer" and normalized_token.startswith("ae_pat_"):
            verify_pat = getattr(ctx.catalog, "has_active_external_personal_credential", None)
            if callable(verify_pat):
                try:
                    pat_valid = await _invoke(
                        verify_pat,
                        record_tenant,
                        connection_id,
                        token_hash=hash_external_credential(normalized_token),
                    )
                except Exception as exc:
                    ctx.log_error(
                        "hosted.external.pat_verify_failed",
                        request=request,
                        exc=exc,
                        tenant_id=str(record_tenant),
                        connection_id=str(connection_id),
                    )
                    raise _generic_error(503, "service_unavailable") from None
                if not pat_valid:
                    base = ctx.public_base_url(request)
                    raise HTTPException(
                        status_code=401,
                        detail={"code": "invalid_token"},
                        headers={
                            "WWW-Authenticate": (
                                f'Bearer resource_metadata="{base}/.well-known/oauth-protected-resource/mcp"'
                            ),
                        },
                    )
        run_record = await ctx.tenant_run(record_tenant, record_run)
        if str(_attribute(run_record, "status", default="")) in {"stopped", "failed", "archived"}:
            handle = await ctx.run_handle(record_tenant, record_run, load=False)
        else:
            handle = await ctx.run_handle(record_tenant, record_run)
        worker = getattr(handle, "worker", None)
        run_app = getattr(handle, "app", None)
        if worker is None and run_app is None:
            raise _generic_error(503, "service_unavailable")
        raw = await request.body()
        forwarded_headers = {
            name: value
            for name, value in request.headers.items()
            if name.lower() in {"authorization", "accept", "content-type", "mcp-session-id"}
        }
        ext_slots: asyncio.Semaphore = app.state.external_proxy_slots
        max_bytes = ctx.max_proxy_response_bytes()
        try:
            try:
                await asyncio.wait_for(ext_slots.acquire(), timeout=0.5)
            except asyncio.TimeoutError:
                raise _generic_error(
                    429, "external_agent_capacity", headers={"Retry-After": "1"}
                ) from None
            try:
                if worker is not None:
                    upstream_status, upstream_content, upstream_headers = await worker.request_bounded(
                        request.method,
                        upstream_path,
                        params=list(request.query_params.multi_items()),
                        content=raw,
                        headers=forwarded_headers,
                        timeout=65.0,
                        max_bytes=max_bytes,
                    )
                else:
                    transport = httpx.ASGITransport(app=ctx.bounded_world_response(run_app))
                    async with httpx.AsyncClient(
                        transport=transport,
                        base_url="http://run.internal",
                        timeout=httpx.Timeout(65.0),
                    ) as client:
                        upstream = await client.request(
                            request.method,
                            upstream_path,
                            params=list(request.query_params.multi_items()),
                            content=raw,
                            headers=forwarded_headers,
                        )
                    upstream_status = upstream.status_code
                    upstream_content = upstream.content
                    upstream_headers = {k.lower(): v for k, v in upstream.headers.items()}
            finally:
                ext_slots.release()
        except (_ProxyResponseLimitExceeded, WorkerResponseTooLarge):
            raise _generic_error(502, "upstream_response_too_large") from None
        except HTTPException:
            raise
        except Exception as exc:
            ctx.log_error(
                "hosted.external.proxy_failed",
                request=request,
                exc=exc,
                tenant_id=str(record_tenant),
                run_id=str(record_run),
                connection_id=str(connection_id),
            )
            raise _generic_error(503, "service_unavailable") from None
        if len(upstream_content) > max_bytes:
            raise _generic_error(502, "upstream_response_too_large")
        headers: dict[str, str] = {"Cache-Control": "no-store"}
        for name in ("mcp-session-id", "www-authenticate"):
            if name in upstream_headers:
                headers[name] = upstream_headers[name]
        if upstream_status == 401:
            base = ctx.public_base_url(request)
            headers["WWW-Authenticate"] = (
                f'Bearer resource_metadata="{base}/.well-known/oauth-protected-resource/mcp"'
            )
        return Response(
            content=upstream_content,
            status_code=upstream_status,
            media_type=upstream_headers.get("content-type", "application/json").split(";", 1)[0],
            headers=headers,
        )

    @app.get("/.well-known/oauth-protected-resource")
    @app.get("/.well-known/oauth-protected-resource/mcp")
    async def hosted_protected_resource_metadata(request: Request) -> dict[str, Any]:
        base = ctx.public_base_url(request)
        return {
            "resource": f"{base}/mcp",
            "authorization_servers": [base],
            "scopes_supported": [
                "world.read",
                "world.act",
                "commons.read",
                "commons.write",
                "moderation.act",
            ],
            "bearer_methods_supported": ["header"],
        }

    @app.get("/.well-known/oauth-authorization-server")
    async def hosted_authorization_server_metadata(request: Request) -> dict[str, Any]:
        base = ctx.public_base_url(request)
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
            "scopes_supported": [
                "world.read",
                "world.act",
                "commons.read",
                "commons.write",
                "moderation.act",
            ],
        }

    @app.post("/oauth/register", status_code=201)
    async def hosted_oauth_register(body: HostedOAuthClientRegistrationBody) -> Response:
        try:
            redirects = _oauth_redirect_uris(body.redirect_uris)
            record = await _invoke(
                ctx.catalog.register_external_oauth_client,
                client_name=body.client_name,
                redirect_uris=redirects,
                grant_types=body.grant_types,
                response_types=body.response_types,
                token_endpoint_auth_method=body.token_endpoint_auth_method,
            )
        except (ValueError, TypeError):
            return JSONResponse(
                status_code=400,
                content={"error": "invalid_client_metadata"},
                headers={"Cache-Control": "no-store"},
            )
        except Exception:
            return JSONResponse(
                status_code=503,
                content={"error": "temporarily_unavailable"},
                headers={"Cache-Control": "no-store"},
            )
        payload = dict(record) if isinstance(record, Mapping) else asdict(record)
        payload["client_id_issued_at"] = int(ctx.clock().timestamp())
        return JSONResponse(
            status_code=201, content=payload, headers={"Cache-Control": "no-store"}
        )

    @app.get("/oauth/authorize")
    async def hosted_oauth_authorize_page(
        request: Request,
        response_type: str = Query(...),
        client_id: str = Query(...),
        redirect_uri: str = Query(...),
        code_challenge: str = Query(...),
        code_challenge_method: str = Query(...),
        scope: str = Query(default=""),
        state: str | None = Query(default=None, max_length=500),
        resource: str = Query(...),
    ) -> Response:
        base = ctx.public_base_url(request)
        if (
            response_type != "code"
            or code_challenge_method != "S256"
            or not 43 <= len(code_challenge) <= 128
            or resource != f"{base}/mcp"
        ):
            raise _generic_error(400, "invalid_oauth_request")
        try:
            registered = await _invoke(ctx.catalog.get_external_oauth_client, client_id)
        except Exception:
            raise _generic_error(503, "service_unavailable") from None
        if registered is None or redirect_uri not in set(
            _attribute(registered, "redirect_uris", default=()) or ()
        ):
            raise _generic_error(400, "invalid_client")
        authenticated = await ctx.authenticate(request)
        tenant_id = _authenticated_tenant(authenticated)
        principal = await ctx.authorize(request, tenant_id)
        if principal.role not in {ROLE_AGENT_OWNER, ROLE_ADMIN}:
            raise _generic_error(403, "forbidden")
        owner = None if principal.role == ROLE_ADMIN else principal.user_id
        try:
            records = await _invoke(
                ctx.catalog.list_external_agents, tenant_id, owner_user_id=owner, limit=500
            )
        except Exception:
            raise _generic_error(503, "service_unavailable") from None
        requested = {item for item in scope.split() if item}
        if not requested.issubset(_OAUTH_SUPPORTED_SCOPES):
            raise _generic_error(400, "invalid_scope")
        eligible = [
            record
            for record in records
            if str(_attribute(record, "status", default="")) in _OAUTH_ELIGIBLE_STATUSES
            and requested.issubset(set(_attribute(record, "scopes", default=()) or ()))
        ]
        if not eligible:
            raise _generic_error(403, "no_eligible_agent_connection")
        csrf_token = _csrf_cookie(request)
        if not csrf_token:
            raise _generic_error(403, "csrf_required")
        hidden = {
            "response_type": response_type,
            "client_id": client_id,
            "redirect_uri": redirect_uri,
            "code_challenge": code_challenge,
            "code_challenge_method": code_challenge_method,
            "scope": scope,
            "state": state or "",
            "resource": resource,
            "csrf_token": csrf_token,
            "tenant_id": str(tenant_id),
        }
        hidden_html = "".join(
            f'<input type="hidden" name="{escape(key)}" value="{escape(value, quote=True)}">'
            for key, value in hidden.items()
        )
        options = "".join(
            f'<option value="{escape(str(_uuid_attribute(record, "id")), quote=True)}">'
            f'{escape(str(_attribute(record, "display_name", default="Agent")))} — '
            f'{escape(str(_attribute(record, "tier", default="")))}</option>'
            for record in eligible
        )
        client_name = escape(str(_attribute(registered, "client_name", default="MCP client")))
        scope_text = escape(" ".join(sorted(requested)) or "identity only")
        page = (
            '<!doctype html><html><head><meta charset="utf-8"><title>Authorize Manyworld</title>'
            "</head><body><main><h1>Authorize Manyworld</h1>"
            f"<p><strong>{client_name}</strong> requests: {scope_text}</p>"
            "<p>Select one connection you own. The client never receives your provider keys, "
            "prompts, memories, or private reasoning.</p>"
            '<form method="post" action="/oauth/authorize/complete">'
            f'{hidden_html}<label>Agent connection <select name="connection_id">{options}</select>'
            '</label><button type="submit">Approve</button></form></main></body></html>'
        )
        return HTMLResponse(page, headers={"Cache-Control": "no-store"})

    @app.post("/oauth/authorize/complete")
    async def hosted_oauth_authorize_complete(request: Request) -> Response:
        raw = (await request.body()).decode("utf-8", errors="strict")
        fields = {
            key: values[-1]
            for key, values in parse_qs(raw, keep_blank_values=True).items()
        }
        session_token = _session_cookie(request)
        csrf_cookie = _csrf_cookie(request)
        submitted = fields.get("csrf_token")
        if not session_token or not csrf_cookie or not submitted:
            raise _generic_error(403, "csrf_required")
        try:
            authenticated = await _invoke(
                ctx.auth.authenticate_csrf,
                session_token=session_token,
                submitted_csrf_token=submitted,
                csrf_cookie_token=csrf_cookie,
                now=ctx.clock(),
            )
            tenant_id = _authenticated_tenant(authenticated)
            if tenant_id != UUID(str(fields.get("tenant_id", ""))):
                raise ValueError("tenant mismatch")
        except (AuthFailure, SecurityValidationError, ValueError, TypeError):
            raise _generic_error(403, "csrf_required") from None
        principal = await ctx.authorize(request, tenant_id)
        if principal.role not in {ROLE_AGENT_OWNER, ROLE_ADMIN}:
            raise _generic_error(403, "forbidden")
        base = ctx.public_base_url(request)
        code_challenge = str(fields.get("code_challenge", ""))
        requested_scope_list = list(
            dict.fromkeys(item for item in str(fields.get("scope", "")).split() if item)
        )
        requested_scopes = set(requested_scope_list)
        if (
            fields.get("response_type") != "code"
            or fields.get("code_challenge_method") != "S256"
            or _PKCE_CHALLENGE_RE.fullmatch(code_challenge) is None
            or fields.get("resource") != f"{base}/mcp"
        ):
            raise _generic_error(400, "invalid_oauth_request")
        if not requested_scopes.issubset(_OAUTH_SUPPORTED_SCOPES):
            raise _generic_error(400, "invalid_scope")
        client_id = str(fields.get("client_id", ""))
        redirect_uri = str(fields.get("redirect_uri", ""))
        try:
            registered = await _invoke(ctx.catalog.get_external_oauth_client, client_id)
            if registered is None or redirect_uri not in set(
                _attribute(registered, "redirect_uris", default=()) or ()
            ):
                raise _generic_error(400, "invalid_client")
            connection_id = UUID(str(fields.get("connection_id", "")))
            owner = None if principal.role == ROLE_ADMIN else principal.user_id
            record = await _invoke(
                ctx.catalog.get_external_agent, tenant_id, connection_id, owner_user_id=owner
            )
            if record is None:
                raise _generic_error(404, "not_found")
            if str(_attribute(record, "status", default="")) not in _OAUTH_ELIGIBLE_STATUSES:
                raise _generic_error(409, "connection_inactive")
            granted_scopes = set(_attribute(record, "scopes", default=()) or ())
            if not requested_scopes.issubset(granted_scopes):
                raise _generic_error(403, "invalid_scope")
            handle = await ctx.run_handle(tenant_id, _uuid_attribute(record, "run_id"))
            await ctx.admit_run_write(handle)
            result, _ = await ctx.call_external(
                handle,
                "create_authorization_code",
                str(_uuid_attribute(record, "run_connection_id", "id")),
                tenant_id=str(tenant_id),
                owner_id=str(principal.user_id),
                client_id=client_id,
                redirect_uri=redirect_uri,
                code_challenge=code_challenge,
                scopes=requested_scope_list,
                admin=principal.role == ROLE_ADMIN,
            )
        except HTTPException:
            raise
        except Exception as exc:
            ctx.log_error(
                "hosted.oauth.authorize_complete_failed",
                request=request,
                exc=exc,
                tenant_id=str(tenant_id),
            )
            raise _generic_error(503, "service_unavailable") from None
        parsed = urlsplit(redirect_uri)
        redirect_origin = f"{parsed.scheme}://{parsed.netloc}"
        if (
            parsed.scheme not in {"http", "https"}
            or not parsed.hostname
            or _SAFE_CSP_ORIGIN_RE.fullmatch(redirect_origin) is None
        ):
            raise _generic_error(400, "invalid_client")
        query = parse_qs(parsed.query, keep_blank_values=True)
        query.update({"code": [str(result["code"])], "iss": [base]})
        if fields.get("state"):
            query["state"] = [str(fields["state"])]
        location = urlunsplit(
            (parsed.scheme, parsed.netloc, parsed.path, urlencode(query, doseq=True), "")
        )
        return RedirectResponse(
            location,
            status_code=302,
            headers={
                "Cache-Control": "no-store",
                "Content-Security-Policy": POLICY_CONTENT_SECURITY.replace(
                    "form-action 'self'", f"form-action 'self' {redirect_origin}"
                ),
            },
        )

    @app.post("/oauth/authorize")
    async def hosted_oauth_authorize(
        body: HostedOAuthAuthorizeBody, request: Request
    ) -> dict[str, Any]:
        principal = await ctx.authorize_mutation(request, body.tenant_id)
        if principal.role not in {ROLE_AGENT_OWNER, ROLE_ADMIN}:
            raise _generic_error(403, "forbidden")
        base = ctx.public_base_url(request)
        if _PKCE_CHALLENGE_RE.fullmatch(body.code_challenge) is None:
            raise _generic_error(400, "invalid_oauth_request")
        if body.resource is not None and body.resource != f"{base}/mcp":
            raise _generic_error(400, "invalid_oauth_request")
        requested_scope_list = list(
            dict.fromkeys(item for item in body.scope.split() if item)
        )
        requested_scopes = set(requested_scope_list)
        if not requested_scopes.issubset(_OAUTH_SUPPORTED_SCOPES):
            raise _generic_error(400, "invalid_scope")
        owner_filter = None if principal.role == ROLE_ADMIN else principal.user_id
        try:
            registered = await _invoke(ctx.catalog.get_external_oauth_client, body.client_id)
            if registered is None or body.redirect_uri not in set(
                _attribute(registered, "redirect_uris", default=()) or ()
            ):
                raise _generic_error(400, "invalid_client")
            record = await _invoke(
                ctx.catalog.get_external_agent,
                body.tenant_id,
                body.connection_id,
                owner_user_id=owner_filter,
            )
            if record is None:
                raise _generic_error(404, "not_found")
            if str(_attribute(record, "status", default="")) not in _OAUTH_ELIGIBLE_STATUSES:
                raise _generic_error(409, "connection_inactive")
            granted_scopes = set(_attribute(record, "scopes", default=()) or ())
            if not requested_scopes.issubset(granted_scopes):
                raise _generic_error(403, "invalid_scope")
            handle = await ctx.run_handle(body.tenant_id, _uuid_attribute(record, "run_id"))
            await ctx.admit_run_write(handle)
            result, _ = await ctx.call_external(
                handle,
                "create_authorization_code",
                str(_uuid_attribute(record, "run_connection_id", "id")),
                tenant_id=str(body.tenant_id),
                owner_id=str(principal.user_id),
                client_id=body.client_id,
                redirect_uri=body.redirect_uri,
                code_challenge=body.code_challenge,
                scopes=requested_scope_list,
                admin=principal.role == ROLE_ADMIN,
            )
        except HTTPException:
            raise
        except Exception as exc:
            ctx.log_error(
                "hosted.oauth.authorize_failed",
                request=request,
                exc=exc,
                tenant_id=str(body.tenant_id),
                connection_id=str(body.connection_id),
            )
            raise _generic_error(503, "service_unavailable") from None
        if body.state is not None:
            result["state"] = body.state
        return result

    @app.post("/oauth/token")
    async def hosted_oauth_token(request: Request) -> Response:
        fields = await _oauth_fields(request)
        expected_resource = f"{ctx.public_base_url(request)}/mcp"
        if str(fields.get("resource", "")) != expected_resource:
            return JSONResponse(
                status_code=400,
                content={"error": "invalid_target"},
                headers={"Cache-Control": "no-store"},
            )
        credential = (
            str(fields.get("code", ""))
            if fields.get("grant_type") == "authorization_code"
            else str(fields.get("refresh_token", ""))
        )
        connection_id = _external_connection_id_from_credential(credential)
        if connection_id is None:
            return JSONResponse(
                status_code=400,
                content={"error": "invalid_grant"},
                headers={"Cache-Control": "no-store"},
            )
        return await proxy_external_protocol(request, connection_id, "/oauth/token")

    @app.post("/oauth/revoke")
    async def hosted_oauth_revoke(request: Request) -> Response:
        fields = await _oauth_fields(request)
        connection_id = _external_connection_id_from_credential(str(fields.get("token", "")))
        if connection_id is None:
            return Response(status_code=200, headers={"Cache-Control": "no-store"})
        return await proxy_external_protocol(request, connection_id, "/oauth/revoke")

    def _bearer_connection_id(request: Request, *, include_mcp_metadata: bool) -> UUID:
        authorization = request.headers.get("authorization", "")
        scheme, _, raw_token = authorization.partition(" ")
        connection_id = (
            _external_connection_id_from_credential(raw_token)
            if scheme.lower() == "bearer"
            else None
        )
        if connection_id is None:
            if include_mcp_metadata:
                base = ctx.public_base_url(request)
                auth_header = (
                    f'Bearer resource_metadata="{base}/.well-known/oauth-protected-resource/mcp"'
                )
            else:
                auth_header = "Bearer"
            raise HTTPException(
                status_code=401,
                detail={"code": "authentication_required"},
                headers={"WWW-Authenticate": auth_header},
            )
        return connection_id

    @app.post("/mcp")
    async def hosted_mcp(request: Request) -> Response:
        connection_id = _bearer_connection_id(request, include_mcp_metadata=True)
        return await proxy_external_protocol(request, connection_id, "/mcp")

    @app.get("/mcp")
    async def hosted_mcp_stream_not_enabled(request: Request) -> Response:
        connection_id = _bearer_connection_id(request, include_mcp_metadata=True)
        return await proxy_external_protocol(request, connection_id, "/mcp")

    @app.api_route("/api/v2/agent/{agent_path:path}", methods=["GET", "POST"])
    async def hosted_agent_rest(agent_path: str, request: Request) -> Response:
        upstream_path = _safe_external_agent_path(request.method, agent_path)
        if upstream_path is None:
            raise _generic_error(404, "not_found")
        connection_id = _bearer_connection_id(request, include_mcp_metadata=False)
        return await proxy_external_protocol(request, connection_id, upstream_path)
