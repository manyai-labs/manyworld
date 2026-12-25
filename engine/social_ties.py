"""Canonical social-tie mutation helpers owned by the deterministic engine layer."""
from __future__ import annotations

from typing import Any


def insert_tie(store: Any, first: int, second: int, weight: float) -> None:
    """Insert an undirected social tie with canonical ``(lo, hi)`` agent ordering."""
    if first == second:
        return
    lo, hi = min(first, second), max(first, second)
    store.insert("social_ties", agent_a=lo, agent_b=hi, weight=weight)


def strengthen_tie(
    store: Any,
    first: int,
    second: int,
    *,
    initial_weight: float = 0.05,
    delta: float = 0.01,
) -> None:
    """Create or increment an undirected social tie atomically within ``store``."""
    if first == second:
        return
    lo, hi = min(first, second), max(first, second)
    with store.savepoint(f"social_tie_{lo}_{hi}"):
        row = store.query_one(
            "SELECT weight FROM social_ties WHERE agent_a=? AND agent_b=?",
            (lo, hi),
        )
        if row is None:
            store.insert("social_ties", agent_a=lo, agent_b=hi, weight=initial_weight)
        else:
            store.execute(
                "UPDATE social_ties SET weight=? WHERE agent_a=? AND agent_b=?",
                (min(1.0, float(row["weight"]) + delta), lo, hi),
            )


__all__ = [
    "insert_tie",
    "strengthen_tie",
]
