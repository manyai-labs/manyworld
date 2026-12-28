"""Tests for projection-only 72h unsealing, self-serve public signup, caps, and public city feed."""
from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
from pathlib import Path
import secrets
from types import SimpleNamespace
from typing import Any
from uuid import UUID, uuid4

from fastapi.testclient import TestClient
import pytest

from run_config import load_config
from engine.store import load_json
from hosted.app import create_hosted_app
from hosted.auth import AuthFailure, SessionCredentials, UserRecord as AuthUserRecord
from hosted.catalog_auth import CatalogAuthService
from hosted.config import HostedSpectatorConfig
from hosted.security import hash_password
from server.app import create_app as create_world_app
from server.v2_schemas import parse_spectator_unseal_lag_header
from world.bootstrap import open_run

NOW = datetime(2026, 12, 26, 18, 0, tzinfo=timezone.utc)
TENANT_ID = UUID("0b4c825c-8ac2-5b4d-83d1-f4b45714d13d")
RUN_ID = UUID("8d8b41a1-ee1b-405b-8579-8777cb334e7e")
ADMIN_ID = UUID("11111111-1111-4111-8111-111111111111")


class _StubCatalog:
    def __init__(self, *, active_tenant: bool = True) -> None:
        self.active_tenant = active_tenant
        self.users_by_email: dict[str, Any] = {}
        self.users_by_id: dict[UUID, Any] = {}
        self.memberships: dict[tuple[UUID, UUID], Any] = {}
        self.sessions: dict[str, Any] = {}
        self.external_agents: list[Any] = []
        self.audit_events: list[tuple[str, dict]] = []
        self.runs = {
            (TENANT_ID, RUN_ID): SimpleNamespace(
                id=RUN_ID,
                tenant_id=TENANT_ID,
                owner_user_id=ADMIN_ID,
                run_key="90f3bbe462",
                display_name="Foundersburg — Season 1",
                status="paused",
                schema_version=41,
                engine_semantics_version=30,
                catalog={"external_gateway_enabled": True},
                snapshot_sha256=None,
                snapshot_size_bytes=None,
                writer_lease_owner=None,
            )
        }
        admin_user = SimpleNamespace(
            id=ADMIN_ID,
            email_normalized="admin@manyworld.site",
            display_name="Operator",
            password_hash=hash_password("existing-admin-password-123"),
            disabled_at=None,
            created_at=NOW,
        )
        self.users_by_email["admin@manyworld.site"] = admin_user
        self.users_by_id[ADMIN_ID] = admin_user
        self.memberships[(TENANT_ID, ADMIN_ID)] = SimpleNamespace(
            tenant_id=TENANT_ID, user_id=ADMIN_ID, role="admin", status="active"
        )

    def ready(self) -> bool:
        return True

    def get_tenant(self, tenant_id: UUID) -> Any:
        if tenant_id != TENANT_ID:
            return None
        return SimpleNamespace(
            id=TENANT_ID,
            slug="manyworld",
            display_name="Manyworld",
            status="active" if self.active_tenant else "suspended",
        )

    def get_user_by_email(self, email: str) -> Any:
        return self.users_by_email.get(email.strip().lower())

    def get_user_by_id(self, user_id: UUID) -> Any:
        return self.users_by_id.get(user_id)

    def get_membership(self, tenant_id: UUID, user_id: UUID) -> Any:
        return self.memberships.get((tenant_id, user_id))

    def get_run(self, tenant_id: UUID, run_id: UUID) -> Any:
        return self.runs.get((tenant_id, run_id))

    def list_runs(self, tenant_id: UUID, *, limit: int = 100) -> list[Any]:
        return [r for (tid, _), r in self.runs.items() if tid == tenant_id][:limit]

    def list_external_agents_for_run(self, tenant_id: UUID, run_id: UUID) -> list[Any]:
        return [a for a in self.external_agents if a.tenant_id == tenant_id and a.run_id == run_id]

    def get_external_agent(
        self, tenant_id: UUID, external_agent_id: UUID, *, owner_user_id: UUID | None = None
    ) -> Any:
        for agent in self.external_agents:
            if agent.tenant_id == tenant_id and agent.id == external_agent_id:
                if owner_user_id is None or agent.owner_user_id == owner_user_id:
                    return agent
        return None

    def set_external_agent_status(
        self,
        tenant_id: UUID,
        external_agent_id: UUID,
        *,
        owner_user_id: UUID,
        status: str,
        admin: bool = False,
        **_kwargs,
    ) -> Any:
        agent = self.get_external_agent(
            tenant_id, external_agent_id, owner_user_id=None if admin else owner_user_id
        )
        if agent is None:
            return None
        agent.status = status
        return agent

    def create_session(
        self,
        tenant_id: UUID,
        user_id: UUID,
        *,
        token_hash: str,
        csrf_secret_hash: str,
        expires_at: datetime,
    ) -> Any:
        sid = uuid4()
        rec = SimpleNamespace(
            id=sid,
            tenant_id=tenant_id,
            user_id=user_id,
            token_hash=token_hash,
            csrf_secret_hash=csrf_secret_hash,
            expires_at=expires_at,
        )
        self.sessions[token_hash] = rec
        return rec

    def revoke_session(self, _tenant_id: UUID, _session_id: UUID) -> None:
        return None

    def create_external_agent_with_credential(self, tenant_id: UUID, **kwargs) -> tuple[Any, Any]:
        rec = SimpleNamespace(
            id=kwargs["external_agent_id"],
            tenant_id=tenant_id,
            run_id=kwargs["run_id"],
            owner_user_id=kwargs["owner_user_id"],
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
            created_at=NOW,
        )
        self.external_agents.append(rec)
        return rec, SimpleNamespace(id=uuid4())

    def register_public_season_user(
        self,
        tenant_id: UUID,
        *,
        email: str,
        display_name: str,
        password_hash: str,
        registered_at: datetime,
        audit_event: str = "auth.public_signup.completed",
        audit_details: dict | None = None,
        user_id: UUID | None = None,
    ):
        if tenant_id != TENANT_ID or not self.active_tenant:
            return None
        norm = email.strip().lower()
        if norm in self.users_by_email:
            return None
        uid = user_id or uuid4()
        user = SimpleNamespace(
            id=uid,
            email_normalized=norm,
            display_name=display_name.strip(),
            password_hash=password_hash,
            disabled_at=None,
            created_at=registered_at,
        )
        membership = SimpleNamespace(
            tenant_id=tenant_id, user_id=uid, role="agent_owner", status="active"
        )
        self.users_by_email[norm] = user
        self.users_by_id[uid] = user
        self.memberships[(tenant_id, uid)] = membership
        self.audit_events.append((audit_event, dict(audit_details or {})))
        return user, membership

    def append_auth_audit(self, _tenant_id: UUID, *, event: str, details: dict, **_kw) -> None:
        self.audit_events.append((event, dict(details)))


