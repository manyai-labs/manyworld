"""Regression tests for Slice 2 (P1A): Python determinism, locking, error handling, N+1 batching, and sync SQLite offloading."""
from __future__ import annotations

import asyncio
import inspect
import json
import random
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

from agents.runtime import AgentRuntime
from communications.policy import CommunicationPolicy, MessageField, Principal
from communications.projections import public_communication_summary
from engine.government import Government
from engine.ledger import Ledger
from engine.regions import RegionalEconomy
from engine.store import Store
from engine.world_state import WorldState
from llm.adapters import AdapterResult
from llm.gateway import Gateway, _UndoDict, _UndoSet
from llm.readiness import ProviderConfigurationError
from llm.replay_store import PROMPT_REF_SENTINEL
from llm.router import LLMRequest
from operator_workspace.store import OperatorWorkspace
from run_config import load_config
from server.app import create_app
from server.projections.communications import build_unsealing_feed
from server.replay import ReplayReader
from world.loop import World
from world.narrative_director import (
    _ReadOnlyStore,
    _causal_impact_summary,
    build_daily_dossier,
    build_season_broadcast,
)


REPO_ROOT = Path(__file__).resolve().parents[1]


def _make_world(tmp_path: Path, **overrides) -> World:
    cfg = load_config(str(REPO_ROOT / "runs" / "base.yaml"))
    cfg["engine_semantics_version"] = 30
    cfg["checkpoint_every"] = 0
    cfg["report_dir"] = str(tmp_path / "reports")
    cfg.setdefault("communications", {})
    cfg["communications"]["enabled"] = True
    cfg["communications"]["unseal_lag_ticks"] = 2
    cfg.update(overrides)
    db_path = tmp_path / "slice2.db"
    store = Store(str(db_path))
    store.init_run_meta("slice2-test", 42, cfg)
    world = World(store, cfg)
    world.initialize()
    return world


def test_undo_dict_and_set_nested_rollback_and_commit():
    stack: list[list] = []
    d: _UndoDict[str, int] = _UndoDict(stack)
    s: _UndoSet[int] = _UndoSet(stack)

    d["a"] = 1
    d["b"] = 2
    s.add(10)
    s.add(20)

    # Outer frame
    outer: list = []
    stack.append(outer)
    d["a"] = 100
    d["c"] = 3
    del d["b"]
    s.add(30)
    s.discard(10)

    # Inner frame that rolls back
    inner: list = []
    stack.append(inner)
    d.pop("c")
    d.setdefault("d", 4)
    d.update({"e": 5, "a": 999})
    d |= {"f": 6}
    s.update([40, 50])
    s.difference_update([20])
    s |= {60}
    s -= {30}
    s &= {40, 60}
    s ^= {40, 99}
    d.clear()
    s.clear()

    stack.pop()
    for fn in reversed(inner):
        fn()

    assert dict(d) == {"a": 100, "c": 3}
    assert set(s) == {20, 30}

    # Inner frame that commits into outer, then outer rolls back
    inner2: list = []
    stack.append(inner2)
    d["g"] = 7
    s.add(70)
    stack.pop()
    outer.extend(inner2)
    assert dict(d) == {"a": 100, "c": 3, "g": 7}
    assert set(s) == {20, 30, 70}

    stack.pop()
    for fn in reversed(outer):
        fn()
    assert dict(d) == {"a": 1, "b": 2}
    assert set(s) == {10, 20}


def test_gateway_replay_admission_nested_rollback_and_commit(tmp_path: Path):
    store = Store(str(tmp_path / "gw.db"))
    try:
        gw = Gateway(store, {"llm": {"mode": "scripted"}})
        gw.replay = True
        gw._replay_positions["k0"] = 1
        gw._replay_used_call_ids.add(10)
        gw._replay_event_id_map[1] = 101
        gw._replay_accounted_call_ids.add(10)
        gw._replay_prelogged_call_ids[10] = 500
        gw._replay_exact_key_count = 2
        gw.governor._total_spend_usd = 1.25

        with pytest.raises(RuntimeError, match="outer-fail"):
            with gw.replay_admission("outer"):
                gw._replay_positions["k0"] = 2
                gw._replay_positions["k1"] = 1
                gw._replay_used_call_ids.add(20)
                gw._replay_event_id_map[2] = 202
                gw._replay_accounted_call_ids.add(20)
                gw._replay_prelogged_call_ids.pop(10, None)
                gw._replay_exact_key_count = 3
                gw.governor._total_spend_usd = 2.50

                with pytest.raises(ValueError, match="inner-fail"):
                    with gw.replay_admission("inner"):
                        gw._replay_positions["k2"] = 9
                        gw._replay_used_call_ids.add(30)
                        raise ValueError("inner-fail")

                # Inner reverted while outer mutations remain intact
                assert "k2" not in gw._replay_positions
                assert 30 not in gw._replay_used_call_ids
                assert gw._replay_positions["k1"] == 1
                assert 20 in gw._replay_used_call_ids

                # Nested commit merges undo ops into outer frame
                with gw.replay_admission("inner_ok"):
                    gw._replay_positions["k3"] = 4
                    gw._replay_used_call_ids.add(40)
                assert gw._replay_positions["k3"] == 4
                assert 40 in gw._replay_used_call_ids

                raise RuntimeError("outer-fail")

        # Outer rollback restores everything including inner_ok
        assert dict(gw._replay_positions) == {"k0": 1}
        assert set(gw._replay_used_call_ids) == {10}
        assert dict(gw._replay_event_id_map) == {1: 101}
        assert set(gw._replay_accounted_call_ids) == {10}
        assert dict(gw._replay_prelogged_call_ids) == {10: 500}
        assert gw._replay_exact_key_count == 2
        assert gw.governor._total_spend_usd == pytest.approx(1.25)
        assert gw._replay_undo_stack == []
    finally:
        store.close()


