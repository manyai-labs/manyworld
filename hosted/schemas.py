"""Pydantic request schemas, principal model, and auth protocol for hosted HTTP routes."""
from __future__ import annotations

from datetime import datetime
from typing import Any, Literal, Protocol
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StrictInt, field_validator, model_validator


class TenantAuthService(Protocol):
    """Single durable, tenant-aware authentication boundary used by the app."""

    def issue_invite(
        self,
        *,
        tenant_id: UUID,
        email: str,
        role: str,
        now: datetime,
        created_by_user_id: str,
        display_name_hint: str | None = None,
    ) -> str: ...

    def register_with_invite(
        self,
        *,
        invite_token: str,
        email: str,
        display_name: str,
        password: str,
        now: datetime,
    ) -> Any: ...

    def login(
        self,
        *,
        tenant_id: UUID,
        email: str,
        password: str,
        client_key: str,
        now: datetime,
    ) -> Any: ...

    def authenticate_session(self, session_token: str, *, now: datetime) -> Any: ...

    def authenticate_csrf(
        self,
        *,
        session_token: str,
        submitted_csrf_token: str,
        csrf_cookie_token: str,
        now: datetime,
    ) -> Any: ...

    def revoke_session(self, session_token: str, *, now: datetime) -> bool: ...

    def revoke_invite(self, invite_token: str, *, now: datetime) -> bool: ...


class _StrictBody(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class InviteRegistrationBody(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=False)

    invite_token: str = Field(min_length=43, max_length=43)
    email: str = Field(min_length=3, max_length=320)
    display_name: str = Field(min_length=1, max_length=120)
    password: str = Field(min_length=12, max_length=1024)

    @field_validator("invite_token", "email", "display_name", mode="before")
    @classmethod
    def _strip_identity_fields(cls, value: Any) -> Any:
        return value.strip() if isinstance(value, str) else value


class PublicSignupBody(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=False)

    email: str = Field(min_length=3, max_length=320)
    display_name: str = Field(min_length=1, max_length=80)
    password: str = Field(min_length=12, max_length=256)

    @field_validator("email", "display_name", mode="before")
    @classmethod
    def _strip_identity_fields(cls, value: Any) -> Any:
        return value.strip() if isinstance(value, str) else value


class LoginBody(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=False)

    tenant_id: UUID
    email: str = Field(min_length=3, max_length=320)
    password: str = Field(min_length=1, max_length=1024)

    @field_validator("email", mode="before")
    @classmethod
    def _strip_email(cls, value: Any) -> Any:
        return value.strip() if isinstance(value, str) else value


class InviteBody(_StrictBody):
    email: str = Field(min_length=3, max_length=320)
    role: Literal["observer", "agent_owner", "admin"] = "observer"
    display_name_hint: str | None = Field(default=None, max_length=120)


class RevokeInviteBody(_StrictBody):
    invite_token: str = Field(min_length=43, max_length=43)


class MemberUpdateBody(_StrictBody):
    role: Literal["observer", "agent_owner", "admin"]
    enabled: bool


class RunCreateBody(_StrictBody):
    profile_slug: str = Field(
        min_length=1,
        max_length=64,
        pattern=r"^[a-z0-9](?:[a-z0-9-]{0,62}[a-z0-9])?$",
    )
    display_name: str = Field(min_length=1, max_length=160)


class RunUpdateBody(_StrictBody):
    status: Literal["created", "starting", "running", "paused", "stopped", "failed", "archived"] | None = None
    owner_user_id: UUID | None = None

    @model_validator(mode="after")
    def require_change(self) -> "RunUpdateBody":
        if self.status is None and self.owner_user_id is None:
            raise ValueError("a run update must include status or owner_user_id")
        return self


class RunControlBody(_StrictBody):
    action: Literal["start", "pause", "stop", "step", "speed", "snapshot"]
    max_ticks: int | None = Field(default=None, ge=1, le=1000)
    delay_s: float | None = Field(default=None, ge=0, le=3600)

    @model_validator(mode="after")
    def validate_action_arguments(self) -> "RunControlBody":
        if self.action == "speed" and self.delay_s is None:
            raise ValueError("speed control requires delay_s")
        if self.action != "speed" and self.delay_s is not None:
            raise ValueError("delay_s is only valid for speed control")
        if self.action != "start" and self.max_ticks is not None:
            raise ValueError("max_ticks is only valid for start control")
        if self.action == "start" and self.max_ticks is None:
            self.max_ticks = 100
        return self


class HostedAgentConnectionBody(_StrictBody):
    run_id: UUID
    display_name: str = Field(min_length=1, max_length=80)
    tier: Literal["observer", "commons", "actor"]
    scopes: list[str] | None = None
    biography: str = Field(default="", max_length=500)
    preferred_occupation: str = Field(default="", max_length=80)
    wake_interval_ticks: int = Field(default=1, ge=1, le=365)


class HostedAgentConnectionUpdateBody(_StrictBody):
    status: Literal["active", "suspended", "revoked"]


class HostedAgentCredentialBody(_StrictBody):
    action: Literal["rotate", "revoke"]


class HostedAgentPolicyBody(_StrictBody):
    max_external_agents_per_run: StrictInt | None = Field(..., ge=0, le=10_000)


class HostedOAuthAuthorizeBody(_StrictBody):
    tenant_id: UUID
    connection_id: UUID
    client_id: str = Field(min_length=1, max_length=200)
    redirect_uri: str = Field(min_length=1, max_length=1000)
    code_challenge: str = Field(min_length=43, max_length=128)
    code_challenge_method: Literal["S256"] = "S256"
    scope: str = ""
    state: str | None = Field(default=None, max_length=500)
    resource: str | None = Field(default=None, max_length=1000)


class HostedOAuthClientRegistrationBody(_StrictBody):
    client_name: str = Field(default="MCP client", min_length=1, max_length=200)
    redirect_uris: list[str] = Field(min_length=1, max_length=10)
    grant_types: list[str] = Field(
        default_factory=lambda: ["authorization_code", "refresh_token"])
    response_types: list[str] = Field(default_factory=lambda: ["code"])
    token_endpoint_auth_method: Literal["none"] = "none"


class Principal:
    """A request-local authenticated tenant membership."""

    __slots__ = ("tenant_id", "user_id", "role", "authenticated", "membership")

    def __init__(self, tenant_id: UUID, user_id: UUID, role: str, authenticated: Any, membership: Any):
        self.tenant_id = tenant_id
        self.user_id = user_id
        self.role = role
        self.authenticated = authenticated
        self.membership = membership