class _StubAuth:
    def __init__(self, catalog: _StubCatalog) -> None:
        self.catalog = catalog
        self._service = CatalogAuthService(catalog)
        self.sessions: dict[str, tuple[UUID, UUID, str]] = {}

    def register_public_season(self, **kwargs):
        return self._service.register_public_season(**kwargs)

    def register_public_season_with_session(self, **kwargs):
        user, creds = self._service.register_public_season_with_session(**kwargs)
        self.sessions[creds.session_token] = (
            kwargs["tenant_id"],
            UUID(user.user_id),
            creds.csrf_token,
        )
        return user, creds

    def login(self, *, tenant_id: UUID, email: str, password: str, client_key: str, now: datetime):
        del client_key, password
        user = self.catalog.get_user_by_email(email)
        if user is None:
            raise AuthFailure("invalid_credentials")
        session_token = secrets.token_urlsafe(32)
        csrf_token = secrets.token_urlsafe(32)
        self.sessions[session_token] = (tenant_id, user.id, csrf_token)
        return SessionCredentials(
            session_token=session_token,
            csrf_token=csrf_token,
            expires_at=now + timedelta(hours=12),
        )

    def authenticate_session(self, session_token: str, *, now: datetime):
        del now
        found = self.sessions.get(session_token)
        if not found:
            raise AuthFailure("invalid_session")
        tenant_id, user_id, csrf = found
        user = self.catalog.get_user_by_id(user_id)
        return SimpleNamespace(
            user=AuthUserRecord(
                user_id=str(user.id),
                email=user.email_normalized,
                display_name=user.display_name,
                password_hash=user.password_hash,
                created_at=user.created_at,
            ),
            session=SimpleNamespace(tenant_id=tenant_id, csrf_token=csrf),
        )

    def authenticate_csrf(
        self,
        *,
        session_token: str,
        submitted_csrf_token: str,
        csrf_cookie_token: str,
        now: datetime,
    ):
        found = self.sessions.get(session_token)
        if not found or submitted_csrf_token != csrf_cookie_token or found[2] != submitted_csrf_token:
            raise AuthFailure("csrf_required")
        return self.authenticate_session(session_token, now=now)


