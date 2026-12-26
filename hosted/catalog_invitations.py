"""Invitation issuance, lookup, redemption, and revocation catalog operations."""
from __future__ import annotations

from datetime import datetime
from typing import Any, Mapping
from uuid import UUID, uuid4

from .catalog_models import (
    CatalogConflict,
    CatalogError,
    InvitationRecord,
    MembershipRecord,
    UserRecord,
    _append_chained_audit,
    _email,
    _hash,
    _invitation,
    _one,
    _role,
    _row_value,
    _scope_advisory_lock_key,
    _uuid,
)
from .migrations import _transaction


class _CatalogInvitationsMixin:
    _connection: Any
    tenant_transaction: Any

    def create_invitation(
        self,
        tenant_id: UUID | str,
        *,
        email: str,
        role: str,
        token_hash: str,
        invited_by_user_id: UUID | str,
        expires_at: datetime,
        invitation_id: UUID | None = None,
    ) -> InvitationRecord:
        tenant = _uuid(tenant_id, label="tenant id")
        inviter = _uuid(invited_by_user_id, label="inviter user id")
        invitation = invitation_id or uuid4()
        normalized_email = _email(email)
        invitation_role = _role(role)
        validated_token_hash = _hash(token_hash, label="invitation token hash")
        with self.tenant_transaction(tenant) as connection:
            connection.execute(
                "SELECT pg_advisory_xact_lock(%s)",
                (_scope_advisory_lock_key("invitation", tenant, normalized_email),),
            )
            authorized = _one(connection.execute(
                "SELECT t.id FROM tenants AS t JOIN memberships AS inviter "
                "ON inviter.tenant_id = t.id AND inviter.user_id = %s "
                "JOIN users AS inviter_user ON inviter_user.id = inviter.user_id "
                "WHERE t.id = %s AND t.status = 'active' "
                "AND inviter.status = 'active' AND inviter.role = 'admin' "
                "AND inviter_user.disabled_at IS NULL "
                "FOR UPDATE OF inviter",
                (str(inviter), str(tenant)),
            ))
            if authorized is None:
                raise CatalogConflict("invitation requires an active tenant administrator")
            connection.execute(
                "UPDATE invitations SET revoked_at = clock_timestamp() "
                "WHERE tenant_id = %s AND email_normalized = %s "
                "AND accepted_at IS NULL AND revoked_at IS NULL",
                (str(tenant), normalized_email),
            )
            row = _one(connection.execute(
                "INSERT INTO invitations "
                "(id, tenant_id, email_normalized, role, token_hash, invited_by_user_id, expires_at) "
                "VALUES (%s, %s, %s, %s, %s, %s, %s) "
                "RETURNING id, tenant_id, email_normalized, role, token_hash, invited_by_user_id, "
                "expires_at, accepted_at, revoked_at, created_at",
                (
                    str(invitation),
                    str(tenant),
                    normalized_email,
                    invitation_role,
                    validated_token_hash,
                    str(inviter),
                    expires_at,
                ),
            ))
        if row is None:
            raise CatalogError("invitation insert returned no record")
        return _invitation(row)

    def create_invitation_with_audit(
        self,
        tenant_id: UUID | str,
        *,
        email: str,
        role: str,
        token_hash: str,
        invited_by_user_id: UUID | str,
        expires_at: datetime,
        occurred_at: datetime,
        event: str,
        audit_details: Mapping[str, Any],
        invitation_id: UUID | None = None,
    ) -> InvitationRecord:
        """Persist an invitation and its issuance audit in one transaction."""

        tenant = _uuid(tenant_id, label="tenant id")
        inviter = _uuid(invited_by_user_id, label="inviter user id")
        invitation = invitation_id or uuid4()
        normalized_email = _email(email)
        invitation_role = _role(role)
        validated_token_hash = _hash(token_hash, label="invitation token hash")
        with self.tenant_transaction(tenant) as connection:
            connection.execute(
                "SELECT pg_advisory_xact_lock(%s)",
                (_scope_advisory_lock_key("invitation", tenant, normalized_email),),
            )
            authorized = _one(connection.execute(
                "SELECT t.id FROM tenants AS t JOIN memberships AS inviter "
                "ON inviter.tenant_id = t.id AND inviter.user_id = %s "
                "JOIN users AS inviter_user ON inviter_user.id = inviter.user_id "
                "WHERE t.id = %s AND t.status = 'active' "
                "AND inviter.status = 'active' AND inviter.role = 'admin' "
                "AND inviter_user.disabled_at IS NULL "
                "FOR UPDATE OF inviter",
                (str(inviter), str(tenant)),
            ))
            if authorized is None:
                raise CatalogConflict("invitation requires an active tenant administrator")
            connection.execute(
                "UPDATE invitations SET revoked_at = %s "
                "WHERE tenant_id = %s AND email_normalized = %s "
                "AND accepted_at IS NULL AND revoked_at IS NULL",
                (occurred_at, str(tenant), normalized_email),
            )
            row = _one(connection.execute(
                "INSERT INTO invitations"
                " (id, tenant_id, email_normalized, role, token_hash, invited_by_user_id, expires_at)"
                " VALUES (%s, %s, %s, %s, %s, %s, %s)"
                " RETURNING id, tenant_id, email_normalized, role, token_hash, invited_by_user_id,"
                " expires_at, accepted_at, revoked_at, created_at",
                (
                    str(invitation),
                    str(tenant),
                    normalized_email,
                    invitation_role,
                    validated_token_hash,
                    str(inviter),
                    expires_at,
                ),
            ))
            if row is None:
                raise CatalogError("invitation and audit insert returned no record")
            _append_chained_audit(
                connection,
                tenant_id=tenant,
                actor_user_id=inviter,
                action=event,
                target_type="invitation",
                target_id=str(invitation),
                request_id=None,
                details=audit_details,
                created_at=occurred_at,
            )
        return _invitation(row)

    def lookup_invitation_by_hash(self, token_hash: str) -> InvitationRecord | None:
        validated_hash = _hash(token_hash, label="invitation token hash")
        with self._connection() as connection:
            with _transaction(connection):
                row = _one(connection.execute(
                    "SELECT hosted_active_invitation_tenant(%s) AS tenant_id",
                    (validated_hash,),
                ))
        tenant_value = None if row is None else _row_value(row, "tenant_id", 0)
        if tenant_value is None:
            return None
        tenant = _uuid(tenant_value, label="tenant id")
        with self.tenant_transaction(tenant) as connection:
            invite_row = _one(connection.execute(
                "SELECT i.id, i.tenant_id, i.email_normalized, i.role, i.token_hash, "
                "i.invited_by_user_id, i.expires_at, i.accepted_at, i.revoked_at, i.created_at "
                "FROM invitations AS i JOIN tenants AS t ON t.id = i.tenant_id "
                "JOIN memberships AS inviter ON inviter.tenant_id = i.tenant_id "
                "AND inviter.user_id = i.invited_by_user_id "
                "JOIN users AS inviter_user ON inviter_user.id = i.invited_by_user_id "
                "WHERE i.tenant_id = %s AND i.token_hash = %s AND i.accepted_at IS NULL "
                "AND i.revoked_at IS NULL AND i.expires_at > clock_timestamp() "
                "AND t.status = 'active' AND inviter.status = 'active' AND inviter.role = 'admin' "
                "AND inviter_user.disabled_at IS NULL",
                (str(tenant), validated_hash),
            ))
        return None if invite_row is None else _invitation(invite_row)

    get_invite_by_token_hash = lookup_invitation_by_hash

    def consume_invitation(
        self,
        token_hash: str,
        *,
        user_id: UUID | str,
    ) -> MembershipRecord | None:
        """Atomically claim an unused invitation and activate its matching user."""

        validated_hash = _hash(token_hash, label="invitation token hash")
        user = _uuid(user_id, label="user id")
        with self._connection() as connection:
            with _transaction(connection):
                scope_row = _one(connection.execute(
                    "SELECT hosted_active_invitation_tenant(%s) AS tenant_id",
                    (validated_hash,),
                ))
        tenant_value = None if scope_row is None else _row_value(scope_row, "tenant_id", 0)
        if tenant_value is None:
            return None
        tenant = _uuid(tenant_value, label="tenant id")
        with self.tenant_transaction(tenant) as connection:
            row = _one(connection.execute(
                "WITH authorized AS ("
                " SELECT i.id FROM invitations AS i"
                " JOIN tenants AS t ON t.id = i.tenant_id"
                " JOIN memberships AS inviter ON inviter.tenant_id = i.tenant_id"
                " AND inviter.user_id = i.invited_by_user_id"
                " JOIN users AS inviter_user ON inviter_user.id = i.invited_by_user_id"
                " JOIN users AS u ON u.email_normalized = i.email_normalized"
                " WHERE i.tenant_id = %s AND i.token_hash = %s"
                " AND i.accepted_at IS NULL AND i.revoked_at IS NULL"
                " AND i.expires_at > clock_timestamp()"
                " AND t.status = 'active' AND inviter.status = 'active'"
                " AND inviter.role = 'admin' AND inviter_user.disabled_at IS NULL"
                " AND u.id = %s AND u.disabled_at IS NULL"
                " FOR UPDATE OF i, inviter"
                "), claimed AS ("
                " UPDATE invitations AS i SET accepted_at = clock_timestamp()"
                " FROM authorized AS allowed WHERE i.id = allowed.id"
                " RETURNING i.tenant_id, i.role"
                ") INSERT INTO memberships (tenant_id, user_id, role, status)"
                " SELECT tenant_id, %s, role, 'active' FROM claimed"
                " ON CONFLICT (tenant_id, user_id) DO UPDATE"
                " SET role = EXCLUDED.role, status = 'active', updated_at = clock_timestamp()"
                " RETURNING tenant_id, user_id, role, status",
                (str(tenant), validated_hash, str(user), str(user)),
            ))
        if row is None:
            return None
        return MembershipRecord(
            tenant_id=_uuid(_row_value(row, "tenant_id"), label="tenant id"),
            user_id=_uuid(_row_value(row, "user_id"), label="user id"),
            role=str(_row_value(row, "role")),
            status=str(_row_value(row, "status")),
        )

    redeem_invite = consume_invitation

    def redeem_invitation_with_user(
        self,
        token_hash: str,
        *,
        email: str,
        display_name: str,
        password_hash: str,
        redeemed_at: datetime,
        audit_event: str = "auth.registration.completed",
        audit_details: Mapping[str, Any] | None = None,
        user_id: UUID | None = None,
        expected_existing_user_id: UUID | str | None = None,
    ) -> tuple[UserRecord, MembershipRecord] | None:
        """Atomically claim one invite, create/reuse its user, and activate membership."""

        validated_hash = _hash(token_hash, label="invitation token hash")
        normalized_email = _email(email)
        user = user_id or uuid4()
        expected_existing = (
            _uuid(expected_existing_user_id, label="expected existing user id")
            if expected_existing_user_id is not None
            else None
        )
        expected_existing_value = (
            str(expected_existing) if expected_existing is not None else None
        )
        with self._connection() as connection:
            with _transaction(connection):
                scope_row = _one(connection.execute(
                    "SELECT hosted_active_invitation_tenant(%s) AS tenant_id",
                    (validated_hash,),
                ))
        tenant_value = None if scope_row is None else _row_value(scope_row, "tenant_id", 0)
        if tenant_value is None:
            return None
        tenant = _uuid(tenant_value, label="tenant id")
        with self.tenant_transaction(tenant) as connection:
            row = _one(connection.execute(
                "WITH authorized AS ("
                " SELECT i.id, i.tenant_id, i.email_normalized, i.role,"
                " %s::uuid AS expected_existing_user_id"
                " FROM invitations AS i JOIN tenants AS t ON t.id = i.tenant_id"
                " JOIN memberships AS inviter ON inviter.tenant_id = i.tenant_id"
                " AND inviter.user_id = i.invited_by_user_id"
                " JOIN users AS inviter_user ON inviter_user.id = i.invited_by_user_id"
                " WHERE i.tenant_id = %s AND i.token_hash = %s"
                " AND i.email_normalized = %s"
                " AND i.accepted_at IS NULL AND i.revoked_at IS NULL"
                " AND i.expires_at > %s"
                " AND t.status = 'active' AND inviter.status = 'active'"
                " AND inviter.role = 'admin' AND inviter_user.disabled_at IS NULL"
                " AND ((%s::uuid IS NULL AND NOT EXISTS ("
                "   SELECT 1 FROM users AS existing"
                "   WHERE existing.email_normalized = i.email_normalized"
                " )) OR (%s::uuid IS NOT NULL AND EXISTS ("
                "   SELECT 1 FROM users AS existing"
                "   WHERE existing.email_normalized = i.email_normalized"
                "   AND existing.id = %s::uuid AND existing.disabled_at IS NULL"
                " )))"
                " FOR UPDATE OF i, inviter"
                "), existing_user AS ("
                " SELECT u.id, u.email_normalized, u.display_name, u.password_hash,"
                " u.disabled_at, u.created_at"
                " FROM authorized AS allowed JOIN users AS u"
                " ON u.id = allowed.expected_existing_user_id"
                " AND u.email_normalized = allowed.email_normalized"
                " WHERE allowed.expected_existing_user_id IS NOT NULL"
                " AND u.disabled_at IS NULL"
                "), inserted_user AS ("
                " INSERT INTO users (id, email_normalized, display_name, password_hash)"
                " SELECT %s, allowed.email_normalized, %s, %s FROM authorized AS allowed"
                " WHERE allowed.expected_existing_user_id IS NULL"
                " ON CONFLICT DO NOTHING"
                " RETURNING id, email_normalized, display_name, password_hash, disabled_at, created_at"
                "), resolved_user AS ("
                " SELECT id, email_normalized, display_name, password_hash, disabled_at, created_at"
                " FROM existing_user UNION ALL"
                " SELECT id, email_normalized, display_name, password_hash, disabled_at, created_at"
                " FROM inserted_user"
                "), claimed AS ("
                " UPDATE invitations AS i SET accepted_at = %s"
                " FROM authorized AS allowed CROSS JOIN resolved_user AS u"
                " WHERE i.id = allowed.id AND u.email_normalized = allowed.email_normalized"
                " RETURNING i.tenant_id, i.role"
                "), activated AS ("
                " INSERT INTO memberships (tenant_id, user_id, role, status)"
                " SELECT claimed.tenant_id, resolved_user.id, claimed.role, 'active'"
                " FROM claimed CROSS JOIN resolved_user"
                " ON CONFLICT (tenant_id, user_id) DO UPDATE"
                " SET role = EXCLUDED.role, status = 'active', updated_at = clock_timestamp()"
                " RETURNING tenant_id, user_id, role, status"
                ") SELECT u.id, u.email_normalized, u.display_name, u.password_hash,"
                " u.disabled_at, u.created_at, a.tenant_id AS membership_tenant_id,"
                " a.user_id AS membership_user_id, a.role AS membership_role,"
                " a.status AS membership_status"
                " FROM resolved_user AS u CROSS JOIN activated AS a",
                (
                    expected_existing_value,
                    str(tenant),
                    validated_hash,
                    normalized_email,
                    redeemed_at,
                    expected_existing_value,
                    expected_existing_value,
                    expected_existing_value,
                    str(user),
                    display_name.strip(),
                    password_hash,
                    redeemed_at,
                ),
            ))
            if row is not None:
                redeemed_user = _uuid(_row_value(row, "id"), label="user id")
                _append_chained_audit(
                    connection,
                    tenant_id=tenant,
                    actor_user_id=redeemed_user,
                    action=audit_event,
                    target_type="user",
                    target_id=str(redeemed_user),
                    request_id=None,
                    details=audit_details,
                    created_at=redeemed_at,
                )
        if row is None:
            return None
        return (
            UserRecord(
                id=_uuid(_row_value(row, "id"), label="user id"),
                email_normalized=str(_row_value(row, "email_normalized")),
                display_name=str(_row_value(row, "display_name")),
                password_hash=str(_row_value(row, "password_hash")),
                disabled_at=_row_value(row, "disabled_at"),
                created_at=_row_value(row, "created_at"),
            ),
            MembershipRecord(
                tenant_id=_uuid(_row_value(row, "membership_tenant_id"), label="tenant id"),
                user_id=_uuid(_row_value(row, "membership_user_id"), label="user id"),
                role=str(_row_value(row, "membership_role")),
                status=str(_row_value(row, "membership_status")),
            ),
        )

    def revoke_invitation_by_hash(self, token_hash: str) -> bool:
        validated_hash = _hash(token_hash, label="invitation token hash")
        invitation = self.lookup_invitation_by_hash(validated_hash)
        if invitation is None:
            return False
        with self.tenant_transaction(invitation.tenant_id) as connection:
            cursor = connection.execute(
                "UPDATE invitations SET revoked_at = clock_timestamp() "
                "WHERE tenant_id = %s AND token_hash = %s AND accepted_at IS NULL "
                "AND revoked_at IS NULL",
                (str(invitation.tenant_id), validated_hash),
            )
            return int(cursor.rowcount) == 1
