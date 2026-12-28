"""Canonical core action type sets shared across engine.actions and Domain Packs.

Extracted as a leaf module so ``engine.packs.registry`` can verify pack actions
never collide with built-in action types without importing ``engine.actions``.
"""
from __future__ import annotations

import json
from typing import Any

ESTATE_BID_TYPES: set[str] = {
    "place_estate_property_bid",
    "accept_estate_property_bid",
    "withdraw_estate_property_bid",
    "place_estate_unlisted_bid",
    "accept_estate_unlisted_bid",
    "withdraw_estate_unlisted_bid",
}

EDUCATION_ACTION_TYPES: set[str] = {
    "set_education_time_plan",
    "enroll_education",
    "withdraw_education",
    "close_education_school",
    "post_qualified_job",
}

PRODUCTION_ACTION_TYPES: set[str] = {
    "purchase_production_input",
    "install_production_capital",
}

HOUSING_ACTION_TYPES: set[str] = {
    "specify_construction_materials",
    "rent_construction_home",
}

LIVING_CIV_ACTION_TYPES: set[str] = {
    "found_university",
    "fund_scholarship",
    "charter_city",
    "build_corridor",
    "set_life_plan",
    "conduct_trial",
    "publish_article",
    "run_for_office",
    "make_campaign_promise",
}

DISTRESS_CREDIT_ACTION_TYPES: set[str] = {
    "bid_bankrupt_asset",
    "file_personal_bankruptcy",
}

COMMUNICATION_TYPES: set[str] = {
    "send_message",
    "reply_message",
    "forward_message",
}

_ACTION_PROVENANCE_FIELDS: set[str] = {
    "evidence_event_ids",
    "model_call_id",
    "rationale_summary",
}

VALID_TYPES: set[str] = {
    "construct_building", "cancel_urban_construction", "demolish_building",
    "buy_goods", "place_order", "cancel_orders", "apply_loan", "approve_loan", "deny_loan",
    "post_job", "apply_job", "set_price", "hire", "fire", "found_company", "transfer",
    "make_job_offer", "counter_job_offer", "accept_job_offer", "reject_job_offer",
    "open_ipo", "place_ipo_bid", "close_ipo",
    "move_deposits", "set_policy_rate", "decide_liquidity_support", "say_public", "do_nothing",
    "pitch_vc", "fund_pitch", "decline_pitch",          # VC track (P1 R13)
    "buy_insurance", "cancel_insurance",                # health economy (P1 R17)
    # v2 legal-institutional kernel
    "propose_contract", "counter_contract", "accept_contract", "reject_contract",
    "perform_obligation", "issue_legal_notice", "file_claim", "submit_filing",
    "propose_settlement", "accept_settlement", "issue_legal_decision",
    "request_legal_counsel", "respond_legal_counsel", "end_legal_counsel",
    # v2 startup, financing, IP, disclosure, and M&A lifecycle
    "propose_term_sheet", "accept_term_sheet", "run_due_diligence", "close_funding_round",
    "register_ip", "license_ip", "publish_disclosure", "propose_merger", "approve_merger",
    "review_merger", "close_merger",
    # v2 narrative economy and federal-lite political feedback
    "create_claim", "publish_information", "repost_information", "correct_claim",
    "sponsor_bill", "amend_bill", "committee_vote", "cast_legislative_vote",
    "executive_bill_action", "override_veto", "lobby",
    # v2 regional population, trade, migration, and foreign exchange
    "place_fx_order", "cancel_fx_orders", "create_trade_shipment", "request_migration",
    # semantics-7 retirement liquidity
    "withdraw_savings",
    # semantics-8 private and public communication
    "send_message", "reply_message", "forward_message",
    # semantics-11 compute economy and learnable skills
    "buy_compute_plan", "cancel_compute_plan", "set_compute_sponsorship", "study_skill",
    # semantics-12 civic permit workflow
    "apply_business_permit", "attend_civic_appointment", "decide_business_permit",
    # semantics-13 construction economy
    "propose_construction", "apply_construction_permit",
    "decide_construction_permit", "contribute_construction_funding",
    "perform_construction_work", "cancel_construction",
    "propose_partnership", "propose_household_move", "respond_household",
    "cancel_household_proposal", "separate_household",
    "set_time_plan",
    "cast_election_vote",
}
VALID_TYPES |= ESTATE_BID_TYPES
VALID_TYPES |= EDUCATION_ACTION_TYPES
VALID_TYPES |= PRODUCTION_ACTION_TYPES
VALID_TYPES |= HOUSING_ACTION_TYPES
VALID_TYPES |= LIVING_CIV_ACTION_TYPES
VALID_TYPES |= DISTRESS_CREDIT_ACTION_TYPES


def _authorization_payload(action: dict[str, Any]) -> str | None:
    submitted = {
        key: value for key, value in action.items()
        if key not in _ACTION_PROVENANCE_FIELDS
    }
    try:
        return json.dumps(
            submitted, sort_keys=True, separators=(",", ":"), ensure_ascii=False
        )
    except (TypeError, ValueError):
        return None


def _json(value: Any, default: Any) -> Any:
    if value is None or value == "":
        return default
    try:
        return json.loads(value) if isinstance(value, str) else value
    except (TypeError, ValueError):
        return default


__all__ = [
    "COMMUNICATION_TYPES",
    "DISTRESS_CREDIT_ACTION_TYPES",
    "EDUCATION_ACTION_TYPES",
    "ESTATE_BID_TYPES",
    "HOUSING_ACTION_TYPES",
    "LIVING_CIV_ACTION_TYPES",
    "PRODUCTION_ACTION_TYPES",
    "VALID_TYPES",
    "_ACTION_PROVENANCE_FIELDS",
    "_authorization_payload",
    "_json",
]
