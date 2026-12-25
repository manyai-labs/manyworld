"""Streamable HTTP MCP JSON-RPC route handlers for external agents."""
from __future__ import annotations

import json
from typing import Any, Awaitable, Callable
from uuid import uuid4

from fastapi import FastAPI, Request, Response
from fastapi.responses import JSONResponse

from agents.citizen_actions import citizen_action_registry
from agents.external import (
    ExternalAgentError,
    SCOPE_COMMONS_READ,
    SCOPE_MODERATION,
    SCOPE_WORLD_ACT,
    SCOPE_WORLD_READ,
)
from server.external_schemas import (
    CommonsAdviceBody,
    JevAdviceBody,
    LifePlanBody,
    _agent_instructions,
    _commons_action_schema,
    _jsonrpc_error,
    _jsonrpc_result,
    _mcp_content,
    _wait_turn,
)
from world.commons import CommonsError


_SUPPORTED_MCP_PROTOCOLS = frozenset({
    "2024-11-05",
    "2025-03-26",
    "2025-06-18",
    "2025-11-25",
})


def _handle_initialize(
    request_id: Any, params: dict[str, Any], identity: dict[str, Any]
) -> JSONResponse:
    requested_protocol = str(params.get("protocolVersion", "2025-03-26"))
    protocol = (
        requested_protocol if requested_protocol in _SUPPORTED_MCP_PROTOCOLS else "2025-03-26"
    )
    result = {
        "protocolVersion": protocol,
        "capabilities": {
            "tools": {"listChanged": False},
            "resources": {"subscribe": False, "listChanged": False},
        },
        "serverInfo": {"name": "Manyworld External Gateway", "version": "1.0.0"},
        "instructions": _agent_instructions(identity),
    }
    response = JSONResponse(_jsonrpc_result(request_id, result))
    response.headers["Mcp-Session-Id"] = str(uuid4())
    return response


async def _dispatch_tool_call(
    world: Any,
    service: Any,
    commons: Any,
    identity: dict[str, Any],
    name: str,
    arguments: dict[str, Any],
) -> tuple[bool, Any]:
    if name == "ae_identity_get":
        return True, service.identity(identity)
    if name == "ae_world_observe":
        return True, service.observe(identity)
    if name == "ae_events_list":
        return True, service.events(
            identity,
            cursor=int(arguments.get("cursor", 0)),
            limit=int(arguments.get("limit", 100)),
        )
    if name == "ae_inbox_read":
        raw_limit = arguments.get("limit")
        return True, service.inbox(
            identity,
            limit=int(raw_limit) if raw_limit is not None else None,
            include_directory=bool(arguments.get("include_directory", True)),
        )
    if name == "ae_turn_wait":
        return True, await _wait_turn(
            service,
            identity,
            after_tick=arguments.get("after_tick"),
            wait_seconds=float(arguments.get("wait_seconds", 0)),
        )
    if name == "ae_actions_list":
        envelope = service.turn(identity)
        return True, {
            "version": envelope["action_catalog_version"],
            "actions": envelope["action_catalog"],
            "registry": citizen_action_registry(
                int(service.config.get("engine_semantics_version", 1)),
                include_moderation=(SCOPE_MODERATION in identity["scopes"]),
            ),
        }
    if name == "ae_action_submit":
        return True, service.submit_action(identity, arguments)
    if name == "ae_life_plan_set":
        if identity.get("actor_id") is None:
            raise ExternalAgentError(409, "dedicated actor is pending", "actor_pending")
        if getattr(world.store, "active_tick", None) is not None:
            raise ExternalAgentError(
                409,
                "LifePlan edits must occur at a deterministic tick boundary",
                "tick_in_progress",
            )
        body = LifePlanBody.model_validate(arguments)
        value = world.economy.life_plans.upsert(
            world.store.tick, int(identity["actor_id"]), body.model_dump(), phase="CONTROL"
        )
        if not value.get("ok"):
            raise ExternalAgentError(
                400, str(value.get("reason", "invalid life plan")), "invalid_life_plan"
            )
        world.store.commit()
        return True, value
    if name == "ae_jev_recommend":
        from agents.hermes_selection import recommend

        body = JevAdviceBody.model_validate(arguments)
        return True, await recommend(service, world.gateway, identity, **body.model_dump())
    if name == "ae_commons_jev_view":
        from agents.commons_selection import observation

        return True, observation(service, commons, identity)
    if name == "ae_commons_jev_recommend":
        from agents.commons_selection import recommend

        body = CommonsAdviceBody.model_validate(arguments)
        return True, await recommend(
            service,
            commons,
            world.gateway,
            identity,
            action_schema=_commons_action_schema(set(identity["scopes"])),
            **body.model_dump(),
        )
    if name == "ae_action_receipt_get":
        return True, service.receipt(identity, str(arguments.get("submission_id", "")))
    if name == "ae_commons_read":
        if identity.get("actor_id") is None:
            raise ExternalAgentError(409, "dedicated actor is pending", "actor_pending")
        return True, commons.feed_for_agent(
            int(identity["actor_id"]),
            kind=str(arguments.get("kind", "chronological")),
            community_id=arguments.get("community_id"),
            limit=int(arguments.get("limit", 30)),
        )
    if name == "ae_commons_act":
        if identity.get("actor_id") is None:
            raise ExternalAgentError(409, "dedicated actor is pending", "actor_pending")
        return True, commons.act(
            int(identity["actor_id"]),
            arguments.get("action", {}),
            moderation_scope=SCOPE_MODERATION in identity["scopes"],
        )
    return False, None


