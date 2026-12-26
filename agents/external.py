"""External Agent Gateway control, authentication, turn, and replay service."""
from __future__ import annotations

import asyncio
from datetime import datetime, timezone
import threading
from typing import Any, Callable

from engine.core import Economy
from engine.local_participation import is_local, residence_changed_after
from .external_auth import _ExternalAuthMixin
from .external_contract import MAX_OAUTH_CLIENTS, ExternalAgentError, hash_external_credential
from .external_helpers import (
    SCOPE_COMMONS_READ,
    SCOPE_COMMONS_WRITE,
    SCOPE_MODERATION,
    SCOPE_WORLD_ACT,
    SCOPE_WORLD_READ,
    TIER_SCOPES,
    _canonical,
    _canonical_hash,
    _clean_scopes,
    _hash,
    _parse_time,
    _redact,
    _token,
)
from .external_replay_decisions import _ExternalReplayDecisionsMixin
from .external_replay_inputs import _ExternalReplayInputsMixin
from .external_turns import _ExternalTurnsMixin
from .participant import ParticipantService


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(value: datetime | None = None) -> str:
    return (value or _now()).isoformat()


__all__ = [
    "ExternalAgentError",
    "ExternalAgentService",
    "MAX_OAUTH_CLIENTS",
    "SCOPE_COMMONS_READ",
    "SCOPE_COMMONS_WRITE",
    "SCOPE_MODERATION",
    "SCOPE_WORLD_ACT",
    "SCOPE_WORLD_READ",
    "TIER_SCOPES",
    "_canonical",
    "_canonical_hash",
    "_clean_scopes",
    "_hash",
    "_iso",
    "_now",
    "_parse_time",
    "_redact",
    "_token",
    "hash_external_credential",
]


class ExternalAgentService(
    _ExternalAuthMixin,
    _ExternalTurnsMixin,
    _ExternalReplayInputsMixin,
    _ExternalReplayDecisionsMixin,
):
    """One run's authoritative external-agent boundary.

    This service never accepts model configuration or executable payloads. World
    actions are normalized by ``ParticipantService`` and later executed by the
    runtime's existing ``ActionExecutor``.
    """

    @staticmethod
    def _current_time() -> datetime:
        return _now()

    @staticmethod
    def _current_iso(value: datetime | None = None) -> str:
        return _iso(value)

    @staticmethod
    def _max_oauth_clients() -> int:
        return MAX_OAUTH_CLIENTS

    def _local_actor(self, actor_id: int) -> bool:
        if self.economy.engine_semantics_version != 21:
            return True
        actor = self.store.query_one("SELECT id,alive,kind,age FROM agents WHERE id=?", (actor_id,))
        return bool(actor and actor["alive"] and actor["kind"] == "citizen" and actor["age"] >= 18
                    and is_local(self.economy, actor_id))

    def _turn_actor(self, actor_id: int) -> bool:
        if self.economy.engine_semantics_version != 21:
            return True
        actor = self.store.query_one('SELECT id,alive,kind,age FROM agents WHERE id=?', (actor_id,))
        return self.participant._controllable(actor)

    def _close_obsolete_residence_turns(self, connection_id: str, actor_id: int) -> None:
        if self.economy.engine_semantics_version != 21:
            return
        for turn in self.store.query(
                "SELECT target_tick,event_cursor FROM external_agent_turns "
                "WHERE connection_id=? AND status IN ('open','submitted') ORDER BY target_tick",
                (connection_id,)):
            if residence_changed_after(self.economy, actor_id, int(turn["event_cursor"])):
                self._close_pending(connection_id, "residence_changed", target_tick=int(turn["target_tick"]))

    def __init__(
        self,
        economy: Economy,
        participant: ParticipantService,
        config: dict,
        *,
        commons_factory: Callable[[Economy], Any] | None = None,
    ):
        self.economy = economy
        self.store = economy.store
        self.participant = participant
        self.config = config
        self._commons_factory = commons_factory
        gateway = config.get("external_gateway", {})
        self.enabled = bool(gateway.get("enabled", True))
        self.audience = str(gateway.get("audience", "agent-economy"))[:200]
        self.personal_token_days = max(1, min(int(gateway.get("personal_token_days", 30)), 365))
        self.access_token_minutes = max(1, min(int(gateway.get("access_token_minutes", 15)), 60))
        self.refresh_token_days = max(1, min(int(gateway.get("refresh_token_days", 30)), 90))
        self.lease_seconds = max(10, min(int(gateway.get("lease_seconds", 60)), 300))
        self.decision_seconds = max(10, min(int(gateway.get("decision_seconds", 120)), 600))
        self.requests_per_minute = max(10, min(int(gateway.get("requests_per_minute", 240)), 10_000))
        self._turn_waiters_lock = threading.Lock()
        self._turn_waiters: set[tuple[asyncio.AbstractEventLoop, asyncio.Event]] = set()

    def _notify_turn_waiters(self) -> None:
        """Wake any coroutine waiting in ``collect_online_turns`` immediately."""
        with self._turn_waiters_lock:
            waiters = tuple(self._turn_waiters)
        for loop, event in waiters:
            if not loop.is_closed():
                try:
                    loop.call_soon_threadsafe(event.set)
                except RuntimeError:
                    pass
