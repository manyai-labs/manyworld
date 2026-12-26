"""Regression and fault-injection tests for P0 security and reliability hardening."""

from __future__ import annotations

import asyncio
import logging
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import yaml
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from agents.external_contract import hash_external_credential
from hosted.app import (
    create_hosted_app,
    sanitize_public_payload,
)
from hosted.cli import main as hosted_cli_main
from hosted.supervisor import HostedRunError, HostedRunSupervisor, RunHandle
from hosted.worker import build_worker_app
from server.request_limits import (
    AuthRegisterLimitMiddleware,
    ExternalProtocolLimitMiddleware,
)
from tests.test_hosted_app import (
    ADMIN_ID,
    EXTERNAL_AGENT_ID,
    NOW,
    OBSERVER_ID,
    RUN_A,
    RUN_CONNECTION_ID,
    TENANT_A,
    FakeAuth,
    FakeCatalog,
    FakeSupervisor,
    csrf_headers,
    login,
)
from tests.test_hosted_ops_cli import config as make_hosted_config


ROOT = Path(__file__).resolve().parents[1]


def _make_hosted_client(*, spectator: Any = None):
    catalog = FakeCatalog()
    catalog.lookup_external_agent_by_id = (  # type: ignore[attr-defined]
        lambda connection_id: catalog.external_agents.get(connection_id)
    )
    auth = FakeAuth(catalog)
    supervisor = FakeSupervisor(catalog)
    for handle in supervisor.handles.values():
        ext = handle.external
        ext.update_calls = []  # type: ignore[attr-defined]
        ext.revoked_calls = []  # type: ignore[attr-defined]

        def _make_update(target):
            def update_connection(connection_id: str, **kwargs):
                target.update_calls.append({"connection_id": connection_id, **kwargs})
                return {"id": connection_id, "status": kwargs.get("status")}
            return update_connection

        def _make_revoke(target):
            def revoke_credentials(connection_id: str, **kwargs):
                target.revoked_calls.append({"connection_id": connection_id, **kwargs})
                return {"revoked": 1}
            return revoke_credentials

        ext.update_connection = _make_update(ext)  # type: ignore[attr-defined]
        ext.revoke_credentials = _make_revoke(ext)  # type: ignore[attr-defined]
    clock_box = {"now": NOW}
    app = create_hosted_app(
        catalog=catalog,
        auth=auth,
        supervisor=supervisor,
        clock=lambda: clock_box["now"],
        public_base_url="https://manyworld.example",
        spectator=spectator,
    )
    return app, TestClient(app, base_url="https://manyworld.example"), catalog, auth, supervisor


def test_spectator_and_world_allowlists_block_raw_banks_firms_and_numeric_causal():
    spectator = SimpleNamespace(
        enabled=True,
        tenant_id=str(TENANT_A),
        run_id=str(RUN_A),
        season_title="Season Test",
        cache_max_age_seconds=10,
        rate_limit_per_minute=120,
        global_rate_limit_per_minute=1200,
        max_external_agents_per_season=10,
    )
    _app, client, _catalog, _auth, _supervisor = _make_hosted_client(spectator=spectator)

    # Unauthenticated spectator must never reach raw /api/banks or /api/firms.
    assert client.get("/api/v2/public/season/world/banks").status_code == 404
    assert client.get("/api/v2/public/season/world/firms").status_code == 404

    # Authenticated tenant proxy blocks legacy numeric /api/v2/causal/{id}.
    login(client)
    assert client.get(f"/api/v2/tenants/{TENANT_A}/runs/{RUN_A}/world/v2/causal/42").status_code == 404


def test_sanitize_public_payload_redacts_embedded_paths_without_corrupting_urls():
    sanitized = sanitize_public_payload({
        "error": "Failed reading /home/ali/secret/world.db on disk",
        "win_error": r"Cannot open C:\Users\ali\secret.sqlite",
        "relative": "reports/out/run.html",
        "public_url": "https://manyworld.site/home/about",
        "clean_note": "Citizen chartered a new district",
    })
    assert sanitized["error"] == "[REDACTED]"
    assert sanitized["win_error"] == "[REDACTED]"
    assert sanitized["relative"] == "[REDACTED]"
    assert sanitized["public_url"] == "https://manyworld.site/home/about"
    assert sanitized["clean_note"] == "Citizen chartered a new district"


