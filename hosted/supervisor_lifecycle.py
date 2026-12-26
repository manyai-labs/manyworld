"""Profile loading, directory/storage guards, runtime bootstrapping, and teardown helpers."""
from __future__ import annotations

import asyncio
import copy
import logging
from pathlib import Path
import shutil
from typing import Any, Callable, Mapping
from uuid import UUID

from engine.schema import SCHEMA_VERSION
from engine.semantics import semantics_version
from engine.storage_policy import StorageBudgetExceeded, StoragePolicy, directory_bytes
from hosted.artifacts import (
    ArtifactStore,
    FilesystemArtifactStore,
    restore_sqlite_snapshot,
    validate_snapshot_artifact_key,
)
from hosted.supervisor_models import (
    CatalogProtocol,
    HostedRunError,
    InvalidProfile,
    InvalidRunIdentifier,
    RunHandle,
    WriterLeaseLost,
    WriterLeaseUnavailable,
    _TERMINAL_RUN_STATUSES,
    _profile_slug,
    _record_value,
    snapshot_sequence_from_record,
)
from hosted.supervisor_watchers import (
    cancel_handle_background_tasks,
    release_lease_logged,
)
from hosted.worker_client import WorkerControllerProxy, WorkerProcessClient
from observability import get_logger, log_event as operational_log
from run_config import load_config
from server.app import create_app
from server.living_civ_api import install_hosted_living_civ_routes


logger = get_logger("hosted.supervisor")


def validate_supervisor_options(
    *,
    artifact_store: ArtifactStore,
    work_root: str | Path,
    checkpoint_root: str | Path | None,
    instance_id: str | None,
    max_loaded_runs: int,
    lease_ttl_seconds: int,
    snapshot_interval_ticks: int,
    shutdown_grace_seconds: int,
    snapshot_keep_last: int,
    streaming_backup: Any,
    worker_mode: str,
    default_instance_id: str,
) -> tuple[str, Path, Path | None]:
    if worker_mode not in {"inprocess", "process"}:
        raise ValueError("worker_mode must be 'inprocess' or 'process'")
    if not isinstance(max_loaded_runs, int) or isinstance(max_loaded_runs, bool):
        raise ValueError("max_loaded_runs must be an integer")
    if not (1 <= max_loaded_runs <= 1000):
        raise ValueError("max_loaded_runs must be between 1 and 1000")
    if not (5 <= int(lease_ttl_seconds) <= 3600):
        raise ValueError("lease_ttl_seconds must be between 5 and 3600")
    if not (
        (0 if streaming_backup is not None else 1)
        <= int(snapshot_interval_ticks)
        <= 1_000_000
    ):
        raise ValueError("snapshot_interval_ticks requires streaming backup to disable full copies")
    if snapshot_keep_last and (
        not isinstance(snapshot_keep_last, int)
        or isinstance(snapshot_keep_last, bool)
        or snapshot_keep_last < 2
        or not isinstance(artifact_store, FilesystemArtifactStore)
    ):
        raise ValueError("snapshot retention requires filesystem artifacts and at least two copies")
    if not (1 <= int(shutdown_grace_seconds) <= 3600):
        raise ValueError("shutdown_grace_seconds must be between 1 and 3600")
    resolved_instance_id = default_instance_id if instance_id is None else str(instance_id)
    if not resolved_instance_id.strip() or len(resolved_instance_id) > 200:
        raise ValueError("instance_id must be 1 to 200 characters")
    resolved_work_root = Path(work_root).resolve()
    resolved_work_root.mkdir(parents=True, exist_ok=True)
    resolved_checkpoint_root = (
        Path(checkpoint_root).resolve() if checkpoint_root is not None else None
    )
    if resolved_checkpoint_root is not None:
        if resolved_checkpoint_root.is_relative_to(
            resolved_work_root
        ) or resolved_work_root.is_relative_to(resolved_checkpoint_root):
            raise ValueError("checkpoint root must be separate from live runs")
        resolved_checkpoint_root.mkdir(parents=True, exist_ok=True)
    return resolved_instance_id.strip(), resolved_work_root, resolved_checkpoint_root