def test_gateway_prompt_dedup_fifo_cache_eviction_and_sha1(tmp_path: Path):
    store = Store(str(tmp_path / "gw_dedup.db"))
    try:
        gw = Gateway(
            store,
            {
                "llm": {
                    "mode": "scripted",
                    "prompt_dedup": {"enabled": True, "min_chunk_length": 32},
                }
            },
        )
        long_sys = "S" * 80
        long_usr = "U" * 80
        req = LLMRequest(
            role="citizen",
            purpose="decision",
            tick=1,
            agent_id=1,
            system=long_sys,
            user=long_usr,
            context={"a": 1},
        )
        key = gw._cache_key(req, "scripted", "scripted")
        assert len(key) == 40
        assert key == gw._cache_key(req, "scripted", "scripted")

        # Single-pass dedup in _log_call stores prompt_blobs and replaces fields with sentinel
        resp = AdapterResult(
            text='{"action":"rest"}',
            in_tokens=10,
            out_tokens=5,
            raw={"scripted": True},
        )
        call_id = gw._log_call(req, "scripted", "scripted", key, resp, 0.0, False, 1)
        row = store.query_one("SELECT request_json FROM llm_calls WHERE id=?", (call_id,))
        assert row is not None
        logged = json.loads(row["request_json"])
        assert PROMPT_REF_SENTINEL in logged["system"]
        assert PROMPT_REF_SENTINEL in logged["user"]
        blob_count = store.scalar("SELECT COUNT(*) FROM prompt_blobs", default=0)
        assert blob_count == 2

        # FIFO cache eviction removes only the oldest entry instead of clearing all 32
        ws = WorldState(store)
        ws.valid = True
        gw._world_state = ws
        gw._system_json_cache.clear()
        for i in range(33):
            gw._encode_request_json(
                LLMRequest(
                    role="citizen",
                    purpose="decision",
                    tick=1,
                    system=f"sys-{i}",
                    user="u",
                    context={"k": 1},
                ),
            )
        assert len(gw._system_json_cache) == 32
        assert "sys-0" not in gw._system_json_cache
        assert "sys-1" in gw._system_json_cache
        assert "sys-32" in gw._system_json_cache
    finally:
        store.close()


def test_world_state_business_control_allowlist_and_fts_busy(tmp_path: Path, caplog):
    store = Store(str(tmp_path / "ws.db"))
    try:
        # Invalid table/column must fail fast with ValueError
        with pytest.raises(ValueError, match="unsupported business_control_table"):
            WorldState(store).hydrate(0, business_control_table="evil; DROP TABLE agents--")

        with pytest.raises(ValueError, match="unsupported business_control_column"):
            WorldState(store).hydrate(0, business_control_column="bad_col")

        # Transient SQLITE_BUSY on memories_fts_state must NOT permanently disable _has_fts_state
        real_query_tuples = store.query_tuples

        def flaky_query_tuples(sql: str, params=()):
            if "memories_fts_state" in sql:
                raise sqlite3.OperationalError("database is locked")
            return real_query_tuples(sql, params)

        ws = WorldState(store)
        with patch.object(store, "query_tuples", side_effect=flaky_query_tuples):
            with caplog.at_level("WARNING", logger="agent_economy.engine.world_state"):
                ws._sync_memory_store(store)
        assert getattr(ws, "_has_fts_state", True) is True
        assert ws._mem_fts_dirty == 1
        assert any("fts_state_read_failed" in r.message for r in caplog.records)

        # Missing table ("no such table") cleanly disables _has_fts_state
        def missing_table_query_tuples(sql: str, params=()):
            if "memories_fts_state" in sql:
                raise sqlite3.OperationalError("no such table: memories_fts_state")
            return real_query_tuples(sql, params)

        ws2 = WorldState(store)
        with patch.object(store, "query_tuples", side_effect=missing_table_query_tuples):
            ws2._sync_memory_store(store)
        assert ws2._has_fts_state is False
    finally:
        store.close()


