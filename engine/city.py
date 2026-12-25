"""Deterministic places, civic services, and bounded decision attention.

Semantics 12 adds a city substrate without adding a second clock or scheduler.
All writes are made by the existing single-writer phase loop and every
coordinate, queue tie-break, and assignment is stable across replay.
"""
from __future__ import annotations

from .city_attention import _CityAttentionMixin
from .city_models import (
    APPLICATION_FIELDS,
    CityError,
    DEFAULT_CITY_CONFIG,
    LONG_LEASE_END,
    SLOTS,
    _PAID_EVENING_MEMBERS,
    _canonical_json,
    _clean_text,
    _hash_json,
    canonical_application,
)
from .city_permits import _CityPermitsMixin
from .city_places import _CityPlacesMixin
from .city_projections import _CityProjectionsMixin
from .city_resolution import _CityResolutionMixin


__all__ = [
    "APPLICATION_FIELDS",
    "City",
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


class City(
    _CityPlacesMixin,
    _CityPermitsMixin,
    _CityResolutionMixin,
    _CityAttentionMixin,
    _CityProjectionsMixin,
):
    """Authoritative Semantics-12 city and permit-office service."""

    def __init__(self, economy, config: dict | None = None):
        self.e = economy
        self.store = economy.store
        self.ledger = economy.ledger
        supplied = dict(config or {})
        permit = {
            **DEFAULT_CITY_CONFIG["business_permits"],
            **dict(supplied.get("business_permits") or {}),
        }
        attention = {
            **DEFAULT_CITY_CONFIG["attention"],
            **dict(supplied.get("attention") or {}),
        }
        self.config = {
            **DEFAULT_CITY_CONFIG,
            **supplied,
            "business_permits": permit,
            "attention": attention,
        }
        self.engine_semantics_version = int(economy.engine_semantics_version)
        self.construction_enabled = (
            self.engine_semantics_version >= 13
            and bool(economy.config.get("construction", {}).get("enabled", False))
        )
        requested = bool(self.config.get("enabled", False))
        if requested and self.engine_semantics_version < 12:
            raise CityError("city.enabled requires engine_semantics_version 12")
        if requested and not bool(economy.regions.enabled):
            raise CityError("city.enabled requires living_world.enabled")
        self.enabled = requested and self.engine_semantics_version >= 12
        self.permits_required = bool(permit.get("required", True))
        self.office_capacity = max(1, int(permit.get("office_capacity", 6)))
        self.appointment_lead_ticks = max(
            1, int(permit.get("appointment_lead_ticks", 1)))
        self.decision_sla_ticks = max(
            1, int(permit.get("decision_sla_ticks", 3)))
        self.authorization_ttl_ticks = max(
            1, int(permit.get("authorization_ttl_ticks", 30)))
        self.max_no_shows = max(
            1, min(3, int(permit.get("max_no_shows", 3))))
        self.application_fee_cents = max(
            0, int(permit.get("application_fee_cents", 2_500)))
        self.discretionary_competitor_floor = max(
            0, int(permit.get("discretionary_competitor_floor", 2)))
        self.prohibited_sectors = {
            _clean_text(item, 40).lower()
            for item in permit.get("prohibited_sectors", [])
            if _clean_text(item, 40)
        }
        self.lane_limit = max(
            1, min(8, int(attention.get("lane_limit", 8))))
