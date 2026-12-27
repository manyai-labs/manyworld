"""Citizen credit bureau, risk-based credit pricing, personal bankruptcy, and eviction/shelter loop (Semantics 31+).

All monetary effects (non-exempt liquidation recoveries, bank equity chargeoffs,
and optional baseline housing rent payments) settle through ``Ledger`` with zero
drift. Historical runs on Semantics <= 30 never instantiate or invoke these hooks.
"""
from __future__ import annotations

import json
from typing import Any

from .ledger import SYS_HOUSING, SYS_LOSS, Ledger, Leg
from .rationing import allocate_largest_remainder
from .semantics import DISTRESS_CREDIT_GROWTH_SEMANTICS_VERSION
from .store import Store


DEFAULT_INITIAL_SCORE = 650
MIN_CREDIT_SCORE = 300
MAX_CREDIT_SCORE = 850
DEFAULT_MIN_UNSECURED_SCORE = 500
DEFAULT_BANKRUPTCY_COOLDOWN_TICKS = 90
DEFAULT_EXEMPT_CASH_FLOOR_CENTS = 50_000
DEFAULT_EVICTION_GRACE_TICKS = 3
DEFAULT_DAILY_BASELINE_RENT_CENTS = 0


def _clamp_score(score: int) -> int:
    return max(MIN_CREDIT_SCORE, min(MAX_CREDIT_SCORE, int(score)))


def credit_risk_spread_bps(credit_score: int) -> int:
    """Map a 300..850 credit score to a deterministic APR spread in basis points."""
    score = _clamp_score(credit_score)
    if score >= 760:
        return -150
    if score >= 700:
        return -50
    if score >= 640:
        return 0
    if score >= 580:
        return 150
    if score >= 500:
        return 350
    return 600


