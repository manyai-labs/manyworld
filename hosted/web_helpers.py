"""Shared security, sanitization, metrics, and runtime context helpers for hosted HTTP routes."""
from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from dataclasses import asdict, is_dataclass
from datetime import datetime, timezone
from enum import Enum
import inspect
import json
import logging
import re
from typing import Any, AsyncIterator, Callable, Mapping
from urllib.parse import urlsplit
from uuid import UUID

import httpx
from fastapi import FastAPI, HTTPException, Request, WebSocket
from prometheus_client import CollectorRegistry

from agents.external_contract import hash_external_credential
from engine.storage_policy import StorageBudgetExceeded
from hosted.auth import AuthFailure
from hosted.metrics import _HostedMetrics
from hosted.schemas import Principal, TenantAuthService
from hosted.security import (
    CSRF_COOKIE_NAME,
    SESSION_COOKIE_NAME,
    SecurityValidationError,
    parse_opaque_token,
)
from hosted.worker_client import WorkerResponseTooLarge
from observability import get_logger, log_event as operational_log
from server.request_limits import RequestBodyLimitMiddleware, same_origin


# One policy string so a route that must relax a directive (the OAuth consent
# redirect) can derive from it instead of drifting from the middleware.
POLICY_CONTENT_SECURITY = (
    "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
    "connect-src 'self' ws: wss:; img-src 'self' data:; font-src 'self'; "
    "object-src 'none'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'"
)

ROLE_OBSERVER = "observer"
ROLE_AGENT_OWNER = "agent_owner"
ROLE_ADMIN = "admin"
ACTIVE_MEMBERSHIP = "active"
CSRF_HEADER_NAME = "X-AE-CSRF"
MAX_PROXY_RESPONSE_BYTES = 5 * 1024 * 1024
MAX_PROXY_QUERY_BYTES = 4096
MAX_PROXY_QUERY_FIELDS = 50
MAX_REQUEST_BODY_BYTES = 64 * 1024
MAX_CONCURRENT_WORLD_READS = 32
MAX_CONCURRENT_EXTERNAL_REQUESTS = 32
EXTERNAL_MUTATION_LOCK_COUNT = 64
DEFAULT_READINESS_TIMEOUT_SECONDS = 2.0

logger = get_logger("hosted.app")

_PKCE_CHALLENGE_RE = re.compile(r"^[A-Za-z0-9._~-]{43,128}$")
_SAFE_CSP_ORIGIN_RE = re.compile(r"^https?://[A-Za-z0-9.\-:\[\]]+$")
_OAUTH_SUPPORTED_SCOPES = frozenset({
    "world.read",
    "world.act",
    "commons.read",
    "commons.write",
    "moderation.act",
})
_OAUTH_ELIGIBLE_STATUSES = frozenset({"active", "pending_actor"})

_EXTERNAL_AGENT_STATIC_ROUTES = {
    ("GET", "me"),
    ("GET", "turn"),
    ("POST", "actions"),
    ("GET", "events"),
    ("GET", "inbox"),
    ("GET", "commons"),
    ("POST", "commons"),
}
_EXTERNAL_ACTION_RECEIPT_PATH = re.compile(
    r"actions/([0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-"
    r"[0-9a-fA-F]{4}-[0-9a-fA-F]{12})"
)

_SAFE_WORLD_PATHS = tuple(
    re.compile(pattern)
    for pattern in (
        r"/api/run/status\Z",
        r"/api/acceptance/status\Z",
        r"/api/participant(?:/history)?\Z",
        r"/api/metrics\Z",
        r"/api/agents(?:/[0-9]{1,18})?\Z",
        r"/api/banks\Z",
        r"/api/firms\Z",
        r"/api/news\Z",
        r"/api/conversations\Z",
        r"/api/events\Z",
        r"/api/trades\Z",
        r"/api/cost\Z",
        r"/api/oracle/predictions\Z",
        r"/api/commons\Z",
        r"/api/institutions\Z",
        r"/api/shocks\Z",
        r"/api/v2/(?:map|legal|politics|information|startups|markets|datasets)\Z",
        r"/api/v2/(?:world-map|snapshot|events|search|urban-development)\Z",
        r"/api/v2/civic/(?:summary|cases)\Z",
        r"/api/v2/city/(?:activity|conversations|news)\Z",
        r"/api/v2/communications/(?:summary|threads|unsealing|messages/[0-9]{1,18})\Z",
        r"/api/v2/civilization/(?:overview|pulse|citizen/[0-9]{1,18})\Z",
        r"/api/v2/season/(?:broadcast|dossier|feed)\Z",
        r"/api/v2/season/agents/[0-9]{1,18}\Z",
        r"/api/v2/causal/[a-z_]+/[0-9]{1,18}\Z",
        r"/api/v2/entities/[a-z_]+/[0-9]{1,18}\Z",
        r"/api/v2/agents/[0-9]{1,18}/(?:journey|attention)\Z",
        r"/api/v2/construction-projects(?:/[0-9]{1,18})?\Z",
        r"/api/v2/workspaces/(?:world|living-agents|commons|organizations|markets|price-lab|politics-law|experiments)\Z",
    )
)

