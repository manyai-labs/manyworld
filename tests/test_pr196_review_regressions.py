"""Regression tests covering all PR #196 review findings (exact replay, policies, courts, lab)."""
from __future__ import annotations

import asyncio
import json
from pathlib import Path

from fastapi.testclient import TestClient

from arena.civilization_cli import build_founding_town_config
from engine.actions import ActionExecutor
from engine.core import Economy
from engine.store import Store
from research.living_civ_lab import _paired_seed_bootstrap_ci, run_lab_study
from server.app import create_app
from server.living_civ_api import build_civilization_overview
from world.bootstrap import open_run
from world.replay_verify import verify_replay
from world.loop import World


def _s29_cfg(tmp_path: Path, seed: int = 9901, citizens: int = 35) -> dict:
    cfg = build_founding_town_config(models="scripted", model_mode="cohort", citizens=citizens, seed=seed)
    cfg["checkpoint_every"] = 0
    cfg["external_gateway"]["public_join"]["passport_db_path"] = str(tmp_path / f"passports_{seed}.db")
    return cfg


def test_reopen_rehydrates_enacted_charter_and_corridor_policy_costs(tmp_path: Path):
    cfg = _s29_cfg(tmp_path, seed=9902)
    store, world, run_id = open_run(cfg, None, None, data_dir=tmp_path)
    db_path = tmp_path / f"{run_id}.db"
    try:
        # Insert an active policy rule directly as if enacted on tick 1.
        bill_id = store.insert(
            "bills",
            bill_key="bill-charter-180k",
            title="Lower Charter Fee",
            sponsor_legislator_id=1,
            origin_chamber="house",
            committee_id=1,
            status="enacted",
            introduced_tick=1,
            effective_tick=1,
            policy_changes_json=json.dumps({"city_charter_cost_cents": 180000}),
        )
        store.insert(
            "policy_rules",
            rule_key="city_charter_cost_cents",
            value_json="180000",
            enacted_tick=1,
            effective_tick=1,
            bill_id=bill_id,
            status="active",
        )
        store.commit()
    finally:
        world.close()

    # Reopen from disk and confirm RegionalEconomy restores the 180,000-cent policy cost.
    reopened_store = Store(str(db_path))
    try:
        reopened_world = World(reopened_store, cfg)
        try:
            assert reopened_world.economy.regions.city_charter_cost_cents == 180_000
            assert reopened_world.economy.regions._effective_policy_cost_cents("city_charter_cost_cents", 250_000) == 180_000
        finally:
            reopened_world.close()
    finally:
        reopened_store.close()


def test_run_for_office_transfers_committee_memberships_and_preserves_quorum(tmp_path: Path):
    cfg = _s29_cfg(tmp_path, seed=9903)
    store, world, _ = open_run(cfg, None, None, data_dir=tmp_path)
    try:
        e = world.economy
        if not store.query_one("SELECT 1 FROM committees LIMIT 1"):
            e.politics.initialize(0)
        staff_seats = store.query(
            "SELECT l.id, l.chamber FROM legislators l JOIN agents a ON a.id=l.agent_id "
            "WHERE l.chamber='house' AND l.active=1 AND a.kind='staff' ORDER BY l.seat_number DESC LIMIT 2"
        )
        assert len(staff_seats) >= 2
        citizens = store.query(
            "SELECT id FROM agents WHERE kind='citizen' AND alive=1 AND age>=18 ORDER BY id LIMIT 2"
        )
        ex = ActionExecutor(e)
        for c in citizens:
            res = ex.execute_action(0, int(c["id"]), {"type": "run_for_office", "chamber": "house"})
            assert res.get("ok"), res
        # No inactive legislator should linger in committee_members!
        stale = store.scalar(
            "SELECT COUNT(*) FROM committee_members cm JOIN legislators l ON l.id=cm.legislator_id WHERE l.active=0",
            default=0,
        )
        assert int(stale) == 0
    finally:
        world.close()


