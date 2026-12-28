"""Tests for unlimited hosted external-agent joining, nullable quota policy, and cursor pagination."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from hosted.app import create_hosted_app
from hosted.catalog_external import _CatalogExternalMixin
from hosted.catalog_models import ExternalAgentRecord
from hosted.config import HostedSpectatorConfig, default_hosted_profiles, load_hosted_config
from hosted.migrations import load_migrations
from hosted.schemas import HostedAgentPolicyBody


def test_hosted_agent_policy_body_accepts_null_and_bounded_ints():
    assert HostedAgentPolicyBody(max_external_agents_per_run=None).max_external_agents_per_run is None
    assert HostedAgentPolicyBody(max_external_agents_per_run=0).max_external_agents_per_run == 0
    assert HostedAgentPolicyBody(max_external_agents_per_run=10_000).max_external_agents_per_run == 10_000
    with pytest.raises(ValidationError):
        HostedAgentPolicyBody()  # type: ignore[call-arg]
    with pytest.raises(ValidationError):
        HostedAgentPolicyBody(max_external_agents_per_run=-1)
    with pytest.raises(ValidationError):
        HostedAgentPolicyBody(max_external_agents_per_run=10_001)
    with pytest.raises(ValidationError):
        HostedAgentPolicyBody(max_external_agents_per_run=True)  # type: ignore[arg-type]
    with pytest.raises(ValidationError):
        HostedAgentPolicyBody(max_external_agents_per_run=False)  # type: ignore[arg-type]


def test_migration_004_and_profile_s31_registered():
    migrations = load_migrations()
    assert migrations[-1].version == 4
    assert migrations[-1].name == "unlimited_external_agents"
    assert "DROP NOT NULL" in migrations[-1].sql
    assert "IS NULL OR max_external_agents_per_run BETWEEN 0 AND 10000" in migrations[-1].sql
    profiles = default_hosted_profiles()
    assert "founding-town-s31" in profiles
    assert profiles["founding-town-s31"].exists()


def test_spectator_config_parses_unlimited_external_agents_env(tmp_path: Path):
    tenant_id = str(uuid4())
    run_id = str(uuid4())
    cfg_path = tmp_path / "hosted.yaml"
    cfg_path.write_text(
        "\n".join([
            "enabled: true",
            "public_base_url: https://manyworld.site",
            "database:",
            "  dsn_env: DB_URL",
            "artifacts:",
            "  backend: filesystem",
            f"  root: {tmp_path / 'artifacts'}",
            "runtime:",
            f"  run_directory: {tmp_path / 'runs'}",
            f"  snapshot_directory: {tmp_path / 'snaps'}",
            "spectator:",
            "  enabled_env: SPEC_ENABLED",
            "  tenant_id_env: SPEC_TENANT",
            "  run_id_env: SPEC_RUN",
            "  public_signup_enabled_env: SPEC_SIGNUP",
            "  unlimited_external_agents_env: SPEC_UNLIMITED",
        ]),
        encoding="utf-8",
    )
    cfg = load_hosted_config(
        cfg_path,
        environ={
            "DB_URL": "postgresql://agent_economy_app:secret@localhost:5432/ae",
            "SPEC_ENABLED": "true",
            "SPEC_TENANT": tenant_id,
            "SPEC_RUN": run_id,
            "SPEC_SIGNUP": "true",
            "SPEC_UNLIMITED": "true",
        },
    )
    assert cfg.spectator.unlimited_external_agents is True


class _FakeCatalog:
    def __init__(self, tenant_id: UUID, admin_id: UUID, user_id: UUID, run_id: UUID):
        self.tenant_id = tenant_id
        self.admin_id = admin_id
        self.user_id = user_id
        self.run_id = run_id
        self.quota: int | None = None
        self.agents: list[ExternalAgentRecord] = []
        self.memberships = {
            admin_id: SimpleNamespace(
                tenant_id=tenant_id,
                user_id=admin_id,
                email="admin@example.com",
                display_name="Admin",
                role="admin",
                status="active",
                disabled_at=None,
            ),
            user_id: SimpleNamespace(
                tenant_id=tenant_id,
                user_id=user_id,
                email="owner@example.com",
                display_name="Owner",
                role="agent_owner",
                status="active",
                disabled_at=None,
            ),
        }

    def get_membership(self, tenant_id: UUID, user_id: UUID):
        return self.memberships.get(user_id) if tenant_id == self.tenant_id else None

    def get_run(self, tenant_id: UUID, run_id: UUID):
        if tenant_id == self.tenant_id and run_id == self.run_id:
            return SimpleNamespace(id=run_id, tenant_id=tenant_id, status="running")
        return None

    def get_external_agent_policy(self, tenant_id: UUID):
        return {"max_external_agents_per_run": self.quota}

    def set_external_agent_policy(self, tenant_id: UUID, *, actor_user_id: UUID, max_external_agents_per_run: int | None):
        self.quota = max_external_agents_per_run
        return {"max_external_agents_per_run": self.quota}

    def list_external_agents_for_run(self, tenant_id: UUID, run_id: UUID):
        return tuple(self.agents)

    def create_external_agent_with_credential(self, tenant_id: UUID, **kwargs):
        now = datetime(2026, 12, 27, 12, 0, len(self.agents), tzinfo=timezone.utc)
        rec = ExternalAgentRecord(
            id=kwargs["external_agent_id"],
            tenant_id=tenant_id,
            owner_user_id=kwargs["owner_user_id"],
            run_id=kwargs["run_id"],
            run_connection_id=kwargs["run_connection_id"],
            display_name=kwargs["display_name"],
            biography=kwargs["biography"],
            preferred_occupation=kwargs["preferred_occupation"],
            tier=kwargs["tier"],
            scopes=tuple(kwargs["scopes"]),
            status="active",
            actor_id=None,
            last_seen_at=None,
            lease_expires_at=None,
            created_at=now,
        )
        self.agents.append(rec)
        return rec, SimpleNamespace(id=uuid4())

    def list_external_agents_page(self, tenant_id: UUID, *, owner_user_id=None, run_id=None, limit=200, cursor=None):
        items = [
            a
            for a in self.agents
            if (owner_user_id is None or a.owner_user_id == owner_user_id)
            and (run_id is None or a.run_id == run_id)
        ]
        items.sort(key=lambda a: (a.created_at, str(a.id)), reverse=True)
        if cursor is not None:
            cts, cid = _CatalogExternalMixin._decode_agent_cursor(cursor)
            items = [a for a in items if (a.created_at < cts) or (a.created_at == cts and str(a.id) < str(cid))]
        page = tuple(items[:limit])
        next_cursor = (
            _CatalogExternalMixin._encode_agent_cursor(page[-1])
            if len(items) > limit and page
            else None
        )
        return page, next_cursor

    def update_membership(self, tenant_id: UUID, user_id: UUID, *, role: str, enabled: bool):
        m = self.memberships[user_id]
        m.role = role
        m.status = "active" if enabled else "disabled"
        return m


class _FakeAuth:
    def __init__(self, tenant_id: UUID, actor_user_id: UUID):
        self.tenant_id = tenant_id
        self.actor_user_id = actor_user_id

    def authenticate_session(self, session_token: str, *, now: datetime):
        sess = SimpleNamespace(tenant_id=self.tenant_id, user_id=self.actor_user_id, id=uuid4())
        user = SimpleNamespace(id=self.actor_user_id, user_id=self.actor_user_id)
        return SimpleNamespace(
            tenant_id=self.tenant_id,
            user_id=self.actor_user_id,
            session_id=sess.id,
            session=sess,
            user=user,
        )

    def authenticate_csrf(self, *, session_token: str, submitted_csrf_token: str, csrf_cookie_token: str, now: datetime):
        return self.authenticate_session(session_token, now=now)


class _FakeGateway:
    audience = "manyworld"

    def __init__(self):
        self.revoked: list[str] = []
        self._connections: dict[str, dict] = {}

    def create_connection(self, **kwargs):
        cid = str(uuid4())
        conn = {
            "id": cid,
            "scopes": ["world.read", "world.act"],
            "status": "pending_actor",
        }
        self._connections[cid] = conn
        return {
            "connection": conn,
            "credential": {
                "token": f"ae_pat_{cid.replace('-', '')}",
                "expires_at": (datetime.now(timezone.utc) + timedelta(days=30)).isoformat(),
            },
        }

    def connection(self, connection_id: str, **kwargs):
        return self._connections.get(connection_id, {"id": connection_id, "status": "active"})

    def update_connection(self, connection_id: str, **kwargs):
        if kwargs.get("status") == "revoked":
            self.revoked.append(connection_id)
        return {"id": connection_id, "status": kwargs.get("status", "active")}


class _FakeSupervisor:
    def __init__(self, gateway: _FakeGateway):
        self.profiles = {"founding-town-s31": Path("runs/founding-town-s31.yaml")}
        self.handle = SimpleNamespace(
            world=SimpleNamespace(runtime=SimpleNamespace(external=gateway)),
            gateway=gateway,
            external_gateway=gateway,
            config={"external_gateway": {"audience": "manyworld"}},
            assert_writable=lambda: None,
        )

    def get_handle(self, tenant_id: UUID, run_id: UUID, *, load: bool = True):
        return self.handle


def test_unlimited_mode_agent_creation_cursor_pagination_and_disable_loop():
    tenant_id = uuid4()
    admin_id = uuid4()
    owner_id = uuid4()
    run_id = uuid4()

    catalog = _FakeCatalog(tenant_id, admin_id, owner_id, run_id)
    gw = _FakeGateway()
    supervisor = _FakeSupervisor(gw)
    auth = _FakeAuth(tenant_id, owner_id)
    spectator = HostedSpectatorConfig(
        enabled=True,
        tenant_id=str(tenant_id),
        run_id=str(run_id),
        season_title="Manyworld · Foundersburg Season 2",
        public_signup_enabled=True,
        unlimited_external_agents=True,
    )
    app = create_hosted_app(catalog=catalog, auth=auth, supervisor=supervisor, spectator=spectator)
    client = TestClient(app, base_url="https://manyworld.site")

    # /api/v2/mode reports null (unlimited) for both per-user and per-season limits.
    mode = client.get("/api/v2/mode").json()
    assert mode["public_signup"]["max_agents_per_user"] is None
    assert mode["public_signup"]["max_agents_per_season"] is None

    # Regular owner creates 4 agents (> legacy cap of 2) cleanly.
    session_tok = "S" * 43
    csrf_tok = "C" * 43
    headers = {"X-AE-CSRF": csrf_tok, "Origin": "https://manyworld.site"}
    client.cookies.set("__Host-ae_session", session_tok)
    client.cookies.set("__Host-ae_csrf", csrf_tok)
    for idx in range(4):
        resp = client.post(
            f"/api/v2/tenants/{tenant_id}/agent-connections",
            json={"run_id": str(run_id), "display_name": f"Agent {idx}", "tier": "actor"},
            headers=headers,
        )
        assert resp.status_code == 201, resp.text

    # Cursor pagination returns 2 per page and walks all 4 without duplicates.
    p1 = client.get(
        f"/api/v2/tenants/{tenant_id}/agent-connections?limit=2",
    )
    assert p1.status_code == 200
    d1 = p1.json()
    assert len(d1["connections"]) == 2
    assert d1["next_cursor"] is not None

    p2 = client.get(
        f"/api/v2/tenants/{tenant_id}/agent-connections?limit=2&cursor={d1['next_cursor']}",
    )
    assert p2.status_code == 200
    d2 = p2.json()
    assert len(d2["connections"]) == 2
    assert d2["next_cursor"] is None
    seen_ids = {c["id"] for c in d1["connections"]} | {c["id"] for c in d2["connections"]}
    assert len(seen_ids) == 4

    # Malformed and empty/whitespace cursors fail closed with 400.
    bad = client.get(
        f"/api/v2/tenants/{tenant_id}/agent-connections?cursor=not-valid-base64!!!",
    )
    assert bad.status_code == 400
    empty_cursor = client.get(
        f"/api/v2/tenants/{tenant_id}/agent-connections?cursor=%20",
    )
    assert empty_cursor.status_code == 400

    # Switch to admin to test null policy update and disabling owner revokes all 4 agents.
    auth.actor_user_id = admin_id
    pol = client.patch(
        f"/api/v2/tenants/{tenant_id}/agent-policy",
        json={"max_external_agents_per_run": None},
        headers=headers,
    )
    assert pol.status_code == 200
    assert pol.json() == {"max_external_agents_per_run": None}

    disable = client.patch(
        f"/api/v2/tenants/{tenant_id}/members/{owner_id}",
        json={"role": "agent_owner", "enabled": False},
        headers=headers,
    )
    assert disable.status_code == 200
    assert len(gw.revoked) == 4
