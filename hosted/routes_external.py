"""Tenant external-agent connection, credential, and quota policy routes for hosted mode."""
from __future__ import annotations

from datetime import datetime
import inspect
import logging
from typing import Any
from uuid import UUID

from fastapi import FastAPI, HTTPException, Query, Request

from agents.external_contract import ExternalAgentError
from hosted.catalog import CatalogConflict
from hosted.catalog_external import InvalidCursorError
from hosted.schemas import (
    HostedAgentConnectionBody,
    HostedAgentConnectionUpdateBody,
    HostedAgentCredentialBody,
    HostedAgentPolicyBody,
)
from hosted.web_helpers import (
    HostedAppContext,
    ROLE_ADMIN,
    ROLE_AGENT_OWNER,
    ROLE_OBSERVER,
    _attribute,
    _generic_error,
    _hash_external_credential,
    _invoke,
    _public_external_agent,
    _uuid_attribute,
)


def _supported_quota_kwargs(
    fn: Any,
    *,
    max_agents_per_run: int | None,
    max_agents_per_user: int | None,
    ignore_tenant_quota: bool = False,
) -> dict[str, Any]:
    extra: dict[str, Any] = {}
    if max_agents_per_run is None and max_agents_per_user is None and not ignore_tenant_quota:
        return extra
    sig = inspect.signature(fn)
    has_var_kw = any(
        p.kind == inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values()
    )
    if max_agents_per_run is not None and (has_var_kw or "max_agents_per_run" in sig.parameters):
        extra["max_agents_per_run"] = int(max_agents_per_run)
    if max_agents_per_user is not None and (has_var_kw or "max_agents_per_user" in sig.parameters):
        extra["max_agents_per_user"] = int(max_agents_per_user)
    if ignore_tenant_quota and (has_var_kw or "ignore_tenant_quota" in sig.parameters):
        extra["ignore_tenant_quota"] = True
    return extra