def validate_and_normalize_profiles(
    profiles: Mapping[str, str | Path | Mapping[str, Any]],
) -> dict[str, str | Path | Mapping[str, Any]]:
    if not profiles:
        raise ValueError("at least one hosted profile must be allowlisted")
    normalized_profiles: dict[str, str | Path | Mapping[str, Any]] = {}
    for slug, source in profiles.items():
        normalized = _profile_slug(slug)
        if normalized in normalized_profiles:
            raise ValueError(f"duplicate hosted profile slug: {normalized}")
        if isinstance(source, Mapping):
            normalized_profiles[normalized] = copy.deepcopy(dict(source))
        else:
            path = Path(source).resolve()
            if not path.is_file():
                raise ValueError(f"hosted profile does not exist: {path}")
            normalized_profiles[normalized] = path
    return normalized_profiles


def load_profile_config(
    profiles: Mapping[str, str | Path | Mapping[str, Any]], slug: Any
) -> tuple[str, dict[str, Any]]:
    normalized = _profile_slug(slug)
    source = profiles.get(normalized)
    if source is None:
        raise InvalidProfile(f"profile is not allowlisted: {normalized}")
    if isinstance(source, Mapping):
        config = copy.deepcopy(dict(source))
    else:
        config = load_config(str(source))
    if not isinstance(config, dict):
        raise InvalidProfile(f"profile must load to a mapping: {normalized}")
    return normalized, config


def ensure_run_directories(work_root: Path, tenant_id: str, public_run_id: str) -> tuple[Path, Path]:
    work_dir = work_root / "tenants" / tenant_id / "runs" / public_run_id
    resolved = work_dir.resolve()
    try:
        resolved.relative_to(work_root)
    except ValueError as exc:
        raise InvalidRunIdentifier("hosted run directory escapes work root") from exc
    data_dir = resolved / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    return resolved, data_dir


def build_bounded_config(
    config: dict[str, Any],
    work_dir: Path,
    *,
    work_root: Path,
    checkpoint_root: Path | None,
    storage_policy: StoragePolicy | None,
    streaming_backup: Any,
) -> dict[str, Any]:
    bounded = copy.deepcopy(config)
    bounded["checkpoint_dir"] = str(work_dir / "checkpoints")
    if checkpoint_root is not None:
        bounded["checkpoint_dir"] = str(checkpoint_root / work_dir.relative_to(work_root))
    if storage_policy is not None:
        bounded["storage_policy"] = storage_policy.as_dict()
    if streaming_backup is not None:
        bounded["checkpoint_every"] = 0
    bounded["report_dir"] = str(work_dir / "reports")
    bounded["hosted"] = True
    return bounded


def check_tenant_storage(
    storage_policy: StoragePolicy | None,
    work_root: Path,
    checkpoint_root: Path | None,
    artifact_store: ArtifactStore,
    tenant: str,
    *,
    additional_bytes: int = 0,
) -> None:
    if storage_policy is None:
        return
    storage_policy.check_free(work_root, additional_bytes=additional_bytes)
    roots = [work_root / "tenants" / tenant]
    if checkpoint_root is not None:
        roots.append(checkpoint_root / "tenants" / tenant)
    if isinstance(artifact_store, FilesystemArtifactStore):
        roots.append(artifact_store.root / "tenants" / tenant)
    total = sum(directory_bytes(root) for root in roots)
    limit = storage_policy.max_tenant_bytes
    if limit and total + additional_bytes > limit:
        raise StorageBudgetExceeded("tenant", total + additional_bytes, limit)


def remove_failed_work_dir(work_root: Path, work_dir: Path) -> None:
    resolved = work_dir.resolve()
    try:
        resolved.relative_to(work_root)
    except ValueError as exc:
        raise InvalidRunIdentifier("refusing to remove work outside hosted root") from exc
    shutil.rmtree(resolved, ignore_errors=True)


