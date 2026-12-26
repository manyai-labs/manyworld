"""Hosted run, writer-lease, snapshot pointer, and schema-version catalog operations."""
from __future__ import annotations

import json
from typing import Any, Mapping
from uuid import UUID, uuid4

from .catalog_models import (
    CatalogError,
    RunRecord,
    _ACTIVE_RUN_STATUSES,
    _RUN_STATUSES,
    _hash,
    _one,
    _row_value,
    _run,
    _uuid,
)
from .migrations import _transaction


class _CatalogRunsMixin:
    _connection: Any
    tenant_transaction: Any

    def create_run(
        self,
        tenant_id: UUID | str,
        *,
        owner_user_id: UUID | str,
        run_key: str,
        display_name: str,
        schema_version: int,
        engine_semantics_version: int,
        catalog: Mapping[str, Any] | None = None,
        run_id: UUID | None = None,
    ) -> RunRecord:
        tenant = _uuid(tenant_id, label="tenant id")
        owner = _uuid(owner_user_id, label="owner user id")
        run = run_id or uuid4()
        if schema_version < 1 or engine_semantics_version < 1:
            raise ValueError("run schema and semantics versions must be positive")
        catalog_json = json.dumps(dict(catalog or {}), sort_keys=True, separators=(",", ":"))
        with self.tenant_transaction(tenant) as connection:
            row = _one(connection.execute(
                "INSERT INTO runs "
                "(id, tenant_id, owner_user_id, run_key, display_name, schema_version, "
                "engine_semantics_version, catalog_json) "
                "VALUES (%s, %s, %s, %s, %s, %s, %s, %s::jsonb) RETURNING *",
                (
                    str(run),
                    str(tenant),
                    str(owner),
                    run_key.strip(),
                    display_name.strip(),
                    int(schema_version),
                    int(engine_semantics_version),
                    catalog_json,
                ),
            ))
        if row is None:
            raise CatalogError("run insert returned no record")
        return _run(row)

    def get_run(self, tenant_id: UUID | str, run_id: UUID | str) -> RunRecord | None:
        tenant = _uuid(tenant_id, label="tenant id")
        run = _uuid(run_id, label="run id")
        with self.tenant_transaction(tenant) as connection:
            row = _one(connection.execute(
                "SELECT * FROM runs WHERE tenant_id = %s AND id = %s",
                (str(tenant), str(run)),
            ))
        return None if row is None else _run(row)

    def list_runs(self, tenant_id: UUID | str, *, limit: int = 100) -> tuple[RunRecord, ...]:
        tenant = _uuid(tenant_id, label="tenant id")
        if not (1 <= limit <= 500):
            raise ValueError("run list limit must be between 1 and 500")
        with self.tenant_transaction(tenant) as connection:
            rows = connection.execute(
                "SELECT * FROM runs WHERE tenant_id = %s ORDER BY updated_at DESC, id LIMIT %s",
                (str(tenant), int(limit)),
            ).fetchall()
        return tuple(_run(row) for row in rows)

    def update_run_status(
        self,
        tenant_id: UUID | str,
        run_id: UUID | str,
        status: str,
        *,
        lease_token: UUID | str | None = None,
    ) -> RunRecord | None:
        tenant = _uuid(tenant_id, label="tenant id")
        run = _uuid(run_id, label="run id")
        if status not in _RUN_STATUSES:
            raise ValueError("invalid hosted run status")
        lease = _uuid(lease_token, label="writer lease token") if lease_token is not None else None
        terminal = status in {"stopped", "failed", "archived"}
        lease_clear = (
            ", writer_lease_owner = NULL, writer_lease_token = NULL, writer_lease_expires_at = NULL"
            if terminal
            else ""
        )
        lease_predicate = (
            " AND writer_lease_token = %s AND writer_lease_expires_at > clock_timestamp()"
            if lease is not None
            else ""
        )
        params: tuple[Any, ...] = (status, str(tenant), str(run))
        if lease is not None:
            params += (str(lease),)
        with self.tenant_transaction(tenant) as connection:
            row = _one(connection.execute(
                "UPDATE runs SET status = %s, updated_at = clock_timestamp()"
                + lease_clear
                + " WHERE tenant_id = %s AND id = %s"
                + lease_predicate
                + " RETURNING *",
                params,
            ))
        return None if row is None else _run(row)

    def transfer_run_owner(
        self,
        tenant_id: UUID | str,
        run_id: UUID | str,
        new_owner_user_id: UUID | str,
    ) -> RunRecord | None:
        tenant = _uuid(tenant_id, label="tenant id")
        run = _uuid(run_id, label="run id")
        new_owner = _uuid(new_owner_user_id, label="new owner user id")
        with self.tenant_transaction(tenant) as connection:
            row = _one(connection.execute(
                "SELECT * FROM hosted_transfer_run_owner(%s, %s, %s)",
                (str(tenant), str(run), str(new_owner)),
            ))
        return None if row is None else _run(row)

    def list_active_runs(self) -> tuple[RunRecord, ...]:
        """Restart-safe supervisor discovery with each full row read under RLS."""

        with self._connection() as connection:
            with _transaction(connection):
                scopes = connection.execute(
                    "SELECT tenant_id, run_id FROM hosted_active_run_scopes()"
                ).fetchall()
        active: list[RunRecord] = []
        for scope in scopes:
            tenant = _uuid(_row_value(scope, "tenant_id", 0), label="tenant id")
            run_id = _uuid(_row_value(scope, "run_id", 1), label="run id")
            record = self.get_run(tenant, run_id)
            if record is not None and record.status in _ACTIVE_RUN_STATUSES:
                active.append(record)
        return tuple(active)

    def acquire_writer_lease(
        self,
        tenant_id: UUID | str,
        run_id: UUID | str,
        *,
        owner: str,
        ttl_seconds: int = 60,
    ) -> UUID | None:
        tenant = _uuid(tenant_id, label="tenant id")
        run = _uuid(run_id, label="run id")
        if not owner.strip() or len(owner) > 200:
            raise ValueError("writer lease owner must be 1 to 200 characters")
        if not (5 <= ttl_seconds <= 3600):
            raise ValueError("writer lease TTL must be between 5 and 3600 seconds")
        token = uuid4()
        with self.tenant_transaction(tenant) as connection:
            row = _one(connection.execute(
                "UPDATE runs SET writer_lease_owner = %s, writer_lease_token = %s, "
                "writer_lease_expires_at = clock_timestamp() + (%s * interval '1 second'), "
                "updated_at = clock_timestamp() "
                "WHERE tenant_id = %s AND id = %s "
                "AND (writer_lease_token IS NULL OR writer_lease_expires_at <= clock_timestamp()) "
                "RETURNING writer_lease_token",
                (owner.strip(), str(token), int(ttl_seconds), str(tenant), str(run)),
            ))
        if row is None:
            return None
        return _uuid(_row_value(row, "writer_lease_token", 0), label="writer lease token")

    def renew_writer_lease(
        self,
        tenant_id: UUID | str,
        run_id: UUID | str,
        *,
        owner: str,
        token: UUID | str,
        ttl_seconds: int = 60,
    ) -> bool:
        tenant = _uuid(tenant_id, label="tenant id")
        run = _uuid(run_id, label="run id")
        lease = _uuid(token, label="writer lease token")
        if not (5 <= ttl_seconds <= 3600):
            raise ValueError("writer lease TTL must be between 5 and 3600 seconds")
        with self.tenant_transaction(tenant) as connection:
            cursor = connection.execute(
                "UPDATE runs SET writer_lease_expires_at = clock_timestamp() + (%s * interval '1 second'), "
                "updated_at = clock_timestamp() "
                "WHERE tenant_id = %s AND id = %s AND writer_lease_owner = %s "
                "AND writer_lease_token = %s AND writer_lease_expires_at > clock_timestamp()",
                (int(ttl_seconds), str(tenant), str(run), owner, str(lease)),
            )
            return int(cursor.rowcount) == 1

    def release_writer_lease(
        self, tenant_id: UUID | str, run_id: UUID | str, *, token: UUID | str
    ) -> bool:
        tenant = _uuid(tenant_id, label="tenant id")
        run = _uuid(run_id, label="run id")
        lease = _uuid(token, label="writer lease token")
        with self.tenant_transaction(tenant) as connection:
            cursor = connection.execute(
                "UPDATE runs SET writer_lease_owner = NULL, writer_lease_token = NULL, "
                "writer_lease_expires_at = NULL, updated_at = clock_timestamp() "
                "WHERE tenant_id = %s AND id = %s AND writer_lease_token = %s",
                (str(tenant), str(run), str(lease)),
            )
            return int(cursor.rowcount) == 1

    def update_snapshot_pointer(
        self,
        tenant_id: UUID | str,
        run_id: UUID | str,
        *,
        lease_token: UUID | str,
        object_key: str,
        sha256: str,
        size_bytes: int,
        schema_version: int | None = None,
    ) -> bool:
        tenant = _uuid(tenant_id, label="tenant id")
        run = _uuid(run_id, label="run id")
        lease = _uuid(lease_token, label="writer lease token")
        if not object_key.strip() or len(object_key) > 1024:
            raise ValueError("snapshot object key must be 1 to 1024 characters")
        if size_bytes < 0:
            raise ValueError("snapshot size must not be negative")
        with self.tenant_transaction(tenant) as connection:
            if schema_version is not None:
                cursor = connection.execute(
                    "UPDATE runs SET snapshot_object_key = %s, snapshot_sha256 = %s, "
                    "snapshot_size_bytes = %s, schema_version = GREATEST(schema_version, %s), "
                    "snapshot_updated_at = clock_timestamp(), "
                    "updated_at = clock_timestamp() "
                    "WHERE tenant_id = %s AND id = %s AND writer_lease_token = %s "
                    "AND writer_lease_expires_at > clock_timestamp()",
                    (
                        object_key.strip(),
                        _hash(sha256, label="snapshot SHA-256"),
                        int(size_bytes),
                        int(schema_version),
                        str(tenant),
                        str(run),
                        str(lease),
                    ),
                )
            else:
                cursor = connection.execute(
                    "UPDATE runs SET snapshot_object_key = %s, snapshot_sha256 = %s, "
                    "snapshot_size_bytes = %s, snapshot_updated_at = clock_timestamp(), "
                    "updated_at = clock_timestamp() "
                    "WHERE tenant_id = %s AND id = %s AND writer_lease_token = %s "
                    "AND writer_lease_expires_at > clock_timestamp()",
                    (
                        object_key.strip(),
                        _hash(sha256, label="snapshot SHA-256"),
                        int(size_bytes),
                        str(tenant),
                        str(run),
                        str(lease),
                    ),
                )
            return int(cursor.rowcount) == 1

    def update_run_schema_version(
        self,
        tenant_id: UUID | str,
        run_id: UUID | str,
        *,
        lease_token: UUID | str,
        schema_version: int,
    ) -> bool:
        tenant = _uuid(tenant_id, label="tenant id")
        run = _uuid(run_id, label="run id")
        lease = _uuid(lease_token, label="writer lease token")
        if isinstance(schema_version, bool) or int(schema_version) < 1:
            raise ValueError("schema_version must be a positive integer")
        with self.tenant_transaction(tenant) as connection:
            cursor = connection.execute(
                "UPDATE runs SET schema_version = GREATEST(schema_version, %s), "
                "updated_at = clock_timestamp() "
                "WHERE tenant_id = %s AND id = %s AND writer_lease_token = %s "
                "AND writer_lease_expires_at > clock_timestamp()",
                (int(schema_version), str(tenant), str(run), str(lease)),
            )
            return int(cursor.rowcount) == 1