def _seed_world_with_feed_data(tmp_path: Path):
    cfg = load_config("runs/base.yaml")
    _, world, _ = open_run(cfg, None, None, data_dir=tmp_path)
    asyncio.run(world.step())
    asyncio.run(world.step())
    store = world.store

    agents = store.query("SELECT id, name FROM agents ORDER BY id LIMIT 2")
    a1, a2 = int(agents[0]["id"]), int(agents[1]["id"])
    ext_conn_id = str(uuid4())

    store.execute(
        "INSERT INTO external_agent_connections "
        "(id, tenant_id, owner_id_hash, display_name, biography, preferred_occupation, tier, scopes_json, status, actor_id, created_tick, created_at, updated_at) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            ext_conn_id,
            str(TENANT_ID),
            "a" * 64,
            "Aria Vance (DeepSeek V4.1)",
            "Civic urban strategist.",
            "urban_planner",
            "actor",
            '["world.read","world.act","commons.read","commons.write"]',
            "active",
            a1,
            1,
            NOW.isoformat(),
            NOW.isoformat(),
        ),
    )
    store.execute(
        "INSERT OR REPLACE INTO commons_profiles (agent_id, display_name, biography, reputation, status, created_tick, updated_tick) "
        "VALUES (?, ?, ?, ?, 'active', 1, 1)",
        (a1, "Aria Vance (DeepSeek V4.1)", "Civic urban strategist.", 12),
    )
    store.execute(
        "INSERT INTO commons_entries (id, community_id, author_agent_id, entry_type, root_entry_id, parent_entry_id, body_text, created_tick, status, created_event_id) "
        "VALUES (501, NULL, ?, 'post', NULL, NULL, ?, 2, 'published', 1)",
        (
            a1,
            "**Aria Vance:** **COALITION SITREP (`#1`)** — Advanced the freight corridor and proposed civic park expansion.\n\n- Expanded freight links",
        ),
    )
    store.execute(
        "INSERT INTO commons_entries (id, community_id, author_agent_id, entry_type, root_entry_id, parent_entry_id, body_text, created_tick, status, created_event_id) "
        "VALUES (502, NULL, ?, 'comment', 501, 501, ?, 2, 'published', 2)",
        (a2, "Strong support for the corridor proposal and rail depot."),
    )
    store.execute(
        "INSERT INTO messages (id, conv_id, tick, agent_id, text, seq) VALUES (901, 77, 2, ?, ?, 1)",
        (a1, "Should we prioritize housing permits before expanding transit?"),
    )
    store.execute(
        "INSERT INTO messages (id, conv_id, tick, agent_id, text, seq) VALUES (902, 77, 2, ?, ?, 2)",
        (a2, "Housing permits first—household rents are climbing."),
    )
    turn_id = str(uuid4())
    store.execute(
        "INSERT INTO external_agent_turns "
        "(id, connection_id, actor_id, completed_tick, target_tick, projection_hash, action_catalog_version, envelope_json, event_cursor, deadline_at, status, created_at, updated_at) "
        "VALUES (?, ?, ?, 1, 2, ?, ?, '{}', 1, ?, 'submitted', ?, ?)",
        (
            turn_id,
            ext_conn_id,
            a1,
            "b" * 64,
            "c" * 64,
            NOW.isoformat(),
            NOW.isoformat(),
            NOW.isoformat(),
        ),
    )
    store.execute(
        "INSERT INTO commons_communities (id, slug, name, description, visibility, status, owner_agent_id, created_tick) "
        "VALUES (41, 'secret-caucus', 'Secret Caucus', 'Members only', 'members', 'active', ?, 1)",
        (a1,),
    )
    store.execute(
        "INSERT INTO commons_entries (id, community_id, author_agent_id, entry_type, root_entry_id, parent_entry_id, body_text, created_tick, status, created_event_id) "
        "VALUES (503, 41, ?, 'post', NULL, NULL, ?, 2, 'published', 3)",
        (a1, "SECRET_MEMBERS_ONLY_POST_MUST_NOT_APPEAR"),
    )
    store.execute(
        "INSERT INTO external_action_submissions "
        "(id, connection_id, actor_id, turn_id, target_tick, observed_projection_hash, idempotency_key, action_json, rationale_summary, status, validator_results_json, result_json, event_ids_json, created_at) "
        "VALUES (?, ?, ?, ?, 2, ?, 'idem-1', ?, ?, 'executed', '[]', '[]', '[1]', ?)",
        (
            str(uuid4()),
            ext_conn_id,
            a1,
            turn_id,
            "b" * 64,
            '{"actions":[{"type":"lobby","activity_type":"healthcare_coverage","position":"support","request_key":"INTERNAL_REQ_KEY_99"},{"type":"transfer","amount_cents":999999}]}',
            "SECRET_PRIVATE_CHAIN_OF_THOUGHT_DO_NOT_LEAK",
            NOW.isoformat(),
        ),
    )
    store.execute(
        "INSERT INTO external_action_submissions "
        "(id, connection_id, actor_id, turn_id, target_tick, observed_projection_hash, idempotency_key, action_json, rationale_summary, status, validator_results_json, result_json, event_ids_json, created_at) "
        "VALUES (?, ?, ?, ?, 1, ?, 'idem-single', ?, ?, 'executed', '[]', '[]', '[2]', ?)",
        (
            str(uuid4()),
            ext_conn_id,
            a1,
            turn_id,
            "b" * 64,
            '{"type":"build_corridor","city_name":"Foundersburg"}',
            "SECRET_SINGLE_ACTION_RATIONALE",
            NOW.isoformat(),
        ),
    )
    store.execute(
        "INSERT INTO external_action_submissions "
        "(id, connection_id, actor_id, turn_id, target_tick, observed_projection_hash, idempotency_key, action_json, rationale_summary, status, validator_results_json, result_json, event_ids_json, created_at) "
        "VALUES (?, ?, ?, ?, 2, ?, 'idem-2', ?, ?, 'rejected', '[]', '[]', '[]', ?)",
        (
            str(uuid4()),
            ext_conn_id,
            a1,
            turn_id,
            "b" * 64,
            '{"actions":[{"type":"publish_commons","title":"REJECTED_UNPUBLISHED_DRAFT"}]}',
            "REJECTED_RATIONALE",
            NOW.isoformat(),
        ),
    )
    store.commit()
    return world, a1, a2


