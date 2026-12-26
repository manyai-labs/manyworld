"""Background lease heartbeats, worker exit watchers, control observers, and retirement tasks."""
from __future__ import annotations

import asyncio
import logging
from typing import Any, Awaitable, Callable

from hosted.supervisor_models import CatalogProtocol, RunHandle
from hosted.supervisor_snapshots import track_snapshot_task
from observability import get_logger, log_event as operational_log


logger = get_logger("hosted.supervisor")
_RETIRE_TASKS: set[asyncio.Task[Any]] = set()


async def cancel_task_cross_loop(task: asyncio.Task[Any] | None) -> None:
    """Cancel an asyncio task whether it belongs to the current loop or an older one."""
    if task is None:
        return
    task_loop = task.get_loop()
    if task_loop is asyncio.get_running_loop():
        if not task.done():
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
    elif not task.done() and task_loop.is_running():
        task_loop.call_soon_threadsafe(task.cancel)


def cancel_task_if_wrong_loop(
    task: asyncio.Task[Any] | None, current_loop: asyncio.AbstractEventLoop
) -> asyncio.Task[Any] | None:
    """Cancel a task bound to a different loop and return ``None`` if cleared."""
    if task is None:
        return None
    if task.get_loop() is current_loop:
        return task
    prior_loop = task.get_loop()
    if not task.done() and prior_loop.is_running():
        prior_loop.call_soon_threadsafe(task.cancel)
    return None


async def cancel_handle_background_tasks(handle: RunHandle) -> None:
    """Cancel snapshot, exit, and lease tasks owned by a handle across event loops."""
    current = asyncio.current_task()
    pending_snapshots = tuple(
        task for task in handle.snapshot_tasks if task is not current and not task.done()
    )
    for task in pending_snapshots:
        await cancel_task_cross_loop(task)
    await cancel_task_cross_loop(handle.exit_task)
    handle.exit_task = None
    await cancel_task_cross_loop(handle.lease_task)
    handle.lease_task = None


async def release_lease_logged(
    catalog: CatalogProtocol,
    tenant: str,
    public_id: str,
    lease_token: Any,
    *,
    event: str,
    level: int = logging.WARNING,
) -> None:
    try:
        await asyncio.to_thread(
            catalog.release_writer_lease, tenant, public_id, token=lease_token
        )
    except Exception as exc:
        operational_log(
            logger,
            level,
            event,
            run_id=public_id,
            error_type=type(exc).__name__,
        )


async def stop_handle_runtime(handle: RunHandle, remaining: Callable[[], float]) -> None:
    """Gracefully stop a handle's worker process or in-process controller task."""
    if handle.worker is not None:
        await cancel_task_cross_loop(handle.exit_task)
        handle.exit_task = None
        await handle.worker.shutdown(timeout_seconds=remaining())
        return
    controller_task = handle.controller.task
    if controller_task is not None and not controller_task.done():
        handle.world.request_pause()
        try:
            await asyncio.wait_for(asyncio.shield(controller_task), timeout=remaining())
        except asyncio.TimeoutError:
            controller_task.cancel()
            await asyncio.gather(controller_task, return_exceptions=True)


def start_worker_exit_watcher(
    handle: RunHandle,
    *,
    on_crash: Callable[[RunHandle], Awaitable[None]],
) -> None:
    worker = handle.worker
    if worker is None or handle.closed:
        return
    loop = asyncio.get_running_loop()
    handle.exit_task = cancel_task_if_wrong_loop(handle.exit_task, loop)
    if handle.exit_task is not None and not handle.exit_task.done():
        return
    handle.exit_task = None

    async def watch_exit() -> None:
        rc = await worker.wait_exit()
        if handle.closed:
            return
        operational_log(
            logger,
            logging.ERROR,
            "hosted.worker.exited_unexpectedly",
            run_id=handle.public_run_id,
            pid=worker.pid,
            returncode=rc,
        )
        await on_crash(handle)

    handle.exit_task = asyncio.create_task(watch_exit())


async def cleanup_crashed_worker_handle(
    catalog: CatalogProtocol,
    handle: RunHandle,
    *,
    handles: dict[str, RunHandle],
    handles_lock: asyncio.Lock,
) -> None:
    """Terminate a crashed worker process, cancel its lease task, release lease, and evict."""
    try:
        if handle.worker is not None:
            try:
                await handle.worker.force_terminate()
            except Exception as exc:
                operational_log(
                    logger,
                    logging.ERROR,
                    "hosted.supervisor.crash_worker_terminate_failed",
                    run_id=handle.public_run_id,
                    error_type=type(exc).__name__,
                )
        await cancel_task_cross_loop(handle.lease_task)
        handle.lease_task = None
        await release_lease_logged(
            catalog,
            handle.tenant_id,
            handle.public_run_id,
            handle.lease_token,
            event="hosted.supervisor.crash_lease_release_failed",
            level=logging.ERROR,
        )
    finally:
        async with handles_lock:
            if handles.get(handle.public_run_id) is handle:
                handles.pop(handle.public_run_id, None)