def reconcile_external_connections(
    catalog: CatalogProtocol, world: Any, tenant_id: str, public_run_id: str
) -> None:
    """Fail closed on run-local identities missing from durable hosted state."""
    service = getattr(getattr(world, "runtime", None), "external", None)
    if service is None:
        return
    durable = catalog.list_external_agents_for_run(tenant_id, public_run_id)
    durable_by_local_id = {
        str(_record_value(record, "run_connection_id")): record
        for record in durable
    }
    reconciliation_owner = "hosted-reconciliation"
    local_connections = service.list_connections(
        tenant_id=tenant_id,
        owner_id=reconciliation_owner,
        admin=True,
    )
    for local in local_connections:
        local_id = str(local["id"])
        catalog_record = durable_by_local_id.get(local_id)
        catalog_status = (
            str(_record_value(catalog_record, "status", ""))
            if catalog_record is not None
            else ""
        )
        desired_status = (
            "revoked"
            if catalog_record is None or catalog_status == "revoked"
            else "suspended"
            if catalog_status == "suspended"
            else None
        )
        if desired_status is None or str(local.get("status")) == desired_status:
            continue
        service.update_connection(
            local_id,
            owner_id=reconciliation_owner,
            tenant_id=tenant_id,
            status=desired_status,
            admin=True,
        )


def restore_record_snapshot(
    artifact_store: ArtifactStore,
    streaming_backup: Any,
    check_storage: Callable[[str], None],
    record: Any,
    tenant: str,
    public_id: str,
    world_run_id: str,
    data_dir: Path,
) -> None:
    key = _record_value(record, "snapshot_object_key")
    if streaming_backup is not None:
        check_storage(tenant)
        streaming_backup.restore(
            data_dir / f"{world_run_id}.db",
            run_key=world_run_id,
            schema_version=int(_record_value(record, "schema_version", SCHEMA_VERSION)),
        )
        return
    digest = _record_value(record, "snapshot_sha256")
    if not key or not digest:
        raise HostedRunError("run has no local database or durable snapshot")
    valid_key = validate_snapshot_artifact_key(str(key))
    expected_prefix = f"tenants/{tenant}/runs/{public_id}/snapshots/"
    if not valid_key.startswith(expected_prefix):
        raise HostedRunError("catalog snapshot pointer is outside this tenant/run scope")
    snapshot_id = Path(valid_key).stem
    restore_sqlite_snapshot(
        artifact_store,
        tenant_id=tenant,
        run_id=public_id,
        snapshot_id=snapshot_id,
        destination=data_dir / f"{world_run_id}.db",
        expected_sha256=str(digest),
        expected_schema_version=int(_record_value(record, "schema_version", SCHEMA_VERSION)),
    )


def build_inprocess_handle(
    *,
    tenant: str,
    public_id: str,
    owner: str,
    slug: str,
    work_dir: Path,
    data_dir: Path,
    world_run_id: str,
    world: Any,
    lease_token: Any,
    record: Any,
    snapshot_interval_ticks: int,
    check_storage: Callable[[str], None],
    schedule_snapshot: Callable[[RunHandle, str], None],
) -> RunHandle:
    app = create_app(world, hosted_safe=True, allow_spectator_unseal_header=True)
    install_hosted_living_civ_routes(app, world)
    controller = app.state.run_controller
    handle = RunHandle(
        tenant_id=tenant,
        public_run_id=public_id,
        owner_user_id=owner,
        profile_slug=slug,
        work_dir=work_dir,
        data_dir=data_dir,
        world_run_id=world_run_id,
        world=world,
        app=app,
        controller=controller,
        lease_token=lease_token,
        catalog_record=record,
        snapshot_sequence=snapshot_sequence_from_record(record),
    )
    controller_tick = world.on_tick
    world.storage_guard = lambda: check_storage(tenant)

    def hosted_tick_boundary(tick: int, summary: dict[str, Any]) -> None:
        if controller_tick is not None:
            controller_tick(tick, summary)
        reason = "pause" if summary.get("paused") or summary.get("interrupted") else "tick"
        if summary.get("paused") == "storage":
            schedule_snapshot(handle, "storage")
            return
        if reason != "tick" or (
            snapshot_interval_ticks and int(tick) % snapshot_interval_ticks == 0
        ):
            schedule_snapshot(handle, reason)

    world.on_tick = hosted_tick_boundary
    return handle


