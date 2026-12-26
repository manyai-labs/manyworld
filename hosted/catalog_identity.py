"""Tenant, user, membership, and session catalog operations."""
from __future__ import annotations

from datetime import datetime
from typing import Any, Mapping
from uuid import UUID, uuid4

from .catalog_models import (
    CatalogConflict,
    CatalogError,
    MembershipRecord,
    SessionRecord,
    TenantRecord,
    UserRecord,
    _append_chained_audit,
    _email,
    _hash,
    _one,
    _optional_row_value,
    _role,
    _row_value,
    _session,
    _uuid,
)
from .migrations import _transaction


class _CatalogIdentityMixin:
    _connection: Any
    tenant_transaction: Any

    def create_tenant_with_admin(
        self,
        *,
        slug: str,
        tenant_name: str,
        email: str,
        user_name: str,
        password_hash: str,
        tenant_id: UUID | None = None,
        user_id: UUID | None = None,
    ) -> tuple[TenantRecord, UserRecord, MembershipRecord]:
        tenant = tenant_id or uuid4()
        user = user_id or uuid4()
        normalized_slug = slug.strip().lower()
        normalized_email = _email(email)
        with self.tenant_transaction(tenant) as connection:
            tenant_row = _one(connection.execute(
                "INSERT INTO tenants (id, slug, display_name) VALUES (%s, %s, %s) "
                "RETURNING id, slug, display_name, status",
                (str(tenant), normalized_slug, tenant_name.strip()),
            ))
            user_row = _one(connection.execute(
                "INSERT INTO users (id, email_normalized, display_name, password_hash) "
                "VALUES (%s, %s, %s, %s) "
                "RETURNING id, email_normalized, display_name, password_hash, disabled_at, created_at",
                (str(user), normalized_email, user_name.strip(), password_hash),
            ))
            membership_row = _one(connection.execute(
                "INSERT INTO memberships (tenant_id, user_id, role) VALUES (%s, %s, 'admin') "
                "RETURNING tenant_id, user_id, role, status",
                (str(tenant), str(user)),
            ))
        if tenant_row is None or user_row is None or membership_row is None:
            raise CatalogError("tenant bootstrap did not return inserted records")
        return (
            TenantRecord(
                id=_uuid(_row_value(tenant_row, "id"), label="tenant id"),
                slug=str(_row_value(tenant_row, "slug")),
                display_name=str(_row_value(tenant_row, "display_name")),
                status=str(_row_value(tenant_row, "status")),
            ),
            UserRecord(
                id=_uuid(_row_value(user_row, "id"), label="user id"),
                email_normalized=str(_row_value(user_row, "email_normalized")),
                display_name=str(_row_value(user_row, "display_name")),
                password_hash=str(_row_value(user_row, "password_hash")),
                disabled_at=_row_value(user_row, "disabled_at"),
                created_at=_optional_row_value(user_row, "created_at"),
            ),
            MembershipRecord(
                tenant_id=_uuid(_row_value(membership_row, "tenant_id"), label="tenant id"),
                user_id=_uuid(_row_value(membership_row, "user_id"), label="user id"),
                role=str(_row_value(membership_row, "role")),
                status=str(_row_value(membership_row, "status")),
            ),
        )

    def get_tenant(self, tenant_id: UUID | str) -> TenantRecord | None:
        """Resolve one tenant through the same default-deny RLS scope."""

        tenant = _uuid(tenant_id, label="tenant id")
        with self.tenant_transaction(tenant) as connection:
            row = _one(connection.execute(
                "SELECT id, slug, display_name, status FROM tenants WHERE id = %s",
                (str(tenant),),
            ))
        if row is None:
            return None
        return TenantRecord(
            id=_uuid(_row_value(row, "id"), label="tenant id"),
            slug=str(_row_value(row, "slug")),
            display_name=str(_row_value(row, "display_name")),
            status=str(_row_value(row, "status")),
        )

    def find_user_by_email(self, email: str) -> UserRecord | None:
        """Lookup the global login identity; membership checks remain tenant-scoped."""

        with self._connection() as connection:
            with _transaction(connection):
                row = _one(connection.execute(
                    "SELECT id, email_normalized, display_name, password_hash, disabled_at, created_at "
                    "FROM users WHERE email_normalized = %s",
                    (_email(email),),
                ))
        if row is None:
            return None
        return UserRecord(
            id=_uuid(_row_value(row, "id"), label="user id"),
            email_normalized=str(_row_value(row, "email_normalized")),
            display_name=str(_row_value(row, "display_name")),
            password_hash=str(_row_value(row, "password_hash")),
            disabled_at=_row_value(row, "disabled_at"),
            created_at=_optional_row_value(row, "created_at"),
        )

    # Authentication adapters commonly use this spelling.
    get_user_by_email = find_user_by_email

    def get_user_by_id(self, user_id: UUID | str) -> UserRecord | None:
        user = _uuid(user_id, label="user id")
        with self._connection() as connection:
            with _transaction(connection):
                row = _one(connection.execute(
                    "SELECT id, email_normalized, display_name, password_hash, disabled_at, created_at "
                    "FROM users WHERE id = %s",
                    (str(user),),
                ))
        if row is None:
            return None
        return UserRecord(
            id=_uuid(_row_value(row, "id"), label="user id"),
            email_normalized=str(_row_value(row, "email_normalized")),
            display_name=str(_row_value(row, "display_name")),
            password_hash=str(_row_value(row, "password_hash")),
            disabled_at=_row_value(row, "disabled_at"),
            created_at=_optional_row_value(row, "created_at"),
        )

    def create_user(
        self,
        *,
        email: str,
        display_name: str,
        password_hash: str,
        user_id: UUID | None = None,
    ) -> UserRecord:
        user = user_id or uuid4()
        normalized_email = _email(email)
        if not display_name.strip() or not password_hash:
            raise ValueError("user display name and password hash must not be empty")
        with self._connection() as connection:
            with _transaction(connection):
                row = _one(connection.execute(
                    "INSERT INTO users (id, email_normalized, display_name, password_hash) "
                    "VALUES (%s, %s, %s, %s) "
                    "RETURNING id, email_normalized, display_name, password_hash, disabled_at, created_at",
                    (str(user), normalized_email, display_name.strip(), password_hash),
                ))
        if row is None:
            raise CatalogError("user insert returned no record")
        return UserRecord(
            id=_uuid(_row_value(row, "id"), label="user id"),
            email_normalized=str(_row_value(row, "email_normalized")),
            display_name=str(_row_value(row, "display_name")),
            password_hash=str(_row_value(row, "password_hash")),
            disabled_at=_row_value(row, "disabled_at"),
            created_at=_optional_row_value(row, "created_at"),
        )

    def register_public_season_user(
        self,
        tenant_id: UUID | str,
        *,
        email: str,
        display_name: str,
        password_hash: str,
        registered_at: datetime,
        audit_event: str = "auth.public_signup.completed",
        audit_details: Mapping[str, Any] | None = None,
        user_id: UUID | None = None,
    ) -> tuple[UserRecord, MembershipRecord] | None:
        """Atomically create a new public-season user and active agent_owner membership.

        Never modifies or overwrites an existing user or membership; returns None if
        the tenant is inactive or the email is already registered.
        """

        tenant = _uuid(tenant_id, label="tenant id")
        user = user_id or uuid4()
        normalized_email = _email(email)
        clean_name = display_name.strip()
        if not clean_name or not password_hash:
            raise ValueError("user display name and password hash must not be empty")
        with self.tenant_transaction(tenant) as connection:
            row = _one(connection.execute(
                "WITH active_tenant AS ("
                " SELECT id FROM tenants WHERE id = %s AND status = 'active'"
                "), inserted_user AS ("
                " INSERT INTO users (id, email_normalized, display_name, password_hash)"
                " SELECT %s, %s, %s, %s FROM active_tenant"
                " WHERE NOT EXISTS ("
                "   SELECT 1 FROM users AS existing WHERE existing.email_normalized = %s"
                " )"
                " ON CONFLICT (email_normalized) DO NOTHING"
                " RETURNING id, email_normalized, display_name, password_hash, disabled_at, created_at"
                "), activated AS ("
                " INSERT INTO memberships (tenant_id, user_id, role, status)"
                " SELECT active_tenant.id, inserted_user.id, 'agent_owner', 'active'"
                " FROM active_tenant CROSS JOIN inserted_user"
                " ON CONFLICT (tenant_id, user_id) DO NOTHING"
                " RETURNING tenant_id, user_id, role, status"
                ") SELECT u.id, u.email_normalized, u.display_name, u.password_hash,"
                " u.disabled_at, u.created_at, a.tenant_id AS membership_tenant_id,"
                " a.user_id AS membership_user_id, a.role AS membership_role,"
                " a.status AS membership_status"
                " FROM inserted_user AS u CROSS JOIN activated AS a",
                (
                    str(tenant),
                    str(user),
                    normalized_email,
                    clean_name,
                    password_hash,
                    normalized_email,
                ),
            ))
            if row is None:
                return None
            resolved_user_id = _uuid(_row_value(row, "id"), label="user id")
            _append_chained_audit(
                connection,
                tenant_id=tenant,
                actor_user_id=resolved_user_id,
                action=audit_event,
                target_type="user",
                target_id=str(resolved_user_id),
                request_id=None,
                details=audit_details or {},
                created_at=registered_at,
            )
        return (
            UserRecord(
                id=resolved_user_id,
                email_normalized=str(_row_value(row, "email_normalized")),
                display_name=str(_row_value(row, "display_name")),
                password_hash=str(_row_value(row, "password_hash")),
                disabled_at=_row_value(row, "disabled_at"),
                created_at=_optional_row_value(row, "created_at"),
            ),
            MembershipRecord(
                tenant_id=_uuid(_row_value(row, "membership_tenant_id"), label="tenant id"),
                user_id=_uuid(_row_value(row, "membership_user_id"), label="user id"),
                role=str(_row_value(row, "membership_role")),
                status=str(_row_value(row, "membership_status")),
            ),
        )

    def get_membership(self, tenant_id: UUID | str, user_id: UUID | str) -> MembershipRecord | None:
        tenant = _uuid(tenant_id, label="tenant id")
        user = _uuid(user_id, label="user id")
        with self.tenant_transaction(tenant) as connection:
            row = _one(connection.execute(
                "SELECT tenant_id, user_id, role, status FROM memberships "
                "WHERE tenant_id = %s AND user_id = %s",
                (str(tenant), str(user)),
            ))
        if row is None:
            return None
        return MembershipRecord(
            tenant_id=_uuid(_row_value(row, "tenant_id"), label="tenant id"),
            user_id=_uuid(_row_value(row, "user_id"), label="user id"),
            role=str(_row_value(row, "role")),
            status=str(_row_value(row, "status")),
        )

    def create_membership(
        self, tenant_id: UUID | str, user_id: UUID | str, *, role: str
    ) -> MembershipRecord:
        tenant = _uuid(tenant_id, label="tenant id")
        user = _uuid(user_id, label="user id")
        membership_role = _role(role)
        with self.tenant_transaction(tenant) as connection:
            row = _one(connection.execute(
                "INSERT INTO memberships (tenant_id, user_id, role) VALUES (%s, %s, %s) "
                "RETURNING tenant_id, user_id, role, status",
                (str(tenant), str(user), membership_role),
            ))
        if row is None:
            raise CatalogError("membership insert returned no record")
        return MembershipRecord(
            tenant_id=_uuid(_row_value(row, "tenant_id"), label="tenant id"),
            user_id=_uuid(_row_value(row, "user_id"), label="user id"),
            role=str(_row_value(row, "role")),
            status=str(_row_value(row, "status")),
        )

    def list_members(self, tenant_id: UUID | str) -> tuple[MembershipRecord, ...]:
        tenant = _uuid(tenant_id, label="tenant id")
        with self.tenant_transaction(tenant) as connection:
            rows = connection.execute(
                "SELECT tenant_id, user_id, role, status FROM memberships "
                "WHERE tenant_id = %s ORDER BY created_at, user_id",
                (str(tenant),),
            ).fetchall()
        return tuple(
            MembershipRecord(
                tenant_id=_uuid(_row_value(row, "tenant_id"), label="tenant id"),
                user_id=_uuid(_row_value(row, "user_id"), label="user id"),
                role=str(_row_value(row, "role")),
                status=str(_row_value(row, "status")),
            )
            for row in rows
        )

    def update_membership(
        self,
        tenant_id: UUID | str,
        user_id: UUID | str,
        *,
        role: str,
        enabled: bool,
    ) -> MembershipRecord | None:
        tenant = _uuid(tenant_id, label="tenant id")
        user = _uuid(user_id, label="user id")
        membership_role = _role(role)
        status = "active" if enabled else "revoked"
        with self.tenant_transaction(tenant) as connection:
            row = _one(connection.execute(
                "UPDATE memberships SET role = %s, status = %s, updated_at = clock_timestamp() "
                "WHERE tenant_id = %s AND user_id = %s "
                "RETURNING tenant_id, user_id, role, status",
                (membership_role, status, str(tenant), str(user)),
            ))
            if row is not None:
                # An explicit membership decision supersedes every still-live
                # invitation addressed to that identity.  Losing active-admin
                # authority also revokes every invitation the user issued.
                connection.execute(
                    "UPDATE invitations AS i SET revoked_at = clock_timestamp() "
                    "WHERE i.tenant_id = %s AND i.accepted_at IS NULL "
                    "AND i.revoked_at IS NULL AND ("
                    " i.email_normalized = (SELECT u.email_normalized FROM users AS u WHERE u.id = %s)"
                    " OR (%s AND i.invited_by_user_id = %s))",
                    (
                        str(tenant),
                        str(user),
                        status != "active" or membership_role != "admin",
                        str(user),
                    ),
                )
                if status != "active":
                    # Disabling a member immediately revokes their owned external
                    # agent connections and durable credentials in the same tx.
                    connection.execute(
                        "UPDATE external_agents SET status = 'revoked', "
                        "updated_at = clock_timestamp() "
                        "WHERE tenant_id = %s AND owner_user_id = %s "
                        "AND status <> 'revoked'",
                        (str(tenant), str(user)),
                    )
                    connection.execute(
                        "UPDATE external_agent_credentials SET revoked_at = clock_timestamp() "
                        "WHERE tenant_id = %s AND revoked_at IS NULL "
                        "AND external_agent_id IN ("
                        " SELECT id FROM external_agents "
                        " WHERE tenant_id = %s AND owner_user_id = %s)",
                        (str(tenant), str(tenant), str(user)),
                    )
        if row is None:
            return None
        return MembershipRecord(
            tenant_id=_uuid(_row_value(row, "tenant_id"), label="tenant id"),
            user_id=_uuid(_row_value(row, "user_id"), label="user id"),
            role=str(_row_value(row, "role")),
            status=str(_row_value(row, "status")),
        )

    def create_session(
        self,
        tenant_id: UUID | str,
        user_id: UUID | str,
        *,
        token_hash: str,
        csrf_secret_hash: str,
        expires_at: datetime,
        session_id: UUID | None = None,
    ) -> SessionRecord:
        tenant = _uuid(tenant_id, label="tenant id")
        user = _uuid(user_id, label="user id")
        session = session_id or uuid4()
        validated_token_hash = _hash(token_hash, label="session token hash")
        validated_csrf_hash = _hash(csrf_secret_hash, label="CSRF secret hash")
        with self.tenant_transaction(tenant) as connection:
            row = _one(connection.execute(
                "INSERT INTO sessions (id, tenant_id, user_id, token_hash, csrf_secret_hash, expires_at) "
                "SELECT %s, t.id, m.user_id, %s, %s, %s "
                "FROM tenants AS t JOIN memberships AS m "
                "ON m.tenant_id = t.id AND m.user_id = %s "
                "JOIN users AS u ON u.id = m.user_id "
                "WHERE t.id = %s AND t.status = 'active' "
                "AND m.status = 'active' AND m.role IN ('observer', 'agent_owner', 'admin') "
                "AND u.disabled_at IS NULL "
                "RETURNING id, tenant_id, user_id, token_hash, csrf_secret_hash, expires_at, revoked_at, created_at",
                (
                    str(session),
                    validated_token_hash,
                    validated_csrf_hash,
                    expires_at,
                    str(user),
                    str(tenant),
                ),
            ))
        if row is None:
            raise CatalogConflict("session requires an active tenant membership")
        return _session(row)

    def get_active_session(self, tenant_id: UUID | str, token_hash: str) -> SessionRecord | None:
        tenant = _uuid(tenant_id, label="tenant id")
        with self.tenant_transaction(tenant) as connection:
            row = _one(connection.execute(
                "SELECT s.id, s.tenant_id, s.user_id, s.token_hash, s.csrf_secret_hash, "
                "s.expires_at, s.revoked_at, s.created_at FROM sessions AS s "
                "JOIN tenants AS t ON t.id = s.tenant_id "
                "JOIN memberships AS m ON m.tenant_id = s.tenant_id AND m.user_id = s.user_id "
                "JOIN users AS u ON u.id = s.user_id "
                "WHERE s.tenant_id = %s AND s.token_hash = %s "
                "AND s.revoked_at IS NULL AND s.expires_at > clock_timestamp() "
                "AND t.status = 'active' AND m.status = 'active' "
                "AND m.role IN ('observer', 'agent_owner', 'admin') AND u.disabled_at IS NULL",
                (str(tenant), _hash(token_hash, label="session token hash")),
            ))
        if row is None:
            return None
        return _session(row)

    def lookup_session_by_hash(self, token_hash: str) -> SessionRecord | None:
        """Resolve an exact credential hash, then read the row under tenant RLS."""

        validated_hash = _hash(token_hash, label="session token hash")
        with self._connection() as connection:
            with _transaction(connection):
                row = _one(connection.execute(
                    "SELECT hosted_active_session_tenant(%s) AS tenant_id",
                    (validated_hash,),
                ))
        tenant_value = None if row is None else _row_value(row, "tenant_id", 0)
        if tenant_value is None:
            return None
        return self.get_active_session(
            _uuid(tenant_value, label="tenant id"), validated_hash
        )

    get_session_by_token_hash = lookup_session_by_hash

    def revoke_session(self, tenant_id: UUID | str, session_id: UUID | str) -> bool:
        tenant = _uuid(tenant_id, label="tenant id")
        session = _uuid(session_id, label="session id")
        with self.tenant_transaction(tenant) as connection:
            cursor = connection.execute(
                "UPDATE sessions SET revoked_at = clock_timestamp() "
                "WHERE tenant_id = %s AND id = %s AND revoked_at IS NULL",
                (str(tenant), str(session)),
            )
            return int(cursor.rowcount) == 1

    def revoke_session_by_hash(self, token_hash: str) -> bool:
        validated_hash = _hash(token_hash, label="session token hash")
        with self._connection() as connection:
            with _transaction(connection):
                row = _one(connection.execute(
                    "SELECT hosted_active_session_tenant(%s) AS tenant_id",
                    (validated_hash,),
                ))
        tenant_value = None if row is None else _row_value(row, "tenant_id", 0)
        if tenant_value is None:
            return False
        tenant = _uuid(tenant_value, label="tenant id")
        with self.tenant_transaction(tenant) as connection:
            cursor = connection.execute(
                "UPDATE sessions SET revoked_at = clock_timestamp() "
                "WHERE tenant_id = %s AND token_hash = %s AND revoked_at IS NULL",
                (str(tenant), validated_hash),
            )
            return int(cursor.rowcount) == 1

    def revoke_user_sessions(self, tenant_id: UUID | str, user_id: UUID | str) -> int:
        tenant = _uuid(tenant_id, label="tenant id")
        user = _uuid(user_id, label="user id")
        with self.tenant_transaction(tenant) as connection:
            cursor = connection.execute(
                "UPDATE sessions SET revoked_at = clock_timestamp() "
                "WHERE tenant_id = %s AND user_id = %s AND revoked_at IS NULL",
                (str(tenant), str(user)),
            )
            return int(cursor.rowcount)
