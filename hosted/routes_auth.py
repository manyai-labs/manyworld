"""Health, metrics, authentication, invitation, and tenant member routes for hosted mode."""
from __future__ import annotations

import asyncio
import logging
from typing import Any, Callable, Mapping
from uuid import UUID

from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.responses import JSONResponse
from prometheus_client import generate_latest
from prometheus_client.exposition import CONTENT_TYPE_LATEST

from hosted.auth import AuthFailure
from hosted.schemas import (
    InviteBody,
    InviteRegistrationBody,
    LoginBody,
    MemberUpdateBody,
    PublicSignupBody,
    RevokeInviteBody,
)
from hosted.security import (
    CSRF_COOKIE_NAME,
    SecurityValidationError,
    build_csrf_cookie,
    build_session_cookie,
    expire_csrf_cookie,
    expire_session_cookie,
    hash_opaque_token,
    parse_opaque_token,
)
from hosted.web_helpers import (
    ACTIVE_MEMBERSHIP,
    CSRF_HEADER_NAME,
    HostedAppContext,
    ROLE_ADMIN,
    ROLE_AGENT_OWNER,
    ROLE_OBSERVER,
    _attribute,
    _authenticated_tenant,
    _credentials,
    _csrf_cookie,
    _generic_error,
    _invoke,
    _public_membership,
    _reject_cross_site_session_start,
    _session_cookie,
    _uuid_attribute,
)
from server.request_limits import client_ip_from_scope


