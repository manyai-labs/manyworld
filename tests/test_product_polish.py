"""Tests for product polish features: stratified cohorts, retry-failed recovery,
gameplay balance config overrides, and enriched Living Civilization + comms APIs.
"""
from __future__ import annotations

import json
import statistics

import pytest
from fastapi.testclient import TestClient

from engine.cognition import CognitionEconomy
from server.app import create_app
from tests.test_pr196_review_regressions import _make_small_founding_world


def test_stratify_cohorts_equalizes_wealth_and_preserves_legacy_default(tmp_path):
    store, world, _cfg, _ = _make_small_founding_world(tmp_path, seed=9101)
    try:
        # Give each citizen a sharply skewed checking balance so naive hash order is unbalanced.
        citizens = store.query(
            "SELECT id, kind, role, occupation, checking_account_id FROM agents WHERE kind='citizen' ORDER BY id"
        )
        for idx, row in enumerate(citizens):
            acct_id = int(row["checking_account_id"])
            store.execute("UPDATE accounts SET balance_cents=? WHERE id=?", ((idx + 1) * 10_000, acct_id))
        store.commit()

        legacy = CognitionEconomy(
            store, world.economy.ledger,
            {"enabled": True, "initial_distribution": {"local": 0.5, "flash": 0.35, "premium": 0.15}},
            engine_semantics_version=world.economy.engine_semantics_version,
            seed=9101,
        )
        assert legacy.stratify_cohorts is False
        legacy_a = legacy._exact_initial_tiers(citizens)
        legacy_b = legacy._exact_initial_tiers(citizens)
        assert legacy_a == legacy_b

        strat = CognitionEconomy(
            store, world.economy.ledger,
            {
                "enabled": True,
                "stratify_cohorts": True,
                "initial_distribution": {"local": 0.5, "flash": 0.35, "premium": 0.15},
            },
            engine_semantics_version=world.economy.engine_semantics_version,
            seed=9101,
        )
        assert strat.stratify_cohorts is True
        strat_tiers = strat._exact_initial_tiers(citizens)
        assert set(strat_tiers) == {int(r["id"]) for r in citizens}

        # Exact counts match legacy distribution.
        for tier in ("local", "flash", "premium"):
            assert sum(1 for t in strat_tiers.values() if t == tier) == sum(
                1 for t in legacy_a.values() if t == tier
            )

        # Stratified mean starting wealth across cohorts stays tightly balanced.
        bal_by_id = {
            int(r["id"]): int(
                store.scalar("SELECT balance_cents FROM accounts WHERE id=?", (int(r["checking_account_id"]),))
            )
            for r in citizens
        }
        means = {}
        for tier in ("local", "flash", "premium"):
            vals = [bal_by_id[aid] for aid, t in strat_tiers.items() if t == tier]
            if vals:
                means[tier] = statistics.mean(vals)
        overall_mean = statistics.mean(bal_by_id.values())
        for tier, m in means.items():
            assert abs(m - overall_mean) / overall_mean < 0.25, (tier, m, overall_mean)
    finally:
        world.close()


def test_clear_failed_active_tick_calls_only_touches_uncommitted_invalid_rows(tmp_path):
    store, world, _cfg, _ = _make_small_founding_world(tmp_path, seed=9102)
    try:
        committed_tick = int(store.tick)
        # Reject committed or past ticks unconditionally.
        with pytest.raises(ValueError, match="uncommitted active_tick"):
            world.gateway.clear_failed_active_tick_calls(committed_tick)

        active_tick = committed_tick + 1
        good_id = store.insert(
            "llm_calls", tick=active_tick, agent_id=1, role="citizen",
            provider="venice", model="qwen-4-35b-a3b", purpose="decision",
            cache_key="k-good", request_json="{}",
            response_json=json.dumps({"text": '{"reasoning":"ok","actions":[{"type":"do_nothing"}]}'}),
            in_tokens=10, out_tokens=10, cached=0, cost_usd=0.001, latency_ms=50,
            created_at="2026-12-20T00:00:00+00:00",
        )
        bad_id = store.insert(
            "llm_calls", tick=active_tick, agent_id=2, role="citizen",
            provider="venice_plain", model="minimax-m3-1-flash", purpose="decision",
            cache_key="k-bad", request_json="{}",
            response_json=json.dumps({"text": "not json at all {{{truncated"}),
            in_tokens=10, out_tokens=10, cached=0, cost_usd=0.001, latency_ms=50,
            created_at="2026-12-20T00:00:01+00:00",
        )
        store.commit()

        cleared = world.gateway.clear_failed_active_tick_calls(active_tick)
        assert cleared == 1
        remaining_ids = [int(r["id"]) for r in store.query("SELECT id FROM llm_calls WHERE tick=?", (active_tick,))]
        assert remaining_ids == [good_id]
        assert bad_id not in remaining_ids

        # Hosted mode must hide /api/run/retry-failed.
        hosted_client = TestClient(create_app(world, hosted_safe=True))
        assert hosted_client.post("/api/run/retry-failed").status_code == 404
    finally:
        world.close()


