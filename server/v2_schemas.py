"""Pydantic request schemas, pagination helper, and shared route context for `/api/v2`."""
from __future__ import annotations

from collections import OrderedDict
from dataclasses import dataclass, field
import secrets
from threading import RLock
from typing import Any, Callable

from fastapi import HTTPException
from pydantic import BaseModel, Field

from communications.policy import Principal
from server.projections import build_envelope, resolve_tick
from server.projections.envelope import (
    ProjectionRequestError,
    lineage,
    ordinary_principal_for_store,
    validate_fork,
)


class GodActionBody(BaseModel):
    actor_id: int
    expected_tick: int
    action: dict[str, Any]
    rationale_summary: str = ""


class ForkBody(BaseModel):
    expected_tick: int


class InvestigationCreateBody(BaseModel):
    title: str = Field(min_length=1, max_length=160)
    fork_id: str | None = None
    pinned_tick: int | None = Field(default=None, ge=0)
    query: dict[str, Any] = Field(default_factory=dict)
    layout: dict[str, Any] = Field(default_factory=dict)


class InvestigationUpdateBody(BaseModel):
    expected_version: int = Field(ge=1)
    title: str | None = Field(default=None, min_length=1, max_length=160)
    pinned_tick: int | None = Field(default=None, ge=0)
    query: dict[str, Any] | None = None
    layout: dict[str, Any] | None = None


class InvestigationItemBody(BaseModel):
    item_kind: str = Field(min_length=1, max_length=80)
    stable_ref: dict[str, Any]
    note: str = Field(default="", max_length=4000)
    label: str | None = Field(default=None, max_length=160)
    color: str | None = Field(default=None, max_length=40)


class HypothesisBody(BaseModel):
    statement: str = Field(min_length=1, max_length=2000)
    status: str = "open"


def _page(rows: Any, limit: int) -> dict[str, Any]:
    items = [dict(row) for row in rows]
    return {
        "items": items,
        "next_cursor": int(items[-1]["id"]) if len(items) == limit else None,
    }


def parse_spectator_unseal_lag_header(
    raw: str | None, *, trusted_gateway: bool
) -> int | None:
    """Parse the trusted hosted spectator unseal-lag header (projection-only)."""
    if not trusted_gateway or raw is None:
        return None
    text = str(raw).strip()
    if not text or not (text.isascii() and text.isdigit()):
        return None
    value = int(text)
    if 1 <= value <= 100_000:
        return value
    return None


@dataclass
class V2RouteContext:
    app: Any
    world: Any
    store: Any
    controller: Any
    operator_workspace: Any
    projection_cache: Any
    csrf_token: str
    build_season_broadcast_fn: Callable[..., Any]
    build_daily_dossier_fn: Callable[..., Any]
    render_dossier_html_fn: Callable[..., Any]
    build_backfill_fn: Callable[..., Any]
    monetary_relief_as_of_fn: Callable[..., Any]
    unsealing_cache: OrderedDict[tuple[Any, ...], dict[str, Any]] = field(
        default_factory=OrderedDict
    )
    unsealing_cache_lock: RLock = field(default_factory=RLock)
    season_cache: OrderedDict[tuple[Any, ...], Any] = field(default_factory=OrderedDict)
    season_cache_lock: RLock = field(default_factory=RLock)

    def projection_principal(
        self,
        *,
        agent_id: int | None = None,
        disclosure_case_id: int | None = None,
        truth: bool = False,
        owner_id: str = "local-operator",
        as_of_tick: int | None = None,
        unseal_lag_override: int | None = None,
    ) -> tuple[Principal, Any]:
        if getattr(self.controller, "hosted_safe", False):
            if truth:
                raise HTTPException(
                    status_code=403,
                    detail="operator truth inspection is disabled in hosted mode",
                )
            if agent_id is not None or disclosure_case_id is not None:
                raise HTTPException(
                    status_code=403,
                    detail="agent-scoped inspection is disabled in hosted mode",
                )
        if truth:
            principal = Principal(
                f"operator:{owner_id}",
                operator_truth=True,
                disclosure_case_id=disclosure_case_id,
            )
            run_lineage = lineage(self.store)
            audit = self.operator_workspace.truth_audit(
                owner_id=owner_id,
                run_id=run_lineage["run_id"],
                fork_id=run_lineage["fork_id"],
            )
            return principal, audit
        if agent_id is not None:
            if not self.store.query_one("SELECT 1 FROM agents WHERE id=?", (int(agent_id),)):
                raise HTTPException(status_code=404, detail="view not found")
            return (
                Principal(
                    f"agent:{int(agent_id)}",
                    agent_id=int(agent_id),
                    disclosure_case_id=disclosure_case_id,
                ),
                None,
            )
        ordinary = ordinary_principal_for_store(
            self.store, getattr(self.world, "config", None), as_of_tick=as_of_tick
        )
        if unseal_lag_override is not None and 1 <= int(unseal_lag_override) <= 100_000:
            effective_lag = (
                max(int(ordinary.unseal_lag_ticks), int(unseal_lag_override))
                if ordinary.unseal_lag_ticks is not None
                else int(unseal_lag_override)
            )
            ordinary = Principal(
                ordinary.principal_id,
                unseal_lag_ticks=effective_lag,
            )
        return ordinary, None

    def projection_tick(self, tick: str | int | None, fork_id: str | None) -> int:
        try:
            validate_fork(self.store, fork_id)
            return resolve_tick(self.store, tick)
        except ProjectionRequestError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

    def require_csrf(self, value: str | None) -> None:
        if not value or not secrets.compare_digest(value, self.csrf_token):
            raise HTTPException(status_code=403, detail="valid CSRF token required")

    def workspace_envelope(self, slug: str, data: dict[str, Any], as_of_tick: int) -> dict[str, Any]:
        principal, _ = self.projection_principal()
        return build_envelope(
            self.store,
            principal,
            f"workspace.{slug}",
            data,
            as_of_tick=as_of_tick,
        )

    def living_runtime(self, tick: str) -> list[dict[str, Any]]:
        if tick != "live":
            return []
        gateway = getattr(self.world, "gateway", None)
        if gateway is None or not hasattr(gateway, "active_agent_status"):
            return []
        return list(gateway.active_agent_status())