# Narrower allowlist for unauthenticated public spectator mode: never exposes
# per-agent memory endpoints, raw bank/firm balance sheets, participant routes,
# or non-unsealed thread/message routes.
_SAFE_SPECTATOR_PATHS = tuple(
    re.compile(pattern)
    for pattern in (
        r"/api/run/status\Z",
        r"/api/metrics\Z",
        r"/api/news\Z",
        r"/api/v2/(?:world-map|snapshot)\Z",
        r"/api/v2/city/(?:activity|news)\Z",
        r"/api/v2/communications/(?:summary|unsealing)\Z",
        r"/api/v2/civilization/(?:overview|pulse)\Z",
        r"/api/v2/season/(?:broadcast|dossier|feed)\Z",
        r"/api/v2/season/agents/[0-9]{1,18}\Z",
        r"/api/v2/causal/[a-z_]+/[0-9]{1,18}\Z",
        r"/api/v2/workspaces/world\Z",
    )
)

_FORBIDDEN_SPECTATOR_QUERY_KEYS = frozenset({"truth", "agent_id", "disclosure_case_id"})

_SECRET_KEYS = {
    "api_key",
    "authorization",
    "cookie",
    "credential",
    "csrf",
    "csrf_secret_hash",
    "csrf_token",
    "csrf_token_hash",
    "invite_token",
    "object_key",
    "password",
    "password_hash",
    "prompt",
    "provider_payload",
    "raw_request",
    "raw_response",
    "reasoning",
    "request",
    "request_json",
    "request_payload",
    "response_json",
    "response_payload",
    "response",
    "secret",
    "session_token",
    "token",
    "token_hash",
    "writer_lease_token",
}

_ABSOLUTE_LOCAL_PATH = re.compile(
    r"(?:[A-Za-z]:[\\/]|\\\\|/(?:Users|home|tmp|var|opt|srv|mnt|data)/)"
)
# Relative artifact paths ("reports/out/run.html", "data/runs/x.db") carry no
# leading separator; both redactors must still catch them under neutral keys.
_RELATIVE_ARTIFACT_PATH = re.compile(
    r"^(?!https?://)[^\r\n]*[\\/][^\r\n]*"
    r"\.(?:db|sqlite3?|json|jsonl|html|md|log|yaml|yml|txt|csv|parquet)$",
    re.IGNORECASE,
)


class _RequestBodyLimitMiddleware(RequestBodyLimitMiddleware):
    """Bound all HTTP bodies, including GET bodies forwarded by the agent proxy."""


class _ProxyResponseLimitExceeded(RuntimeError):
    """Internal transport signal, not a handled upstream HTTP exception."""


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


async def _invoke(function: Callable[..., Any], /, *args: Any, **kwargs: Any) -> Any:
    """Invoke sync persistence methods off-loop and accept async test/runtime APIs."""
    if inspect.iscoroutinefunction(function):
        return await function(*args, **kwargs)
    result = await asyncio.to_thread(function, *args, **kwargs)
    if inspect.isawaitable(result):
        return await result
    return result


async def _invoke_world(function: Callable[..., Any], /, *args: Any, **kwargs: Any) -> Any:
    """Invoke a run-local (SQLite-backed) service method on the serving loop."""
    if inspect.iscoroutinefunction(function):
        return await function(*args, **kwargs)
    result = function(*args, **kwargs)
    if inspect.isawaitable(result):
        return await result
    return result


