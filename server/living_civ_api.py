"""Read-only Living Civilization API routes and hosted privacy sanitizers (Semantics 29, MW-56).

Composes focused projection builders (`living_civ_helpers`, `living_civ_overview`,
`living_civ_citizen`) behind local and hosted FastAPI routers.
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Header, HTTPException, Query, Request

from communications.policy import Principal
from engine.event_visibility import public_reportable_event_kinds
from server.living_civ_citizen import build_citizen_biography, build_civilization_pulse
from server.living_civ_helpers import (
    _RECIPIENT_ACCESS_BASES,
    _RING_RE,
    _account_balances_by_agent,
    _active_model_tiers,
    _build_communications,
    _build_curated_presets,
    _cached_reconcile,
    _friendly_place_title,
    _has_table,
    _latest_firm_prices,
    _normalize_model_tier,
    _parcel_ring,
    _resolve_comm_principal,
    _resolve_tier_model,
    _share_values_by_agent,
    _tier_display_label,
    _trim_quote,
)
from server.living_civ_overview import build_civilization_overview
from server.projections.envelope import lineage, ordinary_principal_for_store


def install_living_civ_routes(app: Any, world: Any, *, hosted_safe: bool = False) -> None:
    """Install local Living Civilization observatory endpoints.

    Fails closed in hosted_safe mode because overview and citizen biography
    projections expose private account balances, portfolios, and LifePlans.
    Communication fields always pass through CommunicationPolicy; private
    communications require an explicit truth=true request with a recorded
    operator_workspace inspection audit.
    """
    if hosted_safe:
        return

    router = APIRouter(prefix="/api/v2/civilization", tags=["living-civilization"])

    def _route_comm_principal(
        *, truth: bool = False, owner_id: str = "local-operator"
    ) -> tuple[Principal, Any]:
        store = world.store
        if not truth:
            return (
                ordinary_principal_for_store(
                    store, getattr(world, "config", None), as_of_tick=int(store.tick)
                ),
                None,
            )
        workspace = getattr(app.state, "operator_workspace", None)
        if workspace is None:
            raise HTTPException(
                status_code=403,
                detail="operator truth inspection requires an active audit workspace",
            )
        run_lineage = lineage(store)
        audit = workspace.truth_audit(
            owner_id=owner_id,
            run_id=run_lineage["run_id"],
            fork_id=run_lineage["fork_id"],
        )
        return Principal(f"operator:{owner_id}", operator_truth=True), audit

    @router.get("/overview")
    def civilization_overview(
        truth: bool = Query(default=False),
        x_operator_id: str = Header(default="local-operator"),
    ):
        comm_principal, comm_audit = _route_comm_principal(
            truth=truth, owner_id=x_operator_id
        )
        return build_civilization_overview(
            world, principal=comm_principal, truth_audit=comm_audit
        )

    @router.get("/citizen/{agent_id}")
    def civilization_citizen_biography(
        agent_id: int,
        truth: bool = Query(default=False),
        x_operator_id: str = Header(default="local-operator"),
    ):
        comm_principal, comm_audit = _route_comm_principal(
            truth=truth, owner_id=x_operator_id
        )
        return build_citizen_biography(
            world, agent_id, principal=comm_principal, truth_audit=comm_audit
        )

    @router.get("/pulse")
    def civilization_pulse(
        truth: bool = Query(default=False),
        x_operator_id: str = Header(default="local-operator"),
    ):
        comm_principal, comm_audit = _route_comm_principal(
            truth=truth, owner_id=x_operator_id
        )
        return build_civilization_pulse(
            world, principal=comm_principal, truth_audit=comm_audit
        )

    app.include_router(router)


_PRIVATE_HOSTED_OVERVIEW_META_KEYS = frozenset({
    "pause_reason",
    "presets",
    "total_spend_usd",
})

_PRIVATE_HOSTED_CITIZEN_KEYS = frozenset({
    "career_goal",
    "cash_cents",
    "has_life_plan",
    "net_worth_cents",
    "savings_cents",
    "stock_value_cents",
})


def _sanitize_hosted_overview(
    payload: dict[str, Any],
    *,
    bankrupt_firm_ids: frozenset[int] = frozenset(),
    active_enrollment_agents: frozenset[int] = frozenset(),
) -> dict[str, Any]:
    """Strip private citizen/firm balances, LifePlans, and operator metadata for hosted readers."""
    clean = dict(payload)
    meta = dict(clean.get("meta") or {})
    for key in _PRIVATE_HOSTED_OVERVIEW_META_KEYS:
        meta.pop(key, None)
    clean["meta"] = meta

    # Identify emergency shelter places so hosted/spectator views never reveal
    # individual citizens' eviction/shelter residency.
    shelter_place_ids: set[int] = set()
    sanitized_buildings: list[dict[str, Any]] = []
    for raw_b in clean.get("buildings") or []:
        if not isinstance(raw_b, dict):
            continue
        b = dict(raw_b)
        if str(b.get("building_type") or "") == "emergency_shelter":
            if b.get("place_id") is not None:
                shelter_place_ids.add(int(b["place_id"]))
            b["occupant_ids"] = []
        sanitized_buildings.append(b)
    if "buildings" in clean:
        clean["buildings"] = sanitized_buildings

    sanitized_citizens: list[dict[str, Any]] = []
    for raw_citizen in clean.get("citizens") or []:
        if not isinstance(raw_citizen, dict):
            continue
        citizen = {
            k: v
            for k, v in raw_citizen.items()
            if k not in _PRIVATE_HOSTED_CITIZEN_KEYS
        }
        if shelter_place_ids:
            if citizen.get("home_place_id") is not None and int(citizen["home_place_id"]) in shelter_place_ids:
                citizen["home_place_id"] = None
            if citizen.get("current_place_id") is not None and int(citizen["current_place_id"]) in shelter_place_ids:
                citizen["current_place_id"] = None
                citizen["current_place_name"] = None
        # Re-derive activity from public predicates without the private cash_cents < 5000
        # threshold when a healthy citizen is not employed by a bankrupt firm.
        if citizen.get("activity_state") == "distressed" and citizen.get("health") == "healthy":
            emp_id = citizen.get("employer_id")
            if emp_id is None or int(emp_id) not in bankrupt_firm_ids:
                if int(citizen["id"]) in active_enrollment_agents:
                    citizen["activity_state"] = "studying"
                elif citizen.get("is_legislator"):
                    citizen["activity_state"] = "governing"
                elif int(citizen.get("firms_founded") or 0) > 0:
                    citizen["activity_state"] = "founder"
                elif emp_id is not None:
                    citizen["activity_state"] = "working"
                else:
                    citizen["activity_state"] = "commons"
        sanitized_citizens.append(citizen)
    clean["citizens"] = sanitized_citizens

    sanitized_stock_market: list[dict[str, Any]] = []
    for raw_firm in clean.get("stock_market") or []:
        if not isinstance(raw_firm, dict):
            continue
        firm = dict(raw_firm)
        # Firm cash accounts remain behind the issuer disclosure boundary in hosted mode.
        firm.pop("cash_cents", None)
        sanitized_stock_market.append(firm)
    clean["stock_market"] = sanitized_stock_market

    sanitized_leaderboard: list[dict[str, Any]] = []
    for raw_tier in clean.get("model_iq_leaderboard") or []:
        if not isinstance(raw_tier, dict):
            continue
        tier_row = dict(raw_tier)
        # Enforce k-anonymity (k >= 3) on per-tier wealth aggregates so a small
        # tier cannot reveal an individual citizen's private balance.
        if int(tier_row.get("citizens_living") or 0) < 3:
            tier_row["avg_cash_cents"] = None
            tier_row["avg_net_worth_cents"] = None
            tier_row["median_net_worth_cents"] = None
        sanitized_leaderboard.append(tier_row)
    clean["model_iq_leaderboard"] = sanitized_leaderboard

    sanitized_cohorts: list[dict[str, Any]] = []
    for raw_cohort in clean.get("model_cohorts") or []:
        if not isinstance(raw_cohort, dict):
            continue
        cohort_row = dict(raw_cohort)
        if int(cohort_row.get("citizens_living") or 0) < 3:
            cohort_row["avg_cash_cents"] = None
            cohort_row["avg_net_worth_cents"] = None
            cohort_row["median_net_worth_cents"] = None
        sanitized_cohorts.append(cohort_row)
    clean["model_cohorts"] = sanitized_cohorts
    return clean


def _sanitize_hosted_pulse(payload: dict[str, Any]) -> dict[str, Any]:
    """Strip operator-only court rationales and duplicate holding/transcript projections."""
    clean = dict(payload)
    sanitized_trials: list[dict[str, Any]] = []
    for raw_trial in clean.get("trials") or []:
        if not isinstance(raw_trial, dict):
            continue
        trial = dict(raw_trial)
        trial.pop("rationale_summary", None)
        trial["transcript"] = []
        sanitized_trials.append(trial)
    clean["trials"] = sanitized_trials

    sanitized_precedents: list[dict[str, Any]] = []
    for raw_precedent in clean.get("precedents") or []:
        if not isinstance(raw_precedent, dict):
            continue
        precedent = dict(raw_precedent)
        precedent.pop("holding_summary", None)
        sanitized_precedents.append(precedent)
    clean["precedents"] = sanitized_precedents
    return clean


def _sanitize_hosted_citizen_biography(
    payload: dict[str, Any],
    *,
    allowed_event_kinds: frozenset[str],
    shelter_place_ids: frozenset[int] = frozenset(),
) -> dict[str, Any]:
    """Strip private finances, portfolios, LifePlans, wages, shelter location, and raw event payloads."""
    clean = dict(payload)
    for key in ("finances", "portfolio", "life_plan", "credit_profile"):
        clean.pop(key, None)

    profile = clean.get("profile")
    if isinstance(profile, dict) and shelter_place_ids:
        cur_pid = profile.get("current_place_id")
        if cur_pid is not None and int(cur_pid) in shelter_place_ids:
            sanitized_profile = dict(profile)
            sanitized_profile["current_place_id"] = None
            sanitized_profile["current_place_name"] = None
            clean["profile"] = sanitized_profile

    employment = clean.get("employment")
    if isinstance(employment, dict):
        sanitized_emp = dict(employment)
        sanitized_emp.pop("wage_cents", None)
        clean["employment"] = sanitized_emp

    sanitized_matters: list[dict[str, Any]] = []
    for raw_matter in clean.get("court_matters") or []:
        if not isinstance(raw_matter, dict):
            continue
        matter = dict(raw_matter)
        matter.pop("rationale_summary", None)
        sanitized_matters.append(matter)
    clean["court_matters"] = sanitized_matters

    sanitized_events: list[dict[str, Any]] = []
    for raw_event in clean.get("recent_events") or []:
        if not isinstance(raw_event, dict):
            continue
        kind = str(raw_event.get("kind") or "")
        if kind not in allowed_event_kinds:
            continue
        sanitized_events.append({
            "id": int(raw_event["id"]),
            "tick": int(raw_event["tick"]),
            "phase": str(raw_event.get("phase") or ""),
            "kind": kind,
        })
    clean["recent_events"] = sanitized_events
    return clean


def install_hosted_living_civ_routes(app: Any, world: Any) -> None:
    """Install privacy-filtered Living Civilization endpoints for hosted workers.

    Installed explicitly by the hosted worker and supervisor wrappers rather than
    raw ``create_app(..., hosted_safe=True)`` so standalone hosted-safe apps
    continue to fail closed. All endpoints reject ``truth`` queries, enforce
    ordinary ``CommunicationPolicy`` access (never ``operator_truth``), never
    query ``memories``, and strip private finances, portfolios, and LifePlans.
    """
    router = APIRouter(prefix="/api/v2/civilization", tags=["living-civilization-hosted"])

    def _ordinary_comm_principal(request: Request) -> Principal:
        for key in request.query_params.keys():
            if key.lower() == "truth":
                raise HTTPException(
                    status_code=403,
                    detail={"code": "hosted_truth_forbidden"},
                )
        store = world.store
        return ordinary_principal_for_store(
            store, getattr(world, "config", None), as_of_tick=int(store.tick)
        )

    @router.get("/overview")
    def hosted_civilization_overview(request: Request):
        comm_principal = _ordinary_comm_principal(request)
        raw = build_civilization_overview(
            world, principal=comm_principal, truth_audit=None
        )
        bankrupt_firm_ids = frozenset(
            int(row["id"])
            for row in world.store.query("SELECT id FROM firms WHERE status='bankrupt'")
        )
        active_enrollment_agents = (
            frozenset(
                int(row["student_id"])
                for row in world.store.query(
                    "SELECT DISTINCT student_id FROM education_enrollments WHERE status='active'"
                )
            )
            if _has_table(world.store, "education_enrollments")
            else frozenset()
        )
        return _sanitize_hosted_overview(
            raw,
            bankrupt_firm_ids=bankrupt_firm_ids,
            active_enrollment_agents=active_enrollment_agents,
        )

    @router.get("/pulse")
    def hosted_civilization_pulse(request: Request):
        comm_principal = _ordinary_comm_principal(request)
        raw = build_civilization_pulse(
            world, principal=comm_principal, truth_audit=None
        )
        return _sanitize_hosted_pulse(raw)

    @router.get("/citizen/{agent_id}")
    def hosted_civilization_citizen_biography(agent_id: int, request: Request):
        comm_principal = _ordinary_comm_principal(request)
        allowed_event_kinds = public_reportable_event_kinds(
            semantics_version=int(world.economy.engine_semantics_version),
            config=getattr(world, "config", None),
        )
        raw = build_citizen_biography(
            world,
            agent_id,
            principal=comm_principal,
            truth_audit=None,
            allowed_event_kinds=allowed_event_kinds,
        )
        shelter_place_ids = (
            frozenset(
                int(row["id"])
                for row in world.store.query(
                    "SELECT id FROM places WHERE active=1 "
                    "AND json_extract(metadata_json, '$.building_type')='emergency_shelter'"
                )
            )
            if _has_table(world.store, "places")
            else frozenset()
        )
        return _sanitize_hosted_citizen_biography(
            raw,
            allowed_event_kinds=allowed_event_kinds,
            shelter_place_ids=shelter_place_ids,
        )

    app.include_router(router)


__all__ = [
    "_PRIVATE_HOSTED_CITIZEN_KEYS",
    "_PRIVATE_HOSTED_OVERVIEW_META_KEYS",
    "_RECIPIENT_ACCESS_BASES",
    "_RING_RE",
    "_account_balances_by_agent",
    "_active_model_tiers",
    "_build_communications",
    "_build_curated_presets",
    "_cached_reconcile",
    "_friendly_place_title",
    "_has_table",
    "_latest_firm_prices",
    "_normalize_model_tier",
    "_parcel_ring",
    "_resolve_comm_principal",
    "_resolve_tier_model",
    "_sanitize_hosted_citizen_biography",
    "_sanitize_hosted_overview",
    "_sanitize_hosted_pulse",
    "_share_values_by_agent",
    "_tier_display_label",
    "_trim_quote",
    "build_citizen_biography",
    "build_civilization_overview",
    "build_civilization_pulse",
    "install_hosted_living_civ_routes",
    "install_living_civ_routes",
]
