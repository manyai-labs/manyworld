"""Core exceptions, catalog protocol, identifier validators, and handle state machine."""
from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
import re
from typing import TYPE_CHECKING, Any, Mapping, Protocol, Sequence, runtime_checkable
from uuid import UUID

if TYPE_CHECKING:
    from hosted.worker_client import WorkerProcessClient


_TERMINAL_RUN_STATUSES = frozenset({"stopped", "failed", "archived"})
_PROFILE_SLUG_RE = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,62}[a-z0-9])?$")
_RUN_KEY_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,159}$")
_SNAPSHOT_SEQUENCE_RE = re.compile(r"-s(?P<sequence>[0-9]{8})-[a-z]+\.sqlite3$")


class HostedRunError(RuntimeError):
    """Base class for hosted run lifecycle failures."""


class InvalidProfile(HostedRunError, ValueError):
    """The requested profile is not in the server-owned allowlist."""


class InvalidRunIdentifier(HostedRunError, ValueError):
    """A public run or tenant identifier was malformed."""


class RunCapacityExceeded(HostedRunError):
    """This supervisor has reached its configured in-memory run bound."""


class WriterLeaseUnavailable(HostedRunError):
    """Another process owns the run's writer lease."""


class WriterLeaseLost(HostedRunError):
    """The control-plane lease was lost while publishing a boundary."""


@runtime_checkable
class CatalogProtocol(Protocol):
    """The narrow catalog surface required by the supervisor.

    ``HostedCatalog`` implements this protocol.  Tests and embedders can use a
    transactionally equivalent in-memory implementation without importing
    PostgreSQL.
    """

    def create_run(self, tenant_id: Any, **kwargs: Any) -> Any: ...

    def get_run(self, tenant_id: Any, run_id: Any) -> Any | None: ...

    def list_runs(self, tenant_id: Any, *, limit: int = 100) -> Sequence[Any]: ...

    def list_active_runs(self) -> Sequence[Any]: ...

    def list_external_agents_for_run(
        self, tenant_id: Any, run_id: Any,
    ) -> Sequence[Any]: ...

    def acquire_writer_lease(
        self, tenant_id: Any, run_id: Any, *, owner: str, ttl_seconds: int
    ) -> Any | None: ...

    def renew_writer_lease(
        self,
        tenant_id: Any,
        run_id: Any,
        *,
        owner: str,
        token: Any,
        ttl_seconds: int,
    ) -> bool: ...

    def release_writer_lease(
        self, tenant_id: Any, run_id: Any, *, token: Any
    ) -> bool: ...

    def update_snapshot_pointer(
        self,
        tenant_id: Any,
        run_id: Any,
        *,
        lease_token: Any,
        object_key: str,
        sha256: str,
        size_bytes: int,
    ) -> bool: ...

    def update_run_status(
        self,
        tenant_id: Any,
        run_id: Any,
        status: str,
        *,
        lease_token: Any | None = None,
    ) -> Any | None: ...


def _record_value(record: Any, name: str, default: Any = None) -> Any:
    if isinstance(record, Mapping):
        return record.get(name, default)
    return getattr(record, name, default)


def _public_run_id(value: Any) -> str:
    try:
        return str(UUID(str(value)))
    except (TypeError, ValueError, AttributeError) as exc:
        raise InvalidRunIdentifier("hosted run id must be a UUID") from exc


def _tenant_id(value: Any) -> str:
    try:
        return str(UUID(str(value)))
    except (TypeError, ValueError, AttributeError) as exc:
        raise InvalidRunIdentifier("hosted tenant id must be a UUID") from exc


def _owner_user_id(value: Any) -> str:
    try:
        return str(UUID(str(value)))
    except (TypeError, ValueError, AttributeError) as exc:
        raise InvalidRunIdentifier("hosted owner user id must be a UUID") from exc


def _run_key(value: Any) -> str:
    candidate = str(value)
    if _RUN_KEY_RE.fullmatch(candidate) is None:
        raise InvalidRunIdentifier("catalog run key is not a safe local identifier")
    return candidate