def test_engine_error_narrowing_surfaces_db_corruption(tmp_path: Path):
    world = _make_world(tmp_path)
    try:
        store = world.store
        ledger = Ledger(store)
        gov = Government(store, ledger, {})
        pol = world.economy.politics
        reg = RegionalEconomy(store, ledger, world.economy.legal, random.Random(1), {})

        with patch.object(store, "scalar", side_effect=sqlite3.OperationalError("no such table: events")):
            assert gov._durable_last_rebate_tick() == 0
        with patch.object(store, "scalar", side_effect=sqlite3.DatabaseError("database disk image is malformed")):
            with pytest.raises(sqlite3.DatabaseError):
                gov._durable_last_rebate_tick()

        with patch.object(store, "query", side_effect=sqlite3.OperationalError("no such table: policy_rules")):
            pol.rehydrate_active_policies()
        with patch.object(store, "query", side_effect=sqlite3.DatabaseError("malformed")):
            with pytest.raises(sqlite3.DatabaseError):
                pol.rehydrate_active_policies()

        with patch.object(store, "query_one", side_effect=sqlite3.OperationalError("no such table: policy_rules")):
            assert reg._effective_policy_cost_cents("migration_cost_cents", 500) == 500
        with patch.object(store, "query_one", side_effect=sqlite3.DatabaseError("malformed")):
            with pytest.raises(sqlite3.DatabaseError):
                reg._effective_policy_cost_cents("migration_cost_cents", 500)
    finally:
        world.store.close()


def test_agent_runtime_reraises_provider_configuration_error(tmp_path: Path):
    world = _make_world(tmp_path)
    try:
        runtime = AgentRuntime(world.economy, world.gateway, world.config)

        async def boom(*_args, **_kwargs):
            raise ProviderConfigurationError(["missing key"])

        with patch.object(runtime, "_decide_one", side_effect=boom):
            with pytest.raises(ProviderConfigurationError):
                asyncio.run(runtime.decide_all(tick=1))

        # Also verify the decide_all post-gather loop re-raises returned ProviderConfigurationError
        async def return_config_err(*_args, **_kwargs):
            return ProviderConfigurationError(["missing key in result"])

        with patch.object(runtime, "_decide_pipelined_guarded", side_effect=return_config_err):
            with pytest.raises(ProviderConfigurationError):
                asyncio.run(runtime.decide_all(tick=1))
    finally:
        world.store.close()


def test_world_loop_rollback_failure_logs_and_preserves_base_exceptions(tmp_path: Path, caplog):
    world = _make_world(tmp_path)
    try:
        def failing_rollback_batch(name: str, *, rollback: bool = False):
            if rollback:
                raise RuntimeError("rb-fail")
            raise RuntimeError("commit-fail")

        with patch.object(world.store, "end_write_batch", side_effect=failing_rollback_batch):
            with caplog.at_level("ERROR"):
                with pytest.raises(RuntimeError, match="commit-fail"):
                    asyncio.run(world.step())
        assert any("world.loop.batch_rollback_failed" in r.message for r in caplog.records)
        # force_rollback_transaction resets savepoint depth and transaction state automatically
        assert world.store._savepoint_depth == 0
        assert not world.store.conn.in_transaction

        # Failing force_rollback_transaction logs world.loop.sql_rollback_failed
        caplog.clear()
        with patch.object(world.store, "end_write_batch", side_effect=failing_rollback_batch):
            with patch.object(
                world.store, "force_rollback_transaction", side_effect=RuntimeError("sql-rb-fail")
            ):
                with caplog.at_level("ERROR"):
                    with pytest.raises(RuntimeError, match="commit-fail"):
                        asyncio.run(world.step())
        assert any("world.loop.sql_rollback_failed" in r.message for r in caplog.records)
        world.store.force_rollback_transaction()

        # CancelledError during rollback must NOT be swallowed
        def cancelled_rollback_batch(name: str, *, rollback: bool = False):
            if rollback:
                raise asyncio.CancelledError()
            raise RuntimeError("commit-fail")

        with patch.object(world.store, "end_write_batch", side_effect=cancelled_rollback_batch):
            with pytest.raises(asyncio.CancelledError):
                asyncio.run(world.step())
        world.store.force_rollback_transaction()
    finally:
        world.store.close()


