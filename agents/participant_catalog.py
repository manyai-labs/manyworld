"""Field builders and citizen-level action catalog items for ``ParticipantService``."""
from __future__ import annotations

import json
from typing import Any

from engine.actions import ActionExecutor
from .citizen_actions import citizen_world_action_types

PARTICIPANT_TYPES = citizen_world_action_types()


def select(name: str, label: str, options: list[dict], *, required: bool = True) -> dict:
    return {
        "name": name,
        "label": label,
        "kind": "select",
        "required": required,
        "options": options,
    }


def number(name: str, label: str, default: int, minimum: int = 0) -> dict:
    return {
        "name": name,
        "label": label,
        "kind": "number",
        "required": True,
        "default": default,
        "min": minimum,
    }


def text(
    name: str,
    label: str,
    default: str = "",
    maximum: int = 120,
    required: bool = True,
) -> dict:
    return {
        "name": name,
        "label": label,
        "kind": "text",
        "required": required,
        "default": default,
        "max_length": maximum,
    }


def exact_action(action: dict, label: str, variant: str) -> dict:
    """Expose a context-authorized action without letting clients retarget it."""
    canonical = json.loads(json.dumps(action, sort_keys=True))
    fields = [
        {
            "name": key,
            "label": key.replace("_", " ").title(),
            "kind": "hidden",
            "default": value,
        }
        for key, value in canonical.items()
        if key not in {"type", "variant"}
    ]
    template = {**canonical, "variant": variant}
    return {
        "type": str(canonical["type"]),
        "variant": variant,
        "label": label,
        "fields": fields,
        "action": template,
    }


def make_loan_fields(service: Any, banks: list[dict], bank_id: Any, amount: int, purpose: str) -> list[dict]:
    eligible = banks if service.funding_policy is None else [b for b in banks if b["id"] == bank_id]
    fields = [
        select("bank_id", "Bank", [{"value": b["id"], "label": b["name"]} for b in eligible]),
        number("amount", "Amount (cents)", amount, 1),
    ]
    if service.funding_policy is not None:
        from engine.bank_funding import ceiling_ratio
        bps = service.funding_policy.min_cash_collateral_bps
        fields[-1]["max"] = 1_000_000_000_000
        fields.append({
            **number(
                "cash_collateral_cents",
                f"Cash collateral pledge (cents; {bps/100:g}% minimum, not held)",
                ceiling_ratio(amount, bps),
                0,
            ),
            "max": 1_000_000_000_000,
        })
    fields.append(text("purpose", "Purpose", purpose, 120))
    return fields


