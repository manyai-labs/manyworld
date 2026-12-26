"""Deterministic arrival record creation and persona enrichment mutations inside ``engine/``."""
from __future__ import annotations

import json
from typing import Any, Iterable, Mapping

from .ledger import SYS_HOUSING, SYS_INFLOW
from .social_ties import insert_tie


def admit_arrival_citizen(
    economy: Any,
    *,
    tick: int,
    arrival_name: str,
    arrival_occupation: str,
    persona: Any,
    bank_id: int,
    region_id: int | None,
    currency: str,
    baseline_core: bool,
    arrival_key: str | None,
    housing_cost_cents: int,
    engine_semantics_version: int,
) -> tuple[int, int, int]:
    """Persist a newly arrived citizen, open bank accounts, and settle move-in housing.

    Caller must hold an enclosing ``store.savepoint(...)`` transaction (e.g., ``tick_{tick}_night_close``).
    """
    store = economy.store
    agent_id = int(
        store.insert(
            "agents",
            name=arrival_name,
            kind="citizen",
            occupation=arrival_occupation,
            age=max(20, min(55, persona.age)),
            health="healthy",
            dependents=persona.dependents,
            personality_json=json.dumps(persona.personality),
            political_lean=persona.political_lean,
            media_diet_json=json.dumps(persona.media_diet),
            risk_tolerance=persona.risk_tolerance,
            cadence_json=json.dumps({"act": 2, "portfolio": 7, "career": 30}),
            model_tier="citizen",
            population_tier="core" if baseline_core else "periphery",
            pinned_core=1 if baseline_core else 0,
            region_id=region_id,
            alive=1,
            retired=0,
            arrived_tick=tick,
        )
    )
    if engine_semantics_version >= 7:
        checking_cents = int(persona.wealth_cents * 0.7)
        savings_cents = persona.wealth_cents - checking_cents
    else:
        checking_cents = int(persona.wealth_cents * 0.6)
        savings_cents = 0
    chk = economy.ledger.create_account(
        "agent",
        agent_id,
        "checking",
        bank_id=bank_id,
        label=f"agent:{agent_id}:checking",
        opening_cents=checking_cents,
        funding_label=SYS_INFLOW,
        tick=tick,
        currency_code=currency,
    )
    if engine_semantics_version >= 7:
        sav = economy.ledger.create_account(
            "agent",
            agent_id,
            "savings",
            bank_id=bank_id,
            label=f"agent:{agent_id}:savings",
            opening_cents=savings_cents,
            funding_label=SYS_INFLOW,
            tick=tick,
            currency_code=currency,
        )
        store.update(
            "agents",
            agent_id,
            checking_account_id=chk,
            savings_account_id=sav,
        )
    else:
        store.update("agents", agent_id, checking_account_id=chk)
    if arrival_key:
        economy.households.register_person(tick, agent_id, "arrival", random_key=arrival_key)
    economy.cognition.seed_agent(agent_id, tick)
    housing_paid = min(max(0, int(housing_cost_cents)), economy.ledger.balance(chk))
    if housing_paid:
        economy.ledger.transfer(
            tick,
            chk,
            economy.ledger.system_account(SYS_HOUSING, currency_code=currency),
            housing_paid,
            kind="housing_cost",
            memo="arrival move-in and rent",
        )
        store.log_event(
            tick,
            "housing_cost",
            {"agent_id": agent_id, "amount_cents": housing_paid, "reason": "arrival"},
            phase="NIGHT_CLOSE",
            subject_type="agent",
            subject_id=agent_id,
            importance=1.5,
        )
    return agent_id, checking_cents, savings_cents


def seed_arrival_ties_and_beliefs(
    store: Any,
    *,
    tick: int,
    agent_id: int,
    weighted_contacts: Iterable[tuple[int, float]],
    bank_ids: Iterable[int],
) -> None:
    """Persist initial arrival social ties and baseline bank trust beliefs."""
    for other, weight in weighted_contacts:
        insert_tie(store, agent_id, other, round(weight, 3))
    for bid in bank_ids:
        store.insert(
            "beliefs",
            agent_id=agent_id,
            key=f"trust:bank:{bid}",
            value=0.6,
            updated_tick=tick,
        )


def apply_persona_enrichment(
    store: Any,
    *,
    tick: int,
    agent_id: int,
    enrichment: Mapping[str, Any],
) -> None:
    """Atomically apply governed LLM persona enrichment and log ``persona_enriched``."""
    with store.savepoint(f"persona_enrich_{tick}_{agent_id}"):
        store.update(
            "agents",
            agent_id,
            occupation=enrichment["occupation"],
            personality_json=json.dumps(enrichment["personality"], sort_keys=True),
            political_lean=enrichment["political_lean"],
            media_diet_json=json.dumps(enrichment["media_diet"]),
            risk_tolerance=enrichment["risk_tolerance"],
        )
        store.log_event(
            tick,
            "persona_enriched",
            {
                "agent_id": agent_id,
                "fields": [
                    "occupation",
                    "personality",
                    "political_lean",
                    "media_diet",
                    "risk_tolerance",
                ],
                "source": "governed_llm",
            },
            phase="MORNING",
            subject_type="agent",
            subject_id=agent_id,
            importance=1.0,
        )


__all__ = [
    "admit_arrival_citizen",
    "apply_persona_enrichment",
    "seed_arrival_ties_and_beliefs",
]