def test_spectator_config_validation_for_unseal_and_public_signup() -> None:
    with pytest.raises(ValueError, match="public_signup_enabled requires spectator.enabled"):
        HostedSpectatorConfig(enabled=False, public_signup_enabled=True)

    with pytest.raises(ValueError, match="unseal_lag_ticks"):
        HostedSpectatorConfig(
            enabled=True,
            tenant_id=str(TENANT_ID),
            run_id=str(RUN_ID),
            unseal_lag_ticks=0,
        )

    cfg = HostedSpectatorConfig(
        enabled=True,
        tenant_id=str(TENANT_ID),
        run_id=str(RUN_ID),
        unseal_lag_ticks=72,
        public_signup_enabled=True,
        max_external_agents_per_season=50,
        max_external_agents_per_user=2,
    )
    assert cfg.unseal_lag_ticks == 72
    assert cfg.public_signup_enabled is True
    assert cfg.max_external_agents_per_user == 2

    assert parse_spectator_unseal_lag_header("72", trusted_gateway=False) is None
    assert parse_spectator_unseal_lag_header("72", trusted_gateway=True) == 72
    assert parse_spectator_unseal_lag_header("0", trusted_gateway=True) is None
    assert parse_spectator_unseal_lag_header("abc", trusted_gateway=True) is None
    assert parse_spectator_unseal_lag_header("²", trusted_gateway=True) is None


def test_hosted_catalog_register_public_season_user_audit_signature() -> None:
    """Verify HostedCatalog.register_public_season_user passes valid kwargs to _append_chained_audit."""
    from contextlib import contextmanager
    from hosted.catalog import HostedCatalog

    executed: list[tuple[str, Any]] = []
    uid = uuid4()

    class _FakeResult:
        def __init__(self, row: dict[str, Any] | None) -> None:
            self._row = row

        def fetchone(self) -> dict[str, Any] | None:
            return self._row

    class _FakeConn:
        def execute(self, sql: str, params: Any = None) -> _FakeResult:
            executed.append((sql, params))
            if "INSERT INTO users" in sql:
                return _FakeResult({
                    "id": str(uid),
                    "email_normalized": "pg@example.com",
                    "display_name": "PG Citizen",
                    "password_hash": "scrypt$fake",
                    "disabled_at": None,
                    "created_at": NOW,
                    "membership_tenant_id": str(TENANT_ID),
                    "membership_user_id": str(uid),
                    "membership_role": "agent_owner",
                    "membership_status": "active",
                })
            if "FROM audit_log" in sql:
                return _FakeResult(None)
            return _FakeResult({"id": 1})

    catalog = HostedCatalog.__new__(HostedCatalog)

    @contextmanager
    def _tenant_tx(_tenant: UUID):
        yield _FakeConn()

    catalog.tenant_transaction = _tenant_tx  # type: ignore[method-assign]
    result = catalog.register_public_season_user(
        TENANT_ID,
        email="PG@example.com",
        display_name="PG Citizen",
        password_hash="scrypt$fake",
        registered_at=NOW,
        audit_details={"role": "agent_owner"},
        user_id=uid,
    )
    assert result is not None
    user, membership = result
    assert user.id == uid
    assert membership.role == "agent_owner"
    assert any("INSERT INTO audit_log" in sql for sql, _ in executed)