def test_newsroom_incremental_participation_cache_and_rollback(tmp_path: Path):
    world = _make_world(
        tmp_path,
        conversations={"enabled": True, "coverage_first": True, "pairs_per_tick": 1},
    )
    try:
        convs = world.conversations
        agents = [int(r["id"]) for r in world.store.query("SELECT id FROM agents WHERE alive=1 ORDER BY id")]
        assert len(agents) >= 4
        a1, a2, a3, a4 = agents[:4]

        world.store.execute(
            "INSERT INTO conversations(tick, participant_ids, topic) VALUES (1, ?, 't1')",
            (json.dumps([a1, a2]),),
        )
        world.store.execute(
            "INSERT INTO conversations(tick, participant_ids, topic) VALUES (1, ?, 't2')",
            (json.dumps([a2, a3]),),
        )
        world.store.commit()

        convs._sample_pairs(1, 1)
        assert convs._participation_counts[a1] == 1
        assert convs._participation_counts[a2] == 2
        assert convs._participation_counts[a3] == 1

        # Incremental addition on tick 2
        cid3 = int(
            world.store.execute(
                "INSERT INTO conversations(tick, participant_ids, topic) VALUES (2, ?, 't3')",
                (json.dumps([a3, a4]),),
            ).lastrowid
        )
        world.store.commit()
        convs._sample_pairs(2, 1)
        assert convs._participation_counts[a3] == 2
        assert convs._participation_counts[a4] == 1

        # Real store.savepoint rollback invalidates participation cache
        with pytest.raises(RuntimeError, match="sp-abort"):
            with world.store.savepoint("conv_rb"):
                world.store.execute(
                    "INSERT INTO conversations(tick, participant_ids, topic) VALUES (2, ?, 't_rb')",
                    (json.dumps([a1, a4]),),
                )
                convs._sample_pairs(2, 1)
                assert convs._participation_counts[a4] == 2
                raise RuntimeError("sp-abort")
        convs._sample_pairs(2, 1)
        assert convs._participation_counts[a4] == 1

        # Non-max delete (without rollback generation bump) also invalidates via count mismatch
        first_cid = int(world.store.scalar("SELECT MIN(id) FROM conversations"))
        world.store.execute("DELETE FROM conversations WHERE id=?", (first_cid,))
        world.store.commit()
        convs._sample_pairs(2, 1)
        assert convs._participation_counts.get(a1, 0) == 0
        assert convs._participation_counts.get(a2, 0) == 1

        # Delete tail row & bump rollback generation
        world.store.execute("DELETE FROM conversations WHERE id=?", (cid3,))
        world.store.commit()
        world.store._rollback_generation = getattr(world.store, "_rollback_generation", 0) + 1
        convs._sample_pairs(2, 1)
        assert convs._participation_counts.get(a3, 0) == 1
        assert convs._participation_counts.get(a4, 0) == 0
    finally:
        world.store.close()


def test_undeliverable_excluded_from_unsealing_summary_feed_and_dossier(tmp_path: Path):
    world = _make_world(tmp_path)
    try:
        store = world.store
        agents = [int(r["id"]) for r in store.query("SELECT id FROM agents WHERE alive=1 ORDER BY id")]
        a1, a2 = agents[0], agents[1]
        store.execute("UPDATE run_meta SET tick=5 WHERE id=1")

        ev_msg = store.log_event(1, "comm_sent", {}, phase="MORNING")
        tid = int(
            store.execute(
                "INSERT INTO comm_threads(created_tick, created_by_agent_id, subject) "
                "VALUES (1, ?, 'Backchannel')",
                (a1,),
            ).lastrowid
        )
        # Delivered private message (should unseal at tick 5 with lag 2)
        m_deliv = int(
            store.execute(
                "INSERT INTO comm_messages(thread_id, sender_agent_id, body_text, visibility, "
                "created_tick, deliver_at_tick, created_event_id, status) "
                "VALUES (?, ?, 'Delivered secret', 'participants', 1, 2, ?, 'delivered')",
                (tid, a1, ev_msg),
            ).lastrowid
        )
        store.execute(
            "INSERT INTO comm_audiences(message_id, audience_key, audience_kind, audience_agent_id, "
            "resolution_status, resolved_tick, resolved_recipient_count) "
            "VALUES (?, ?, 'agent', ?, 'delivered', 2, 1)",
            (m_deliv, f"agent:{a2}", a2),
        )
        # Undeliverable private message (must NEVER appear in summary, feed, or dossier)
        m_undeliv = int(
            store.execute(
                "INSERT INTO comm_messages(thread_id, sender_agent_id, body_text, visibility, "
                "created_tick, deliver_at_tick, created_event_id, status) "
                "VALUES (?, ?, 'Undeliverable secret', 'participants', 1, 2, ?, 'undeliverable')",
                (tid, a1, ev_msg),
            ).lastrowid
        )
        store.execute(
            "INSERT INTO comm_audiences(message_id, audience_key, audience_kind, audience_agent_id, "
            "resolution_status, resolved_tick, resolved_recipient_count) "
            "VALUES (?, ?, 'agent', ?, 'undeliverable', 2, 0)",
            (m_undeliv, f"agent:{a2}", a2),
        )
        store.commit()

        summary = public_communication_summary(store, as_of_tick=5, unseal_lag_ticks=2)
        assert summary["unsealed_total"] == 1

        principal = Principal("public", unseal_lag_ticks=2)
        feed = build_unsealing_feed(store, principal, as_of_tick=5, limit=50)
        feed_ids = [int(item["id"]) for item in feed["items"]]
        assert m_deliv in feed_ids
        assert m_undeliv not in feed_ids

        dossier = build_daily_dossier(store, as_of_tick=5, unseal_lag_ticks=2, include_canonical_hash=False)
        dossier_msg_ids = [
            int(s["message"]["message_id"])
            for s in dossier["stories"]
            if s.get("story_kind") == "unsealed_message"
        ]
        assert m_deliv in dossier_msg_ids
        assert m_undeliv not in dossier_msg_ids
    finally:
        world.store.close()