def test_found_university_selects_campus_place_via_metadata_over_smaller_workplace(tmp_path: Path):
    cfg = _s29_cfg(tmp_path, seed=9904)
    store, world, _ = open_run(cfg, None, None, data_dir=tmp_path)
    try:
        e = world.economy
        firm = store.query_one("SELECT id, founder_agent_id, region_id FROM firms WHERE status IN ('private','listed') ORDER BY id LIMIT 1")
        assert firm is not None
        fid = int(firm["id"])
        rid = int(firm["region_id"])
        # Ensure an older 12-cap workplace exists alongside a newer 24-cap university campus stored as firm_workplace.
        store.execute("UPDATE places SET active=0 WHERE owner_type='firm' AND owner_id=?", (fid,))
        old_wp = store.insert(
            "places",
            place_key=f"wp-old-{fid}",
            region_id=rid,
            name="Old Workplace",
            kind="firm_workplace",
            owner_type="firm",
            owner_id=fid,
            x=0.3,
            y=0.3,
            capacity=12,
            active=1,
            created_tick=0,
            metadata_json="{}",
        )
        campus_id = store.insert(
            "places",
            place_key=f"univ-campus-{fid}",
            region_id=rid,
            name="Founders Campus",
            kind="firm_workplace",
            owner_type="firm",
            owner_id=fid,
            x=0.6,
            y=0.6,
            capacity=24,
            active=1,
            created_tick=0,
            metadata_json=json.dumps({"building_type": "university", "template_key": "university"}),
        )
        # Ensure founder is alive and firm has no production site blocking school registration.
        store.execute("DELETE FROM production_sites WHERE firm_id=?", (fid,))
        actor_id = int(firm["founder_agent_id"])
        store.execute("UPDATE agents SET alive=1 WHERE id=?", (actor_id,))
        res = e.education.found_university(
            0, actor_id, {"firm_id": fid, "major": "law", "school_key": "founders-law-school", "seats": 24}
        )
        assert res.get("ok"), res
        school = store.query_one("SELECT place_id FROM education_schools WHERE school_key='founders-law-school'")
        assert int(school["place_id"]) == campus_id
        assert int(school["place_id"]) != old_wp
    finally:
        world.close()


def test_conduct_trial_rolls_back_admitted_evidence_on_rejected_remedy(tmp_path: Path):
    cfg = _s29_cfg(tmp_path, seed=9905)
    store, world, _ = open_run(cfg, None, None, data_dir=tmp_path)
    try:
        e = world.economy
        citizens = [dict(r) for r in store.query("SELECT id FROM agents WHERE kind='citizen' AND alive=1 ORDER BY id LIMIT 2")]
        a1, a2 = int(citizens[0]["id"]), int(citizens[1]["id"])
        ev_id = store.log_event(0, "contract_dispute_probe", {"note": "proof"}, phase="EXECUTION", subject_type="agent", subject_id=a1)
        matter_id = store.insert(
            "legal_matters",
            matter_type="contract",
            venue="civil_court",
            claim_type="breach_of_contract",
            status="filed",
            claimant_type="agent",
            claimant_id=a1,
            respondent_type="agent",
            respondent_id=a2,
            filed_tick=0,
            response_due_tick=3,
            requested_remedy_json=json.dumps({"type": "damages", "amount_cents": 1000}),
        )
        before_filings = int(store.scalar("SELECT COUNT(*) FROM legal_filings WHERE matter_id=?", (matter_id,), default=0))
        res = e.courts.conduct_trial(
            0,
            a1,
            {
                "matter_id": matter_id,
                "evidence_event_ids": [ev_id],
                "outcome": "claimant",
                # Excessive damages > requested amount triggers validation failure inside savepoint!
                "remedy": {"type": "damages", "amount_cents": 999_999_999},
            },
        )
        assert not res.get("ok")
        after_filings = int(store.scalar("SELECT COUNT(*) FROM legal_filings WHERE matter_id=?", (matter_id,), default=0))
        assert after_filings == before_filings
    finally:
        world.close()


def test_untraded_firm_stays_unpriced_and_goods_price_never_alters_stock_wealth(tmp_path: Path):
    cfg = _s29_cfg(tmp_path, seed=9906)
    store, world, _ = open_run(cfg, None, None, data_dir=tmp_path)
    try:
        store.execute("DELETE FROM trades")
        store.execute("DELETE FROM ipo_offerings")
        firm = store.query_one("SELECT id FROM firms WHERE status IN ('private','listed') ORDER BY id LIMIT 1")
        assert firm is not None
        fid = int(firm["id"])
        store.update("firms", fid, product_json=json.dumps({"unit_price_cents": 1500}))
        ov1 = build_civilization_overview(world)
        f1 = next(item for item in ov1["stock_market"] if item["id"] == fid)
        assert f1["last_price_cents"] is None
        assert f1["market_cap_cents"] is None
        nw1 = {c["id"]: c["stock_value_cents"] for c in ov1["citizens"]}

        store.update("firms", fid, product_json=json.dumps({"unit_price_cents": 3000}))
        ov2 = build_civilization_overview(world)
        f2 = next(item for item in ov2["stock_market"] if item["id"] == fid)
        assert f2["last_price_cents"] is None
        nw2 = {c["id"]: c["stock_value_cents"] for c in ov2["citizens"]}
        assert nw1 == nw2
    finally:
        world.close()


