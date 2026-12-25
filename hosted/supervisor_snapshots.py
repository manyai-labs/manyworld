"""Snapshot persistence, retention, failure recording, and season archive export."""
from __future__ import annotations

import asyncio
from contextlib import closing
import hashlib
import inspect
import json
import logging
import os
from pathlib import Path
import shutil
import sqlite3
import tempfile
from typing import Any, Callable, Iterable

from engine.schema import SCHEMA_VERSION
from engine.storage_policy import StoragePolicy, database_bytes
from hosted.artifacts import ArtifactMetadata, ArtifactStore, publish_sqlite_snapshot
from hosted.supervisor_models import (
    CatalogProtocol,
    HostedRunError,
    RunHandle,
    WriterLeaseLost,
    _TERMINAL_RUN_STATUSES,
    _record_value,
)
from observability import get_logger, log_event as operational_log


logger = get_logger("hosted.supervisor")


def track_snapshot_task(handle: RunHandle, task: asyncio.Task[Any]) -> None:
    handle.snapshot_tasks.add(task)

    def completed(done: asyncio.Task[Any]) -> None:
        handle.snapshot_tasks.discard(done)
        if done.cancelled():
            return
        error = done.exception()
        if error is not None:
            handle.snapshot_errors.append(error)

    task.add_done_callback(completed)


async def record_storage_pause(
    catalog: CatalogProtocol,
    handle: RunHandle,
    *,
    on_lease_lost: Callable[[RunHandle], None],
) -> None:
    async with handle.snapshot_lock:
        record = await asyncio.to_thread(
            catalog.update_run_status,
            handle.tenant_id,
            handle.public_run_id,
            "paused",
            lease_token=handle.lease_token,
        )
        if record is None:
            on_lease_lost(handle)
            raise WriterLeaseLost("writer lease lost while recording storage pause")
        handle.catalog_record = record


async def record_snapshot_failure(
    catalog: CatalogProtocol,
    handle: RunHandle,
    *,
    on_lease_lost: Callable[[RunHandle], None],
) -> None:
    if handle.snapshot_failed or handle.closed:
        return
    handle.snapshot_failed = True
    if handle.world is not None:
        handle.world.request_pause()
    elif handle.worker is not None and handle.worker.alive:
        try:
            await handle.worker.control("pause", {}, timeout=5.0)
        except Exception as exc:
            operational_log(
                logger,
                logging.WARNING,
                "hosted.supervisor.snapshot_failure_worker_pause_failed",
                run_id=handle.public_run_id,
                error_type=type(exc).__name__,
            )
            handle.worker.kill_now()
    current = asyncio.current_task()
    for task in tuple(handle.snapshot_tasks):
        if task is not current and not task.done():
            task.cancel()
    try:
        record = await asyncio.to_thread(
            catalog.update_run_status,
            handle.tenant_id,
            handle.public_run_id,
            "snapshot_failed",
            lease_token=handle.lease_token,
        )
    except Exception as exc:
        operational_log(
            logger,
            logging.ERROR,
            "hosted.supervisor.snapshot_failure_status_update_failed",
            run_id=handle.public_run_id,
            error_type=type(exc).__name__,
        )
        on_lease_lost(handle)
        return
    if record is None:
        on_lease_lost(handle)
        return
    handle.catalog_record = record