def test_pat_whitespace_padding_cannot_bypass_postgres_revocation_check():
    _app, client, catalog, _auth, supervisor = _make_hosted_client()
    revoked_token = f"ae_pat_{EXTERNAL_AGENT_ID}.revokedsecret"
    checked_hashes: list[str] = []

    def deny_pat(_tenant_id, _connection_id, *, token_hash: str) -> bool:
        checked_hashes.append(token_hash)
        return False

    catalog.has_active_external_personal_credential = deny_pat  # type: ignore[attr-defined]
    supervisor.handles.clear()  # Prove run handle is never even booted.

    resp = client.post(
        "/mcp",
        json={"jsonrpc": "2.0", "id": 1, "method": "initialize"},
        headers={"Authorization": f"Bearer   {revoked_token}  "},
    )
    assert resp.status_code == 401
    assert checked_hashes == [hash_external_credential(revoked_token)]


def test_external_proxy_semaphore_is_isolated_from_world_reads():
    app, client, catalog, _auth, _supervisor = _make_hosted_client()
    catalog.has_active_external_personal_credential = lambda *_a, **_kw: True  # type: ignore[attr-defined]

    # Exhaust external_proxy_slots completely while leaving world_proxy_slots open.
    app.state.external_proxy_slots = asyncio.Semaphore(0)

    ext_resp = client.post(
        "/mcp",
        json={"jsonrpc": "2.0", "id": 1, "method": "initialize"},
        headers={"Authorization": f"Bearer ae_pat_{EXTERNAL_AGENT_ID}.secret"},
    )
    assert ext_resp.status_code == 429
    assert ext_resp.json()["detail"]["code"] == "external_agent_capacity"
    assert ext_resp.headers.get("retry-after") == "1"

    # Authenticated dashboard world reads remain unaffected.
    login(client)
    world_resp = client.get(f"/api/v2/tenants/{TENANT_A}/runs/{RUN_A}/world/agents")
    assert world_resp.status_code == 200


def test_disabling_member_revokes_loaded_run_external_connections():
    _app, client, catalog, _auth, supervisor = _make_hosted_client()
    login(client)

    # Make OBSERVER_ID the owner of EXTERNAL_AGENT_ID on RUN_A.
    agent = catalog.external_agents[EXTERNAL_AGENT_ID]
    catalog.external_agents[EXTERNAL_AGENT_ID] = SimpleNamespace(
        **{**agent.__dict__, "owner_user_id": OBSERVER_ID}
    )

    resp = client.patch(
        f"/api/v2/tenants/{TENANT_A}/members/{OBSERVER_ID}",
        json={"role": "observer", "enabled": False},
        headers=csrf_headers(client),
    )
    assert resp.status_code == 200
    update_calls = supervisor.handles[(TENANT_A, RUN_A)].external.update_calls
    assert any(
        call["connection_id"] == str(RUN_CONNECTION_ID) and call["status"] == "revoked"
        for call in update_calls
    )


def test_rotation_precheck_failure_does_not_wipe_existing_credentials(caplog):
    _app, client, _catalog, _auth, supervisor = _make_hosted_client()
    login(client)

    # Fail BEFORE rotate_personal_credential runs (inside check_write_admission).
    def deny_write(_handle):
        raise RuntimeError("transient lease check outage")

    supervisor.check_write_admission = deny_write  # type: ignore[attr-defined]
    revoked_calls = supervisor.handles[(TENANT_A, RUN_A)].external.revoked_calls
    before_revokes = len(revoked_calls)

    with caplog.at_level(logging.ERROR, logger="agent_economy.hosted.app"):
        resp = client.post(
            f"/api/v2/tenants/{TENANT_A}/agent-connections/{EXTERNAL_AGENT_ID}/credentials",
            json={"action": "rotate"},
            headers=csrf_headers(client),
        )
    assert resp.status_code == 503
    # Existing credentials must NOT have been wiped because no new token was minted.
    assert len(revoked_calls) == before_revokes
    assert any("hosted.external.credentials_failed" in rec.getMessage() for rec in caplog.records)


