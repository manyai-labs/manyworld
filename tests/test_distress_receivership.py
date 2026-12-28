"""Tests for Semantics 31 bankrupt firm receivership, escrowed auctions, and lot reclamation."""
from __future__ import annotations

import asyncio
from pathlib import Path

from engine.credit import LoanTerms
from engine.ledger import SYS_EXTERNAL
from engine.store import Store
from server.living_civ_overview import build_civilization_overview
from world.loop import World


def _s31_config() -> dict:
    return {
        "seed": 3101,
        "kernel_version": 2,
        "engine_semantics_version": 31,
        "population": {"size": 12, "baseline_citizens_core": True},
        "banks": {"count": 1, "names": ["Civic Bank"], "initial_reserve_ratio": 0.8},
        "firms": {"count": 3, "listed": 0, "target_headcount": 2, "pay_interval_ticks": 30},
        "living_world": {
            "enabled": True,
            "core_agents": 20,
            "regions": [{
                "key": "oakport",
                "name": "Oakport",
                "currency": "USD",
                "population": 12,
                "specialization": ["services"],
                "x": 0.4,
                "y": 0.5,
                "legal_ruleset": "northstar-us-inspired-1.0",
                "rate_ppm": 1_000_000,
            }],
        },
        "city": {"enabled": True, "business_permits": {"required": False}},
        "urban_development": {"enabled": True},
        "distress": {"enabled": True, "auction_window_ticks": 3, "reserve_bps_of_cost": 2500},
        "credit_bureau": {"enabled": True},
        "city_growth": {"enabled": True},
        "llm": {"providers": {}, "default_route": {"provider": "scripted", "model": "scripted"}},
    }


def _make_world(db_path: Path, cfg: dict) -> World:
    store = Store(str(db_path))
    store.init_run_meta(db_path.stem, int(cfg.get("seed", 3101)), cfg)
    world = World(store, cfg)
    world.initialize()
    return world


def _prepare_completed_building(world: World, firm_id: int) -> tuple[int, int]:
    store = world.store
    e = world.economy
    firm = store.query_one("SELECT * FROM firms WHERE id=?", (firm_id,))
    parcel = store.query_one(
        "SELECT * FROM urban_parcels WHERE region_id=? AND zone_key='commercial' AND owner_firm_id IS NULL ORDER BY id LIMIT 1",
        (int(firm["region_id"]),),
    )
    assert parcel is not None
    ext = e.ledger.system_account(SYS_EXTERNAL, currency_code=str(firm["currency_code"]))
    e.ledger.transfer(0, ext, int(firm["account_id"]), 300_000, kind="test_seed")
    res = e.urban.command(
        1,
        int(firm["founder_agent_id"]),
        "construct_building",
        {
            "firm_id": firm_id,
            "parcel_id": int(parcel["id"]),
            "template_key": "retail",
            "request_key": f"build-{firm_id}",
        },
    )
    assert res["ok"] is True, res
    e.urban.finalize(10)
    proj = store.query_one("SELECT * FROM urban_construction_projects WHERE firm_id=?", (firm_id,))
    assert proj is not None and proj["status"] == "completed"
    return int(parcel["id"]), int(proj["place_id"])


