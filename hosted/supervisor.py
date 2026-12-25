"""Tenant-scoped supervision for hosted simulation runs.

The simulator remains a one-``World``/one-SQLite-file application.  This
module composes those applications behind a bounded control-plane supervisor
delegating models/state-machine transitions (`supervisor_models`), lifecycle
bootstrapping/teardown (`supervisor_lifecycle`), boundary snapshots/archives
(`supervisor_snapshots`), and background watchers (`supervisor_watchers`)
without cyclic module dependencies.
"""
from __future__ import annotations

import asyncio
import logging
import os
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence
from uuid import UUID, uuid4

from engine.storage_policy import StoragePolicy
from hosted.artifacts import ArtifactMetadata, ArtifactStore
from hosted.snapshot_retention import prune_local_snapshots
from hosted.supervisor_lifecycle import (
    build_bounded_config,
    build_inprocess_handle,
    build_worker_handle,
    check_tenant_storage,
    cleanup_failed_create,
    cleanup_failed_open,
    cleanup_opened_runtime,
    ensure_run_directories,
    finalize_handle_resources,
    load_profile_config,
    open_existing_run_runtime,
    provision_new_run_runtime,
    reconcile_external_connections,
    register_new_run_in_catalog,
    remove_failed_work_dir,
    restore_record_snapshot,
    validate_and_normalize_profiles,
    validate_supervisor_options,
)
from hosted.supervisor_models import (
    CatalogProtocol,
    HandleLifecycleState,
    HostedRunError,
    InvalidProfile,
    InvalidRunIdentifier,
    RunCapacityExceeded,
    RunHandle,
    WriterLeaseLost,
    WriterLeaseUnavailable,
    _PROFILE_SLUG_RE,
    _RUN_KEY_RE,
    _SNAPSHOT_SEQUENCE_RE,
    _TERMINAL_RUN_STATUSES,
    _owner_user_id,
    _profile_slug,
    _public_run_id,
    _record_value,
    _run_key,
    _tenant_id,
    snapshot_sequence_from_record,
)
from hosted.supervisor_snapshots import (
    drain_handle_snapshots,
    export_season_archive_bundle,
    publish_boundary_snapshot,
    record_snapshot_failure,
    record_storage_pause,
    track_snapshot_task,
)
from hosted.supervisor_watchers import (
    _RETIRE_TASKS,
    cancel_task_if_wrong_loop,
    cleanup_crashed_worker_handle,
    mark_handle_lease_lost,
    observe_control_request,
    schedule_handle_retirement,
    schedule_snapshot_threadsafe,
    start_lease_heartbeat,
    start_worker_exit_watcher,
    stop_handle_runtime,
)
from hosted.worker_client import WorkerProcessClient
from observability import get_logger, log_event as operational_log
from world.bootstrap import open_run

logger = get_logger("hosted.supervisor")


