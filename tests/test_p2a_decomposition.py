"""Regression tests for Slice 5 (P2A) hosted and server control-plane decomposition."""
from __future__ import annotations

import asyncio
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest

import hosted.app as hosted_app
import hosted.catalog as hosted_catalog
import hosted.supervisor as hosted_supervisor
from hosted.supervisor_models import HandleLifecycleState, HostedRunError, RunHandle
from run_config import load_config
import server.app as server_app
import server.controller as server_controller
import server.external_api as external_api
import server.living_civ_api as living_civ_api
import server.v2_api as v2_api
from world.bootstrap import open_run


REPO_ROOT = Path(__file__).resolve().parents[1]

DECOMPOSED_MODULES = (
    "hosted/app.py",
    "hosted/schemas.py",
    "hosted/metrics.py",
    "hosted/web_helpers.py",
    "hosted/routes_auth.py",
    "hosted/routes_external.py",
    "hosted/routes_runs.py",
    "hosted/routes_oauth.py",
    "hosted/supervisor.py",
    "hosted/supervisor_models.py",
    "hosted/supervisor_lifecycle.py",
    "hosted/supervisor_snapshots.py",
    "hosted/supervisor_watchers.py",
    "hosted/catalog.py",
    "hosted/catalog_models.py",
    "hosted/catalog_identity.py",
    "hosted/catalog_invitations.py",
    "hosted/catalog_runs.py",
    "hosted/catalog_external.py",
    "hosted/catalog_security.py",
    "server/app.py",
    "server/app_helpers.py",
    "server/app_routes_read.py",
    "server/app_routes_control.py",
    "server/external_api.py",
    "server/external_schemas.py",
    "server/external_mcp.py",
    "server/living_civ_api.py",
    "server/living_civ_helpers.py",
    "server/living_civ_overview.py",
    "server/living_civ_citizen.py",
    "server/v2_api.py",
    "server/v2_schemas.py",
    "server/v2_routes_broadcast.py",
    "server/v2_routes_workspaces.py",
    "server/v2_routes_analytics.py",
    "server/controller.py",
    "server/controller_hub.py",
)


def _route_signatures(app) -> list[tuple[str, str, tuple[str, ...], bool]]:
    entries: list[tuple[str, str, tuple[str, ...], bool]] = []
    for route in app.routes:
        methods = tuple(sorted(getattr(route, "methods", set()) or set()))
        entries.append(
            (
                type(route).__name__,
                str(getattr(route, "path", "")),
                methods,
                bool(getattr(route, "include_in_schema", True)),
            )
        )
    return sorted(entries)


def test_decomposed_modules_stay_under_800_line_ceiling() -> None:
    oversized: list[str] = []
    for rel_path in DECOMPOSED_MODULES:
        path = REPO_ROOT / rel_path
        assert path.is_file(), f"missing decomposed module: {rel_path}"
        line_count = len(path.read_text(encoding="utf-8").splitlines())
        if line_count > 800:
            oversized.append(f"{rel_path}: {line_count} lines")
    assert not oversized, f"decomposed modules exceeded 800-line ceiling: {oversized}"


def test_handle_lifecycle_state_machine_prevents_reentrant_retirement(tmp_path: Path) -> None:
    handle = RunHandle(
        tenant_id=str(uuid4()),
        public_run_id=str(uuid4()),
        owner_user_id=str(uuid4()),
        profile_slug="base",
        work_dir=tmp_path,
        data_dir=tmp_path,
        world_run_id="run-1",
        world=None,
        app=None,
        controller=SimpleNamespace(loop=None, task=None),
        lease_token=uuid4(),
        catalog_record=None,
    )
    assert handle.lifecycle_state is HandleLifecycleState.ACTIVE
    assert handle.closed is False

    # First retirement transition succeeds; second is a no-op (prevents snapshot <-> close_run cycle).
    assert handle.begin_retiring() is True
    assert handle.lifecycle_state is HandleLifecycleState.RETIRING
    assert handle.closed is False
    assert handle.begin_retiring() is False

    # Final close transition marks handle closed and rejects further retirement attempts.
    handle.mark_closed()
    assert handle.lifecycle_state is HandleLifecycleState.CLOSED
    assert handle.closed is True
    assert handle.begin_retiring() is False

    # Legacy `handle.closed = False / True` setter remains backwards-compatible.
    handle.closed = False
    assert handle.lifecycle_state is HandleLifecycleState.ACTIVE
    handle.closed = True
    assert handle.lifecycle_state is HandleLifecycleState.CLOSED