async def publish_boundary_snapshot(
    catalog: CatalogProtocol,
    artifact_store: ArtifactStore,
    handle: RunHandle,
    reason: str,
    *,
    manual: bool = False,
    storage_policy: StoragePolicy | None,
    check_storage: Callable[..., None],
    snapshot_keep_last: int,
    prune_snapshots: Callable[..., Any],
    on_lease_lost: Callable[[RunHandle], None],
) -> tuple[ArtifactMetadata, bool]:
    """Publish one immutable consistent snapshot and return ``(metadata, terminal)``.

    Returning ``terminal`` instead of invoking handle retirement directly keeps
    snapshot persistence strictly acyclic with ``close_run``.
    """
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
    async with handle.snapshot_lock:
        try:
            if storage_policy is not None:
                await asyncio.to_thread(
                    check_storage,
                    handle.tenant_id,
                    additional_bytes=2 * database_bytes(handle.database_path),
                )
            handle.snapshot_sequence += 1
            tick = handle.current_tick
            snapshot_id = f"t{tick:012d}-s{handle.snapshot_sequence:08d}-{reason}"
            metadata = await asyncio.to_thread(
                publish_sqlite_snapshot,
                handle.database_path,
                artifact_store,
                tenant_id=handle.tenant_id,
                run_id=handle.public_run_id,
                snapshot_id=snapshot_id,
                staging_directory=handle.work_dir / "snapshot-staging",
                expected_schema_version=SCHEMA_VERSION,
            )
        except asyncio.CancelledError:
            raise
        except Exception:
            await record_snapshot_failure(catalog, handle, on_lease_lost=on_lease_lost)
            raise
        try:
            pointer_kwargs: dict[str, Any] = {
                "lease_token": handle.lease_token,
                "object_key": metadata.key,
                "sha256": metadata.sha256,
                "size_bytes": metadata.size_bytes,
            }
            params = inspect.signature(catalog.update_snapshot_pointer).parameters
            if "schema_version" in params or any(
                p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values()
            ):
                pointer_kwargs["schema_version"] = SCHEMA_VERSION
            updated = await asyncio.to_thread(
                catalog.update_snapshot_pointer,
                handle.tenant_id,
                handle.public_run_id,
                **pointer_kwargs,
            )
        except asyncio.CancelledError:
            raise
        except Exception:
            await record_snapshot_failure(catalog, handle, on_lease_lost=on_lease_lost)
            raise
        if not updated:
            on_lease_lost(handle)
            raise WriterLeaseLost(
                f"writer lease lost while publishing run {handle.public_run_id}"
            )
        if snapshot_keep_last:
            try:
                await asyncio.to_thread(
                    prune_snapshots,
                    artifact_store,
                    metadata.key,
                    keep_last=snapshot_keep_last,
                )
            except Exception as exc:
                operational_log(
                    logger,
                    logging.WARNING,
                    "hosted.storage.retention_failed",
                    run_id=handle.public_run_id,
                    error_type=type(exc).__name__,
                )
        world_status = handle.current_world_status
        current_status = str(_record_value(handle.catalog_record, "status", ""))
        if reason == "stop" or world_status == "finished":
            status = "stopped"
        elif world_status in {"paused", "halted"} or (reason == "pause" and not manual):
            status = "paused"
        else:
            status = "running"
        if (
            current_status in _TERMINAL_RUN_STATUSES
            and world_status not in {"running", "finished"}
        ):
            status = current_status
        try:
            record = await asyncio.to_thread(
                catalog.update_run_status,
                handle.tenant_id,
                handle.public_run_id,
                status,
                lease_token=handle.lease_token,
            )
        except asyncio.CancelledError:
            raise
        except Exception:
            await record_snapshot_failure(catalog, handle, on_lease_lost=on_lease_lost)
            raise
        if record is None:
            on_lease_lost(handle)
            raise WriterLeaseLost(
                f"writer lease lost while recording run {handle.public_run_id} status"
            )
        handle.catalog_record = record
        handle.snapshot_failed = False
        handle.snapshot_errors.clear()
    return metadata, status in _TERMINAL_RUN_STATUSES


async def drain_handle_snapshots(handles: Iterable[RunHandle]) -> None:
    handle_tuple = tuple(handles)
    await asyncio.sleep(0)
    while True:
        tasks = tuple(
            task
            for item in handle_tuple
            for task in tuple(item.snapshot_tasks)
            if not task.done()
        )
        if not tasks:
            if any(item.snapshot_errors for item in handle_tuple):
                for item in handle_tuple:
                    if item.snapshot_errors:
                        raise item.snapshot_errors.pop(0)
            return
        await asyncio.gather(*tasks, return_exceptions=True)


