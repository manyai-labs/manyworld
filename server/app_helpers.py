"""Request schemas, hosted-safe redaction, and agent query helpers for server.app."""
from __future__ import annotations

from datetime import datetime, timezone
import hashlib
from pathlib import Path
import re
from typing import Any, Literal, Mapping

from fastapi import WebSocket
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from engine.store import load_json
from server.request_limits import same_origin


# Local research payloads (study launch drafts, oracle questions) stay far
# below this; the bound exists so no handler can buffer an unbounded body.
MAX_LOCAL_REQUEST_BODY_BYTES = 1_048_576


class AskBody(BaseModel):
    question: str


class ShockBody(BaseModel):
    kind: str
    trigger_type: str = "shock"
    trigger: dict = {}
    duration_ticks: int = 0
    params: dict = {}
    label: str = ""


class SpeedBody(BaseModel):
    delay_s: float = Field(ge=0.0, le=3600.0, allow_inf_nan=False)


class AdvanceOneBody(BaseModel):
    expected_run_id: str = Field(strict=True, pattern=r"^[a-zA-Z0-9_-]+$")
    expected_tick: int = Field(strict=True, ge=0)


class ParticipantControlBody(BaseModel):
    agent_id: int
    expected_tick: int


class ParticipantActionBody(BaseModel):
    expected_tick: int
    action: dict
    reasoning: str = ""


class ParticipantReleaseBody(BaseModel):
    expected_tick: int


_HOSTED_PATH_KEYS = frozenset({"path", "database", "db", "db_path"})
_HOSTED_PATH_KEY_SUFFIXES = (
    "_path", "_paths", "_dir", "_directory", "_file", "_root"
)
_FILESYSTEM_PATH_VALUE = re.compile(
    r"^(?!https?://)(?:(?:[A-Za-z]:[\\/]|\\\\|/(?!/))|[^\r\n]*[\\/])[^\r\n]*"
    r"\.(?:db|sqlite3?|json|jsonl|html|md|log|yaml|yml|txt|csv|parquet)$",
    re.IGNORECASE,
)


def _hosted_path_key(key: object) -> bool:
    name = str(key)
    return name in _HOSTED_PATH_KEYS or name.endswith(_HOSTED_PATH_KEY_SUFFIXES)


def _same_origin(ws: WebSocket, origin: str) -> bool:
    return same_origin(origin, ws.url)


def _hosted_safe_document(value: Any) -> Any:
    """Remove filesystem-bearing fields and values from a hosted JSON document."""
    if isinstance(value, dict):
        return {
            key: _hosted_safe_document(item)
            for key, item in value.items()
            if not _hosted_path_key(key)
        }
    if isinstance(value, list):
        return [_hosted_safe_document(item) for item in value]
    if isinstance(value, str) and _FILESYSTEM_PATH_VALUE.match(value.strip()):
        return "[redacted-path]"
    return value


def _acceptance_document(
    value: Any, *, hosted_safe: bool, stale: bool = False, retry_after: int | None = None
) -> Any:
    """Render an acceptance document, flagging a served cache entry as stale."""
    if not hosted_safe:
        return value
    document = _hosted_safe_document(value)
    if not stale:
        return document
    if isinstance(document, dict):
        document = {**document, "stale": True}
    headers = {"Retry-After": str(retry_after)} if retry_after is not None else None
    return JSONResponse(status_code=200, content=document, headers=headers)


def _report_artifact_metadata(path: str, tick: int) -> dict[str, Any]:
    report = Path(path)
    digest = hashlib.sha256()
    size = 0
    with report.open("rb") as handle:
        while chunk := handle.read(1024 * 1024):
            digest.update(chunk)
            size += len(chunk)
    return {
        "kind": "report",
        "tick": int(tick),
        "sha256": digest.hexdigest(),
        "size_bytes": size,
        "media_type": "text/html",
    }