def test_oauth_authorize_enforces_active_status_scopes_pkce_and_resource():
    _app, client, catalog, _auth, _supervisor = _make_hosted_client()
    login(client)
    reg = client.post("/oauth/register", json={
        "client_name": "Agent",
        "redirect_uris": ["https://client.example/cb"],
        "grant_types": ["authorization_code", "refresh_token"],
        "response_types": ["code"],
        "token_endpoint_auth_method": "none",
    })
    assert reg.status_code == 201
    client_id = reg.json()["client_id"]
    base_body = {
        "tenant_id": str(TENANT_A),
        "connection_id": str(EXTERNAL_AGENT_ID),
        "client_id": client_id,
        "redirect_uri": "https://client.example/cb",
        "code_challenge": "A" * 43,
        "scope": "world.read",
    }

    # Invalid PKCE characters rejected.
    bad_pkce = client.post(
        "/oauth/authorize",
        json={**base_body, "code_challenge": "!" * 43},
        headers=csrf_headers(client),
    )
    assert bad_pkce.status_code == 400

    # Wrong resource rejected.
    bad_resource = client.post(
        "/oauth/authorize",
        json={**base_body, "resource": "https://evil.example/mcp"},
        headers=csrf_headers(client),
    )
    assert bad_resource.status_code == 400

    # Unsupported scope rejected.
    bad_scope = client.post(
        "/oauth/authorize",
        json={**base_body, "scope": "admin.root"},
        headers=csrf_headers(client),
    )
    assert bad_scope.status_code == 400

    # Scope outside connection's granted scopes rejected.
    out_of_grant = client.post(
        "/oauth/authorize",
        json={**base_body, "scope": "moderation.act"},
        headers=csrf_headers(client),
    )
    assert out_of_grant.status_code == 403

    # Revoked connection rejected with 409.
    agent = catalog.external_agents[EXTERNAL_AGENT_ID]
    catalog.external_agents[EXTERNAL_AGENT_ID] = SimpleNamespace(
        **{**agent.__dict__, "status": "revoked"}
    )
    revoked_resp = client.post(
        "/oauth/authorize",
        json=base_body,
        headers=csrf_headers(client),
    )
    assert revoked_resp.status_code == 409


def test_hosted_errors_emit_redacted_structured_logs(caplog):
    _app, client, _catalog, auth, supervisor = _make_hosted_client()

    # Unexpected DB outage during login logs structured event without password leakage.
    secret_pw = "super-secret-password-never-log-me"
    orig_login = auth.login

    def broken_login(**_kwargs):
        raise RuntimeError(f"pg connection failed for {secret_pw}")

    auth.login = broken_login  # type: ignore[method-assign]
    with caplog.at_level(logging.ERROR, logger="agent_economy.hosted.app"):
        resp = client.post("/auth/login", json={
            "tenant_id": str(TENANT_A),
            "email": "admin@example.test",
            "password": secret_pw,
        })
    assert resp.status_code == 401
    log_text = "\n".join(rec.getMessage() for rec in caplog.records)
    assert "hosted.auth.login_unexpected_error" in log_text
    assert secret_pw not in log_text

    # Restore login and trigger control_run failure.
    auth.login = orig_login  # type: ignore[method-assign]
    login(client)
    caplog.clear()

    def broken_step():
        raise RuntimeError("lease lost inside controller")

    supervisor.handles[(TENANT_A, RUN_A)].controller.step = broken_step
    with caplog.at_level(logging.ERROR, logger="agent_economy.hosted.app"):
        ctrl = client.post(
            f"/api/v2/tenants/{TENANT_A}/runs/{RUN_A}/control",
            json={"action": "step"},
            headers=csrf_headers(client),
        )
    assert ctrl.status_code == 409
    assert any("hosted.run.control_failed" in rec.getMessage() for rec in caplog.records)