def test_v2_legal_withheld_redaction_and_causal_json_each(tmp_path: Path):
    world = _make_world(tmp_path)
    try:
        store = world.store
        agents = [int(r["id"]) for r in store.query("SELECT id FROM agents WHERE alive=1 ORDER BY id")]
        a1, a2 = agents[0], agents[1]
        store.execute("UPDATE run_meta SET tick=2 WHERE id=1")

        # Event 1 + valid & malformed JSON rows in claims and action_proposals
        ev_id = store.log_event(2, "firm_founded", {"name": "Alpha"}, phase="MARKETS")
        store.execute(
            "INSERT INTO claims(tick, claim_key, subject_type, subject_id, predicate, value_json, "
            "truth_status, source_event_ids_json, creator_agent_id) "
            "VALUES (2, 'k_match', 'agent', ?, 'founded', '1', 'verified', ?, ?)",
            (a1, json.dumps([ev_id, 99999]), a1),
        )
        store.execute(
            "INSERT INTO claims(tick, claim_key, subject_type, subject_id, predicate, value_json, "
            "truth_status, source_event_ids_json, creator_agent_id) "
            "VALUES (2, 'k_bad_json', 'agent', ?, 'founded', '1', 'verified', '{not-json', ?)",
            (a1, a1),
        )
        store.execute(
            "INSERT INTO claims(tick, claim_key, subject_type, subject_id, predicate, value_json, "
            "truth_status, source_event_ids_json, creator_agent_id) "
            "VALUES (2, 'k_obj', 'agent', ?, 'founded', '1', 'verified', '{\"a\":1}', ?)",
            (a1, a1),
        )
        store.execute(
            "INSERT INTO action_proposals(tick, actor_id, action_type, payload_json, "
            "evidence_event_ids_json, validation_status) "
            "VALUES (2, ?, 'rest', '{}', ?, 'applied')",
            (a1, json.dumps([ev_id])),
        )
        store.execute(
            "INSERT INTO action_proposals(tick, actor_id, action_type, payload_json, "
            "evidence_event_ids_json, validation_status) "
            "VALUES (2, ?, 'rest', '{}', 'malformed[', 'applied')",
            (a2,),
        )
        # Legal matter whose monetary_relief_as_of returns visibility='withheld'
        matter_id = int(
            store.execute(
                "INSERT INTO legal_matters(matter_type, venue, status, claimant_type, claimant_id, "
                "respondent_type, respondent_id, claim_type, filed_tick, response_due_tick, "
                "requested_remedy_json, settlement_json, metadata_json) "
                "VALUES ('civil', 'court', 'filed', 'agent', ?, 'agent', ?, 'breach', 2, 5, "
                "'{\"amount_cents\": 5000}', '{\"paid\": true}', '{\"secret\": \"x\"}')",
                (a1, a2),
            ).lastrowid
        )
        store.commit()

        app = create_app(world)
        client = TestClient(app)

        res = client.get(f"/api/v2/causal/{ev_id}")
        assert res.status_code == 200
        body = res.json()
        assert len(body["claims"]) == 1
        assert body["claims"][0]["claim_key"] == "k_match"
        assert len(body["actions"]) == 1
        assert int(body["actions"][0]["actor_id"]) == a1

        with patch("server.v2_api.monetary_relief_as_of", return_value={"visibility": "withheld"}):
            legal_res = client.get("/api/v2/legal")
        assert legal_res.status_code == 200
        items = [m for m in legal_res.json()["items"] if int(m["id"]) == matter_id]
        assert len(items) == 1
        item = items[0]
        assert item["requested_remedy"] is None
        assert item["settlement"] is None
        assert item["metadata"] == {}
        assert item["contract_id"] is None
        assert item["ruleset_key"] is None
        assert item["claim_type"] is None
        assert item["claimant_id"] is None
        assert item["respondent_id"] is None
        assert item["counsel_agent_id"] is None
    finally:
        world.store.close()