class HostedRunSupervisor:
    """Bounded owner of tenant-isolated ``World`` instances."""

    def __init__(
        self,
        catalog: CatalogProtocol,
        artifact_store: ArtifactStore,
        *,
        work_root: str | Path,
        profiles: Mapping[str, str | Path | Mapping[str, Any]],
        instance_id: str | None = None,
        max_loaded_runs: int = 32,
        lease_ttl_seconds: int = 60,
        snapshot_interval_ticks: int = 5,
        shutdown_grace_seconds: int = 30,
        checkpoint_root: str | Path | None = None,
        storage_policy: StoragePolicy | None = None,
        snapshot_keep_last: int = 0,
        streaming_backup: Any = None,
        worker_mode: str = "inprocess",
        worker_startup_timeout_seconds: float = 30.0,
        run_id_factory: Callable[[], UUID | str] = uuid4,
    ) -> None:
        self.profiles = validate_and_normalize_profiles(profiles)
        resolved_instance_id, resolved_work_root, resolved_checkpoint_root = (
            validate_supervisor_options(
                artifact_store=artifact_store,
                work_root=work_root,
                checkpoint_root=checkpoint_root,
                instance_id=instance_id,
                max_loaded_runs=max_loaded_runs,
                lease_ttl_seconds=lease_ttl_seconds,
                snapshot_interval_ticks=snapshot_interval_ticks,
                shutdown_grace_seconds=shutdown_grace_seconds,
                snapshot_keep_last=snapshot_keep_last,
                streaming_backup=streaming_backup,
                worker_mode=worker_mode,
                default_instance_id=f"hosted-supervisor-{uuid4().hex[:12]}",
            )
        )
        self.catalog = catalog
        self.artifact_store = artifact_store
        self.work_root = resolved_work_root
        self.checkpoint_root = resolved_checkpoint_root
        self.storage_policy = storage_policy
        self.snapshot_keep_last = snapshot_keep_last
        self.streaming_backup = streaming_backup
        self.worker_mode = worker_mode
        self.worker_startup_timeout_seconds = float(worker_startup_timeout_seconds)
        self.instance_id = resolved_instance_id
        self.max_loaded_runs = max_loaded_runs
        self.lease_ttl_seconds = int(lease_ttl_seconds)
        self.snapshot_interval_ticks = int(snapshot_interval_ticks)
        self.shutdown_grace_seconds = int(shutdown_grace_seconds)
        self._run_id_factory = run_id_factory
        self._handles: dict[str, RunHandle] = {}
        self._pending_run_ids: set[str] = set()
        self._handles_lock = asyncio.Lock()
        self._closing = False
        self._worker_spawns: dict[str, int] = {"create": 0, "open": 0, "respawn": 0}
        self._worker_unexpected_exits: int = 0
        self._worker_lease_fences: int = 0
        self._crashed_run_ids: set[str] = set()

    def worker_metrics_snapshot(self) -> dict[str, Any]:
        """Return live supervision counters for Prometheus scraping and diagnostics."""
        handles = tuple(self._handles.values())
        active_workers = sum(
            1
            for handle in handles
            if not handle.closed and handle.worker is not None and handle.worker.alive
        )
        loaded_runs = sum(1 for handle in handles if not handle.closed)
        return {
            "worker_mode": self.worker_mode,
            "active_workers": active_workers,
            "loaded_runs": loaded_runs,
            "spawns": dict(self._worker_spawns),
            "unexpected_exits": self._worker_unexpected_exits,
            "lease_fences": self._worker_lease_fences,
        }

    @property
    def loaded_runs(self) -> tuple[RunHandle, ...]:
        return tuple(self._handles[key] for key in sorted(self._handles))

    def ready(self) -> bool:
        """Bounded, path-free readiness check used by the hosted app."""
        catalog_probe = getattr(self.catalog, "ready", None)
        try:
            catalog_ready = bool(catalog_probe and catalog_probe())
        except Exception:
            catalog_ready = False
        return (
            not self._closing
            and catalog_ready
            and self.work_root.is_dir()
            and os.access(self.work_root, os.R_OK | os.W_OK)
        )

    def list_runs(self, tenant_id: Any, *, limit: int = 100) -> Sequence[Any]:
        return self.catalog.list_runs(_tenant_id(tenant_id), limit=limit)

    def _load_profile(self, slug: Any) -> tuple[str, dict[str, Any]]:
        return load_profile_config(self.profiles, slug)

    def _run_directories(self, tenant_id: str, public_run_id: str) -> tuple[Path, Path]:
        return ensure_run_directories(self.work_root, tenant_id, public_run_id)

    @staticmethod
    def _snapshot_sequence(record: Any) -> int:
        return snapshot_sequence_from_record(record)

    def _bounded_config(self, config: dict[str, Any], work_dir: Path) -> dict[str, Any]:
        return build_bounded_config(
            config,
            work_dir,
            work_root=self.work_root,
            checkpoint_root=self.checkpoint_root,
            storage_policy=self.storage_policy,
            streaming_backup=self.streaming_backup,
        )

    def _check_storage(self, tenant: str, *, additional_bytes: int = 0) -> None:
        check_tenant_storage(
            self.storage_policy,
            self.work_root,
            self.checkpoint_root,
            self.artifact_store,
            tenant,
            additional_bytes=additional_bytes,
        )

    def check_write_admission(self, handle: RunHandle) -> None:
        if self.storage_policy is not None:
            self.storage_policy.check_run(handle.database_path)
            self._check_storage(handle.tenant_id)

    def _remove_failed_work_dir(self, work_dir: Path) -> None:
        remove_failed_work_dir(self.work_root, work_dir)

    def _build_handle_for_runtime(
        self,
        *,
        tenant: str,
        public_id: str,
        owner: str,
        slug: str,
        work_dir: Path,
        data_dir: Path,
        world_run_id: str,
        world: Any,
        worker: WorkerProcessClient | None,
        lease_token: Any,
        record: Any,
    ) -> RunHandle:
        if worker is not None:
            return build_worker_handle(
                tenant=tenant,
                public_id=public_id,
                owner=owner,
                slug=slug,
                work_dir=work_dir,
                data_dir=data_dir,
                world_run_id=world_run_id,
                worker=worker,
                lease_token=lease_token,
                record=record,
            )
        return build_inprocess_handle(
            tenant=tenant,
            public_id=public_id,
            owner=owner,
            slug=slug,
            work_dir=work_dir,
            data_dir=data_dir,
            world_run_id=world_run_id,
            world=world,
            lease_token=lease_token,
            record=record,
            snapshot_interval_ticks=self.snapshot_interval_ticks,
            check_storage=self._check_storage,
            schedule_snapshot=self._schedule_snapshot_threadsafe,
        )

    async def create_run(
        self,
        tenant_id: Any,
        owner_user_id: Any,
        profile_slug: str,
        display_name: str,
    ) -> RunHandle:
        """Create one paused run from an allowlisted server-owned profile."""
        if self._closing:
            raise HostedRunError("supervisor is shutting down")
        tenant = _tenant_id(tenant_id)
        owner = _owner_user_id(owner_user_id)
        slug, config = self._load_profile(profile_slug)
        name = str(display_name).strip()
        if not (1 <= len(name) <= 240):
            raise ValueError("display_name must be 1 to 240 characters")

        async with self._handles_lock:
            if len(self._handles) + len(self._pending_run_ids) >= self.max_loaded_runs:
                raise RunCapacityExceeded("hosted loaded-run limit reached")
            public_id = _public_run_id(self._run_id_factory())
            if public_id in self._handles or public_id in self._pending_run_ids:
                raise HostedRunError("run id factory returned a duplicate UUID")
            work_dir, data_dir = self._run_directories(tenant, public_id)
            self._pending_run_ids.add(public_id)

        world = None
        worker: WorkerProcessClient | None = None
        record = None
        lease_token = None
        handle: RunHandle | None = None
        try:
            await asyncio.to_thread(self._check_storage, tenant)
            bounded = self._bounded_config(config, work_dir)
            world, worker, world_run_id, created_schema_version = (
                await provision_new_run_runtime(
                    worker_mode=self.worker_mode,
                    bounded=bounded,
                    data_dir=data_dir,
                    snapshot_interval_ticks=self.snapshot_interval_ticks,
                    streaming_backup_enabled=self.streaming_backup is not None,
                    tenant_id=tenant,
                    public_run_id=public_id,
                    worker_startup_timeout_seconds=self.worker_startup_timeout_seconds,
                    open_run_fn=open_run,
                )
            )
            if worker is not None:
                self._worker_spawns["create"] += 1
            record, lease_token = await register_new_run_in_catalog(
                catalog=self.catalog,
                tenant=tenant,
                owner=owner,
                public_id=public_id,
                world_run_id=world_run_id,
                display_name=name,
                slug=slug,
                bounded=bounded,
                created_schema_version=created_schema_version,
                instance_id=self.instance_id,
                lease_ttl_seconds=self.lease_ttl_seconds,
            )
            handle = self._build_handle_for_runtime(
                tenant=tenant,
                public_id=public_id,
                owner=owner,
                slug=slug,
                work_dir=work_dir,
                data_dir=data_dir,
                world_run_id=world_run_id,
                world=world,
                worker=worker,
                lease_token=lease_token,
                record=record,
            )
            async with self._handles_lock:
                if len(self._handles) >= self.max_loaded_runs:
                    raise RunCapacityExceeded("hosted loaded-run limit reached")
                self._handles[public_id] = handle
            self.bind_event_loop(handle)
            self._start_lease_heartbeat(handle)
            await self.snapshot_boundary(handle, "pause")
            return handle
        except BaseException:
            async with self._handles_lock:
                if handle is not None and self._handles.get(public_id) is handle:
                    self._handles.pop(public_id, None)
            await cleanup_failed_create(
                catalog=self.catalog,
                tenant=tenant,
                public_id=public_id,
                lease_token=lease_token,
                record=record,
                worker=worker,
                world=world,
                remove_work_dir=self._remove_failed_work_dir,
                work_dir=work_dir,
                handle=handle,
            )
            raise
        finally:
            async with self._handles_lock:
                self._pending_run_ids.discard(public_id)

    async def get_handle(
        self, tenant_id: Any, run_id: Any, *, load: bool = True
    ) -> RunHandle | None:
        """Resolve within a tenant; foreign ids intentionally look missing."""
        tenant = _tenant_id(tenant_id)
        public_id = _public_run_id(run_id)
        handle = self._handles.get(public_id)
        if handle is not None:
            if handle.tenant_id != tenant or handle.closed:
                return None
            if handle.lifecycle_state is HandleLifecycleState.RETIRING:
                if not load:
                    return None
                await self.close_run(handle)
            elif handle.worker is not None and not handle.worker.alive:
                await self._handle_worker_crash(handle)
            else:
                if handle.lease_lost:
                    raise WriterLeaseLost(f"writer lease was lost for run {public_id}")
                self.bind_event_loop(handle)
                return handle
        record = await asyncio.to_thread(self.catalog.get_run, tenant, public_id)
        if record is None or not load:
            return None
        return await self._open_record(record)

    def _reconcile_external_connections(
        self, world: Any, tenant_id: str, public_run_id: str
    ) -> None:
        reconcile_external_connections(self.catalog, world, tenant_id, public_run_id)

    def _restore_record_snapshot(
        self,
        record: Any,
        tenant: str,
        public_id: str,
        world_run_id: str,
        data_dir: Path,
    ) -> None:
        restore_record_snapshot(
            self.artifact_store,
            self.streaming_backup,
            self._check_storage,
            record,
            tenant,
            public_id,
            world_run_id,
            data_dir,
        )

    async def _open_record(self, record: Any) -> RunHandle:
        tenant = _tenant_id(_record_value(record, "tenant_id"))
        public_id = _public_run_id(_record_value(record, "id"))
        owner = _owner_user_id(_record_value(record, "owner_user_id"))
        catalog_data = _record_value(record, "catalog", {}) or {}
        if not isinstance(catalog_data, Mapping):
            raise HostedRunError("run catalog metadata must be a mapping")
        slug = _profile_slug(catalog_data.get("profile_slug", ""))
        if slug not in self.profiles:
            raise InvalidProfile(f"stored profile is no longer allowlisted: {slug}")
        world_run_id = _run_key(_record_value(record, "run_key"))

        async with self._handles_lock:
            existing = self._handles.get(public_id)
            if existing is not None:
                if existing.lifecycle_state is HandleLifecycleState.ACTIVE:
                    return existing
                if existing.lifecycle_state is HandleLifecycleState.RETIRING:
                    raise WriterLeaseUnavailable(f"run {public_id} is currently retiring")
            if public_id in self._pending_run_ids:
                raise WriterLeaseUnavailable(f"run {public_id} is already opening")
            if len(self._handles) + len(self._pending_run_ids) >= self.max_loaded_runs:
                raise RunCapacityExceeded("hosted loaded-run limit reached")
            work_dir, data_dir = self._run_directories(tenant, public_id)
            self._pending_run_ids.add(public_id)

        try:
            lease_token = await asyncio.to_thread(
                self.catalog.acquire_writer_lease,
                tenant,
                public_id,
                owner=self.instance_id,
                ttl_seconds=self.lease_ttl_seconds,
            )
        except BaseException:
            async with self._handles_lock:
                self._pending_run_ids.discard(public_id)
            raise
        if lease_token is None:
            async with self._handles_lock:
                self._pending_run_ids.discard(public_id)
            raise WriterLeaseUnavailable(f"writer lease unavailable for run {public_id}")

        world = None
        worker: WorkerProcessClient | None = None
        handle: RunHandle | None = None
        try:
            database = data_dir / f"{world_run_id}.db"
            if not database.is_file():
                await asyncio.to_thread(
                    self._restore_record_snapshot,
                    record,
                    tenant,
                    public_id,
                    world_run_id,
                    data_dir,
                )
            renewed = await asyncio.to_thread(
                self.catalog.renew_writer_lease,
                tenant,
                public_id,
                owner=self.instance_id,
                token=lease_token,
                ttl_seconds=self.lease_ttl_seconds,
            )
            if not renewed:
                raise WriterLeaseLost("writer lease lost during recovery")
            operational = self._bounded_config({}, work_dir)
            world, worker, updated = await open_existing_run_runtime(
                catalog=self.catalog,
                record=record,
                tenant=tenant,
                public_id=public_id,
                world_run_id=world_run_id,
                lease_token=lease_token,
                data_dir=data_dir,
                operational=operational,
                worker_mode=self.worker_mode,
                snapshot_interval_ticks=self.snapshot_interval_ticks,
                streaming_backup=self.streaming_backup,
                worker_startup_timeout_seconds=self.worker_startup_timeout_seconds,
                open_run_fn=open_run,
                reconcile_fn=self._reconcile_external_connections,
            )
            handle = self._build_handle_for_runtime(
                tenant=tenant,
                public_id=public_id,
                owner=owner,
                slug=slug,
                work_dir=work_dir,
                data_dir=data_dir,
                world_run_id=world_run_id,
                world=world,
                worker=worker,
                lease_token=lease_token,
                record=updated,
            )
            async with self._handles_lock:
                existing = self._handles.get(public_id)
                if existing is not None and existing.lifecycle_state is HandleLifecycleState.ACTIVE:
                    await cleanup_opened_runtime(
                        catalog=self.catalog,
                        tenant=tenant,
                        public_id=public_id,
                        lease_token=lease_token,
                        worker=worker,
                        world=world,
                        lease_event="hosted.supervisor.duplicate_open_lease_release_failed",
                    )
                    return existing
                self._handles[public_id] = handle
                if worker is not None:
                    if public_id in self._crashed_run_ids:
                        self._crashed_run_ids.discard(public_id)
                        self._worker_spawns["respawn"] += 1
                    else:
                        self._worker_spawns["open"] += 1
            self.bind_event_loop(handle)
            self._start_lease_heartbeat(handle)
            return handle
        except BaseException:
            await cleanup_failed_open(
                catalog=self.catalog,
                tenant=tenant,
                public_id=public_id,
                lease_token=lease_token,
                worker=worker,
                world=world,
                handle=handle,
                handles=self._handles,
                handles_lock=self._handles_lock,
            )
            raise
        finally:
            async with self._handles_lock:
                self._pending_run_ids.discard(public_id)

    async def recover_active_runs(self) -> tuple[RunHandle, ...]:
        """Convert pre-crash starting/running rows to paused and reload safely."""
        recovered: list[RunHandle] = []
        records = await asyncio.to_thread(self.catalog.list_active_runs)
        for record in records:
            if str(_record_value(record, "status")) not in {"starting", "running"}:
                continue
            try:
                recovered.append(await self._open_record(record))
            except WriterLeaseUnavailable:
                continue
            except Exception as exc:
                operational_log(
                    logger,
                    logging.ERROR,
                    "hosted.recover.run_failed",
                    run_id=str(_record_value(record, "id", "")),
                    error_type=type(exc).__name__,
                )
                continue
        return tuple(recovered)

    def bind_event_loop(self, handle: RunHandle) -> None:
        loop = asyncio.get_running_loop()
        handle.event_loop = loop
        handle.controller.loop = loop
        handle.lease_task = cancel_task_if_wrong_loop(handle.lease_task, loop)
        self._start_lease_heartbeat(handle)
        if handle.worker is not None and not handle.closed:
            handle.worker.start_event_stream(
                on_boundary=lambda reason, _tick, _status: self._schedule_snapshot_threadsafe(
                    handle, reason
                )
            )
            self._start_worker_exit_watcher(handle)

    def _start_worker_exit_watcher(self, handle: RunHandle) -> None:
        start_worker_exit_watcher(handle, on_crash=self._handle_worker_crash)

    async def _handle_worker_crash(self, handle: RunHandle) -> None:
        if handle.closed:
            return
        handle.mark_closed()
        self._worker_unexpected_exits += 1
        self._crashed_run_ids.add(handle.public_run_id)
        await cleanup_crashed_worker_handle(
            self.catalog,
            handle,
            handles=self._handles,
            handles_lock=self._handles_lock,
        )

    def _schedule_snapshot_threadsafe(self, handle: RunHandle, reason: str) -> None:
        schedule_snapshot_threadsafe(
            handle,
            reason,
            record_storage_pause=self._record_storage_pause,
            snapshot_boundary=self.snapshot_boundary,
        )

    async def _record_storage_pause(self, handle: RunHandle) -> None:
        await record_storage_pause(
            self.catalog, handle, on_lease_lost=self._mark_lease_lost
        )

    @staticmethod
    def _track_snapshot_task(handle: RunHandle, task: asyncio.Task[Any]) -> None:
        track_snapshot_task(handle, task)

    async def snapshot_boundary(
        self, handle: RunHandle, reason: str, *, manual: bool = False
    ) -> ArtifactMetadata:
        """Publish one immutable consistent snapshot and advance its pointer."""
        if reason not in {"tick", "pause", "stop"}:
            raise ValueError("snapshot reason must be tick, pause, or stop")
        if handle.closed:
            raise HostedRunError("cannot snapshot a closed run")
        if handle.lease_lost:
            raise WriterLeaseLost(
                f"writer lease was already lost for run {handle.public_run_id}"
            )
        if handle.snapshot_failed and not manual:
            raise HostedRunError("automatic snapshots are disabled after snapshot failure")
        metadata, is_terminal = await publish_boundary_snapshot(
            self.catalog,
            self.artifact_store,
            handle,
            reason,
            manual=manual,
            storage_policy=self.storage_policy,
            check_storage=self._check_storage,
            snapshot_keep_last=self.snapshot_keep_last,
            prune_snapshots=prune_local_snapshots,
            on_lease_lost=self._mark_lease_lost,
        )
        if is_terminal and handle.begin_retiring():
            self._retire_handle(handle)
        return metadata

    def _retire_handle(self, handle: RunHandle) -> None:
        schedule_handle_retirement(handle, close_run=self.close_run)

    async def _record_snapshot_failure(self, handle: RunHandle) -> None:
        await record_snapshot_failure(
            self.catalog, handle, on_lease_lost=self._mark_lease_lost
        )

    async def drain_snapshots(self, handle: RunHandle | None = None) -> None:
        handles = (handle,) if handle is not None else self.loaded_runs
        await drain_handle_snapshots(handles)

    def observe_control(self, handle: RunHandle, inner_path: str, method: str) -> None:
        """Attach boundary persistence after a delegated control request."""
        observe_control_request(
            handle,
            inner_path,
            method,
            snapshot_boundary=self.snapshot_boundary,
            schedule_snapshot=self._schedule_snapshot_threadsafe,
        )

    def _start_lease_heartbeat(self, handle: RunHandle) -> None:
        start_lease_heartbeat(
            self.catalog,
            handle,
            instance_id=self.instance_id,
            lease_ttl_seconds=self.lease_ttl_seconds,
            on_lease_lost=self._mark_lease_lost,
        )

    def _mark_lease_lost(self, handle: RunHandle) -> None:
        if mark_handle_lease_lost(handle):
            self._worker_lease_fences += 1

    async def close_run(self, handle: RunHandle) -> None:
        async with handle.close_lock:
            if handle.closed:
                return
            # Mark retiring up front so any final boundary snapshot never schedules
            # a second retirement task back into close_run.
            handle.begin_retiring()
            loop = asyncio.get_running_loop()
            deadline = loop.time() + self.shutdown_grace_seconds

            def remaining() -> float:
                return max(0.001, deadline - loop.time())

            try:
                await stop_handle_runtime(handle, remaining)
                if not handle.lease_lost:
                    await asyncio.wait_for(self.drain_snapshots(handle), timeout=remaining())
                    terminal = str(_record_value(handle.catalog_record, "status", "")) == "stopped"
                    if not handle.closed and not terminal:
                        await asyncio.wait_for(
                            self.snapshot_boundary(
                                handle,
                                "stop" if handle.current_world_status == "finished" else "pause",
                                manual=False,
                            ),
                            timeout=remaining(),
                        )
            finally:
                handle.mark_closed()
                try:
                    await finalize_handle_resources(self.catalog, handle)
                finally:
                    async with self._handles_lock:
                        if self._handles.get(handle.public_run_id) is handle:
                            self._handles.pop(handle.public_run_id, None)

    async def export_season_archive(
        self,
        handle: RunHandle,
        output_dir: str | Path,
        *,
        season_title: str = "AgentsCity Season",
    ) -> dict[str, Any]:
        """Export a verifiable, read-only season-end `.world` archive (SQLite + Parquet + Dossier)."""
        return await export_season_archive_bundle(
            handle, output_dir, season_title=season_title
        )

    async def shutdown(self) -> None:
        if self._closing:
            return
        self._closing = True
        results = await asyncio.gather(
            *(self.close_run(handle) for handle in self.loaded_runs),
            return_exceptions=True,
        )
        failures = [result for result in results if isinstance(result, BaseException)]
        if failures:
            raise failures[0]


# Short alias for hosted factories and operators.
HostedSupervisor = HostedRunSupervisor

__all__ = [
    "CatalogProtocol",
    "HandleLifecycleState",
    "HostedRunError",
    "HostedRunSupervisor",
    "HostedSupervisor",
    "InvalidProfile",
    "InvalidRunIdentifier",
    "RunCapacityExceeded",
    "RunHandle",
    "WriterLeaseLost",
    "WriterLeaseUnavailable",
    "_PROFILE_SLUG_RE",
    "_RETIRE_TASKS",
    "_RUN_KEY_RE",
    "_SNAPSHOT_SEQUENCE_RE",
    "_TERMINAL_RUN_STATUSES",
    "_owner_user_id",
    "_profile_slug",
    "_public_run_id",
    "_record_value",
    "_run_key",
    "_tenant_id",
    "prune_local_snapshots",
    "snapshot_sequence_from_record",
]