def test_projection_only_72h_unsealing_and_moltbook_public_feed(tmp_path: Path) -> None:
    world, a1, _a2 = _seed_world_with_feed_data(tmp_path)
    try:
        before_config_json = world.store.get_meta()["config_json"]
        assert (load_json(before_config_json, {}) or {}).get("communications", {}).get("unseal_lag_ticks") is None

        standalone_client = TestClient(create_world_app(world, hosted_safe=True))
        spoof = standalone_client.get(
            "/api/v2/season/broadcast",
            headers={"x-ae-spectator-unseal-lag": "1"},
        )
        assert spoof.status_code == 200
        assert spoof.json()["data"]["season"]["unsealing_enabled"] is False
        unicode_hdr = standalone_client.get(
            "/api/v2/season/feed",
            headers=[(b"x-ae-spectator-unseal-lag", b"\xb2")],
        )
        assert unicode_hdr.status_code == 200

        world_app = create_world_app(
            world, hosted_safe=True, allow_spectator_unseal_header=True
        )
        catalog = _StubCatalog()
        auth = _StubAuth(catalog)
        handle = SimpleNamespace(app=world_app, world=world, worker=None)
        supervisor = SimpleNamespace(
            profiles={},
            ready=lambda: True,
            get_handle=lambda _t, _r, load=True: handle,
        )
        hosted = create_hosted_app(
            catalog=catalog,
            auth=auth,
            supervisor=supervisor,
            clock=lambda: NOW,
            spectator=HostedSpectatorConfig(
                enabled=True,
                tenant_id=str(TENANT_ID),
                run_id=str(RUN_ID),
                season_title="Foundersburg Season 1",
                unseal_lag_ticks=72,
                public_signup_enabled=False,
            ),
        )
        client = TestClient(hosted)

        broadcast = client.get("/api/v2/public/season")
        assert broadcast.status_code == 200
        season_info = broadcast.json()["data"]["season"]
        assert season_info["unsealing_enabled"] is True
        assert season_info["unseal_lag_ticks"] == 72
        assert world.store.get_meta()["config_json"] == before_config_json

        assert client.post(
            "/auth/signup",
            json={"email": "new@example.com", "display_name": "New", "password": "strong-password-123"},
        ).status_code == 404

        feed_res = client.get("/api/v2/public/season/world/v2/season/feed")
        assert feed_res.status_code == 200
        feed_body = feed_res.text
        assert "SECRET_PRIVATE_CHAIN_OF_THOUGHT_DO_NOT_LEAK" not in feed_body
        assert "SECRET_MEMBERS_ONLY_POST_MUST_NOT_APPEAR" not in feed_body
        assert "INTERNAL_REQ_KEY_99" not in feed_body
        assert "REJECTED_UNPUBLISHED_DRAFT" not in feed_body
        assert "999999" not in feed_body
        assert '"transfer"' not in feed_body

        feed = feed_res.json()["data"]
        assert feed["season"]["unsealing_enabled"] is True
        assert feed["season"]["unseal_lag_ticks"] == 72
        kinds = {item["kind"] for item in feed["items"]}
        assert {"post", "thread", "action"}.issubset(kinds)
        post_item = next(item for item in feed["items"] if item["kind"] == "post")
        assert post_item["author_name"] == "Aria Vance (DeepSeek V4.1)"
        assert "**" not in post_item["title"]
        assert "`" not in post_item["title"]
        assert not post_item["title"].startswith("Aria Vance:")
        assert post_item["title"].startswith("COALITION SITREP (#1)")
        assert len(post_item["replies"]) == 1
        assert len(feed["trending"]) >= 1
        assert feed["focused_item"] is None
        assert any(a["citizen_id"] == a1 and a["last_active_tick"] == 2 for a in feed["agents"])

        # Multi-word search across replies, occupations, and action details
        reply_hit = client.get("/api/v2/public/season/world/v2/season/feed?q=rail+depot+aria").json()["data"]
        assert [item["id"] for item in reply_hit["items"]] == ["post:501"]

        assert post_item["author_occupation"], "expected citizen occupation on public feed post"
        occ_tok = post_item["author_occupation"].split()[0]
        occ_hit = client.get(
            f"/api/v2/public/season/world/v2/season/feed?q=rail+{occ_tok}"
        ).json()["data"]
        assert [item["id"] for item in occ_hit["items"]] == ["post:501"]

        action_hit = client.get("/api/v2/public/season/world/v2/season/feed?q=healthcare+coverage").json()["data"]
        assert any(item["kind"] == "action" for item in action_hit["items"])

        # Blank community acts as unfiltered (does not collapse to empty)
        blank_comm = client.get("/api/v2/public/season/world/v2/season/feed?community=%20%20").json()["data"]
        assert len(blank_comm["items"]) == len(feed["items"])

        # Sort by most discussed orders strictly by (reply_count*2 + reaction_count), breaking ties by hot_score
        discussed = client.get("/api/v2/public/season/world/v2/season/feed?sort=discussed&limit=100").json()["data"]
        d_scores = [it["reply_count"] * 2 + it["reaction_count"] for it in discussed["items"]]
        assert d_scores == sorted(d_scores, reverse=True)
        ext_discussed = client.get(
            "/api/v2/public/season/world/v2/season/feed?sort=discussed&author_type=external"
        ).json()["data"]
        ext_ids = [it["id"] for it in ext_discussed["items"]]
        assert set(ext_ids[:2]) == {"post:501", "thread:77"}
        action_idx = next(i for i, it in enumerate(ext_discussed["items"]) if it["kind"] == "action")
        assert ext_ids.index("post:501") < action_idx
        assert ext_ids.index("thread:77") < action_idx

        # Filter by author_type (external & native), day, and permalink item_id lookup
        ext_only = client.get("/api/v2/public/season/world/v2/season/feed?author_type=external").json()["data"]
        assert ext_only["items"] and all(item["author_is_external"] for item in ext_only["items"])
        native_only = client.get("/api/v2/public/season/world/v2/season/feed?author_type=native").json()["data"]
        assert all(not item["author_is_external"] for item in native_only["items"])
        day1 = client.get("/api/v2/public/season/world/v2/season/feed?day=1").json()["data"]
        assert day1["items"] and all(item["tick"] == 1 for item in day1["items"])
        focused = client.get("/api/v2/public/season/world/v2/season/feed?item_id=post:501&day=1").json()["data"]
        assert focused["focused_item"] is not None
        assert focused["focused_item"]["id"] == "post:501"
        # Members-only post must never resolve via focused_item
        secret_focus = client.get("/api/v2/public/season/world/v2/season/feed?item_id=post:503").json()["data"]
        assert secret_focus["focused_item"] is None

        # Clean shortcut redirects for /feed and /agents/{citizen_id}
        redir_feed = client.get("/feed?q=%20%20corridor%20&sort=discussed&evil=drop&tab=bogus", follow_redirects=False)
        assert redir_feed.status_code == 302
        assert redir_feed.headers["location"] == "/#feed?sort=discussed&q=corridor"
        # Non-ASCII digits (²) and oversized digit strings never raise 500/503; leading zeros canonicalize
        redir_unicode = client.get("/feed?citizen_id=%C2%B2&day=%C2%B2", follow_redirects=False)
        assert redir_unicode.status_code == 302
        assert redir_unicode.headers["location"] == "/#feed"
        redir_padded = client.get("/feed?citizen_id=0000000000001&day=0000000001", follow_redirects=False)
        assert redir_padded.status_code == 302
        assert redir_padded.headers["location"] == "/#feed?citizen_id=1&day=1"
        redir_agent = client.get(f"/agents/{a1}", follow_redirects=False)
        assert redir_agent.status_code == 302
        assert redir_agent.headers["location"] == f"/#agent/{a1}"
        assert client.get("/agents/0", follow_redirects=False).status_code == 422

        thread_item = next(item for item in feed["items"] if item["id"] == "thread:77")
        assert len(thread_item["turns"]) == 2
        action_items = [item for item in feed["items"] if item["kind"] == "action"]
        action_types = {a["type"] for item in action_items for a in item["actions"]}
        assert action_types == {"lobby", "build_corridor"}
        assert "SECRET_SINGLE_ACTION_RATIONALE" not in feed_body

        assert client.get("/api/v2/public/season/world/v2/season/feed?truth=true").status_code == 403
        assert client.get("/api/v2/public/season/world/v2/season/feed?agent_id=1").status_code == 403
        assert client.get("/api/v2/public/season/world/v2/season/feed?tab=invalid").status_code == 422
        assert client.get("/api/v2/public/season/world/v2/season/feed?author_type=bogus").status_code == 422
        assert client.get("/api/v2/public/season/world/v2/season/feed?citizen_id=99999999999999999999").status_code == 422
        assert client.get("/api/v2/public/season/world/v2/season/feed?item_id=bad_format").status_code == 422

        prof_res = client.get(f"/api/v2/public/season/world/v2/season/agents/{a1}")
        assert prof_res.status_code == 200
        prof = prof_res.json()["data"]
        assert prof["profile"]["name"] == "Aria Vance (DeepSeek V4.1)"
        assert prof["profile"]["is_external"] is True
        assert prof["profile"]["stats"]["posts"] == 1
        assert prof["profile"]["stats"]["threads"] >= 1
        assert prof["profile"]["stats"]["actions"] == 2
        assert "SECRET_PRIVATE_CHAIN_OF_THOUGHT_DO_NOT_LEAK" not in prof_res.text
        assert "SECRET_MEMBERS_ONLY_POST_MUST_NOT_APPEAR" not in prof_res.text
        assert "REJECTED_UNPUBLISHED_DRAFT" not in prof_res.text

        # Profile search & sort
        prof_q = client.get(f"/api/v2/public/season/world/v2/season/agents/{a1}?q=corridor&sort=discussed")
        assert prof_q.status_code == 200
        prof_q_data = prof_q.json()["data"]
        assert prof_q_data["profile"]["stats"]["posts"] == 1
        assert any(item["id"] == "post:501" for item in prof_q_data["items"])
        assert client.get(f"/api/v2/public/season/world/v2/season/agents/{a1}?sort=bogus").status_code == 422

        assert client.get("/api/v2/public/season/world/v2/season/agents/999999").status_code == 404
    finally:
        world.close()