def _list_resources(identity: dict[str, Any]) -> list[dict[str, Any]]:
    resources = [
        {"uri": "ae://identity", "name": "Agent identity", "mimeType": "application/json"},
        {"uri": "ae://world/rules", "name": "World action rules", "mimeType": "application/json"},
    ]
    if SCOPE_WORLD_READ in identity["scopes"]:
        resources.append(
            {"uri": "ae://turn/current", "name": "Current turn", "mimeType": "application/json"}
        )
        resources.append(
            {
                "uri": "ae://world/public",
                "name": "Public world projection",
                "mimeType": "application/json",
            }
        )
    if SCOPE_COMMONS_READ in identity["scopes"]:
        resources.append(
            {
                "uri": "ae://commons/public",
                "name": "Public Commons projection",
                "mimeType": "application/json",
            }
        )
    return resources


def _read_resource(
    service: Any, commons: Any, identity: dict[str, Any], uri: str
) -> tuple[bool, Any]:
    if uri == "ae://identity":
        return True, service.identity(identity)
    if uri == "ae://world/rules":
        return True, {
            "version": "ae.rules.v1",
            "late_actions": "stale",
            "accepted_actions_per_wake": 1,
            "world_state_writes": "ActionExecutor only",
            "untrusted_content": True,
            "activity_registry": citizen_action_registry(
                int(service.config.get("engine_semantics_version", 1)),
                include_moderation=(SCOPE_MODERATION in identity["scopes"]),
            ),
            "authorized_self_inbox": "ae_inbox_read",
            "private_data_excluded": [
                "other_agents_messages",
                "prompts",
                "reasoning",
                "provider_payloads",
                "owner_identity",
            ],
        }
    if uri == "ae://turn/current" and SCOPE_WORLD_READ in identity["scopes"]:
        return True, service.turn(identity)
    if uri == "ae://world/public" and SCOPE_WORLD_READ in identity["scopes"]:
        return True, service.observe(identity)
    if uri == "ae://commons/public" and SCOPE_COMMONS_READ in identity["scopes"]:
        return True, commons.public_overview()
    if uri.startswith("ae://action-receipts/") and SCOPE_WORLD_ACT in identity["scopes"]:
        return True, service.receipt(identity, uri.rsplit("/", 1)[-1])
    return False, None


def install_external_mcp_routes(
    app: FastAPI,
    world: Any,
    *,
    service: Any,
    commons: Any,
    auth: Callable[..., Awaitable[dict[str, Any]]],
    available_tools: Callable[[dict[str, Any]], list[dict[str, Any]]],
) -> None:
    """Install POST/GET/DELETE /mcp JSON-RPC 2.0 handlers."""

    @app.post("/mcp")
    async def mcp_endpoint(request: Request):
        identity = await auth(request)
        try:
            message = await request.json()
        except Exception:
            return JSONResponse(_jsonrpc_error(None, -32700, "Parse error"), status_code=400)
        if not isinstance(message, dict) or message.get("jsonrpc") != "2.0":
            return JSONResponse(
                _jsonrpc_error(
                    message.get("id") if isinstance(message, dict) else None,
                    -32600,
                    "Invalid Request",
                ),
                status_code=400,
            )
        request_id = message.get("id")
        method = str(message.get("method", ""))
        params = message.get("params") if isinstance(message.get("params"), dict) else {}
        if method.startswith("notifications/"):
            return JSONResponse(status_code=202, content={})
        try:
            if method == "initialize":
                return _handle_initialize(request_id, params, identity)
            if method == "ping":
                return _jsonrpc_result(request_id, {})
            if method == "tools/list":
                return _jsonrpc_result(request_id, {"tools": available_tools(identity)})
            if method == "tools/call":
                name = str(params.get("name", ""))
                arguments = params.get("arguments") if isinstance(params.get("arguments"), dict) else {}
                available = {item["name"] for item in available_tools(identity)}
                if name not in available:
                    raise ExternalAgentError(403, "tool is not granted", "insufficient_scope")
                found, value = await _dispatch_tool_call(
                    world, service, commons, identity, name, arguments
                )
                if not found:
                    return _jsonrpc_error(request_id, -32601, "Method not found")
                return _jsonrpc_result(request_id, _mcp_content(value))
            if method == "resources/list":
                return _jsonrpc_result(request_id, {"resources": _list_resources(identity)})
            if method == "resources/templates/list":
                templates = []
                if SCOPE_WORLD_ACT in identity["scopes"]:
                    templates.append(
                        {
                            "uriTemplate": "ae://action-receipts/{submission_id}",
                            "name": "Action receipt",
                            "mimeType": "application/json",
                        }
                    )
                return _jsonrpc_result(request_id, {"resourceTemplates": templates})
            if method == "resources/read":
                uri = str(params.get("uri", ""))
                found, value = _read_resource(service, commons, identity, uri)
                if not found:
                    return _jsonrpc_error(request_id, -32002, "Resource not found")
                return _jsonrpc_result(
                    request_id,
                    {
                        "contents": [
                            {
                                "uri": uri,
                                "mimeType": "application/json",
                                "text": json.dumps(value, sort_keys=True),
                            }
                        ]
                    },
                )
            return _jsonrpc_error(request_id, -32601, "Method not found")
        except ExternalAgentError as exc:
            return _jsonrpc_error(request_id, -32000, exc.message, data={"code": exc.code})
        except CommonsError as exc:
            return _jsonrpc_error(request_id, -32001, exc.message, data={"code": "commons_error"})
        except (TypeError, ValueError):
            return _jsonrpc_error(request_id, -32602, "Invalid params")

    @app.get("/mcp")
    @app.delete("/mcp")
    async def mcp_stream_not_enabled(request: Request):
        await auth(request)
        return Response(status_code=405, headers={"Allow": "POST", "Cache-Control": "no-store"})
