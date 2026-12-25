"""Pure decision-budget, concurrency, matching, and action-normalization helpers."""
from __future__ import annotations

import asyncio
from typing import NamedTuple

from engine.recovery import RecoveryAssessment
from llm.router import LLMRequest
from .decision_menu import DecisionMenu


class RecoveryHiringState(NamedTuple):
    wage_floor_cents: int
    assessment: RecoveryAssessment | None
    max_hires: int
    open_vacancies: int
    error: str | None


class PreparedDecision(NamedTuple):
    agent_id: int
    purpose: str
    context: dict
    request: LLMRequest | None
    scripted_envelope: dict | None
    attention_context_key: str
    attention_source_event_ids: list[int]
    typed_menu: DecisionMenu | None = None


def _decision_output_budget(llm_config: dict, purpose: str) -> int:
    """Return a purpose override without shrinking ordinary decision bounds."""
    return int(llm_config.get(
        f"{purpose}_max_tokens",
        llm_config.get("decision_max_tokens", 900),
    ))


_BASE_DECISION_NUMERIC_SOURCE_KEYS = (
    "state",
    "metrics",
    "banks",
    "prices",
    "jobs",
    "my_firm",
    "estate_securities",
    "estate_property_market",
    "estate_unlisted_market",
)
_CIVIC_ATTENTION_NUMERIC_SOURCE_KEYS = (
    "attention",
    "civic_required_action",
)


def _decision_numeric_sources(
    context: dict,
    *,
    include_civic_attention: bool = False,
) -> dict:
    """Expose only the current authoritative sections named by the prompt contract."""
    keys = (
        _BASE_DECISION_NUMERIC_SOURCE_KEYS + _CIVIC_ATTENTION_NUMERIC_SOURCE_KEYS
        if include_civic_attention
        else _BASE_DECISION_NUMERIC_SOURCE_KEYS
    )
    return {
        key: context[key]
        for key in keys
        if key in context
    }


async def _gather_fail_fast(coroutines):
    """Preserve input ordering while cancelling queued work after a failure."""
    tasks = [asyncio.create_task(coroutine) for coroutine in coroutines]
    try:
        return await asyncio.gather(*tasks)
    except BaseException:
        for task in tasks:
            if not task.done():
                task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        raise


def _bounded(coroutine_factories, width: int):
    """Admit `width` coroutines at a time, in order, without a barrier.

    The world shares its event loop with the HTTP server, and asyncio runs every
    ready callback in one batch before it polls I/O again. Handing it 300 agents
    at once therefore buries the server for as long as all 300 take: the context
    build in front of each decision is synchronous SQL, so a 300-agent tick
    stalled the loop for 45 s and the dashboard sat on a stale payload without
    ever looking broken.

    A semaphore keeps the batch to `width` heavy items — the rest suspend on
    acquire, which is cheap — so the loop polls I/O every few hundred
    milliseconds instead of once a tick. `asyncio.Semaphore` wakes waiters
    first-in-first-out, so agents still proceed in list order and results still
    come back in input order; this changes when work runs, never what it is.

    Deliberately not a barrier: a slow agent delays only its own slot, not the
    whole cohort, which matters once a live provider is answering.
    """
    gate = asyncio.Semaphore(max(1, int(width)))

    async def admit(factory):
        async with gate:
            # The gate alone does not bound the batch. On Python 3.11
            # `Semaphore.locked()` is `_value == 0`, so a release that happens
            # while the batch is still draining lets the next task acquire
            # without ever suspending, and all 300 run back to back exactly as
            # before — measured, after the gate was added and changed nothing.
            # An unconditional yield is what actually ends the batch and lets
            # the loop poll I/O, so the cost is bounded by `width`, not by the
            # size of the cohort.
            await asyncio.sleep(0)
            return await factory()

    # Factories, not coroutines: a cohort cancelled by fail-fast must not leave
    # coroutine objects that were created and never awaited.
    return [admit(factory) for factory in coroutine_factories]


def _maximum_candidate_job_matching(offers: list[dict]) -> list[dict]:
    """Return a deterministic maximum matching of candidate offers to jobs."""
    offers_by_job: dict[int, list[dict]] = {}
    for offer in offers:
        offers_by_job.setdefault(int(offer["job_id"]), []).append(offer)

    job_by_candidate: dict[int, int] = {}
    selected_by_job: dict[int, dict] = {}

    def reserve(job_id: int, seen_candidates: set[int]) -> bool:
        candidates = sorted(
            offers_by_job[job_id],
            key=lambda row: (
                -int(row["offered_wage"]),
                int(row["candidate_agent_id"]),
                int(row["offer_id"]),
            ),
        )
        for offer in candidates:
            candidate_id = int(offer["candidate_agent_id"])
            if candidate_id in seen_candidates:
                continue
            seen_candidates.add(candidate_id)
            previous_job = job_by_candidate.get(candidate_id)
            if previous_job is None or reserve(previous_job, seen_candidates):
                job_by_candidate[candidate_id] = job_id
                selected_by_job[job_id] = offer
                return True
        return False

    for job_id in sorted(
            offers_by_job,
            key=lambda value: (len(offers_by_job[value]), value)):
        reserve(job_id, set())
    return sorted(
        selected_by_job.values(),
        key=lambda row: int(row["candidate_agent_id"]),
    )


def _normalize_model_action(action: object) -> object:
    """Unwrap the common model-only ``{"type": ..., "params": {...}}`` shape."""
    if not isinstance(action, dict):
        return action
    params = action.get("params")
    if not isinstance(params, dict) or "payload" in action:
        return action
    # Ambiguous top-level/nested collisions must still fail strict validation.
    if any(key in action for key in params):
        return action
    normalized = {key: value for key, value in action.items() if key != "params"}
    normalized.update(params)
    return normalized


__all__ = [
    "PreparedDecision",
    "RecoveryHiringState",
    "_bounded",
    "_decision_numeric_sources",
    "_decision_output_budget",
    "_gather_fail_fast",
    "_maximum_candidate_job_matching",
    "_normalize_model_action",
]
