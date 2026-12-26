"""Canonical operational event kinds excluded from replay comparison and prompts.

Single source of truth imported downward by both ``agents`` and ``world``
without introducing an upward ``agents -> world`` dependency.
"""
from __future__ import annotations

IGNORED_EVENT_KINDS: frozenset[str] = frozenset({
    "report_generated",
    "report_failed",
    # Provider health events describe live control-plane interruptions. Exact
    # offline replay consumes stored responses and therefore cannot reproduce
    # them, while the resumed world's deterministic state remains unchanged.
    "provider_failure",
    "provider_pause",
    "participant_control_acquired",
    "participant_control_released",
    "participant_action_queued",
    "participant_action_replaced",
    "participant_action_executed",
    "participant_action_rejected",
    "participant_idle",
    # Non-terminal external receipts are wall-clock control-plane evidence.
    # The deterministic comparison retains external_action_executed and the
    # executed submission row that binds the action to its world effects.
    "external_action_queued",
    "external_action_stale",
    "external_action_rejected",
    # Operational marker emitted when opt-in fuzzy replay compatibility fallback
    # matched a recorded call. Excluded from canonical event hashing so fuzzy
    # table checks remain inspectable while strict verify_replay fails closed.
    "replay_compatibility_fallback",
    # Operational marker emitted when an operator invalidates uncommitted failed
    # calls before retrying a paused tick. Kept in events as an audit trail;
    # excluded from canonical comparison because offline replay does not re-run
    # live retry control-plane actions.
    "llm_retry_cleared",
})

IGNORED_EVENT_KINDS_SORTED: tuple[str, ...] = tuple(sorted(IGNORED_EVENT_KINDS))

__all__ = [
    "IGNORED_EVENT_KINDS",
    "IGNORED_EVENT_KINDS_SORTED",
]