def test_distressed_auction_bidding_outbid_refund_waterfall_and_transfer(tmp_path: Path):
    db_path = tmp_path / "distress_sold.db"
    cfg = _s31_config()
    world = _make_world(db_path, cfg)
    try:
        store = world.store
        e = world.economy
        firms = store.query("SELECT * FROM firms WHERE status<>'bankrupt' ORDER BY id")
        assert len(firms) >= 3
        target_firm = firms[0]
        bidder_a = firms[1]
        bidder_b = firms[2]
        fid = int(target_firm["id"])
        parcel_id, place_id = _prepare_completed_building(world, fid)

        # Give target firm an unpaid bank loan and drain its cash so bankruptcy creates a bank shortfall.
        bank = store.query_one("SELECT * FROM banks WHERE status='open' ORDER BY id LIMIT 1")
        loan_id = e.bank.disburse_loan(
            1,
            int(bank["id"]),
            "firm",
            fid,
            LoanTerms(amount_cents=15_000, rate_bps=600, term_ticks=180),
            purpose="working capital",
        )
        assert loan_id is not None
        ext = e.ledger.system_account(SYS_EXTERNAL, currency_code="USD")
        cur_bal = e.ledger.balance(int(target_firm["account_id"]))
        if cur_bal > 0:
            e.ledger.transfer(2, int(target_firm["account_id"]), ext, cur_bal, kind="test_drain")

        # Bankrupt the firm -> opens receivership auction holding parcel & place.
        e.firms._bankrupt_firm(11, fid, reason="test_insolvency")
        auction = store.query_one("SELECT * FROM distressed_asset_auctions WHERE firm_id=?", (fid,))
        assert auction is not None
        assert auction["status"] == "auctioning"
        assert int(auction["parcel_id"]) == parcel_id
        assert int(auction["place_id"]) == place_id
        assert int(auction["auction_ends_tick"]) == 14

        # Overview projects the storefront with status='auction'.
        overview_open = build_civilization_overview(world)
        auc_buildings = [b for b in overview_open["buildings"] if b.get("firm_id") == fid]
        assert len(auc_buildings) == 1
        assert auc_buildings[0]["status"] == "auction"
        assert auc_buildings[0]["auction_id"] == int(auction["id"])

        # Seed both rival bidders.
        for bfirm in (bidder_a, bidder_b):
            e.ledger.transfer(2, ext, int(bfirm["account_id"]), 100_000, kind="test_seed")

        # Reject self-bid and below-minimum bid.
        self_bid = e.distress.bid_asset(
            3,
            int(target_firm["founder_agent_id"]),
            {
                "auction_id": int(auction["id"]),
                "firm_id": fid,
                "bid_cents": int(auction["reserve_price_cents"]),
                "request_key": "self-bid",
            },
        )
        assert self_bid["ok"] is False

        low_bid = e.distress.bid_asset(
            3,
            int(bidder_a["founder_agent_id"]),
            {
                "auction_id": int(auction["id"]),
                "firm_id": int(bidder_a["id"]),
                "bid_cents": 100,
                "request_key": "low-bid",
            },
        )
        assert low_bid["ok"] is False

        # Bidder A places opening bid; idempotent retry succeeds without double debit.
        a_before = e.ledger.balance(int(bidder_a["account_id"]))
        bid1_amt = int(auction["reserve_price_cents"])
        r1 = e.distress.bid_asset(
            12,
            int(bidder_a["founder_agent_id"]),
            {
                "auction_id": int(auction["id"]),
                "firm_id": int(bidder_a["id"]),
                "bid_cents": bid1_amt,
                "request_key": "bid-a-1",
            },
        )
        assert r1["ok"] is True
        r1_dup = e.distress.bid_asset(
            12,
            int(bidder_a["founder_agent_id"]),
            {
                "auction_id": int(auction["id"]),
                "firm_id": int(bidder_a["id"]),
                "bid_cents": bid1_amt,
                "request_key": "bid-a-1",
            },
        )
        assert r1_dup["ok"] is True and r1_dup.get("idempotent_retry") is True
        assert e.ledger.balance(int(bidder_a["account_id"])) == a_before - bid1_amt

        # Bidder B outbids Bidder A -> Bidder A refunded automatically.
        bid2_amt = bid1_amt + 10_000
        bank_res_before = e.ledger.balance(int(bank["reserve_account_id"]))
        r2 = e.distress.bid_asset(
            13,
            int(bidder_b["founder_agent_id"]),
            {
                "auction_id": int(auction["id"]),
                "firm_id": int(bidder_b["id"]),
                "bid_cents": bid2_amt,
                "request_key": "bid-b-1",
            },
        )
        assert r2["ok"] is True
        assert e.ledger.balance(int(bidder_a["account_id"])) == a_before

        # Finalize at auction_ends_tick=14 -> sells to Bidder B, pays senior bank claim + surplus to gov.
        e.distress.finalize(14)
        settled = store.query_one("SELECT * FROM distressed_asset_auctions WHERE id=?", (int(auction["id"]),))
        assert settled["status"] == "sold"
        assert int(store.scalar("SELECT owner_firm_id FROM urban_parcels WHERE id=?", (parcel_id,))) == int(bidder_b["id"])
        assert int(store.scalar("SELECT owner_id FROM places WHERE id=?", (place_id,))) == int(bidder_b["id"])
        # Bank recovered its 15,000 shortfall first!
        assert e.ledger.balance(int(bank["reserve_account_id"])) == bank_res_before + 15_000
        # Existing urban_construction_projects row transfers cleanly without creating a duplicate.
        assert int(store.scalar("SELECT COUNT(*) FROM urban_construction_projects")) == 1
        assert int(
            store.scalar(
                "SELECT firm_id FROM urban_construction_projects WHERE id=?",
                (int(auction["project_id"]),),
            )
        ) == int(bidder_b["id"])
        assert int(
            store.scalar(
                "SELECT COUNT(*) FROM urban_construction_projects WHERE firm_id=?",
                (fid,),
            )
        ) == 0

        # Overview no longer shows a dead bankrupt ghost for target_firm.
        overview_sold = build_civilization_overview(world)
        assert not [b for b in overview_sold["buildings"] if b.get("firm_id") == fid]

        e.distress.check_invariants()
        ok, diag = e.ledger.reconcile()
        assert ok is True, diag
    finally:
        world.store.close()


