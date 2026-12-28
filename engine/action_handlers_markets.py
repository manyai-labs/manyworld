"""Commerce, banking, labor, IPO, startup founding, exchange, VC, and insurance handlers."""
from __future__ import annotations

import json

from .action_types import _authorization_payload, _json
from .credit import LoanTerms
from .firms import DEFAULT_PRODUCT, normalize_business_idea
from .types import positive_integer_id


class _MarketActionHandlersMixin:
    """Mixin implementing market, labor, banking, credit, IPO, VC, and insurance actions."""

    def _do_buy_goods(self, tick, actor_id, action, phase) -> dict:
        firm_id = int(action.get("firm_id", 0))
        qty = int(action.get("qty", 0))
        if qty <= 0:
            return {"ok": False, "reason": "qty must be positive"}
        # Execute the counterparty the agent selected. The engine must not replace
        # a rejected decision with a different trade of its own invention.
        return self.e.firms.buy_goods(tick, actor_id, firm_id, qty)

    def _do_set_price(self, tick, actor_id, action, phase) -> dict:
        firm_id = int(action.get("firm_id", 0)) or self._owned_firm(actor_id)
        if not firm_id:
            return {"ok": False, "reason": "no firm to price"}
        if not self._controls_firm(actor_id, firm_id):
            return {"ok": False, "reason": "actor does not control firm"}
        raw_price = action.get("price", 0)
        if (self.engine_semantics_version >= 23 and self.e.production_network.site(firm_id) is not None
                and (type(raw_price) is not int or not 1 <= raw_price <= 1_000_000_000)):
            return {"ok": False, "reason": "registered supplier quote must be integer cents between 1 and 1000000000"}
        price = int(raw_price)
        if price <= 0:
            return {"ok": False, "reason": "price must be positive"}
        self.e.firms.set_price(tick, firm_id, price)
        return {"ok": True}

    def _do_transfer(self, tick, actor_id, action, phase) -> dict:
        to_acct = int(action.get("to_account", 0))
        amount = int(action.get("amount", 0))
        if amount <= 0:
            return {"ok": False, "reason": "amount must be positive"}
        from_acct = self.e.ledger.agent_checking_id(actor_id)
        if from_acct is None:
            return {"ok": False, "reason": "no source account"}
        dest = self.store.query_one(
            "SELECT id, owner_type, owner_id FROM accounts WHERE id=?", (to_acct,))
        if not dest:
            return {"ok": False, "reason": "destination account missing"}
        if (self.engine_semantics_version >= 22 and dest["owner_type"] == "education_enrollment") or (
            self.engine_semantics_version >= 29 and dest["owner_type"] == "education_scholarship"
        ):
            return {"ok": False, "reason": "education escrow only accepts recorded tuition"}
        if dest["owner_type"] == "agent" and not self._alive(int(dest["owner_id"] or 0)):
            return {"ok": False, "reason": "destination agent not alive"}
        if self.e.ledger.balance(from_acct) < amount:
            return {"ok": False, "reason": "insufficient funds"}
        self.e.ledger.transfer(tick, from_acct, to_acct, amount, kind="transfer",
                               memo=str(action.get("memo", ""))[:120])
        return {"ok": True, "amount_cents": amount}

    # ── bank-run primitive ───────────────────────────────────────────────────
    def _do_move_deposits(self, tick, actor_id, action, phase) -> dict:
        to_bank = int(action.get("to_bank_id", 0))
        if self.local_currency_action_surfaces:
            src = self.store.query_one(
                "SELECT ac.* FROM agents a JOIN accounts ac ON ac.id=a.checking_account_id "
                "WHERE a.id=? AND ac.owner_type='agent' AND ac.owner_id=? AND ac.balance_cents>0",
                (actor_id, actor_id))
        else:
            src = self.store.query_one(
                "SELECT * FROM accounts WHERE owner_type='agent' AND owner_id=? AND kind='checking' "
                "AND balance_cents>0 ORDER BY balance_cents DESC LIMIT 1", (actor_id,))
        if not src:
            return {"ok": False, "reason": "no deposits to move"}
        from_bank = int(src["bank_id"]) if src["bank_id"] is not None else 0
        amount = int(action.get("amount", 0)) or int(src["balance_cents"])
        amount = min(amount, int(src["balance_cents"]))
        if amount <= 0:
            return {"ok": False, "reason": "nothing to move"}
        to_bank_row = self.store.query_one("SELECT * FROM banks WHERE id=? AND status='open'", (to_bank,))
        if not to_bank_row or to_bank == from_bank:
            return {"ok": False, "reason": "invalid destination bank"}
        source_currency = str(src["currency_code"] or "USD")
        if str(to_bank_row["currency_code"] or "USD") != source_currency:
            return {"ok": False, "reason": "cross-currency deposit moves require the FX market"}

        # Liquidity check on the source bank — this is where a run bites.
        funding_enabled = self.e.bank.funding_policy is not None
        transfer_identity = (actor_id, int(src["id"]), to_bank)
        if from_bank and not self.e.bank.can_settle_outflow(from_bank, amount):
            shortfall = amount - self.e.bank.reserves(from_bank)
            if funding_enabled:
                shortfall += self.e.bank.clearing_overdraft_cents(from_bank)
            cb = self.e.central_bank_reserve_acct(source_currency)
            supported = False
            if cb is not None:
                supported = self.e.bank.attempt_liquidity_support(
                    tick, from_bank, shortfall, cb,
                    require_authorized_decision=self.engine_semantics_version >= 6,
                    phase=phase, source="deposit_transfer",
                    required_outflow_cents=amount if funding_enabled else None,
                    deposit_transfer_identity=transfer_identity if funding_enabled else None)
            if supported is None:
                pending = self.e.bank.pending_liquidity_requests(
                    bank_id=from_bank, limit=1)
                return {
                    "ok": False, "reason": "liquidity_support_pending",
                    "request_event_id": (
                        int(pending[0]["request_event_id"]) if pending else None),
                }
            if supported is False:
                self.e.bank.fail_bank(tick, from_bank, phase=phase)
                return {"ok": False, "reason": "bank_failed_during_run"}

        dest_acct = self._ensure_checking(actor_id, to_bank)
        if funding_enabled and from_bank:
            with self.store.savepoint("settled_deposit_transfer"):
                self.e.ledger.transfer(tick, int(src["id"]), dest_acct, amount, kind="deposit_move",
                                       memo=f"move to bank {to_bank}")
                self.e.bank.complete_deposit_transfer_request(tick, from_bank, transfer_identity, phase=phase)
        else:
            self.e.ledger.transfer(tick, int(src["id"]), dest_acct, amount, kind="deposit_move",
                                   memo=f"move to bank {to_bank}")
        # Point the agent's primary checking at the destination if the source is emptied.
        if self.e.ledger.balance(int(src["id"])) == 0:
            self.store.execute("UPDATE agents SET checking_account_id=? WHERE id=?", (dest_acct, actor_id))
        self.store.log_event(tick, "deposit_move", {
            "agent_id": actor_id, "from_bank": from_bank, "to_bank": to_bank,
            "amount_cents": amount}, phase=phase, subject_type="agent",
            subject_id=actor_id, importance=1.8)
        return {"ok": True, "amount_cents": amount}

    def _ensure_checking(self, agent_id: int, bank_id: int) -> int:
        row = self.store.query_one(
            "SELECT id FROM accounts WHERE owner_type='agent' AND owner_id=? AND bank_id=? AND kind='checking'",
            (agent_id, bank_id))
        if row:
            return int(row["id"])
        currency = str(self.store.scalar(
            "SELECT currency_code FROM banks WHERE id=?", (bank_id,), default="USD") or "USD")
        return self.e.ledger.create_account("agent", agent_id, "checking", bank_id=bank_id,
                                            label=f"agent:{agent_id}@bank{bank_id}",
                                            currency_code=currency)

    # ── labor ────────────────────────────────────────────────────────────────
    def _do_post_job(self, tick, actor_id, action, phase) -> dict:
        firm_id = int(action.get("firm_id", 0)) or self._owned_firm(actor_id)
        if not firm_id or not self._controls_firm(actor_id, firm_id):
            return {"ok": False, "reason": "actor does not control a firm"}
        wage = int(action.get("wage", 0))
        if wage < 0:
            return {"ok": False, "reason": "wage must be >= 0"}
        title = str(action.get("title", "worker"))[:60]
        job_id = self.e.labor.post_job(tick, firm_id, title, wage)
        return {"ok": True, "job_id": job_id}

    def _do_apply_job(self, tick, actor_id, action, phase) -> dict:
        job_id = int(action.get("job_id", 0))
        job = self.store.query_one(
            "SELECT j.status,j.firm_id,f.currency_code,f.founder_agent_id FROM jobs j "
            "JOIN firms f ON f.id=j.firm_id WHERE j.id=?", (job_id,))
        if not job or job["status"] != "open":
            return {"ok": False, "reason": "job unavailable"}
        operator_id = (self.e.business_control.operator_at(job["firm_id"]) if self.e.business_control.enabled
                       else job["founder_agent_id"])
        if int(operator_id or 0) == int(actor_id):
            return {"ok": False, "reason": "founder cannot apply to own firm"}
        if not self.e.labor._education_eligible(actor_id, job_id):
            return {"ok": False, "reason": "education requirement not met"}
        if self.local_currency_action_surfaces:
            actor_currency = self.store.scalar(
                "SELECT ac.currency_code FROM agents a JOIN accounts ac "
                "ON ac.id=a.checking_account_id WHERE a.id=?", (actor_id,))
            if (actor_currency is None
                    or str(job["currency_code"] or "USD")
                    != str(actor_currency or "USD")):
                return {"ok": False, "reason": "job must use the applicant's primary currency"}
        app_id = self.e.labor.apply_job(tick, actor_id, job_id)
        if app_id is None:
            return {"ok": False, "reason": "job unavailable"}
        return {"ok": True, "application_id": app_id}

    def _do_hire(self, tick, actor_id, action, phase) -> dict:
        if self.engine_semantics_version >= 6 and phase != "FIXTURE":
            return {"ok": False, "reason": "use wage offer and acceptance actions for new hires"}
        app_id = int(action.get("application_id", 0))
        app = self.store.query_one("SELECT * FROM applications WHERE id=?", (app_id,))
        if not app:
            return {"ok": False, "reason": "application missing"}
        job = self.store.query_one(
            "SELECT j.firm_id,f.currency_code FROM jobs j JOIN firms f ON f.id=j.firm_id "
            "WHERE j.id=?", (app["job_id"],))
        if not job or not self._controls_firm(actor_id, int(job["firm_id"])):
            return {"ok": False, "reason": "actor does not control hiring firm"}
        if not self._alive(int(app["agent_id"])):
            return {"ok": False, "reason": "candidate not alive"}
        if self.local_currency_action_surfaces:
            candidate_currency = self.store.scalar(
                "SELECT ac.currency_code FROM agents a JOIN accounts ac "
                "ON ac.id=a.checking_account_id WHERE a.id=?", (int(app["agent_id"]),))
            if (candidate_currency is None
                    or str(candidate_currency or "USD") != str(job["currency_code"] or "USD")):
                return {"ok": False, "reason": "hire must use the firm's payroll currency"}
        emp_id = self.e.labor.hire(tick, app_id)
        if emp_id is None:
            return {"ok": False, "reason": "hire failed"}
        return {"ok": True, "employment_id": emp_id}

    def _do_make_job_offer(self, tick, actor_id, action, phase) -> dict:
        if self.engine_semantics_version < 6:
            return {"ok": False, "reason": "wage bargaining requires engine semantics 6"}
        app_id = int(action.get("application_id", 0))
        wage = int(action.get("wage", -1))
        app = self._job_offer_application(app_id)
        if not app:
            return {"ok": False, "reason": "application missing or unavailable"}
        if not self._controls_firm(actor_id, int(app["firm_id"])):
            return {"ok": False, "reason": "actor does not control hiring firm"}
        if int(app["agent_id"]) == actor_id:
            return {"ok": False, "reason": "self-hiring cannot create a bilateral negotiation"}
        if not self._alive(int(app["agent_id"])):
            return {"ok": False, "reason": "candidate not alive"}
        if wage < 0:
            return {"ok": False, "reason": "wage must be >= 0"}
        # A negotiated employment cannot ever cross currencies: payroll posts
        # directly between the firm's and worker's local accounts.  This is a
        # semantics-6 invariant, independent of whether the optional legacy
        # local-currency action filtering is enabled.
        if not self._job_currency_matches(app):
            return {"ok": False, "reason": "offer must use the firm's payroll currency"}
        offer_id = self.e.labor.make_offer(tick, app_id, actor_id, wage)
        if offer_id is None:
            return {"ok": False, "reason": "application already has a pending offer"}
        return {"ok": True, "offer_id": offer_id, "application_id": app_id,
                "wage_cents": wage}

    def _do_counter_job_offer(self, tick, actor_id, action, phase) -> dict:
        if self.engine_semantics_version < 6:
            return {"ok": False, "reason": "wage bargaining requires engine semantics 6"}
        offer_id = positive_integer_id(action.get("offer_id"))
        if offer_id is None:
            return {"ok": False, "reason": "offer_id must be a positive integer"}
        wage = int(action.get("wage", -1))
        offer = self._job_offer(offer_id)
        reason = self._job_offer_counterparty_error(actor_id, offer)
        if reason:
            return {"ok": False, "reason": reason}
        if wage < 0:
            return {"ok": False, "reason": "wage must be >= 0"}
        if not self._job_currency_matches(offer):
            return {"ok": False, "reason": "offer must use the firm's payroll currency"}
        new_offer_id = self.e.labor.make_offer(
            tick, int(offer["application_id"]), actor_id, wage, parent_offer_id=offer_id)
        if new_offer_id is None:
            return {"ok": False, "reason": "offer is stale"}
        return {"ok": True, "offer_id": new_offer_id, "parent_offer_id": offer_id,
                "application_id": int(offer["application_id"]), "wage_cents": wage}

    def _do_accept_job_offer(self, tick, actor_id, action, phase) -> dict:
        if self.engine_semantics_version < 6:
            return {"ok": False, "reason": "wage bargaining requires engine semantics 6"}
        offer_id = positive_integer_id(action.get("offer_id"))
        if offer_id is None:
            return {"ok": False, "reason": "offer_id must be a positive integer"}
        offer = self._job_offer(offer_id)
        reason = self._job_offer_counterparty_error(actor_id, offer)
        if reason:
            return {"ok": False, "reason": reason}
        if not self._alive(int(offer["agent_id"])):
            return {"ok": False, "reason": "candidate not alive"}
        if not self._job_currency_matches(offer):
            return {"ok": False, "reason": "hire must use the firm's payroll currency"}
        emp_id = self.e.labor.accept_offer(tick, offer_id, actor_id)
        if emp_id is None:
            return {"ok": False, "reason": "offer acceptance failed"}
        return {"ok": True, "offer_id": offer_id, "employment_id": emp_id,
                "wage_cents": int(offer["wage_cents"])}

    def _do_reject_job_offer(self, tick, actor_id, action, phase) -> dict:
        if self.engine_semantics_version < 6:
            return {"ok": False, "reason": "wage bargaining requires engine semantics 6"}
        offer_id = positive_integer_id(action.get("offer_id"))
        if offer_id is None:
            return {"ok": False, "reason": "offer_id must be a positive integer"}
        offer = self._job_offer(offer_id)
        reason = self._job_offer_counterparty_error(actor_id, offer)
        if reason:
            return {"ok": False, "reason": reason}
        if not self.e.labor.reject_offer(tick, offer_id, actor_id):
            return {"ok": False, "reason": "offer rejection failed"}
        return {"ok": True, "offer_id": offer_id}

    def _do_fire(self, tick, actor_id, action, phase) -> dict:
        emp_id = int(action.get("employment_id", 0))
        emp = self.store.query_one("SELECT firm_id FROM employments WHERE id=?", (emp_id,))
        if not emp or not self._controls_firm(actor_id, int(emp["firm_id"])):
            return {"ok": False, "reason": "actor does not control firm"}
        return {"ok": self.e.labor.fire(tick, emp_id), "reason": "not active"}

    # -- IPO book building -------------------------------------------------
    def _do_open_ipo(self, tick, actor_id, action, phase) -> dict:
        if self.engine_semantics_version < 6:
            return {"ok": False, "reason": "agent-driven IPOs require engine semantics 6"}
        firm_id = int(action.get("firm_id", 0)) or self._owned_firm(actor_id)
        if not firm_id or not self._controls_firm(actor_id, firm_id):
            return {"ok": False, "reason": "actor does not control issuer"}
        return self.e.firms.open_ipo(
            tick, actor_id, firm_id, int(action.get("shares_offered", 0)),
            int(action.get("reserve_price", 0)),
            int(action.get("minimum_subscription_bps", 5000)))

    def _do_place_ipo_bid(self, tick, actor_id, action, phase) -> dict:
        if self.engine_semantics_version < 6:
            return {"ok": False, "reason": "agent-driven IPOs require engine semantics 6"}
        offering_id = int(action.get("offering_id", 0))
        offering = self.store.query_one(
            "SELECT firm_id FROM ipo_offerings WHERE id=? AND status='building'",
            (offering_id,))
        if offering and self._controls_firm(actor_id, int(offering["firm_id"])):
            return {"ok": False, "reason": "issuer controllers cannot bid in their own offering"}
        return self.e.firms.place_ipo_bid(
            tick, actor_id, offering_id,
            int(action.get("qty", 0)), int(action.get("max_price", 0)))

    def _do_close_ipo(self, tick, actor_id, action, phase) -> dict:
        if self.engine_semantics_version < 6:
            return {"ok": False, "reason": "agent-driven IPOs require engine semantics 6"}
        offering_id = int(action.get("offering_id", 0))
        offering = self.store.query_one(
            "SELECT firm_id,issuer_agent_id FROM ipo_offerings WHERE id=?", (offering_id,))
        if not offering or not self._controls_firm(actor_id, int(offering["firm_id"])):
            return {"ok": False, "reason": "actor does not control issuer"}
        return self.e.firms.close_ipo(tick, actor_id, offering_id)

    def founding_prerequisite_error(self, tick, actor_id, action) -> str | None:
        """Read-only preconditions shared by incorporation and action availability."""
        entrepreneurship = self.e.config.get("entrepreneurship", {})
        activation_tick = max(0, int(
            entrepreneurship.get("activation_tick", 0)))
        entrepreneurship_active = (
            bool(entrepreneurship.get("enabled", False))
            and tick >= activation_tick
        )
        if entrepreneurship_active and "business_idea" in action:
            daily_limit = max(1, int(
                entrepreneurship.get("maximum_formations_per_tick", 2)))
            formed_today = int(self.store.scalar(
                "SELECT COUNT(*) FROM events WHERE tick=? "
                "AND kind='company_founded' "
                "AND json_type(payload_json,'$.business_idea')='object'",
                (tick,), default=0))
            if formed_today >= daily_limit:
                return "daily entrepreneurship capacity reached"
        lawyer_id = int(action.get("lawyer_agent_id", 0))
        lawyer = self._agent(lawyer_id) if lawyer_id else None
        if not lawyer or not lawyer["alive"] or (lawyer["occupation"] or "").lower() != "lawyer":
            return "a living lawyer is required to incorporate"
        name = str(action.get("name", "")).strip()[:60]
        if not name:
            return "company needs a name"
        civic_permit_required = (
            self.engine_semantics_version >= 12
            and self.e.city.enabled
            and self.e.city.permits_required
        )
        if entrepreneurship_active:
            existing = self.store.query_one(
                f"SELECT id FROM {self.e.business_control.table} WHERE {self.e.business_control.column}=? AND status<>'bankrupt' LIMIT 1",
                (actor_id,))
            if existing:
                return "founder already controls an active company"
            if not civic_permit_required:
                expected = getattr(
                    self.e, "_entrepreneurship_authorizations", {}).get((tick, actor_id))
                bounded = []
                if (self.e.config.get("llm", {}).get("decision_policy") or {}).get("version") == "bounded-economic-choice-v4":
                    bounded = getattr(self.e, "_startup_action_authorizations", {}).get((tick, actor_id), [])
                if expected is None and not bounded:
                    return "found_company is available only from a supplied entrepreneurship opportunity"
                exact_match = (
                    (expected is not None and _authorization_payload(action) == _authorization_payload(expected))
                    or any(_authorization_payload(action) == _authorization_payload(option) for option in bounded)
                )
                if not exact_match:
                    return "found_company must copy the supplied entrepreneurship action exactly"
        capital = int(action.get("opening_capital", 0))
        if capital < 0:
            return "opening capital must be nonnegative"
        if capital:
            founder_acct = self.e.ledger.agent_checking_id(actor_id)
            if founder_acct is None or self.e.ledger.balance(founder_acct) < capital:
                return "insufficient opening capital"
        return None

    def _do_found_company(self, tick, actor_id, action, phase) -> dict:
        error = self.founding_prerequisite_error(tick, actor_id, action)
        if error is not None:
            return {"ok": False, "reason": error}
        name = str(action.get("name", "")).strip()[:60]
        sector = str(action.get("sector", "services"))[:40]
        capital = int(action.get("opening_capital", 0))
        civic_permit_required = (
            self.engine_semantics_version >= 12
            and self.e.city.enabled
            and self.e.city.permits_required
        )
        product = action.get("product") if isinstance(action.get("product"), dict) else None
        business_idea = None
        if "business_idea" in action:
            try:
                business_idea = normalize_business_idea(action.get("business_idea"))
            except ValueError as exc:
                return {"ok": False, "reason": str(exc)}
            product = {**DEFAULT_PRODUCT, **(product or {})}
            product["business_idea"] = business_idea
            if not action.get("product") or "product" not in action["product"]:
                product["product"] = business_idea["offering"][:80]
        authorization_id = None
        if civic_permit_required:
            authorization_id, authorization_error = self.e.city.reserve_authorization(
                tick, actor_id, action)
            if authorization_error is not None:
                return {"ok": False, "reason": authorization_error}
        firm_id = self.e.firms.found_firm(tick, actor_id, name, sector, product=product,
                                          opening_capital_cents=capital,
                                          business_idea=business_idea)
        if authorization_id is not None:
            self.e.city.complete_authorization_consumption(
                tick, authorization_id, firm_id)
        return {
            "ok": True,
            "firm_id": firm_id,
            **(
                {"authorization_id": authorization_id}
                if authorization_id is not None else {}
            ),
        }

    # ── equity ───────────────────────────────────────────────────────────────
    def _do_place_order(self, tick, actor_id, action, phase) -> dict:
        if phase != "EXECUTION":
            return {"ok": False, "reason": "market orders may only be placed during EXECUTION"}
        firm_id = int(action.get("firm_id", 0))
        side = str(action.get("side", "")).lower()
        qty = int(action.get("qty", 0))
        if side not in ("buy", "sell") or qty <= 0:
            return {"ok": False, "reason": "bad order side/qty"}
        firm = self.store.query_one(
            "SELECT status,currency_code FROM firms WHERE id=?", (firm_id,))
        if not firm or firm["status"] != "listed":
            return {"ok": False, "reason": "firm not listed"}
        if self.e.estate_securities.enabled and action.get("estate_id") is not None:
            limit = action.get("limit_price")
            return self.e.estate_securities.place_order(tick, actor_id, int(action["estate_id"]), firm_id, side, qty,
                int(limit) if limit not in (None, 0) else None, "market" if limit in (None, 0) else "limit")
        acct = None
        if self.local_currency_action_surfaces:
            acct = self.e.ledger.agent_checking_id(actor_id)
            actor_currency = self.store.scalar(
                "SELECT currency_code FROM accounts WHERE id=?", (acct,), default=None)
            if (acct is None or actor_currency is None
                    or str(actor_currency or "USD") != str(firm["currency_code"] or "USD")):
                return {"ok": False, "reason": "stock orders require the firm's settlement currency"}
        limit = action.get("limit_price")
        order_type = "market" if limit in (None, 0) else "limit"
        limit_cents = int(limit) if limit not in (None, 0) else None
        cap = int(getattr(self.e.exchange, "max_open_orders_per_agent_per_firm", 0) or 0)
        if cap > 0 and self.engine_semantics_version >= 30:
            open_count = int(self.store.scalar(
                "SELECT COUNT(*) FROM orders WHERE agent_id=? AND firm_id=? AND status IN ('open','partial')",
                (actor_id, firm_id), default=0))
            if open_count >= cap:
                return {"ok": False, "reason": f"open order limit reached ({open_count}/{cap})"}
        if side == "sell":
            held = self.e.exchange.shares_held(firm_id, "agent", actor_id)
            if held < qty:
                return {"ok": False, "reason": f"insufficient shares ({held} < {qty})"}
        elif order_type == "limit":
            if acct is None:
                acct = self.e.ledger.agent_checking_id(actor_id)
            if acct is None or self.e.ledger.balance(acct) < qty * limit_cents:
                return {"ok": False, "reason": "insufficient funds for buy order"}
        oid = self.e.exchange.place_order(tick, actor_id, firm_id, side, qty, limit_cents, order_type)
        self.store.log_event(tick, "order_placed", {
            "order_id": oid, "agent_id": actor_id, "firm_id": firm_id, "side": side,
            "qty": qty, "limit_price_cents": limit_cents}, phase=phase)
        return {"ok": True, "order_id": oid}

    def _do_cancel_orders(self, tick, actor_id, action, phase) -> dict:
        self.store.execute(
            "UPDATE orders SET status='cancelled' WHERE agent_id=? AND status IN ('open','partial')",
            (actor_id,))
        return {"ok": True}

    def _do_withdraw_savings(self, tick, actor_id, action, phase) -> dict:
        """Move a retiree's own savings into their own checking account."""
        if self.engine_semantics_version < 7:
            return {"ok": False, "reason": "withdraw_savings requires engine semantics 7"}
        amount = int(action.get("amount", 0))
        if amount <= 0:
            return {"ok": False, "reason": "amount must be positive"}
        agent = self._agent(actor_id)
        if not agent or not bool(agent["retired"]):
            return {"ok": False, "reason": "only retirees may withdraw savings"}
        savings_id = int(agent["savings_account_id"] or 0)
        checking_id = int(agent["checking_account_id"] or 0)
        if not savings_id or not checking_id or savings_id == checking_id:
            return {"ok": False, "reason": "retiree savings and checking accounts are required"}
        accounts = self.store.query(
            "SELECT id,owner_type,owner_id,kind,currency_code FROM accounts "
            "WHERE id IN (?,?) ORDER BY id", (savings_id, checking_id))
        by_id = {int(row["id"]): row for row in accounts}
        savings = by_id.get(savings_id)
        checking = by_id.get(checking_id)
        if (not savings or not checking
                or savings["owner_type"] != "agent" or checking["owner_type"] != "agent"
                or int(savings["owner_id"] or 0) != actor_id
                or int(checking["owner_id"] or 0) != actor_id
                or savings["kind"] != "savings" or checking["kind"] != "checking"):
            return {"ok": False, "reason": "accounts are not the actor's declared savings and checking"}
        if str(savings["currency_code"] or "USD") != str(checking["currency_code"] or "USD"):
            return {"ok": False, "reason": "savings and checking must use the same currency"}
        if self.e.ledger.balance(savings_id) < amount:
            return {"ok": False, "reason": "insufficient savings"}
        txn_id = self.e.ledger.transfer(
            tick, savings_id, checking_id, amount,
            kind="retirement_savings_withdrawal", memo="retirement liquidity drawdown")
        self.store.log_event(
            tick, "retirement_savings_withdrawal",
            {"agent_id": actor_id, "amount_cents": amount, "transaction_id": txn_id},
            phase=phase, subject_type="agent", subject_id=actor_id, importance=1.0)
        return {"ok": True, "amount_cents": amount, "transaction_id": txn_id}

    # ── credit: application + underwriting ───────────────────────────────────
    def _do_apply_loan(self, tick, actor_id, action, phase) -> dict:
        policy = self.e.bank.funding_policy
        pledge = action.get("cash_collateral_cents", 0)
        if policy is not None and (type(pledge) is not int or pledge < 0
                or type(action.get("amount")) is not int or type(action.get("bank_id")) is not int):
            return {"ok": False, "reason": "bank, amount and cash collateral must be integer values"}
        bank_id = int(action.get("bank_id", 0))
        amount = int(action.get("amount", 0))
        if amount <= 0:
            return {"ok": False, "reason": "amount must be positive"}
        if policy is not None and (amount > 1_000_000_000_000 or pledge > amount):
            return {"ok": False, "reason": "amount or collateral exceeds lending limits"}
        bank = self.store.query_one(
            "SELECT status,currency_code FROM banks WHERE id=?", (bank_id,))
        if not bank or bank["status"] != "open":
            return {"ok": False, "reason": "bank unavailable"}
        borrower_type = "firm" if action.get("as_firm") else "agent"
        borrower_id = int(action.get("firm_id", actor_id)) if action.get("as_firm") else actor_id
        if borrower_type == "firm" and not self._controls_firm(actor_id, borrower_id):
            return {"ok": False, "reason": "actor does not control borrowing firm"}
        if (self.local_currency_action_surfaces and borrower_type == "agent"
                and self.store.query_one(
                "SELECT 1 FROM migrations WHERE agent_id=? AND status='pending'", (borrower_id,))):
            return {"ok": False, "reason": "resolve the pending migration before applying for credit"}
        if self.local_currency_action_surfaces:
            if borrower_type == "firm":
                borrower_currency = self.store.scalar(
                    "SELECT currency_code FROM firms WHERE id=?", (borrower_id,), default=None)
            else:
                borrower_currency = self.store.scalar(
                    "SELECT ac.currency_code FROM agents a JOIN accounts ac "
                    "ON ac.id=a.checking_account_id WHERE a.id=?", (borrower_id,), default=None)
            if (borrower_currency is None
                    or str(borrower_currency or "USD") != str(bank["currency_code"] or "USD")):
                return {"ok": False, "reason": "loan bank must use the borrower's primary currency"}
        # One application per bank per week per borrower (validator rule §5),
        # regardless of whether the earlier application is still pending.
        recent = self.store.query_one(
            "SELECT id FROM loan_applications WHERE bank_id=? AND borrower_type=? "
            "AND borrower_id=? AND tick > ?", (bank_id, borrower_type, borrower_id, tick - 7))
        if recent:
            return {"ok": False, "reason": "duplicate application within a week"}
        app_id = self.store.insert(
            "loan_applications", tick=tick, bank_id=bank_id, borrower_type=borrower_type,
            borrower_id=borrower_id, amount_cents=amount,
            purpose=str(action.get("purpose", ""))[:120], status="pending",
            **({"collateral_json": json.dumps({"cash": pledge})} if policy is not None else {}))
        self.store.log_event(tick, "loan_application", {
            "application_id": app_id, "bank_id": bank_id, "borrower_id": borrower_id,
            "amount_cents": amount, "purpose": action.get("purpose", "")}, phase=phase,
            subject_type="agent", subject_id=actor_id, importance=1.5)
        return {"ok": True, "application_id": app_id}

    def _do_approve_loan(self, tick, actor_id, action, phase) -> dict:
        if not self._is_credit_officer(actor_id):
            return {"ok": False, "reason": "only a credit officer can approve loans"}
        app_id = int(action.get("application_id", 0))
        app = self.store.query_one("SELECT * FROM loan_applications WHERE id=?", (app_id,))
        if not app or app["status"] != "pending":
            return {"ok": False, "reason": "application not pending"}
        if (self.local_currency_action_surfaces and app["borrower_type"] == "agent"
                and self.store.query_one(
                "SELECT 1 FROM migrations WHERE agent_id=? AND status='pending'",
                (int(app["borrower_id"]),))):
            return {"ok": False, "reason": "resolve the pending migration before loan approval"}
        if self.e.bank.funding_policy is not None:
            if self._agent(actor_id)["employer_id"] != app["bank_id"]:
                return {"ok": False, "reason": "only the requested bank's officer may decide"}
            if any(key in action and type(action[key]) is not int for key in ("rate_bps", "term_ticks")):
                return {"ok": False, "reason": "rate and term must be integers"}
        bank = self.store.query_one("SELECT * FROM banks WHERE id=?", (app["bank_id"],))
        policy = _json(bank["risk_policy_json"], {})
        rate = int(action.get("rate_bps", policy.get("default_rate_bps", 900)))
        rate = max(policy.get("min_rate_bps", 300), min(policy.get("max_rate_bps", 3000), rate))
        term = int(action.get("term_ticks", 360))
        loan_id = self.e.bank.disburse_loan(
            tick, int(app["bank_id"]), app["borrower_type"], int(app["borrower_id"]),
            LoanTerms(int(app["amount_cents"]), rate, term), purpose=app["purpose"] or "",
            collateral=_json(app["collateral_json"], {}), application_id=app_id)
        if loan_id is None:
            self.store.update("loan_applications", app_id, status="denied", decided_tick=tick)
            return {"ok": False, "reason": ("disbursement rejected by underwriting"
                            if self.e.bank.funding_policy is not None else "disbursement failed (liquidity)")}
        actual_rate = int(
            self.store.scalar("SELECT rate_bps FROM loans WHERE id=?", (loan_id,), default=rate)
            or rate
        )
        self.store.update("loan_applications", app_id, status="approved", decided_tick=tick,
                          rate_bps=actual_rate, term_ticks=term, loan_id=loan_id)
        return {"ok": True, "loan_id": loan_id, "rate_bps": actual_rate}

    def _do_deny_loan(self, tick, actor_id, action, phase) -> dict:
        if not self._is_credit_officer(actor_id):
            return {"ok": False, "reason": "only a credit officer can deny loans"}
        app_id = int(action.get("application_id", 0))
        app = self.store.query_one("SELECT status,bank_id FROM loan_applications WHERE id=?", (app_id,))
        if not app or app["status"] != "pending":
            return {"ok": False, "reason": "application not pending"}
        if self.e.bank.funding_policy is not None and self._agent(actor_id)["employer_id"] != app["bank_id"]:
            return {"ok": False, "reason": "only the requested bank's officer may decide"}
        self.store.update("loan_applications", app_id, status="denied", decided_tick=tick)
        self.store.log_event(tick, "loan_denied", {
            "application_id": app_id, "reason": str(action.get("reason", ""))[:120]}, phase=phase)
        return {"ok": True}

    # ── VC track: pitch → evaluation → term sheet → equity (P1 R13) ─────────
    def pitch_prerequisite_error(self, tick, actor_id, action) -> dict | None:
        """Read-only exact authority, company control and VC state checks."""
        authorization_error = self._startup_authorization_error(
            tick, actor_id, action)
        if authorization_error is not None:
            return authorization_error
        firm_id = int(action.get("firm_id", 0)) or self._owned_firm(actor_id)
        if not firm_id or not self._controls_firm(actor_id, firm_id):
            return {"ok": False, "reason": "actor does not control a firm to pitch"}
        ask = int(action.get("ask", action.get("amount", 0)))
        if not self.e.vc.can_pitch(firm_id, ask):
            return {"ok": False, "reason": "pitch rejected (firm not private, bad ask, or one already pending)"}
        return None

    def _do_pitch_vc(self, tick, actor_id, action, phase) -> dict:
        error = self.pitch_prerequisite_error(tick, actor_id, action)
        if error is not None:
            return error
        firm_id = int(action.get("firm_id", 0)) or self._owned_firm(actor_id)
        ask = int(action.get("ask", action.get("amount", 0)))
        pid = self.e.vc.pitch(tick, actor_id, firm_id, ask,
                              summary=str(action.get("summary", ""))[:300])
        if pid is None:
            return {"ok": False, "reason": "pitch rejected (firm not private, bad ask, or one already pending)"}
        return {"ok": True, "pitch_id": pid}

    def _do_fund_pitch(self, tick, actor_id, action, phase) -> dict:
        if not self._is_vc_partner(actor_id):
            return {"ok": False, "reason": "only a VC partner can issue a term sheet"}
        pitch_id = int(action.get("pitch_id", 0))
        amount = int(action.get("amount", 0))
        equity_bps = int(action.get("equity_bps", 2000))
        return self.e.vc.fund(tick, pitch_id, actor_id, amount, equity_bps)

    def _do_decline_pitch(self, tick, actor_id, action, phase) -> dict:
        if not self._is_vc_partner(actor_id):
            return {"ok": False, "reason": "only a VC partner can decline a pitch"}
        return self.e.vc.decline(tick, int(action.get("pitch_id", 0)), actor_id,
                                 reason=str(action.get("reason", ""))[:120])

    # ── health insurance (P1 R17) ────────────────────────────────────────────
    def _do_buy_insurance(self, tick, actor_id, action, phase) -> dict:
        existing = self.store.query_one(
            "SELECT 1 FROM insurance_policies WHERE agent_id=? AND status='active'", (actor_id,))
        if existing:
            return {"ok": False, "reason": "already insured"}
        acct = self.e.ledger.agent_checking_id(actor_id)
        currency = self.store.scalar(
            "SELECT currency_code FROM accounts WHERE id=?", (acct,), default=None) if acct else None
        insurer = self.store.query_one(
            "SELECT id, account_id FROM firms WHERE sector='insurance' AND status<>'bankrupt' "
            "AND currency_code=? ORDER BY id LIMIT 1", (str(currency or "USD"),))
        if not insurer:
            return {"ok": False, "reason": "no insurer operating"}
        h = self.e.lifecycle.h
        premium = int(action.get("premium", h["premium_cents"]))
        coverage = int(h["coverage_bps"])
        interval = int(h["premium_interval_ticks"])
        if acct is None or self.e.ledger.balance(acct) < premium:
            return {"ok": False, "reason": "cannot afford first premium"}
        # First premium settles on purchase; renewals run in the nightly sweep.
        self.e.ledger.transfer(tick, acct, int(insurer["account_id"]), premium,
                               kind="insurance_premium", memo=f"new policy agent {actor_id}")
        pol_id = self.store.insert(
            "insurance_policies", agent_id=actor_id, insurer_firm_id=int(insurer["id"]),
            premium_cents=premium, coverage_bps=coverage, start_tick=tick,
            next_premium_tick=tick + interval, premium_interval_ticks=interval,
            status="active")
        self.store.log_event(tick, "policy_bought", {
            "agent_id": actor_id, "policy_id": pol_id, "premium_cents": premium,
            "coverage_bps": coverage}, phase=phase, subject_type="agent",
            subject_id=actor_id, importance=1.0)
        return {"ok": True, "policy_id": pol_id}

    def _do_cancel_insurance(self, tick, actor_id, action, phase) -> dict:
        pol = self.store.query_one(
            "SELECT id FROM insurance_policies WHERE agent_id=? AND status='active'", (actor_id,))
        if not pol:
            return {"ok": False, "reason": "no active policy"}
        self.store.update("insurance_policies", int(pol["id"]), status="cancelled", end_tick=tick)
        return {"ok": True}