def test_close_run_does_not_reenter_retire_handle_on_terminal_snapshot(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    retire_calls: list[str] = []
    snapshot_calls: list[str] = []

    class StubCatalog:
        def release_writer_lease(self, *_args, **_kwargs) -> None:
            return None

    class StubWorld:
        status = "finished"

        def close(self) -> None:
            return None

    supervisor = hosted_supervisor.HostedRunSupervisor.__new__(
        hosted_supervisor.HostedRunSupervisor
    )
    supervisor.catalog = StubCatalog()
    supervisor.artifact_store = SimpleNamespace()
    supervisor.storage_policy = None
    supervisor.snapshot_keep_last = 0
    supervisor.shutdown_grace_seconds = 5
    supervisor._handles = {}
    supervisor._handles_lock = asyncio.Lock()
    supervisor._pending_run_ids = set()

    async def fake_publish(*_args, **_kwargs):
        snapshot_calls.append("published")
        return SimpleNamespace(key="k", sha256="0" * 64, size_bytes=1), True

    monkeypatch.setattr(hosted_supervisor, "publish_boundary_snapshot", fake_publish)
    supervisor._retire_handle = lambda h: retire_calls.append(h.public_run_id)  # type: ignore[method-assign]

    run_id = str(uuid4())
    handle = RunHandle(
        tenant_id=str(uuid4()),
        public_run_id=run_id,
        owner_user_id=str(uuid4()),
        profile_slug="base",
        work_dir=tmp_path,
        data_dir=tmp_path,
        world_run_id="r1",
        world=StubWorld(),
        app=None,
        controller=SimpleNamespace(loop=None, task=None),
        lease_token=uuid4(),
        catalog_record={"status": "running"},
    )
    supervisor._handles[run_id] = handle

    asyncio.run(supervisor.close_run(handle))
    assert snapshot_calls == ["published"]
    assert retire_calls == []
    assert handle.lifecycle_state is HandleLifecycleState.CLOSED
    assert run_id not in supervisor._handles


def test_snapshot_boundary_rejects_closed_and_failed_before_storage_access(tmp_path: Path) -> None:
    supervisor = hosted_supervisor.HostedRunSupervisor.__new__(
        hosted_supervisor.HostedRunSupervisor
    )
    handle = RunHandle(
        tenant_id=str(uuid4()),
        public_run_id=str(uuid4()),
        owner_user_id=str(uuid4()),
        profile_slug="base",
        work_dir=tmp_path,
        data_dir=tmp_path,
        world_run_id="r1",
        world=None,
        app=None,
        controller=SimpleNamespace(loop=None, task=None),
        lease_token=uuid4(),
        catalog_record=None,
        snapshot_failed=True,
    )
    with pytest.raises(HostedRunError, match="snapshot failure"):
        asyncio.run(supervisor.snapshot_boundary(handle, "pause", manual=False))

    handle.snapshot_failed = False
    handle.mark_closed()
    with pytest.raises(HostedRunError, match="closed run"):
        asyncio.run(supervisor.snapshot_boundary(handle, "pause", manual=True))


def test_decomposed_route_surface_parity_and_compat_exports(tmp_path: Path) -> None:
    # Backwards-compatible symbol & monkeypatch seams remain directly addressable.
    for attr in (
        "create_hosted_app",
        "create_app",
        "MAX_PROXY_RESPONSE_BYTES",
        "_bounded_world_response",
        "sanitize_public_payload",
        "TenantAuthService",
        "Principal",
    ):
        assert hasattr(hosted_app, attr), f"hosted.app missing {attr}"
    for attr in (
        "HostedRunSupervisor",
        "HostedSupervisor",
        "HandleLifecycleState",
        "RunHandle",
        "prune_local_snapshots",
        "_RETIRE_TASKS",
    ):
        assert hasattr(hosted_supervisor, attr), f"hosted.supervisor missing {attr}"
    for attr in (
        "create_app",
        "ACCEPTANCE_CACHE_TTL_SECONDS",
        "ACCEPTANCE_HOSTED_REFRESH_SECONDS",
        "_hosted_safe_document",
        "_same_origin",
    ):
        assert hasattr(server_app, attr), f"server.app missing {attr}"
    for attr in (
        "install_external_routes",
        "_commons_action_schema",
        "_tool_definitions",
        "_agent_instructions",
        "ActionSubmissionBody",
        "LifePlanBody",
    ):
        assert hasattr(external_api, attr), f"server.external_api missing {attr}"

    cfg = load_config("runs/base.yaml")
    _, world, _ = open_run(cfg, None, None, data_dir=tmp_path)
    try:
        local_default = _route_signatures(server_app.create_app(world, hosted_safe=False))
        local_hosted = _route_signatures(server_app.create_app(world, hosted_safe=True))
    finally:
        world.close()

    assert len(local_default) == 89
    assert len(local_hosted) == 66
    assert ("APIRoute", "/api/v2/openapi.json", ("GET",), False) in local_default
    assert ("APIRoute", "/mcp", ("POST",), True) in local_default
    assert ("APIRoute", "/mcp", ("POST",), True) in local_hosted
    assert not any(path == "/api/ask" for _, path, _, _ in local_hosted)

    dummy_auth = SimpleNamespace(
        require_session=lambda *_a, **_k: None,
        session_cookie_name="ae_session",
        session_ttl_seconds=3600,
    )
    dummy_supervisor = SimpleNamespace(profiles={}, ready=lambda: True)
    dummy_catalog = SimpleNamespace(ready=lambda: True)
    hosted_default = _route_signatures(
        hosted_app.create_hosted_app(
            auth=dummy_auth, catalog=dummy_catalog, supervisor=dummy_supervisor, spectator=None
        )
    )
    hosted_spectator = _route_signatures(
        hosted_app.create_hosted_app(
            auth=dummy_auth,
            catalog=dummy_catalog,
            supervisor=dummy_supervisor,
            spectator=SimpleNamespace(
                enabled=True,
                tenant_id="00000000-0000-4000-8000-000000000002",
                run_id="00000000-0000-4000-8000-000000000001",
            ),
        )
    )
    # +1 intentional opt-in route: POST /auth/signup (returns 404 unless public_signup enabled)
    # +2 intentional SPA shortcut redirects: GET /feed and GET /agents/{citizen_id}
    assert len(hosted_default) == 43
    assert len(hosted_spectator) == 47
    assert not any(path.startswith("/api/v2/public/") for _, path, _, _ in hosted_default)
    assert any(path == "/api/v2/public/season" for _, path, _, _ in hosted_spectator)


def test_close_run_serializes_concurrent_callers_and_cleans_up_on_shutdown_error(
    tmp_path: Path,
) -> None:
    releases: list[str] = []
    terminates: list[str] = []

    class StubCatalog:
        def release_writer_lease(self, _t, run_id, *, token) -> None:
            releases.append(f"{run_id}:{token}")

    class FailingWorker:
        async def shutdown(self, timeout_seconds: float = 5.0) -> None:
            await asyncio.sleep(0.02)
            raise RuntimeError("worker shutdown timed out")

        async def force_terminate(self) -> None:
            terminates.append("terminated")

    supervisor = hosted_supervisor.HostedRunSupervisor.__new__(
        hosted_supervisor.HostedRunSupervisor
    )
    supervisor.catalog = StubCatalog()
    supervisor.shutdown_grace_seconds = 5
    supervisor._handles = {}
    supervisor._handles_lock = asyncio.Lock()
    supervisor._pending_run_ids = set()

    run_id = str(uuid4())
    handle = RunHandle(
        tenant_id=str(uuid4()),
        public_run_id=run_id,
        owner_user_id=str(uuid4()),
        profile_slug="base",
        work_dir=tmp_path,
        data_dir=tmp_path,
        world_run_id="r1",
        world=None,
        app=None,
        controller=SimpleNamespace(loop=None, task=None),
        lease_token=uuid4(),
        catalog_record=None,
        worker=FailingWorker(),
        lease_lost=True,
    )
    supervisor._handles[run_id] = handle

    async def exercise() -> list[BaseException | None]:
        return list(
            await asyncio.gather(
                supervisor.close_run(handle),
                supervisor.close_run(handle),
                return_exceptions=True,
            )
        )

    results = asyncio.run(exercise())
    assert sum(isinstance(item, RuntimeError) for item in results) == 1
    assert sum(item is None for item in results) == 1
    assert len(releases) == 1
    assert terminates == ["terminated"]
    assert handle.lifecycle_state is HandleLifecycleState.CLOSED
    assert run_id not in supervisor._handles


def test_open_record_post_open_failure_closes_runtime_and_releases_lease(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    events: list[str] = []
    tenant_id = str(uuid4())
    run_id = str(uuid4())
    owner_id = str(uuid4())

    class StubCatalog:
        def acquire_writer_lease(self, *_args, **_kwargs):
            return uuid4()

        def renew_writer_lease(self, *_args, **_kwargs) -> bool:
            return True

        def release_writer_lease(self, *_args, **_kwargs) -> None:
            events.append("lease_released")

    class StubWorld:
        def close(self) -> None:
            events.append("world_closed")

    supervisor = hosted_supervisor.HostedRunSupervisor.__new__(
        hosted_supervisor.HostedRunSupervisor
    )
    supervisor.catalog = StubCatalog()
    supervisor.profiles = {"base": {}}
    supervisor.work_root = tmp_path
    supervisor.checkpoint_root = None
    supervisor.storage_policy = None
    supervisor.streaming_backup = None
    supervisor.worker_mode = "inprocess"
    supervisor.worker_startup_timeout_seconds = 5.0
    supervisor.instance_id = "test-sup"
    supervisor.max_loaded_runs = 4
    supervisor.lease_ttl_seconds = 30
    supervisor.snapshot_interval_ticks = 5
    supervisor._handles = {}
    supervisor._handles_lock = asyncio.Lock()
    supervisor._pending_run_ids = set()
    supervisor._crashed_run_ids = set()
    supervisor._worker_spawns = {"create": 0, "open": 0, "respawn": 0}

    # Pre-create the local SQLite placeholder so restore_record_snapshot is skipped.
    data_dir = tmp_path / "tenants" / tenant_id / "runs" / run_id / "data"
    data_dir.mkdir(parents=True)
    (data_dir / "r1.db").write_bytes(b"")

    async def fake_open_runtime(**_kwargs):
        return StubWorld(), None, {"id": run_id, "status": "paused"}

    monkeypatch.setattr(hosted_supervisor, "open_existing_run_runtime", fake_open_runtime)
    supervisor._build_handle_for_runtime = lambda **_kw: (_ for _ in ()).throw(RuntimeError("boom"))  # type: ignore[method-assign]

    record = {
        "id": run_id,
        "tenant_id": tenant_id,
        "owner_user_id": owner_id,
        "run_key": "r1",
        "status": "paused",
        "catalog": {"profile_slug": "base"},
    }
    with pytest.raises(RuntimeError, match="boom"):
        asyncio.run(supervisor._open_record(record))

    assert "world_closed" in events
    assert "lease_released" in events
    assert run_id not in supervisor._handles
    assert run_id not in supervisor._pending_run_ids


def test_p2a_part2_catalog_v2_living_civ_and_controller_seams(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Catalog re-exports and dynamic MAX_OAUTH_CLIENTS monkeypatch seam.
    for attr in (
        "HostedCatalog",
        "CatalogError",
        "CatalogConflict",
        "TENANT_CONTEXT_SQL",
        "MAX_OAUTH_CLIENTS",
        "TenantRecord",
        "UserRecord",
        "MembershipRecord",
        "SessionRecord",
        "InvitationRecord",
        "LoginThrottleReservation",
        "RunRecord",
        "ExternalAgentRecord",
        "ExternalCredentialRecord",
    ):
        assert hasattr(hosted_catalog, attr), f"hosted.catalog missing {attr}"
    monkeypatch.setattr(hosted_catalog, "MAX_OAUTH_CLIENTS", 42)
    assert hosted_catalog.HostedCatalog._max_oauth_clients() == 42
    assert hosted_catalog.HostedCatalog.get_user_by_email is hosted_catalog.HostedCatalog.find_user_by_email
    assert hosted_catalog.HostedCatalog.get_session_by_token_hash is hosted_catalog.HostedCatalog.lookup_session_by_hash
    assert hosted_catalog.HostedCatalog.get_invite_by_token_hash is hosted_catalog.HostedCatalog.lookup_invitation_by_hash
    assert hosted_catalog.HostedCatalog.redeem_invite is hosted_catalog.HostedCatalog.consume_invitation

    # Living Civilization exports.
    for attr in (
        "install_living_civ_routes",
        "install_hosted_living_civ_routes",
        "build_civilization_overview",
        "build_citizen_biography",
        "build_civilization_pulse",
        "_tier_display_label",
        "_sanitize_hosted_overview",
        "_sanitize_hosted_pulse",
        "_sanitize_hosted_citizen_biography",
    ):
        assert hasattr(living_civ_api, attr), f"server.living_civ_api missing {attr}"

    # v2_api exports and monkeypatch targets.
    for attr in (
        "install_v2_routes",
        "GodActionBody",
        "ForkBody",
        "InvestigationCreateBody",
        "InvestigationUpdateBody",
        "InvestigationItemBody",
        "HypothesisBody",
        "_page",
        "build_season_broadcast",
        "build_daily_dossier",
        "render_dossier_html",
        "build_backfill",
        "monetary_relief_as_of",
    ):
        assert hasattr(v2_api, attr), f"server.v2_api missing {attr}"

    # Controller exports.
    for attr in (
        "RunController",
        "WebSocketHub",
        "build_tick_payload",
        "_is_expected_proactor_client_disconnect",
    ):
        assert hasattr(server_controller, attr), f"server.controller missing {attr}"