class CitizenCreditBureau:
    """Deterministic citizen credit scoring, personal bankruptcy, and housing eviction."""

    def __init__(self, economy: Any) -> None:
        self.e = economy
        self.store: Store = economy.store
        self.ledger: Ledger = economy.ledger
        self.engine_semantics_version = int(economy.engine_semantics_version)
        cfg = economy.config.get("credit_bureau")
        cfg = cfg if isinstance(cfg, dict) else {}
        self.enabled = (
            self.engine_semantics_version >= DISTRESS_CREDIT_GROWTH_SEMANTICS_VERSION
            and bool(cfg.get("enabled", True))
        )
        self.initial_score = _clamp_score(int(cfg.get("initial_score", DEFAULT_INITIAL_SCORE)))
        self.min_unsecured_score = _clamp_score(
            int(cfg.get("min_unsecured_score", DEFAULT_MIN_UNSECURED_SCORE))
        )
        self.bankruptcy_cooldown_ticks = max(
            1, int(cfg.get("bankruptcy_cooldown_ticks", DEFAULT_BANKRUPTCY_COOLDOWN_TICKS))
        )
        self.exempt_cash_floor_cents = max(
            0, int(cfg.get("exempt_cash_floor_cents", DEFAULT_EXEMPT_CASH_FLOOR_CENTS))
        )
        self.eviction_grace_ticks = max(
            1, int(cfg.get("eviction_grace_ticks", DEFAULT_EVICTION_GRACE_TICKS))
        )
        self.daily_baseline_rent_cents = max(
            0, int(cfg.get("daily_baseline_rent_cents", DEFAULT_DAILY_BASELINE_RENT_CENTS))
        )
        self.collect_baseline_rent = bool(cfg.get("collect_baseline_rent", False))

    def _has_tables(self) -> bool:
        return bool(
            self.store.scalar(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='citizen_credit_profiles'"
            )
        )

    def ensure_profile(self, agent_id: int, tick: int = 0) -> dict[str, Any]:
        """Return a citizen's credit profile, creating the default row if needed."""
        aid = int(agent_id)
        if not self._has_tables():
            return {
                "agent_id": aid,
                "credit_score": self.initial_score,
                "bankruptcy_cooldown_until_tick": 0,
                "bankruptcy_count": 0,
                "eviction_count": 0,
                "rent_arrears_cents": 0,
                "arrears_ticks": 0,
                "shelter_status": "housed",
                "last_updated_tick": int(tick),
            }
        row = self.store.query_one(
            "SELECT * FROM citizen_credit_profiles WHERE agent_id=?",
            (aid,),
        )
        if row is not None:
            return dict(row)
        self.store.execute(
            "INSERT OR IGNORE INTO citizen_credit_profiles("
            "agent_id,credit_score,bankruptcy_cooldown_until_tick,bankruptcy_count,"
            "eviction_count,rent_arrears_cents,arrears_ticks,shelter_status,last_updated_tick"
            ") VALUES(?,?,0,0,0,0,0,'housed',?)",
            (aid, self.initial_score, max(0, int(tick))),
        )
        created = self.store.query_one(
            "SELECT * FROM citizen_credit_profiles WHERE agent_id=?",
            (aid,),
        )
        return dict(created) if created is not None else {
            "agent_id": aid,
            "credit_score": self.initial_score,
            "bankruptcy_cooldown_until_tick": 0,
            "bankruptcy_count": 0,
            "eviction_count": 0,
            "rent_arrears_cents": 0,
            "arrears_ticks": 0,
            "shelter_status": "housed",
            "last_updated_tick": max(0, int(tick)),
        }

    def get_profile(self, agent_id: int) -> dict[str, Any] | None:
        if not self.enabled or not self._has_tables():
            return None
        row = self.store.query_one(
            "SELECT * FROM citizen_credit_profiles WHERE agent_id=?",
            (int(agent_id),),
        )
        if row is None:
            return {
                "agent_id": int(agent_id),
                "credit_score": self.initial_score,
                "bankruptcy_cooldown_until_tick": 0,
                "bankruptcy_count": 0,
                "eviction_count": 0,
                "rent_arrears_cents": 0,
                "arrears_ticks": 0,
                "shelter_status": "housed",
                "last_updated_tick": 0,
            }
        return dict(row)

    def shelter_status(self, agent_id: int) -> str:
        if not self.enabled or not self._has_tables():
            return "housed"
        value = self.store.scalar(
            "SELECT shelter_status FROM citizen_credit_profiles WHERE agent_id=?",
            (int(agent_id),),
            default="housed",
        )
        return str(value or "housed")

    def evaluate_loan_application(
        self,
        tick: int,
        agent_id: int,
        base_rate_bps: int,
        *,
        amount_cents: int | None = None,
        collateral: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Gate personal credit by bankruptcy cooldown/score and apply risk spread."""
        if not self.enabled or not self._has_tables():
            return {
                "approved": True,
                "reason": "disabled",
                "credit_score": self.initial_score,
                "delta_bps": 0,
                "adjusted_rate_bps": int(base_rate_bps),
                "cooldown_until_tick": 0,
            }
        profile = self.ensure_profile(agent_id, tick)
        score = int(profile["credit_score"])
        cooldown_until = int(profile["bankruptcy_cooldown_until_tick"])
        cash_collateral = int((collateral or {}).get("cash") or 0)

        if int(tick) < cooldown_until:
            return {
                "approved": False,
                "reason": "bankruptcy_cooldown",
                "credit_score": score,
                "delta_bps": 0,
                "adjusted_rate_bps": int(base_rate_bps),
                "cooldown_until_tick": cooldown_until,
            }
        # Require at least 25% cash collateralization to waive the minimum unsecured score gate.
        if amount_cents is not None and int(amount_cents) > 0:
            sufficient_collateral = cash_collateral * 4 >= int(amount_cents)
        else:
            sufficient_collateral = cash_collateral > 0
        if score < self.min_unsecured_score and not sufficient_collateral:
            return {
                "approved": False,
                "reason": "insufficient_credit_score",
                "credit_score": score,
                "delta_bps": 0,
                "adjusted_rate_bps": int(base_rate_bps),
                "cooldown_until_tick": cooldown_until,
            }
        delta_bps = credit_risk_spread_bps(score)
        if int(base_rate_bps) == 0 and delta_bps <= 0:
            adjusted = 0
        else:
            adjusted = max(50, min(30_000, int(base_rate_bps) + delta_bps))
        return {
            "approved": True,
            "reason": "ok",
            "credit_score": score,
            "delta_bps": delta_bps,
            "adjusted_rate_bps": adjusted,
            "cooldown_until_tick": cooldown_until,
        }

    def _adjust_score(self, tick: int, agent_id: int, delta: int) -> int:
        profile = self.ensure_profile(agent_id, tick)
        new_score = _clamp_score(int(profile["credit_score"]) + int(delta))
        self.store.execute(
            "UPDATE citizen_credit_profiles SET credit_score=?, last_updated_tick=? "
            "WHERE agent_id=?",
            (new_score, max(0, int(tick)), int(agent_id)),
        )
        return new_score

    def record_loan_payment(
        self,
        tick: int,
        agent_id: int,
        *,
        on_time: bool,
        paid_off: bool = False,
    ) -> int | None:
        if not self.enabled or not self._has_tables():
            return None
        delta = (8 + (12 if paid_off else 0)) if on_time else -35
        return self._adjust_score(tick, agent_id, delta)

    def record_loan_default(
        self,
        tick: int,
        agent_id: int,
        *,
        loan_id: int,
        charged_off_cents: int,
    ) -> int | None:
        if not self.enabled or not self._has_tables():
            return None
        new_score = self._adjust_score(tick, agent_id, -110)
        self.store.log_event(
            tick,
            "credit_score_updated",
            {
                "agent_id": int(agent_id),
                "credit_score": new_score,
                "reason": "loan_default",
                "loan_id": int(loan_id),
                "charged_off_cents": int(charged_off_cents),
            },
            phase="NIGHT_CLOSE",
            subject_type="agent",
            subject_id=int(agent_id),
            importance=1.5,
        )
        return new_score

    def _primary_currency(self, agent_id: int) -> str:
        checking_id = self.ledger.agent_checking_id(int(agent_id))
        if checking_id is not None:
            raw = self.store.scalar(
                "SELECT currency_code FROM accounts WHERE id=?",
                (int(checking_id),),
                default=None,
            )
            if raw:
                return str(raw).upper()
        first_acct = self.store.scalar(
            "SELECT currency_code FROM accounts WHERE owner_type='agent' AND owner_id=? "
            "AND kind IN ('checking','savings','fx') "
            "ORDER BY CASE kind WHEN 'checking' THEN 0 WHEN 'fx' THEN 1 ELSE 2 END, id LIMIT 1",
            (int(agent_id),),
            default=None,
        )
        if first_acct:
            return str(first_acct).upper()
        return "USD"

    def can_file_bankruptcy(self, tick: int, agent_id: int) -> tuple[bool, str]:
        if not self.enabled:
            return False, "personal bankruptcy requires Semantics 31"
        if not self._has_tables():
            raise RuntimeError(
                "Semantics 31 credit bureau requires v042 citizen_credit_profiles tables"
            )
        agent = self.store.query_one("SELECT * FROM agents WHERE id=?", (int(agent_id),))
        if not agent or not agent["alive"]:
            return False, "living citizen required"
        if int(agent["age"] or 0) < 18:
            return False, "adult citizen required"
        # Read-only lookup: prompt builders and observe() must never mutate authoritative tables.
        profile = self.get_profile(int(agent_id))
        cooldown_until = int(profile["bankruptcy_cooldown_until_tick"]) if profile else 0
        if int(tick) < cooldown_until:
            return False, "bankruptcy cooldown is active"
        primary_currency = self._primary_currency(int(agent_id))
        debt_by_ccy: dict[str, int] = {}
        for row in self.store.query(
            "SELECT UPPER(COALESCE(b.currency_code, 'USD')) AS ccy, "
            "COALESCE(SUM(l.outstanding_cents), 0) AS total_debt "
            "FROM loans l JOIN banks b ON b.id=l.bank_id "
            "WHERE l.borrower_type='agent' AND l.borrower_id=? AND l.status='active' "
            "GROUP BY UPPER(COALESCE(b.currency_code, 'USD'))",
            (int(agent_id),),
        ):
            amt = int(row["total_debt"] or 0)
            if amt > 0:
                debt_by_ccy[str(row["ccy"])] = amt
        arrears = int(profile["rent_arrears_cents"]) if profile else 0
        if arrears > 0:
            debt_by_ccy[primary_currency] = debt_by_ccy.get(primary_currency, 0) + arrears
        if not debt_by_ccy:
            return False, "no dischargeable debt"
        cash_by_ccy: dict[str, int] = {}
        for row in self.store.query(
            "SELECT UPPER(COALESCE(currency_code, 'USD')) AS ccy, "
            "COALESCE(SUM(CASE WHEN balance_cents > 0 THEN balance_cents ELSE 0 END), 0) AS total_cash "
            "FROM accounts WHERE owner_type='agent' AND owner_id=? AND kind IN ('checking','savings','fx') "
            "GROUP BY UPPER(COALESCE(currency_code, 'USD'))",
            (int(agent_id),),
        ):
            cash_by_ccy[str(row["ccy"])] = int(row["total_cash"] or 0)
        insolvent = False
        for ccy, debt_amt in sorted(debt_by_ccy.items()):
            exempt = self.exempt_cash_floor_cents if ccy == primary_currency else 0
            non_exempt = max(0, cash_by_ccy.get(ccy, 0) - exempt)
            if non_exempt < debt_amt:
                insolvent = True
                break
        if not insolvent:
            return False, "borrower has sufficient non-exempt cash to satisfy obligations"
        return True, "ok"

    def file_bankruptcy(
        self,
        tick: int,
        actor_id: int,
        action: dict[str, Any],
        *,
        phase: str = "EXECUTION",
    ) -> dict[str, Any]:
        """Discharge insolvent personal debt with an exempt cash floor and pro-rata bank recovery."""
        if not self.enabled or not self._has_tables():
            return {"ok": False, "reason": "personal bankruptcy requires Semantics 31"}
        if phase != "EXECUTION":
            return {"ok": False, "reason": "personal bankruptcy requires EXECUTION phase"}
        request_key = str(action.get("request_key") or "").strip()
        if not request_key:
            return {"ok": False, "reason": "request_key is required"}
        prior = self.store.query_one(
            "SELECT * FROM personal_bankruptcy_filings WHERE agent_id=? AND request_key=?",
            (int(actor_id), request_key),
        )
        if prior is not None:
            return {
                "ok": True,
                "filing_id": int(prior["id"]),
                "liquidated_cents": int(prior["liquidated_cents"]),
                "discharged_cents": int(prior["discharged_cents"]),
                "discharged_loans_count": int(prior["discharged_loans_count"]),
                "credit_score": int(prior["score_after"]),
                "cooldown_until_tick": int(prior["cooldown_until_tick"]),
                "idempotent_retry": True,
            }

        eligible, reason = self.can_file_bankruptcy(tick, actor_id)
        if not eligible:
            return {"ok": False, "reason": reason}

        aid = int(actor_id)
        profile = self.ensure_profile(aid, tick)
        score_before = int(profile["credit_score"])
        score_after = _clamp_score(score_before - 180)
        cooldown_until = int(tick) + self.bankruptcy_cooldown_ticks
        prior_arrears = int(profile["rent_arrears_cents"])

        primary_currency = self._primary_currency(aid)

        cap_to_equity = (
            self.e.bank.funding_policy is not None
            or (
                self.ledger.enforce_non_negative_balances
                and not self.ledger.allow_negative_equity
            )
        )

        with self.store.savepoint("personal_bankruptcy"):
            active_loans = self.store.query(
                "SELECT l.*, b.reserve_account_id, b.equity_account_id, b.currency_code AS bank_currency "
                "FROM loans l JOIN banks b ON b.id=l.bank_id "
                "WHERE l.borrower_type='agent' AND l.borrower_id=? AND l.status='active' "
                "ORDER BY l.id",
                (aid,),
            )
            agent_accts = self.store.query(
                "SELECT id, kind, currency_code, balance_cents FROM accounts "
                "WHERE owner_type='agent' AND owner_id=? AND kind IN ('checking','savings','fx') "
                "ORDER BY CASE kind WHEN 'checking' THEN 0 WHEN 'fx' THEN 1 ELSE 2 END, id",
                (aid,),
            )

            # Determine per-account exempt floor (protecting primary currency checking first).
            exempt_remaining = self.exempt_cash_floor_cents
            account_protected: dict[int, int] = {}
            for acct in agent_accts:
                acct_id = int(acct["id"])
                acct_ccy = str(acct["currency_code"] or "USD").upper()
                bal = max(0, self.ledger.balance(acct_id))
                if acct_ccy == primary_currency and exempt_remaining > 0:
                    protected = min(bal, exempt_remaining)
                    account_protected[acct_id] = protected
                    exempt_remaining -= protected
                else:
                    account_protected[acct_id] = 0

            loans_by_currency: dict[str, list[Any]] = {}
            for loan in active_loans:
                ccy = str(loan["bank_currency"] or "USD").upper()
                loans_by_currency.setdefault(ccy, []).append(loan)

            total_liquidated = 0
            total_loan_discharged = 0
            total_unbooked_chargeoff = 0
            discharged_loans_count = 0

            for ccy, loans in sorted(loans_by_currency.items()):
                ccy_accts = [
                    int(a["id"])
                    for a in agent_accts
                    if str(a["currency_code"] or "USD").upper() == ccy
                ]
                # Step 1: Satisfy pledged cash collateral ahead of unsecured pro-rata recovery.
                collateral_recovered: dict[int, int] = {}
                for loan in loans:
                    loan_id = int(loan["id"])
                    outstanding = max(0, int(loan["outstanding_cents"]))
                    raw_col = loan["collateral_json"]
                    pledged_cash = 0
                    if raw_col:
                        try:
                            parsed_col = json.loads(str(raw_col))
                            if isinstance(parsed_col, dict):
                                pledged_cash = max(0, int(parsed_col.get("cash") or 0))
                        except (TypeError, ValueError):
                            pledged_cash = 0
                    target_seize = min(pledged_cash, outstanding)
                    seized = 0
                    if target_seize > 0:
                        still = target_seize
                        for acct_id in ccy_accts:
                            if still <= 0:
                                break
                            avail = max(
                                0,
                                self.ledger.balance(acct_id) - account_protected.get(acct_id, 0),
                            )
                            take = min(avail, still)
                            if take <= 0:
                                continue
                            self.ledger.transfer(
                                tick,
                                acct_id,
                                int(loan["reserve_account_id"]),
                                take,
                                kind="personal_bankruptcy_recovery",
                                memo=f"personal bankruptcy collateral loan {loan_id}",
                            )
                            seized += take
                            still -= take
                    collateral_recovered[loan_id] = seized

                # Step 2: Pro-rata distribution of remaining non-exempt cash across remaining balances.
                non_exempt_pool = sum(
                    max(0, self.ledger.balance(acct_id) - account_protected.get(acct_id, 0))
                    for acct_id in ccy_accts
                )
                demands = {
                    int(loan["id"]): max(
                        0, int(loan["outstanding_cents"]) - collateral_recovered.get(int(loan["id"]), 0)
                    )
                    for loan in loans
                }
                total_demand = sum(demands.values())
                payout_pool = min(non_exempt_pool, total_demand)
                allocs = allocate_largest_remainder(payout_pool, demands)

                for loan in loans:
                    loan_id = int(loan["id"])
                    outstanding = int(loan["outstanding_cents"])
                    want_recover = int(allocs.get(loan_id, 0))
                    recovered = collateral_recovered.get(loan_id, 0)
                    if want_recover > 0:
                        still_needed = want_recover
                        for acct_id in ccy_accts:
                            if still_needed <= 0:
                                break
                            avail = max(
                                0,
                                self.ledger.balance(acct_id) - account_protected.get(acct_id, 0),
                            )
                            take = min(avail, still_needed)
                            if take <= 0:
                                continue
                            self.ledger.transfer(
                                tick,
                                acct_id,
                                int(loan["reserve_account_id"]),
                                take,
                                kind="personal_bankruptcy_recovery",
                                memo=f"personal bankruptcy loan {loan_id}",
                            )
                            recovered += take
                            still_needed -= take

                    shortfall = max(0, outstanding - recovered)
                    if shortfall > 0:
                        equity_acct = int(loan["equity_account_id"])
                        loss_acct = self.ledger.system_account(SYS_LOSS, currency_code=ccy)
                        equity_debit = (
                            min(shortfall, max(0, self.ledger.balance(equity_acct)))
                            if cap_to_equity
                            else shortfall
                        )
                        if equity_debit < shortfall:
                            total_unbooked_chargeoff += shortfall - equity_debit
                        if equity_debit > 0:
                            self.ledger.post(
                                tick,
                                "personal_bankruptcy_chargeoff",
                                [
                                    Leg(equity_acct, -equity_debit, "personal bankruptcy loan discharge"),
                                    Leg(loss_acct, equity_debit, "personal bankruptcy principal written off"),
                                ],
                                memo=f"discharge loan {loan_id}",
                            )
                    self.store.update(
                        "loans",
                        loan_id,
                        outstanding_cents=0,
                        status="discharged",
                    )
                    total_liquidated += recovered
                    total_loan_discharged += shortfall
                    discharged_loans_count += 1

            total_discharged = total_loan_discharged + prior_arrears
            next_shelter = (
                "housed"
                if str(profile["shelter_status"]) == "grace"
                else str(profile["shelter_status"])
            )
            self.store.execute(
                "UPDATE citizen_credit_profiles "
                "SET credit_score=?, bankruptcy_cooldown_until_tick=?, "
                "bankruptcy_count=bankruptcy_count+1, rent_arrears_cents=0, "
                "arrears_ticks=0, shelter_status=?, last_updated_tick=? "
                "WHERE agent_id=?",
                (score_after, cooldown_until, next_shelter, int(tick), aid),
            )
            filing_id = self.store.insert(
                "personal_bankruptcy_filings",
                agent_id=aid,
                filed_tick=int(tick),
                currency_code=primary_currency,
                exempt_floor_cents=self.exempt_cash_floor_cents,
                liquidated_cents=total_liquidated,
                discharged_cents=total_discharged,
                discharged_loans_count=discharged_loans_count,
                score_before=score_before,
                score_after=score_after,
                cooldown_until_tick=cooldown_until,
                request_key=request_key,
            )
            self.store.log_event(
                tick,
                "personal_bankruptcy_filed",
                {
                    "filing_id": filing_id,
                    "agent_id": aid,
                    "currency_code": primary_currency,
                    "exempt_floor_cents": self.exempt_cash_floor_cents,
                    "liquidated_cents": total_liquidated,
                    "discharged_cents": total_discharged,
                    "discharged_loans_count": discharged_loans_count,
                    "discharged_rent_arrears_cents": prior_arrears,
                    "unbooked_chargeoff_cents": total_unbooked_chargeoff,
                    "score_before": score_before,
                    "score_after": score_after,
                    "cooldown_until_tick": cooldown_until,
                },
                phase=phase,
                subject_type="agent",
                subject_id=aid,
                importance=3.0,
            )

        return {
            "ok": True,
            "filing_id": filing_id,
            "liquidated_cents": total_liquidated,
            "discharged_cents": total_discharged,
            "discharged_loans_count": discharged_loans_count,
            "credit_score": score_after,
            "cooldown_until_tick": cooldown_until,
        }

    def _regional_min_rental_cents(self, region_id: int) -> int:
        if not self.e.housing.enabled:
            return 0
        value = self.store.scalar(
            "SELECT MIN(t.daily_rent_cents) FROM construction_material_terms t "
            "JOIN construction_projects p ON p.id=t.project_id "
            "WHERE p.region_id=? AND p.status='completed' AND t.daily_rent_cents IS NOT NULL",
            (int(region_id),),
            default=0,
        )
        return max(0, int(value or 0))

    def _regional_housing_landlords(self, region_id: int, currency_code: str) -> list[tuple[int, int]]:
        rows = self.store.query(
            "SELECT DISTINCT f.id AS firm_id, f.account_id "
            "FROM places p JOIN firms f ON f.id=p.owner_id "
            "WHERE p.active=1 AND p.region_id=? AND p.owner_type='firm' "
            "AND (p.kind='residential_housing' "
            "OR json_extract(p.metadata_json, '$.building_type') IN ('residential_housing','housing') "
            "OR json_extract(p.metadata_json, '$.template_key')='housing') "
            "AND f.status IN ('private','listed') AND f.currency_code=? AND f.account_id IS NOT NULL "
            "ORDER BY f.id",
            (int(region_id), str(currency_code).upper()),
        )
        return [(int(r["firm_id"]), int(r["account_id"])) for r in rows]

    def _owns_home(self, agent_id: int, region_id: int) -> bool:
        if self.e.housing.enabled:
            if self.store.query_one(
                "SELECT 1 FROM construction_projects WHERE owner_type='agent' AND owner_id=? "
                "AND region_id=? AND target_place_type='private_home' AND status='completed' LIMIT 1",
                (int(agent_id), int(region_id)),
            ):
                return True
            # Household co-members living with a homeowner are also housed.
            if self.store.query_one(
                "SELECT 1 FROM household_memberships hm1 "
                "JOIN household_memberships hm2 ON hm2.household_id=hm1.household_id "
                "JOIN construction_projects cp ON cp.owner_type='agent' AND cp.owner_id=hm2.agent_id "
                "WHERE hm1.agent_id=? AND hm1.left_tick IS NULL AND hm2.left_tick IS NULL "
                "AND cp.region_id=? AND cp.target_place_type='private_home' AND cp.status='completed' "
                "LIMIT 1",
                (int(agent_id), int(region_id)),
            ):
                return True
        if self.store.query_one(
            "SELECT 1 FROM places p JOIN firms f ON f.id=p.owner_id "
            "WHERE p.active=1 AND p.region_id=? AND p.owner_type='firm' "
            "AND f.founder_agent_id=? AND f.status IN ('private','listed') "
            "AND (p.kind='residential_housing' "
            "OR json_extract(p.metadata_json, '$.building_type') IN ('residential_housing','housing') "
            "OR json_extract(p.metadata_json, '$.template_key')='housing') "
            "LIMIT 1",
            (int(region_id), int(agent_id)),
        ):
            return True
        return False

    def _paid_rental_recently(self, tick: int, agent_id: int) -> bool:
        if not self.e.housing.enabled:
            return False
        check_tick = max(0, int(tick) - 1)
        return bool(
            self.store.query_one(
                "SELECT 1 FROM housing_rent_days r "
                "JOIN household_memberships m ON m.household_id=r.household_id "
                "WHERE r.tick IN (?,?) AND m.agent_id=? AND m.left_tick IS NULL LIMIT 1",
                (int(tick), check_tick, int(agent_id)),
            )
        )

    def _rent_multiplier_bps(self, region_id: int) -> int:
        advisor = getattr(self.e, "city_growth", None)
        if advisor is not None and getattr(advisor, "enabled", False):
            return advisor.latest_rent_multiplier_bps(region_id)
        return 10_000

    def run_nightly(self, tick: int) -> None:
        """Nightly credit recovery, rent-arrears accounting, eviction, and shelter rehousing."""
        if not self.enabled:
            return
        if not self._has_tables():
            raise RuntimeError(
                "Semantics 31 credit bureau requires v042 citizen_credit_profiles tables"
            )
        agents = self.store.query(
            "SELECT id, age, kind, employer_id, region_id, checking_account_id "
            "FROM agents WHERE alive=1 ORDER BY id"
        )
        landlord_cache: dict[tuple[int, str], list[tuple[int, int]]] = {}
        multiplier_cache: dict[int, int] = {}

        for agent in agents:
            if str(agent["kind"] or "") != "citizen":
                continue
            aid = int(agent["id"])
            with self.store.savepoint(f"credit_nightly_{aid}"):
                profile = self.ensure_profile(aid, tick)
                # Weekly credit score recovery for employed citizens in good standing.
                if (
                    int(tick) > 0
                    and int(tick) % 7 == 0
                    and agent["employer_id"] is not None
                    and str(profile["shelter_status"]) == "housed"
                ):
                    has_missed = bool(
                        self.store.query_one(
                            "SELECT 1 FROM loans WHERE borrower_type='agent' AND borrower_id=? "
                            "AND status='active' AND missed_payments > 0 LIMIT 1",
                            (aid,),
                        )
                    )
                    if not has_missed and int(profile["credit_score"]) < MAX_CREDIT_SCORE:
                        self._adjust_score(tick, aid, 2)
                        profile["credit_score"] = _clamp_score(int(profile["credit_score"]) + 2)

                if int(agent["age"] or 0) < 18:
                    continue
                region_id = agent["region_id"]
                if region_id is None:
                    continue
                rid = int(region_id)
                if rid not in multiplier_cache:
                    multiplier_cache[rid] = self._rent_multiplier_bps(rid)

                due_rent = (
                    (self.daily_baseline_rent_cents * multiplier_cache[rid]) // 10_000
                    if self.collect_baseline_rent and self.daily_baseline_rent_cents > 0
                    else 0
                )
                if due_rent <= 0:
                    continue

                if self._owns_home(aid, rid) or self._paid_rental_recently(tick, aid):
                    if int(profile["rent_arrears_cents"]) > 0 or str(profile["shelter_status"]) != "housed":
                        was_shelter = str(profile["shelter_status"]) == "emergency_shelter"
                        self.store.execute(
                            "UPDATE citizen_credit_profiles SET rent_arrears_cents=0, "
                            "arrears_ticks=0, shelter_status='housed', last_updated_tick=? "
                            "WHERE agent_id=?",
                            (int(tick), aid),
                        )
                        if was_shelter:
                            self.store.log_event(
                                tick,
                                "citizen_rehoused",
                                {"agent_id": aid, "region_id": rid},
                                phase="NIGHT_CLOSE",
                                subject_type="agent",
                                subject_id=aid,
                                importance=1.5,
                            )
                    continue

                checking_id = agent["checking_account_id"]
                if checking_id is None:
                    checking_id = self.ledger.agent_checking_id(aid)
                bal = self.ledger.balance(int(checking_id)) if checking_id is not None else 0
                arrears = int(profile["rent_arrears_cents"])
                arrears_ticks = int(profile["arrears_ticks"])
                cur_shelter = str(profile["shelter_status"])

                if checking_id is not None and bal >= due_rent:
                    ccy = str(
                        self.store.scalar(
                            "SELECT currency_code FROM accounts WHERE id=?",
                            (int(checking_id),),
                            default="USD",
                        )
                        or "USD"
                    ).upper()
                    cache_key = (rid, ccy)
                    if cache_key not in landlord_cache:
                        landlord_cache[cache_key] = self._regional_housing_landlords(rid, ccy)
                    landlords = landlord_cache[cache_key]
                    recipient_acct = (
                        landlords[aid % len(landlords)][1]
                        if landlords
                        else self.ledger.ensure_system_account(SYS_HOUSING, currency_code=ccy)
                    )
                    # Pay today's rent plus up to one day of arrears (or whatever surplus is available).
                    pay_arrears = min(arrears, due_rent, max(0, bal - due_rent))
                    self.ledger.transfer(
                        tick,
                        int(checking_id),
                        recipient_acct,
                        due_rent + pay_arrears,
                        kind="housing_rent_payment",
                        memo=f"daily housing rent region {rid}",
                    )
                    new_arrears = max(0, arrears - pay_arrears)
                    new_status = "housed" if new_arrears == 0 else cur_shelter
                    new_arrears_ticks = 0 if new_arrears == 0 else arrears_ticks
                    self.store.execute(
                        "UPDATE citizen_credit_profiles SET rent_arrears_cents=?, "
                        "arrears_ticks=?, shelter_status=?, last_updated_tick=? WHERE agent_id=?",
                        (new_arrears, new_arrears_ticks, new_status, int(tick), aid),
                    )
                    if cur_shelter == "emergency_shelter" and new_status == "housed":
                        self.store.log_event(
                            tick,
                            "citizen_rehoused",
                            {"agent_id": aid, "region_id": rid},
                            phase="NIGHT_CLOSE",
                            subject_type="agent",
                            subject_id=aid,
                            importance=1.5,
                        )
                    continue

                # Unable to cover housing obligation -> accrue arrears, grace, then eviction.
                new_arrears = arrears + due_rent
                new_ticks = arrears_ticks + 1
                if cur_shelter == "emergency_shelter":
                    self.store.execute(
                        "UPDATE citizen_credit_profiles SET rent_arrears_cents=?, "
                        "arrears_ticks=?, last_updated_tick=? WHERE agent_id=?",
                        (new_arrears, new_ticks, int(tick), aid),
                    )
                elif new_ticks >= self.eviction_grace_ticks:
                    new_score = _clamp_score(int(profile["credit_score"]) - 35)
                    self.store.execute(
                        "UPDATE citizen_credit_profiles SET rent_arrears_cents=?, "
                        "arrears_ticks=?, shelter_status='emergency_shelter', "
                        "eviction_count=eviction_count+1, credit_score=?, last_updated_tick=? "
                        "WHERE agent_id=?",
                        (new_arrears, new_ticks, new_score, int(tick), aid),
                    )
                    self.store.log_event(
                        tick,
                        "citizen_evicted",
                        {
                            "agent_id": aid,
                            "region_id": rid,
                            "rent_arrears_cents": new_arrears,
                            "arrears_ticks": new_ticks,
                            "credit_score": new_score,
                        },
                        phase="NIGHT_CLOSE",
                        subject_type="agent",
                        subject_id=aid,
                        importance=2.5,
                    )
                else:
                    self.store.execute(
                        "UPDATE citizen_credit_profiles SET rent_arrears_cents=?, "
                        "arrears_ticks=?, shelter_status='grace', last_updated_tick=? "
                        "WHERE agent_id=?",
                        (new_arrears, new_ticks, int(tick), aid),
                    )