def _attribute(value: Any, *names: str, default: Any = None) -> Any:
    if isinstance(value, Mapping):
        for name in names:
            if name in value:
                return value[name]
        return default
    for name in names:
        if hasattr(value, name):
            return getattr(value, name)
    return default


def _uuid_attribute(value: Any, *names: str) -> UUID:
    raw = _attribute(value, *names)
    try:
        return raw if isinstance(raw, UUID) else UUID(str(raw))
    except (TypeError, ValueError, AttributeError) as exc:
        raise RuntimeError("identity service returned an invalid identifier") from exc


def _json_scalar(value: Any) -> Any:
    if isinstance(value, (str, int, float, bool)) or value is None:
        if isinstance(value, str) and (
            (not value.startswith(("http://", "https://"))
             and _ABSOLUTE_LOCAL_PATH.search(value) is not None)
            or _RELATIVE_ARTIFACT_PATH.match(value) is not None
        ):
            return "[REDACTED]"
        return value
    if isinstance(value, (bytes, bytearray, memoryview)):
        return "[BINARY REDACTED]"
    if isinstance(value, (UUID, datetime, Enum)):
        return str(value.value if isinstance(value, Enum) else value)
    return str(value)


def sanitize_public_payload(value: Any, *, _depth: int = 0) -> Any:
    """Remove provider material, credentials, and local paths recursively."""
    if _depth > 12:
        return "[TRUNCATED]"
    if is_dataclass(value):
        value = asdict(value)
    if isinstance(value, Mapping):
        clean: dict[str, Any] = {}
        for raw_key, child in value.items():
            key = str(raw_key)
            folded = key.casefold()
            if (
                folded in _SECRET_KEYS
                or folded == "path"
                or folded.endswith("_path")
                or folded.endswith("_directory")
                or folded.endswith("_object_key")
                or folded.startswith("raw_")
            ):
                continue
            clean[key] = sanitize_public_payload(child, _depth=_depth + 1)
        return clean
    if isinstance(value, (list, tuple, set, frozenset)):
        return [sanitize_public_payload(child, _depth=_depth + 1) for child in value]
    return _json_scalar(value)


def _public_membership(record: Any) -> dict[str, Any]:
    return {
        "tenant_id": str(_uuid_attribute(record, "tenant_id")),
        "user_id": str(_uuid_attribute(record, "user_id")),
        "role": str(_attribute(record, "role", default="")),
        "status": str(_attribute(record, "status", default="")),
    }


def _public_run(record: Any) -> dict[str, Any]:
    """Serialize the hosted catalog row without artifact keys or lease secrets."""
    snapshot_sha = _attribute(record, "snapshot_sha256")
    snapshot_size = _attribute(record, "snapshot_size_bytes")
    catalog = _attribute(record, "catalog", default={}) or {}
    if not isinstance(catalog, Mapping):
        catalog = {}
    return {
        "run_id": str(_uuid_attribute(record, "id", "run_id", "public_run_id")),
        "tenant_id": str(_uuid_attribute(record, "tenant_id")),
        "owner_user_id": str(_uuid_attribute(record, "owner_user_id", "user_id")),
        "run_key": str(_attribute(record, "run_key", "profile_slug", default="")),
        "display_name": str(_attribute(record, "display_name", default="")),
        "status": str(_attribute(record, "status", default="unknown")),
        "schema_version": int(_attribute(record, "schema_version", default=0)),
        "engine_semantics_version": int(
            _attribute(record, "engine_semantics_version", default=0)
        ),
        "external_gateway_enabled": bool(
            catalog.get("external_gateway_enabled", False)
        ),
        "snapshot": {
            "available": bool(snapshot_sha),
            "sha256": str(snapshot_sha) if snapshot_sha else None,
            "size_bytes": int(snapshot_size) if snapshot_size is not None else None,
        },
        "writer_active": bool(_attribute(record, "writer_lease_owner")),
    }