def install_auth_routes(app: FastAPI, ctx: HostedAppContext) -> None:
    """Install hosted health, metrics, mode, auth, invitation, and member routes."""

    @app.get("/health/live")
    async def health_live() -> dict[str, str]:
        return {"status": "ok"}

    async def default_catalog_ready() -> bool:
        probe = getattr(ctx.catalog, "ready", None) or getattr(ctx.catalog, "ping", None)
        if probe is not None:
            return bool(await _invoke(probe))
        connection_factory = getattr(ctx.catalog, "_connection", None)
        if connection_factory is None:
            return False

        def probe_connection() -> bool:
            with connection_factory() as connection:
                row = connection.execute("SELECT 1").fetchone()
                return row is not None

        return bool(await asyncio.to_thread(probe_connection))

    async def default_supervisor_ready() -> bool:
        probe = getattr(ctx.supervisor, "ready", None) or getattr(
            ctx.supervisor, "check_readiness", None
        )
        if probe is not None:
            return bool(await _invoke(probe))
        return False

    @app.get("/health/ready")
    async def health_ready() -> JSONResponse:
        active_checks: dict[str, Callable[[], Any]] = {
            "catalog": default_catalog_ready,
            "supervisor": default_supervisor_ready,
            **ctx.readiness_checks,
        }
        task_cache: dict[str, asyncio.Task[bool]] = app.state.readiness_tasks

        def task_for(name: str, check: Callable[[], Any]) -> asyncio.Task[bool]:
            existing = task_cache.get(name)
            if existing is not None and not existing.done():
                return existing

            async def execute() -> bool:
                try:
                    return bool(await _invoke(check))
                except Exception:
                    return False

            task = asyncio.create_task(execute())
            task_cache[name] = task

            def completed(done: asyncio.Task[bool]) -> None:
                if task_cache.get(name) is done:
                    task_cache.pop(name, None)

            task.add_done_callback(completed)
            return task

        named_tasks = {
            name: task_for(name, active_checks[name]) for name in sorted(active_checks)
        }
        done, _pending = await asyncio.wait(
            set(named_tasks.values()),
            timeout=float(ctx.readiness_timeout_seconds),
        )
        results: dict[str, str] = {}
        for name, task in named_tasks.items():
            if task not in done:
                results[name] = "timeout"
                continue
            try:
                healthy = task.result()
            except Exception:
                healthy = False
            results[name] = "ok" if healthy else "failed"
        ready = bool(results) and all(value == "ok" for value in results.values())
        return JSONResponse(
            status_code=200 if ready else 503,
            content={"status": "ready" if ready else "not_ready", "checks": results},
        )

    @app.get("/metrics")
    async def prometheus_metrics() -> Response:
        return Response(
            content=generate_latest(ctx.registry),
            headers={"Content-Type": CONTENT_TYPE_LATEST},
        )

    @app.get("/api/v2/mode")
    async def hosted_mode() -> dict[str, Any]:
        profiles = getattr(ctx.supervisor, "profiles", {})
        profile_names = sorted(
            str(name) for name in profiles.keys()
        ) if isinstance(profiles, Mapping) else []
        payload: dict[str, Any] = {
            "mode": "hosted",
            "hosted": True,
            "api_base": "/api/v2",
            "csrf_cookie_name": CSRF_COOKIE_NAME,
            "csrf_header_name": CSRF_HEADER_NAME,
            "registration": (
                "public_season" if ctx.spectator_public_signup_enabled else "invite_only"
            ),
            "profiles": profile_names,
            "capabilities": {
                "run_controls": ["start", "pause", "stop", "step", "speed", "snapshot"],
                "world_mutations": False,
            },
        }
        if ctx.spectator_enabled:
            payload["spectator"] = {
                "enabled": True,
                "season_title": ctx.spectator_title,
                "broadcast_path": "/api/v2/public/season",
                "dossier_html_path": "/api/v2/public/season/dossier.html",
                "feed_path": "/api/v2/public/season/world/v2/season/feed",
                "agent_profile_prefix": "/api/v2/public/season/world/v2/season/agents",
                "world_proxy_prefix": "/api/v2/public/season/world",
                "cache_max_age_seconds": ctx.spectator_cache_max_age,
                "unseal_lag_ticks": ctx.spectator_unseal_lag_ticks,
                "max_external_agents_per_season": ctx.spectator_max_agents,
            }
        if (
            ctx.spectator_public_signup_enabled
            and ctx.spectator_tenant_id is not None
            and ctx.spectator_run_id is not None
        ):
            payload["public_signup"] = {
                "enabled": True,
                "tenant_id": str(ctx.spectator_tenant_id),
                "run_id": str(ctx.spectator_run_id),
                "role": ROLE_AGENT_OWNER,
                "max_agents_per_user": ctx.spectator_max_agents_per_user,
                "max_agents_per_season": ctx.spectator_max_agents,
            }
        return payload

    @app.post("/auth/register", status_code=201)
    async def register_with_invite(body: InviteRegistrationBody) -> dict[str, Any]:
        try:
            token_hash = hash_opaque_token(body.invite_token)
            invitation = await _invoke(ctx.catalog.lookup_invitation_by_hash, token_hash)
        except (SecurityValidationError, ValueError, TypeError):
            raise _generic_error(400, "invalid_invite") from None
        except Exception:
            raise _generic_error(503, "service_unavailable") from None
        if invitation is None:
            raise _generic_error(400, "invalid_invite")
        try:
            user = await _invoke(
                ctx.auth.register_with_invite,
                invite_token=body.invite_token,
                email=body.email,
                display_name=body.display_name,
                password=body.password,
                now=ctx.clock(),
            )
            user_id = _uuid_attribute(user, "user_id", "id")
            tenant_id = _uuid_attribute(invitation, "tenant_id")
            membership = await _invoke(ctx.catalog.get_membership, tenant_id, user_id)
            if membership is None:
                raise RuntimeError("invitation redemption did not create a membership")
        except AuthFailure as exc:
            raise _generic_error(400, "invalid_invite") from exc
        except (SecurityValidationError, ValueError, TypeError):
            raise _generic_error(400, "invalid_request") from None
        except HTTPException:
            raise
        except Exception:
            raise _generic_error(503, "service_unavailable") from None
        return {
            "user_id": str(user_id),
            "tenant_id": str(tenant_id),
            "role": str(_attribute(membership, "role", default="observer")),
        }

    @app.post("/auth/signup", status_code=201)
    async def public_season_signup(body: PublicSignupBody, request: Request) -> Response:
        if (
            not ctx.spectator_public_signup_enabled
            or ctx.spectator_tenant_id is None
            or ctx.spectator_run_id is None
        ):
            raise _generic_error(404, "not_found")
        _reject_cross_site_session_start(request)
        tenant_id = ctx.spectator_tenant_id
        client_host = client_ip_from_scope(request.scope, ctx.trusted_proxy_networks)
        register_with_session_fn = getattr(
            ctx.auth, "register_public_season_with_session", None
        )
        register_fn = getattr(ctx.auth, "register_public_season", None)
        if register_with_session_fn is None and register_fn is None:
            raise _generic_error(503, "service_unavailable")
        try:
            now = ctx.clock()
            if register_with_session_fn is not None:
                user, credentials = await _invoke(
                    register_with_session_fn,
                    tenant_id=tenant_id,
                    email=body.email,
                    display_name=body.display_name,
                    password=body.password,
                    now=now,
                )
                user_id = _uuid_attribute(user, "user_id", "id")
            else:
                assert register_fn is not None
                user = await _invoke(
                    register_fn,
                    tenant_id=tenant_id,
                    email=body.email,
                    display_name=body.display_name,
                    password=body.password,
                    now=now,
                )
                user_id = _uuid_attribute(user, "user_id", "id")
                credentials = await _invoke(
                    ctx.auth.login,
                    tenant_id=tenant_id,
                    email=body.email,
                    password=body.password,
                    client_key=client_host,
                    now=ctx.clock(),
                )
            session_token, csrf_token, expires_at = _credentials(credentials)
        except AuthFailure as exc:
            ctx.metrics.auth_rejections.labels("signup").inc()
            if exc.code == "login_throttled":
                headers = (
                    {"Retry-After": str(max(1, int(exc.retry_after_seconds)))}
                    if exc.retry_after_seconds
                    else None
                )
                err = _generic_error(429, "login_throttled")
                err.headers = headers
                raise err from None
            raise _generic_error(409, "registration_unavailable") from None
        except (SecurityValidationError, ValueError, TypeError):
            ctx.metrics.auth_rejections.labels("signup").inc()
            raise _generic_error(400, "invalid_request") from None
        except HTTPException:
            raise
        except Exception as exc:
            ctx.log_error(
                "hosted.auth.signup_unexpected_error",
                request=request,
                exc=exc,
                tenant_id=str(tenant_id),
            )
            raise _generic_error(503, "service_unavailable") from None
        response = JSONResponse(
            status_code=201,
            content={
                "tenant_id": str(tenant_id),
                "run_id": str(ctx.spectator_run_id),
                "user_id": str(user_id),
                "role": ROLE_AGENT_OWNER,
                "expires_at": expires_at.isoformat() if expires_at else None,
            },
        )
        response.headers.append("Set-Cookie", build_session_cookie(session_token))
        response.headers.append("Set-Cookie", build_csrf_cookie(csrf_token))
        return response

    @app.post("/auth/login")
    async def login(body: LoginBody, request: Request) -> Response:
        _reject_cross_site_session_start(request)
        client_host = client_ip_from_scope(request.scope, ctx.trusted_proxy_networks)
        try:
            credentials = await _invoke(
                ctx.auth.login,
                tenant_id=body.tenant_id,
                email=body.email,
                password=body.password,
                client_key=client_host,
                now=ctx.clock(),
            )
            session_token, csrf_token, expires_at = _credentials(credentials)
            authenticated = await _invoke(
                ctx.auth.authenticate_session, session_token, now=ctx.clock()
            )
            if _authenticated_tenant(authenticated) != body.tenant_id:
                await _invoke(ctx.auth.revoke_session, session_token, now=ctx.clock())
                raise AuthFailure("invalid_credentials")
            user = _attribute(authenticated, "user", default=authenticated)
            user_id = _uuid_attribute(user, "user_id", "id")
            membership = await _invoke(ctx.catalog.get_membership, body.tenant_id, user_id)
            if membership is None or str(_attribute(membership, "status", default="")) != ACTIVE_MEMBERSHIP:
                await _invoke(ctx.auth.revoke_session, session_token, now=ctx.clock())
                raise AuthFailure("invalid_credentials")
            role = str(_attribute(membership, "role", default=""))
            if role not in {ROLE_OBSERVER, ROLE_AGENT_OWNER, ROLE_ADMIN}:
                await _invoke(ctx.auth.revoke_session, session_token, now=ctx.clock())
                raise AuthFailure("invalid_credentials")
        except AuthFailure as exc:
            headers = (
                {"Retry-After": str(exc.retry_after_seconds)}
                if exc.retry_after_seconds
                else None
            )
            status = 429 if exc.retry_after_seconds else 401
            ctx.metrics.auth_rejections.labels("login").inc()
            raise _generic_error(status, "invalid_credentials", headers=headers) from None
        except (SecurityValidationError, ValueError, TypeError):
            ctx.metrics.auth_rejections.labels("login").inc()
            raise _generic_error(401, "invalid_credentials") from None
        except Exception as exc:
            ctx.log_error(
                "hosted.auth.login_unexpected_error",
                request=request,
                exc=exc,
                tenant_id=str(body.tenant_id),
            )
            ctx.metrics.auth_rejections.labels("login").inc()
            raise _generic_error(401, "invalid_credentials") from None
        response = JSONResponse(
            {
                "tenant_id": str(body.tenant_id),
                "user_id": str(user_id),
                "role": role,
                "expires_at": expires_at.isoformat() if expires_at else None,
            }
        )
        response.headers.append("Set-Cookie", build_session_cookie(session_token))
        response.headers.append("Set-Cookie", build_csrf_cookie(csrf_token))
        return response

    @app.post("/auth/logout", status_code=204)
    async def logout(request: Request) -> Response:
        session_token = _session_cookie(request)
        if session_token is None:
            raise _generic_error(401, "authentication_required")
        submitted = request.headers.get(CSRF_HEADER_NAME)
        csrf_cookie = _csrf_cookie(request)
        if submitted is None or csrf_cookie is None:
            raise _generic_error(403, "csrf_required")
        try:
            await _invoke(
                ctx.auth.authenticate_csrf,
                session_token=session_token,
                submitted_csrf_token=submitted,
                csrf_cookie_token=csrf_cookie,
                now=ctx.clock(),
            )
            await _invoke(ctx.auth.revoke_session, session_token, now=ctx.clock())
        except (AuthFailure, SecurityValidationError, ValueError, TypeError):
            raise _generic_error(403, "csrf_required") from None
        except Exception:
            raise _generic_error(503, "service_unavailable") from None
        response = Response(status_code=204)
        response.headers.append("Set-Cookie", expire_session_cookie())
        response.headers.append("Set-Cookie", expire_csrf_cookie())
        return response

    @app.get("/api/v2/tenants/{tenant_id}/session")
    async def session_detail(tenant_id: UUID, request: Request) -> dict[str, Any]:
        principal = await ctx.authorize(request, tenant_id)
        return {
            "tenant_id": str(principal.tenant_id),
            "user_id": str(principal.user_id),
            "role": principal.role,
        }

    @app.post("/api/v2/tenants/{tenant_id}/invitations", status_code=201)
    async def create_invitation(tenant_id: UUID, body: InviteBody, request: Request) -> dict[str, Any]:
        principal = await ctx.authorize_mutation(request, tenant_id, admin=True)
        token: str | None = None
        try:
            token = await _invoke(
                ctx.auth.issue_invite,
                tenant_id=tenant_id,
                email=body.email,
                role=body.role,
                now=ctx.clock(),
                display_name_hint=body.display_name_hint,
                created_by_user_id=str(principal.user_id),
            )
            token = parse_opaque_token(token)
            invitation = await _invoke(
                ctx.catalog.lookup_invitation_by_hash, hash_opaque_token(token)
            )
            if invitation is None or _uuid_attribute(invitation, "tenant_id") != tenant_id:
                raise RuntimeError("tenant invitation was not durably recorded")
        except Exception as exc:
            ctx.log_error(
                "hosted.invite.create_failed",
                request=request,
                exc=exc,
                tenant_id=str(tenant_id),
            )
            if token is not None:
                revoke = getattr(ctx.auth, "revoke_invite", None)
                if revoke is not None:
                    try:
                        await _invoke(revoke, token, now=ctx.clock())
                    except Exception as rollback_exc:
                        ctx.log_error(
                            "hosted.invite.rollback_failed",
                            request=request,
                            exc=rollback_exc,
                            level=logging.CRITICAL,
                            tenant_id=str(tenant_id),
                        )
            raise _generic_error(503, "service_unavailable") from None
        return {
            "invitation_id": str(_uuid_attribute(invitation, "id", "invitation_id")),
            "tenant_id": str(tenant_id),
            "role": body.role,
            "expires_at": str(_attribute(invitation, "expires_at")),
            "invite_token": token,
        }

    @app.post("/api/v2/tenants/{tenant_id}/invitations/revoke")
    async def revoke_invitation(tenant_id: UUID, body: RevokeInviteBody, request: Request) -> dict[str, bool]:
        await ctx.authorize_mutation(request, tenant_id, admin=True)
        try:
            token_hash = hash_opaque_token(body.invite_token)
            invitation = await _invoke(ctx.catalog.lookup_invitation_by_hash, token_hash)
            if invitation is None or _uuid_attribute(invitation, "tenant_id") != tenant_id:
                raise _generic_error(404, "not_found")
            revoked = await _invoke(ctx.auth.revoke_invite, body.invite_token, now=ctx.clock())
        except HTTPException:
            raise
        except Exception:
            raise _generic_error(503, "service_unavailable") from None
        return {"revoked": bool(revoked)}

    @app.get("/api/v2/tenants/{tenant_id}/members")
    async def list_members(tenant_id: UUID, request: Request) -> dict[str, Any]:
        await ctx.authorize(request, tenant_id, admin=True)
        try:
            members = await _invoke(ctx.catalog.list_members, tenant_id)
        except Exception:
            raise _generic_error(503, "service_unavailable") from None
        return {"members": [_public_membership(member) for member in members]}

    @app.patch("/api/v2/tenants/{tenant_id}/members/{user_id}")
    async def update_member(
        tenant_id: UUID, user_id: UUID, body: MemberUpdateBody, request: Request
    ) -> dict[str, Any]:
        principal = await ctx.authorize_mutation(request, tenant_id, admin=True)
        if user_id == principal.user_id and (not body.enabled or body.role != ROLE_ADMIN):
            raise _generic_error(409, "self_admin_change_denied")
        try:
            membership = await _invoke(
                ctx.catalog.update_membership,
                tenant_id,
                user_id,
                role=body.role,
                enabled=body.enabled,
            )
            if membership is None:
                raise _generic_error(404, "not_found")
            if not body.enabled:
                revoke_sessions = getattr(ctx.catalog, "revoke_user_sessions", None)
                if revoke_sessions is not None:
                    await _invoke(revoke_sessions, tenant_id, user_id)
                list_page = getattr(ctx.catalog, "list_external_agents_page", None)
                list_ext = getattr(ctx.catalog, "list_external_agents", None)

                async def _revoke_batch(batch: Any) -> None:
                    handle_cache: dict[UUID, Any] = {}
                    for ext_record in batch:
                        ext_run_id = _uuid_attribute(ext_record, "run_id")
                        local_conn_id = str(_uuid_attribute(ext_record, "run_connection_id", "id"))
                        try:
                            if ext_run_id not in handle_cache:
                                handle_cache[ext_run_id] = await _invoke(
                                    ctx.supervisor.get_handle, tenant_id, ext_run_id, load=False,
                                )
                            loaded_handle = handle_cache[ext_run_id]
                            if loaded_handle is not None:
                                await ctx.call_external(
                                    loaded_handle,
                                    "update_connection",
                                    local_conn_id,
                                    owner_id=str(principal.user_id),
                                    tenant_id=str(tenant_id),
                                    status="revoked",
                                    admin=True,
                                )
                        except Exception as ext_exc:
                            ctx.log_error(
                                "hosted.member.external_run_revoke_failed",
                                request=request,
                                exc=ext_exc,
                                level=logging.WARNING,
                                tenant_id=str(tenant_id),
                                run_id=str(ext_run_id),
                                connection_id=local_conn_id,
                            )

                if callable(list_page):
                    try:
                        page_cursor: str | None = None
                        for _ in range(100):
                            page_records, next_cursor = await _invoke(
                                list_page,
                                tenant_id,
                                owner_user_id=user_id,
                                limit=500,
                                cursor=page_cursor,
                            )
                            if page_records:
                                await _revoke_batch(page_records)
                            if not next_cursor or not page_records:
                                page_cursor = None
                                break
                            if next_cursor == page_cursor:
                                ctx.log_error(
                                    "hosted.member.external_cursor_stalled",
                                    request=request,
                                    level=logging.WARNING,
                                    tenant_id=str(tenant_id),
                                    target_user_id=str(user_id),
                                )
                                break
                            page_cursor = next_cursor
                        else:
                            if page_cursor is not None:
                                ctx.log_error(
                                    "hosted.member.external_revoke_page_limit_reached",
                                    request=request,
                                    level=logging.WARNING,
                                    tenant_id=str(tenant_id),
                                    target_user_id=str(user_id),
                                )
                    except Exception as ext_exc:
                        ctx.log_error(
                            "hosted.member.external_list_failed",
                            request=request,
                            exc=ext_exc,
                            level=logging.WARNING,
                            tenant_id=str(tenant_id),
                            target_user_id=str(user_id),
                        )
                elif callable(list_ext):
                    try:
                        owned_agents = list(
                            await _invoke(
                                list_ext, tenant_id, owner_user_id=user_id, limit=500,
                            )
                        )
                    except Exception as ext_exc:
                        ctx.log_error(
                            "hosted.member.external_list_failed",
                            request=request,
                            exc=ext_exc,
                            level=logging.WARNING,
                            tenant_id=str(tenant_id),
                            target_user_id=str(user_id),
                        )
                        owned_agents = []
                    if owned_agents:
                        await _revoke_batch(owned_agents)
        except HTTPException:
            raise
        except Exception as exc:
            ctx.log_error(
                "hosted.member.update_failed",
                request=request,
                exc=exc,
                tenant_id=str(tenant_id),
                target_user_id=str(user_id),
            )
            raise _generic_error(503, "service_unavailable") from None
        return _public_membership(membership)
