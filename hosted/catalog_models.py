"""Typed record models, exceptions, validators, audit-chain helper, and row mappers."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
import hashlib
import json
import re
from typing import Any, Mapping
from uuid import UUID

from .audit_chain import GENESIS_AUDIT_HASH, build_chained_audit_entry


# set_config(..., true) is PostgreSQL's parameter-safe equivalent of
# ``SET LOCAL app.tenant_id = '<uuid>'`` and lasts only for this transaction.
TENANT_CONTEXT_SQL = "SELECT set_config('app.tenant_id', %s, true)"
_HASH_RE = re.compile(r"^[0-9a-f]{64}$")
_RUN_STATUSES = {
    "created",
    "starting",
    "running",
    "paused",
    "snapshot_failed",
    "stopped",
    "failed",
    "archived",
}
_ACTIVE_RUN_STATUSES = {"starting", "running", "paused", "snapshot_failed"}


class CatalogError(RuntimeError):
    pass


class CatalogConflict(CatalogError):
    pass


@dataclass(frozen=True)
class TenantRecord:
    id: UUID
    slug: str
    display_name: str
    status: str


@dataclass(frozen=True)
class UserRecord:
    id: UUID
    email_normalized: str
    display_name: str
    password_hash: str
    disabled_at: datetime | None = None
    created_at: datetime | None = None


@dataclass(frozen=True)
class MembershipRecord:
    tenant_id: UUID
    user_id: UUID
    role: str
    status: str


@dataclass(frozen=True)
class SessionRecord:
    id: UUID
    tenant_id: UUID
    user_id: UUID
    token_hash: str
    csrf_secret_hash: str
    expires_at: datetime
    revoked_at: datetime | None
    created_at: datetime | None = None


@dataclass(frozen=True)
class InvitationRecord:
    id: UUID
    tenant_id: UUID
    email_normalized: str
    role: str
    token_hash: str
    invited_by_user_id: UUID
    expires_at: datetime
    accepted_at: datetime | None
    revoked_at: datetime | None
    created_at: datetime | None = None


@dataclass(frozen=True)
class LoginThrottleReservation:
    """One atomically serialized login attempt across both throttle scopes."""

    tenant_active: bool
    account_failures: tuple[datetime, ...] = ()
    client_account_failures: tuple[datetime, ...] = ()
    reserved: bool = False


@dataclass(frozen=True)
class RunRecord:
    id: UUID
    tenant_id: UUID
    owner_user_id: UUID
    run_key: str
    display_name: str
    status: str
    schema_version: int
    engine_semantics_version: int
    catalog: Mapping[str, Any]
    snapshot_object_key: str | None
    snapshot_sha256: str | None
    snapshot_size_bytes: int | None
    writer_lease_owner: str | None
    writer_lease_token: UUID | None
    writer_lease_expires_at: datetime | None


@dataclass(frozen=True)
class ExternalAgentRecord:
    id: UUID
    tenant_id: UUID
    owner_user_id: UUID
    run_id: UUID
    run_connection_id: UUID
    display_name: str
    biography: str
    preferred_occupation: str
    tier: str
    scopes: tuple[str, ...]
    status: str
    actor_id: int | None
    last_seen_at: datetime | None
    lease_expires_at: datetime | None
    created_at: datetime | None


@dataclass(frozen=True)
class ExternalCredentialRecord:
    id: UUID
    tenant_id: UUID
    external_agent_id: UUID
    kind: str
    token_hash: str
    scopes: tuple[str, ...]
    audience: str
    expires_at: datetime
    revoked_at: datetime | None
    created_at: datetime | None


def _uuid(value: UUID | str, *, label: str) -> UUID:
    try:
        return value if isinstance(value, UUID) else UUID(str(value))
    except (TypeError, ValueError, AttributeError) as exc:
        raise ValueError(f"{label} must be a UUID") from exc


def _hash(value: str, *, label: str) -> str:
    normalized = str(value).lower()
    if not _HASH_RE.fullmatch(normalized):
        raise ValueError(f"{label} must be a lowercase SHA-256 hex digest")
    return normalized


def _advisory_lock_key(value: str) -> int:
    """Map a validated digest to PostgreSQL's signed 64-bit advisory key."""

    unsigned = int(value[:16], 16)
    return unsigned - (1 << 64) if unsigned >= (1 << 63) else unsigned


