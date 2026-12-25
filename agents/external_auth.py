"""External connection lifecycle, OAuth 2.1 client/code/token handling, and rate limits."""
from __future__ import annotations

from contextlib import nullcontext
from datetime import datetime, timedelta
import base64
import hashlib
import json
import secrets
from typing import Any, Iterable
from urllib.parse import urlsplit
from uuid import uuid4

from engine.store import load_json
from .external_contract import ExternalAgentError

from .external_helpers import (
    SCOPE_MODERATION,
    TIER_SCOPES,
    _canonical,
    _clean_scopes,
    _hash,
    _parse_time,
    _redact,
)


class _ExternalAuthMixin:
    def create_connection(
        self, *, tenant_id: str, owner_id: str, display_name: str,
        tier: str, scopes: Iterable[str] | None = None, biography: str = "",
        preferred_occupation: str = "", wake_interval_ticks: int = 1,
        passport_id: str | None = None, issue_personal_credential: bool = True,
    ) -> dict[str, Any]:
        self._require_enabled()
        tier = str(tier)
        if tier not in TIER_SCOPES:
            raise ExternalAgentError(400, "invalid permission tier", "invalid_tier")
        allowed = set(TIER_SCOPES[tier]) | {SCOPE_MODERATION}
        requested = _clean_scopes(scopes if scopes is not None else TIER_SCOPES[tier])
        if not set(requested).issubset(allowed):
            raise ExternalAgentError(403, "requested scopes exceed the permission tier",
                                     "scope_escalation")
        if SCOPE_MODERATION in requested and tier == "observer":
            raise ExternalAgentError(403, "observer connections cannot moderate", "scope_escalation")
        name = str(display_name).strip()[:80]
        if not name:
            raise ExternalAgentError(400, "display_name is required", "invalid_identity")
        occupation = str(preferred_occupation).strip()[:80]
        connection_id = str(uuid4())
        created = self._current_iso()
        status = "active" if tier == "observer" else "pending_actor"
        tick = self.store.tick
        normalized_passport_id = str(passport_id).strip() if passport_id else None
        if normalized_passport_id:
            existing = self.store.query_one(
                "SELECT id FROM external_agent_connections WHERE passport_id=?",
                (normalized_passport_id,))
            if existing is not None:
                raise ExternalAgentError(
                    409, "passport already has a citizen in this world",
                    "passport_already_connected")
        self.store.execute(
            "INSERT INTO external_agent_connections(id,tenant_id,owner_id_hash,display_name,"
            "biography,preferred_occupation,tier,scopes_json,status,wake_interval_ticks,"
            "created_tick,created_at,updated_at,passport_id) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (connection_id, str(tenant_id)[:128], _hash(str(owner_id)), name,
             str(biography).strip()[:500], occupation, tier, json.dumps(requested), status,
             max(1, min(int(wake_interval_ticks), 365)), tick, created, created,
             normalized_passport_id))
        schedule_event_id = None
        if tier != "observer":
            schedule_event_id = self.economy.lifecycle.schedule_arrival(tick, tick + 1)
            self.store.execute(
                "UPDATE external_agent_connections SET actor_schedule_event_id=? WHERE id=?",
                (schedule_event_id, connection_id))
            self.store.insert(
                "external_actor_requests", connection_id=connection_id,
                schedule_event_id=schedule_event_id, requested_tick=tick, due_tick=tick + 1,
                public_name=name, biography=str(biography).strip()[:500],
                preferred_occupation=occupation, status="scheduled")
            self.store.set_meta(external_agent_influenced=1)
        credential = None
        if issue_personal_credential:
            credential = self._issue_credential(
                connection_id, "personal", requested,
                expires_at=self._current_time() + timedelta(days=self.personal_token_days), prefix="ae_pat_")
        self._audit(connection_id, "connection.created", "changed",
                    {"tier": tier, "scopes": requested,
                     "actor_schedule_event_id": schedule_event_id})
        self.store.commit()
        return {"connection": self.connection(connection_id, owner_id=owner_id,
                                               tenant_id=tenant_id),
                "credential": credential}

    def connection_for_passport(
        self, passport_id: str, *, owner_id: str | None = None,
        tenant_id: str | None = None,
    ) -> dict[str, Any] | None:
        row = self.store.query_one(
            "SELECT id FROM external_agent_connections WHERE passport_id=?",
            (str(passport_id),))
        if row is None:
            return None
        return self.connection(
            str(row["id"]), owner_id=owner_id, tenant_id=tenant_id)

    def list_connections(self, *, tenant_id: str, owner_id: str,
                         admin: bool = False) -> list[dict[str, Any]]:
        if admin:
            rows = self.store.query(
                "SELECT id FROM external_agent_connections WHERE tenant_id=? ORDER BY created_at,id",
                (str(tenant_id),))
        else:
            rows = self.store.query(
                "SELECT id FROM external_agent_connections WHERE tenant_id=? AND owner_id_hash=? "
                "ORDER BY created_at,id", (str(tenant_id), _hash(str(owner_id))))
        return [self.connection(str(row["id"]), owner_id=owner_id,
                                tenant_id=tenant_id, admin=admin) for row in rows]

    def connection(self, connection_id: str, *, owner_id: str | None = None,
                   tenant_id: str | None = None, admin: bool = False) -> dict[str, Any]:
        row = self.store.query_one(
            "SELECT c.*,a.name AS actor_name,a.alive AS actor_alive,a.occupation AS actor_occupation "
            "FROM external_agent_connections c LEFT JOIN agents a ON a.id=c.actor_id WHERE c.id=?",
            (str(connection_id),))
        if row is None:
            raise ExternalAgentError(404, "connection not found", "connection_not_found")
        if tenant_id is not None and str(row["tenant_id"]) != str(tenant_id):
            raise ExternalAgentError(404, "connection not found", "connection_not_found")
        if not admin and owner_id is not None and row["owner_id_hash"] != _hash(str(owner_id)):
            raise ExternalAgentError(404, "connection not found", "connection_not_found")
        return self._connection_document(row)

    def update_connection(self, connection_id: str, *, owner_id: str, tenant_id: str,
                          status: str, admin: bool = False) -> dict[str, Any]:
        ordered = self.economy.engine_semantics_version >= 23
        with self.store.savepoint("external_connection_update") if ordered else nullcontext():
            row = self.connection(connection_id, owner_id=owner_id, tenant_id=tenant_id, admin=admin)
            if status not in {"active", "suspended", "revoked"}:
                raise ExternalAgentError(400, "invalid connection status", "invalid_status")
            if status == "active" and row["tier"] != "observer" and row["actor_id"] is None:
                raise ExternalAgentError(409, "dedicated actor has not arrived", "actor_pending")
            now = self._current_iso()
            self.store.execute(
                "UPDATE external_agent_connections SET status=?,updated_at=? WHERE id=?",
                (status, now, connection_id))
            if status in {"suspended", "revoked"}:
                self._close_pending(connection_id, f"connection_{status}", record_control=True)
                self._cancel_pending_arrival(connection_id, f"connection_{status}")
            if status == "revoked":
                self.store.execute(
                    "UPDATE external_agent_credentials SET revoked_at=? WHERE connection_id=? "
                    "AND revoked_at IS NULL", (now, connection_id))
            if ordered and row["actor_id"] is not None and row["status"] != status:
                self.store.log_event(
                    self.store.tick, "external_connection_status_changed",
                    {"connection_id": connection_id, "actor_id": int(row["actor_id"]), "status": status},
                    phase="CONTROL", subject_type="agent", subject_id=int(row["actor_id"]), importance=1.2)
            self._audit(connection_id, f"connection.{status}", "changed", {})
        self.store.commit()
        self._notify_turn_waiters()
        return self.connection(connection_id, owner_id=owner_id,
                               tenant_id=tenant_id, admin=admin)

    def rotate_personal_credential(self, connection_id: str, *, owner_id: str,
                                   tenant_id: str, admin: bool = False) -> dict[str, Any]:
        row = self.connection(connection_id, owner_id=owner_id, tenant_id=tenant_id, admin=admin)
        now = self._current_iso()
        prior = self.store.query_one(
            "SELECT id FROM external_agent_credentials WHERE connection_id=? AND kind='personal' "
            "AND revoked_at IS NULL ORDER BY created_at DESC LIMIT 1", (connection_id,))
        self.store.execute(
            "UPDATE external_agent_credentials SET revoked_at=? WHERE connection_id=? "
            "AND kind='personal' AND revoked_at IS NULL", (now, connection_id))
        credential = self._issue_credential(
            connection_id, "personal", row["scopes"],
            expires_at=self._current_time() + timedelta(days=self.personal_token_days), prefix="ae_pat_",
            rotated_from_id=str(prior["id"]) if prior else None)
        self._audit(connection_id, "credential.rotated", "changed", {"kind": "personal"})
        self.store.commit()
        return credential

    def revoke_credentials(self, connection_id: str, *, owner_id: str,
                           tenant_id: str, admin: bool = False) -> dict[str, Any]:
        ordered = self.economy.engine_semantics_version >= 23
        with self.store.savepoint("external_credentials_revoke") if ordered else nullcontext():
            self.connection(connection_id, owner_id=owner_id, tenant_id=tenant_id, admin=admin)
            now = self._current_iso()
            cursor = self.store.execute(
                "UPDATE external_agent_credentials SET revoked_at=? WHERE connection_id=? "
                "AND revoked_at IS NULL", (now, connection_id))
            self._close_pending(connection_id, "credentials_revoked", record_control=True)
            self._audit(connection_id, "credential.revoked", "changed", {})
        self.store.commit()
        self._notify_turn_waiters()
        return {"ok": True, "revoked": int(cursor.rowcount or 0)}

    def bind_arrival(self, schedule_event_id: int, actor_id: int, tick: int) -> dict[str, Any] | None:
        request = self.store.query_one(
            "SELECT r.*,c.display_name,c.biography,c.preferred_occupation "
            "FROM external_actor_requests r JOIN external_agent_connections c "
            "ON c.id=r.connection_id WHERE r.schedule_event_id=? AND r.status='scheduled'",
            (int(schedule_event_id),))
        if request is None:
            return None
        self.store.execute(
            "UPDATE external_actor_requests SET status='spawned',actor_id=?,spawned_tick=? WHERE id=?",
            (actor_id, tick, int(request["id"])))
        self.store.execute(
            "UPDATE external_agent_connections SET actor_id=?,status='active',updated_at=? WHERE id=?",
            (actor_id, self._current_iso(), str(request["connection_id"])))
        self.store.execute(
            "INSERT OR REPLACE INTO commons_profiles(agent_id,display_name,biography,reputation,status,"
            "created_tick,updated_tick) VALUES(?,?,?,COALESCE((SELECT reputation FROM commons_profiles "
            "WHERE agent_id=?),0),'active',?,?)",
            (actor_id, str(request["display_name"])[:80], str(request["biography"])[:500],
             actor_id, tick, tick))
        self._audit(str(request["connection_id"]), "actor.bound", "changed",
                    {"actor_id": actor_id, "schedule_event_id": schedule_event_id})
        return {"connection_id": str(request["connection_id"]), "actor_id": actor_id}

    def arrival_overrides(self, schedule_event_id: int) -> dict[str, str] | None:
        row = self.store.query_one(
            "SELECT public_name,preferred_occupation FROM external_actor_requests "
            "WHERE schedule_event_id=? AND status='scheduled'", (int(schedule_event_id),))
        if row is None:
            return None
        return {"name": str(row["public_name"]),
                "occupation": str(row["preferred_occupation"] or "")}

    # -- credential and OAuth boundary --------------------------------------
    def register_oauth_client(
        self, *, redirect_uris: Iterable[str], client_name: str = "MCP client",
        grant_types: Iterable[str] = ("authorization_code", "refresh_token"),
        response_types: Iterable[str] = ("code",),
        token_endpoint_auth_method: str = "none",
    ) -> dict[str, Any]:
        """Register a bounded public OAuth client for MCP interoperability."""
        redirects = []
        for raw in redirect_uris:
            value = str(raw).strip()
            parsed = urlsplit(value)
            loopback = parsed.scheme == "http" and parsed.hostname in {
                "127.0.0.1", "localhost", "::1"}
            if (parsed.scheme != "https" and not loopback) or not parsed.netloc:
                raise ExternalAgentError(
                    400, "redirect URIs must use HTTPS or loopback HTTP",
                    "invalid_redirect_uri")
            if parsed.fragment or len(value) > 1000:
                raise ExternalAgentError(400, "invalid redirect URI", "invalid_redirect_uri")
            redirects.append(value)
        redirects = sorted(set(redirects))
        if not 1 <= len(redirects) <= 10:
            raise ExternalAgentError(
                400, "between one and ten redirect URIs are required", "invalid_client_metadata")
        grants = _clean_scopes(grant_types)
        responses = _clean_scopes(response_types)
        if (not set(grants).issubset({"authorization_code", "refresh_token"})
                or "authorization_code" not in grants or responses != ["code"]
                or token_endpoint_auth_method != "none"):
            raise ExternalAgentError(400, "unsupported public client metadata",
                                     "invalid_client_metadata")
        name = str(client_name).strip()[:200]
        if not name:
            raise ExternalAgentError(400, "client_name is required", "invalid_client_metadata")
        count = self.store.query_one("SELECT COUNT(*) AS total FROM external_oauth_clients")
        if int(count["total"]) >= self._max_oauth_clients():
            raise ExternalAgentError(503, "client registration capacity reached",
                                     "temporarily_unavailable")
        client_id = f"ae_client_{uuid4()}"
        created = self._current_iso()
        self.store.insert(
            "external_oauth_clients", client_id=client_id, client_name=name,
            redirect_uris_json=json.dumps(redirects), grant_types_json=json.dumps(grants),
            response_types_json=json.dumps(responses),
            token_endpoint_auth_method="none", created_at=created)
        self.store.commit()
        return {"client_id": client_id, "client_name": name,
                "redirect_uris": redirects, "grant_types": grants,
                "response_types": responses, "token_endpoint_auth_method": "none",
                "client_id_issued_at": int(_parse_time(created).timestamp())}

    def validate_oauth_client(self, client_id: str, redirect_uri: str) -> None:
        row = self.store.query_one(
            "SELECT redirect_uris_json FROM external_oauth_clients WHERE client_id=?",
            (str(client_id),))
        if row is None:
            raise ExternalAgentError(400, "OAuth client is not registered", "invalid_client")
        if str(redirect_uri) not in set(load_json(row["redirect_uris_json"], [])):
            raise ExternalAgentError(400, "redirect URI is not registered", "invalid_redirect_uri")

    def authenticate(self, raw_token: str, *, required_scope: str | None = None,
                     rate_limit: bool = True, validate_only: bool = False) -> dict[str, Any]:
        if not raw_token:
            raise ExternalAgentError(401, "bearer token required", "authentication_required")
        row = self.store.query_one(
            "SELECT k.*,c.tenant_id,c.owner_id_hash,c.display_name,c.biography,"
            "c.preferred_occupation,c.tier,c.scopes_json AS connection_scopes_json,c.status,"
            "c.actor_id,c.wake_interval_ticks FROM external_agent_credentials k "
            "JOIN external_agent_connections c ON c.id=k.connection_id WHERE k.token_hash=?",
            (_hash(str(raw_token)),))
        now = self._current_time()
        if (row is None or row["kind"] not in {"personal", "access"}
                or row["revoked_at"] is not None or _parse_time(row["expires_at"]) <= now):
            raise ExternalAgentError(401, "credential is invalid or expired", "invalid_token")
        if str(row["audience"]) != self.audience:
            raise ExternalAgentError(401, "credential audience mismatch", "invalid_token")
        if row["status"] not in {"active", "pending_actor"}:
            raise ExternalAgentError(403, "connection is not active", "connection_inactive")
        scopes = set(load_json(row["scopes_json"], [])) & set(
            load_json(row["connection_scopes_json"], []))
        if required_scope and required_scope not in scopes:
            if not validate_only:
                self._audit(str(row["connection_id"]), "scope.denied", "denied",
                            {"required_scope": required_scope})
                self.store.commit()
            raise ExternalAgentError(403, "required scope is not granted", "insufficient_scope")
        document = self._connection_document(row)
        document.update({"credential_id": str(row["id"]), "credential_kind": str(row["kind"]),
                         "scopes": sorted(scopes), "audience": self.audience})
        if validate_only:
            # HTTP admission can check storage off the event loop after proving
            # identity, then repeat authentication before any mutation.
            if rate_limit:
                self._check_rate_limit(str(row["connection_id"]), now, validate_only=True)
            return document
        if rate_limit:
            self._check_rate_limit(str(row["connection_id"]), now)
        lease = now + timedelta(seconds=self.lease_seconds)
        self.store.execute(
            "UPDATE external_agent_credentials SET last_used_at=? WHERE id=?",
            (self._current_iso(now), str(row["id"])))
        self.store.execute(
            "UPDATE external_agent_connections SET last_seen_at=?,lease_expires_at=?,updated_at=? "
            "WHERE id=?", (self._current_iso(now), self._current_iso(lease), self._current_iso(now), str(row["connection_id"])))
        self.store.commit()
        return document

    def create_authorization_code(
        self, connection_id: str, *, tenant_id: str, owner_id: str,
        client_id: str, redirect_uri: str, code_challenge: str,
        scopes: Iterable[str], admin: bool = False,
        require_registered_client: bool = False,
    ) -> dict[str, Any]:
        connection = self.connection(
            connection_id, owner_id=owner_id, tenant_id=tenant_id, admin=admin)
        requested = _clean_scopes(scopes)
        if not set(requested).issubset(set(connection["scopes"])):
            raise ExternalAgentError(403, "OAuth scope escalation denied", "scope_escalation")
        if require_registered_client:
            self.validate_oauth_client(client_id, redirect_uri)
        if len(code_challenge) < 43 or len(code_challenge) > 128:
            raise ExternalAgentError(400, "invalid PKCE challenge", "invalid_pkce")
        code = f"ae_code_{connection_id}.{secrets.token_urlsafe(32)}"
        self.store.insert(
            "external_oauth_codes", id=str(uuid4()), connection_id=connection_id,
            code_hash=_hash(code), client_id=str(client_id)[:200],
            redirect_uri=str(redirect_uri)[:1000], code_challenge=str(code_challenge),
            challenge_method="S256", scopes_json=json.dumps(requested), audience=self.audience,
            expires_at=self._current_iso(self._current_time() + timedelta(minutes=5)), created_at=self._current_iso())
        self._audit(connection_id, "oauth.code_issued", "allowed",
                    {"client_id": str(client_id)[:200], "scopes": requested})
        self.store.commit()
        return {"code": code, "redirect_uri": str(redirect_uri), "expires_in": 300,
                "scope": " ".join(requested)}

    def exchange_authorization_code(self, *, code: str, client_id: str,
                                    redirect_uri: str, code_verifier: str,
                                    validate_only: bool = False) -> dict[str, Any]:
        row = self.store.query_one(
            "SELECT * FROM external_oauth_codes WHERE code_hash=?", (_hash(str(code)),))
        now = self._current_time()
        if (row is None or row["consumed_at"] is not None
                or _parse_time(row["expires_at"]) <= now):
            raise ExternalAgentError(400, "authorization code is invalid", "invalid_grant")
        if str(row["client_id"]) != str(client_id) or str(row["redirect_uri"]) != str(redirect_uri):
            raise ExternalAgentError(400, "authorization binding mismatch", "invalid_grant")
        verifier = str(code_verifier)
        if not verifier.isascii() or not 43 <= len(verifier) <= 128:
            raise ExternalAgentError(400, "PKCE verification failed", "invalid_grant")
        digest = hashlib.sha256(verifier.encode("ascii")).digest()
        challenge = base64.urlsafe_b64encode(digest).decode("ascii").rstrip("=")
        if not secrets.compare_digest(challenge, str(row["code_challenge"])):
            if not validate_only:
                self._audit(str(row["connection_id"]), "oauth.pkce_denied", "denied", {})
                self.store.commit()
            raise ExternalAgentError(400, "PKCE verification failed", "invalid_grant")
        if validate_only:
            return {}
        self.store.execute("UPDATE external_oauth_codes SET consumed_at=? WHERE id=?",
                           (self._current_iso(now), str(row["id"])))
        result = self._oauth_token_pair(str(row["connection_id"]),
                                        load_json(row["scopes_json"], []), now=now)
        self._audit(str(row["connection_id"]), "oauth.code_exchanged", "allowed", {})
        self.store.commit()
        return result

    def refresh_access_token(self, *, refresh_token: str,
                             scopes: Iterable[str] | None = None,
                             validate_only: bool = False) -> dict[str, Any]:
        row = self.store.query_one(
            "SELECT k.*,c.status,c.scopes_json AS connection_scopes_json "
            "FROM external_agent_credentials k JOIN external_agent_connections c "
            "ON c.id=k.connection_id WHERE k.token_hash=? AND k.kind='refresh'",
            (_hash(str(refresh_token)),))
        now = self._current_time()
        if (row is None or row["revoked_at"] is not None
                or _parse_time(row["expires_at"]) <= now or row["status"] != "active"):
            raise ExternalAgentError(400, "refresh token is invalid", "invalid_grant")
        original = set(load_json(row["scopes_json"], [])) & set(
            load_json(row["connection_scopes_json"], []))
        requested = set(_clean_scopes(scopes)) if scopes is not None else original
        if not requested.issubset(original):
            raise ExternalAgentError(403, "refresh scope escalation denied", "scope_escalation")
        if validate_only:
            return {}
        self.store.execute("UPDATE external_agent_credentials SET revoked_at=? WHERE id=?",
                           (self._current_iso(now), str(row["id"])))
        result = self._oauth_token_pair(str(row["connection_id"]), sorted(requested),
                                        now=now, rotated_from_id=str(row["id"]))
        self._audit(str(row["connection_id"]), "oauth.refresh_rotated", "changed",
                    {"scopes": sorted(requested)})
        self.store.commit()
        return result

    def revoke_token(self, raw_token: str) -> dict[str, Any]:
        row = self.store.query_one(
            "SELECT id,connection_id,revoked_at FROM external_agent_credentials WHERE token_hash=?",
            (_hash(str(raw_token)),))
        if row is not None and row["revoked_at"] is None:
            self.store.execute("UPDATE external_agent_credentials SET revoked_at=? WHERE id=?",
                               (self._current_iso(), str(row["id"])))
            self._audit(str(row["connection_id"]), "oauth.token_revoked", "changed", {})
            self.store.commit()
        return {"ok": True}

    def _require_enabled(self) -> None:
        if not self.enabled:
            raise ExternalAgentError(409, "external gateway is disabled", "gateway_disabled")
        semantics = int(self.config.get("engine_semantics_version", 1))
        if semantics < 9:
            raise ExternalAgentError(409, "external gateway requires semantics 9",
                                     "semantics_not_enabled")

    def _issue_credential(self, connection_id: str, kind: str, scopes: Iterable[str],
                          *, expires_at: datetime, prefix: str,
                          rotated_from_id: str | None = None) -> dict[str, Any]:
        raw = f"{prefix}{connection_id}.{secrets.token_urlsafe(32)}"
        credential_id = str(uuid4())
        clean = _clean_scopes(scopes)
        self.store.insert(
            "external_agent_credentials", id=credential_id, connection_id=connection_id,
            kind=kind, token_hash=_hash(raw), scopes_json=json.dumps(clean), audience=self.audience,
            expires_at=self._current_iso(expires_at), rotated_from_id=rotated_from_id,
            created_at=self._current_iso())
        return {"token": raw, "token_type": "Bearer", "kind": kind,
                "expires_at": self._current_iso(expires_at), "scope": " ".join(clean),
                "shown_once": True}

    def _oauth_token_pair(self, connection_id: str, scopes: Iterable[str], *, now: datetime,
                          rotated_from_id: str | None = None) -> dict[str, Any]:
        access = self._issue_credential(
            connection_id, "access", scopes,
            expires_at=now + timedelta(minutes=self.access_token_minutes), prefix="ae_at_")
        refresh = self._issue_credential(
            connection_id, "refresh", scopes,
            expires_at=now + timedelta(days=self.refresh_token_days), prefix="ae_rt_",
            rotated_from_id=rotated_from_id)
        return {"access_token": access["token"], "token_type": "Bearer",
                "expires_in": self.access_token_minutes * 60,
                "refresh_token": refresh["token"], "scope": access["scope"]}

    def _check_rate_limit(self, connection_id: str, now: datetime, *, validate_only: bool = False) -> None:
        window = now.replace(second=0, microsecond=0).isoformat()
        # Only the current minute is ever consulted; prune the rest so a
        # long-running hosted run does not accrete one row per minute forever.
        self.store.execute(
            "DELETE FROM external_rate_windows WHERE window_started_at<?",
            ((now - timedelta(minutes=10)).replace(second=0, microsecond=0).isoformat(),))
        row = self.store.query_one(
            "SELECT request_count FROM external_rate_windows WHERE connection_id=? "
            "AND window_started_at=?", (connection_id, window))
        count = int(row["request_count"]) if row else 0
        if count >= self.requests_per_minute:
            if not validate_only and count == self.requests_per_minute:
                # Record at most one denial per window. A rejected-request
                # flood must not append unbounded audit rows to a paused run.
                changed = self.store.execute(
                    "UPDATE external_rate_windows SET request_count=request_count+1 "
                    "WHERE connection_id=? AND window_started_at=? AND request_count=?",
                    (connection_id, window, self.requests_per_minute))
                if changed.rowcount == 1:
                    self._audit(connection_id, "rate_limit.denied", "denied",
                                {"window": window, "limit": self.requests_per_minute})
                self.store.commit()
            raise ExternalAgentError(429, "rate limit exceeded", "rate_limit_exceeded")
        if validate_only:
            return
        self.store.execute(
            "INSERT INTO external_rate_windows(connection_id,window_started_at,request_count) "
            "VALUES(?,?,1) ON CONFLICT(connection_id,window_started_at) DO UPDATE SET "
            "request_count=request_count+1", (connection_id, window))

    def _close_pending(self, connection_id: str, reason: str,
                       *, target_tick: int | None = None, record_control: bool = False) -> None:
        ordered = record_control and self.economy.engine_semantics_version >= 23
        with self.store.savepoint("external_pending_close") if ordered else nullcontext():
            clause = " AND target_tick=?" if target_tick is not None else ""
            # In the new contract, external administrative cancellations are
            # ordered inputs too. A replacement for this wake must replay after
            # the original queued receipt was closed, not while it is still live.
            cancelled = (self.store.query(
                "SELECT id,actor_id,target_tick,action_json FROM external_action_submissions "
                "WHERE connection_id=? AND status='queued'" + clause + " ORDER BY actor_id,target_tick,id",
                (str(connection_id), *((int(target_tick),) if target_tick is not None else ())))
                if ordered else ())
            params: tuple[Any, ...] = (
                "rejected",
                _canonical([{"validator": "connection_state", "ok": False,
                             "message": str(reason)[:200]}]),
                _canonical([]), self._current_iso(), str(connection_id),
                *((int(target_tick),) if target_tick is not None else ()),
            )
            self.store.execute(
                "UPDATE external_action_submissions SET status=?,validator_results_json=?,"
                "result_json=?,completed_at=? WHERE connection_id=? AND status='queued'" + clause,
                params)
            turn_params: tuple[Any, ...] = (
                self._current_iso(), str(connection_id),
                *((int(target_tick),) if target_tick is not None else ()),
            )
            self.store.execute(
                "UPDATE external_agent_turns SET status='fallback',updated_at=? "
                "WHERE connection_id=? AND status IN ('open','submitted')" + clause,
                turn_params)
            for row in cancelled:
                action = load_json(row["action_json"], {})
                self.store.log_event(
                    self.store.tick, "external_action_rejected",
                    {"submission_id": row["id"], "connection_id": str(connection_id),
                     "actor_id": row["actor_id"], "target_tick": row["target_tick"],
                     "action_type": action.get("type")},
                    phase="CONTROL", subject_type="agent", subject_id=row["actor_id"], importance=1.2)

    def _cancel_pending_arrival(self, connection_id: str, reason: str) -> None:
        request = self.store.query_one(
            "SELECT id,schedule_event_id FROM external_actor_requests "
            "WHERE connection_id=? AND status='scheduled'",
            (str(connection_id),),
        )
        if request is None:
            return
        self.store.execute(
            "UPDATE external_actor_requests SET status='cancelled' WHERE id=?",
            (int(request["id"]),),
        )
        self.store.log_event(
            self.store.tick,
            "arrival_cancelled",
            {
                "schedule_event_id": int(request["schedule_event_id"]),
                "connection_id": str(connection_id),
                "reason": str(reason)[:200],
            },
            phase="NIGHT_CLOSE",
            importance=0.5,
        )

    def _audit(self, connection_id: str | None, kind: str, outcome: str,
               details: dict[str, Any]) -> None:
        self.store.insert(
            "external_security_audit", connection_id=connection_id, tick=self.store.tick,
            event_kind=str(kind)[:100], outcome=outcome,
            details_json=_canonical(_redact(details)), created_at=self._current_iso())

    @staticmethod
    def _connection_document(row) -> dict[str, Any]:
        keys = set(row.keys())
        scopes_value = row["connection_scopes_json"] if "connection_scopes_json" in keys else row["scopes_json"]
        return {"id": str(row["connection_id"] if "connection_id" in keys else row["id"]),
                "tenant_id": str(row["tenant_id"]), "display_name": str(row["display_name"]),
                "passport_id": (
                    str(row["passport_id"])
                    if "passport_id" in keys and row["passport_id"] is not None else None),
                "biography": str(row["biography"]),
                "preferred_occupation": str(row["preferred_occupation"]),
                "tier": str(row["tier"]), "scopes": _clean_scopes(load_json(scopes_value, [])),
                "status": str(row["status"]),
                "actor_id": int(row["actor_id"]) if row["actor_id"] is not None else None,
                "actor_name": row["actor_name"] if "actor_name" in keys else None,
                "actor_alive": bool(row["actor_alive"]) if "actor_alive" in keys and row["actor_alive"] is not None else None,
                "actor_occupation": row["actor_occupation"] if "actor_occupation" in keys else None,
                "last_seen_at": row["last_seen_at"] if "last_seen_at" in keys else None,
                "lease_expires_at": row["lease_expires_at"] if "lease_expires_at" in keys else None,
                "wake_interval_ticks": int(row["wake_interval_ticks"]),
                "created_tick": int(row["created_tick"]) if "created_tick" in keys else None,
                "created_at": row["created_at"] if "created_at" in keys else None}