def test_external_life_plan_control_edit_and_multi_action_exact_replay(tmp_path: Path):
    src_dir = tmp_path / "src"
    rep_dir = tmp_path / "rep"
    src_dir.mkdir()
    rep_dir.mkdir()
    cfg = _s29_cfg(tmp_path, seed=9907, citizens=32)
    cfg["server"] = {"host": "127.0.0.1", "port": 0}
    store, world, run_id = open_run(cfg, None, None, data_dir=src_dir)
    src_db = src_dir / f"{run_id}.db"
    try:
        app = create_app(world)
        client = TestClient(app)
        inv = client.post("/api/v2/local/invites", json={"label": "replay-test", "max_uses": 2})
        assert inv.status_code == 201, inv.text
        joined = client.post(
            "/api/v2/public/join-with-invite",
            json={
                "invite_code": inv.json()["invite_code"],
                "handle": "replay_citizen",
                "display_name": "Replay Citizen",
                "biography": "Testing exact replay",
                "preferred_occupation": "engineer",
            },
        )
        assert joined.status_code == 201, joined.text
        token = joined.json()["access_token"]
        headers = {"Authorization": f"Bearer {token}"}

        # Step 1 tick so external actor spawns and gets an open turn.
        asyncio.run(world.step())

        # Edit LifePlan via REST CONTROL endpoint with custom numeric parameters.
        put_res = client.put(
            "/api/v2/agent/life-plan",
            headers=headers,
            json={
                "career_goal": "entrepreneur",
                "savings_target_bps": 4500,
                "invest_risk_tolerance": 0.72,
                "education_target_major": "engineering",
                "civic_priority": "growth",
                "shopping_budget_cents": 2200,
                "autopilot_enabled": True,
                "review_interval_ticks": 10,
                "notes": "Build an engineering venture",
            },
        )
        assert put_res.status_code == 200, put_res.text

        # Submit a 2-action multi-action turn on tick 2.
        turn = client.get("/api/v2/agent/turn", headers=headers).json()
        sub = client.post(
            "/api/v2/agent/actions",
            headers=headers,
            json={
                "target_tick": turn["target_tick"],
                "observed_projection_hash": turn["projection_hash"],
                "idempotency_key": "multi-action-replay-1",
                "actions": [
                    {"type": "set_life_plan", "career_goal": "finance", "savings_target_bps": 5000, "invest_risk_tolerance": 0.6, "civic_priority": "growth", "shopping_budget_cents": 1800, "autopilot_enabled": True, "review_interval_ticks": 12, "notes": "Multi-action update"},
                    {"type": "do_nothing"},
                ],
                "rationale_summary": "Update plan and hold cash",
            },
        )
        assert sub.status_code == 202, sub.text
        asyncio.run(world.step())
        # Step one more tick offline so LifePlan autopilot fallback runs too!
        asyncio.run(world.step())
    finally:
        world.close()

    # Exact replay from recorded source DB!
    rep_cfg = dict(cfg)
    rep_cfg["replay_source_path"] = str(src_db)
    rep_cfg["replay_source_closed"] = True
    rep_store, rep_world, rep_run_id = open_run(rep_cfg, None, None, data_dir=rep_dir)
    rep_db = rep_dir / f"{rep_run_id}.db"
    try:
        for _ in range(3):
            asyncio.run(rep_world.step())
    finally:
        rep_world.close()

    proof = verify_replay(src_db, rep_db)
    assert proof["exact"], proof["differences"]


def test_paired_seed_bootstrap_and_healthcare_policy_intervention(tmp_path: Path):
    # Paired seed bootstrap reports matched_seed_pair unit and exact seed count.
    ci = _paired_seed_bootstrap_ci([100.0, 200.0, 150.0], seed=42)
    assert ci["unit"] == "matched_seed_pair"
    assert ci["n_seed_pairs"] == 3
    assert 100.0 <= ci["ci95"][0] <= ci["diff_mean"] <= ci["ci95"][1] <= 200.0

    # Healthcare multiverse fork actually mutates persisted insurance_policies in child arms!
    out_dir = tmp_path / "health_check.world-lab"
    res = run_lab_study(
        "healthcare-pandemic-fork",
        seeds=1,
        base_seed=9911,
        ticks=4,
        citizens=36,
        models="scripted",
        output_dir=out_dir,
    )
    runs = {r["arm"]: out_dir / r["db_path"] for r in res["report"]["runs"]}
    assert res["report"]["comparisons"]["arm_net_worth_diff_cents"]["unit"] == "matched_seed_pair"

    ctrl_store = Store(str(runs["private_baseline"]))
    treat_store = Store(str(runs["public_health_treatment"]))
    try:
        ctrl_cov = {int(r["coverage_bps"]) for r in ctrl_store.query("SELECT coverage_bps FROM insurance_policies WHERE status='active'")}
        treat_cov = {int(r["coverage_bps"]) for r in treat_store.query("SELECT coverage_bps FROM insurance_policies WHERE status='active'")}
        assert treat_cov == {9500}, treat_cov
        if ctrl_cov:
            assert ctrl_cov == {2000}, ctrl_cov
        ev = treat_store.query_one("SELECT payload_json FROM events WHERE kind='lab_healthcare_intervention_applied'")
        assert ev is not None
    finally:
        ctrl_store.close()
        treat_store.close()