def test_firm_with_existing_building_can_win_and_settle_distressed_auction(tmp_path: Path):
    """Buying a bankrupt site when buyer already has an active project respects construction_active_firm."""
    db_path = tmp_path / "distress_multi_site.db"
    cfg = _s31_config()
    world = _make_world(db_path, cfg)
    try:
        store = world.store
        e = world.economy
        firms = store.query("SELECT * FROM firms WHERE status<>'bankrupt' ORDER BY id")
        target_firm, buyer_firm = firms[0], firms[1]
        fid = int(target_firm["id"])
        buyer_id = int(buyer_firm["id"])
        parcel_a, place_a = _prepare_completed_building(world, fid)
        _parcel_b, _place_b = _prepare_completed_building(world, buyer_id)

        e.firms._bankrupt_firm(11, fid, reason="test_insolvency")
        auction = store.query_one("SELECT * FROM distressed_asset_auctions WHERE firm_id=?", (fid,))
        assert auction is not None

        ext = e.ledger.system_account(SYS_EXTERNAL, currency_code="USD")
        e.ledger.transfer(11, ext, int(buyer_firm["account_id"]), 100_000, kind="test_seed")
        bid_res = e.distress.bid_asset(
            12,
            int(buyer_firm["founder_agent_id"]),
            {
                "auction_id": int(auction["id"]),
                "firm_id": buyer_id,
                "bid_cents": int(auction["reserve_price_cents"]),
                "request_key": "multi-site-bid-1",
            },
        )
        assert bid_res["ok"] is True

        # Must settle cleanly without UNIQUE constraint violation on construction_active_firm.
        e.distress.finalize(14)
        settled = store.query_one("SELECT * FROM distressed_asset_auctions WHERE id=?", (int(auction["id"]),))
        assert settled["status"] == "sold"
        assert int(store.scalar("SELECT owner_firm_id FROM urban_parcels WHERE id=?", (parcel_a,))) == buyer_id
        assert int(store.scalar("SELECT owner_id FROM places WHERE id=?", (place_a,))) == buyer_id
        e.distress.check_invariants()
        ok, diag = e.ledger.reconcile()
        assert ok is True, diag
    finally:
        world.store.close()


def test_unsold_distressed_auction_reclaims_lot_and_hides_ghost(tmp_path: Path):
    db_path = tmp_path / "distress_reclaim.db"
    cfg = _s31_config()
    world = _make_world(db_path, cfg)
    try:
        store = world.store
        e = world.economy
        target_firm = store.query_one("SELECT * FROM firms WHERE status<>'bankrupt' ORDER BY id LIMIT 1")
        fid = int(target_firm["id"])
        parcel_id, place_id = _prepare_completed_building(world, fid)

        e.firms._bankrupt_firm(11, fid, reason="no_demand")
        e.distress.finalize(14)

        auction = store.query_one("SELECT * FROM distressed_asset_auctions WHERE firm_id=?", (fid,))
        assert auction["status"] == "reclaimed"
        assert store.scalar("SELECT owner_firm_id FROM urban_parcels WHERE id=?", (parcel_id,)) is None
        assert int(store.scalar("SELECT active FROM places WHERE id=?", (place_id,))) == 0

        overview = build_civilization_overview(world)
        assert not [b for b in overview["buildings"] if b.get("firm_id") == fid]

        e.distress.check_invariants()
        ok, diag = e.ledger.reconcile()
        assert ok is True, diag
    finally:
        world.store.close()


def test_semantics31_short_run_reconciles_cleanly(tmp_path: Path):
    db_path = tmp_path / "s31_run.db"
    cfg = _s31_config()
    world = _make_world(db_path, cfg)
    try:
        asyncio.run(world.run(3))
        ok, diag = world.economy.ledger.reconcile()
        assert ok is True, diag
        world.economy.distress.check_invariants()
    finally:
        world.store.close()