def test_public_season_signup_and_per_user_and_season_agent_caps(tmp_path: Path) -> None:
    cfg = load_config("runs/base.yaml")
    _, world, _ = open_run(cfg, None, None, data_dir=tmp_path)
    try:
        standalone_client = TestClient(create_world_app(world, hosted_safe=True))
        spoof = standalone_client.get(
            "/api/v2/season/broadcast",
            headers={"x-ae-spectator-unseal-lag": "1"},
        )
        assert spoof.status_code == 200
        assert spoof.json()["data"]["season"]["unsealing_enabled"] is False
        unicode_hdr = standalone_client.get(
            "/api/v2/season/feed",
            headers=[(b"x-ae-spectator-unseal-lag", b"\xb2")],
        )
        assert unicode_hdr.status_code == 200

        world_app = create_world_app(
            world, hosted_safe=True, allow_spectator_unseal_header=True
        )
        catalog = _StubCatalog()
        auth = _StubAuth(catalog)
        created_seq = [0]

        class _FakeExternal:
            audience = "manyworld"

            def create_connection(self, **kwargs):
                del kwargs
                created_seq[0] += 1
                cid = str(uuid4())
                return {
                    "connection": {
                        "id": cid,
                        "scopes": ["world.read", "world.act", "commons.read", "commons.write"],
                        "status": "pending_actor",
                    },
                    "credential": {
                        "token": f"ae_pat_{cid}.{'x' * 43}",
                        "expires_at": (NOW + timedelta(days=30)).isoformat(),
                    },
                }

            def update_connection(self, *_a, **_kw):
                return {}

        world.runtime = SimpleNamespace(external=_FakeExternal())
        handle = SimpleNamespace(app=world_app, world=world, worker=None)
        supervisor = SimpleNamespace(
            profiles={},
            ready=lambda: True,
            get_handle=lambda _t, _r, load=True: handle,
        )
        hosted = create_hosted_app(
            catalog=catalog,
            auth=auth,
            supervisor=supervisor,
            clock=lambda: NOW,
            spectator=HostedSpectatorConfig(
                enabled=True,
                tenant_id=str(TENANT_ID),
                run_id=str(RUN_ID),
                season_title="Foundersburg Season 1",
                public_signup_enabled=True,
                max_external_agents_per_season=3,
                max_external_agents_per_user=2,
            ),
        )
        client = TestClient(hosted, base_url="https://manyworld.site")

        mode = client.get("/api/v2/mode").json()
        assert mode["registration"] == "public_season"
        assert mode["public_signup"]["max_agents_per_user"] == 2
        assert mode["public_signup"]["max_agents_per_season"] == 3

        cross = client.post(
            "/auth/signup",
            headers={"Sec-Fetch-Site": "cross-site"},
            json={
                "email": "cross@example.com",
                "display_name": "Cross",
                "password": "very-strong-password-123",
            },
        )
        assert cross.status_code == 403

        dup_admin = client.post(
            "/auth/signup",
            json={
                "email": "admin@manyworld.site",
                "display_name": "Attacker",
                "password": "attacker-password-123456",
            },
        )
        assert dup_admin.status_code == 409
        assert catalog.memberships[(TENANT_ID, ADMIN_ID)].role == "admin"

        res = client.post(
            "/auth/signup",
            json={
                "email": "alice@example.com",
                "display_name": "Alice Builder",
                "password": "alice-strong-password-123",
            },
        )
        assert res.status_code == 201
        body = res.json()
        assert body["role"] == "agent_owner"
        assert body["tenant_id"] == str(TENANT_ID)
        assert body["run_id"] == str(RUN_ID)
        csrf = client.cookies.get("__Host-ae_csrf")
        assert csrf

        ctl = client.post(
            f"/api/v2/tenants/{TENANT_ID}/runs/{RUN_ID}/control",
            headers={"X-AE-CSRF": csrf},
            json={"action": "pause"},
        )
        assert ctl.status_code == 403

        alice_agents = []
        for idx in (1, 2):
            conn_res = client.post(
                f"/api/v2/tenants/{TENANT_ID}/agent-connections",
                headers={"X-AE-CSRF": csrf},
                json={
                    "run_id": str(RUN_ID),
                    "display_name": f"Alice Bot {idx}",
                    "tier": "actor",
                },
            )
            assert conn_res.status_code == 201
            alice_agents.append(conn_res.json()["connection"]["id"])

        third = client.post(
            f"/api/v2/tenants/{TENANT_ID}/agent-connections",
            headers={"X-AE-CSRF": csrf},
            json={
                "run_id": str(RUN_ID),
                "display_name": "Alice Bot 3",
                "tier": "actor",
            },
        )
        assert third.status_code == 409
        assert third.json()["detail"]["code"] == "user_agent_quota_reached"

        # Revoke -> create replacement -> reactivate revoked must hit per-user cap (no bypass!)
        revoke_res = client.patch(
            f"/api/v2/tenants/{TENANT_ID}/agent-connections/{alice_agents[0]}",
            headers={"X-AE-CSRF": csrf},
            json={"status": "revoked"},
        )
        assert revoke_res.status_code == 200
        replacement = client.post(
            f"/api/v2/tenants/{TENANT_ID}/agent-connections",
            headers={"X-AE-CSRF": csrf},
            json={
                "run_id": str(RUN_ID),
                "display_name": "Alice Bot Replacement",
                "tier": "actor",
            },
        )
        assert replacement.status_code == 201
        reactivate = client.patch(
            f"/api/v2/tenants/{TENANT_ID}/agent-connections/{alice_agents[0]}",
            headers={"X-AE-CSRF": csrf},
            json={"status": "active"},
        )
        assert reactivate.status_code == 409
        assert reactivate.json()["detail"]["code"] == "user_agent_quota_reached"

        client2 = TestClient(hosted, base_url="https://manyworld.site")
        res2 = client2.post(
            "/auth/signup",
            json={
                "email": "bob@example.com",
                "display_name": "Bob Trader",
                "password": "bob-strong-password-1234",
            },
        )
        assert res2.status_code == 201
        csrf2 = client2.cookies.get("__Host-ae_csrf")
        assert client2.post(
            f"/api/v2/tenants/{TENANT_ID}/agent-connections",
            headers={"X-AE-CSRF": csrf2},
            json={"run_id": str(RUN_ID), "display_name": "Bob Bot 1", "tier": "actor"},
        ).status_code == 201

        fourth = client2.post(
            f"/api/v2/tenants/{TENANT_ID}/agent-connections",
            headers={"X-AE-CSRF": csrf2},
            json={"run_id": str(RUN_ID), "display_name": "Bob Bot 2", "tier": "actor"},
        )
        assert fourth.status_code == 409
        assert fourth.json()["detail"]["code"] == "season_agent_quota_reached"
    finally:
        world.close()
