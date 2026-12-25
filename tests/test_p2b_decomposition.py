"""Regression tests for Slice 7 (P2B) core engine, agents, llm, and world decomposition."""
from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

import pytest

import agents.decision_candidates as decision_candidates
import agents.external as external_mod
import agents.participant as participant_mod
import agents.prompts as prompts_mod
import agents.runtime as runtime_mod
import engine.actions as actions_mod
import engine.arrivals as arrivals_mod
import engine.city as city_mod
import engine.credit as credit_mod
import engine.event_kinds as event_kinds_mod
import engine.healthcare_intervention as healthcare_mod
import engine.labor as labor_mod
import engine.social_ties as social_ties_mod
import llm.adapters as adapters_mod
import llm.gateway as gateway_mod
import world.loop as loop_mod
import world.replay_verify as replay_verify_mod


REPO_ROOT = Path(__file__).resolve().parents[1]

P2B_DECOMPOSED_MODULES = (
    # Cycle-breaking & PY-2 engine leaves
    "engine/event_kinds.py",
    "engine/action_types.py",
    "engine/social_ties.py",
    "engine/healthcare_intervention.py",
    "engine/arrivals.py",
    # engine/actions decomposition
    "engine/actions.py",
    "engine/action_handlers_civic.py",
    "engine/action_handlers_markets.py",
    "engine/action_handlers_institutions.py",
    # engine/city decomposition
    "engine/city.py",
    "engine/city_models.py",
    "engine/city_places.py",
    "engine/city_permits.py",
    "engine/city_resolution.py",
    "engine/city_attention.py",
    "engine/city_projections.py",
    # agents/decision_candidates & participant decomposition
    "agents/decision_menu.py",
    "agents/decision_candidates.py",
    "agents/participant.py",
    "agents/participant_catalog.py",
    "agents/participant_catalog_firm.py",
    # agents/prompts decomposition
    "agents/prompt_constants.py",
    "agents/prompts.py",
    "agents/prompt_context_citizen.py",
    "agents/prompt_context_markets.py",
    "agents/prompt_context_firms.py",
    "agents/prompt_context_roles.py",
    "agents/prompt_renderer.py",
    # agents/external decomposition
    "agents/external.py",
    "agents/external_helpers.py",
    "agents/external_auth.py",
    "agents/external_turns.py",
    "agents/external_replay_inputs.py",
    "agents/external_replay_decisions.py",
    # agents/runtime decomposition
    "agents/runtime.py",
    "agents/runtime_helpers.py",
    "agents/runtime_recovery.py",
    "agents/runtime_execution.py",
    "agents/runtime_memory.py",
    # llm/adapters & gateway decomposition
    "llm/adapter_base.py",
    "llm/adapter_cli.py",
    "llm/adapters.py",
    "llm/gateway.py",
    "llm/gateway_undo.py",
    "llm/gateway_stats.py",
    "llm/gateway_routing.py",
    "llm/gateway_dispatch.py",
    "llm/gateway_complete.py",
    "llm/gateway_persistence.py",
    # world/loop decomposition
    "world/loop.py",
    "world/loop_step.py",
    "world/loop_phases.py",
    "world/loop_checkpoints.py",
)


def test_p2b_decomposed_modules_stay_under_800_line_ceiling() -> None:
    oversized: list[str] = []
    for rel_path in P2B_DECOMPOSED_MODULES:
        path = REPO_ROOT / rel_path
        assert path.is_file(), f"missing decomposed module: {rel_path}"
        line_count = len(path.read_text(encoding="utf-8").splitlines())
        if line_count > 800:
            oversized.append(f"{rel_path}: {line_count} lines")
    assert not oversized, f"P2B modules exceeded 800-line ceiling: {oversized}"