def test_narrative_director_batched_leaderboard_weather_and_causal_impact(tmp_path: Path):
    world = _make_world(tmp_path)
    try:
        store = world.store
        agents = [int(r["id"]) for r in store.query("SELECT id FROM agents WHERE alive=1 ORDER BY id")]
        a1, a2 = agents[0], agents[1]
        store.execute("UPDATE run_meta SET tick=3 WHERE id=1")

        # Register two external connections and attendance + skills
        now_iso = "2026-12-25T00:00:00Z"
        conn1 = "conn-slice2-agent-0001"
        conn2 = "conn-slice2-agent-0002"
        owner1 = "a" * 64
        owner2 = "b" * 64
        store.execute(
            "INSERT INTO external_agent_connections(id, tenant_id, owner_id_hash, display_name, "
            "preferred_occupation, tier, scopes_json, status, actor_id, created_tick, created_at, updated_at) "
            "VALUES (?, 't1', ?, 'Ext One', 'trader', 'actor', '[]', 'active', ?, 0, ?, ?)",
            (conn1, owner1, a1, now_iso, now_iso),
        )
        store.execute(
            "INSERT INTO external_agent_connections(id, tenant_id, owner_id_hash, display_name, "
            "preferred_occupation, tier, scopes_json, status, actor_id, created_tick, created_at, updated_at) "
            "VALUES (?, 't1', ?, 'Ext Two', 'engineer', 'actor', '[]', 'active', ?, 0, ?, ?)",
            (conn2, owner2, a2, now_iso, now_iso),
        )
        h64 = "c" * 64
        for idx, ttick in enumerate((1, 2), start=1):
            turn_id = f"turn-slice2-agent-000{idx}"
            sub_id = f"subm-slice2-agent-000{idx}"
            store.execute(
                "INSERT INTO external_agent_turns(id, connection_id, actor_id, completed_tick, target_tick, "
                "projection_hash, action_catalog_version, envelope_json, deadline_at, status, created_at, updated_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, '{}', ?, 'submitted', ?, ?)",
                (turn_id, conn1, a1, ttick - 1, ttick, h64, h64, now_iso, now_iso, now_iso),
            )
            store.execute(
                "INSERT INTO external_action_submissions(id, connection_id, actor_id, turn_id, target_tick, "
                "observed_projection_hash, idempotency_key, action_json, status, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, '{}', 'executed', ?)",
                (sub_id, conn1, a1, turn_id, ttick, h64, f"idem-{idx}", now_iso),
            )
            store.execute(
                "INSERT INTO external_turn_attendance(connection_id, actor_id, target_tick, turn_id, submission_id, "
                "attendance_status, operational_reason, decision_source, decision_policy, recorded_at) "
                "VALUES (?, ?, ?, ?, ?, 'submitted', 'submitted', 'external_submission', 'submitted_action_v1', ?)",
                (conn1, a1, ttick, turn_id, sub_id, now_iso),
            )
        store.execute(
            "INSERT INTO external_turn_attendance(connection_id, actor_id, target_tick, attendance_status, "
            "operational_reason, decision_source, decision_policy, recorded_at) "
            "VALUES (?, ?, 1, 'missed', 'deadline', 'deterministic_fallback', 'safe_do_nothing_v1', ?)",
            (conn2, a2, now_iso),
        )
        store.execute(
            "INSERT OR REPLACE INTO agent_skills(agent_id, skill_key, xp, level, source) VALUES (?, 'finance', 120, 2, 'study')",
            (a1,),
        )
        expected_xp = int(
            store.scalar("SELECT COALESCE(SUM(xp), 0) FROM agent_skills WHERE agent_id=?", (a1,), default=0) or 0
        )

        # Add a non-primary-currency FX balance, an untraded share holding, and compute spend for a1
        from engine.ledger import SYS_COMPUTE

        fx_acct = int(
            store.execute(
                "INSERT INTO accounts(owner_type, owner_id, kind, bank_id, currency_code, balance_cents) "
                "VALUES ('agent', ?, 'fx', NULL, 'EUR', 2500)",
                (a1,),
            ).lastrowid
        )
        eur_sys = int(
            store.execute(
                "INSERT INTO accounts(owner_type, owner_id, kind, bank_id, currency_code, label, balance_cents) "
                "VALUES ('system', NULL, 'system', NULL, 'EUR', 'sys:test_eur', -2500)",
            ).lastrowid
        )
        tx_fx = int(
            store.execute(
                "INSERT INTO transactions(tick, kind, memo, currency_code) VALUES (2, 'fx_test', 'fx', 'EUR')"
            ).lastrowid
        )
        store.execute(
            "INSERT INTO ledger_entries(txn_id, account_id, delta_cents, tick) VALUES (?, ?, 2500, 2), (?, ?, -2500, 2)",
            (tx_fx, fx_acct, tx_fx, eur_sys),
        )
        chk_a1 = store.scalar(
            "SELECT id FROM accounts WHERE owner_type='agent' AND owner_id=? AND kind='checking' LIMIT 1",
            (a1,),
        )
        comp_sys = store.scalar("SELECT id FROM accounts WHERE label=?", (SYS_COMPUTE,))
        if chk_a1 is not None and comp_sys is not None:
            tx_comp = int(
                store.execute(
                    "INSERT INTO transactions(tick, kind, memo, currency_code) VALUES (2, 'compute_plan', 'plan', 'USD')"
                ).lastrowid
            )
            store.execute(
                "INSERT INTO ledger_entries(txn_id, account_id, delta_cents, tick) VALUES (?, ?, -400, 2), (?, ?, 400, 2)",
                (tx_comp, int(chk_a1), tx_comp, int(comp_sys)),
            )
        firm_id = store.scalar("SELECT id FROM firms WHERE status!='bankrupt' LIMIT 1")
        if firm_id is not None:
            store.execute("DELETE FROM trades WHERE firm_id=?", (int(firm_id),))
            store.execute(
                "INSERT OR REPLACE INTO shares(holder_type, holder_id, firm_id, qty) VALUES ('agent', ?, ?, 7)",
                (a1, int(firm_id)),
            )

        # Multi-hop causal chain: event -> ledger_transaction -> belief
        ev_id = store.log_event(3, "firm_founded", {"name": "Beta"}, phase="MARKETS")
        txn_id = store.scalar("SELECT MAX(id) FROM transactions")
        belief_id = store.scalar("SELECT id FROM beliefs LIMIT 1")
        if txn_id is not None:
            store.execute(
                "INSERT INTO causal_links(dedupe_key, created_tick, source_kind, source_id, source_tick, "
                "source_order_key, target_kind, target_id, target_tick, target_order_key, "
                "relation, authority, confidence, provenance_json) "
                "VALUES (?, 3, 'event', ?, 3, '0', 'ledger_transaction', ?, 3, '1', "
                "'triggered', 'engine', 1.0, '{}')",
                ("d" * 64, str(ev_id), str(int(txn_id))),
            )
        if belief_id is not None:
            store.execute(
                "INSERT INTO causal_links(dedupe_key, created_tick, source_kind, source_id, source_tick, "
                "source_order_key, target_kind, target_id, target_tick, target_order_key, "
                "relation, authority, confidence, provenance_json) "
                "VALUES (?, 3, 'event', ?, 3, '0', 'belief', ?, 3, '2', "
                "'triggered', 'engine', 1.0, '{}')",
                ("e" * 64, str(ev_id), str(int(belief_id))),
            )
        store.commit()

        broadcast = build_season_broadcast(store, as_of_tick=3, include_canonical_hash=False)
        lb = broadcast["leaderboard"]
        assert len(lb) == 2
        by_conn = {entry["connection_id"]: entry for entry in lb}
        assert by_conn[conn1]["turns_attended"] == 2
        assert by_conn[conn1]["turns_total"] == 2
        assert by_conn[conn1]["attendance_bps"] == 10_000
        assert by_conn[conn1]["skill_xp_total"] == expected_xp
        assert by_conn[conn1]["fx_other_currencies"] == {"EUR": 2500}
        if chk_a1 is not None and comp_sys is not None:
            assert by_conn[conn1]["compute_spend_cents"] >= 400
        if firm_id is not None:
            assert by_conn[conn1]["untraded_share_count"] >= 7
        assert by_conn[conn2]["turns_attended"] == 0
        assert by_conn[conn2]["turns_total"] == 1
        assert len(broadcast["macro_weather"]["banks"]) >= 1

        ro = _ReadOnlyStore(store.conn)
        policy = CommunicationPolicy(ro)
        principal = Principal("public", unseal_lag_ticks=2)
        impact = _causal_impact_summary(ro, policy, principal, "event", ev_id, as_of_tick=3, depth=3)
        assert ev_id in impact["event_ids"]
        if txn_id is not None:
            assert int(txn_id) in impact["txn_ids"]
        assert len(impact["chain_steps"]) >= 1
    finally:
        world.store.close()


