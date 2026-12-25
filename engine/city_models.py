"""Deterministic city constants, error types, and canonical permit-application parser."""
from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from typing import Any

from .firms import normalize_business_idea


SLOTS = ("morning", "business", "evening")
LONG_LEASE_END = 2_147_483_647
_PAID_EVENING_MEMBERS = (
    "SELECT m.agent_id FROM housing_rent_days r "
    "JOIN household_memberships m ON m.household_id=r.household_id "
    "WHERE r.tick=? AND m.joined_tick<=r.tick AND (m.left_tick IS NULL OR m.left_tick>=r.tick)"
)
APPLICATION_FIELDS = (
    "name",
    "sector",
    "lawyer_agent_id",
    "opening_capital",
    "business_idea",
)

DEFAULT_CITY_CONFIG: dict[str, Any] = {
    "enabled": False,
    "residential_districts_per_region": 4,
    "business_permits": {
        "required": True,
        "office_capacity": 6,
        "appointment_lead_ticks": 1,
        "decision_sla_ticks": 3,
        "authorization_ttl_ticks": 30,
        "max_no_shows": 3,
        "application_fee_cents": 2_500,
        "discretionary_competitor_floor": 2,
        "prohibited_sectors": [],
    },
    "attention": {"lane_limit": 8},
}


class CityError(ValueError):
    """Raised when a civic operation violates the deterministic contract."""


def _canonical_json(value: Any) -> str:
    return json.dumps(
        value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def _hash_json(value: Any) -> str:
    return hashlib.sha256(_canonical_json(value).encode("utf-8")).hexdigest()


def _clean_text(value: Any, maximum: int) -> str:
    return " ".join(str(value or "").split())[:maximum]


def canonical_application(value: Mapping[str, Any]) -> dict[str, Any]:
    """Return the exact permit payload later bound to incorporation."""
    name = _clean_text(value.get("name"), 60)
    if not name:
        raise CityError("business permit needs a company name")
    sector = _clean_text(value.get("sector", "services"), 40).lower()
    if not sector:
        raise CityError("business permit needs a sector")
    lawyer_raw = value.get("lawyer_agent_id")
    capital_raw = value.get("opening_capital")
    if (
        lawyer_raw is None
        or capital_raw is None
        or isinstance(lawyer_raw, bool)
        or isinstance(capital_raw, bool)
    ):
        raise CityError("lawyer_agent_id and opening_capital must be integers")
    try:
        lawyer_id = int(lawyer_raw)
        opening_capital = int(capital_raw)
    except (TypeError, ValueError, OverflowError) as exc:
        raise CityError(
            "lawyer_agent_id and opening_capital must be integers") from exc
    if lawyer_id <= 0:
        raise CityError("lawyer_agent_id must be positive")
    if opening_capital < 0:
        raise CityError("opening capital must be nonnegative")
    try:
        business_idea = normalize_business_idea(value.get("business_idea"))
    except ValueError as exc:
        raise CityError(str(exc)) from exc
    return {
        "name": name,
        "sector": sector,
        "lawyer_agent_id": lawyer_id,
        "opening_capital": opening_capital,
        "business_idea": business_idea,
    }


__all__ = [
    "APPLICATION_FIELDS",
    "CityError",
    "DEFAULT_CITY_CONFIG",
    "LONG_LEASE_END",
    "SLOTS",
    "_PAID_EVENING_MEMBERS",
    "_canonical_json",
    "_clean_text",
    "_hash_json",
    "canonical_application",
]