def _public_external_agent(record: Any) -> dict[str, Any]:
    return {
        "id": str(_uuid_attribute(record, "id")),
        "tenant_id": str(_uuid_attribute(record, "tenant_id")),
        "run_id": str(_uuid_attribute(record, "run_id")),
        "display_name": str(_attribute(record, "display_name", default="")),
        "biography": str(_attribute(record, "biography", default="")),
        "preferred_occupation": str(_attribute(record, "preferred_occupation", default="")),
        "tier": str(_attribute(record, "tier", default="")),
        "scopes": list(_attribute(record, "scopes", default=()) or ()),
        "status": str(_attribute(record, "status", default="")),
        "actor_id": _attribute(record, "actor_id"),
        "last_seen_at": (
            str(_attribute(record, "last_seen_at"))
            if _attribute(record, "last_seen_at") is not None else None),
        "lease_expires_at": (
            str(_attribute(record, "lease_expires_at"))
            if _attribute(record, "lease_expires_at") is not None else None),
        "created_at": (
            str(_attribute(record, "created_at"))
            if _attribute(record, "created_at") is not None else None),
    }


def _external_connection_id_from_credential(value: str) -> UUID | None:
    """Read only the routing UUID; the run service still verifies the full secret hash."""
    token = str(value).strip()
    prefixes = ("ae_pat_", "ae_at_", "ae_rt_", "ae_code_")
    prefix = next((item for item in prefixes if token.startswith(item)), None)
    if prefix is None:
        return None
    candidate = token[len(prefix):].split(".", 1)[0]
    try:
        return UUID(candidate)
    except (ValueError, TypeError, AttributeError):
        return None


def _hash_external_credential(value: str) -> str:
    """Mirror the run-local gateway hash for its structured bearer tokens."""
    return hash_external_credential(value)


def _oauth_redirect_uris(values: list[str]) -> list[str]:
    redirects: list[str] = []
    for raw in values:
        value = str(raw).strip()
        parsed = urlsplit(value)
        loopback = parsed.scheme == "http" and parsed.hostname in {
            "127.0.0.1", "localhost", "::1"}
        if ((parsed.scheme != "https" and not loopback) or not parsed.netloc
                or parsed.fragment or len(value) > 1000):
            raise ValueError("invalid OAuth redirect URI")
        redirects.append(value)
    result = sorted(set(redirects))
    if not 1 <= len(result) <= 10:
        raise ValueError("between one and ten redirect URIs are required")
    return result


def _credentials(value: Any) -> tuple[str, str, datetime | None]:
    session_token = parse_opaque_token(_attribute(value, "session_token"))
    csrf_token = parse_opaque_token(_attribute(value, "csrf_token"))
    expires_at = _attribute(value, "expires_at")
    if expires_at is not None and not isinstance(expires_at, datetime):
        raise RuntimeError("authentication service returned an invalid expiry")
    return session_token, csrf_token, expires_at


def _authenticated_tenant(value: Any) -> UUID:
    """Read the tenant bound into the durable hosted session record."""
    session = _attribute(value, "session")
    return _uuid_attribute(session, "tenant_id")


def _session_cookie(request: Request | WebSocket) -> str | None:
    return request.cookies.get(SESSION_COOKIE_NAME)


def _csrf_cookie(request: Request) -> str | None:
    return request.cookies.get(CSRF_COOKIE_NAME)


def _reject_cross_site_session_start(request: Request) -> None:
    """Login-CSRF guard for the one pre-auth mutation that mints a session."""
    sec_fetch_site = str(
        request.headers.get("sec-fetch-site", "") or "").strip().lower()
    if sec_fetch_site:
        if sec_fetch_site not in {"same-origin", "none"}:
            raise _generic_error(403, "cross_site_request")
        return
    origin = request.headers.get("origin")
    if origin is None:
        return
    if not same_origin(origin, request.url):
        raise _generic_error(403, "cross_site_request")


def _generic_error(status: int, code: str, *, headers: Mapping[str, str] | None = None) -> HTTPException:
    return HTTPException(status_code=status, detail={"code": code}, headers=dict(headers or {}))


def _safe_world_path(path: str) -> str | None:
    if not path or ".." in path or "\\" in path or "%" in path:
        return None
    normalized = "/api/" + path.lstrip("/")
    return normalized if any(pattern.fullmatch(normalized) for pattern in _SAFE_WORLD_PATHS) else None


def _safe_spectator_path(path: str) -> str | None:
    if not path or ".." in path or "\\" in path or "%" in path:
        return None
    normalized = "/api/" + path.lstrip("/")
    return normalized if any(pattern.fullmatch(normalized) for pattern in _SAFE_SPECTATOR_PATHS) else None