def install_external_agent_routes(app: FastAPI, ctx: HostedAppContext) -> None:
    """Install tenant external-agent management and policy routes."""

    @app.get("/api/v2/tenants/{tenant_id}/agent-connections")
    async def list_external_connections(
        tenant_id: UUID,
        request: Request,
        limit: int = Query(default=200, ge=1, le=500),
        cursor: str | None = Query(default=None, max_length=256),
        run_id: UUID | None = Query(default=None),
    ) -> dict[str, Any]:
        principal = await ctx.authorize(request, tenant_id)
        if principal.role == ROLE_OBSERVER:
            raise _generic_error(403, "forbidden")
        owner = None if principal.role == ROLE_ADMIN else principal.user_id
        next_cursor: str | None = None
        list_page = getattr(ctx.catalog, "list_external_agents_page", None)
        try:
            if callable(list_page):
                page_kwargs: dict[str, Any] = {
                    "owner_user_id": owner,
                    "limit": limit,
                    "cursor": cursor,
                }
                sig = inspect.signature(list_page)
                if run_id is not None and (
                    "run_id" in sig.parameters
                    or any(p.kind == inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values())
                ):
                    page_kwargs["run_id"] = run_id
                records, next_cursor = await _invoke(list_page, tenant_id, **page_kwargs)
                if run_id is not None and "run_id" not in page_kwargs:
                    records = tuple(r for r in records if _uuid_attribute(r, "run_id") == run_id)
            else:
                if cursor is not None:
                    raise InvalidCursorError("pagination cursor not supported by catalog")
                records = await _invoke(
                    ctx.catalog.list_external_agents,
                    tenant_id,
                    owner_user_id=owner,
                    limit=limit,
                )
                if run_id is not None:
                    records = tuple(r for r in records if _uuid_attribute(r, "run_id") == run_id)
        except InvalidCursorError:
            raise _generic_error(400, "invalid_cursor") from None
        except Exception as exc:
            ctx.log_error(
                "hosted.external.list_failed",
                request=request,
                exc=exc,
                tenant_id=str(tenant_id),
            )
            raise _generic_error(503, "service_unavailable") from None
        connections = []
        handle_cache: dict[UUID, Any] = {}
        for record in records:
            public = _public_external_agent(record)
            rec_run_id = _uuid_attribute(record, "run_id")
            try:
                if rec_run_id not in handle_cache:
                    handle_cache[rec_run_id] = await ctx.run_handle(
                        tenant_id, rec_run_id, load=False
                    )
                handle = handle_cache[rec_run_id]
                local, _ = await ctx.call_external(
                    handle,
                    "connection",
                    str(_uuid_attribute(record, "run_connection_id", "id")),
                    owner_id=str(principal.user_id),
                    tenant_id=str(tenant_id),
                    admin=principal.role == ROLE_ADMIN,
                )
                for key in (
                    "status",
                    "actor_id",
                    "last_seen_at",
                    "lease_expires_at",
                    "actor_name",
                    "actor_alive",
                    "actor_occupation",
                ):
                    if key in local:
                        public[key] = local[key]
            except Exception as enrich_exc:
                ctx.log_error(
                    "hosted.external.enrich_failed",
                    request=request,
                    exc=enrich_exc,
                    level=logging.DEBUG,
                    tenant_id=str(tenant_id),
                    run_id=str(rec_run_id),
                )
            connections.append(public)
        return {"connections": connections, "next_cursor": next_cursor}

    @app.get("/api/v2/tenants/{tenant_id}/agent-policy")
    async def get_external_agent_policy(
        tenant_id: UUID,
        request: Request,
    ) -> dict[str, int | None]:
        await ctx.authorize(request, tenant_id, admin=True)
        try:
            return await _invoke(ctx.catalog.get_external_agent_policy, tenant_id)
        except Exception as exc:
            ctx.log_error(
                "hosted.external.policy_get_failed",
                request=request,
                exc=exc,
                tenant_id=str(tenant_id),
            )
            raise _generic_error(503, "service_unavailable") from None

    @app.patch("/api/v2/tenants/{tenant_id}/agent-policy")
    async def update_external_agent_policy(
        tenant_id: UUID,
        body: HostedAgentPolicyBody,
        request: Request,
    ) -> dict[str, int | None]:
        principal = await ctx.authorize_mutation(request, tenant_id, admin=True)
        try:
            return await _invoke(
                ctx.catalog.set_external_agent_policy,
                tenant_id,
                actor_user_id=principal.user_id,
                max_external_agents_per_run=body.max_external_agents_per_run,
            )
        except CatalogConflict:
            raise _generic_error(409, "policy_conflict") from None
        except (ValueError, TypeError):
            raise _generic_error(400, "invalid_request") from None
        except Exception as exc:
            ctx.log_error(
                "hosted.external.policy_update_failed",
                request=request,
                exc=exc,
                tenant_id=str(tenant_id),
            )
            raise _generic_error(503, "service_unavailable") from None

    @app.post("/api/v2/tenants/{tenant_id}/agent-connections", status_code=201)
    async def create_external_connection(
        tenant_id: UUID,
        body: HostedAgentConnectionBody,
        request: Request,
    ) -> dict[str, Any]:
        principal = await ctx.authorize_mutation(request, tenant_id)
        if principal.role not in {ROLE_AGENT_OWNER, ROLE_ADMIN}:
            raise _generic_error(403, "forbidden")
        handle = await ctx.run_handle(tenant_id, body.run_id)
        await ctx.admit_run_write(handle)
        enforce_season_quota = (
            ctx.spectator_enabled
            and ctx.spectator_max_agents is not None
            and tenant_id == ctx.spectator_tenant_id
            and body.run_id == ctx.spectator_run_id
        )
        enforce_user_quota = (
            ctx.spectator_enabled
            and ctx.spectator_max_agents_per_user is not None
            and principal.role != ROLE_ADMIN
            and tenant_id == ctx.spectator_tenant_id
            and body.run_id == ctx.spectator_run_id
        )
        created: dict[str, Any] | None = None

        async def _create_agent_inner() -> dict[str, Any]:
            nonlocal created
            if enforce_season_quota or enforce_user_quota:
                existing_agents = await _invoke(
                    ctx.catalog.list_external_agents_for_run, tenant_id, body.run_id
                )
                active_agents = [
                    rec
                    for rec in existing_agents
                    if str(_attribute(rec, "status", default="")) != "revoked"
                ]
                if enforce_season_quota:
                    assert ctx.spectator_max_agents is not None
                    if len(active_agents) >= int(ctx.spectator_max_agents):
                        raise _generic_error(409, "season_agent_quota_reached")
                if enforce_user_quota:
                    assert ctx.spectator_max_agents_per_user is not None
                    owned_count = sum(
                        1
                        for rec in active_agents
                        if _uuid_attribute(rec, "owner_user_id") == principal.user_id
                    )
                    if owned_count >= int(ctx.spectator_max_agents_per_user):
                        raise _generic_error(409, "user_agent_quota_reached")
            try:
                created, audience = await ctx.call_external(
                    handle,
                    "create_connection",
                    tenant_id=str(tenant_id),
                    owner_id=str(principal.user_id),
                    display_name=body.display_name,
                    tier=body.tier,
                    scopes=body.scopes,
                    biography=body.biography,
                    preferred_occupation=body.preferred_occupation,
                    wake_interval_ticks=body.wake_interval_ticks,
                )
                local_connection = created["connection"]
                credential = created["credential"]
                connection_id = UUID(str(local_connection["id"]))
                expires_at = datetime.fromisoformat(
                    str(credential["expires_at"]).replace("Z", "+00:00")
                )
                is_unlimited_spectator = (
                    ctx.spectator_enabled
                    and ctx.spectator_unlimited_agents
                    and tenant_id == ctx.spectator_tenant_id
                    and body.run_id == ctx.spectator_run_id
                )
                quota_kwargs = _supported_quota_kwargs(
                    ctx.catalog.create_external_agent_with_credential,
                    max_agents_per_run=ctx.spectator_max_agents if enforce_season_quota else None,
                    max_agents_per_user=(
                        ctx.spectator_max_agents_per_user if enforce_user_quota else None
                    ),
                    ignore_tenant_quota=is_unlimited_spectator,
                )
                record, _credential_record = await _invoke(
                    ctx.catalog.create_external_agent_with_credential,
                    tenant_id,
                    owner_user_id=principal.user_id,
                    run_id=body.run_id,
                    run_connection_id=connection_id,
                    external_agent_id=connection_id,
                    display_name=body.display_name,
                    biography=body.biography,
                    preferred_occupation=body.preferred_occupation,
                    tier=body.tier,
                    scopes=local_connection["scopes"],
                    token_hash=_hash_external_credential(str(credential["token"])),
                    credential_expires_at=expires_at,
                    audience=audience,
                    **quota_kwargs,
                )
            except HTTPException:
                raise
            except ExternalAgentError as exc:
                raise _generic_error(exc.status_code, exc.code) from None
            except CatalogConflict as exc:
                if created is not None:
                    try:
                        await ctx.call_external(
                            handle,
                            "update_connection",
                            created["connection"]["id"],
                            owner_id=str(principal.user_id),
                            tenant_id=str(tenant_id),
                            status="revoked",
                            admin=True,
                        )
                    except Exception as rollback_exc:
                        ctx.log_error(
                            "hosted.external.create_conflict_rollback_failed",
                            request=request,
                            exc=rollback_exc,
                            level=logging.CRITICAL,
                            tenant_id=str(tenant_id),
                            run_id=str(body.run_id),
                            connection_id=str(created["connection"]["id"]),
                        )
                conflict_code = str(exc)
                if conflict_code in {"season_agent_quota_reached", "user_agent_quota_reached"}:
                    raise _generic_error(409, conflict_code) from None
                raise _generic_error(409, "external_agent_conflict") from None
            except Exception as exc:
                ctx.log_error(
                    "hosted.external.create_failed",
                    request=request,
                    exc=exc,
                    tenant_id=str(tenant_id),
                    run_id=str(body.run_id),
                )
                if created is not None:
                    try:
                        await ctx.call_external(
                            handle,
                            "update_connection",
                            created["connection"]["id"],
                            owner_id=str(principal.user_id),
                            tenant_id=str(tenant_id),
                            status="revoked",
                            admin=True,
                        )
                    except Exception as rollback_exc:
                        ctx.log_error(
                            "hosted.external.create_rollback_failed",
                            request=request,
                            exc=rollback_exc,
                            level=logging.CRITICAL,
                            tenant_id=str(tenant_id),
                            run_id=str(body.run_id),
                            connection_id=str(created["connection"]["id"]),
                        )
                raise _generic_error(503, "service_unavailable") from None
            return {
                "connection": _public_external_agent(record),
                "credential": credential,
            }

        if enforce_season_quota or enforce_user_quota:
            async with ctx.external_mutation_locks(body.run_id):
                return await _create_agent_inner()
        return await _create_agent_inner()

    @app.patch("/api/v2/tenants/{tenant_id}/agent-connections/{connection_id}")
    async def update_external_connection(
        tenant_id: UUID,
        connection_id: UUID,
        body: HostedAgentConnectionUpdateBody,
        request: Request,
    ) -> dict[str, Any]:
        principal = await ctx.authorize_mutation(request, tenant_id)
        if principal.role not in {ROLE_AGENT_OWNER, ROLE_ADMIN}:
            raise _generic_error(403, "forbidden")
        owner_filter = None if principal.role == ROLE_ADMIN else principal.user_id
        try:
            initial_record = await _invoke(
                ctx.catalog.get_external_agent,
                tenant_id,
                connection_id,
                owner_user_id=owner_filter,
            )
        except HTTPException:
            raise
        except Exception as exc:
            ctx.log_error(
                "hosted.external.update_lookup_failed",
                request=request,
                exc=exc,
                tenant_id=str(tenant_id),
                connection_id=str(connection_id),
            )
            raise _generic_error(503, "service_unavailable") from None
        if initial_record is None:
            raise _generic_error(404, "not_found")
        initial_run_id = _uuid_attribute(initial_record, "run_id")
        async with ctx.external_mutation_locks(connection_id, initial_run_id):
            try:
                record = await _invoke(
                    ctx.catalog.get_external_agent,
                    tenant_id,
                    connection_id,
                    owner_user_id=owner_filter,
                )
                if record is None:
                    raise _generic_error(404, "not_found")
                record_run_id = _uuid_attribute(record, "run_id")
                prior_status = str(_attribute(record, "status", default=""))
                is_reactivating_spectator = (
                    ctx.spectator_enabled
                    and tenant_id == ctx.spectator_tenant_id
                    and record_run_id == ctx.spectator_run_id
                    and prior_status == "revoked"
                    and body.status != "revoked"
                )
                enforce_season_reactivation = (
                    is_reactivating_spectator and ctx.spectator_max_agents is not None
                )
                enforce_user_reactivation = (
                    is_reactivating_spectator
                    and ctx.spectator_max_agents_per_user is not None
                    and principal.role != ROLE_ADMIN
                )
                handle = await ctx.run_handle(tenant_id, record_run_id)
                if body.status not in {"revoked", "suspended"}:
                    await ctx.admit_run_write(handle)

                if enforce_season_reactivation or enforce_user_reactivation:
                    existing_agents = await _invoke(
                        ctx.catalog.list_external_agents_for_run, tenant_id, record_run_id
                    )
                    active_agents = [
                        rec
                        for rec in existing_agents
                        if str(_attribute(rec, "status", default="")) != "revoked"
                    ]
                    if enforce_season_reactivation:
                        assert ctx.spectator_max_agents is not None
                        if len(active_agents) >= int(ctx.spectator_max_agents):
                            raise _generic_error(409, "season_agent_quota_reached")
                    if enforce_user_reactivation:
                        assert ctx.spectator_max_agents_per_user is not None
                        record_owner_id = _uuid_attribute(record, "owner_user_id")
                        owned_count = sum(
                            1
                            for rec in active_agents
                            if _uuid_attribute(rec, "owner_user_id") == record_owner_id
                        )
                        if owned_count >= int(ctx.spectator_max_agents_per_user):
                            raise _generic_error(409, "user_agent_quota_reached")
                status_quota_kwargs = _supported_quota_kwargs(
                    ctx.catalog.set_external_agent_status,
                    max_agents_per_run=(
                        ctx.spectator_max_agents if enforce_season_reactivation else None
                    ),
                    max_agents_per_user=(
                        ctx.spectator_max_agents_per_user if enforce_user_reactivation else None
                    ),
                )
                simulator_mutated = False
                await ctx.call_external(
                    handle,
                    "update_connection",
                    str(_uuid_attribute(record, "run_connection_id", "id")),
                    owner_id=str(principal.user_id),
                    tenant_id=str(tenant_id),
                    status=body.status,
                    admin=principal.role == ROLE_ADMIN,
                )
                simulator_mutated = True
                updated = await _invoke(
                    ctx.catalog.set_external_agent_status,
                    tenant_id,
                    connection_id,
                    owner_user_id=principal.user_id,
                    status=body.status,
                    **status_quota_kwargs,
                    admin=principal.role == ROLE_ADMIN,
                )
                if updated is None:
                    try:
                        await ctx.call_external(
                            handle,
                            "update_connection",
                            str(_uuid_attribute(record, "run_connection_id", "id")),
                            owner_id=str(principal.user_id),
                            tenant_id=str(tenant_id),
                            status=prior_status,
                            admin=True,
                        )
                    except Exception as rollback_exc:
                        ctx.log_error(
                            "hosted.external.update_missing_rollback_failed",
                            request=request,
                            exc=rollback_exc,
                            level=logging.CRITICAL,
                            tenant_id=str(tenant_id),
                            connection_id=str(connection_id),
                        )
                    raise _generic_error(404, "not_found")
            except HTTPException:
                raise
            except CatalogConflict as exc:
                if simulator_mutated:
                    try:
                        await ctx.call_external(
                            handle,
                            "update_connection",
                            str(_uuid_attribute(record, "run_connection_id", "id")),
                            owner_id=str(principal.user_id),
                            tenant_id=str(tenant_id),
                            status=prior_status,
                            admin=True,
                        )
                    except Exception as rollback_exc:
                        ctx.log_error(
                            "hosted.external.update_conflict_rollback_failed",
                            request=request,
                            exc=rollback_exc,
                            level=logging.CRITICAL,
                            tenant_id=str(tenant_id),
                            connection_id=str(connection_id),
                        )
                conflict_code = str(exc)
                if conflict_code in {"season_agent_quota_reached", "user_agent_quota_reached"}:
                    raise _generic_error(409, conflict_code) from None
                raise _generic_error(409, "external_agent_conflict") from None
            except Exception as exc:
                if locals().get("simulator_mutated"):
                    try:
                        await ctx.call_external(
                            handle,
                            "update_connection",
                            str(_uuid_attribute(record, "run_connection_id", "id")),
                            owner_id=str(principal.user_id),
                            tenant_id=str(tenant_id),
                            status=prior_status,
                            admin=True,
                        )
                    except Exception as rollback_exc:
                        ctx.log_error(
                            "hosted.external.update_error_rollback_failed",
                            request=request,
                            exc=rollback_exc,
                            level=logging.CRITICAL,
                            tenant_id=str(tenant_id),
                            connection_id=str(connection_id),
                        )
                ctx.log_error(
                    "hosted.external.update_failed",
                    request=request,
                    exc=exc,
                    tenant_id=str(tenant_id),
                    connection_id=str(connection_id),
                )
                raise _generic_error(503, "service_unavailable") from None
        return _public_external_agent(updated)

    @app.post("/api/v2/tenants/{tenant_id}/agent-connections/{connection_id}/credentials")
    async def change_external_credentials(
        tenant_id: UUID,
        connection_id: UUID,
        body: HostedAgentCredentialBody,
        request: Request,
    ) -> dict[str, Any]:
        principal = await ctx.authorize_mutation(request, tenant_id)
        if principal.role not in {ROLE_AGENT_OWNER, ROLE_ADMIN}:
            raise _generic_error(403, "forbidden")
        owner_filter = None if principal.role == ROLE_ADMIN else principal.user_id
        async with ctx.external_mutation_locks(connection_id):
            handle: Any = None
            local_id: str | None = None
            rotated_credential_issued = False
            try:
                record = await _invoke(
                    ctx.catalog.get_external_agent,
                    tenant_id,
                    connection_id,
                    owner_user_id=owner_filter,
                )
                if record is None:
                    raise _generic_error(404, "not_found")
                handle = await ctx.run_handle(tenant_id, _uuid_attribute(record, "run_id"))
                local_id = str(_uuid_attribute(record, "run_connection_id", "id"))
                if body.action == "revoke":
                    local, _ = await ctx.call_external(
                        handle,
                        "revoke_credentials",
                        local_id,
                        owner_id=str(principal.user_id),
                        tenant_id=str(tenant_id),
                        admin=principal.role == ROLE_ADMIN,
                    )
                    await _invoke(
                        ctx.catalog.revoke_external_credentials,
                        tenant_id,
                        connection_id,
                        owner_user_id=principal.user_id,
                        admin=principal.role == ROLE_ADMIN,
                    )
                    return {"ok": True, "revoked": int(local.get("revoked", 0))}
                await ctx.admit_run_write(handle)
                credential, audience = await ctx.call_external(
                    handle,
                    "rotate_personal_credential",
                    local_id,
                    owner_id=str(principal.user_id),
                    tenant_id=str(tenant_id),
                    admin=principal.role == ROLE_ADMIN,
                )
                rotated_credential_issued = True
                expires_at = datetime.fromisoformat(
                    str(credential["expires_at"]).replace("Z", "+00:00")
                )
                await _invoke(
                    ctx.catalog.replace_external_personal_credential,
                    tenant_id,
                    connection_id,
                    owner_user_id=principal.user_id,
                    token_hash=_hash_external_credential(str(credential["token"])),
                    scopes=list(_attribute(record, "scopes", default=()) or ()),
                    audience=audience,
                    expires_at=expires_at,
                    admin=principal.role == ROLE_ADMIN,
                )
            except HTTPException:
                raise
            except Exception as exc:
                ctx.log_error(
                    "hosted.external.credentials_failed",
                    request=request,
                    exc=exc,
                    tenant_id=str(tenant_id),
                    connection_id=str(connection_id),
                    action=body.action,
                    rotated_issued=rotated_credential_issued,
                )
                if rotated_credential_issued and handle is not None and local_id is not None:
                    try:
                        await ctx.call_external(
                            handle,
                            "revoke_credentials",
                            local_id,
                            owner_id=str(principal.user_id),
                            tenant_id=str(tenant_id),
                            admin=True,
                        )
                    except Exception as rollback_exc:
                        ctx.log_error(
                            "hosted.external.credentials_rollback_failed",
                            request=request,
                            exc=rollback_exc,
                            level=logging.CRITICAL,
                            tenant_id=str(tenant_id),
                            connection_id=str(connection_id),
                        )
                raise _generic_error(503, "service_unavailable") from None
        return credential
