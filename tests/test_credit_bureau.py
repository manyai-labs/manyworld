"""Tests for Semantics 31 citizen credit bureau, personal bankruptcy, and eviction/shelter loop."""
from __future__ import annotations

from pathlib import Path

from engine.credit import LoanTerms
from engine.ledger import SYS_EXTERNAL
from engine.store import Store
from world.loop import World


def _s31_credit_config(*, daily_baseline_rent_cents: int = 0, collect_baseline_rent: bool = False) -> dict:
    return {
        "seed": 3102,
        "kernel_version": 2,
        "engine_semantics_version": 31,
        "population": {"size": 10, "baseline_citizens_core": True},
        "banks": {"count": 1, "names": ["Civic Bank"], "initial_reserve_ratio": 0.8},
        "firms": {"count": 2, "listed": 0, "target_headcount": 2, "pay_interval_ticks": 30},
        "living_world": {
            "enabled": True,
            "core_agents": 20,
            "regions": [{
                "key": "pinevale",
                "name": "Pinevale",
                "currency": "USD",
                "population": 10,
                "specialization": ["services"],
                "x": 0.4,
                "y": 0.5,
                "legal_ruleset": "northstar-us-inspired-1.0",
                "rate_ppm": 1_000_000,
            }],
        },
        "city": {"enabled": True, "business_permits": {"required": False}},
        "urban_development": {"enabled": True},
        "credit_bureau": {
            "enabled": True,
            "exempt_cash_floor_cents": 50_000,
            "eviction_grace_ticks": 3,
            "bankruptcy_cooldown_ticks": 90,
            "daily_baseline_rent_cents": daily_baseline_rent_cents,
            "collect_baseline_rent": collect_baseline_rent,
        },
        "llm": {"providers": {}, "default_route": {"provider": "scripted", "model": "scripted"}},
    }


def _make_world(db_path: Path, cfg: dict) -> World:
    store = Store(str(db_path))
    store.init_run_meta(db_path.stem, int(cfg.get("seed", 3102)), cfg)
    world = World(store, cfg)
    world.initialize()
    return world


def test_risk_based_apr_spread_and_low_score_denial(tmp_path: Path):
    db_path = tmp_path / "credit_apr.db"
    cfg = _s31_credit_config()
    world = _make_world(db_path, cfg)
    try:
        store = world.store
        e = world.economy
        bank = store.query_one("SELECT * FROM banks WHERE status='open' ORDER BY id LIMIT 1")
        citizens = store.query("SELECT id FROM agents WHERE alive=1 AND kind='citizen' AND age>=18 ORDER BY id LIMIT 3")
        prime_id, subprime_id, denied_id = (int(r["id"]) for r in citizens)

        e.credit_bureau.ensure_profile(prime_id, 1)
        e.credit_bureau.ensure_profile(subprime_id, 1)
        e.credit_bureau.ensure_profile(denied_id, 1)
        store.execute("UPDATE citizen_credit_profiles SET credit_score=780 WHERE agent_id=?", (prime_id,))
        store.execute("UPDATE citizen_credit_profiles SET credit_score=540 WHERE agent_id=?", (subprime_id,))
        store.execute("UPDATE citizen_credit_profiles SET credit_score=440 WHERE agent_id=?", (denied_id,))

        base = LoanTerms(amount_cents=20_000, rate_bps=800, term_ticks=180)
        prime_loan = e.bank.disburse_loan(1, int(bank["id"]), "agent", prime_id, base)
        subprime_loan = e.bank.disburse_loan(1, int(bank["id"]), "agent", subprime_id, base)
        denied_loan = e.bank.disburse_loan(1, int(bank["id"]), "agent", denied_id, base)

        assert prime_loan is not None
        assert subprime_loan is not None
        assert denied_loan is None
        assert int(store.scalar("SELECT rate_bps FROM loans WHERE id=?", (prime_loan,))) == 650
        assert int(store.scalar("SELECT rate_bps FROM loans WHERE id=?", (subprime_loan,))) == 1150

        # Payment & default score adjustments.
        e.credit_bureau.record_loan_payment(2, prime_id, on_time=True, paid_off=True)
        assert int(e.credit_bureau.get_profile(prime_id)["credit_score"]) == 800
        e.credit_bureau.record_loan_default(2, subprime_id, loan_id=subprime_loan, charged_off_cents=10_000)
        assert int(e.credit_bureau.get_profile(subprime_id)["credit_score"]) == 430
    finally:
        world.store.close()