def schedule_snapshot_threadsafe(
    handle: RunHandle,
    reason: str,
    *,
    record_storage_pause: Callable[[RunHandle], Awaitable[None]],
    snapshot_boundary: Callable[[RunHandle, str], Awaitable[Any]],
) -> None:
    loop = handle.event_loop or handle.controller.loop
    if loop is None or not loop.is_running() or handle.closed or handle.snapshot_failed:
        return

    def schedule() -> None:
        if handle.closed or handle.snapshot_failed:
            return
        operation = (
            record_storage_pause(handle)
            if reason == "storage"
            else snapshot_boundary(handle, reason)
        )
        task = loop.create_task(operation)
        track_snapshot_task(handle, task)

    loop.call_soon_threadsafe(schedule)


def schedule_handle_retirement(
    handle: RunHandle,
    *,
    close_run: Callable[[RunHandle], Awaitable[None]],
) -> None:
    if handle.closed:
        return
    task = asyncio.create_task(close_run(handle))
    _RETIRE_TASKS.add(task)

    def _on_retire_done(done_task: asyncio.Task[Any]) -> None:
        _RETIRE_TASKS.discard(done_task)
        if done_task.cancelled():
            return
        exc = done_task.exception()
        if exc is not None:
            operational_log(
                logger,
                logging.ERROR,
                "hosted.supervisor.retire_handle_failed",
                run_id=handle.public_run_id,
                error_type=type(exc).__name__,
            )

    task.add_done_callback(_on_retire_done)


def observe_control_request(
    handle: RunHandle,
    inner_path: str,
    method: str,
    *,
    snapshot_boundary: Callable[[RunHandle, str], Awaitable[Any]],
    schedule_snapshot: Callable[[RunHandle, str], None],
) -> None:
    """Attach boundary persistence after a delegated control request."""
    if method.upper() != "POST":
        return
    if inner_path not in {"/api/run/start", "/api/run/pause", "/api/run/stop"}:
        return
    if handle.worker is not None:
        return
    task = handle.controller.task
    if task is not None and not task.done():
        if handle.observed_controller_task is task:
            return
        handle.observed_controller_task = task

        async def after_world() -> None:
            try:
                await asyncio.shield(task)
            finally:
                current = asyncio.current_task()
                pending = tuple(
                    snapshot
                    for snapshot in handle.snapshot_tasks
                    if snapshot is not current and not snapshot.done()
                )
                if pending:
                    await asyncio.gather(*pending, return_exceptions=True)
                reason = "stop" if handle.world.status == "finished" else "pause"
                await snapshot_boundary(handle, reason)

        watcher = asyncio.create_task(after_world())
        track_snapshot_task(handle, watcher)
        return
    reason = "stop" if inner_path == "/api/run/stop" else "pause"
    if inner_path != "/api/run/start":
        schedule_snapshot(handle, reason)


def start_lease_heartbeat(
    catalog: CatalogProtocol,
    handle: RunHandle,
    *,
    instance_id: str,
    lease_ttl_seconds: int,
    on_lease_lost: Callable[[RunHandle], None],
) -> None:
    if handle.lease_task is not None or handle.closed or handle.lease_lost:
        return

    async def heartbeat() -> None:
        interval = max(1.0, lease_ttl_seconds / 3)
        loop = asyncio.get_running_loop()
        last_renewed = loop.time()
        while not handle.closed:
            await asyncio.sleep(interval)
            try:
                renewed = await asyncio.to_thread(
                    catalog.renew_writer_lease,
                    handle.tenant_id,
                    handle.public_run_id,
                    owner=instance_id,
                    token=handle.lease_token,
                    ttl_seconds=lease_ttl_seconds,
                )
            except asyncio.CancelledError:
                raise
            except Exception:
                if loop.time() - last_renewed < lease_ttl_seconds - interval:
                    continue
                on_lease_lost(handle)
                return
            if not renewed:
                on_lease_lost(handle)
                return
            last_renewed = loop.time()

    handle.lease_task = asyncio.create_task(heartbeat())


def mark_handle_lease_lost(handle: RunHandle) -> bool:
    """Fence handle on lease loss and return True if a worker lease fence occurred."""
    was_lost = handle.lease_lost
    handle.lease_lost = True
    if handle.world is not None:
        handle.world.request_pause()
    fenced_worker = False
    if handle.worker is not None:
        fenced_worker = not was_lost
        handle.worker.kill_now()
    return fenced_worker