def _scope_advisory_lock_key(namespace: str, *values: object) -> int:
    digest = hashlib.sha256(
        "\x00".join((namespace, *(str(value) for value in values))).encode("utf-8")
    ).hexdigest()
    return _advisory_lock_key(digest)


def _append_chained_audit(
    connection: Any,
    *,
    tenant_id: UUID,
    actor_user_id: UUID | None,
    action: str,
    target_type: str,
    target_id: str | None,
    request_id: str | None,
    details: Mapping[str, Any] | None,
    created_at: datetime,
) -> int:
    """Append one chain entry while serializing writers for this tenant."""

    # The tenant-scoped transaction advisory lock is the writer lock for this
    # chain. The head read stays non-locking so the append-only runtime role
    # needs no UPDATE privilege on audit_log.
    connection.execute(
        "SELECT pg_advisory_xact_lock(%s)",
        (_scope_advisory_lock_key("audit-chain", tenant_id),),
    )
    head = _one(
        connection.execute(
            "SELECT tenant_sequence, entry_hash FROM audit_log "
            "WHERE tenant_id = %s AND tenant_sequence IS NOT NULL "
            "ORDER BY tenant_sequence DESC LIMIT 1",
            (str(tenant_id),),
        )
    )
    sequence = int(_row_value(head, "tenant_sequence", 0)) + 1 if head is not None else 1
    previous_hash = (
        str(_row_value(head, "entry_hash", 1)) if head is not None else GENESIS_AUDIT_HASH
    )
    entry = build_chained_audit_entry(
        tenant_id=str(tenant_id),
        tenant_sequence=sequence,
        previous_entry_hash=previous_hash,
        actor_user_id=(str(actor_user_id) if actor_user_id is not None else None),
        action=action,
        target_type=target_type,
        target_id=target_id,
        request_id=request_id,
        details=details,
        created_at=created_at,
    )
    payload = json.dumps(
        entry["details_json"],
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    )
    row = _one(
        connection.execute(
            "INSERT INTO audit_log "
            "(tenant_id, actor_user_id, action, target_type, target_id, "
            "request_id, details_json, created_at, tenant_sequence, "
            "previous_entry_hash, entry_hash) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s::jsonb, %s, %s, %s, %s) "
            "RETURNING id",
            (
                str(tenant_id),
                str(actor_user_id) if actor_user_id is not None else None,
                action,
                target_type,
                target_id,
                request_id,
                payload,
                created_at,
                sequence,
                previous_hash,
                entry["entry_hash"],
            ),
        )
    )
    if row is None:
        raise CatalogError("chained audit insert returned no id")
    return int(_row_value(row, "id", 0))


def _email(value: str) -> str:
    normalized = value.strip().lower()
    if len(normalized) > 320 or normalized.count("@") != 1:
        raise ValueError("invalid normalized email address")
    return normalized


def _role(value: str) -> str:
    if value not in {"observer", "agent_owner", "admin"}:
        raise ValueError("membership role must be observer, agent_owner, or admin")
    return value


def _row_value(row: Any, name: str, index: int | None = None) -> Any:
    if isinstance(row, Mapping):
        return row[name]
    try:
        return row[name]
    except (TypeError, KeyError, IndexError) as exc:
        if index is None:
            raise CatalogError("catalog connection must return mapping rows") from exc
        return row[index]


def _optional_row_value(row: Any, name: str, default: Any = None) -> Any:
    if isinstance(row, Mapping):
        return row.get(name, default)
    try:
        return row[name]
    except (TypeError, KeyError, IndexError):
        return default


def _one(cursor: Any) -> Any | None:
    return cursor.fetchone()


def _json_mapping(value: Any) -> Mapping[str, Any]:
    if isinstance(value, str):
        value = json.loads(value)
    if not isinstance(value, Mapping):
        raise CatalogError("catalog_json must decode to an object")
    return dict(value)