async def export_season_archive_bundle(
    handle: RunHandle,
    output_dir: str | Path,
    *,
    season_title: str = "AgentsCity Season",
) -> dict[str, Any]:
    """Export a verifiable, read-only season-end `.world` archive (SQLite + Parquet + Dossier)."""
    from research.export_bundle import export_bundle
    from research.hashing import canonical_hashes
    from world.narrative_director import build_season_broadcast, render_dossier_html

    target = Path(output_dir).resolve()
    source_db = handle.database_path.resolve()
    if not source_db.is_file():
        raise HostedRunError("season database file does not exist")
    if target == source_db or source_db.is_relative_to(target):
        raise HostedRunError(
            "season archive output directory may not equal or contain source database"
        )
    if target.exists():
        raise HostedRunError(f"season archive destination already exists: {target}")

    def _export_sync() -> dict[str, Any]:
        target.parent.mkdir(parents=True, exist_ok=True)
        stage = Path(
            tempfile.mkdtemp(prefix=".manyworld-season-archive-", dir=str(target.parent))
        )
        try:
            archived_db = stage / "source.db"
            with (
                closing(sqlite3.connect(f"{source_db.as_uri()}?mode=ro", uri=True)) as src,
                closing(sqlite3.connect(str(archived_db))) as dst,
            ):
                src.backup(dst)
                dst.execute("PRAGMA journal_mode=DELETE")
                dst.commit()

            with closing(sqlite3.connect(f"{archived_db.as_uri()}?mode=ro", uri=True)) as conn:
                conn.row_factory = sqlite3.Row
                meta_row = conn.execute(
                    "SELECT tick, active_tick FROM run_meta WHERE id=1"
                ).fetchone()
                if meta_row is None:
                    raise HostedRunError("season database is missing run_meta row")
                if meta_row["active_tick"] is not None:
                    raise HostedRunError(
                        f"cannot export season archive during in-progress tick {meta_row['active_tick']}"
                    )
                hashes = canonical_hashes(conn)
                broadcast = build_season_broadcast(
                    conn, season_title=season_title, include_citizen_standings=False
                )
                research_tmp = stage / "_research_tmp"
                research_tmp.mkdir()
                published_research = export_bundle(conn, research_tmp)
                research_manifest = json.loads(
                    (published_research / "manifest.json").read_text(encoding="utf-8")
                )

            shutil.move(str(published_research), str(stage / "research-bundle"))
            shutil.rmtree(research_tmp, ignore_errors=True)

            dossier = broadcast["dossier"]
            (stage / "broadcast.json").write_text(
                json.dumps(broadcast, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
                + "\n",
                encoding="utf-8",
            )
            (stage / "daily-dossier.html").write_text(
                render_dossier_html(dossier), encoding="utf-8"
            )
            db_hasher = hashlib.sha256()
            with archived_db.open("rb") as db_fp:
                for chunk in iter(lambda: db_fp.read(1024 * 1024), b""):
                    db_hasher.update(chunk)
            db_sha = db_hasher.hexdigest()
            manifest_core = {
                "format": "manyworld-season-archive-v1",
                "season_title": season_title,
                "public_run_id": handle.public_run_id,
                "world_run_id": handle.world_run_id,
                "tick": int(broadcast["season"]["tick"]),
                "authoritative_sha256": str(hashes["authoritative_sha256"]),
                "research_bundle_sha256": str(research_manifest["bundle_sha256"]),
                "dossier_sha256": str(dossier["dossier_sha256"]),
                "source_db_sha256": db_sha,
                "ledger_reconciled": bool(broadcast["season"]["ledger_reconciled"]),
            }
            archive_sha = hashlib.sha256(
                json.dumps(manifest_core, sort_keys=True, separators=(",", ":")).encode("utf-8")
            ).hexdigest()
            manifest = {**manifest_core, "archive_sha256": archive_sha}
            (stage / "season-manifest.json").write_text(
                json.dumps(manifest, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
                + "\n",
                encoding="utf-8",
            )
            os.replace(stage, target)
            return manifest
        finally:
            if stage.exists():
                shutil.rmtree(stage, ignore_errors=True)

    async with handle.snapshot_lock:
        return await asyncio.to_thread(_export_sync)