def test_rate_limiters_compute_remaining_retry_after_and_cover_register_and_mcp():
    now = [100.0]

    def _build_app(middleware_cls, **kwargs):
        app = FastAPI()

        @app.post("/auth/register")
        async def _reg():
            return {"ok": True}

        @app.post("/mcp")
        async def _mcp():
            return {"ok": True}

        app.add_middleware(middleware_cls, clock=lambda: now[0], **kwargs)
        return TestClient(app)

    reg_client = _build_app(
        AuthRegisterLimitMiddleware, global_limit=10, client_limit=1, window_seconds=100,
    )
    assert reg_client.post("/auth/register").status_code == 200
    now[0] = 175.0
    blocked = reg_client.post("/auth/register")
    assert blocked.status_code == 429
    # Only 25 seconds remain in the 100s window, not the full 100s.
    assert blocked.headers["retry-after"] == "25"

    mcp_client = _build_app(
        ExternalProtocolLimitMiddleware, global_limit=10, client_limit=2, window_seconds=60,
    )
    assert mcp_client.post("/mcp").status_code == 200
    assert mcp_client.post("/mcp").status_code == 200
    assert mcp_client.post("/mcp").status_code == 429


def test_close_run_terminates_worker_and_evicts_handle_even_if_lease_release_fails(tmp_path):
    terminated = []
    closed_worlds = []

    class BrokenCatalog:
        def release_writer_lease(self, *_args, **_kwargs):
            raise RuntimeError("postgres unreachable")

    class FakeWorker:
        async def shutdown(self, timeout_seconds: float = 15.0):
            return None

        async def force_terminate(self):
            terminated.append(True)

    class FakeWorld:
        status = "paused"

        def close(self):
            closed_worlds.append(True)

    supervisor = HostedRunSupervisor.__new__(HostedRunSupervisor)
    supervisor.catalog = BrokenCatalog()
    supervisor.shutdown_grace_seconds = 1.0
    supervisor._handles = {}
    supervisor._handles_lock = asyncio.Lock()
    supervisor._pending_run_ids = set()

    run_id = str(uuid4())
    handle = RunHandle(
        tenant_id=str(TENANT_A),
        public_run_id=run_id,
        owner_user_id=str(ADMIN_ID),
        profile_slug="base",
        work_dir=tmp_path,
        data_dir=tmp_path,
        world_run_id="r1",
        world=FakeWorld(),
        controller=SimpleNamespace(stop=lambda: None, loop=None),
        app=None,
        lease_token=uuid4(),
        catalog_record=None,
        worker=FakeWorker(),
        snapshot_failed=True,
    )
    supervisor._handles[run_id] = handle

    with pytest.raises(HostedRunError):
        asyncio.run(supervisor.close_run(handle))
    assert terminated == [True]
    assert closed_worlds == [True]
    assert run_id not in supervisor._handles


