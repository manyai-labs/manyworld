"""Deterministic healthcare lab intervention state mutations inside ``engine/``."""
from __future__ import annotations

from typing import Any, Mapping

from .store import load_json


def apply_healthcare_intervention(
    store: Any,
    event: Mapping[str, Any],
    data: Mapping[str, Any],
) -> None:
    """Apply a recorded ``lab_healthcare_intervention_applied`` control event idempotently.

    Caller must hold an enclosing ``store.savepoint(...)`` transaction for atomicity.
    """
    existing = store.query_one(
        "SELECT kind,payload_json FROM events WHERE id=?",
        (event["id"],),
    )
    if (
        existing
        and existing["kind"] == event["kind"]
        and load_json(existing["payload_json"], {}) == data
    ):
        return
    coverage_bps = int(data["coverage_bps"])
    premium_cents = int(data["premium_cents"])
    arm = str(data.get("arm") or "")
    ev_tick = int(event["tick"])
    for pol in store.query(
        "SELECT id FROM insurance_policies WHERE status='active' ORDER BY id"
    ):
        store.update(
            "insurance_policies",
            int(pol["id"]),
            coverage_bps=coverage_bps,
            premium_cents=premium_cents,
        )
    if arm == "public_health_treatment":
        insurer = store.query_one(
            "SELECT id FROM firms WHERE sector='insurance' AND status<>'bankrupt' ORDER BY id LIMIT 1"
        ) or store.query_one(
            "SELECT id FROM firms WHERE sector='health' AND status<>'bankrupt' ORDER BY id LIMIT 1"
        )
        if insurer is not None:
            insurer_id = int(insurer["id"])
            insured_ids = {
                int(r["agent_id"])
                for r in store.query(
                    "SELECT agent_id FROM insurance_policies WHERE status='active'"
                )
            }
            for ag in store.query(
                "SELECT id FROM agents WHERE kind='citizen' AND alive=1 ORDER BY id"
            ):
                aid = int(ag["id"])
                if aid not in insured_ids:
                    store.insert(
                        "insurance_policies",
                        agent_id=aid,
                        insurer_firm_id=insurer_id,
                        premium_cents=premium_cents,
                        coverage_bps=coverage_bps,
                        start_tick=ev_tick,
                        next_premium_tick=ev_tick + 30,
                        premium_interval_ticks=30,
                        status="active",
                    )
        for pl in store.query(
            "SELECT p.id, p.capacity, p.metadata_json, f.sector "
            "FROM places p LEFT JOIN firms f ON p.owner_type='firm' AND f.id=p.owner_id "
            "WHERE p.active=1 ORDER BY p.id"
        ):
            meta_txt = str(pl["metadata_json"] or "")
            if (
                str(pl["sector"] or "") == "health" or '"hospital"' in meta_txt
            ) and pl["capacity"] is not None:
                store.update("places", int(pl["id"]), capacity=int(pl["capacity"]) + 20)
    store.log_event(
        ev_tick,
        event["kind"],
        dict(data),
        phase=event["phase"],
        subject_type=event["subject_type"],
        subject_id=event["subject_id"],
        importance=event["importance"],
    )


__all__ = ["apply_healthcare_intervention"]