def test_personal_bankruptcy_exempt_floor_pro_rata_discharge_and_cooldown(tmp_path: Path):
    db_path = tmp_path / "personal_bankruptcy.db"
    cfg = _s31_credit_config()
    world = _make_world(db_path, cfg)
    try:
        store = world.store
        e = world.economy
        bank = store.query_one("SELECT * FROM banks WHERE status='open' ORDER BY id LIMIT 1")
        citizen = store.query_one("SELECT id FROM agents WHERE alive=1 AND kind='citizen' AND age>=18 ORDER BY id LIMIT 1")
        aid = int(citizen["id"])
        checking = e.ledger.agent_checking_id(aid)
        ext = e.ledger.system_account(SYS_EXTERNAL, currency_code="USD")

        # Zero debt -> rejected, and read-only check does not mutate citizen_credit_profiles.
        assert store.scalar("SELECT COUNT(*) FROM citizen_credit_profiles WHERE agent_id=?", (aid,)) == 0
        eligible0, _ = e.credit_bureau.can_file_bankruptcy(1, aid)
        assert eligible0 is False
        assert store.scalar("SELECT COUNT(*) FROM citizen_credit_profiles WHERE agent_id=?", (aid,)) == 0
        no_debt = e.credit_bureau.file_bankruptcy(1, aid, {"request_key": "pb-empty"})
        assert no_debt["ok"] is False

        # Personal bankruptcy events stay private (never in public reportable allowlist).
        from engine.event_visibility import is_public_reportable_event
        assert is_public_reportable_event("personal_bankruptcy_filed", semantics_version=31) is False
        assert is_public_reportable_event("bankrupt_auction_opened", semantics_version=31) is True

        # Originate two loans totaling 300,000 cents, then set agent cash to 80,000 cents
        # (50,000 exempt floor + 30,000 non-exempt to distribute 1:2 across the two loans).
        l1 = e.bank.disburse_loan(1, int(bank["id"]), "agent", aid, LoanTerms(100_000, 800, 180))
        l2 = e.bank.disburse_loan(1, int(bank["id"]), "agent", aid, LoanTerms(200_000, 800, 180))
        assert l1 is not None and l2 is not None

        # Solvent check: first give 500,000 cash -> must be rejected as solvent.
        bal = e.ledger.balance(checking)
        if bal < 500_000:
            e.ledger.transfer(1, ext, checking, 500_000 - bal, kind="test_topup")
        solvent_try = e.credit_bureau.file_bankruptcy(2, aid, {"request_key": "pb-solvent"})
        assert solvent_try["ok"] is False

        # Drain savings (if any) and checking down to 80,000 cents (30,000 above the 50,000 exempt floor).
        for sav in store.query(
            "SELECT id FROM accounts WHERE owner_type='agent' AND owner_id=? AND kind='savings'",
            (aid,),
        ):
            sbal = e.ledger.balance(int(sav["id"]))
            if sbal > 0:
                e.ledger.transfer(2, int(sav["id"]), ext, sbal, kind="test_drain_savings")
        bal = e.ledger.balance(checking)
        e.ledger.transfer(2, checking, ext, bal - 80_000, kind="test_drain")
        assert e.ledger.balance(checking) == 80_000

        res = e.credit_bureau.file_bankruptcy(5, aid, {"request_key": "pb-real"})
        assert res["ok"] is True
        assert res["liquidated_cents"] == 30_000
        assert res["discharged_cents"] == 270_000
        assert res["discharged_loans_count"] == 2
        assert res["cooldown_until_tick"] == 95
        assert e.ledger.balance(checking) == 50_000  # exempt cash floor preserved!

        # Idempotent retry returns same filing without double liquidation.
        dup = e.credit_bureau.file_bankruptcy(5, aid, {"request_key": "pb-real"})
        assert dup["ok"] is True and dup.get("idempotent_retry") is True
        assert e.ledger.balance(checking) == 50_000

        # Both loans discharged & new borrowing blocked during cooldown.
        statuses = {
            row["status"]
            for row in store.query("SELECT status FROM loans WHERE id IN (?,?)", (l1, l2))
        }
        assert statuses == {"discharged"}
        blocked_loan = e.bank.disburse_loan(10, int(bank["id"]), "agent", aid, LoanTerms(10_000, 800, 180))
        assert blocked_loan is None

        ok, diag = e.ledger.reconcile()
        assert ok is True, diag
    finally:
        world.store.close()


def test_eviction_to_emergency_shelter_and_rehousing_recovery(tmp_path: Path):
    db_path = tmp_path / "eviction_shelter.db"
    cfg = _s31_credit_config(daily_baseline_rent_cents=2_500, collect_baseline_rent=True)
    world = _make_world(db_path, cfg)
    try:
        store = world.store
        e = world.economy
        citizen = store.query_one("SELECT id, region_id FROM agents WHERE alive=1 AND kind='citizen' AND age>=18 ORDER BY id LIMIT 1")
        aid = int(citizen["id"])
        checking = e.ledger.agent_checking_id(aid)
        ext = e.ledger.system_account(SYS_EXTERNAL, currency_code="USD")

        # Drain citizen cash to 0 so rent arrears accrue over 3 ticks -> eviction.
        cur = e.ledger.balance(checking)
        if cur > 0:
            e.ledger.transfer(0, checking, ext, cur, kind="test_drain")

        e.credit_bureau.run_nightly(1)
        assert e.credit_bureau.shelter_status(aid) == "grace"
        e.credit_bureau.run_nightly(2)
        assert e.credit_bureau.shelter_status(aid) == "grace"
        e.credit_bureau.run_nightly(3)
        profile = e.credit_bureau.get_profile(aid)
        assert profile["shelter_status"] == "emergency_shelter"
        assert int(profile["eviction_count"]) == 1
        assert int(profile["credit_score"]) == 615

        # City routine leases place evicted citizen at the regional Civic Emergency Shelter
        # using source_type='public_commons' (never 'routine_home').
        e.city._sync_routine_leases(3)
        e.city.establish_effective_presence(3)
        evening = store.query_one(
            "SELECT ep.source_type, p.place_key, p.kind FROM effective_presence ep "
            "JOIN places p ON p.id=ep.place_id WHERE ep.tick=3 AND ep.slot='evening' AND ep.agent_id=?",
            (aid,),
        )
        assert evening is not None
        assert evening["source_type"] == "public_commons"
        assert evening["kind"] == "public_commons"
        assert str(evening["place_key"]).endswith(":shelter")
        e.housing.check_invariants(tick=3, completed_through=3)

        # Replenish citizen cash -> pays down arrears and recovers to 'housed'.
        e.ledger.transfer(4, ext, checking, 50_000, kind="test_wage")
        for t in (4, 5, 6, 7):
            e.credit_bureau.run_nightly(t)
        assert e.credit_bureau.shelter_status(aid) == "housed"

        ok, diag = e.ledger.reconcile()
        assert ok is True, diag
    finally:
        world.store.close()