def build_worker_handle(
    *,
    tenant: str,
    public_id: str,
    owner: str,
    slug: str,
    work_dir: Path,
    data_dir: Path,
    world_run_id: str,
    worker: WorkerProcessClient,
    lease_token: Any,
    record: Any,
) -> RunHandle:
    return RunHandle(
        tenant_id=tenant,
        public_run_id=public_id,
        owner_user_id=owner,
        profile_slug=slug,
        work_dir=work_dir,
        data_dir=data_dir,
        world_run_id=world_run_id,
        world=None,
        app=None,
        controller=WorkerControllerProxy(worker),
        lease_token=lease_token,
        catalog_record=record,
        worker=worker,
        snapshot_sequence=snapshot_sequence_from_record(record),
    )


async def provision_new_run_runtime(
    *,
    worker_mode: str,
    bounded: dict[str, Any],
    data_dir: Path,
    snapshot_interval_ticks: int,
    streaming_backup_enabled: bool,
    tenant_id: str,
    public_run_id: str,
    worker_startup_timeout_seconds: float,
    open_run_fn: Callable[..., Any],
) -> tuple[Any, WorkerProcessClient | None, str, int]:
    """Create a paused run runtime in either worker-process or in-process mode."""
    if worker_mode == "process":
        worker = await WorkerProcessClient.spawn(
            mode="create",
            config=bounded,
            data_dir=data_dir,
            snapshot_interval_ticks=snapshot_interval_ticks,
            streaming_backup_enabled=streaming_backup_enabled,
            tenant_id=tenant_id,
            public_run_id=public_run_id,
            timeout_seconds=worker_startup_timeout_seconds,
        )
        return None, worker, worker.world_run_id, worker.schema_version

    _, world, world_run_id = await asyncio.to_thread(
        open_run_fn, bounded, None, None, data_dir=data_dir
    )
    world.status = "paused"
    world.store.set_meta(status="paused")
    world.store.commit()
    meta = world.store.get_meta()
    return world, None, world_run_id, int(meta["schema_version"])


async def open_existing_run_runtime(
    *,
    catalog: CatalogProtocol,
    record: Any,
    tenant: str,
    public_id: str,
    world_run_id: str,
    lease_token: Any,
    data_dir: Path,
    operational: dict[str, Any],
    worker_mode: str,
    snapshot_interval_ticks: int,
    streaming_backup: Any,
    worker_startup_timeout_seconds: float,
    open_run_fn: Callable[..., Any],
    reconcile_fn: Callable[[Any, str, str], None],
) -> tuple[Any, WorkerProcessClient | None, Any]:
    """Open an existing run runtime, sync schema version, reconcile external agents, and pause."""
    world = None
    worker: WorkerProcessClient | None = None
    try:
        if worker_mode == "process":
            durable_agents = await asyncio.to_thread(
                catalog.list_external_agents_for_run, tenant, public_id
            )
            reconcile_payload = [
                {
                    "run_connection_id": str(_record_value(item, "run_connection_id")),
                    "status": str(_record_value(item, "status", "")),
                }
                for item in durable_agents
            ]
            worker = await WorkerProcessClient.spawn(
                mode="open",
                config=operational,
                data_dir=data_dir,
                run_key=world_run_id,
                snapshot_interval_ticks=snapshot_interval_ticks,
                streaming_backup_enabled=streaming_backup is not None,
                tenant_id=tenant,
                public_run_id=public_id,
                reconcile_external=reconcile_payload,
                timeout_seconds=worker_startup_timeout_seconds,
            )
            opened_run_id = worker.world_run_id
        else:
            _, world, opened_run_id = await asyncio.to_thread(
                open_run_fn, operational, world_run_id, None, data_dir=data_dir
            )
            world.config["checkpoint_dir"] = operational["checkpoint_dir"]
            world.config["report_dir"] = operational["report_dir"]
            if streaming_backup is not None:
                world.checkpoint_every = 0
        if opened_run_id != world_run_id:
            raise HostedRunError("resumed simulator run key changed unexpectedly")

        recorded_schema = int(_record_value(record, "schema_version", SCHEMA_VERSION))
        update_schema = getattr(catalog, "update_run_schema_version", None)
        if recorded_schema < SCHEMA_VERSION and callable(update_schema):
            schema_synced = await asyncio.to_thread(
                update_schema,
                tenant,
                public_id,
                lease_token=lease_token,
                schema_version=SCHEMA_VERSION,
            )
            if not schema_synced:
                raise WriterLeaseLost(
                    f"writer lease lost while updating schema for run {public_id}"
                )

        if world is not None:
            await asyncio.to_thread(reconcile_fn, world, tenant, public_id)
            world.status = "paused"
            world._pause_requested = False
            world._stop_requested = False
            world.store.set_meta(status="paused")
            world.store.commit()

        if str(_record_value(record, "status", "")) in _TERMINAL_RUN_STATUSES:
            updated = record
        else:
            updated = await asyncio.to_thread(
                catalog.update_run_status,
                tenant,
                public_id,
                "paused",
                lease_token=lease_token,
            )
            if updated is None:
                raise WriterLeaseLost(f"writer lease lost while opening run {public_id}")
        return world, worker, updated
    except BaseException:
        if worker is not None:
            try:
                await worker.force_terminate()
            except Exception as exc:
                operational_log(
                    logger,
                    logging.ERROR,
                    "hosted.supervisor.open_cleanup_worker_failed",
                    run_id=public_id,
                    error_type=type(exc).__name__,
                )
        if world is not None:
            try:
                world.close()
            except Exception as exc:
                operational_log(
                    logger,
                    logging.ERROR,
                    "hosted.supervisor.open_cleanup_world_failed",
                    run_id=public_id,
                    error_type=type(exc).__name__,
                )
        raise


