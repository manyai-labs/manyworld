"""Founder firm, hiring, credit-officer, and borrower financial context views."""
from __future__ import annotations

import json
from dataclasses import asdict
from typing import Any, Optional

from engine.semantics import DISTRESS_CREDIT_GROWTH_SEMANTICS_VERSION
from engine.store import load_json
from engine.recovery import assess_recovery
from .prompt_constants import (
    NON_GOODS_FIRM_SECTORS,
    _seed,
)




class _PromptFirmContextMixin:
    def _firm_view(self, firm, tick: int, *,
                   recovery_settings_at_tick: dict | None = None) -> dict:
        if recovery_settings_at_tick is None:
            recovery_settings_at_tick = self._active_recovery_settings(tick)
        firm_id = int(firm["id"])
        prod = load_json(firm["product_json"], {}) or {}
        firm_config = self.config.get("firms", {})
        workforce_recovery_enabled = self._workforce_recovery_enabled(
            tick, firm["sector"])
        target_headcount = int(firm_config.get("target_headcount", 3))
        if (
            workforce_recovery_enabled
            and firm_config.get("workforce_recovery_target_headcount") is not None
        ):
            target_headcount = int(
                firm_config["workforce_recovery_target_headcount"])
        employee_summary = self.store.query(
            "SELECT COALESCE(SUM(wage_cents),0) AS pay, COUNT(*) AS n FROM employments "
            "WHERE firm_id=? AND status='active'", (firm_id,))[0]
        employee_roster = [{
            "employment_id": int(row["employment_id"]),
            "agent_id": int(row["agent_id"]), "occupation": row["occupation"],
            "wage": int(row["wage_cents"]),
            "pay_interval_ticks": int(row["pay_interval_ticks"]),
        } for row in self.store.query(
            "SELECT e.id AS employment_id,e.agent_id,e.wage_cents,e.pay_interval_ticks,"
            "a.occupation "
            "FROM employments e JOIN agents a ON a.id=e.agent_id "
            "WHERE e.firm_id=? AND e.status='active' ORDER BY e.id", (firm_id,))]
        sector = str(firm["sector"] or "").strip().lower()
        is_service_firm = (
            self._service_sector_prompts_active()
            and sector in NON_GOODS_FIRM_SECTORS
        )
        unit_cost_cents = int(
            prod.get("base_input_cost_cents", 180) * self.e.firms.commodity_index()
        )
        firm_account_id = int(firm["account_id"])
        price_cents = int(prod.get("unit_price_cents", 500))
        cash_cents = self.e.ledger.balance(firm_account_id)
        pending_loan = self.store.query_one(
            "SELECT 1 FROM loan_applications WHERE borrower_type='firm' AND borrower_id=? AND status='pending'",
            (firm_id,))
        recent_loan = None
        if self.engine_semantics_version >= 7:
            recent_loan = self.store.query_one(
                "SELECT 1 FROM loan_applications WHERE borrower_type='firm' AND borrower_id=? "
                "AND tick>? ORDER BY id DESC LIMIT 1", (firm_id, tick - 7))
        pending_pitch = self.store.query_one(
            "SELECT 1 FROM pitches WHERE firm_id=? AND status='pending'", (firm_id,))
        view: dict[str, Any]
        if is_service_firm:
            view = {
                "firm_id": firm_id, "name": firm["name"], "sector": firm["sector"],
                "service_firm": True,
                "price": price_cents,
                "cash": cash_cents,
                "employees": int(employee_summary["n"]),
                "employee_roster": employee_roster,
                "payroll": int(employee_summary["pay"]),
                "target_headcount": target_headcount,
                "has_pending_loan": pending_loan is not None,
                "has_pending_pitch": pending_pitch is not None,
                "is_private": firm["status"] == "private",
            }
            if sector == "health":
                medical_rows = self.store.query(
                    "SELECT t.tick, t.memo, le.delta_cents "
                    "FROM ledger_entries le JOIN transactions t ON t.id=le.txn_id "
                    "WHERE le.account_id=? AND le.delta_cents>0 "
                    "AND t.kind IN ('medical_cost','insurance_claim') "
                    "AND t.tick BETWEEN ? AND ?",
                    (firm_account_id, tick - 3, tick),
                )
                distinct_visits = {
                    (int(row["tick"]), str(row["memo"] or "").rsplit(" ", 1)[-1])
                    for row in medical_rows
                }
                view["recent_medical_visits"] = len(distinct_visits)
                view["recent_revenue"] = sum(
                    int(row["delta_cents"]) for row in medical_rows
                )
            elif sector == "insurance":
                view["active_policies"] = int(self.store.scalar(
                    "SELECT COUNT(*) FROM insurance_policies "
                    "WHERE insurer_firm_id=? AND status='active'",
                    (firm_id,),
                    default=0,
                ) or 0)
                view["recent_premium_receipts"] = int(self.store.scalar(
                    "SELECT COALESCE(SUM(le.delta_cents),0) "
                    "FROM ledger_entries le JOIN transactions t ON t.id=le.txn_id "
                    "WHERE le.account_id=? AND le.delta_cents>0 "
                    "AND t.kind='insurance_premium' AND t.tick BETWEEN ? AND ?",
                    (firm_account_id, tick - 3, tick),
                    default=0,
                ) or 0)
                view["recent_claims_paid"] = int(self.store.scalar(
                    "SELECT COALESCE(ABS(SUM(le.delta_cents)),0) "
                    "FROM ledger_entries le JOIN transactions t ON t.id=le.txn_id "
                    "WHERE le.account_id=? AND le.delta_cents<0 "
                    "AND t.kind='insurance_claim' AND t.tick BETWEEN ? AND ?",
                    (firm_account_id, tick - 3, tick),
                    default=0,
                ) or 0)
        else:
            sales = int(self.store.scalar(
                "SELECT COUNT(*) FROM events WHERE kind='goods_sale' AND tick>=? "
                "AND json_extract(payload_json,'$.firm_id')=?", (tick - 3, firm_id), default=0))
            view = {
                "firm_id": firm_id, "name": firm["name"], "sector": firm["sector"],
                "inventory": int(firm["inventory"]),
                "price": price_cents,
                "unit_cost": unit_cost_cents,
                "cash": cash_cents,
                "employees": int(employee_summary["n"]),
                "employee_roster": employee_roster,
                "payroll": int(employee_summary["pay"]),
                "recent_sales": sales,
                "target_headcount": target_headcount,
                "has_pending_loan": pending_loan is not None,
                "has_pending_pitch": pending_pitch is not None,
                "is_private": firm["status"] == "private",
            }
        if workforce_recovery_enabled:
            view["open_jobs"] = int(self.store.scalar(
                "SELECT COUNT(*) FROM jobs WHERE firm_id=? AND status='open'",
                (firm_id,), default=0))
        if isinstance(prod.get("business_idea"), dict):
            view["business_idea"] = dict(prod["business_idea"])
        if self.engine_semantics_version >= 7:
            view["has_recent_loan_application"] = recent_loan is not None
        if self.engine_semantics_version >= DISTRESS_CREDIT_GROWTH_SEMANTICS_VERSION:
            view["region_id"] = int(firm["region_id"]) if firm["region_id"] is not None else None
            view["currency_code"] = str(firm["currency_code"] or "USD").upper()
            view["has_active_urban_project"] = bool(
                self.store.query_one(
                    "SELECT 1 FROM urban_construction_projects "
                    "WHERE firm_id=? AND status IN ('building','completed') LIMIT 1",
                    (firm_id,),
                )
            )
        if self.engine_semantics_version >= 6:
            qualification = self.e.firms.ipo_qualification(tick, firm_id)
            active_offering = self.store.query_one(
                "SELECT id,shares_offered,reserve_price_cents,minimum_subscription_bps "
                "FROM ipo_offerings WHERE firm_id=? AND status='building'", (firm_id,))
            view["ipo_qualification"] = qualification
            view["active_ipo"] = ({
                "offering_id": int(active_offering["id"]),
                "shares_offered": int(active_offering["shares_offered"]),
                "reserve_price": int(active_offering["reserve_price_cents"]),
                "minimum_subscription_bps": int(active_offering["minimum_subscription_bps"]),
                "book_demand": int(self.store.scalar(
                    "SELECT COALESCE(SUM(qty),0) FROM ipo_bids "
                    "WHERE offering_id=? AND status='open'", (int(active_offering["id"]),),
                    default=0)),
            } if active_offering else None)
        if recovery_settings_at_tick is not None and not is_service_firm:
            observation_ticks = int(recovery_settings_at_tick["sales_observation_ticks"])
            observation_start = max(0, int(tick) - observation_ticks)
            observation_end = int(tick) - 1
            recovery_sales_units = int(self.store.scalar(
                "SELECT COALESCE(SUM(json_extract(payload_json,'$.qty')),0) FROM events "
                "WHERE kind='goods_sale' AND tick>=? AND tick<=? "
                "AND json_extract(payload_json,'$.firm_id')=?",
                (observation_start, observation_end, firm_id), default=0) or 0)
            unmet_demand_units = int(self.store.scalar(
                "SELECT COALESCE(SUM(json_extract(payload_json,'$.qty')),0) "
                "FROM action_proposals WHERE action_type='buy_goods' "
                "AND validation_status='rejected' "
                "AND json_extract(result_json,'$.reason')='out of stock' "
                "AND tick>=? AND tick<=? "
                "AND json_extract(payload_json,'$.firm_id')=?",
                (observation_start, observation_end, firm_id), default=0) or 0)
            open_vacancies = int(self.store.scalar(
                "SELECT COUNT(*) FROM jobs WHERE firm_id=? AND status='open'",
                (firm_id,), default=0) or 0)
            output_per_worker = int(prod.get("output_per_worker", 0))
            wage_floor = int(recovery_settings_at_tick["wage_floor_cents"])
            recovery_inputs = {
                "price_cents": int(view["price"]),
                "input_cost_cents": unit_cost_cents,
                "output_per_worker": int(prod.get("output_per_worker", 0)),
                "pay_interval_ticks": int(self.config.get("firms", {}).get(
                    "pay_interval_ticks", 30)),
                "wage_cents": int(recovery_settings_at_tick["wage_floor_cents"]),
                "cash_cents": int(view["cash"]),
                "current_payroll_cents": int(view["payroll"]),
                "current_headcount": int(view["employees"]),
                "target_headcount": int(view["target_headcount"]),
                "recent_sales_units": recovery_sales_units,
                "unmet_demand_units": unmet_demand_units,
            }
            assessment = assess_recovery(
                enabled=True,
                settings=recovery_settings_at_tick,
                **recovery_inputs,
            )
            view["recovery"] = {
                "active": True,
                "settings": dict(recovery_settings_at_tick),
                "inputs": recovery_inputs,
                "recent_sales_units": recovery_sales_units,
                "unmet_demand_units": unmet_demand_units,
                "open_vacancies": open_vacancies,
                "max_headcount_per_firm": int(
                    recovery_settings_at_tick["max_headcount_per_firm"]),
                "assessment": asdict(assessment),
            }
        return view

    def _firm_applications(self, firm_id: int, *,
                           include_posted_wage: bool = False,
                           actionable_only: bool = False,
                           exclude_agent_id: int | None = None) -> list[dict]:
        open_job_clause = " AND j.status='open'" if actionable_only else ""
        exclude_agent_clause = (
            " AND ap.agent_id<>?" if exclude_agent_id is not None else "")
        params = ((firm_id, int(exclude_agent_id))
                  if exclude_agent_id is not None else (firm_id,))
        if self.engine_semantics_version >= 6:
            rows = self.store.query(
                "SELECT ap.id AS application_id,ap.agent_id,ap.job_id,ap.state,"
                "a.occupation,a.age,j.wage_cents AS posted_wage,jo.id AS current_offer_id,"
                "jo.proposer_agent_id,jo.wage_cents AS current_offer_wage,"
                "(SELECT COUNT(*) FROM job_offers job_offer "
                " JOIN applications job_application "
                " ON job_application.id=job_offer.application_id "
                " WHERE job_application.job_id=ap.job_id "
                " AND job_offer.status='pending') AS job_pending_offer_count "
                "FROM applications ap JOIN jobs j ON j.id=ap.job_id "
                "JOIN agents a ON a.id=ap.agent_id "
                "JOIN firms f ON f.id=j.firm_id "
                "JOIN accounts candidate_wallet "
                "ON candidate_wallet.id=a.checking_account_id "
                "LEFT JOIN job_offers jo ON jo.application_id=ap.id AND jo.status='pending' "
                "WHERE j.firm_id=?" + open_job_clause + exclude_agent_clause + " "
                "AND candidate_wallet.currency_code=f.currency_code "
                "AND ap.state IN ('pending','negotiating') ORDER BY ap.id",
                params)
            return [{
                "application_id": int(r["application_id"]), "agent_id": int(r["agent_id"]),
                "job_id": int(r["job_id"]), "occupation": r["occupation"],
                "age": int(r["age"]), "state": r["state"],
                "posted_wage": int(r["posted_wage"]),
                "current_offer_id": (int(r["current_offer_id"])
                                     if r["current_offer_id"] is not None else None),
                "current_offer_wage": (int(r["current_offer_wage"])
                                       if r["current_offer_wage"] is not None else None),
                "current_proposer_agent_id": (int(r["proposer_agent_id"])
                                               if r["proposer_agent_id"] is not None else None),
                "job_pending_offer_count": int(r["job_pending_offer_count"]),
            } for r in rows]
        if include_posted_wage:
            rows = self.store.query(
                "SELECT ap.id AS application_id, ap.agent_id AS agent_id, ap.job_id AS job_id, "
                "a.occupation AS occupation, a.age AS age,j.wage_cents AS posted_wage "
                "FROM applications ap JOIN jobs j ON j.id=ap.job_id "
                "JOIN agents a ON a.id=ap.agent_id "
                "WHERE j.firm_id=?" + open_job_clause + exclude_agent_clause + " "
                "AND ap.state='pending' ORDER BY ap.id",
                params)
            return [{"application_id": int(r["application_id"]),
                     "agent_id": int(r["agent_id"]), "job_id": int(r["job_id"]),
                     "occupation": r["occupation"], "age": int(r["age"]),
                     "posted_wage": int(r["posted_wage"])}
                    for r in rows]
        rows = self.store.query(
            "SELECT ap.id AS application_id, ap.agent_id AS agent_id, ap.job_id AS job_id, "
            "a.occupation AS occupation, a.age AS age FROM applications ap "
            "JOIN jobs j ON j.id=ap.job_id JOIN agents a ON a.id=ap.agent_id "
            "WHERE j.firm_id=?" + open_job_clause + exclude_agent_clause + " "
            "AND ap.state='pending' ORDER BY ap.id",
            params)
        return [{"application_id": int(r["application_id"]),
                 "agent_id": int(r["agent_id"]), "job_id": int(r["job_id"]),
                 "occupation": r["occupation"], "age": int(r["age"])}
                for r in rows]

    def _firm_job_offers(self, firm_id: int, *,
                         actionable_only: bool = False) -> list[dict]:
        open_job_clause = " AND j.status='open'" if actionable_only else ""
        rows = self.store.query(
            "SELECT jo.id AS offer_id,jo.application_id,jo.proposer_agent_id,"
            "jo.wage_cents,ap.agent_id,ap.job_id,j.title,j.wage_cents AS posted_wage,"
            "a.alive AS candidate_alive,a.retired AS candidate_retired,"
            "EXISTS(SELECT 1 FROM employments e "
            " WHERE e.agent_id=ap.agent_id AND e.status='active') AS candidate_employed "
            "FROM job_offers jo JOIN applications ap ON ap.id=jo.application_id "
            "JOIN jobs j ON j.id=ap.job_id "
            "JOIN agents a ON a.id=ap.agent_id "
            "WHERE j.firm_id=? "
            + open_job_clause + " AND jo.status='pending' AND ap.state='negotiating' "
            "AND jo.proposer_agent_id=ap.agent_id ORDER BY jo.id", (firm_id,))
        return [{
            "offer_id": int(row["offer_id"]),
            "application_id": int(row["application_id"]),
            "candidate_agent_id": int(row["agent_id"]),
            "job_id": int(row["job_id"]), "title": row["title"],
            "posted_wage": int(row["posted_wage"]),
            "requested_wage": int(row["wage_cents"]),
            "proposer_agent_id": int(row["proposer_agent_id"]),
            "candidate_alive": bool(row["candidate_alive"]),
            "candidate_retired": bool(row["candidate_retired"]),
            "candidate_employed": bool(row["candidate_employed"]),
        } for row in rows]

    # ── institutional contexts ───────────────────────────────────────────────
    def _credit_officer_context(self, a, tick: int) -> dict:
        bank_id = int(a["employer_id"]) if a["employer_id"] else self._officer_bank(int(a["id"]))
        if bank_id:
            apps = self.store.query(
                "SELECT * FROM loan_applications WHERE status='pending' AND bank_id=? ORDER BY id",
                (bank_id,))
        else:
            apps = self.store.query(
                "SELECT * FROM loan_applications WHERE status='pending' ORDER BY id")
        pending = []
        for ap in apps:
            income, net_worth = self._borrower_financials(ap["borrower_type"], int(ap["borrower_id"]))
            pending.append({"id": int(ap["id"]), "amount_cents": int(ap["amount_cents"]),
                            "purpose": ap["purpose"], "borrower_income_cents": income,
                            "borrower_net_worth_cents": net_worth})
            if self.e.bank.funding_policy is not None:
                pending[-1]["cash_collateral_cents"] = (json.loads(ap["collateral_json"] or "{}") or {}).get("cash", 0)
        return {"tick": tick, "purpose": "credit_officer", "rng_seed": _seed(int(a["id"]), tick),
                "agent": {"id": int(a["id"]), "name": a["name"], "role": "credit_officer"},
                "policy_rate_bps": self.e.policy_rate_bps(), "pending_loan_apps": pending,
                "banks": self._bank_views("public_status", own_bank_id=bank_id)}

    def _officer_bank(self, agent_id: int) -> Optional[int]:
        v = self.store.scalar(
            "SELECT b.id FROM agents a JOIN banks b ON b.id=a.employer_id "
            "WHERE a.id=? AND a.role='credit_officer' AND b.status='open'",
            (agent_id,), default=None)
        if v is None:
            # Legacy/custom databases may not retain the institutional employer
            # link. Preserve their historical first-open-bank behavior.
            v = self.store.scalar(
                "SELECT id FROM banks WHERE status='open' ORDER BY id LIMIT 1")
        return int(v) if v is not None else None

    def _borrower_financials(self, borrower_type: str, borrower_id: int) -> tuple[int, int]:
        if borrower_type == "agent":
            income = 0
            emp = self.store.query_one(
                "SELECT wage_cents, pay_interval_ticks FROM employments WHERE agent_id=? AND status='active'",
                (borrower_id,))
            if emp:
                income = int(emp["wage_cents"]) * (365 // max(1, int(emp["pay_interval_ticks"])))
            return income, self.e.ledger.net_worth_agent(borrower_id)
        firm = self.store.query_one("SELECT account_id FROM firms WHERE id=?", (borrower_id,))
        cash = self.e.ledger.balance(int(firm["account_id"])) if firm else 0
        # Income for underwriting = recent revenue annualised (a broke-but-selling
        # firm can still borrow), floored at cash so idle-rich firms qualify too.
        tick = self.store.tick
        revenue_30 = int(self.store.scalar(
            "SELECT COALESCE(SUM(json_extract(payload_json,'$.total_cents')),0) FROM events "
            "WHERE kind='goods_sale' AND tick>? AND json_extract(payload_json,'$.firm_id')=?",
            (tick - 30, borrower_id), default=0))
        income = max(revenue_30 * 12, cash)
        return income, cash
