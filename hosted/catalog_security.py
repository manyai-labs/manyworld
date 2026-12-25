"""Audit logging, login throttle reservation, readiness, and runtime DB security checks."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any, Mapping
from uuid import UUID

from .catalog_models import (
    CatalogError,
    LoginThrottleReservation,
    _advisory_lock_key,
    _append_chained_audit,
    _hash,
    _one,
    _row_value,
    _uuid,
)
from .migrations import _transaction


class _CatalogSecurityMixin:
    _connection: Any
    tenant_transaction: Any
    expected_role: str | None
    capability: str
    forbidden_role: str | None
    auth_attempt_retention: timedelta
    max_auth_attempts_per_tenant: int

    def append_audit(
        self,
        tenant_id: UUID | str,
        *,
        action: str,
        target_type: str,
        actor_user_id: UUID | str | None = None,
        target_id: str | None = None,
        request_id: str | None = None,
        details: Mapping[str, Any] | None = None,
    ) -> int:
        tenant = _uuid(tenant_id, label="tenant id")
        actor = _uuid(actor_user_id, label="actor user id") if actor_user_id is not None else None
        with self.tenant_transaction(tenant) as connection:
            return _append_chained_audit(
                connection,
                tenant_id=tenant,
                actor_user_id=actor,
                action=action,
                target_type=target_type,
                target_id=target_id,
                request_id=request_id,
                details=details,
                created_at=datetime.now(timezone.utc),
            )

    def record_auth_attempt(
        self,
        tenant_id: UUID | str,
        *,
        email_hash: str,
        outcome: str,
        user_id: UUID | str | None = None,
        remote_address_hash: str | None = None,
    ) -> int:
        allowed = {
            "success",
            "bad_credentials",
            "rate_limited",
            "locked",
            "expired",
            "revoked",
            "csrf_failed",
        }
        if outcome not in allowed:
            raise ValueError("invalid authentication outcome")
        tenant = _uuid(tenant_id, label="tenant id")
        user = _uuid(user_id, label="user id") if user_id is not None else None
        remote = (
            _hash(remote_address_hash, label="remote address hash")
            if remote_address_hash
            else None
        )
        with self.tenant_transaction(tenant) as connection:
            row = _one(connection.execute(
                "INSERT INTO auth_attempts "
                "(tenant_id, user_id, email_hash, outcome, remote_address_hash) "
                "VALUES (%s, %s, %s, %s, %s) RETURNING id",
                (
                    str(tenant),
                    str(user) if user else None,
                    _hash(email_hash, label="email hash"),
                    outcome,
                    remote,
                ),
            ))
        if row is None:
            raise CatalogError("authentication attempt insert returned no id")
        return int(_row_value(row, "id", 0))

    def reserve_login_attempt(
        self,
        tenant_id: UUID | str,
        account_hash: str,
        client_account_hash: str,
        *,
        since: datetime,
        occurred_at: datetime,
        max_failures: int,
    ) -> LoginThrottleReservation:
        """Atomically check and pessimistically reserve both login scopes.

        The account-only advisory lock prevents source-address rotation from
        racing or partitioning the limit.  The account-plus-client lock retains
        the narrower discriminator for diagnostics and future policy tuning.
        A successful login immediately appends a success row, which clears this
        pessimistic failure reservation for subsequent queries.
        """

        tenant = _uuid(tenant_id, label="tenant id")
        account = _hash(account_hash, label="account throttle hash")
        client_account = _hash(
            client_account_hash, label="client-account throttle hash"
        )
        if (
            isinstance(max_failures, bool)
            or not isinstance(max_failures, int)
            or not (1 <= max_failures <= 20)
        ):
            raise ValueError("max_failures must be an integer from 1 to 20")

        with self.tenant_transaction(tenant) as connection:
            active = _one(connection.execute(
                "SELECT id FROM tenants WHERE id = %s AND status = 'active'",
                (str(tenant),),
            ))
            if active is None:
                return LoginThrottleReservation(False)

            # Bound the durable auth trail before counting: drop rows older
            # than the retention horizon and any overflow past the per-tenant
            # cap, without deleting rows in the active throttle window.
            # The retention horizon always exceeds the widest throttle
            # window, so this can never remove a counted in-window failure or
            # resurrect one by dropping its clearing success row (successes
            # are strictly newer than the failures they clear).
            connection.execute(
                "DELETE FROM auth_attempts "
                "WHERE tenant_id = %s AND ("
                "created_at < %s OR (created_at < %s AND id IN ("
                "  SELECT id FROM auth_attempts"
                "  WHERE tenant_id = %s"
                "  ORDER BY created_at DESC, id DESC"
                "  OFFSET %s"
                ")))",
                (
                    str(tenant),
                    occurred_at - self.auth_attempt_retention,
                    since,
                    str(tenant),
                    self.max_auth_attempts_per_tenant,
                ),
            )

            for lock_key in sorted({
                _advisory_lock_key(account),
                _advisory_lock_key(client_account),
            }):
                connection.execute(
                    "SELECT pg_advisory_xact_lock(%s)",
                    (lock_key,),
                )

            rows = connection.execute(
                "SELECT attempted.created_at, attempted.remote_address_hash "
                "FROM auth_attempts AS attempted "
                "WHERE attempted.tenant_id = %s AND attempted.email_hash = %s "
                "AND attempted.outcome = 'bad_credentials' AND attempted.created_at > %s "
                "AND attempted.created_at > COALESCE(("
                " SELECT MAX(completed.created_at) FROM auth_attempts AS completed "
                " WHERE completed.tenant_id = %s AND completed.email_hash = %s "
                " AND completed.outcome = 'success'"
                "), '-infinity'::timestamptz) "
                "ORDER BY attempted.created_at, attempted.id",
                (str(tenant), account, since, str(tenant), account),
            ).fetchall()
            account_failures = tuple(_row_value(row, "created_at", 0) for row in rows)
            client_failures = tuple(
                _row_value(row, "created_at", 0)
                for row in rows
                if str(_row_value(row, "remote_address_hash", 1) or "").strip()
                == client_account
            )
            if (
                len(account_failures) >= max_failures
                or len(client_failures) >= max_failures
            ):
                return LoginThrottleReservation(
                    True,
                    account_failures,
                    client_failures,
                    False,
                )

            reserved = _one(connection.execute(
                "INSERT INTO auth_attempts "
                "(tenant_id, email_hash, outcome, remote_address_hash, created_at) "
                "VALUES (%s, %s, 'bad_credentials', %s, %s) RETURNING id",
                (str(tenant), account, client_account, occurred_at),
            ))
            if reserved is None:
                raise CatalogError("login throttle reservation returned no id")
            return LoginThrottleReservation(
                True,
                (*account_failures, occurred_at),
                (*client_failures, occurred_at),
                True,
            )

    def login_failures_since(
        self,
        tenant_id: UUID | str,
        throttle_hash: str,
        since: datetime,
    ) -> tuple[datetime, ...]:
        tenant = _uuid(tenant_id, label="tenant id")
        throttle = _hash(throttle_hash, label="login throttle hash")
        with self.tenant_transaction(tenant) as connection:
            rows = connection.execute(
                "SELECT failed.created_at FROM auth_attempts AS failed "
                "WHERE failed.tenant_id = %s AND failed.email_hash = %s "
                "AND failed.outcome = 'bad_credentials' AND failed.created_at > %s "
                "AND failed.created_at > COALESCE(("
                " SELECT MAX(cleared.created_at) FROM auth_attempts AS cleared "
                " WHERE cleared.tenant_id = failed.tenant_id "
                " AND cleared.email_hash = failed.email_hash AND cleared.outcome = 'success'"
                "), '-infinity'::timestamptz) ORDER BY failed.created_at",
                (str(tenant), throttle, since),
            ).fetchall()
        return tuple(_row_value(row, "created_at", 0) for row in rows)

    def record_login_attempt(
        self,
        tenant_id: UUID | str,
        account_hash: str,
        *,
        client_account_hash: str | None = None,
        succeeded: bool,
        occurred_at: datetime,
        user_id: UUID | str | None = None,
    ) -> int:
        tenant = _uuid(tenant_id, label="tenant id")
        account = _hash(account_hash, label="account throttle hash")
        client_account = (
            _hash(client_account_hash, label="client-account throttle hash")
            if client_account_hash is not None
            else None
        )
        user = _uuid(user_id, label="user id") if user_id is not None else None
        with self.tenant_transaction(tenant) as connection:
            row = _one(connection.execute(
                "INSERT INTO auth_attempts "
                "(tenant_id, user_id, email_hash, outcome, remote_address_hash, created_at) "
                "VALUES (%s, %s, %s, %s, %s, %s) RETURNING id",
                (
                    str(tenant),
                    str(user) if user else None,
                    account,
                    "success" if succeeded else "bad_credentials",
                    client_account,
                    occurred_at,
                ),
            ))
        if row is None:
            raise CatalogError("login attempt insert returned no id")
        return int(_row_value(row, "id", 0))

    def append_auth_audit(
        self,
        tenant_id: UUID | str,
        *,
        event: str,
        occurred_at: datetime,
        actor_user_id: UUID | str | None = None,
        details: Mapping[str, Any] | None = None,
    ) -> int:
        tenant = _uuid(tenant_id, label="tenant id")
        actor = _uuid(actor_user_id, label="actor user id") if actor_user_id is not None else None
        with self.tenant_transaction(tenant) as connection:
            return _append_chained_audit(
                connection,
                tenant_id=tenant,
                actor_user_id=actor,
                action=event,
                target_type="auth",
                target_id=None,
                request_id=None,
                details=details,
                created_at=occurred_at,
            )

    def ready(self) -> bool:
        with self._connection() as connection:
            with _transaction(connection):
                row = connection.execute("SELECT 1 AS ready").fetchone()
        return row is not None

    def assert_runtime_security(self) -> None:
        """Fail startup if the live DSN has broader or wrong-role authority."""

        if self.expected_role is None:
            raise CatalogError("expected database role is required for hosted startup")
        with self._connection() as connection:
            with _transaction(connection):
                row = _one(connection.execute(
                    "SELECT current_user AS current_user, r.rolsuper, r.rolbypassrls, "
                    "EXISTS (SELECT 1 FROM pg_catalog.pg_class AS c "
                    " JOIN pg_catalog.pg_namespace AS n ON n.oid=c.relnamespace "
                    " WHERE n.nspname=current_schema() "
                    " AND c.relname = ANY(%s) AND pg_get_userbyid(c.relowner)=current_user) "
                    " AS owns_tenant_table, "
                    "has_function_privilege(current_user, "
                    " 'hosted_active_run_scopes()', 'EXECUTE') AS can_enumerate_runs, "
                    "(has_function_privilege(current_user, "
                    " 'hosted_active_session_tenant(text)', 'EXECUTE') AND "
                    " has_function_privilege(current_user, "
                    " 'hosted_active_invitation_tenant(text)', 'EXECUTE')) AS can_lookup_auth, "
                    "has_function_privilege(current_user, "
                    " 'hosted_transfer_run_owner(uuid,uuid,uuid)', 'EXECUTE') "
                    "AS can_transfer_run_owners, "
                    "EXISTS (SELECT 1 FROM unnest(%s::text[]) AS table_name "
                    " WHERE (has_table_privilege(current_user, table_name, 'DELETE') "
                    " AND (table_name NOT IN ('auth_attempts', 'external_oauth_clients') "
                    " OR %s::text <> 'web')) "
                    " OR has_table_privilege(current_user, table_name, 'TRUNCATE') "
                    " OR has_table_privilege(current_user, table_name, 'REFERENCES') "
                    " OR has_table_privilege(current_user, table_name, 'TRIGGER')) "
                    " AS has_forbidden_table_privilege, "
                    "(has_table_privilege(current_user, 'tenants', 'SELECT') AND "
                    " has_table_privilege(current_user, 'users', 'SELECT') AND "
                    " has_table_privilege(current_user, 'memberships', 'SELECT') AND "
                    " has_table_privilege(current_user, 'sessions', 'SELECT') AND "
                    " has_table_privilege(current_user, 'invitations', 'SELECT') AND "
                    " has_table_privilege(current_user, 'runs', 'SELECT') AND "
                    " has_table_privilege(current_user, 'external_agents', 'SELECT') AND "
                    " has_table_privilege(current_user, 'external_agent_credentials', 'SELECT') AND "
                    " has_table_privilege(current_user, 'external_actor_bindings', 'SELECT') AND "
                    " has_table_privilege(current_user, 'external_oauth_clients', 'SELECT') AND "
                    " has_table_privilege(current_user, 'users', 'INSERT') AND "
                    " has_table_privilege(current_user, 'memberships', 'INSERT') AND "
                    " has_table_privilege(current_user, 'memberships', 'UPDATE') AND "
                    " has_table_privilege(current_user, 'sessions', 'INSERT') AND "
                    " has_table_privilege(current_user, 'sessions', 'UPDATE') AND "
                    " has_table_privilege(current_user, 'invitations', 'INSERT') AND "
                    " has_table_privilege(current_user, 'invitations', 'UPDATE') AND "
                    " has_table_privilege(current_user, 'external_agents', 'INSERT') AND "
                    " has_table_privilege(current_user, 'external_agents', 'UPDATE') AND "
                    " has_table_privilege(current_user, 'external_agent_credentials', 'INSERT') AND "
                    " has_table_privilege(current_user, 'external_agent_credentials', 'UPDATE') AND "
                    " has_table_privilege(current_user, 'external_actor_bindings', 'INSERT') AND "
                    " has_table_privilege(current_user, 'external_actor_bindings', 'UPDATE') AND "
                    " has_table_privilege(current_user, 'external_security_audit_events', 'INSERT') AND "
                    " has_table_privilege(current_user, 'external_oauth_clients', 'INSERT') AND "
                    " has_table_privilege(current_user, 'external_oauth_clients', 'DELETE') AND "
                    " has_table_privilege(current_user, 'auth_attempts', 'SELECT') AND "
                    " has_table_privilege(current_user, 'auth_attempts', 'INSERT') AND "
                    " has_table_privilege(current_user, 'auth_attempts', 'DELETE') AND "
                    " has_table_privilege(current_user, 'audit_log', 'INSERT')) "
                    " AS has_web_privileges, "
                    "(has_table_privilege(current_user, 'runs', 'SELECT') AND "
                    " has_table_privilege(current_user, 'runs', 'INSERT') AND "
                    " has_table_privilege(current_user, 'runs', 'UPDATE') AND "
                    " has_table_privilege(current_user, 'external_agents', 'SELECT')) "
                    " AS has_supervisor_privileges "
                    ", CASE WHEN %s::text IS NULL THEN false "
                    "ELSE pg_has_role(current_user, %s::text, 'MEMBER') END AS has_peer_role "
                    ", (has_schema_privilege(current_user, current_schema(), 'CREATE') "
                    "OR has_database_privilege(current_user, current_database(), 'CREATE')) "
                    "AS has_create_privilege "
                    "FROM pg_catalog.pg_roles AS r WHERE r.rolname=current_user",
                    (
                        [
                            "tenants",
                            "memberships",
                            "sessions",
                            "invitations",
                            "runs",
                            "external_agents",
                            "external_agent_credentials",
                            "external_actor_bindings",
                            "external_security_audit_events",
                            "audit_log",
                            "auth_attempts",
                        ],
                        [
                            "tenants",
                            "users",
                            "memberships",
                            "sessions",
                            "invitations",
                            "runs",
                            "external_agents",
                            "external_agent_credentials",
                            "external_actor_bindings",
                            "external_security_audit_events",
                            "external_oauth_clients",
                            "audit_log",
                            "auth_attempts",
                        ],
                        self.capability,
                        self.forbidden_role,
                        self.forbidden_role,
                    ),
                ))
        if row is None:
            raise CatalogError("database runtime role could not be verified")
        current_user = str(_row_value(row, "current_user", 0))
        if current_user != self.expected_role:
            raise CatalogError("database DSN is not bound to the configured runtime role")
        if bool(_row_value(row, "rolsuper", 1)) or bool(_row_value(row, "rolbypassrls", 2)):
            raise CatalogError("database runtime role can bypass row security")
        if bool(_row_value(row, "owns_tenant_table", 3)):
            raise CatalogError("database runtime role owns a tenant table")
        can_enumerate = bool(_row_value(row, "can_enumerate_runs", 4))
        if can_enumerate != (self.capability == "supervisor"):
            raise CatalogError("database run-discovery privilege does not match process capability")
        can_lookup_auth = bool(_row_value(row, "can_lookup_auth", 5))
        if can_lookup_auth != (self.capability == "web"):
            raise CatalogError("database auth-lookup privilege does not match process capability")
        can_transfer = bool(_row_value(row, "can_transfer_run_owners", 6))
        if can_transfer != (self.capability == "web"):
            raise CatalogError("database run-transfer privilege does not match process capability")
        if bool(_row_value(row, "has_forbidden_table_privilege", 7)):
            raise CatalogError("database runtime role has forbidden destructive table privileges")
        required_key = (
            "has_web_privileges" if self.capability == "web" else "has_supervisor_privileges"
        )
        required_index = 8 if self.capability == "web" else 9
        if not bool(_row_value(row, required_key, required_index)):
            raise CatalogError("database runtime role is missing its exact required privileges")
        if bool(_row_value(row, "has_peer_role", 10)):
            raise CatalogError("database runtime role can assume the peer capability role")
        if bool(_row_value(row, "has_create_privilege", 11)):
            raise CatalogError("database runtime role has forbidden object-creation privileges")