async def register_new_run_in_catalog(
    *,
    catalog: CatalogProtocol,
    tenant: str,
    owner: str,
    public_id: str,
    world_run_id: str,
    display_name: str,
    slug: str,
    bounded: dict[str, Any],
    created_schema_version: int,
    instance_id: str,
    lease_ttl_seconds: int,
) -> tuple[Any, Any]:
    """Create catalog run row, acquire writer lease, and mark initial paused status."""
    await asyncio.to_thread(
        catalog.create_run,
        tenant,
        owner_user_id=owner,
        run_key=world_run_id,
        display_name=display_name,
        schema_version=created_schema_version,
        engine_semantics_version=semantics_version(bounded, default=2),
        catalog={
            "profile_slug": slug,
            "external_gateway_enabled": bool(
                bounded.get("external_gateway", {}).get("enabled", False)
            ),
        },
        run_id=UUID(public_id),
    )
    lease_token: Any = None
    try:
        lease_token = await asyncio.to_thread(
            catalog.acquire_writer_lease,
            tenant,
            public_id,
            owner=instance_id,
            ttl_seconds=lease_ttl_seconds,
        )
        if lease_token is None:
            raise WriterLeaseUnavailable(f"writer lease unavailable for run {public_id}")
        updated = await asyncio.to_thread(
            catalog.update_run_status,
            tenant,
            public_id,
            "paused",
            lease_token=lease_token,
        )
        if updated is None:
            raise WriterLeaseLost(f"writer lease lost while creating run {public_id}")
        return updated, lease_token
    except BaseException:
        if lease_token is not None:
            await release_lease_logged(
                catalog,
                tenant,
                public_id,
                lease_token,
                event="hosted.supervisor.create_cleanup_lease_release_failed",
            )
        try:
            await asyncio.to_thread(
                catalog.update_run_status, tenant, public_id, "failed", lease_token=None
            )
        except Exception as exc:
            operational_log(
                logger,
                logging.WARNING,
                "hosted.supervisor.create_cleanup_status_failed",
                run_id=public_id,
                error_type=type(exc).__name__,
            )
        raise


async def cleanup_opened_runtime(
    *,
    catalog: CatalogProtocol,
    tenant: str,
    public_id: str,
    lease_token: Any,
    worker: WorkerProcessClient | None,
    world: Any,
    lease_event: str,
) -> None:
    """Isolate worker termination, world close, and lease release during failed/duplicate opens."""
    if worker is not None:
        try:
            await worker.force_terminate()
        except Exception as exc:
            operational_log(
                logger,
                logging.ERROR,
                "hosted.supervisor.open_cleanup_worker_failed",
                run_id=public_id,
                error_type=type(exc).__name__,
            )
    if world is not None:
        try:
            world.close()
        except Exception as exc:
            operational_log(
                logger,
                logging.ERROR,
                "hosted.supervisor.open_cleanup_world_failed",
                run_id=public_id,
                error_type=type(exc).__name__,
            )
    if lease_token is not None:
        await release_lease_logged(
            catalog,
            tenant,
            public_id,
            lease_token,
            event=lease_event,
        )


