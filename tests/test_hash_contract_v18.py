"""Verification tests for Semantics 31, migration v042, and hash-contract-v18."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from engine.migrations import registry as migration_registry
from engine.migrations.v042_distress_credit_and_growth import TABLES as V042_TABLES
from engine.migrations.v042_distress_credit_and_growth import verify as v042_verify
from engine.schema import SCHEMA_VERSION
from engine.semantics import (
    CURRENT_ENGINE_SEMANTICS_VERSION,
    DISTRESS_CREDIT_GROWTH_SEMANTICS_VERSION,
    SUPPORTED_ENGINE_SEMANTICS,
    is_distress_credit_growth_semantics,
)
from engine.store import Store
from research.hashing import (
    DISTRESS_CREDIT_GROWTH_CONTRACT_PATH,
    EXTERNAL_RESEARCH_CONTRACT_PATH,
    HashContractError,
    canonical_hashes,
    contract_row_filter,
    load_hash_contract,
    verify_hash_contract,
)


def test_semantics31_constants_and_helper():
    assert DISTRESS_CREDIT_GROWTH_SEMANTICS_VERSION == 31
    assert CURRENT_ENGINE_SEMANTICS_VERSION == 31
    assert 31 in SUPPORTED_ENGINE_SEMANTICS
    assert is_distress_credit_growth_semantics(31) is True
    assert is_distress_credit_growth_semantics(30) is False
    assert is_distress_credit_growth_semantics({"engine_semantics_version": 31}) is True
    assert is_distress_credit_growth_semantics({"engine_semantics_version": 30}) is False
    assert is_distress_credit_growth_semantics(None) is False
    assert is_distress_credit_growth_semantics({}) is False


def test_fresh_v42_schema_and_hash_contract_v18(tmp_path: Path):
    store = Store(str(tmp_path / "sem31.db"))
    try:
        store.init_run_meta("sem31", 42, {"engine_semantics_version": 31})
        assert SCHEMA_VERSION == 42
        v042_verify(store.conn)
        verified = verify_hash_contract(store)
        assert verified["contract_id"] == "hash-contract-v18"
        assert V042_TABLES <= set(verified["tables"]["authoritative"])
        hashes = canonical_hashes(store)
        assert hashes["contract_id"] == "hash-contract-v18"
    finally:
        store.close()


def test_v41_to_v42_upgrade_idempotent_and_v17_compatible(tmp_path: Path, monkeypatch):
    db_path = tmp_path / "sem30.db"
    original = migration_registry._MIGRATIONS
    before_v42 = tuple(m for m in original if m.version <= 41)
    with monkeypatch.context() as old:
        old.setattr(migration_registry, "_MIGRATIONS", before_v42)
        old.setattr("engine.schema.SCHEMA_VERSION", 41)
        old.setattr("engine.store.SCHEMA_VERSION", 41)
        s_old = Store(str(db_path))
        s_old.init_run_meta("sem30", 7, {"engine_semantics_version": 30})
        s_old.commit()
        s_old.close()

    s_new = Store(str(db_path))
    try:
        assert int(s_new.scalar("SELECT schema_version FROM run_meta WHERE id=1")) == 42
        v17 = load_hash_contract(EXTERNAL_RESEARCH_CONTRACT_PATH)
        verified = verify_hash_contract(s_new, v17)
        assert verified["contract_id"] == "hash-contract-v17"
        assert "<= 41" in contract_row_filter("schema_migrations", v17)
    finally:
        s_new.close()

    s_again = Store(str(db_path))
    try:
        assert int(s_again.scalar("SELECT MAX(version) FROM schema_migrations")) == 42
    finally:
        s_again.close()


def test_populated_v42_table_and_s31_rejected_under_v17_contract(tmp_path: Path):
    store = Store(str(tmp_path / "guard_v42.db"))
    try:
        store.init_run_meta("guard42", 1, {"engine_semantics_version": 30})
        rid = store.insert(
            "regions",
            region_key="test-city",
            name="Test City",
            currency_code="USD",
            population_target=50,
            specialization_json="[]",
            x=0.5,
            y=0.5,
            legal_ruleset="northstar-us-inspired-1.0",
            created_tick=0,
        )
        store.execute(
            "INSERT INTO city_pressure_snapshots("
            "tick,region_id,population,housing_occupancy_bps,market_rent_multiplier_bps,"
            "hospital_load_bps,university_load_bps,commercial_vacancy_bps,"
            "outer_ring_index,recommended_templates_json,expansion_signal"
            ") VALUES (1,?,10,5000,10000,1000,1000,5000,0,'[]','stable')",
            (rid,),
        )
        store.commit()
        v17 = load_hash_contract(EXTERNAL_RESEARCH_CONTRACT_PATH)
        with pytest.raises(HashContractError, match="hash-contract-v18"):
            verify_hash_contract(store, v17)
        store.set_meta(config_json=json.dumps({"engine_semantics_version": 31}))
        with pytest.raises(HashContractError, match="Semantics 31 requires hash-contract-v18"):
            verify_hash_contract(store, v17)
        assert load_hash_contract(DISTRESS_CREDIT_GROWTH_CONTRACT_PATH)["id"] == "hash-contract-v18"
    finally:
        store.close()


def test_semantics31_deterministic_replay_identical_canonical_hashes(tmp_path: Path):
    import asyncio
    from run_config import load_config
    from world.loop import World

    async def _run_once(db_path: Path) -> dict:
        cfg = load_config("runs/founding-town-s31.yaml")
        cfg["seed"] = 2031
        cfg["llm"] = {"mode": "scripted"}
        store = Store(str(db_path))
        try:
            store.init_run_meta("s31_replay", 2031, cfg)
            world = World(store, cfg)
            world.initialize()
            for _ in range(4):
                await world.step()
            hashes = canonical_hashes(store)
            assert hashes["contract_id"] == "hash-contract-v18"
            return hashes
        finally:
            store.close()

    h0 = asyncio.run(_run_once(tmp_path / "s31_replay_0.db"))
    h1 = asyncio.run(_run_once(tmp_path / "s31_replay_1.db"))
    assert h0 == h1