def test_single_source_ignored_event_kinds_and_py2_engine_boundaries() -> None:
    assert isinstance(event_kinds_mod.IGNORED_EVENT_KINDS, frozenset)
    assert len(event_kinds_mod.IGNORED_EVENT_KINDS) == 16
    assert prompts_mod._OPERATIONAL_EVENT_KINDS is event_kinds_mod.IGNORED_EVENT_KINDS
    assert prompts_mod._OPERATIONAL_EVENT_KINDS_SORTED == event_kinds_mod.IGNORED_EVENT_KINDS_SORTED
    assert replay_verify_mod.IGNORED_EVENT_KINDS == set(event_kinds_mod.IGNORED_EVENT_KINDS)

    # PY-2 engine-owned mutation entrypoints exist.
    assert callable(social_ties_mod.strengthen_tie)
    assert callable(social_ties_mod.insert_tie)
    assert callable(healthcare_mod.apply_healthcare_intervention)
    assert callable(arrivals_mod.admit_arrival_citizen)
    assert callable(arrivals_mod.seed_arrival_ties_and_beliefs)
    assert callable(arrivals_mod.apply_persona_enrichment)
    assert callable(labor_mod.Labor.enforce_wage_floor)
    assert callable(credit_mod.Bank.expire_stale_applications)


def test_p2b_compat_exports_identity_checks_and_monkeypatch_seams(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Runtime & actions rely on __func__ identity directly on the facade class.
    assert "_decide_one" in runtime_mod.AgentRuntime.__dict__
    assert "_do_do_nothing" in actions_mod.ActionExecutor.__dict__
    assert "_checkpoint_write" in loop_mod.World.__dict__

    # Re-exported symbols remain addressable at historical import paths.
    for attr in ("VALID_TYPES", "ESTATE_BID_TYPES", "COMMUNICATION_TYPES", "_authorization_payload", "_json"):
        assert hasattr(actions_mod, attr), f"engine.actions missing {attr}"
    for attr in ("City", "CityError", "canonical_application", "DEFAULT_CITY_CONFIG"):
        assert hasattr(city_mod, attr), f"engine.city missing {attr}"
    for attr in ("COMPILER_VERSION", "COMPILER_VERSIONS", "DecisionMenu", "_integer"):
        assert hasattr(decision_candidates, attr), f"agents.decision_candidates missing {attr}"
    for attr in ("Adapter", "AdapterHTTPError", "AdapterResult", "AdapterTimeoutError", "ScriptedAdapter", "MockAdapter"):
        assert hasattr(adapters_mod, attr), f"llm.adapters missing {attr}"
    for attr in ("_decision_output_budget", "_bounded", "_gather_fail_fast", "_STATIC_OBSERVATION_TEXT"):
        assert hasattr(runtime_mod, attr) or hasattr(runtime_mod.AgentRuntime, attr)
    for attr in ("ParticipantService", "ParticipantError", "PARTICIPANT_TYPES"):
        assert hasattr(participant_mod, attr), f"agents.participant missing {attr}"
    for attr in ("build_llm_stats", "compute_cache_hit_rate", "write_llm_stats_json", "_UndoDict", "_UndoSet"):
        assert hasattr(gateway_mod, attr), f"llm.gateway missing {attr}"

    # Dynamic monkeypatch seams propagate through extracted mixins.
    fixed_dt = datetime(2026, 9, 7, tzinfo=timezone.utc)

    class FixedClock(datetime):
        @classmethod
        def now(cls, tz=None):
            return fixed_dt

    monkeypatch.setattr(gateway_mod, "datetime", FixedClock)
    assert gateway_mod.Gateway._datetime_cls() is FixedClock
    assert gateway_mod.Gateway._datetime_cls().now(timezone.utc) == fixed_dt

    monkeypatch.setattr(external_mod, "_now", lambda: fixed_dt)
    monkeypatch.setattr(external_mod, "MAX_OAUTH_CLIENTS", 7)
    assert external_mod.ExternalAgentService._current_time() == fixed_dt
    assert external_mod.ExternalAgentService._current_iso() == fixed_dt.isoformat()
    assert external_mod.ExternalAgentService._max_oauth_clients() == 7

    sentinel = object()
    monkeypatch.setattr(loop_mod, "sample_persona", lambda *_a, **_k: sentinel)
    assert loop_mod.World._sample_persona(None, n_outlets=2) is sentinel