def build_citizen_catalog_items(
    self: Any,
    *,
    agent: Any,
    agent_id: int,
    eval_tick: int,
    ctx: dict[str, Any],
    prices: list[dict],
    jobs: list[dict],
    listed: list[dict],
    banks: list[dict],
    current_bank: Any,
    destinations: list[dict],
    accounts: list[dict],
    incoming_job_offers: list[dict],
    ipo_offerings: list[dict],
    lawyers: list[dict],
) -> list[dict]:
    def loan_fields(bank_id: Any, amount: int, purpose: str) -> list[dict]:
        return make_loan_fields(self, banks, bank_id, amount, purpose)

    founding_action = ((ctx.get("entrepreneurship_opportunity") or {}).get("action") or {})
    founding_idea = (founding_action.get("business_idea")
                     if isinstance(founding_action.get("business_idea"), dict) else {})
    founding_fields = [
        text("name", "Company name", str(founding_action.get("name", "")), 60),
        text("sector", "Sector", str(founding_action.get("sector", "services")), 40),
        select("lawyer_agent_id", "Lawyer", [
            {"value": l["id"], "label": l["name"]} for l in lawyers]),
        number("opening_capital", "Opening capital (cents)",
               int(founding_action.get("opening_capital", 0)), 0),
    ]
    if founding_action.get("lawyer_agent_id") is not None:
        founding_fields[2]["default"] = int(founding_action["lawyer_agent_id"])
    if bool(self.config.get("entrepreneurship", {}).get("enabled", False)):
        idea_fields = [
            text("mission", "Mission", str(founding_idea.get("mission", "")), 240),
            text("customer_problem", "Customer / problem",
                 str(founding_idea.get("customer_problem", "")), 240),
            text("offering", "Offering", str(founding_idea.get("offering", "")), 160),
        ]
        for field in idea_fields:
            field["action_path"] = ["business_idea", field["name"]]
        founding_fields.extend(idea_fields)

    items = [
        {"type": "do_nothing", "label": "Do nothing", "fields": []},
        {"type": "buy_goods", "label": "Buy goods", "fields": [
            select("firm_id", "Seller", [{"value": p["firm_id"],
                    "label": f"{p['product']} - {p['price']}c - {p['inventory']} available"}
                    for p in prices]), number("qty", "Quantity", 1, 1)]},
        {"type": "apply_job", "label": "Apply for a job", "fields": [
            select("job_id", "Job", [{"value": j["job_id"],
                    "label": f"{j['title']} - {j['wage']}c"} for j in jobs])]},
        {"type": "apply_loan", "label": "Apply for a personal loan",
            "fields": loan_fields(self.store.scalar("SELECT bank_id FROM accounts WHERE id=?",
                (agent["checking_account_id"],)) if self.funding_policy else current_bank,
                100_000, "personal expenses")},
        {"type": "move_deposits", "label": "Move bank deposits", "fields": [
            select("to_bank_id", "Destination bank", [{"value": b["id"], "label": b["name"]}
                   for b in destinations]),
            number("amount", "Amount (cents, 0 = all)", 0, 0)]},
        {"type": "place_order", "label": "Place a stock order", "fields": [
            select("firm_id", "Company", [{"value": f["firm_id"], "label": f["name"]}
                   for f in listed]),
            select("side", "Side", [{"value": "buy", "label": "Buy"},
                   {"value": "sell", "label": "Sell"}]),
            number("qty", "Shares", 1, 1), number("limit_price", "Limit price (cents, 0 = market)", 0, 0)]},
        {"type": "cancel_orders", "label": "Cancel my open stock orders", "fields": []},
        {"type": "transfer", "label": "Transfer money", "fields": [
            select("to_account", "Recipient", [{"value": a["id"],
                    "label": f"{a.get('name') or a.get('label') or a['owner_type']} - account {a['id']}"}
                    for a in accounts]), number("amount", "Amount (cents)", 1_000, 1),
            text("memo", "Memo", "", 120, required=False)]},
        {"type": "say_public", "label": "Make a public statement", "fields": [
            text("text", "Statement", "", 500)]},
        {"type": "buy_insurance", "label": "Buy health insurance", "fields": []},
        {"type": "cancel_insurance", "label": "Cancel health insurance", "fields": []},
        {"type": "found_company", "label": "Found a company", "fields": founding_fields},
    ]
    if (
        self.engine_semantics_version >= 12
        and bool(self.config.get("city", {}).get("enabled", False))
    ):
        items = [item for item in items if item["type"] != "found_company"]
        required_civic_action = ctx.get("civic_required_action")
        if isinstance(required_civic_action, dict):
            items.append(exact_action(
                required_civic_action,
                "Attend required permit appointment",
                "civic-appointment",
            ))
        if isinstance(founding_action, dict) and founding_action.get("type") in {
            "apply_business_permit", "found_company",
        }:
            label = (
                "Apply for the authorized business permit"
                if founding_action["type"] == "apply_business_permit"
                else "Found the permit-authorized company"
            )
            items.append(exact_action(
                founding_action,
                label,
                f"civic-{founding_action['type']}",
            ))
    elif (bool(self.config.get("entrepreneurship", {}).get("enabled", False))
          and eval_tick >= max(0, int(
              self.config["entrepreneurship"].get("activation_tick", 0)))):
        # Reuse the context's current opportunity, never stale authorization
        # caches or a client-invented form. Execution still rechecks everything.
        items = [item for item in items if item["type"] != "found_company"]
        reason = "found_company is available only from a supplied entrepreneurship opportunity"
        if founding_action.get("type") == "found_company":
            reason = ActionExecutor(self.ctx.e).founding_prerequisite_error(
                eval_tick, int(agent_id), founding_action)
            founding = exact_action(
                founding_action, "Found the opportunity-authorized company", "default")
        else:
            founding = {"type": "found_company", "label": "Found a company",
                        "fields": []}
        founding.update(enabled=reason is None, available=reason is None)
        if reason is not None:
            founding["disabled_reason"] = reason
        items.append(founding)
    if self.engine_semantics_version >= 13:
        construction = ctx.get("construction_work") or {}
        for index, action in enumerate(
                construction.get("eligible_actions", [])):
            if (
                isinstance(action, dict)
                and action.get("type") in PARTICIPANT_TYPES
            ):
                if action["type"] == "specify_construction_materials":
                    descriptor = exact_action(action, "Specify construction material terms",
                                              f"construction-{action['dedupe_key']}")
                    housing = self.ctx.e.housing
                    project = self.ctx.e.construction._project(action["project_id"])
                    if (project is not None and project["target_place_type"] == "private_home"
                            and housing._landlord(project) == agent_id):
                        descriptor["fields"].append({
                            "name": "daily_rent_cents", "label": "Daily rent (cents; blank for owner occupancy)",
                            "kind": "number", "required": False, "default": "", "min": 1, "max": 1_000_000_000,
                        })
                else:
                    descriptor = exact_action(action, "Advance an authorized construction project",
                                              f"construction-{index}")
                items.append(descriptor)
    for action in (ctx.get("housing_rental") or {}).get("eligible_actions", []):
        items.append(exact_action(action,
            f"Book one rental day for {action['quoted_rent_cents']} cents",
            f"housing-{action['dedupe_key']}"))
    if self.engine_semantics_version >= 7 and bool(agent["retired"]):
        # Retirees do not search for work. Their only liquidity action is a
        # bounded transfer between the two accounts declared on their row.
        items = [item for item in items if item["type"] != "apply_job"]
        savings_balance = int(self.store.scalar(
            "SELECT ac.balance_cents FROM agents a JOIN accounts ac "
            "ON ac.id=a.savings_account_id WHERE a.id=? "
            "AND ac.owner_type='agent' AND ac.owner_id=a.id AND ac.kind='savings'",
            (int(agent_id),), default=0) or 0)
        items.append({
            "type": "withdraw_savings",
            "label": "Draw retirement savings",
            "fields": [number(
                "amount", "Amount (cents)", max(1, min(savings_balance, 100_000)), 1)],
            "enabled": savings_balance > 0,
            "disabled_reason": "No savings balance is available",
        })
    if self.engine_semantics_version >= 6:
        candidate_offer_options = [{
            "value": offer["offer_id"],
            "label": f"{offer['firm_name']} - {offer['offered_wage']}c",
        } for offer in incoming_job_offers]
        ipo_options = [{
            "value": offering["offering_id"],
            "label": f"{offering['firm_name']} - reserve {offering['reserve_price']}c",
        } for offering in ipo_offerings]
        items.extend([
            {"type": "accept_job_offer", "variant": "candidate",
             "label": "Accept a wage offer", "fields": [
                select("offer_id", "Offer", candidate_offer_options)]},
            {"type": "counter_job_offer", "variant": "candidate",
             "label": "Counter a wage offer", "fields": [
                select("offer_id", "Offer", candidate_offer_options),
                number("wage", "Requested wage (cents)", 200_00, 0)]},
            {"type": "reject_job_offer", "variant": "candidate",
             "label": "Reject a wage offer", "fields": [
                select("offer_id", "Offer", candidate_offer_options)]},
            {"type": "place_ipo_bid", "label": "Bid in an IPO", "fields": [
                select("offering_id", "Offering", ipo_options),
                number("qty", "Shares", 1, 1),
                number("max_price", "Maximum price per share (cents)", 100, 1)]},
        ])
    if self.engine_semantics_version >= 7:
        for index, quote in enumerate(ctx.get("fx_quotes", [])):
            for side in ("buy", "sell"):
                action = quote.get(f"{side}_action")
                if isinstance(action, dict):
                    items.append(exact_action(
                        action,
                        f"{side.title()} FX {quote.get('pair', '')}".strip(),
                        f"fx-{index}-{side}",
                    ))
        for index, order in enumerate(ctx.get("open_fx_orders", [])):
            action = order.get("cancel_action")
            if isinstance(action, dict):
                items.append(exact_action(
                    action, "Cancel an open FX order", f"fx-cancel-{index}"))
        for index, option in enumerate(ctx.get("migration_options", [])):
            action = option.get("action")
            if isinstance(action, dict):
                items.append(exact_action(
                    action, "Request an authorized migration",
                    f"migration-{index}"))
        for index, opportunity in enumerate(ctx.get("trade_opportunities", [])):
            action = opportunity.get("action")
            if isinstance(action, dict):
                items.append(exact_action(
                    action, "Create an authorized trade shipment",
                    f"trade-{index}"))
        startup = ctx.get("startup_work") or {}
        for index, action in enumerate(startup.get("eligible_actions", [])):
            if isinstance(action, dict) and action.get("type") in PARTICIPANT_TYPES:
                items.append(exact_action(
                    action,
                    f"Perform authorized {str(action['type']).replace('_', ' ')}",
                    f"startup-{index}",
                ))
    if self.engine_semantics_version >= 8:
        directory = ctx.get("communication_directory", [])[:20]
        for contact in directory:
            recipient_id = int(contact["agent_id"])
            variant = f"direct-{recipient_id}"
            items.append({
                "type": "send_message",
                "variant": variant,
                "label": f"Message {contact.get('name') or f'agent {recipient_id}'}",
                "fields": [
                    {"name": "audience", "kind": "hidden",
                     "default": {"kind": "direct", "agent_ids": [recipient_id]}},
                    text("subject", "Subject", "", 120),
                    text("body", "Message", "", 2_000),
                ],
                "action": {
                    "type": "send_message", "variant": variant,
                    "audience": {"kind": "direct", "agent_ids": [recipient_id]},
                    "subject": "", "body": "",
                },
            })
        items.append({
            "type": "send_message",
            "variant": "public",
            "label": "Send a public message",
            "fields": [
                {"name": "audience", "kind": "hidden",
                 "default": {"kind": "public"}},
                text("subject", "Subject", "", 120),
                text("body", "Message", "", 2_000),
            ],
            "action": {
                "type": "send_message", "variant": "public",
                "audience": {"kind": "public"}, "subject": "", "body": "",
            },
        })
        for item in ctx.get("authorized_inbox", [])[:20]:
            message_id = int(item["message_id"])
            if bool(item.get("can_reply")):
                items.append({
                    "type": "reply_message",
                    "variant": f"reply-{message_id}",
                    "label": f"Reply to {item.get('sender_name') or message_id}",
                    "fields": [
                        {"name": "parent_message_id", "kind": "hidden",
                         "default": message_id},
                        text("body", "Reply", "", 2_000),
                    ],
                    "action": {
                        "type": "reply_message",
                        "variant": f"reply-{message_id}",
                        "parent_message_id": message_id,
                        "body": "",
                    },
                })
            items.append({
                "type": "forward_message",
                "variant": f"forward-public-{message_id}",
                "label": f"Forward message {message_id} publicly",
                "fields": [
                    {"name": "source_message_id", "kind": "hidden",
                     "default": message_id},
                    {"name": "audience", "kind": "hidden",
                     "default": {"kind": "public"}},
                    text("note", "Forwarding note", "", 500, required=False),
                ],
                "action": {
                    "type": "forward_message",
                    "variant": f"forward-public-{message_id}",
                    "source_message_id": message_id,
                    "audience": {"kind": "public"},
                    "note": "",
                },
            })
    if self.engine_semantics_version >= 11:
        for offer in ctx.get("compute_plan_offers", []):
            action = offer.get("action")
            if isinstance(action, dict) and bool(offer.get("eligible")):
                items.append(exact_action(
                    action,
                    f"Buy {offer.get('tier')} compute plan "
                    f"({offer.get('price_cents')}c)",
                    f"compute-{offer.get('tier')}",
                ))
        cancel = ctx.get("compute_plan_cancel_action")
        if isinstance(cancel, dict):
            items.append(exact_action(
                cancel, "Cancel compute plan", "compute-cancel"))
        sponsorship = ctx.get("compute_sponsorship") or {}
        for index, action in enumerate(sponsorship.get("actions", [])):
            if isinstance(action, dict):
                items.append(exact_action(
                    action, "Sponsor employee compute", f"sponsor-{index}"))
        for option in ctx.get("study_skill_options", []):
            action = option.get("action")
            if isinstance(action, dict):
                items.append(exact_action(
                    action,
                    f"Study {option.get('skill_key')} "
                    f"({option.get('price_cents')}c)",
                    f"study-{option.get('skill_key')}",
                ))
    if self.engine_semantics_version >= 20:
        property_market = ctx.get("estate_property_market") or {}
        for index, action in enumerate(property_market.get("eligible_actions", [])):
            selected = (property_market.get("selected_bid") or {}).get("bid") or {}
            items.append(exact_action(action,
                f"Accept property bid: {selected.get('amount_cents')} {selected.get('currency_code')} cents",
                f"estate-property-sale-{index}"))
        for bid in property_market.get("own_bids", []):
            items.append(exact_action(bid["withdraw_action"], "Withdraw property bid",
                f"estate-property-withdraw-{bid['id']}"))
        for interest in property_market.get("available_interests", []):
            for wallet in interest["buyer_wallets"]:
                fixed = {"custody_id": interest["custody_id"], "buyer_account_id": wallet["id"],
                    "currency_code": interest["currency_code"],
                    "request_key": f"property-{interest['custody_id']}-{wallet['id']}-{eval_tick}"}
                items.append({"type": "place_estate_property_bid",
                    "variant": f"estate-property-bid-{interest['custody_id']}-{wallet['id']}",
                    "label": f"Bid for {interest['numerator']}/{interest['denominator']} of property {interest['project_id']}",
                    "fields": [{"name": key, "kind": "hidden", "default": value} for key, value in fixed.items()] + [
                        dict(number("amount_cents", f"Your bid ({interest['currency_code']} cents)", 1, 1),
                             max=min(wallet["balance_cents"], 1_000_000_000_000)),
                        dict(number("expires_tick", "Bid expiry day", eval_tick+7, eval_tick+1),
                             max=interest["latest_expiry_tick"])]})
    if self.engine_semantics_version >= 20:
        market = ctx.get("estate_unlisted_market") or {}
        for index, action in enumerate(market.get("eligible_actions", [])):
            selected = (market.get("selected_bid") or {}).get("bid") or {}
            items.append(exact_action(action,
                f"Accept private share bid: {selected.get('amount_cents')} {selected.get('currency_code')} cents total",
                f"estate-unlisted-sale-{index}"))
        for bid in market.get("own_bids", []):
            items.append(exact_action(bid["withdraw_action"], "Withdraw private share bid",
                f"estate-unlisted-withdraw-{bid['id']}"))
        for lot in market.get("available_lots", []):
            for wallet in lot["buyer_wallets"]:
                fixed = {"lot_id": lot["lot_id"], "qty": lot["qty"], "buyer_account_id": wallet["id"],
                    "currency_code": lot["currency_code"],
                    "request_key": f"unlisted-{lot['lot_id']}-{wallet['id']}-{eval_tick}"}
                items.append({"type": "place_estate_unlisted_bid",
                    "variant": f"estate-unlisted-bid-{lot['lot_id']}-{wallet['id']}",
                    "label": f"Bid for {lot['qty']} private shares of {lot['firm_name']}",
                    "fields": [{"name": key, "kind": "hidden", "default": value} for key, value in fixed.items()] + [
                        dict(number("amount_cents", f"Your total bid ({lot['currency_code']} cents)", 1, 1),
                             max=min(wallet["balance_cents"], 1_000_000_000_000)),
                        dict(number("expires_tick", "Bid expiry day", eval_tick+7, eval_tick+1),
                             max=lot["latest_expiry_tick"])]})
    for index, action in enumerate((ctx.get("daily_time") or {}).get("eligible_actions", [])):
        items.append(exact_action(action,
            f"Plan tomorrow: {action['work_minutes']} min work, {action['care_minutes']} min care",
            f"daily-time-{index}"))
    for action in (ctx.get("production_network") or {}).get("eligible_actions", []):
        label = (f"Buy {action['quantity']} input units from firm {action['supplier_firm_id']}"
                 if action["type"] == "purchase_production_input" else f"Install a purchased machine at firm {action['firm_id']}")
        items.append(exact_action(action, label, f"production-{action['request_key']}"))
    for index, action in enumerate((ctx.get("education") or {}).get("eligible_actions", [])):
        label = action["type"].replace("_", " ").capitalize()
        if action["type"] == "set_education_time_plan":
            label = f"Plan {action['study_minutes']} min study, {action['work_minutes']} work, {action['care_minutes']} care"
        elif action["type"] == "enroll_education":
            label = f"Enroll person {action['student_id']} in program {action['program_id']}"
        items.append(exact_action(action, label, f"education-{index}"))
    for index, action in enumerate((ctx.get("household_decisions") or {}).get("eligible_actions", [])):
        label = action["type"].replace("_", " ").capitalize()
        if action["type"] == "respond_household":
            label = f"{action['decision'].capitalize()} household proposal {action['household_decision_id']}"
        elif action["type"] == "propose_partnership":
            label = f"Propose partnership with person {action['partner_id']}"
        elif action["type"] == "propose_household_move":
            label = f"Propose household move to region {action['destination_region_id']}"
        items.append(exact_action(action, label, f"household-{index}"))
    if ctx.get("firm_disclosure_action"):
        items.append(exact_action(ctx["firm_disclosure_action"], "Publish recorded firm financials", "earnings"))
    return items