def _run(row: Any) -> RunRecord:
    lease_token = _row_value(row, "writer_lease_token")
    return RunRecord(
        id=_uuid(_row_value(row, "id"), label="run id"),
        tenant_id=_uuid(_row_value(row, "tenant_id"), label="tenant id"),
        owner_user_id=_uuid(_row_value(row, "owner_user_id"), label="owner user id"),
        run_key=str(_row_value(row, "run_key")),
        display_name=str(_row_value(row, "display_name")),
        status=str(_row_value(row, "status")),
        schema_version=int(_row_value(row, "schema_version")),
        engine_semantics_version=int(_row_value(row, "engine_semantics_version")),
        catalog=_json_mapping(_row_value(row, "catalog_json")),
        snapshot_object_key=_row_value(row, "snapshot_object_key"),
        snapshot_sha256=_row_value(row, "snapshot_sha256"),
        snapshot_size_bytes=_row_value(row, "snapshot_size_bytes"),
        writer_lease_owner=_row_value(row, "writer_lease_owner"),
        writer_lease_token=(
            _uuid(lease_token, label="writer lease token") if lease_token else None
        ),
        writer_lease_expires_at=_row_value(row, "writer_lease_expires_at"),
    )


def _text_array(value: Any) -> tuple[str, ...]:
    if value is None:
        return ()
    if isinstance(value, str):
        # psycopg normally decodes arrays. This fallback keeps fake catalog
        # connections useful without attempting a full PostgreSQL parser.
        value = value.strip("{}")
        return tuple(item for item in value.split(",") if item)
    return tuple(str(item) for item in value)


def _external_agent(row: Any) -> ExternalAgentRecord:
    actor_id = _optional_row_value(row, "actor_id")
    return ExternalAgentRecord(
        id=_uuid(_row_value(row, "id"), label="external agent id"),
        tenant_id=_uuid(_row_value(row, "tenant_id"), label="tenant id"),
        owner_user_id=_uuid(_row_value(row, "owner_user_id"), label="owner user id"),
        run_id=_uuid(_row_value(row, "run_id"), label="run id"),
        run_connection_id=_uuid(
            _row_value(row, "run_connection_id"), label="run connection id"
        ),
        display_name=str(_row_value(row, "display_name")),
        biography=str(_row_value(row, "biography")),
        preferred_occupation=str(_row_value(row, "preferred_occupation")),
        tier=str(_row_value(row, "tier")),
        scopes=_text_array(_row_value(row, "scopes")),
        status=str(_row_value(row, "status")),
        actor_id=int(actor_id) if actor_id is not None else None,
        last_seen_at=_optional_row_value(row, "last_seen_at"),
        lease_expires_at=_optional_row_value(row, "lease_expires_at"),
        created_at=_optional_row_value(row, "created_at"),
    )


def _external_credential(row: Any) -> ExternalCredentialRecord:
    return ExternalCredentialRecord(
        id=_uuid(_row_value(row, "id"), label="external credential id"),
        tenant_id=_uuid(_row_value(row, "tenant_id"), label="tenant id"),
        external_agent_id=_uuid(
            _row_value(row, "external_agent_id"), label="external agent id"
        ),
        kind=str(_row_value(row, "kind")),
        token_hash=str(_row_value(row, "token_hash")),
        scopes=_text_array(_row_value(row, "scopes")),
        audience=str(_row_value(row, "audience")),
        expires_at=_row_value(row, "expires_at"),
        revoked_at=_optional_row_value(row, "revoked_at"),
        created_at=_optional_row_value(row, "created_at"),
    )


def _session(row: Any) -> SessionRecord:
    return SessionRecord(
        id=_uuid(_row_value(row, "id"), label="session id"),
        tenant_id=_uuid(_row_value(row, "tenant_id"), label="tenant id"),
        user_id=_uuid(_row_value(row, "user_id"), label="user id"),
        token_hash=str(_row_value(row, "token_hash")),
        csrf_secret_hash=str(_row_value(row, "csrf_secret_hash")),
        expires_at=_row_value(row, "expires_at"),
        revoked_at=_row_value(row, "revoked_at"),
        created_at=_optional_row_value(row, "created_at"),
    )


def _invitation(row: Any) -> InvitationRecord:
    return InvitationRecord(
        id=_uuid(_row_value(row, "id"), label="invitation id"),
        tenant_id=_uuid(_row_value(row, "tenant_id"), label="tenant id"),
        email_normalized=str(_row_value(row, "email_normalized")),
        role=str(_row_value(row, "role")),
        token_hash=str(_row_value(row, "token_hash")),
        invited_by_user_id=_uuid(
            _row_value(row, "invited_by_user_id"), label="inviter user id"
        ),
        expires_at=_row_value(row, "expires_at"),
        accepted_at=_row_value(row, "accepted_at"),
        revoked_at=_row_value(row, "revoked_at"),
        created_at=_optional_row_value(row, "created_at"),
    )