def _utc_time(value: object) -> datetime | None:
    if value in (None, ""):
        return None
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def _agent_execution_document(
    *,
    latest_route: Mapping[str, Any] | None,
    readiness_mode: str,
    current_tick: int | None = None,
    connection: Mapping[str, Any] | None = None,
    latest_turn: Mapping[str, Any] | None = None,
    latest_submission: Mapping[str, Any] | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Describe the decision source using durable evidence, never configuration alone."""
    if connection is not None:
        current_time = now or datetime.now(timezone.utc)
        connection_status = str(connection.get("status") or "pending_actor")
        lease_expires_at = connection.get("lease_expires_at")
        lease_expiry = _utc_time(lease_expires_at)
        actor_id = connection.get("actor_id")
        receipt_is_current = (
            latest_submission is not None
            and str(latest_submission.get("status")) == "executed"
            and current_tick is not None
            and int(latest_submission.get("target_tick", -1)) == int(current_tick)
        )
        if actor_id is None or connection_status == "pending_actor":
            state = "hermes_pending"
        elif connection_status == "active" and (
            receipt_is_current
            or (lease_expiry is not None and lease_expiry > current_time)
        ):
            state = "hermes_connected"
        else:
            state = "offline_fallback"
        document: dict[str, Any] = {
            "source": "external",
            "state": state,
            "provider": None,
            "model": None,
            "purpose": "external_agent",
            "tick": None,
            "connection_status": connection_status,
            "last_seen_at": connection.get("last_seen_at"),
            "lease_expires_at": lease_expires_at,
            "latest_turn": dict(latest_turn) if latest_turn else None,
            "latest_receipt": dict(latest_submission) if latest_submission else None,
        }
        if latest_submission is not None:
            document["tick"] = latest_submission.get("target_tick")
        elif latest_turn is not None:
            document["tick"] = latest_turn.get("target_tick")
        return document

    if latest_route is not None:
        provider = str(latest_route.get("provider") or "scripted")
        lowered = provider.lower()
        if lowered in {"scripted", "mock"}:
            state = "scripted"
        elif lowered == "replay":
            state = "recorded_replay"
        else:
            state = "live"
        return {
            "source": "native",
            "state": state,
            "provider": provider,
            "model": latest_route.get("model"),
            "purpose": latest_route.get("purpose"),
            "tick": latest_route.get("tick"),
            "connection_status": None,
            "last_seen_at": None,
            "lease_expires_at": None,
            "latest_turn": None,
            "latest_receipt": {
                "kind": "llm_call",
                "id": latest_route.get("id"),
                "status": "recorded",
                "tick": latest_route.get("tick"),
            },
        }

    state = "awaiting_live" if str(readiness_mode).lower() == "network" else "scripted"
    return {
        "source": "native",
        "state": state,
        "provider": None,
        "model": None,
        "purpose": None,
        "tick": None,
        "connection_status": None,
        "last_seen_at": None,
        "lease_expires_at": None,
        "latest_turn": None,
        "latest_receipt": None,
    }


def _parse_submission_row(row: Mapping[str, Any]) -> dict[str, Any]:
    action = load_json(row["action_json"], {})
    validators = load_json(row["validator_results_json"], [])
    results = load_json(row["result_json"], [])
    return {
        "kind": "external_action",
        "id": str(row["id"]),
        "target_tick": int(row["target_tick"]),
        "status": str(row["status"]),
        "action_type": (
            str(action.get("type"))
            if isinstance(action, dict) and action.get("type")
            else None
        ),
        "validators": [
            {"validator": item.get("validator"), "ok": bool(item.get("ok"))}
            for item in validators
            if isinstance(item, dict)
        ],
        "result_count": len(results) if isinstance(results, list) else 0,
        "all_results_ok": (
            bool(results)
            and all(isinstance(item, dict) and bool(item.get("ok")) for item in results)
        ),
        "event_ids": load_json(row["event_ids_json"], []),
        "resulting_state_hash": row["resulting_state_hash"],
        "created_at": str(row["created_at"]),
        "completed_at": row["completed_at"],
    }


def build_agent_execution_maps(
    world: Any, store: Any
) -> tuple[dict[int, dict[str, Any]], dict[int, str]]:
    readiness_mode = str(world.gateway.readiness().get("mode") or "offline")
    latest_routes = {
        int(row["agent_id"]): dict(row)
        for row in store.query(
            "SELECT c.id,c.agent_id,c.provider,c.model,c.purpose,c.tick "
            "FROM llm_calls c JOIN ("
            "SELECT agent_id,MAX(id) AS id FROM llm_calls "
            "WHERE agent_id IS NOT NULL GROUP BY agent_id"
            ") latest ON latest.id=c.id"
        )
    }
    connections: dict[int, dict[str, Any]] = {}
    connection_ids: dict[int, str] = {}
    for row in store.query(
        "SELECT id,status,actor_id,last_seen_at,lease_expires_at FROM ("
        "SELECT id,status,actor_id,last_seen_at,lease_expires_at,"
        "ROW_NUMBER() OVER (PARTITION BY actor_id "
        "ORDER BY created_at DESC,id DESC) AS row_rank "
        "FROM external_agent_connections WHERE actor_id IS NOT NULL"
        ") WHERE row_rank=1"
    ):
        actor_id = int(row["actor_id"])
        connections[actor_id] = dict(row)
        connection_ids[actor_id] = str(row["id"])
    turns: dict[str, dict[str, Any]] = {}
    for row in store.query(
        "SELECT connection_id,target_tick,status,projection_hash,"
        "action_catalog_version,deadline_at,updated_at FROM ("
        "SELECT connection_id,target_tick,status,projection_hash,"
        "action_catalog_version,deadline_at,updated_at,"
        "ROW_NUMBER() OVER (PARTITION BY connection_id "
        "ORDER BY created_at DESC,id DESC) AS row_rank "
        "FROM external_agent_turns"
        ") WHERE row_rank=1"
    ):
        turns[str(row["connection_id"])] = {
            "target_tick": int(row["target_tick"]),
            "status": str(row["status"]),
            "projection_hash": str(row["projection_hash"]),
            "catalog_version": str(row["action_catalog_version"]),
            "deadline_at": str(row["deadline_at"]),
            "updated_at": str(row["updated_at"]),
        }
    submissions: dict[str, dict[str, Any]] = {}
    for row in store.query(
        "SELECT id,connection_id,target_tick,status,action_json,"
        "validator_results_json,result_json,event_ids_json,resulting_state_hash,"
        "created_at,completed_at FROM ("
        "SELECT id,connection_id,target_tick,status,action_json,"
        "validator_results_json,result_json,event_ids_json,resulting_state_hash,"
        "created_at,completed_at,"
        "ROW_NUMBER() OVER (PARTITION BY connection_id "
        "ORDER BY created_at DESC,id DESC) AS row_rank "
        "FROM external_action_submissions"
        ") WHERE row_rank=1"
    ):
        submissions[str(row["connection_id"])] = _parse_submission_row(row)
    agent_ids = {int(row["id"]) for row in store.query("SELECT id FROM agents")}
    execution = {}
    for agent_id in agent_ids:
        connection = connections.get(agent_id)
        connection_id = connection_ids.get(agent_id)
        execution[agent_id] = _agent_execution_document(
            latest_route=latest_routes.get(agent_id),
            readiness_mode=readiness_mode,
            current_tick=store.tick,
            connection=connection,
            latest_turn=turns.get(connection_id) if connection_id else None,
            latest_submission=submissions.get(connection_id) if connection_id else None,
        )
    return execution, connection_ids


def query_external_activity(
    store: Any, connection_id: str | None
) -> dict[str, list[dict[str, Any]]]:
    if connection_id is None:
        return {"turns": [], "receipts": []}
    turns = [
        {
            "target_tick": int(row["target_tick"]),
            "status": str(row["status"]),
            "projection_hash": str(row["projection_hash"]),
            "catalog_version": str(row["action_catalog_version"]),
            "deadline_at": str(row["deadline_at"]),
            "updated_at": str(row["updated_at"]),
        }
        for row in store.query(
            "SELECT target_tick,status,projection_hash,action_catalog_version,"
            "deadline_at,updated_at FROM external_agent_turns "
            "WHERE connection_id=? ORDER BY created_at DESC,id DESC LIMIT 10",
            (connection_id,),
        )
    ]
    receipts = [
        _parse_submission_row(row)
        for row in store.query(
            "SELECT id,target_tick,status,action_json,validator_results_json,"
            "result_json,event_ids_json,resulting_state_hash,created_at,completed_at "
            "FROM external_action_submissions WHERE connection_id=? "
            "ORDER BY created_at DESC,id DESC LIMIT 10",
            (connection_id,),
        )
    ]
    return {"turns": turns, "receipts": receipts}


def query_agent_output_page(
    world: Any,
    store: Any,
    agent_id: int,
    kind: Literal["model", "action"],
    limit: int,
    before_id: int | None = None,
    *,
    hosted_safe: bool,
) -> dict[str, Any]:
    cursor_clause = " AND id<?" if before_id is not None else ""
    params: list[Any] = [agent_id]
    if before_id is not None:
        params.append(before_id)
    params.append(limit + 1)
    if kind == "model":
        rows = store.query(
            "SELECT * FROM llm_calls WHERE agent_id=?"
            + cursor_clause
            + " ORDER BY id DESC LIMIT ?",
            params,
        )
        items = []
        for row in rows[:limit]:
            item: dict[str, Any] = {
                "id": int(row["id"]),
                "tick": int(row["tick"]),
                "role": row["role"],
                "purpose": row["purpose"],
                "provider": row["provider"],
                "model": row["model"],
                "cached": bool(row["cached"]),
                "cost_usd": float(row["cost_usd"] or 0.0),
                "latency_ms": row["latency_ms"],
            }
            if not hosted_safe:
                item.update(
                    {
                        "request": load_json(row["request_json"], {}),
                        "response": load_json(row["response_json"], {}),
                    }
                )
            items.append(item)
    else:
        rows = store.query(
            "SELECT * FROM action_proposals WHERE actor_id=?"
            + cursor_clause
            + " ORDER BY id DESC LIMIT ?",
            params,
        )
        comm_policy = None
        comm_principal = None
        current_tick = int(store.tick)
        if hosted_safe:
            from communications.policy import CommunicationPolicy, MessageField
            from server.projections.envelope import ordinary_principal_for_store

            comm_policy = CommunicationPolicy(store)
            comm_principal = ordinary_principal_for_store(store, getattr(world, "config", None))
        from server.projections.decisions import redact_firm_finance_action_result
        from server.projections.education import PRIVATE_ACTION_TYPES, private_action_receipt

        items = []
        for row in rows[:limit]:
            payload = load_json(row["payload_json"], {})
            result = redact_firm_finance_action_result(
                store, row["action_type"], load_json(row["result_json"], None)
            )
            rationale = None if hosted_safe else row["rationale_summary"]
            if row["action_type"] in PRIVATE_ACTION_TYPES:
                payload, result = private_action_receipt(row["action_type"], result)
                rationale = None
            if hosted_safe and isinstance(payload, dict):
                payload = dict(payload)
                payload.pop("rationale_summary", None)
                if str(row["action_type"] or "") in {
                    "send_message",
                    "reply_message",
                    "forward_message",
                }:
                    msg_id = result.get("message_id") if isinstance(result, dict) else None
                    body_ok = (
                        msg_id is not None
                        and comm_policy is not None
                        and comm_principal is not None
                        and comm_policy.can_read_field(
                            comm_principal, int(msg_id), MessageField.BODY, current_tick
                        ).allowed
                    )
                    if not body_ok:
                        payload.pop("body", None)
                        payload.pop("subject", None)
                        payload.pop("audience", None)
            items.append(
                {
                    "id": int(row["id"]),
                    "tick": int(row["tick"]),
                    "action_type": row["action_type"],
                    "validation_status": row["validation_status"],
                    "model_call_id": row["model_call_id"],
                    "rationale": rationale,
                    "payload": payload,
                    "evidence_event_ids": load_json(row["evidence_event_ids_json"], []),
                    "result": result,
                }
            )
    return {
        "kind": kind,
        "items": items,
        "next_before_id": items[-1]["id"] if len(rows) > limit else None,
    }


def query_agent_output_counts(store: Any, agent_id: int) -> dict[str, int]:
    row = store.query_one(
        "SELECT "
        "(SELECT COUNT(*) FROM llm_calls WHERE agent_id=?) AS model_calls, "
        "(SELECT COUNT(*) FROM action_proposals WHERE actor_id=?) AS actions, "
        "(SELECT COUNT(*) FROM action_proposals WHERE actor_id=? "
        " AND validation_status='accepted') AS accepted_actions, "
        "(SELECT COUNT(*) FROM action_proposals WHERE actor_id=? "
        " AND validation_status='rejected') AS rejected_actions, "
        "(SELECT COUNT(*) FROM action_proposals WHERE actor_id=? "
        " AND model_call_id IS NULL) AS deterministic_actions, "
        "(SELECT COUNT(*) FROM messages WHERE agent_id=?) AS messages, "
        "(SELECT COUNT(*) FROM memories WHERE agent_id=?) AS memories, "
        "(SELECT COUNT(*) FROM events WHERE subject_type='agent' AND subject_id=? "
        " AND kind IN ('belief_updated','belief_update_normalized',"
        "'belief_update_rejected')) AS belief_updates, "
        "(SELECT COUNT(*) FROM information_items WHERE author_agent_id=?) "
        " AS authored_information_items",
        (agent_id,) * 9,
    )
    return {key: int(row[key] or 0) for key in row.keys()}
