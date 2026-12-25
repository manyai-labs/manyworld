"""Shared prompt constants and deterministic formatting helpers.

Extracted from ``agents.prompts`` so ``agents.domain_observations`` and prompt
builder submodules share canonical definitions without circular imports.
"""
from __future__ import annotations

import hashlib

from engine.event_kinds import IGNORED_EVENT_KINDS, IGNORED_EVENT_KINDS_SORTED


_OPERATIONAL_EVENT_KINDS: frozenset[str] = IGNORED_EVENT_KINDS
_OPERATIONAL_EVENT_KINDS_SORTED: tuple[str, ...] = IGNORED_EVENT_KINDS_SORTED

INSTITUTIONAL_DECISION_ROLES: set[str] = {
    "exchange", "gov_official", "legislator_house", "legislator_senate",
    "regulator", "competition_regulator", "labor_regulator", "executive",
    "lobbyist", "permit_clerk",
}

DEFAULT_ENTREPRENEURSHIP_SECTORS: tuple[str, ...] = (
    "services", "technology", "manufacturing", "logistics", "healthcare",
    "energy", "agriculture",
)

NON_GOODS_FIRM_SECTORS: frozenset[str] = frozenset({"health", "insurance"})


def _seed(agent_id: int, tick: int, salt: str = "") -> int:
    # Deterministic simulation variation, never a credential or integrity proof.
    return int(
        hashlib.sha1(f"{agent_id}:{tick}:{salt}".encode(), usedforsecurity=False).hexdigest()[:12],
        16,
    )


def _render_cents(value: object, currency_code: object = "currency units") -> str:
    """Render exact action units alongside an unambiguous human-scale equivalent."""
    cents = int(value or 0) if isinstance(value, (int, float, str)) else 0
    sign = "-" if cents < 0 else ""
    whole, fraction = divmod(abs(cents), 100)
    return f"{cents} cents (= {sign}{whole}.{fraction:02d} {currency_code})"


__all__ = [
    "DEFAULT_ENTREPRENEURSHIP_SECTORS",
    "INSTITUTIONAL_DECISION_ROLES",
    "NON_GOODS_FIRM_SECTORS",
    "_OPERATIONAL_EVENT_KINDS",
    "_OPERATIONAL_EVENT_KINDS_SORTED",
    "_render_cents",
    "_seed",
]