async def cleanup_failed_create(
    *,
    catalog: CatalogProtocol,
    tenant: str,
    public_id: str,
    lease_token: Any,
    record: Any,
    worker: WorkerProcessClient | None,
    world: Any,
    remove_work_dir: Callable[[Path], None],
    work_dir: Path,
    handle: RunHandle | None = None,
) -> None:
    if handle is not None:
        handle.mark_closed()
        try:
            await cancel_handle_background_tasks(handle)
        except Exception as exc:
            operational_log(
                logger,
                logging.WARNING,
                "hosted.supervisor.create_cleanup_tasks_failed",
                run_id=public_id,
                error_type=type(exc).__name__,
            )
    if lease_token is not None:
        await release_lease_logged(
            catalog,
            tenant,
            public_id,
            lease_token,
            event="hosted.supervisor.create_cleanup_lease_release_failed",
        )
    if record is not None:
        try:
            await asyncio.to_thread(
                catalog.update_run_status, tenant, public_id, "failed", lease_token=None
            )
        except Exception as exc:
            operational_log(
                logger,
                logging.WARNING,
                "hosted.supervisor.create_cleanup_status_failed",
                run_id=public_id,
                error_type=type(exc).__name__,
            )
    if worker is not None:
        try:
            await worker.force_terminate()
        except Exception as exc:
            operational_log(
                logger,
                logging.ERROR,
                "hosted.supervisor.create_cleanup_worker_failed",
                run_id=public_id,
                error_type=type(exc).__name__,
            )
    if world is not None:
        try:
            world.close()
        except Exception as exc:
            operational_log(
                logger,
                logging.ERROR,
                "hosted.supervisor.create_cleanup_world_failed",
                run_id=public_id,
                error_type=type(exc).__name__,
            )
    try:
        remove_work_dir(work_dir)
    except Exception as exc:
        operational_log(
            logger,
            logging.WARNING,
            "hosted.supervisor.create_cleanup_workdir_failed",
            run_id=public_id,
            error_type=type(exc).__name__,
        )


async def cleanup_failed_open(
    *,
    catalog: CatalogProtocol,
    tenant: str,
    public_id: str,
    lease_token: Any,
    worker: WorkerProcessClient | None,
    world: Any,
    handle: RunHandle | None,
    handles: dict[str, RunHandle],
    handles_lock: asyncio.Lock,
) -> None:
    if handle is not None:
        handle.mark_closed()
        try:
            await cancel_handle_background_tasks(handle)
        except Exception as exc:
            operational_log(
                logger,
                logging.WARNING,
                "hosted.supervisor.open_cleanup_tasks_failed",
                run_id=public_id,
                error_type=type(exc).__name__,
            )
        async with handles_lock:
            if handles.get(public_id) is handle:
                handles.pop(public_id, None)
    await cleanup_opened_runtime(
        catalog=catalog,
        tenant=tenant,
        public_id=public_id,
        lease_token=lease_token,
        worker=worker,
        world=world,
        lease_event="hosted.supervisor.open_cleanup_lease_release_failed",
    )


async def finalize_handle_resources(catalog: CatalogProtocol, handle: RunHandle) -> None:
    """Cancel handle background tasks, release writer lease, and terminate worker/world."""
    try:
        await cancel_handle_background_tasks(handle)
    finally:
        await release_lease_logged(
            catalog,
            handle.tenant_id,
            handle.public_run_id,
            handle.lease_token,
            event="hosted.supervisor.close_lease_release_failed",
            level=logging.ERROR,
        )
        if handle.worker is not None:
            try:
                await handle.worker.force_terminate()
            except Exception as exc:
                operational_log(
                    logger,
                    logging.ERROR,
                    "hosted.supervisor.close_worker_terminate_failed",
                    run_id=handle.public_run_id,
                    error_type=type(exc).__name__,
                )
        if handle.world is not None:
            try:
                handle.world.close()
            except Exception as exc:
                operational_log(
                    logger,
                    logging.ERROR,
                    "hosted.supervisor.close_world_failed",
                    run_id=handle.public_run_id,
                    error_type=type(exc).__name__,
                )
