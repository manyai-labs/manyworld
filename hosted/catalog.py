"""Typed, tenant-scoped access to the R22 PostgreSQL control plane.

Composed from focused aggregate modules (`catalog_models`, `catalog_identity`,
`catalog_invitations`, `catalog_runs`, `catalog_external`, `catalog_security`)
behind a single transaction-oriented ``HostedCatalog`` facade.
"""
from __future__ import annotations

from contextlib import contextmanager
from datetime import timedelta
import re
from typing import Any, Callable, Iterator
from uuid import UUID

from agents.external_contract import MAX_OAUTH_CLIENTS
from .catalog_external import _CatalogExternalMixin
from .catalog_identity import _CatalogIdentityMixin
from .catalog_invitations import _CatalogInvitationsMixin
from .catalog_models import (
    CatalogConflict,
    CatalogError,
    ExternalAgentRecord,
    ExternalCredentialRecord,
    InvitationRecord,
    LoginThrottleReservation,
    MembershipRecord,
    RunRecord,
    SessionRecord,
    TENANT_CONTEXT_SQL,
    TenantRecord,
    UserRecord,
    _ACTIVE_RUN_STATUSES,
    _HASH_RE,
    _RUN_STATUSES,
    _advisory_lock_key,
    _append_chained_audit,
    _email,
    _external_agent,
    _external_credential,
    _hash,
    _invitation,
    _json_mapping,
    _one,
    _optional_row_value,
    _role,
    _row_value,
    _run,
    _scope_advisory_lock_key,
    _session,
    _text_array,
    _uuid,
)
from .catalog_runs import _CatalogRunsMixin
from .catalog_security import _CatalogSecurityMixin
from .migrations import _transaction


class HostedCatalog(
    _CatalogIdentityMixin,
    _CatalogInvitationsMixin,
    _CatalogRunsMixin,
    _CatalogExternalMixin,
    _CatalogSecurityMixin,
):
    """Small transaction-oriented catalog; it never exposes an unscoped query API."""

    def __init__(
        self,
        dsn: str,
        *,
        connect: Callable[[str], Any] | None = None,
        pool: Any | None = None,
        expected_role: str | None = None,
        capability: str = "web",
        forbidden_role: str | None = None,
        connect_timeout_seconds: int = 10,
        auth_attempt_retention: timedelta = timedelta(days=7),
        max_auth_attempts_per_tenant: int = 10_000,
    ):
        if not dsn.strip():
            raise ValueError("catalog DSN must not be empty")
        if connect is not None and pool is not None:
            raise ValueError("catalog accepts either connect or pool, not both")
        if (
            isinstance(connect_timeout_seconds, bool)
            or not isinstance(connect_timeout_seconds, int)
            or not (1 <= connect_timeout_seconds <= 300)
        ):
            raise ValueError("catalog connect timeout must be between 1 and 300 seconds")
        if (
            expected_role is not None
            and re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]{0,62}", expected_role) is None
        ):
            raise ValueError("expected database role must be a PostgreSQL identifier")
        if capability not in {"web", "supervisor"}:
            raise ValueError("catalog capability must be web or supervisor")
        if (
            forbidden_role is not None
            and re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]{0,62}", forbidden_role) is None
        ):
            raise ValueError("forbidden database role must be a PostgreSQL identifier")
        self._dsn = dsn
        self.connect_timeout_seconds = connect_timeout_seconds
        self._connect = connect or (
            lambda value: self._default_connect(
                value, connect_timeout_seconds=self.connect_timeout_seconds
            )
        )
        self._pool = pool
        self.expected_role = expected_role
        self.capability = capability
        self.forbidden_role = forbidden_role
        if not isinstance(auth_attempt_retention, timedelta) or (
            auth_attempt_retention < timedelta(hours=24)
        ):
            # Retention must always exceed the widest login-throttle window so
            # pruning can never resurrect a counted failure by dropping the
            # success row that cleared it.
            raise ValueError(
                "auth_attempt_retention must be a timedelta of at least 24 hours"
            )
        if (
            isinstance(max_auth_attempts_per_tenant, bool)
            or not isinstance(max_auth_attempts_per_tenant, int)
            or not (100 <= max_auth_attempts_per_tenant <= 1_000_000)
        ):
            raise ValueError(
                "max_auth_attempts_per_tenant must be an integer from 100 to 1000000"
            )
        self.auth_attempt_retention = auth_attempt_retention
        self.max_auth_attempts_per_tenant = max_auth_attempts_per_tenant
        self.oauth_client_ttl = timedelta(days=30)

    @staticmethod
    def _max_oauth_clients() -> int:
        # Resolve dynamically so tests patching hosted.catalog.MAX_OAUTH_CLIENTS apply cleanly.
        return MAX_OAUTH_CLIENTS

    @staticmethod
    def _default_connect(dsn: str, *, connect_timeout_seconds: int = 10) -> Any:
        try:
            import psycopg
            from psycopg.rows import dict_row
        except ImportError as exc:  # pragma: no cover - deployment preflight path
            raise CatalogError(
                "hosted PostgreSQL support requires psycopg; install the hosted dependencies"
            ) from exc
        return psycopg.connect(
            dsn,
            connect_timeout=connect_timeout_seconds,
            row_factory=dict_row,
        )

    @contextmanager
    def _connection(self) -> Iterator[Any]:
        if self._pool is not None:
            with self._pool.connection() as connection:
                yield connection
            return
        connection = self._connect(self._dsn)
        try:
            yield connection
        finally:
            connection.close()

    @contextmanager
    def tenant_transaction(self, tenant_id: UUID | str) -> Iterator[Any]:
        """Open one default-deny transaction scoped to exactly one tenant."""

        tenant = _uuid(tenant_id, label="tenant id")
        with self._connection() as connection:
            with _transaction(connection):
                connection.execute(TENANT_CONTEXT_SQL, (str(tenant),))
                yield connection


__all__ = [
    "CatalogConflict",
    "CatalogError",
    "ExternalAgentRecord",
    "ExternalCredentialRecord",
    "HostedCatalog",
    "InvitationRecord",
    "LoginThrottleReservation",
    "MAX_OAUTH_CLIENTS",
    "MembershipRecord",
    "RunRecord",
    "SessionRecord",
    "TENANT_CONTEXT_SQL",
    "TenantRecord",
    "UserRecord",
    "_ACTIVE_RUN_STATUSES",
    "_HASH_RE",
    "_RUN_STATUSES",
    "_advisory_lock_key",
    "_append_chained_audit",
    "_email",
    "_external_agent",
    "_external_credential",
    "_hash",
    "_invitation",
    "_json_mapping",
    "_one",
    "_optional_row_value",
    "_role",
    "_row_value",
    "_run",
    "_scope_advisory_lock_key",
    "_session",
    "_text_array",
    "_uuid",
]