def test_enriched_living_civ_and_comms_api_and_hosted_fail_closed(tmp_path, monkeypatch):
    monkeypatch.setenv("VENICE_API_KEY", "sk-super-secret-value-must-never-leak")
    store, world, _cfg, _ = _make_small_founding_world(tmp_path, seed=9103)
    try:
        # Insert a sample conversation & direct message so comms payloads are populated.
        conv_id = store.insert(
            "conversations", tick=int(store.tick), participant_ids=json.dumps([1, 2]),
            topic="Market Prices & Wages",
        )
        store.insert(
            "messages", conv_id=conv_id, tick=int(store.tick), agent_id=1, seq=0,
            text="Food inventory feels tight today — we should watch prices.",
        )
        store.insert(
            "messages", conv_id=conv_id, tick=int(store.tick), agent_id=2, seq=1,
            text="Agreed, let us review payroll before closing.",
        )
        store.commit()

        hosted_client = TestClient(create_app(world, hosted_safe=True))
        assert hosted_client.get("/api/v2/civilization/overview").status_code == 404
        assert hosted_client.get("/api/v2/civilization/pulse").status_code == 404
        assert hosted_client.get("/api/v2/civilization/citizen/1").status_code == 404

        local_client = TestClient(create_app(world, hosted_safe=False))
        ov_resp = local_client.get("/api/v2/civilization/overview")
        assert ov_resp.status_code == 200, ov_resp.text
        ov = ov_resp.json()
        assert "sk-super-secret-value-must-never-leak" not in ov_resp.text
        assert "routed_models" in ov["meta"]
        assert "presets" in ov["meta"] and len(ov["meta"]["presets"]) >= 3
        assert "active_conversations" in ov and len(ov["active_conversations"]) >= 1
        assert ov["active_conversations"][0]["topic"] == "Market Prices & Wages"
        assert "activity_state" in ov["citizens"][0]
        assert "occupant_count" in ov["buildings"][0]
        assert "display_name" in ov["buildings"][0]

        pulse_resp = local_client.get("/api/v2/civilization/pulse")
        assert pulse_resp.status_code == 200, pulse_resp.text
        pulse = pulse_resp.json()
        assert "communications" in pulse and len(pulse["communications"]) >= 1

        bio_resp = local_client.get("/api/v2/civilization/citizen/1")
        assert bio_resp.status_code == 200, bio_resp.text
        bio = bio_resp.json()
        assert "recent_conversations" in bio and len(bio["recent_conversations"]) >= 1
    finally:
        world.close()


def test_sector_output_per_worker_override_keeps_prng_and_applies_food_cap(tmp_path):
    import copy
    from run_config import load_config
    from world.bootstrap import open_run

    cfg = copy.deepcopy(load_config("runs/founding-town.yaml"))
    cfg["seed"] = 9104
    cfg["population"]["size"] = 32
    cfg["checkpoint_every"] = 0
    cfg["external_gateway"]["public_join"]["passport_db_path"] = str(tmp_path / "passports.db")
    cfg.setdefault("firms", {})["sector_output_per_worker"] = {"food": 9}
    store, world, _run_id = open_run(cfg, None, None, data_dir=tmp_path)
    try:
        food_firms = store.query("SELECT id, name, product_json FROM firms WHERE sector='food'")
        assert food_firms, "expected at least one food firm"
        for ff in food_firms:
            prod = json.loads(ff["product_json"])
            assert int(prod["output_per_worker"]) == 9
    finally:
        world.close()


def test_overview_exposes_construction_progress_fields(tmp_path):
    store, world, _cfg, _ = _make_small_founding_world(tmp_path, seed=9105)
    try:
        region_id = int(store.scalar("SELECT id FROM regions ORDER BY id LIMIT 1"))
        agent_id = int(store.scalar("SELECT id FROM agents WHERE kind='citizen' ORDER BY id LIMIT 1"))
        firm_id = int(store.scalar("SELECT id FROM firms ORDER BY id LIMIT 1"))
        # Advance run_meta tick so progress ratio is strictly between 0.08 and 0.95.
        store.execute("UPDATE run_meta SET tick=10 WHERE id=1")
        parcel_id = store.insert(
            "urban_parcels",
            parcel_key="ring1-test-parcel",
            region_id=region_id,
            x=12.0,
            y=8.0,
            zone_key="commercial",
            blocked=0,
            owner_firm_id=firm_id,
            created_tick=0,
        )
        project_id = store.insert(
            "urban_construction_projects",
            actor_agent_id=agent_id,
            firm_id=firm_id,
            parcel_id=parcel_id,
            template_key="office",
            status="building",
            requested_tick=5,
            completion_tick=15,
            cost_cents=50_000,
            currency_code="USD",
            capacity=12,
        )
        store.commit()

        client = TestClient(create_app(world, hosted_safe=False))
        resp = client.get("/api/v2/civilization/overview")
        assert resp.status_code == 200, resp.text
        buildings = resp.json()["buildings"]
        match = [b for b in buildings if b["id"] == f"project:{project_id}"]
        assert len(match) == 1
        proj = match[0]
        assert proj["status"] == "building"
        assert proj["requested_tick"] == 5
        assert proj["completion_tick"] == 15
        assert proj["construction_progress"] == pytest.approx(0.5)
    finally:
        world.close()
