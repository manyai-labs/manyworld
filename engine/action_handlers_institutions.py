"""Legal, startup/M&A, information, political, regional/FX, and central bank handlers."""
from __future__ import annotations

import json

from .semantics import FIRM_FINANCE_SEMANTICS_VERSION


class _InstitutionalActionHandlersMixin:
    """Mixin implementing legal, startup, narrative, legislative, regional, and CB actions."""

    def _do_propose_contract(self, tick, actor_id, action, phase) -> dict:
        return self.e.legal.propose_contract(tick, actor_id, action)

    def _do_counter_contract(self, tick, actor_id, action, phase) -> dict:
        return self.e.legal.counter_contract(
            tick, actor_id, int(action.get("contract_id", 0)),
            dict(action.get("changes", {})))

    def _do_accept_contract(self, tick, actor_id, action, phase) -> dict:
        return self.e.legal.accept_contract(
            tick, actor_id, int(action.get("contract_id", 0)),
            str(action.get("party_type", "agent")), int(action.get("party_id", actor_id)))

    def _do_reject_contract(self, tick, actor_id, action, phase) -> dict:
        return self.e.legal.reject_contract(tick, actor_id, int(action.get("contract_id", 0)))

    def _do_perform_obligation(self, tick, actor_id, action, phase) -> dict:
        return self.e.legal.perform_obligation(tick, actor_id, int(action.get("obligation_id", 0)))

    def _do_issue_legal_notice(self, tick, actor_id, action, phase) -> dict:
        return self.e.legal.issue_notice(tick, actor_id, action)

    def _do_file_claim(self, tick, actor_id, action, phase) -> dict:
        return self.e.legal.file_claim(tick, actor_id, action)

    def _do_submit_filing(self, tick, actor_id, action, phase) -> dict:
        return self.e.legal.submit_filing(tick, actor_id, action)

    def _do_propose_settlement(self, tick, actor_id, action, phase) -> dict:
        return self.e.legal.propose_settlement(
            tick, actor_id, int(action.get("matter_id", 0)), dict(action.get("terms", {})))

    def _do_accept_settlement(self, tick, actor_id, action, phase) -> dict:
        return self.e.legal.accept_settlement(tick, actor_id, int(action.get("matter_id", 0)))

    def _do_request_legal_counsel(self, tick, actor_id, action, phase):
        return self.e.legal_representation.request(tick, actor_id, action)

    def _do_respond_legal_counsel(self, tick, actor_id, action, phase):
        return self.e.legal_representation.respond(tick, actor_id, action)

    def _do_end_legal_counsel(self, tick, actor_id, action, phase):
        return self.e.legal_representation.end(tick, actor_id, action)

    def _do_issue_legal_decision(self, tick, actor_id, action, phase) -> dict:
        return self.e.legal.issue_decision(tick, actor_id, action)

    def _do_propose_term_sheet(self, tick, actor_id, action, phase) -> dict:
        authorization_error = self._startup_authorization_error(
            tick, actor_id, action)
        if authorization_error is not None:
            return authorization_error
        return self.e.startups.propose_term_sheet(tick, actor_id, action)

    def _do_accept_term_sheet(self, tick, actor_id, action, phase) -> dict:
        authorization_error = self._startup_authorization_error(
            tick, actor_id, action)
        if authorization_error is not None:
            return authorization_error
        return self.e.startups.accept_term_sheet(tick, actor_id, int(action.get("term_sheet_id", 0)))

    def _do_run_due_diligence(self, tick, actor_id, action, phase) -> dict:
        authorization_error = self._startup_authorization_error(
            tick, actor_id, action)
        if authorization_error is not None:
            return authorization_error
        return self.e.startups.run_due_diligence(tick, actor_id, int(action.get("term_sheet_id", 0)))

    def _do_close_funding_round(self, tick, actor_id, action, phase) -> dict:
        authorization_error = self._startup_authorization_error(
            tick, actor_id, action)
        if authorization_error is not None:
            return authorization_error
        return self.e.startups.close_funding_round(tick, actor_id, int(action.get("term_sheet_id", 0)))

    def _do_register_ip(self, tick, actor_id, action, phase) -> dict:
        authorization_error = self._startup_authorization_error(
            tick, actor_id, action)
        if authorization_error is not None:
            return authorization_error
        entrepreneurship = self.e.config.get("entrepreneurship", {})
        activation_tick = max(0, int(
            entrepreneurship.get("activation_tick", 0)))
        firm_id = int(action.get("firm_id", 0))
        firm = self.store.query_one(
            "SELECT founded_tick,product_json FROM firms WHERE id=?", (firm_id,))
        product = {}
        if firm is not None:
            try:
                product = json.loads(firm["product_json"] or "{}")
            except (TypeError, ValueError):
                product = {}
        native_startup = (
            bool(entrepreneurship.get("enabled", False))
            and tick >= activation_tick
            and firm is not None
            and int(firm["founded_tick"] or 0) >= activation_tick
            and isinstance(product.get("business_idea"), dict)
        )
        if native_startup and not self.store.query_one(
            "SELECT 1 FROM funding_rounds WHERE firm_id=? "
            "AND status='closed' LIMIT 1",
            (firm_id,),
        ):
            return {
                "ok": False,
                "reason": "native startup IP requires a closed funding round",
            }
        return self.e.startups.register_ip(tick, actor_id, action)

    def _do_license_ip(self, tick, actor_id, action, phase) -> dict:
        return self.e.startups.license_ip(tick, actor_id, action)

    def _do_publish_disclosure(self, tick, actor_id, action, phase) -> dict:
        if self.engine_semantics_version >= FIRM_FINANCE_SEMANTICS_VERSION and phase != "EXECUTION":
            return {"ok": False, "reason": "public disclosure requires the EXECUTION phase"}
        return self.e.startups.publish_disclosure(
            tick, actor_id, int(action.get("firm_id", 0)),
            str(action.get("disclosure_type", "earnings")), int(action.get("lookback_ticks", 30)))

    def _do_propose_merger(self, tick, actor_id, action, phase) -> dict:
        authorization_error = self._startup_authorization_error(
            tick, actor_id, action)
        if authorization_error is not None:
            return authorization_error
        return self.e.startups.propose_merger(tick, actor_id, action)

    def _do_approve_merger(self, tick, actor_id, action, phase) -> dict:
        authorization_error = self._startup_authorization_error(
            tick, actor_id, action)
        if authorization_error is not None:
            return authorization_error
        return self.e.startups.approve_merger(tick, actor_id, int(action.get("merger_id", 0)))

    def _do_review_merger(self, tick, actor_id, action, phase) -> dict:
        return self.e.startups.review_merger(
            tick, actor_id, int(action.get("merger_id", 0)), dict(action.get("remedy", {})))

    def _do_close_merger(self, tick, actor_id, action, phase) -> dict:
        authorization_error = self._startup_authorization_error(
            tick, actor_id, action)
        if authorization_error is not None:
            return authorization_error
        return self.e.startups.close_merger(tick, actor_id, int(action.get("merger_id", 0)))

    def _do_create_claim(self, tick, actor_id, action, phase) -> dict:
        return self.e.information.create_claim(tick, actor_id, action)

    def _do_publish_information(self, tick, actor_id, action, phase) -> dict:
        return self.e.information.publish_item(tick, actor_id, action)

    def _do_repost_information(self, tick, actor_id, action, phase) -> dict:
        return self.e.information.repost(
            tick, actor_id, int(action.get("parent_item_id", 0)), str(action.get("commentary", "")))

    def _do_correct_claim(self, tick, actor_id, action, phase) -> dict:
        return self.e.information.correct_claim(
            tick, actor_id, int(action.get("original_claim_id", 0)), dict(action.get("correction", {})))

    def _do_sponsor_bill(self, tick, actor_id, action, phase) -> dict:
        return self.e.politics.sponsor_bill(tick, actor_id, action)

    def _do_amend_bill(self, tick, actor_id, action, phase) -> dict:
        return self.e.politics.amend_bill(
            tick, actor_id, int(action.get("bill_id", 0)), dict(action.get("amendment", {})))

    def _do_committee_vote(self, tick, actor_id, action, phase) -> dict:
        return self.e.politics.committee_vote(
            tick, actor_id, int(action.get("bill_id", 0)), str(action.get("vote", "abstain")))

    def _do_cast_legislative_vote(self, tick, actor_id, action, phase) -> dict:
        return self.e.politics.cast_vote(
            tick, actor_id, int(action.get("bill_id", 0)), str(action.get("vote", "abstain")))

    def _do_executive_bill_action(self, tick, actor_id, action, phase) -> dict:
        raw_delay = action.get("effective_delay_ticks")
        if raw_delay is None:
            delay = None
        elif isinstance(raw_delay, bool) or not isinstance(raw_delay, int):
            return {"ok": False, "reason": "effective_delay_ticks must be an integer"}
        else:
            delay = int(raw_delay)
        return self.e.politics.executive_action(
            tick, actor_id, int(action.get("bill_id", 0)), str(action.get("action", "")),
            effective_delay_ticks=delay)

    def _do_override_veto(self, tick, actor_id, action, phase) -> dict:
        return self.e.politics.override_veto(
            tick, actor_id, int(action.get("bill_id", 0)), str(action.get("vote", "yes")))

    def _do_lobby(self, tick, actor_id, action, phase) -> dict:
        return self.e.politics.lobby(tick, actor_id, action)

    def _do_place_fx_order(self, tick, actor_id, action, phase) -> dict:
        return self.e.regions.place_fx_order(tick, actor_id, action)

    def _do_cancel_fx_orders(self, tick, actor_id, action, phase) -> dict:
        return self.e.regions.cancel_fx_orders(tick, actor_id, action.get("pair"))

    def _do_create_trade_shipment(self, tick, actor_id, action, phase) -> dict:
        return self.e.regions.create_shipment(tick, actor_id, action)

    def _do_request_migration(self, tick, actor_id, action, phase) -> dict:
        return self.e.regions.request_migration(
            tick, actor_id, int(action.get("destination_region_id", 0)),
            str(action.get("reason", "")))

    def _do_decide_liquidity_support(self, tick, actor_id, action, phase) -> dict:
        if self.engine_semantics_version < 6:
            return {"ok": False, "reason": "agent-authored liquidity support is unavailable"}
        request_event_id = int(action.get("request_event_id", 0))
        evidence = action.get("evidence_event_ids", [])
        try:
            evidence_ids = [int(item) for item in evidence]
        except (TypeError, ValueError):
            return {"ok": False, "reason": "liquidity decision evidence is malformed"}
        if evidence_ids != [request_event_id] or request_event_id <= 0:
            return {
                "ok": False,
                "reason": "liquidity decision must cite exactly its request event",
            }
        request = self.e.bank.pending_liquidity_request(request_event_id)
        central_bank_reserve_acct = None
        if request is not None:
            currency_code = self.store.scalar(
                "SELECT currency_code FROM banks WHERE id=?",
                (int(request["bank_id"]),), default=None)
            if currency_code is not None:
                central_bank_reserve_acct = self.e.central_bank_reserve_acct(
                    str(currency_code))
        return self.e.bank.decide_liquidity_support(
            tick, actor_id, request_event_id, str(action.get("decision", "")),
            action.get("model_call_id"), central_bank_reserve_acct, phase=phase)

    def _do_set_policy_rate(self, tick, actor_id, action, phase) -> dict:
        a = self._agent(actor_id)
        if not a or a["role"] != "central_banker":
            return {"ok": False, "reason": "only the central banker sets policy"}
        guard = self.e.config.get("central_bank", {})
        cur = self.e.policy_rate_bps()
        target = int(action.get("rate_bps", cur))
        max_step = int(guard.get("max_step_bps", 50))
        lo = int(guard.get("min_rate_bps", 0))
        hi = int(guard.get("max_rate_bps", 2000))
        clamped = max(cur - max_step, min(cur + max_step, target))
        clamped = max(lo, min(hi, clamped))
        self.store.record_metric(tick, "policy_rate", clamped)
        self.store.log_event(tick, "policy_rate_set", {
            "old_bps": cur, "requested_bps": target, "new_bps": clamped}, phase=phase,
            subject_type="central_bank", subject_id=actor_id, importance=3.0)
        return {"ok": True, "rate_bps": clamped}