def test_worker_boundary_frame_evicts_telemetry_when_subscriber_queue_is_full(monkeypatch):
    # Verify boundary preservation without spawning a full simulation.
    captured_subscribers: list[set] = []
    fake_hub = SimpleNamespace(broadcast=lambda _msg: asyncio.sleep(0))
    fake_controller = SimpleNamespace(hub=fake_hub)
    fake_inner = FastAPI()
    fake_inner.state.run_controller = fake_controller
    fake_world = SimpleNamespace(on_tick=None, status="paused")

    monkeypatch.setattr("hosted.worker.create_app", lambda *_a, **_kw: fake_inner)
    monkeypatch.setattr("hosted.worker.install_hosted_living_civ_routes", lambda *_a, **_kw: None)

    worker_app = build_worker_app(
        fake_world, world_run_id="r1", worker_token="t" * 64, snapshot_interval_ticks=1,
    )
    assert callable(fake_world.on_tick)

    async def exercise():
        # Access the closure's subscribers and event_loop_holder via on_tick closure cells.
        closure_vars = {
            name: cell.cell_contents
            for name, cell in zip(
                fake_world.on_tick.__code__.co_freevars,
                fake_world.on_tick.__closure__ or (),
            )
        }
        publish_fn = closure_vars["publish_event"]
        pub_vars = {
            name: cell.cell_contents
            for name, cell in zip(
                publish_fn.__code__.co_freevars,
                publish_fn.__closure__ or (),
            )
        }
        subscribers = pub_vars["subscribers"]
        loop_holder = pub_vars["event_loop_holder"]
        loop_holder.append(asyncio.get_running_loop())

        queue: asyncio.Queue = asyncio.Queue(maxsize=2)
        queue.put_nowait({"type": "_worker_broadcast", "payload": {"tick": 1}})
        queue.put_nowait({"type": "_worker_broadcast", "payload": {"tick": 2}})
        subscribers.add(queue)
        captured_subscribers.append(subscribers)

        fake_world.on_tick(3, {"paused": True})
        await asyncio.sleep(0.02)

        items = []
        while not queue.empty():
            items.append(queue.get_nowait())
        assert any(item.get("type") == "_worker_boundary" and item.get("tick") == 3 for item in items)

    asyncio.run(exercise())


def test_cli_serve_forwards_proxy_headers_only_when_trusted_proxies_configured(tmp_path):
    loaded = make_hosted_config(tmp_path)
    loaded = SimpleNamespace(
        **{
            **loaded.__dict__,
            "runtime": SimpleNamespace(
                **{**loaded.runtime.__dict__, "trusted_proxies": ("172.21.0.2/32",)}
            ),
        }
    )
    observed: dict[str, object] = {}

    def runner(app, **kwargs):
        observed.update(kwargs)

    rc = hosted_cli_main(
        ["serve", "--config", "unused.yaml", "--host", "0.0.0.0", "--port", "8000"],
        config_loader=lambda *_a, **_kw: loaded,
        application_factory=lambda _cfg: object(),
        uvicorn_runner=runner,
    )
    assert rc == 0
    assert observed["proxy_headers"] is True
    assert observed["forwarded_allow_ips"] == "172.21.0.2/32"


def test_hostinger_compose_and_caddyfile_p0_hardening():
    compose_raw = (ROOT / "deploy" / "hostinger" / "compose.yaml").read_text(encoding="utf-8")
    compose = yaml.safe_load(compose_raw)
    services = compose["services"]

    # Every tmpfs mount must stay a single valid /tmp:... entry (never split into mode=1777).
    for name in ("app", "litestream", "catalog-backup", "prometheus"):
        tmpfs = services[name]["tmpfs"]
        assert tmpfs, name
        assert all(str(item).startswith("/tmp:") for item in tmpfs), (name, tmpfs)
        assert not any(str(item).startswith("mode=") for item in tmpfs), (name, tmpfs)

    # Default trusted proxies must not trust all RFC1918 space.
    default_proxies = compose["x-runtime-environment"]["AGENT_ECONOMY_TRUSTED_PROXIES"]
    assert "10.0.0.0/8" not in default_proxies
    assert "172.16.0.0/12" not in default_proxies
    assert "192.168.0.0/16" not in default_proxies

    # Prometheus must be digest-pinned, read_only, and bounded.
    prom = services["prometheus"]
    assert "@sha256:" in prom["image"]
    assert prom["read_only"] is True
    assert prom.get("mem_limit") and prom.get("pids_limit")
    assert services["app"].get("mem_limit") and services["app"].get("pids_limit")

    # Caddyfile must block both /metrics and /metrics/*.
    caddy = (ROOT / "deploy" / "Caddyfile").read_text(encoding="utf-8")
    assert "@internal path /metrics /metrics/*" in caddy
