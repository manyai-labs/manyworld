"""Tests for Semantics 31 city pressure telemetry, prompts, external turns, and scripted growth."""
from __future__ import annotations

import asyncio
from pathlib import Path

from agents.memory import Memory
from agents.policies import citizen_decision, founder_decision
from agents.prompts import ContextBuilder
from engine.store import Store
from run_config import load_config
from world.loop import World


def _s31_growth_config() -> dict:
    return {
        "seed": 3103,
        "kernel_version": 2,
        "engine_semantics_version": 31,
        "population": {"size": 75, "baseline_citizens_core": True},
        "banks": {"count": 1, "names": ["Civic Bank"], "initial_reserve_ratio": 0.7},
        "firms": {"count": 4, "listed": 1, "target_headcount": 3, "pay_interval_ticks": 30},
        "living_world": {
            "enabled": True,
            "core_agents": 90,
            "regions": [{
                "key": "foundersburg",
                "name": "Foundersburg",
                "currency": "NSD",
                "population": 75,
                "specialization": ["services", "technology"],
                "x": 0.30,
                "y": 0.45,
                "legal_ruleset": "northstar-us-inspired-1.0",
                "rate_ppm": 1_000_000,
            }],
        },
        "city": {"enabled": True, "residential_districts_per_region": 4, "business_permits": {"required": False}},
        "urban_development": {"enabled": True},
        "distress": {"enabled": True},
        "credit_bureau": {"enabled": True},
        "city_growth": {"enabled": True, "base_units_per_district": 16},
        "external_gateway": {"enabled": True},
        "llm": {"providers": {}, "default_route": {"provider": "scripted", "model": "scripted"}},
    }


def _make_world(db_path: Path, cfg: dict) -> World:
    store = Store(str(db_path))
    store.init_run_meta(db_path.stem, int(cfg.get("seed", 3103)), cfg)
    world = World(store, cfg)
    world.initialize()
    return world


def test_city_pressure_snapshots_and_housing_relief(tmp_path: Path):
    db_path = tmp_path / "growth.db"
    cfg = _s31_growth_config()
    world = _make_world(db_path, cfg)
    try:
        snaps = world.economy.city_growth.snapshot(1)
        assert len(snaps) == 1
        snap = snaps[0]
        assert snap["population"] >= 75
        assert snap["housing_occupancy_bps"] >= 9_000
        assert snap["market_rent_multiplier_bps"] > 10_000
        assert "housing" in snap["recommended_templates"]
        assert snap["expansion_signal"] in {"construct", "charter_city"}

        # Adding apartment blocks lowers housing occupancy & rent pressure.
        rid = snap["region_id"]
        for i in range(6):
            world.store.insert(
                "places",
                place_key=f"test:housing:{i}",
                region_id=rid,
                name=f"Residences {i}",
                kind="firm_workplace",
                owner_type="region",
                owner_id=rid,
                x=0.32,
                y=0.46,
                capacity=24,
                active=1,
                created_tick=1,
                metadata_json='{"building_type":"housing"}',
            )
        after = world.economy.city_growth.snapshot(2)[0]
        assert after["housing_occupancy_bps"] < snap["housing_occupancy_bps"]
        assert after["market_rent_multiplier_bps"] < snap["market_rent_multiplier_bps"]
    finally:
        world.store.close()


def test_s31_prompt_context_external_observe_and_scripted_policies(tmp_path: Path):
    db_path = tmp_path / "s31_ctx.db"
    cfg = _s31_growth_config()
    world = _make_world(db_path, cfg)
    try:
        world.economy.city_growth.snapshot(1)
        mem = Memory(world.store, cfg)
        builder = ContextBuilder(world.economy, mem, cfg)
        citizen = world.store.query_one("SELECT * FROM agents WHERE alive=1 AND kind='citizen' ORDER BY id LIMIT 1")
        ctx = builder.build(citizen, 2, retrieve_memories=False)
        lc = ctx["living_civilization"]
        assert "credit_profile" in lc
        assert "bankrupt_auctions" in lc
        assert len(lc["city_pressures"]) == 1
        # Multi-zone parcels visible on Semantics 31 (not truncated to 4 commercial parcels).
        zones = {p["zone_key"] for p in lc["urban"]["open_parcels"]}
        assert {"commercial", "residential", "civic"} <= zones

        system_prompt, _user_prompt = builder.render_prompt(ctx)
        assert "bid_bankrupt_asset" in system_prompt
        assert "file_personal_bankruptcy" in system_prompt

        # External gateway observe() surfaces Semantics 31 telemetry.
        gw = world.runtime.external
        created = gw.create_connection(
            tenant_id="t1", owner_id="u1", display_name="ExtObserver", tier="observer"
        )
        auth = gw.authenticate(created["credential"]["token"])
        obs = gw.observe(auth)
        assert "city_pressures" in obs and len(obs["city_pressures"]) == 1
        assert "bankrupt_auctions" in obs

        # Scripted citizen personal bankruptcy decision triggers when severely insolvent.
        insolvent_ctx = {
            "tick": 10,
            "agent": {"id": 99, "health": "healthy"},
            "state": {"checking_balance": 10_000, "savings_balance": 0, "debt": 300_000},
            "living_civilization": {
                "credit_profile": {
                    "can_file_bankruptcy": True,
                    "shelter_status": "emergency_shelter",
                    "rent_arrears_cents": 7_500,
                }
            },
        }
        pb_decision = citizen_decision(insolvent_ctx)
        assert pb_decision["actions"][0]["type"] == "file_personal_bankruptcy"

        # Scripted founder builds housing when city pressure signals housing demand.
        founder_ctx = {
            "tick": 10,
            "agent": {"id": 10, "health": "healthy"},
            "state": {"checking_balance": 50_000},
            "my_firm": {
                "firm_id": 1,
                "name": "Apex Builders",
                "sector": "services",
                "cash": 500_000,
                "payroll": 10_000,
                "employees": 3,
                "target_headcount": 3,
                "inventory": 50,
                "price": 500,
                "unit_cost": 180,
                "recent_sales": 5,
                "region_id": 1,
                "currency_code": "NSD",
                "has_active_urban_project": False,
                "is_private": True,
            },
            "living_civilization": {
                "bankrupt_auctions": [],
                "city_pressures": [{
                    "region_id": 1,
                    "recommended_templates": ["housing"],
                    "expansion_signal": "construct",
                }],
                "urban": {
                    "open_parcels": [{"parcel_id": 9, "zone_key": "residential"}],
                    "templates": [{"template_key": "housing", "cost_cents": 60_000, "zone_key": "residential"}],
                },
                "cities": {"regions": [{"region_id": 1, "region_key": "foundersburg", "x": 0.3, "y": 0.45}]},
            },
        }
        f_decision = founder_decision(founder_ctx)
        assert any(a["type"] == "construct_building" and a["template_key"] == "housing" for a in f_decision["actions"])
    finally:
        world.store.close()


def test_founding_town_s31_profile_runs_cleanly(tmp_path: Path):
    cfg = load_config("runs/founding-town-s31.yaml")
    cfg["checkpoint_every"] = 0
    assert int(cfg["engine_semantics_version"]) == 31
    db_path = tmp_path / "founding_s31.db"
    world = _make_world(db_path, cfg)
    try:
        asyncio.run(world.run(4))
        ok, diag = world.economy.ledger.reconcile()
        assert ok is True, diag
        world.economy.distress.check_invariants()
        assert len(world.economy.city_growth.latest_pressures()) >= 1
    finally:
        world.store.close()
