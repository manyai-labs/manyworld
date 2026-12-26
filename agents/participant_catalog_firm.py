"""Firm, urban, living-civilization, and ballot action catalog items for ``ParticipantService``."""
from __future__ import annotations

from typing import Any

from engine.actions import ActionExecutor
from .citizen_actions import action_spec
from .participant_catalog import exact_action, make_loan_fields, number, select, text


def append_firm_and_civ_catalog_items(
    self: Any,
    items: list[dict],
    *,
    agent: Any,
    agent_id: int,
    eval_tick: int,
    ctx: dict[str, Any],
    banks: list[dict],
    firm: dict | None,
    applications: list[dict],
    firm_job_offers: list[dict],
) -> list[dict]:
    def loan_fields(bank_id: Any, amount: int, purpose: str) -> list[dict]:
        return make_loan_fields(self, banks, bank_id, amount, purpose)

    if firm:
        firm_id = int(firm["firm_id"])
        firm_items = [
            {"type": "set_price", "label": "Set my company price", "fields": [
                {"name": "firm_id", "kind": "hidden", "default": firm_id},
                number("price", "Unit price (cents)", int(firm["price"]), 1)]},
            {"type": "post_job", "label": "Post a company job", "fields": [
                {"name": "firm_id", "kind": "hidden", "default": firm_id},
                text("title", "Job title", "worker", 60), number("wage", "Wage (cents)", 200_00, 0)]},
            {"type": "fire", "label": "Fire an employee", "fields": [
                select("employment_id", "Employee", [{"value": e["employment_id"],
                       "label": f"Agent {e['agent_id']} - {e['occupation'] or 'employee'}"}
                       for e in firm.get("employee_roster", [])])]},
            {"type": "pitch_vc", "label": "Pitch my company to VC", "fields": [
                {"name": "firm_id", "kind": "hidden", "default": firm_id},
                number("ask", "Funding request (cents)", 500_00, 1),
                text("summary", "Pitch", "growth capital", 300)]},
            {"type": "apply_loan", "label": "Apply for a company loan", "variant": "firm", "fields": [
                {"name": "as_firm", "kind": "hidden", "default": True},
                {"name": "firm_id", "kind": "hidden", "default": firm_id},
                *loan_fields(self.store.scalar("SELECT a.bank_id FROM firms f JOIN accounts a ON a.id=f.account_id "
                                              "WHERE f.id=?", (firm_id,)) if self.funding_policy else None,
                             300_00, "working capital")]},
        ]
        if self.engine_semantics_version >= 22:
            from engine.cognition import SKILL_KEYS
            firm_items.append({"type": "post_qualified_job", "label": "Post job with a skill requirement", "fields": [
                {"name": "firm_id", "kind": "hidden", "default": firm_id},
                text("title", "Job title", "qualified worker", 60),
                number("wage", "Wage (cents)", 20000, 0),
                select("skill_key", "Required skill", [{"value": key, "label": key} for key in sorted(SKILL_KEYS)]),
                dict(number("min_level", "Minimum level", 1, 0), max=5),
                select("curriculum_id", "Required credential", [
                    {"value": row["id"], "label": f"{row['curriculum_key']} v{row['version']}"}
                    for row in self.store.query("SELECT id,curriculum_key,version FROM education_curricula ORDER BY id")],
                    required=False)]})
        if self.engine_semantics_version < 6:
            firm_items.insert(2, {
                "type": "hire", "label": "Hire an applicant", "fields": [
                    select("application_id", "Applicant", [{"value": a["application_id"],
                           "label": f"Agent {a['agent_id']} - {a['occupation'] or 'candidate'}"}
                           for a in applications])],
            })
        else:
            available_applications = [a for a in applications if a.get("current_offer_id") is None]
            incoming_options = [{
                "value": offer["offer_id"],
                "label": f"Agent {offer['candidate_agent_id']} - {offer['requested_wage']}c",
            } for offer in firm_job_offers]
            qualification = firm.get("ipo_qualification", {})
            active_ipo = firm.get("active_ipo")
            firm_items.extend([
                {"type": "make_job_offer", "label": "Make a wage offer", "fields": [
                    select("application_id", "Applicant", [{
                        "value": a["application_id"],
                        "label": f"Agent {a['agent_id']} - posted {a['posted_wage']}c",
                    } for a in available_applications]),
                    number("wage", "Offered wage (cents)", 200_00, 0)]},
                {"type": "accept_job_offer", "variant": "firm",
                 "label": "Accept a candidate counteroffer", "fields": [
                    select("offer_id", "Counteroffer", incoming_options)]},
                {"type": "counter_job_offer", "variant": "firm",
                 "label": "Counter a candidate wage request", "fields": [
                    select("offer_id", "Counteroffer", incoming_options),
                    number("wage", "Offered wage (cents)", 200_00, 0)]},
                {"type": "reject_job_offer", "variant": "firm",
                 "label": "Reject a candidate counteroffer", "fields": [
                    select("offer_id", "Counteroffer", incoming_options)]},
                {"type": "open_ipo", "label": "Open an IPO book", "fields": [
                    {"name": "firm_id", "kind": "hidden", "default": firm_id},
                    number("shares_offered", "New shares offered", 100, 1),
                    number("reserve_price", "Reserve price (cents)", 100, 1),
                    number("minimum_subscription_bps", "Minimum subscription (bps)", 5000, 1)],
                 "enabled": bool(qualification.get("qualified")),
                 "disabled_reason": "; ".join(qualification.get("reasons", []))
                     or "Firm does not qualify"},
                {"type": "close_ipo", "label": "Close my IPO book", "fields": [
                    {"name": "offering_id", "kind": "hidden",
                     "default": int(active_ipo["offering_id"]) if active_ipo else 0}],
                 "enabled": active_ipo is not None,
                 "disabled_reason": "No active IPO book"},
            ])
        items.extend(firm_items)
    if (self.engine_semantics_version >= 13 and self.config.get("urban_development", {}).get("enabled")
            and self.config.get("city", {}).get("enabled")):
        if self.engine_semantics_version >= 29:
            from engine.urban_development import LIVING_CIV_CATALOG
            permits_required = bool((self.config.get("city") or {}).get("business_permits", {}).get("required", True))
            owned = [dict(r) for r in self.store.query(
                "SELECT f.id,f.name,f.region_id,f.founded_tick FROM firms f "
                "WHERE f.founder_agent_id=? AND f.status IN ('private','listed') ORDER BY f.id",
                (agent_id,))]
            if permits_required:
                owned = [
                    f for f in owned
                    if int(f["founded_tick"] or 0) == 0 or self.store.scalar(
                        "SELECT 1 FROM civic_authorizations WHERE consumed_by_firm_id=? AND status='consumed'",
                        (f["id"],),
                    )
                ]
            owned_regions = {f["region_id"] for f in owned}
            parcels = [dict(r) for r in self.store.query(
                "SELECT id,parcel_key,region_id,zone_key FROM urban_parcels "
                "WHERE blocked=0 AND owner_firm_id IS NULL ORDER BY id")]
            projects = [dict(r) for r in self.store.query(
                "SELECT p.id,p.status,p.template_key FROM urban_construction_projects p "
                "JOIN firms f ON f.id=p.firm_id WHERE f.founder_agent_id=? "
                "AND p.status IN ('building','completed') ORDER BY p.id", (agent_id,))]
            items.append({
                "type": "construct_building",
                "label": "Construct a typed city building (housing, hospital, university, workplace, retail, courthouse, media, transit)",
                "fields": [
                    select("firm_id", "Funding firm", [{"value": f["id"], "label": f["name"]} for f in owned]),
                    select("parcel_id", "Parcel", [
                        {"value": p["id"], "label": f"{p['parcel_key']} ({p['zone_key']})"}
                        for p in parcels if p["region_id"] in owned_regions
                    ]),
                    select("template_key", "Building type", [
                        {"value": tpl["template_key"], "label": f"{tpl['name']} ({tpl['cost_cents']}c, {tpl['duration_ticks']}d)"}
                        for tpl in LIVING_CIV_CATALOG
                    ]),
                    text("request_key", "Unique request key", maximum=120),
                ],
            })
            for kind, status, label in [
                ("cancel_urban_construction", "building", "Cancel construction (full refund)"),
                ("demolish_building", "completed", "Demolish building (no refund)"),
            ]:
                items.append({"type": kind, "label": label, "fields": [
                    select("project_id", "Project", [{"value": p["id"], "label": f"Project {p['id']} ({p['template_key']})"} for p in projects if p["status"] == status]),
                    text("request_key", "Unique request key", maximum=120)]})
        else:
            owned = [dict(r) for r in self.store.query(
                "SELECT f.id,f.name,f.region_id FROM firms f WHERE f.founder_agent_id=? AND f.status<>'bankrupt' "
                "AND EXISTS(SELECT 1 FROM civic_authorizations c WHERE c.consumed_by_firm_id=f.id AND c.status='consumed') ORDER BY f.id", (agent_id,))]
            parcels = [dict(r) for r in self.store.query("SELECT id,parcel_key,region_id FROM urban_parcels WHERE blocked=0 AND zone_key='commercial' AND owner_firm_id IS NULL ORDER BY id")]
            projects = [dict(r) for r in self.store.query("SELECT p.id,p.status FROM urban_construction_projects p JOIN firms f ON f.id=p.firm_id WHERE f.founder_agent_id=? AND p.status IN ('building','completed') ORDER BY p.id", (agent_id,))]
            items.append({"type":"construct_building", "label":"Construct a workplace (50000 cents, 3 ticks)", "fields":[
                select("firm_id","Funding firm",[{"value":f["id"],"label":f["name"]} for f in owned]),
                select("parcel_id","Commercial parcel",[{"value":p["id"],"label":p["parcel_key"]} for p in parcels if p["region_id"] in {f["region_id"] for f in owned}]),
                {"name":"template_key","kind":"hidden","default":"workplace"},
                text("request_key","Unique request key",maximum=120)]})
            for kind,status,label in [("cancel_urban_construction","building","Cancel construction (full refund)"),("demolish_building","completed","Demolish workplace (no refund)")]:
                items.append({"type":kind,"label":label,"fields":[
                    select("project_id","Project",[{"value":p["id"],"label":f"Project {p['id']}"} for p in projects if p["status"]==status]),
                    text("request_key","Unique request key",maximum=120)]})

    if self.engine_semantics_version >= 29:
        from engine.education import UNIVERSITY_MAJORS
        controlled_firms = [dict(r) for r in self.store.query(
            "SELECT id,name,region_id FROM firms WHERE founder_agent_id=? AND status IN ('private','listed') ORDER BY id",
            (agent_id,))]
        if self.ctx.e.education.enabled and self.ctx.e.cognition.enabled:
            non_school_firms = [
                f for f in controlled_firms
                if not self.store.query_one("SELECT 1 FROM education_schools WHERE firm_id=?", (f["id"],))
            ]
            if non_school_firms:
                items.append({
                    "type": "found_university",
                    "label": "Found a university degree program",
                    "fields": [
                        select("firm_id", "Operator firm", [{"value": f["id"], "label": f["name"]} for f in non_school_firms]),
                        select("major", "Academic major", [{"value": m, "label": m.title()} for m in sorted(UNIVERSITY_MAJORS)]),
                        text("school_key", "Unique school key", maximum=96),
                        number("seats", "Student seats", 16, 1),
                        number("fee_per_session_cents", "Tuition per session (cents)", 1500, 0),
                        number("session_minutes", "Session length (minutes)", 60, 15),
                        number("required_minutes", "Required minutes to graduate", 300, 15),
                        number("duration_ticks", "Program duration (days)", 120, 5),
                        text("request_key", "Unique request key", maximum=96),
                    ],
                })
            open_programs = [dict(r) for r in self.store.query(
                "SELECT p.id, s.school_key, c.curriculum_key FROM education_programs p "
                "JOIN education_schools s ON s.id=p.school_id JOIN education_curricula c ON c.id=p.curriculum_id "
                "WHERE s.closed_tick IS NULL AND p.last_tick>=? ORDER BY p.id", (eval_tick,))]
            if open_programs:
                items.append({
                    "type": "fund_scholarship",
                    "label": "Endow a university scholarship",
                    "fields": [
                        select("program_id", "University program", [
                            {"value": p["id"], "label": f"{p['school_key']} ({p['curriculum_key']})"} for p in open_programs
                        ]),
                        number("grant_per_student_cents", "Grant per student (cents)", 5000, 1),
                        number("total_endowment_cents", "Total endowment (cents)", 25000, 1),
                        select("firm_id", "Optional donor firm", [{"value": f["id"], "label": f["name"]} for f in controlled_firms], required=False),
                        text("request_key", "Unique request key", maximum=96),
                    ],
                })
        if self.ctx.e.regions.enabled:
            all_regions = [dict(r) for r in self.store.query("SELECT id,region_key,name,currency_code FROM regions ORDER BY id")]
            items.append({
                "type": "charter_city",
                "label": "Charter a new satellite city",
                "fields": [
                    text("region_key", "City key slug", maximum=48),
                    text("name", "City name", maximum=80),
                    {"name": "x", "label": "Map X (0.05..0.95)", "kind": "float", "required": True, "default": 0.72, "min": 0.05, "max": 0.95},
                    {"name": "y", "label": "Map Y (0.05..0.95)", "kind": "float", "required": True, "default": 0.68, "min": 0.05, "max": 0.95},
                    {"name": "specialization", "label": "Specializations JSON list", "kind": "json", "required": True, "default": ["services"]},
                    text("currency_code", "Optional 3-letter currency", "", 3, required=False),
                    select("firm_id", "Optional funding firm", [{"value": f["id"], "label": f["name"]} for f in controlled_firms], required=False),
                    text("request_key", "Unique request key", maximum=96),
                ],
            })
            if len(all_regions) >= 2:
                region_opts = [{"value": r["id"], "label": f"{r['name']} ({r['region_key']})"} for r in all_regions]
                items.append({
                    "type": "build_corridor",
                    "label": "Build an inter-city trade and transit corridor",
                    "fields": [
                        select("origin_region_id", "Origin city", region_opts),
                        select("destination_region_id", "Destination city", region_opts),
                        select("firm_id", "Optional funding firm", [{"value": f["id"], "label": f["name"]} for f in controlled_firms], required=False),
                        text("request_key", "Unique request key", maximum=96),
                    ],
                })
        if self.ctx.e.legal.enabled:
            items.append({
                "type": "propose_contract",
                "label": "Propose a legally binding contract",
                "fields": [
                    text("title", "Contract title", "Service Agreement", 160),
                    text("contract_type", "Contract type", "commercial", 60),
                    {"name": "parties", "label": "Parties JSON list", "kind": "json", "required": True, "default": []},
                    {"name": "clauses", "label": "Clauses JSON list", "kind": "json", "required": True, "default": []},
                    text("prose", "Contract text", "", 5000, required=False),
                ],
            })
            offered_contracts = [dict(r) for r in self.store.query(
                "SELECT DISTINCT c.id, c.title, cp.party_type, cp.party_id FROM contracts c "
                "JOIN contract_parties cp ON cp.contract_id=c.id "
                "WHERE c.status IN ('offered','negotiating') "
                "AND ((cp.party_type='agent' AND cp.party_id=?) "
                "  OR (cp.party_type='firm' AND cp.party_id IN (SELECT id FROM firms WHERE founder_agent_id=?))) "
                "ORDER BY c.id LIMIT 25",
                (agent_id, agent_id))]
            if offered_contracts:
                c_opts = [{"value": c["id"], "label": f"#{c['id']} {c['title']}"} for c in offered_contracts]
                items.append({
                    "type": "accept_contract",
                    "label": "Accept an offered contract",
                    "fields": [
                        select("contract_id", "Contract", c_opts),
                        select("party_type", "Party type", [{"value": "agent", "label": "Self"}, {"value": "firm", "label": "My Firm"}]),
                        number("party_id", "Party ID", int(agent_id), 1),
                    ],
                })
                items.append({
                    "type": "reject_contract",
                    "label": "Reject an offered contract",
                    "fields": [select("contract_id", "Contract", c_opts)],
                })
            items.append({
                "type": "file_claim",
                "label": "File a civil claim in court",
                "fields": [
                    {"name": "claimant", "label": "Claimant party JSON", "kind": "json", "required": True, "default": {"party_type": "agent", "party_id": int(agent_id), "role": "claimant"}},
                    {"name": "respondent", "label": "Respondent party JSON", "kind": "json", "required": True, "default": {}},
                    text("claim_type", "Claim type", "breach", 80),
                    number("contract_id", "Optional contract ID", 0, 0),
                    {"name": "requested_remedy", "label": "Requested remedy JSON", "kind": "json", "required": False, "default": {}},
                ],
            })
            open_matters = [dict(r) for r in self.store.query(
                "SELECT id, claim_type, status FROM legal_matters "
                "WHERE status IN ('filed','pleading','hearing','settlement_offered') "
                "AND ((claimant_type='agent' AND claimant_id=?) OR (respondent_type='agent' AND respondent_id=?) "
                "  OR (claimant_type='firm' AND claimant_id IN (SELECT id FROM firms WHERE founder_agent_id=?)) "
                "  OR (respondent_type='firm' AND respondent_id IN (SELECT id FROM firms WHERE founder_agent_id=?))) "
                "ORDER BY id LIMIT 25",
                (agent_id, agent_id, agent_id, agent_id))]
            if open_matters:
                m_opts = [{"value": m["id"], "label": f"Matter #{m['id']} ({m['claim_type']} - {m['status']})"} for m in open_matters]
                items.append({
                    "type": "submit_filing",
                    "label": "Submit a court brief or evidence filing",
                    "fields": [
                        select("matter_id", "Court matter", m_opts),
                        text("filing_type", "Filing type", "brief", 60),
                        text("body", "Filing text", "", 5000),
                        {"name": "evidence_event_ids", "label": "Evidence event IDs JSON list", "kind": "json", "required": False, "default": []},
                    ],
                })
                items.append({
                    "type": "propose_settlement",
                    "label": "Propose a legal settlement",
                    "fields": [
                        select("matter_id", "Court matter", m_opts),
                        {"name": "terms", "label": "Settlement terms JSON", "kind": "json", "required": True, "default": {}},
                    ],
                })
                items.append({
                    "type": "accept_settlement",
                    "label": "Accept a proposed settlement",
                    "fields": [select("matter_id", "Court matter", m_opts)],
                })
                items.append({
                    "type": "conduct_trial",
                    "label": "Convene a multi-turn adversarial court trial",
                    "fields": [
                        select("matter_id", "Court matter", m_opts),
                        select("outcome", "Optional verdict", [
                            {"value": "claimant", "label": "For Claimant"},
                            {"value": "respondent", "label": "For Respondent"},
                            {"value": "dismissed", "label": "Dismissed"},
                        ], required=False),
                        {"name": "evidence_event_ids", "label": "Evidence event IDs JSON list", "kind": "json", "required": False, "default": []},
                        text("plaintiff_argument", "Plaintiff counsel argument", "", 2000, required=False),
                        text("defense_argument", "Defense counsel argument", "", 2000, required=False),
                        text("judge_opinion", "Judge written opinion", "", 2000, required=False),
                        {"name": "remedy", "label": "Optional remedy JSON", "kind": "json", "required": False, "default": None},
                    ],
                })
        items.append({
            "type": "set_life_plan",
            "label": "Update your persistent LifePlan and offline autopilot",
            "fields": [
                select("career_goal", "Career goal", [
                    {"value": g, "label": g.replace("_", " ").title()}
                    for g in ("steady_work", "entrepreneur", "finance", "medicine", "law", "journalism", "governance", "retired")
                ], required=False),
                number("savings_target_bps", "Savings target (bps)", 3000, 0),
                {"name": "invest_risk_tolerance", "label": "Investment risk tolerance (0..1)", "kind": "float", "required": False, "default": 0.35, "min": 0.0, "max": 1.0},
                select("education_target_major", "Target university major", [
                    {"value": m, "label": m.title()}
                    for m in ("medicine", "law", "engineering", "finance", "journalism", "governance")
                ], required=False),
                select("civic_priority", "Civic priority", [
                    {"value": p, "label": p.title()}
                    for p in ("balanced", "health", "education", "growth", "justice", "civic")
                ], required=False),
                number("shopping_budget_cents", "Daily shopping budget (cents)", 1500, 0),
                {"name": "autopilot_enabled", "label": "Enable offline autopilot", "kind": "number", "required": False, "default": True},
                number("review_interval_ticks", "Strategic review interval (ticks)", 14, 1),
                text("notes", "Personal notes", "", 500, required=False),
            ],
        })
        outlets = list(
            self.config.get("outlets") or [
                {"id": 1, "name": "The Ledger"},
                {"id": 2, "name": "Commons Dispatch"},
            ]
        )
        items.append({
            "type": "publish_article",
            "label": "Publish a citation-backed newspaper article",
            "fields": [
                text("headline", "Headline", "", 200),
                text("body", "Article body", "", 2000),
                {"name": "source_event_ids", "label": "Cited event IDs JSON list", "kind": "json", "required": True, "default": []},
                select("beat", "Beat", [
                    {"value": b, "label": b.title()}
                    for b in ("general", "economy", "markets", "courts", "health", "education", "politics", "urban")
                ], required=False),
                select("outlet_id", "Outlet", [{"value": o["id"], "label": o["name"]} for o in outlets], required=False),
                {"name": "tone", "label": "Tone (-1..1)", "kind": "float", "required": False, "default": 0.0, "min": -1.0, "max": 1.0},
            ],
        })
        if self.ctx.e.politics.enabled:
            parties = [dict(r) for r in self.store.query("SELECT id, name FROM political_parties ORDER BY id")]
            legislator_row = self.ctx.e.politics._legislator_for_agent(agent_id)
            if legislator_row is None:
                items.append({
                    "type": "run_for_office",
                    "label": "Run for a seat in the city legislature",
                    "fields": [
                        select("chamber", "Chamber", [
                            {"value": "house", "label": "House"},
                            {"value": "senate", "label": "Senate"},
                        ], required=False),
                        select("party_id", "Political party", [{"value": p["id"], "label": p["name"]} for p in parties], required=False),
                        text("platform_summary", "Platform summary", "", 400, required=False),
                    ],
                })
            else:
                items.append({
                    "type": "sponsor_bill",
                    "label": "Sponsor a new legislative bill",
                    "fields": [
                        text("title", "Bill title", "", 160),
                        text("topic", "Topic", "civic", 60, required=False),
                        text("summary", "Bill summary", "", 1000, required=False),
                        {"name": "policy_changes", "label": "Policy changes JSON", "kind": "json", "required": True, "default": {}},
                    ],
                })
                votable_bills = [dict(r) for r in self.store.query(
                    "SELECT id, title, status FROM bills WHERE status IN ('floor_house','floor_senate') ORDER BY id DESC LIMIT 20"
                )]
                if votable_bills:
                    items.append({
                        "type": "cast_legislative_vote",
                        "label": "Cast a floor vote on an active bill",
                        "fields": [
                            select("bill_id", "Bill", [{"value": b["id"], "label": f"#{b['id']} {b['title']}"} for b in votable_bills]),
                            select("vote", "Vote", [
                                {"value": "yes", "label": "Yes"},
                                {"value": "no", "label": "No"},
                                {"value": "abstain", "label": "Abstain"},
                            ]),
                        ],
                    })
            items.append({
                "type": "make_campaign_promise",
                "label": "Make a verifiable campaign or policy promise",
                "fields": [
                    select("target_rule", "Policy rule", [
                        {"value": r, "label": r}
                        for r in sorted(self.ctx.e.politics._allowed_policy_rules())
                    ]),
                    select("direction", "Direction", [
                        {"value": d, "label": d.title()}
                        for d in ("increase", "decrease", "enact", "oppose")
                    ]),
                    text("summary", "Promise summary", "", 300),
                    {"name": "target_value", "label": "Optional target numeric value", "kind": "float", "required": False, "default": None},
                ],
            })
            items.append({
                "type": "lobby",
                "label": "Fund disclosed civic lobbying on a policy issue",
                "fields": [
                    select("sponsor_type", "Sponsor type", [
                        {"value": "agent", "label": "Self"},
                        {"value": "firm", "label": "My Firm"},
                    ], required=False),
                    number("sponsor_id", "Sponsor ID", int(agent_id), 1),
                    number("amount_cents", "Amount (cents)", 1000, 1),
                    text("position", "Position", "support", 40, required=False),
                    text("activity_type", "Activity type", "advocacy", 60, required=False),
                ],
            })

    for ballot in (self.ctx.e.ballots.upcoming_choices(agent_id, eval_tick)
                   if self.config.get("recorded_voting") else []):
        for choice in ballot["choices"]:
            items.append(exact_action({"type": "cast_election_vote", "ballot_key": ballot["key"],
                "choice": choice}, f"Vote {choice} in {ballot['key']}", f"ballot-{ballot['key']}-{choice}"))
    if (bool(self.config.get("entrepreneurship", {}).get("enabled", False))
            and eval_tick >= max(0, int(
                self.config["entrepreneurship"].get("activation_tick", 0)))):
        # The startup variants above come from this tick's context, including
        # bounded v4 alternatives. Never use a free-form or cached authority.
        generic_pitch = any(item["type"] == "pitch_vc"
                            and not item.get("action") for item in items)
        items = [item for item in items
                 if item["type"] != "pitch_vc" or item.get("action")]
        pitches = [item for item in items if item["type"] == "pitch_vc"]
        for item in pitches:
            error = ActionExecutor(self.ctx.e).pitch_prerequisite_error(
                eval_tick, int(agent_id),
                {key: value for key, value in item["action"].items() if key != "variant"})
            item.update(enabled=error is None, available=error is None)
            if error is not None:
                item["disabled_reason"] = error["reason"]
        if generic_pitch and not pitches:
            items.append({"type": "pitch_vc", "label": "Pitch my company to VC",
                          "fields": [], "enabled": False, "available": False,
                          "disabled_reason": "startup action must copy a current supplied action exactly"})
    for item in items:
        item.setdefault("variant", "default")
        spec = action_spec(str(item["type"]))
        if spec is not None:
            item["category"] = spec["category"]
            item["channel"] = spec["channel"]
        empty_required_select = any(
            field.get("kind") == "select" and field.get("required", True)
            and not field.get("options") for field in item.get("fields", []))
        item["enabled"] = bool(item.get("enabled", True)) and not empty_required_select
        if empty_required_select:
            item["disabled_reason"] = "No valid options are currently available"
    return items
