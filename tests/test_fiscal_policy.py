"""Verification suite for Spec 04 (v039): progressive taxation, Saez estimator & rebates."""
from __future__ import annotations

from pathlib import Path
import sqlite3

import pytest

from engine.fiscal_policy import (
    FiscalPolicyService,
    TaxBracket,
    apportion_rebate_cents,
    compute_progressive_tax_cents,
    estimate_saez_schedule,
    scale_us_federal_2018_brackets,
    validate_fiscal_policy_config,
)
from engine.ledger import Ledger
from engine.migrations import v039_fiscal_policy_state as v039
from engine.semantics import UnsupportedEngineSemantics
from engine.store import Store


def test_progressive_tax_exact_slices_and_no_172pct_bug():
    brackets = (
        TaxBracket(0, 1000),
        TaxBracket(100_000, 2000),
        TaxBracket(300_000, 5000),
    )
    tax, marg = compute_progressive_tax_cents(400_000, brackets)
    # 100_000 * 10% + 200_000 * 20% + 100_000 * 50% = 10_000 + 40_000 + 50_000 = 100_000
    assert tax == 100_000
    assert marg == 5000
    assert 0 <= tax <= 400_000

    # US Federal 2018 scaled
    fed = scale_us_federal_2018_brackets(1.0)
    t_fed, m_fed = compute_progressive_tax_cents(2_000_000, fed)
    expected = (970_000 * 1000) // 10_000 + ((2_000_000 - 970_000) * 1200) // 10_000
    assert t_fed == expected and m_fed == 1200
    assert 0 <= t_fed <= 2_000_000


def test_fiscal_validation_rejections():
    with pytest.raises(UnsupportedEngineSemantics):
        validate_fiscal_policy_config({"regime": "us_federal_2018_scaled"}, engine_semantics_version=29)
    with pytest.raises(UnsupportedEngineSemantics):
        validate_fiscal_policy_config({"rebate_mode": "largest_remainder"}, engine_semantics_version=29)
    with pytest.raises(ValueError, match="unknown fiscal_policy"):
        validate_fiscal_policy_config({"bogus": 1})
    with pytest.raises(ValueError, match="non-empty"):
        validate_fiscal_policy_config({"regime": "fixed_brackets", "brackets": []})
    with pytest.raises(ValueError, match="must be 0"):
        validate_fiscal_policy_config({"regime": "fixed_brackets", "brackets": [{"cutoff_cents": 100, "rate_bps": 1000}]})
    with pytest.raises(ValueError, match="strictly ascending"):
        validate_fiscal_policy_config({
            "regime": "fixed_brackets",
            "brackets": [{"cutoff_cents": 0, "rate_bps": 1000}, {"cutoff_cents": 0, "rate_bps": 2000}],
        })
    with pytest.raises(ValueError, match="<= 10000"):
        validate_fiscal_policy_config({
            "regime": "fixed_brackets",
            "brackets": [{"cutoff_cents": 0, "rate_bps": 10_001}],
        })
    with pytest.raises(ValueError, match="integer"):
        validate_fiscal_policy_config({
            "regime": "fixed_brackets",
            "brackets": [{"cutoff_cents": 0, "rate_bps": True}],
        })


def test_saez_warmup_degeneracy_and_estimation_immutability(tmp_path: Path):
    cutoffs = [0, 100_000, 300_000]
    est_warm = estimate_saez_schedule([(10_000, 1000)] * 5, cutoffs, min_samples=10)
    assert est_warm.status == "warmup_insufficient_samples"
    assert est_warm.instant_elasticity is None

    est_deg = estimate_saez_schedule([(10_000 + i * 1000, 1500) for i in range(12)], cutoffs, min_samples=10)
    assert est_deg.status == "degenerate_tau_std"

    obs = [(50_000 + i * 20_000, 1000 + (i % 4) * 500) for i in range(20)]
    est = estimate_saez_schedule(obs, cutoffs, prev_ema_elasticity=0.25, alpha=0.02, min_samples=10)
    assert est.status == "estimated"
    assert est.instant_elasticity is not None and est.instant_elasticity >= 0.0
    assert abs(est.ema_elasticity - (0.02 * est.instant_elasticity + 0.98 * 0.25)) < 1e-9

    store = Store(str(tmp_path / "fisc.db"))
    try:
        v039.verify(store.conn)
        svc = FiscalPolicyService(store, {"regime": "saez", "saez_ema_alpha": 0.02}, engine_semantics_version=30)
        res = svc.persist_saez_update(10, obs)
        assert len(res["state_sha256"]) == 64
        assert len(res["schedule_sha256"]) == 64
        with pytest.raises(sqlite3.IntegrityError, match="immutable"):
            store.execute("UPDATE fiscal_tax_schedules SET scale_factor=2.0 WHERE id=?", (res["schedule_id"],))
        with pytest.raises(sqlite3.IntegrityError, match="permanent"):
            store.execute("DELETE FROM fiscal_saez_state WHERE id=?", (res["saez_id"],))
    finally:
        store.close()


def test_rebate_conservation_and_payroll_only_base(tmp_path: Path):
    payouts, retained = apportion_rebate_cents(1003, [5, 2, 9], "equal_floor_gov_retains")
    assert payouts == {2: 334, 5: 334, 9: 334} and retained == 1
    assert sum(payouts.values()) + retained == 1003

    payouts_lr, retained_lr = apportion_rebate_cents(1003, [5, 2, 9], "largest_remainder")
    assert payouts_lr == {2: 335, 5: 334, 9: 334} and retained_lr == 0
    assert sum(payouts_lr.values()) + retained_lr == 1003

    store = Store(str(tmp_path / "pay.db"))
    try:
        ledger = Ledger(store)
        treasury = ledger.system_account("sys:treasury", currency_code="USD")
        chk = ledger.create_account("agent", 1, "checking", currency_code="USD")
        ledger.transfer(0, treasury, chk, 500_000, kind="loan")
        svc = FiscalPolicyService(
            store,
            {"regime": "fixed_brackets", "brackets": [{"cutoff_cents": 0, "rate_bps": 1000}, {"cutoff_cents": 100_000, "rate_bps": 2500}]},
            engine_semantics_version=30,
        )
        # Loan balance never changes tax on a $500 wage.
        tax, marg = svc.compute_withholding(50_000)
        assert tax == 5_000 and marg == 1000
        assert ledger.reconcile()[0] is True
    finally:
        store.close()