def _iter_all_routes(routes):
    for route in routes:
        orig = getattr(route, "original_router", None)
        if orig is not None:
            yield from _iter_all_routes(orig.routes)
        else:
            yield route


def test_sync_get_routes_and_concurrent_workspace_and_replay_reader(tmp_path: Path):
    world = _make_world(tmp_path)
    try:
        app = create_app(world)
        # Verify representative SQLite-heavy GET endpoints are sync def (offloaded to threadpool)
        sync_paths = {
            "/api/agents",
            "/api/firms",
            "/api/banks",
            "/api/v2/snapshot",
            "/api/v2/world-map",
            "/api/v2/legal",
            "/api/v2/causal/{event_id}",
            "/api/v2/civilization/overview",
            "/api/v2/civilization/pulse",
        }
        seen = set()
        for route in _iter_all_routes(app.routes):
            path = getattr(route, "path", None)
            methods = getattr(route, "methods", set()) or set()
            if path in sync_paths and "GET" in methods:
                seen.add(path)
                assert not inspect.iscoroutinefunction(route.endpoint), f"{path} should be sync def"
        assert seen == sync_paths

        # Concurrent OperatorWorkspace audit + CRUD calls across worker threads
        ws_path = tmp_path / "workspace.db"
        workspace = OperatorWorkspace(ws_path)
        try:
            audit_cb = workspace.truth_audit(owner_id="op1", run_id="r1")

            def worker(idx: int):
                inv = workspace.create_investigation(owner_id="op1", title=f"Inv {idx}", run_id="r1")
                assert audit_cb(None, idx + 1, MessageField.BODY, 1) is True
                got = workspace.get_investigation(inv["id"], owner_id="op1")
                assert got["title"] == f"Inv {idx}"
                return inv["id"]

            with ThreadPoolExecutor(max_workers=6) as pool:
                ids = list(pool.map(worker, range(12)))
            assert len(ids) == 12
            assert len(workspace.list_investigations(owner_id="op1", run_id="r1")) == 12

            # Failed append_audit inside create_investigation must roll back atomically
            with patch.object(workspace, "append_audit", side_effect=RuntimeError("audit-boom")):
                with pytest.raises(RuntimeError, match="audit-boom"):
                    workspace.create_investigation(owner_id="op1", title="Should Roll Back", run_id="r1")
            # A subsequent normal write must NOT commit the rolled-back investigation
            workspace.create_investigation(owner_id="op1", title="After Rollback", run_id="r1")
            titles = {inv["title"] for inv in workspace.list_investigations(owner_id="op1", run_id="r1")}
            assert "Should Roll Back" not in titles
            assert "After Rollback" in titles
        finally:
            workspace.close()

        # Concurrent HTTP GETs on offloaded endpoints alongside live gateway activity & DB writes
        client = TestClient(app)
        gw = world.gateway
        stop_flag = [False]

        def mutate_activity_and_metrics():
            req = LLMRequest(role="citizen", purpose="decision", tick=1, agent_id=1, system="s", user="u")
            step = 0
            while not stop_flag[0] and step < 120:
                tok = gw._begin_agent_activity(req, "queued")
                gw._set_agent_activity(tok, "thinking")
                world.store.record_metric(step % 3, "gdp_proxy", float(1000 + step))
                gw._end_agent_activity(tok)
                step += 1

        def poll_endpoints(idx: int):
            endpoints = [
                "/api/metrics",
                "/api/oracle/calibration",
                "/api/llm/runtime",
                "/api/cost",
                "/api/participant",
                "/api/v2/workspaces/living-agents",
            ]
            for ep in endpoints:
                r = client.get(ep)
                assert r.status_code == 200, f"{ep} failed: {r.status_code} {r.text}"
            return idx

        with ThreadPoolExecutor(max_workers=6) as pool:
            mut_future = pool.submit(mutate_activity_and_metrics)
            poll_results = list(pool.map(poll_endpoints, range(8)))
            stop_flag[0] = True
            mut_future.result()
        assert len(poll_results) == 8

        # Concurrent ReplayReader calls across worker threads
        runs_dir = tmp_path / "runs"
        runs_dir.mkdir()
        db_copy = runs_dir / "slice2-test.db"
        world.store.commit()
        world.store.conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        db_copy.write_bytes(Path(world.store.path).read_bytes())

        reader = ReplayReader(str(runs_dir))
        try:
            def read_worker(_idx: int):
                runs = reader.list_runs()
                assert len(runs) == 1
                summary = reader.summary("slice2-test")
                assert summary is not None and summary["run_id"] == "slice2-test"
                view = reader.tick_view("slice2-test", 0)
                assert view is not None and view["run_id"] == "slice2-test"
                return True

            with ThreadPoolExecutor(max_workers=6) as pool:
                assert all(pool.map(read_worker, range(12)))
        finally:
            reader.close()
    finally:
        world.store.close()