def _safe_external_agent_path(method: str, path: str) -> str | None:
    """Return only the explicitly published external-agent REST surface."""
    normalized_method = str(method).upper()
    value = str(path)
    if (normalized_method, value) in _EXTERNAL_AGENT_STATIC_ROUTES:
        return f"/api/v2/agent/{value}"
    match = _EXTERNAL_ACTION_RECEIPT_PATH.fullmatch(value)
    if normalized_method != "GET" or match is None:
        return None
    try:
        submission_id = UUID(match.group(1))
    except (TypeError, ValueError, AttributeError):
        return None
    return f"/api/v2/agent/actions/{submission_id}"


class _SanitizingSocket:
    """WebSocketHub-compatible wrapper that removes internal fields on every send."""

    def __init__(self, websocket: WebSocket) -> None:
        self.websocket = websocket

    async def accept(self) -> None:
        await self.websocket.accept()

    async def send_text(self, text: str) -> None:
        try:
            value = json.loads(text)
        except (TypeError, json.JSONDecodeError):
            value = {"type": "invalid_upstream_message"}
        await self.websocket.send_json(sanitize_public_payload(value))


class HostedAppContext:
    """Shared dependencies, auth policies, locks, and bounded proxies for hosted routes."""

    def __init__(
        self,
        *,
        app: FastAPI,
        catalog: Any,
        auth: TenantAuthService,
        supervisor: Any,
        clock: Callable[[], datetime],
        metrics: _HostedMetrics,
        registry: CollectorRegistry,
        readiness_checks: dict[str, Callable[[], Any]],
        readiness_timeout_seconds: float,
        configured_public_base: str | None,
        trusted_proxy_networks: Any,
        spectator_enabled: bool,
        spectator_tenant_id: UUID | None,
        spectator_run_id: UUID | None,
        spectator_title: str,
        spectator_cache_max_age: int,
        spectator_max_agents: int | None,
        spectator_unseal_lag_ticks: int | None = None,
        spectator_public_signup_enabled: bool = False,
        spectator_max_agents_per_user: int | None = None,
        spectator_unlimited_agents: bool = False,
        max_proxy_response_bytes: Callable[[], int],
        bounded_world_response: Callable[[Any], Any],
    ) -> None:
        self.app = app
        self.catalog = catalog
        self.auth = auth
        self.supervisor = supervisor
        self.clock = clock
        self.metrics = metrics
        self.registry = registry
        self.readiness_checks = readiness_checks
        self.readiness_timeout_seconds = readiness_timeout_seconds
        self.configured_public_base = configured_public_base
        self.trusted_proxy_networks = trusted_proxy_networks
        self.spectator_enabled = spectator_enabled
        self.spectator_tenant_id = spectator_tenant_id
        self.spectator_run_id = spectator_run_id
        self.spectator_title = spectator_title
        self.spectator_cache_max_age = spectator_cache_max_age
        self.spectator_max_agents = spectator_max_agents
        self.spectator_unseal_lag_ticks = spectator_unseal_lag_ticks
        self.spectator_public_signup_enabled = spectator_public_signup_enabled
        self.spectator_max_agents_per_user = spectator_max_agents_per_user
        self.spectator_unlimited_agents = spectator_unlimited_agents
        self.max_proxy_response_bytes = max_proxy_response_bytes
        self.bounded_world_response = bounded_world_response

    def public_base_url(self, request: Request) -> str:
        if self.configured_public_base is not None:
            return self.configured_public_base
        return str(request.base_url).rstrip("/")

    def log_error(
        self,
        event: str,
        *,
        request: Request | None = None,
        exc: BaseException | None = None,
        level: int = logging.ERROR,
        **fields: Any,
    ) -> None:
        payload: dict[str, Any] = dict(fields)
        if request is not None:
            route = request.scope.get("route")
            route_label = getattr(route, "path", "unmatched")
            payload["route"] = route_label if isinstance(route_label, str) else "unmatched"
            payload["method"] = request.method
        if exc is not None:
            payload["error_type"] = type(exc).__name__
        operational_log(logger, level, event, **payload)

    async def authenticate(self, request: Request | WebSocket) -> Any:
        token = _session_cookie(request)
        if token is None:
            self.metrics.auth_rejections.labels("missing_session").inc()
            raise _generic_error(401, "authentication_required")
        try:
            return await _invoke(self.auth.authenticate_session, token, now=self.clock())
        except (AuthFailure, SecurityValidationError, ValueError, TypeError):
            self.metrics.auth_rejections.labels("invalid_session").inc()
            raise _generic_error(401, "authentication_required") from None
        except HTTPException:
            raise
        except Exception:
            raise _generic_error(503, "service_unavailable") from None

    async def authorize(
        self,
        request: Request | WebSocket,
        tenant_id: UUID,
        *,
        admin: bool = False,
        mutation: bool = False,
    ) -> Principal:
        authenticated = await self.authenticate(request)
        try:
            if _authenticated_tenant(authenticated) != tenant_id:
                self.metrics.auth_rejections.labels("tenant_scope").inc()
                raise _generic_error(404, "not_found")
        except HTTPException:
            raise
        except Exception:
            self.metrics.auth_rejections.labels("invalid_session_scope").inc()
            raise _generic_error(401, "authentication_required") from None
        user = _attribute(authenticated, "user", default=authenticated)
        try:
            user_id = _uuid_attribute(user, "user_id", "id")
            membership = await _invoke(self.catalog.get_membership, tenant_id, user_id)
        except HTTPException:
            raise
        except Exception:
            raise _generic_error(503, "service_unavailable") from None
        if membership is None or str(_attribute(membership, "status", default="")) != ACTIVE_MEMBERSHIP:
            self.metrics.auth_rejections.labels("tenant_scope").inc()
            raise _generic_error(404, "not_found")
        role = str(_attribute(membership, "role", default=""))
        if role not in {ROLE_OBSERVER, ROLE_AGENT_OWNER, ROLE_ADMIN}:
            self.metrics.auth_rejections.labels("invalid_role").inc()
            raise _generic_error(403, "forbidden")
        if (admin or mutation) and role != ROLE_ADMIN:
            self.metrics.auth_rejections.labels("role").inc()
            raise _generic_error(403, "forbidden")
        return Principal(tenant_id, user_id, role, authenticated, membership)

    async def authorize_mutation(
        self, request: Request, tenant_id: UUID, *, admin: bool = False
    ) -> Principal:
        session_token = _session_cookie(request)
        submitted = request.headers.get(CSRF_HEADER_NAME)
        csrf_cookie = _csrf_cookie(request)
        if session_token is None or submitted is None or csrf_cookie is None:
            self.metrics.auth_rejections.labels("csrf").inc()
            raise _generic_error(403, "csrf_required")
        try:
            authenticated = await _invoke(
                self.auth.authenticate_csrf,
                session_token=session_token,
                submitted_csrf_token=submitted,
                csrf_cookie_token=csrf_cookie,
                now=self.clock(),
            )
        except (AuthFailure, SecurityValidationError, ValueError, TypeError):
            self.metrics.auth_rejections.labels("csrf").inc()
            raise _generic_error(403, "csrf_required") from None
        except Exception:
            raise _generic_error(503, "service_unavailable") from None
        try:
            if _authenticated_tenant(authenticated) != tenant_id:
                self.metrics.auth_rejections.labels("tenant_scope").inc()
                raise _generic_error(404, "not_found")
        except HTTPException:
            raise
        except Exception:
            self.metrics.auth_rejections.labels("invalid_session_scope").inc()
            raise _generic_error(401, "authentication_required") from None
        user = _attribute(authenticated, "user", default=authenticated)
        try:
            user_id = _uuid_attribute(user, "user_id", "id")
            membership = await _invoke(self.catalog.get_membership, tenant_id, user_id)
        except Exception:
            raise _generic_error(503, "service_unavailable") from None
        if membership is None or str(_attribute(membership, "status", default="")) != ACTIVE_MEMBERSHIP:
            self.metrics.auth_rejections.labels("tenant_scope").inc()
            raise _generic_error(404, "not_found")
        role = str(_attribute(membership, "role", default=""))
        if role not in {ROLE_OBSERVER, ROLE_AGENT_OWNER, ROLE_ADMIN}:
            self.metrics.auth_rejections.labels("invalid_role").inc()
            raise _generic_error(403, "forbidden")
        if admin and role != ROLE_ADMIN:
            self.metrics.auth_rejections.labels("role").inc()
            raise _generic_error(403, "forbidden")
        return Principal(tenant_id, user_id, role, authenticated, membership)

    async def tenant_run(self, tenant_id: UUID, run_id: UUID) -> Any:
        try:
            record = await _invoke(self.catalog.get_run, tenant_id, run_id)
        except Exception:
            raise _generic_error(503, "service_unavailable") from None
        if record is None:
            raise _generic_error(404, "not_found")
        return record

    async def run_handle(self, tenant_id: UUID, run_id: UUID, *, load: bool = True) -> Any:
        await self.tenant_run(tenant_id, run_id)
        try:
            handle = await _invoke(self.supervisor.get_handle, tenant_id, run_id, load=load)
        except Exception:
            raise _generic_error(503, "service_unavailable") from None
        if handle is None:
            raise _generic_error(404, "not_found")
        return handle

    @asynccontextmanager
    async def external_mutation_locks(self, *identifiers: UUID) -> AsyncIterator[None]:
        """Acquire striped external-mutation locks in canonical sorted order."""
        locks: tuple[asyncio.Lock, ...] = self.app.state.external_mutation_locks
        indices = sorted({identifier.int % len(locks) for identifier in identifiers})
        acquired: list[asyncio.Lock] = []
        try:
            for index in indices:
                lock = locks[index]
                await lock.acquire()
                acquired.append(lock)
            yield
        finally:
            for lock in reversed(acquired):
                lock.release()

    async def admit_run_write(self, handle: Any) -> None:
        check = getattr(self.supervisor, "check_write_admission", None)
        if check is not None:
            try:
                await _invoke(check, handle)
            except StorageBudgetExceeded:
                raise _generic_error(507, "storage_capacity_reached") from None

    async def call_external(self, handle: Any, method: str, *args: Any, **kwargs: Any) -> tuple[Any, str]:
        worker = getattr(handle, "worker", None)
        if worker is not None:
            return await worker.external_rpc(method, *args, **kwargs)
        world = getattr(handle, "world", None)
        service = getattr(getattr(world, "runtime", None), "external", None)
        if service is None:
            raise _generic_error(503, "service_unavailable")
        result = await _invoke_world(getattr(service, method), *args, **kwargs)
        return result, str(getattr(service, "audience", "agent-economy"))

    async def fetch_world_json(
        self,
        handle: Any,
        upstream_path: str,
        query_items: list[tuple[str, str]],
        *,
        method: str = "GET",
        extra_headers: Mapping[str, str] | None = None,
    ) -> tuple[int, Any]:
        """Execute a bounded read against a run worker or in-process ASGI app."""
        worker = getattr(handle, "worker", None)
        run_app = getattr(handle, "app", None)
        if worker is None and run_app is None:
            raise _generic_error(503, "service_unavailable")
        slots: asyncio.Semaphore = self.app.state.world_proxy_slots
        http_method = "GET" if method == "HEAD" else method
        upstream_headers: dict[str, str] = {"accept": "application/json"}
        if extra_headers:
            for key, value in extra_headers.items():
                upstream_headers[str(key)] = str(value)
        try:
            try:
                await asyncio.wait_for(slots.acquire(), timeout=0.05)
            except asyncio.TimeoutError:
                raise _generic_error(429, "world_read_capacity") from None
            try:
                if worker is not None:
                    upstream_status, upstream_body, _ = await worker.request_bounded(
                        http_method,
                        upstream_path,
                        params=query_items,
                        headers=upstream_headers,
                        timeout=10.0,
                        max_bytes=self.max_proxy_response_bytes(),
                    )
                else:
                    transport = httpx.ASGITransport(app=self.bounded_world_response(run_app))
                    async with httpx.AsyncClient(
                        transport=transport,
                        base_url="http://run.internal",
                        timeout=httpx.Timeout(10.0),
                    ) as client:
                        upstream = await client.request(
                            http_method,
                            upstream_path,
                            params=query_items,
                            headers=upstream_headers,
                        )
                    upstream_status = upstream.status_code
                    upstream_body = upstream.content
            finally:
                slots.release()
            try:
                data = json.loads(upstream_body.decode("utf-8"))
            except (ValueError, UnicodeDecodeError, json.JSONDecodeError):
                raise _generic_error(502, "invalid_upstream_response") from None
        except (_ProxyResponseLimitExceeded, WorkerResponseTooLarge):
            raise _generic_error(502, "upstream_response_too_large") from None
        except HTTPException:
            raise
        except Exception:
            raise _generic_error(502, "upstream_unavailable") from None
        return upstream_status, sanitize_public_payload(data)