def _profile_slug(value: Any) -> str:
    candidate = str(value)
    if _PROFILE_SLUG_RE.fullmatch(candidate) is None:
        raise InvalidProfile("profile slug must be a lowercase allowlist identifier")
    return candidate


def snapshot_sequence_from_record(record: Any) -> int:
    key = _record_value(record, "snapshot_object_key")
    if not key:
        return 0
    match = _SNAPSHOT_SEQUENCE_RE.search(str(key))
    return int(match.group("sequence")) if match else 0


class HandleLifecycleState(str, Enum):
    """Explicit handle lifecycle states breaking snapshot/retire/close recursion."""

    ACTIVE = "active"
    RETIRING = "retiring"
    CLOSED = "closed"


@dataclass
class RunHandle:
    """One loaded tenant run and its independently scoped ASGI application or worker."""

    tenant_id: str
    public_run_id: str
    owner_user_id: str
    profile_slug: str
    work_dir: Path
    data_dir: Path
    world_run_id: str
    world: Any
    app: Any
    controller: Any
    lease_token: Any
    catalog_record: Any
    worker: WorkerProcessClient | None = None
    snapshot_sequence: int = 0
    snapshot_lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    close_lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    snapshot_tasks: set[asyncio.Task[Any]] = field(default_factory=set)
    snapshot_errors: list[BaseException] = field(default_factory=list)
    snapshot_failed: bool = False
    observed_controller_task: asyncio.Task[Any] | None = None
    lease_task: asyncio.Task[Any] | None = None
    exit_task: asyncio.Task[Any] | None = None
    event_loop: asyncio.AbstractEventLoop | None = None
    lease_lost: bool = False
    lifecycle_state: HandleLifecycleState = HandleLifecycleState.ACTIVE

    @property
    def closed(self) -> bool:
        return self.lifecycle_state is HandleLifecycleState.CLOSED

    @closed.setter
    def closed(self, value: bool) -> None:
        """Backwards-compatible setter; clearing closed does not interrupt RETIRING."""
        if value:
            self.lifecycle_state = HandleLifecycleState.CLOSED
        elif self.lifecycle_state is HandleLifecycleState.CLOSED:
            self.lifecycle_state = HandleLifecycleState.ACTIVE

    def begin_retiring(self) -> bool:
        """Transition ACTIVE -> RETIRING once; returns False if already retiring/closed."""
        if self.lifecycle_state is not HandleLifecycleState.ACTIVE:
            return False
        self.lifecycle_state = HandleLifecycleState.RETIRING
        return True

    def mark_closed(self) -> None:
        self.lifecycle_state = HandleLifecycleState.CLOSED

    @property
    def database_path(self) -> Path:
        """Internal-only path used by snapshot code; never serialize this."""
        if self.world is not None:
            return Path(self.world.store.path)
        return self.data_dir / f"{self.world_run_id}.db"

    @property
    def worker_pid(self) -> int | None:
        return self.worker.pid if self.worker is not None else None

    @property
    def current_tick(self) -> int:
        if self.world is not None:
            return int(self.world.store.tick)
        if self.worker is not None:
            return int(self.worker.tick)
        return 0

    @property
    def current_world_status(self) -> str:
        if self.world is not None:
            return str(self.world.status)
        if self.worker is not None:
            return str(self.worker.world_status)
        return "paused"

    def status(self) -> dict[str, Any]:
        """Return a path-free status document safe for hosted APIs."""
        record = self.catalog_record
        return {
            "run_id": self.public_run_id,
            "tenant_id": self.tenant_id,
            "profile_slug": self.profile_slug,
            "status": str(_record_value(record, "status", self.current_world_status)),
            "tick": self.current_tick,
            "snapshot_failed": self.snapshot_failed,
            "snapshot": (
                {
                    "object_key": str(_record_value(record, "snapshot_object_key")),
                    "sha256": str(_record_value(record, "snapshot_sha256")),
                    "size_bytes": int(_record_value(record, "snapshot_size_bytes", 0)),
                }
                if _record_value(record, "snapshot_object_key")
                else None
            ),
        }
