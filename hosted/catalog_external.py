"""External agent connections, credentials, OAuth clients, and policy catalog operations."""
from __future__ import annotations

import base64
from datetime import datetime, timedelta
import json
import re
from typing import Any, Mapping, Sequence
from uuid import UUID, uuid4

from .catalog_models import (
    CatalogConflict,
    CatalogError,
    ExternalAgentRecord,
    ExternalCredentialRecord,
    _external_agent,
    _external_credential,
    _hash,
    _one,
    _row_value,
    _scope_advisory_lock_key,
    _uuid,
)
from .migrations import _transaction

_CURSOR_TOKEN_RE = re.compile(r"^[A-Za-z0-9_-]{1,256}$")


class InvalidCursorError(ValueError):
    """Raised when a keyset pagination cursor is syntactically or semantically invalid."""


class _CatalogExternalMixin:
    _connection: Any
    tenant_transaction: Any
    oauth_client_ttl: timedelta
    _max_oauth_clients: Any

    def create_external_agent_with_credential(
        self,
        tenant_id: UUID | str,
        *,
        owner_user_id: UUID | str,
        run_id: UUID | str,
        run_connection_id: UUID | str,
        display_name: str,
        biography: str,
        preferred_occupation: str,
        tier: str,
        scopes: Sequence[str],
        token_hash: str,
        credential_expires_at: datetime,
        audience: str = "agent-economy",
        external_agent_id: UUID | None = None,
        credential_id: UUID | None = None,
        max_agents_per_run: int | None = None,
        max_agents_per_user: int | None = None,
        ignore_tenant_quota: bool = False,
    ) -> tuple[ExternalAgentRecord, ExternalCredentialRecord]:
        """Create one owner-scoped connection, PAT, binding, and audit atomically."""

        tenant = _uuid(tenant_id, label="tenant id")
        owner = _uuid(owner_user_id, label="owner user id")
        run = _uuid(run_id, label="run id")
        run_connection = _uuid(run_connection_id, label="run connection id")
        external_agent = external_agent_id or run_connection
        credential = credential_id or uuid4()
        if tier not in {"observer", "commons", "actor"}:
            raise ValueError("invalid external-agent tier")
        clean_scopes = tuple(sorted({str(scope) for scope in scopes}))
        allowed = {
            "observer": {"world.read", "commons.read"},
            "commons": {"commons.read", "commons.write", "moderation.act"},
            "actor": {
                "world.read",
                "world.act",
                "commons.read",
                "commons.write",
                "moderation.act",
            },
        }[tier]
        if not set(clean_scopes).issubset(allowed):
            raise ValueError("external-agent scopes exceed the tier")
        validated_hash = _hash(token_hash, label="external credential token hash")
        name = display_name.strip()[:80]
        if not name:
            raise ValueError("external-agent display name is required")
        audit_details = json.dumps(
            {"run_id": str(run), "tier": tier, "scopes": list(clean_scopes)},
            sort_keys=True,
            separators=(",", ":"),
        )
        with self.tenant_transaction(tenant) as connection:
            connection.execute(
                "SELECT pg_advisory_xact_lock(%s)",
                (_scope_advisory_lock_key("external-agent", tenant, run),),
            )
            authorized = _one(connection.execute(
                "SELECT m.role,t.max_external_agents_per_run FROM memberships m "
                "JOIN tenants t ON t.id=m.tenant_id JOIN runs r ON r.tenant_id=t.id "
                "WHERE m.tenant_id=%s AND m.user_id=%s AND m.status='active' "
                "AND m.role IN ('agent_owner','admin') AND r.id=%s AND t.status='active'",
                (str(tenant), str(owner), str(run)),
            ))
            if authorized is None:
                raise CatalogConflict("external-agent creation is not authorized")
            raw_quota = _row_value(authorized, "max_external_agents_per_run", 1)
            quota = None if ignore_tenant_quota else (int(raw_quota) if raw_quota is not None else None)
            if quota is not None or max_agents_per_run is not None:
                active = int(_row_value(_one(connection.execute(
                    "SELECT COUNT(*) AS count FROM external_agents WHERE tenant_id=%s "
                    "AND run_id=%s AND status<>'revoked'",
                    (str(tenant), str(run)),
                )), "count", 0))
                if max_agents_per_run is not None and active >= int(max_agents_per_run):
                    raise CatalogConflict("season_agent_quota_reached")
                if quota is not None and active >= quota:
                    raise CatalogConflict("external-agent quota exceeded")
            if max_agents_per_user is not None:
                owned = int(_row_value(_one(connection.execute(
                    "SELECT COUNT(*) AS count FROM external_agents WHERE tenant_id=%s "
                    "AND run_id=%s AND owner_user_id=%s AND status<>'revoked'",
                    (str(tenant), str(run), str(owner)),
                )), "count", 0))
                if owned >= int(max_agents_per_user):
                    raise CatalogConflict("user_agent_quota_reached")
            row = _one(connection.execute(
                "WITH created_agent AS ("
                " INSERT INTO external_agents(id,tenant_id,owner_user_id,run_id,run_connection_id,"
                " display_name,biography,preferred_occupation,tier,scopes,status)"
                " VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING *"
                "), created_credential AS ("
                " INSERT INTO external_agent_credentials(id,tenant_id,external_agent_id,kind,"
                " token_hash,scopes,audience,expires_at)"
                " SELECT %s,tenant_id,id,'personal',%s,%s,%s,%s FROM created_agent RETURNING *"
                "), created_binding AS ("
                " INSERT INTO external_actor_bindings(id,tenant_id,external_agent_id,run_id,status)"
                " SELECT %s,tenant_id,id,run_id,'scheduled' FROM created_agent WHERE tier<>'observer'"
                " RETURNING id"
                "), audited AS ("
                " INSERT INTO external_security_audit_events(tenant_id,external_agent_id,"
                " actor_user_id,event_kind,outcome,details_json)"
                " SELECT tenant_id,id,owner_user_id,'connection.created','changed',%s::jsonb"
                " FROM created_agent RETURNING 1"
                ") SELECT created_agent.* FROM created_agent CROSS JOIN audited",
                (
                    str(external_agent),
                    str(tenant),
                    str(owner),
                    str(run),
                    str(run_connection),
                    name,
                    biography.strip()[:500],
                    preferred_occupation.strip()[:80],
                    tier,
                    list(clean_scopes),
                    "active" if tier == "observer" else "pending_actor",
                    str(credential),
                    validated_hash,
                    list(clean_scopes),
                    audience[:200],
                    credential_expires_at,
                    str(uuid4()),
                    audit_details,
                ),
            ))
            credential_row = _one(connection.execute(
                "SELECT * FROM external_agent_credentials WHERE tenant_id=%s AND id=%s",
                (str(tenant), str(credential)),
            ))
        if row is None or credential_row is None:
            raise CatalogError("external agent creation returned no record")
        return _external_agent(row), _external_credential(credential_row)

    def register_external_oauth_client(
        self,
        *,
        client_name: str,
        redirect_uris: Sequence[str],
        grant_types: Sequence[str],
        response_types: Sequence[str],
        token_endpoint_auth_method: str = "none",
    ) -> Mapping[str, Any]:
        """Register public MCP OAuth metadata before any tenant is selected."""
        name = str(client_name).strip()[:200]
        redirects = tuple(sorted({str(value).strip() for value in redirect_uris}))
        grants = tuple(sorted({str(value).strip() for value in grant_types}))
        responses = tuple(sorted({str(value).strip() for value in response_types}))
        if not name or not 1 <= len(redirects) <= 10:
            raise ValueError("invalid OAuth client metadata")
        if (
            not set(grants).issubset({"authorization_code", "refresh_token"})
            or "authorization_code" not in grants
            or responses != ("code",)
            or token_endpoint_auth_method != "none"
        ):
            raise ValueError("unsupported OAuth public-client metadata")
        client_id = f"ae_client_{uuid4()}"
        with self._connection() as connection:
            with _transaction(connection):
                # Serialize anonymous registration admission across app workers.
                # A fixed advisory namespace avoids per-client durable lock rows.
                connection.execute("SELECT pg_advisory_xact_lock(1095062081, 7591)")
                # Reclaim expired dynamic client registrations and compute the
                # live count atomically in one statement so stale rows cannot
                # permanently exhaust DCR.
                count = _one(connection.execute(
                    "WITH pruned AS ("
                    " DELETE FROM external_oauth_clients"
                    " WHERE created_at < clock_timestamp() - (%s * interval '1 second')"
                    " RETURNING 1"
                    ") SELECT (SELECT COUNT(*) FROM external_oauth_clients)"
                    " - (SELECT COUNT(*) FROM pruned) AS total",
                    (int(self.oauth_client_ttl.total_seconds()),),
                ))
                if count is None or int(_row_value(count, "total", 0)) >= self._max_oauth_clients():
                    raise CatalogError("OAuth client registration capacity reached")
                row = _one(connection.execute(
                    "INSERT INTO external_oauth_clients(client_id,client_name,redirect_uris,"
                    "grant_types,response_types,token_endpoint_auth_method) "
                    "VALUES(%s,%s,%s,%s,%s,'none') RETURNING *",
                    (client_id, name, list(redirects), list(grants), list(responses)),
                ))
        if row is None:
            raise CatalogError("OAuth client registration returned no record")
        return {
            "client_id": str(_row_value(row, "client_id", 0)),
            "client_name": str(_row_value(row, "client_name", 1)),
            "redirect_uris": list(_row_value(row, "redirect_uris", 2)),
            "grant_types": list(_row_value(row, "grant_types", 3)),
            "response_types": list(_row_value(row, "response_types", 4)),
            "token_endpoint_auth_method": str(
                _row_value(row, "token_endpoint_auth_method", 5)
            ),
        }

    def get_external_oauth_client(self, client_id: str) -> Mapping[str, Any] | None:
        value = str(client_id).strip()
        if not 16 <= len(value) <= 200:
            return None
        with self._connection() as connection:
            with _transaction(connection):
                row = _one(connection.execute(
                    "SELECT client_id,client_name,redirect_uris,grant_types,response_types,"
                    "token_endpoint_auth_method FROM external_oauth_clients WHERE client_id=%s",
                    (value,),
                ))
        if row is None:
            return None
        return {
            "client_id": str(_row_value(row, "client_id", 0)),
            "client_name": str(_row_value(row, "client_name", 1)),
            "redirect_uris": list(_row_value(row, "redirect_uris", 2)),
            "grant_types": list(_row_value(row, "grant_types", 3)),
            "response_types": list(_row_value(row, "response_types", 4)),
            "token_endpoint_auth_method": str(
                _row_value(row, "token_endpoint_auth_method", 5)
            ),
        }

    def get_external_agent_policy(self, tenant_id: UUID | str) -> dict[str, int | None]:
        tenant = _uuid(tenant_id, label="tenant id")
        with self.tenant_transaction(tenant) as connection:
            row = _one(connection.execute(
                "SELECT max_external_agents_per_run FROM tenants WHERE id=%s",
                (str(tenant),),
            ))
        if row is None:
            raise CatalogError("tenant policy is unavailable")
        raw_val = _row_value(row, "max_external_agents_per_run", 0)
        return {
            "max_external_agents_per_run": int(raw_val) if raw_val is not None else None
        }

    def set_external_agent_policy(
        self,
        tenant_id: UUID | str,
        *,
        actor_user_id: UUID | str,
        max_external_agents_per_run: int | None,
    ) -> dict[str, int | None]:
        tenant = _uuid(tenant_id, label="tenant id")
        actor = _uuid(actor_user_id, label="actor user id")
        if max_external_agents_per_run is None:
            quota: int | None = None
        else:
            if isinstance(max_external_agents_per_run, bool):
                raise ValueError("external-agent quota must be an integer or null")
            quota = int(max_external_agents_per_run)
            if not 0 <= quota <= 10_000:
                raise ValueError("external-agent quota must be between 0 and 10000")
        with self.tenant_transaction(tenant) as connection:
            admin = _one(connection.execute(
                "SELECT 1 FROM memberships WHERE tenant_id=%s AND user_id=%s "
                "AND status='active' AND role='admin'",
                (str(tenant), str(actor)),
            ))
            if admin is None:
                raise CatalogConflict("external-agent policy requires an administrator")
            row = _one(connection.execute(
                "UPDATE tenants SET max_external_agents_per_run=%s,"
                "updated_at=clock_timestamp() WHERE id=%s "
                "RETURNING max_external_agents_per_run",
                (quota, str(tenant)),
            ))
            connection.execute(
                "INSERT INTO external_security_audit_events(tenant_id,actor_user_id,"
                "event_kind,outcome,details_json) VALUES(%s,%s,'policy.quota_changed',"
                "'changed',%s::jsonb)",
                (
                    str(tenant),
                    str(actor),
                    json.dumps({"max_external_agents_per_run": quota}, sort_keys=True),
                ),
            )
        if row is None:
            raise CatalogError("tenant policy update returned no record")
        raw_val = _row_value(row, "max_external_agents_per_run", 0)
        return {
            "max_external_agents_per_run": int(raw_val) if raw_val is not None else None
        }

    def get_external_agent(
        self,
        tenant_id: UUID | str,
        external_agent_id: UUID | str,
        *,
        owner_user_id: UUID | str | None = None,
    ) -> ExternalAgentRecord | None:
        tenant = _uuid(tenant_id, label="tenant id")
        agent = _uuid(external_agent_id, label="external agent id")
        owner = _uuid(owner_user_id, label="owner user id") if owner_user_id else None
        with self.tenant_transaction(tenant) as connection:
            row = _one(connection.execute(
                "SELECT * FROM external_agents WHERE tenant_id=%s AND id=%s "
                "AND (%s::uuid IS NULL OR owner_user_id=%s::uuid)",
                (
                    str(tenant),
                    str(agent),
                    str(owner) if owner else None,
                    str(owner) if owner else None,
                ),
            ))
        return None if row is None else _external_agent(row)

    def lookup_external_agent_by_id(
        self,
        external_agent_id: UUID | str,
    ) -> ExternalAgentRecord | None:
        """Resolve an unguessable public connection UUID before entering tenant RLS."""
        agent = _uuid(external_agent_id, label="external agent id")
        with self._connection() as connection:
            with _transaction(connection):
                row = _one(connection.execute(
                    "SELECT hosted_external_agent_tenant(%s) AS tenant_id",
                    (str(agent),),
                ))
        tenant_value = None if row is None else _row_value(row, "tenant_id", 0)
        if tenant_value is None:
            return None
        return self.get_external_agent(_uuid(tenant_value, label="tenant id"), agent)

    def has_active_external_personal_credential(
        self,
        tenant_id: UUID | str,
        external_agent_id: UUID | str,
        *,
        token_hash: str,
    ) -> bool:
        """Verify an active PAT hash in Postgres before booting a cold run."""
        tenant = _uuid(tenant_id, label="tenant id")
        agent = _uuid(external_agent_id, label="external agent id")
        digest = _hash(token_hash, label="external credential hash")
        with self.tenant_transaction(tenant) as connection:
            row = _one(connection.execute(
                "SELECT 1 FROM external_agent_credentials "
                "WHERE tenant_id=%s AND external_agent_id=%s AND kind='personal' "
                "AND token_hash=%s AND revoked_at IS NULL "
                "AND expires_at > clock_timestamp() LIMIT 1",
                (str(tenant), str(agent), digest),
            ))
        return row is not None

    @staticmethod
    def _encode_agent_cursor(record: ExternalAgentRecord) -> str:
        if record.created_at is None:
            raise CatalogError("cannot encode pagination cursor without created_at")
        payload = json.dumps(
            {"created_at": record.created_at.isoformat(), "id": str(record.id)},
            separators=(",", ":"),
            sort_keys=True,
        ).encode("utf-8")
        return base64.urlsafe_b64encode(payload).decode("ascii").rstrip("=")

    @staticmethod
    def _decode_agent_cursor(cursor: str) -> tuple[datetime, UUID]:
        if not isinstance(cursor, str) or not _CURSOR_TOKEN_RE.match(cursor):
            raise InvalidCursorError("invalid pagination cursor")
        padded = cursor + "=" * (-len(cursor) % 4)
        try:
            raw_bytes = base64.b64decode(padded.encode("ascii"), altchars=b"-_", validate=True)
            decoded = json.loads(raw_bytes.decode("utf-8"))
        except Exception as exc:
            raise InvalidCursorError("invalid pagination cursor") from exc
        if not isinstance(decoded, dict) or set(decoded) != {"created_at", "id"}:
            raise InvalidCursorError("invalid pagination cursor")
        raw_ts = decoded.get("created_at")
        raw_id = decoded.get("id")
        if not isinstance(raw_ts, str) or not isinstance(raw_id, str):
            raise InvalidCursorError("invalid pagination cursor")
        try:
            created_at = datetime.fromisoformat(raw_ts)
            if created_at.tzinfo is None:
                raise ValueError("cursor timestamp must be timezone-aware")
            agent_id = _uuid(raw_id, label="cursor agent id")
        except Exception as exc:
            raise InvalidCursorError("invalid pagination cursor") from exc
        return created_at, agent_id

    def list_external_agents_page(
        self,
        tenant_id: UUID | str,
        *,
        owner_user_id: UUID | str | None = None,
        run_id: UUID | str | None = None,
        limit: int = 200,
        cursor: str | None = None,
    ) -> tuple[tuple[ExternalAgentRecord, ...], str | None]:
        """Return one keyset-paginated page of external agents plus optional next cursor."""
        tenant = _uuid(tenant_id, label="tenant id")
        owner = _uuid(owner_user_id, label="owner user id") if owner_user_id else None
        run = _uuid(run_id, label="run id") if run_id else None
        page_size = int(limit)
        if not 1 <= page_size <= 500:
            raise ValueError("external-agent list limit must be between 1 and 500")
        cursor_ts: datetime | None = None
        cursor_id: UUID | None = None
        if cursor is not None:
            cursor_ts, cursor_id = self._decode_agent_cursor(cursor)

        clauses = ["tenant_id=%s"]
        params: list[Any] = [str(tenant)]
        if owner is not None:
            clauses.append("owner_user_id=%s::uuid")
            params.append(str(owner))
        if run is not None:
            clauses.append("run_id=%s::uuid")
            params.append(str(run))
        if cursor_ts is not None and cursor_id is not None:
            clauses.append("(created_at, id) < (%s, %s::uuid)")
            params.extend([cursor_ts, str(cursor_id)])
        params.append(page_size + 1)
        sql = (
            "SELECT * FROM external_agents WHERE "
            + " AND ".join(clauses)
            + " ORDER BY created_at DESC, id DESC LIMIT %s"
        )
        with self.tenant_transaction(tenant) as connection:
            rows = connection.execute(sql, tuple(params)).fetchall()
        records = tuple(_external_agent(row) for row in rows[:page_size])
        next_cursor = (
            self._encode_agent_cursor(records[-1])
            if len(rows) > page_size and records and records[-1].created_at is not None
            else None
        )
        return records, next_cursor

    def list_external_agents(
        self,
        tenant_id: UUID | str,
        *,
        owner_user_id: UUID | str | None = None,
        limit: int = 200,
    ) -> tuple[ExternalAgentRecord, ...]:
        tenant = _uuid(tenant_id, label="tenant id")
        owner = _uuid(owner_user_id, label="owner user id") if owner_user_id else None
        if not 1 <= int(limit) <= 500:
            raise ValueError("external-agent list limit must be between 1 and 500")
        with self.tenant_transaction(tenant) as connection:
            rows = connection.execute(
                "SELECT * FROM external_agents WHERE tenant_id=%s "
                "AND (%s::uuid IS NULL OR owner_user_id=%s::uuid) "
                "ORDER BY created_at DESC, id DESC LIMIT %s",
                (
                    str(tenant),
                    str(owner) if owner else None,
                    str(owner) if owner else None,
                    int(limit),
                ),
            ).fetchall()
        return tuple(_external_agent(row) for row in rows)

    def list_external_agents_for_run(
        self,
        tenant_id: UUID | str,
        run_id: UUID | str,
    ) -> tuple[ExternalAgentRecord, ...]:
        """Return the durable control-plane identities for one simulator run."""

        tenant = _uuid(tenant_id, label="tenant id")
        run = _uuid(run_id, label="run id")
        with self.tenant_transaction(tenant) as connection:
            rows = connection.execute(
                "SELECT * FROM external_agents WHERE tenant_id=%s AND run_id=%s "
                "ORDER BY created_at,id",
                (str(tenant), str(run)),
            ).fetchall()
        return tuple(_external_agent(row) for row in rows)

    def replace_external_personal_credential(
        self,
        tenant_id: UUID | str,
        external_agent_id: UUID | str,
        *,
        owner_user_id: UUID | str,
        token_hash: str,
        scopes: Sequence[str],
        audience: str,
        expires_at: datetime,
        credential_id: UUID | None = None,
        admin: bool = False,
    ) -> ExternalCredentialRecord:
        tenant = _uuid(tenant_id, label="tenant id")
        agent = _uuid(external_agent_id, label="external agent id")
        owner = _uuid(owner_user_id, label="owner user id")
        credential = credential_id or uuid4()
        validated_hash = _hash(token_hash, label="external credential token hash")
        clean_scopes = tuple(sorted({str(scope) for scope in scopes}))
        with self.tenant_transaction(tenant) as connection:
            authorized = _one(connection.execute(
                "SELECT id FROM external_agents WHERE tenant_id=%s AND id=%s "
                "AND (%s OR owner_user_id=%s) AND status<>'revoked' FOR UPDATE",
                (str(tenant), str(agent), bool(admin), str(owner)),
            ))
            if authorized is None:
                raise CatalogConflict("external agent is not owned by this principal")
            prior = _one(connection.execute(
                "UPDATE external_agent_credentials SET revoked_at=clock_timestamp() "
                "WHERE tenant_id=%s AND external_agent_id=%s AND kind='personal' "
                "AND revoked_at IS NULL RETURNING id",
                (str(tenant), str(agent)),
            ))
            row = _one(connection.execute(
                "INSERT INTO external_agent_credentials(id,tenant_id,external_agent_id,kind,"
                "token_hash,scopes,audience,expires_at,rotated_from_id) "
                "VALUES(%s,%s,%s,'personal',%s,%s,%s,%s,%s) RETURNING *",
                (
                    str(credential),
                    str(tenant),
                    str(agent),
                    validated_hash,
                    list(clean_scopes),
                    audience[:200],
                    expires_at,
                    str(_row_value(prior, "id", 0)) if prior else None,
                ),
            ))
            connection.execute(
                "INSERT INTO external_security_audit_events(tenant_id,external_agent_id,"
                "actor_user_id,event_kind,outcome,details_json) "
                "VALUES(%s,%s,%s,'credential.rotated','changed',%s::jsonb)",
                (
                    str(tenant),
                    str(agent),
                    str(owner),
                    json.dumps({"admin": bool(admin)}, sort_keys=True),
                ),
            )
        if row is None:
            raise CatalogError("external credential rotation returned no record")
        return _external_credential(row)

    def set_external_agent_status(
        self,
        tenant_id: UUID | str,
        external_agent_id: UUID | str,
        *,
        owner_user_id: UUID | str,
        status: str,
        admin: bool = False,
        max_agents_per_run: int | None = None,
        max_agents_per_user: int | None = None,
    ) -> ExternalAgentRecord | None:
        tenant = _uuid(tenant_id, label="tenant id")
        agent = _uuid(external_agent_id, label="external agent id")
        owner = _uuid(owner_user_id, label="owner user id")
        if status not in {"active", "suspended", "revoked"}:
            raise ValueError("invalid external-agent status")
        with self.tenant_transaction(tenant) as connection:
            existing = _one(connection.execute(
                "SELECT run_id, owner_user_id, status FROM external_agents "
                "WHERE tenant_id=%s AND id=%s AND (%s OR owner_user_id=%s) FOR UPDATE",
                (str(tenant), str(agent), bool(admin), str(owner)),
            ))
            if existing is None:
                return None
            prior_status = str(_row_value(existing, "status", 2))
            if prior_status == "revoked" and status != "revoked":
                run = _uuid(_row_value(existing, "run_id", 0), label="run id")
                record_owner = _uuid(
                    _row_value(existing, "owner_user_id", 1), label="owner user id"
                )
                connection.execute(
                    "SELECT pg_advisory_xact_lock(%s)",
                    (_scope_advisory_lock_key("external-agent", tenant, run),),
                )
                if max_agents_per_run is not None:
                    active = int(_row_value(_one(connection.execute(
                        "SELECT COUNT(*) AS count FROM external_agents WHERE tenant_id=%s "
                        "AND run_id=%s AND status<>'revoked'",
                        (str(tenant), str(run)),
                    )), "count", 0))
                    if active >= int(max_agents_per_run):
                        raise CatalogConflict("season_agent_quota_reached")
                if max_agents_per_user is not None:
                    owned = int(_row_value(_one(connection.execute(
                        "SELECT COUNT(*) AS count FROM external_agents WHERE tenant_id=%s "
                        "AND run_id=%s AND owner_user_id=%s AND status<>'revoked'",
                        (str(tenant), str(run), str(record_owner)),
                    )), "count", 0))
                    if owned >= int(max_agents_per_user):
                        raise CatalogConflict("user_agent_quota_reached")
            row = _one(connection.execute(
                "UPDATE external_agents SET status=%s,updated_at=clock_timestamp() "
                "WHERE tenant_id=%s AND id=%s AND (%s OR owner_user_id=%s) RETURNING *",
                (status, str(tenant), str(agent), bool(admin), str(owner)),
            ))
            if row is None:
                return None
            if status == "revoked":
                connection.execute(
                    "UPDATE external_agent_credentials SET revoked_at=clock_timestamp() "
                    "WHERE tenant_id=%s AND external_agent_id=%s AND revoked_at IS NULL",
                    (str(tenant), str(agent)),
                )
            connection.execute(
                "UPDATE external_actor_bindings SET status=%s,updated_at=clock_timestamp() "
                "WHERE tenant_id=%s AND external_agent_id=%s",
                (
                    "active" if status == "active" else "safe_policy",
                    str(tenant),
                    str(agent),
                ),
            )
            connection.execute(
                "INSERT INTO external_security_audit_events(tenant_id,external_agent_id,"
                "actor_user_id,event_kind,outcome,details_json) VALUES(%s,%s,%s,%s,'changed',%s::jsonb)",
                (
                    str(tenant),
                    str(agent),
                    str(owner),
                    f"connection.{status}",
                    json.dumps({"admin": bool(admin)}),
                ),
            )
        return _external_agent(row)

    def revoke_external_credentials(
        self,
        tenant_id: UUID | str,
        external_agent_id: UUID | str,
        *,
        owner_user_id: UUID | str,
        admin: bool = False,
    ) -> int:
        tenant = _uuid(tenant_id, label="tenant id")
        agent = _uuid(external_agent_id, label="external agent id")
        owner = _uuid(owner_user_id, label="owner user id")
        with self.tenant_transaction(tenant) as connection:
            authorized = _one(connection.execute(
                "SELECT id FROM external_agents WHERE tenant_id=%s AND id=%s "
                "AND (%s OR owner_user_id=%s)",
                (str(tenant), str(agent), bool(admin), str(owner)),
            ))
            if authorized is None:
                raise CatalogConflict("external agent is not owned by this principal")
            cursor = connection.execute(
                "UPDATE external_agent_credentials SET revoked_at=clock_timestamp() "
                "WHERE tenant_id=%s AND external_agent_id=%s AND revoked_at IS NULL",
                (str(tenant), str(agent)),
            )
            connection.execute(
                "INSERT INTO external_security_audit_events(tenant_id,external_agent_id,"
                "actor_user_id,event_kind,outcome) VALUES(%s,%s,%s,'credential.revoked','changed')",
                (str(tenant), str(agent), str(owner)),
            )
            return int(cursor.rowcount or 0)
