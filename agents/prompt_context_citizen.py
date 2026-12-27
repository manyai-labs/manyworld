"""Citizen, living-civilization, legal-work, entrepreneurship, and insurance context views."""
from __future__ import annotations

from typing import Optional

from engine.legal import DECISION_ROLES
from engine.semantics import DISTRESS_CREDIT_GROWTH_SEMANTICS_VERSION
from engine.store import load_json
from engine.types import positive_integer_id
from llm.decision_config import POLICY_VERSION_V3, POLICY_VERSION_V4
from .prompt_constants import (
    DEFAULT_ENTREPRENEURSHIP_SECTORS,
    _OPERATIONAL_EVENT_KINDS_SORTED,
    _seed,
)




class _PromptCitizenContextMixin:
    def _citizen_context(self, a, tick: int, *,
                         recovery_settings_at_tick: dict | None = None,
                         retrieve_memories: bool = True, read_only: bool = False) -> dict:
        if recovery_settings_at_tick is None:
            recovery_settings_at_tick = self._active_recovery_settings(tick)
        agent_id = int(a["id"])
        ws = self._ws(tick, agent_id=agent_id)
        if ws is not None:
            checking = ws.agent_checking_account(
                a, local_currency_action_surfaces=self.local_currency_action_surfaces
            )
            cash = int(checking["balance_cents"]) if checking else 0
            bank_id = int(checking["bank_id"]) if checking and checking["bank_id"] is not None else None
            currency_code = str(checking["currency_code"] or "USD") if checking else "USD"
            savings_balance = (
                ws.agent_savings_balance(a) if self.engine_semantics_version >= 7 else 0
            )
            debt = ws.agent_debt.get(agent_id, 0)
            emp = ws.active_employment_by_agent.get(agent_id)
            shares = dict(ws.agent_shares.get(agent_id, {}))
            insured = agent_id in ws.insured_agent_ids
            net_worth = ws.agent_net_worth(agent_id)
            policy_rate = ws.policy_rate_bps()
        else:
            if self.local_currency_action_surfaces:
                checking = self.store.query_one(
                    "SELECT ac.* FROM agents ag JOIN accounts ac ON ac.id=ag.checking_account_id "
                    "WHERE ag.id=? AND ac.owner_type='agent' AND ac.owner_id=?",
                    (agent_id, agent_id))
                if checking is None:
                    checking = self.store.query_one(
                        "SELECT * FROM accounts WHERE owner_type='agent' AND owner_id=? "
                        "AND kind='checking' ORDER BY id LIMIT 1", (agent_id,))
            else:
                checking = self.store.query_one(
                    "SELECT * FROM accounts WHERE owner_type='agent' AND owner_id=? AND kind='checking' "
                    "ORDER BY balance_cents DESC LIMIT 1", (agent_id,))
            cash = int(checking["balance_cents"]) if checking else 0
            bank_id = int(checking["bank_id"]) if checking and checking["bank_id"] is not None else None
            currency_code = str(checking["currency_code"] or "USD") if checking else "USD"
            savings_balance = 0
            if self.engine_semantics_version >= 7:
                savings_balance = int(self.store.scalar(
                    "SELECT ac.balance_cents FROM agents ag JOIN accounts ac "
                    "ON ac.id=ag.savings_account_id WHERE ag.id=? "
                    "AND ac.owner_type='agent' AND ac.owner_id=ag.id AND ac.kind='savings'",
                    (agent_id,), default=0) or 0)
            debt = int(self.store.scalar(
                "SELECT COALESCE(SUM(outstanding_cents),0) FROM loans "
                "WHERE borrower_type='agent' AND borrower_id=? AND status='active'", (agent_id,), default=0))
            emp = self.store.query_one(
                "SELECT * FROM employments WHERE agent_id=? AND status='active' LIMIT 1", (agent_id,))
            shares = {str(r["firm_id"]): int(r["qty"]) for r in self.store.query(
                "SELECT firm_id, qty FROM shares WHERE holder_type='agent' AND holder_id=?", (agent_id,))}
            insured = self.store.query_one(
                "SELECT 1 FROM insurance_policies WHERE agent_id=? AND status='active'",
                (agent_id,)) is not None
            net_worth = self.e.ledger.net_worth_agent(agent_id)
            policy_rate = self.e.policy_rate_bps()
        listed_firms = self._listed_firms(
            tick, currency_code if self.local_currency_action_surfaces else None)
        beliefs = self.mem.get_beliefs(agent_id, tick=tick)

        cadence = self._parse_cadence(a["cadence_json"])
        portfolio_every = int(cadence.get("portfolio", 7))
        portfolio_day = (tick % max(1, portfolio_every)) == (agent_id % max(1, portfolio_every))
        price_discovery_day = self.engine_semantics_version >= 7 and any(
            firm.get("last_price") is None
            and int(shares.get(str(firm["firm_id"]), 0)) > 0
            for firm in listed_firms)
        portfolio_day = portfolio_day or price_discovery_day
        career_every = int(cadence.get("career", 30))
        career_day = (tick % max(1, career_every)) == (agent_id % max(1, career_every))
        if self.engine_semantics_version >= 7 and bool(a["retired"]):
            career_day = False

        heard = self._heard(agent_id, tick)
        mem_query_text: str | None = None
        mem_query_entities = self._query_entities(bank_id)
        if (
            retrieve_memories
            and self.engine_semantics_version >= 30
            and bool(getattr(self.mem, "embeddings_cfg", {}).get("enabled", False))
        ):
            q_parts = [str(a["occupation"] or ""), str(a["health"] or "")]
            q_parts.extend(str(e) for e in mem_query_entities)
            for item in heard[:3]:
                if isinstance(item, dict):
                    q_parts.append(str(item.get("headline") or item.get("text") or "")[:120])
                elif isinstance(item, str):
                    q_parts.append(item[:120])
            mem_query_text = " ".join(p for p in q_parts if p).strip() or "citizen decision"
        # Catalogs need action terms, not a simulated act of remembering.
        memories = (self.mem.retrieve(agent_id, tick, k=6,
                    query_entities=mem_query_entities,
                    query_text=mem_query_text,
                    mark_access=not read_only,
                    texts_only=True) if retrieve_memories else [])

        goods_offers = self._goods_offers(
            currency_code if self.local_currency_action_surfaces else None)
        state = {"checking_balance": cash, "bank_id": bank_id, "debt": debt,
                 "employed": emp is not None, "wage": int(emp["wage_cents"]) if emp else 0,
                 "net_worth": net_worth, "shares": shares}
        if self.engine_semantics_version >= 7:
            state["savings_balance"] = savings_balance
        if self.local_currency_action_surfaces:
            state["currency_code"] = currency_code
        context = {
            "tick": tick,
            "purpose": "decision",
            "rng_seed": _seed(agent_id, tick),
            "run_threshold": float(self.config.get("behavior", {}).get("run_threshold", 0.35)),
            "insured": insured,
            "insurance_offer": self._insurance_offer(
                currency_code if self.local_currency_action_surfaces else None),
            "agent": {"id": agent_id, "name": a["name"], "age": int(a["age"]),
                      "occupation": a["occupation"], "role": a["role"], "health": a["health"],
                      "retired": bool(a["retired"]), "dependents": int(a["dependents"]),
                      "risk_tolerance": float(a["risk_tolerance"] or 0.5),
                      "political_lean": float(a["political_lean"] or 0.0)},
            "state": state,
            "beliefs": beliefs,
            "prices": goods_offers,
            "jobs": ([] if self.engine_semantics_version >= 7 and bool(a["retired"])
                     else self._open_jobs(
                         currency_code if self.local_currency_action_surfaces else None,
                         applicant_agent_id=agent_id)),
            "listed_firms": listed_firms,
            "banks": self._bank_views(
                self.citizen_bank_visibility,
                currency_code=currency_code if self.local_currency_action_surfaces else None),
            "news": self._news_for(a, tick),
            "heard": heard,
            "memories": memories,
            "policy_rate_bps": policy_rate,
            "metrics": self._metrics_snapshot(tick),
            "portfolio_day": portfolio_day,
            "career_day": career_day,
        }
        policy = self.config.get("llm", {}).get("decision_policy") or {}
        if policy.get("version") in {POLICY_VERSION_V3, POLICY_VERSION_V4}:
            # Own active applications only, bounded to the already visible jobs.
            # Historical policies keep their original observation hashes.
            visible_jobs = [job["job_id"] for job in context["jobs"]]
            if not visible_jobs:
                context["pending_job_ids"] = []
            elif ws is not None:
                pending = ws.pending_applications_by_agent.get(agent_id)
                context["pending_job_ids"] = (
                    sorted(jid for jid in set(visible_jobs) if jid in pending)
                    if pending else []
                )
            else:
                marks = ",".join("?" for _ in visible_jobs)
                context["pending_job_ids"] = [int(row["job_id"]) for row in self.store.query(
                    "SELECT DISTINCT job_id FROM applications WHERE agent_id=? "
                    "AND state IN ('pending','negotiating') "
                    f"AND job_id IN ({marks}) ORDER BY job_id",
                    (agent_id, *visible_jobs))]
        if recovery_settings_at_tick is not None:
            context["supply_recovery"] = {"active": True}
        if self.engine_semantics_version >= 7:
            context["savings_balance"] = savings_balance
            context["actor_price_discovery_enabled"] = True
            context["retirement_drawdown_target_cents"] = max(0, int(
                self.config.get("lifecycle", {}).get(
                    "retirement_liquidity_target_cents", 100_000)))
        if (
            self.inventory_aware_shopping
            or (
                self.inventory_aware_shopping_activation_tick is not None
                and tick >= self.inventory_aware_shopping_activation_tick
            )
        ):
            context["inventory_aware_shopping_enabled"] = True
            region_id = (
                int(a["region_id"])
                if self.local_currency_action_surfaces
                and a["region_id"] is not None
                else None
            )
            shoppers = (
                self._decision_shoppers_by_region.get(region_id, 0)
                if self._decision_cohort_tick == tick
                else 0
            )
            if shoppers <= 0:
                # Staff seats can use ordinary consumption policies too. Keep
                # the historical citizen-only denominator unless opted in.
                kind_filter = (
                    "kind IN ('citizen','staff')"
                    if "staff" in self.inventory_shopper_kinds
                    else "kind='citizen'"
                )
                if region_id is None:
                    shoppers = int(self.store.scalar(
                        f"SELECT COUNT(*) FROM agents WHERE {kind_filter} "
                        "AND alive=1 AND health<>'critical'", default=1))
                else:
                    shoppers = int(self.store.scalar(
                        f"SELECT COUNT(*) FROM agents WHERE {kind_filter} "
                        "AND alive=1 AND health<>'critical' AND region_id=?",
                        (region_id,), default=1))
            total_stock = sum(
                max(0, int(offer.get("inventory", 0)))
                for offer in goods_offers)
            # Independent seller choices share one snapshot. Optional headroom
            # bounds proposed quantities; it never reserves or mutates stock.
            guided_stock = (
                total_stock * (10_000 - self.inventory_aware_shopping_reserve_bps)
                // 10_000)
            context["shopping_qty_cap"] = max(
                1, min(8, guided_stock // max(1, shoppers)))
        behavior = self.config.get("behavior", {})
        job_application_tick = behavior.get(
            "job_application_aware_activation_tick")
        if (
            bool(behavior.get("job_application_aware", False))
            or (
                job_application_tick is not None
                and tick >= int(job_application_tick)
            )
        ):
            context["job_application_aware_enabled"] = True
        if self.engine_semantics_version >= 6:
            context["labor_negotiation_enabled"] = True
            context["incoming_job_offers"] = (
                [] if self.engine_semantics_version >= 7 and bool(a["retired"])
                else self._incoming_job_offers(agent_id))
            context["ipo_offerings"] = self._ipo_offerings(
                currency_code if self.local_currency_action_surfaces else None)
        if self.engine_semantics_version >= 7 and self.e.legal.enabled:
            legal_work = self._legal_work(a, tick)
            if legal_work["eligible_actions"]:
                context["legal_work"] = legal_work
        return context

    def _living_civilization_context(self, agent_row, tick: int) -> dict:
        """Read-only deterministic summary of Semantics 29 Living Civilization opportunities."""
        from engine.education import UNIVERSITY_MAJORS
        from engine.urban_development import LIVING_CIV_CATALOG

        aid = int(agent_row["id"])
        region_id = int(agent_row["region_id"] or 1)
        role = str(agent_row["role"] or "")
        occ = str(agent_row["occupation"] or "").lower()

        life_plan = self.e.life_plans.get(aid)
        compact_plan = (
            {
                "career_goal": life_plan["career_goal"],
                "education_target_major": life_plan["education_target_major"],
                "civic_priority": life_plan["civic_priority"],
                "savings_target_bps": life_plan["savings_target_bps"],
                "autopilot_enabled": bool(life_plan["autopilot_enabled"]),
                "updated_tick": life_plan["updated_tick"],
            }
            if life_plan is not None
            else None
        )

        # Open urban parcels in the citizen's region + S29 templates.
        parcel_limit = 12 if self.engine_semantics_version >= DISTRESS_CREDIT_GROWTH_SEMANTICS_VERSION else 4
        open_parcels = [
            {
                "parcel_id": int(r["id"]),
                "zone_key": str(r["zone_key"]),
                "x": round(float(r["x"]), 3),
                "y": round(float(r["y"]), 3),
            }
            for r in self.store.query(
                "SELECT id, zone_key, x, y FROM urban_parcels "
                "WHERE region_id=? AND owner_firm_id IS NULL AND blocked=0 ORDER BY id LIMIT ?",
                (region_id, parcel_limit),
            )
        ] if self.e.urban.enabled else []
        urban_templates = [
            {
                "template_key": str(spec["template_key"]),
                "cost_cents": int(spec["cost_cents"]),
                "capacity": int(spec["capacity"]),
                "zone_key": str(spec["zone_key"]),
            }
            for spec in LIVING_CIV_CATALOG
        ] if self.e.urban.enabled else []

        # Open universities & degree majors.
        universities = [
            {
                "program_id": int(r["id"]),
                "school_key": str(r["school_key"]),
                "curriculum_key": str(r["curriculum_key"]),
                "seats": int(r["seats"]),
                "fee_per_session_cents": int(r["fee_per_session_cents"]),
            }
            for r in self.store.query(
                "SELECT p.id, s.school_key, c.curriculum_key, p.seats, p.fee_per_session_cents "
                "FROM education_programs p "
                "JOIN education_schools s ON s.id=p.school_id "
                "JOIN education_curricula c ON c.id=p.curriculum_id "
                "WHERE s.closed_tick IS NULL ORDER BY p.id LIMIT 5"
            )
        ] if self.e.education.enabled else []

        # Chartered cities and effective charter/corridor costs.
        cities = [
            {
                "region_id": int(r["id"]),
                "region_key": str(r["region_key"]),
                "name": str(r["name"]),
                "x": round(float(r["x"] or 0.0), 3),
                "y": round(float(r["y"] or 0.0), 3),
            }
            for r in self.store.query("SELECT id, region_key, name, x, y FROM regions ORDER BY id LIMIT 8")
        ]
        charter_cost = self.e.regions._effective_policy_cost_cents(
            "city_charter_cost_cents", self.e.regions.city_charter_cost_cents
        )
        corridor_cost = self.e.regions._effective_policy_cost_cents(
            "corridor_cost_cents", self.e.regions.corridor_cost_cents
        )

        # Open legal matters where this citizen can convene conduct_trial.
        is_legal_actor = role in DECISION_ROLES or occ == "lawyer" or role == "lawyer"
        if is_legal_actor:
            trial_rows = self.store.query(
                "SELECT id, claim_type, status FROM legal_matters "
                "WHERE status IN ('filed','hearing','settlement_offered') ORDER BY id LIMIT 5"
            )
        else:
            trial_rows = self.store.query(
                "SELECT id, claim_type, status FROM legal_matters "
                "WHERE status IN ('filed','hearing','settlement_offered') "
                "AND ((claimant_type='agent' AND claimant_id=?) OR (respondent_type='agent' AND respondent_id=?)) "
                "ORDER BY id LIMIT 5",
                (aid, aid),
            )
        open_trials = [
            {"matter_id": int(r["id"]), "claim_type": str(r["claim_type"]), "status": str(r["status"])}
            for r in trial_rows
        ]

        # Recent public events usable as source_event_ids for publish_article + outlets.
        # Exclude operational/control-plane audit markers (kept in sync with
        # world.replay_verify.IGNORED_EVENT_KINDS without an upward package import)
        # so live recovery events never leak into prompts or break strict replay.
        excluded_kinds = _OPERATIONAL_EVENT_KINDS_SORTED
        excluded_placeholders = ",".join("?" for _ in excluded_kinds)
        recent_events = [
            {"event_id": int(r["id"]), "tick": int(r["tick"]), "kind": str(r["kind"])}
            for r in self.store.query(
                f"SELECT id, tick, kind FROM events WHERE tick<=? "
                f"AND kind NOT IN ({excluded_placeholders}) ORDER BY id DESC LIMIT 5",
                (tick, *excluded_kinds),
            )
        ]
        configured_outlets = list(
            self.config.get("outlets")
            or [
                {"id": 1, "name": "The Daily Ledger"},
                {"id": 2, "name": "Market Wire"},
                {"id": 3, "name": "Civic Chronicle"},
            ]
        )
        outlets = [
            {"outlet_id": int(o["id"]), "name": str(o.get("name", f"Outlet {o['id']}"))}
            for o in configured_outlets[:4]
            if isinstance(o, dict) and o.get("id") is not None
        ]

        # Political office, parties, policy rules, and citizen's open promises.
        leg = self.store.query_one(
            "SELECT id, chamber, seat_number FROM legislators WHERE agent_id=? AND active=1 LIMIT 1",
            (aid,),
        )
        parties = [
            {"party_id": int(r["id"]), "name": str(r["name"])}
            for r in self.store.query("SELECT id, name FROM political_parties ORDER BY id LIMIT 4")
        ] if self.e.politics.enabled else []
        promises = [
            {
                "promise_key": str(r["promise_key"]),
                "target_rule": str(r["target_rule"]),
                "direction": str(r["direction"]),
                "status": str(r["status"]),
            }
            for r in self.store.query(
                "SELECT promise_key, target_rule, direction, status FROM political_promises "
                "WHERE agent_id=? ORDER BY id DESC LIMIT 4",
                (aid,),
            )
        ]

        payload = {
            "life_plan": compact_plan,
            "urban": {"open_parcels": open_parcels, "templates": urban_templates},
            "universities": {"open_programs": universities, "majors": sorted(UNIVERSITY_MAJORS)},
            "cities": {
                "regions": cities,
                "charter_cost_cents": charter_cost,
                "corridor_cost_cents": corridor_cost,
                **(
                    {
                        "corridors": [
                            {
                                "origin_region_id": int(r["origin_region_id"]),
                                "destination_region_id": int(r["destination_region_id"]),
                            }
                            for r in self.store.query(
                                "SELECT origin_region_id, destination_region_id FROM city_corridors "
                                "WHERE status='active' ORDER BY id"
                            )
                        ]
                    }
                    if self.engine_semantics_version >= DISTRESS_CREDIT_GROWTH_SEMANTICS_VERSION
                    and self.store.scalar(
                        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='city_corridors'"
                    )
                    else {}
                ),
            },
            "open_trials": open_trials,
            "press": {"recent_source_events": recent_events, "outlets": outlets},
            "politics": {
                "is_legislator": leg is not None,
                "chamber": str(leg["chamber"]) if leg is not None else None,
                "parties": parties,
                "policy_rules": sorted(self.e.politics._allowed_policy_rules()) if self.e.politics.enabled else [],
                "my_promises": promises,
            },
        }
        if self.engine_semantics_version >= DISTRESS_CREDIT_GROWTH_SEMANTICS_VERSION:
            profile = self.e.credit_bureau.get_profile(aid) if hasattr(self.e, "credit_bureau") else None
            if profile is not None:
                can_file, _reason = self.e.credit_bureau.can_file_bankruptcy(tick, aid)
                payload["credit_profile"] = {
                    "credit_score": int(profile["credit_score"]),
                    "shelter_status": str(profile["shelter_status"]),
                    "rent_arrears_cents": int(profile["rent_arrears_cents"]),
                    "arrears_ticks": int(profile["arrears_ticks"]),
                    "bankruptcy_count": int(profile["bankruptcy_count"]),
                    "eviction_count": int(profile["eviction_count"]),
                    "bankruptcy_cooldown_until_tick": int(profile["bankruptcy_cooldown_until_tick"]),
                    "can_file_bankruptcy": bool(can_file),
                }
            if hasattr(self.e, "distress"):
                payload["bankrupt_auctions"] = self.e.distress.open_auctions(
                    region_id=region_id, limit=6
                )
            if hasattr(self.e, "city_growth"):
                payload["city_pressures"] = self.e.city_growth.latest_pressures(
                    region_id=region_id
                )
        return payload

    def _legal_work(self, a, tick: int) -> dict:
        """Expose unresolved, actor-authorized legal work from durable events."""
        agent_id = int(a["id"])
        ws = self._ws(tick, agent_id=agent_id)
        if ws is not None and ws.wage_missed_hydrated and self.engine_semantics_version < 20:
            missed = ws.unfiled_wage_missed_by_agent.get(agent_id)
        else:
            wage_scope_filter = ""
            if self.engine_semantics_version >= 20:
                wage_scope_filter = (
                    "AND NOT EXISTS (SELECT 1 FROM legal_wage_scopes s JOIN legal_matters m ON m.id=s.matter_id "
                    "WHERE s.claim_id=CAST(json_extract(e.payload_json,'$.claim_id') AS INTEGER) "
                    "AND m.status NOT IN ('decided','dismissed','settled')) "
                    "AND (SELECT COALESCE(SUM(earned_cents),0) FROM wage_accruals wa "
                    "WHERE wa.claim_id=CAST(json_extract(e.payload_json,'$.claim_id') AS INTEGER) "
                    "AND wa.id<=CAST(json_extract(e.payload_json,'$.through_accrual_id') AS INTEGER)) > "
                    "(SELECT c.paid_cents+c.written_off_cents+COALESCE((SELECT SUM(n.removed_cents) "
                    "FROM wage_claim_novations n WHERE n.claim_id=c.id),0) FROM wage_claims c "
                    "WHERE c.id=CAST(json_extract(e.payload_json,'$.claim_id') AS INTEGER)) "
                )
            missed = self.store.query_one(
                "SELECT e.id,e.payload_json FROM events e "
                "WHERE e.kind='wage_missed' "
                "AND CAST(json_extract(e.payload_json,'$.agent_id') AS INTEGER)=? "
                "AND NOT EXISTS (SELECT 1 FROM legal_matters m "
                "WHERE CAST(json_extract(m.metadata_json,'$.source_event_id') AS INTEGER)=e.id) "
                f"{wage_scope_filter}ORDER BY e.id LIMIT 1", (agent_id,))
        if not missed:
            return {"eligible_actions": [],
                    "rule": "copy at most one supplied action exactly"}
        payload = load_json(missed["payload_json"], {}) or {}
        firm_id = positive_integer_id(payload.get("firm_id"))
        employment_id = positive_integer_id(payload.get("employment_id"))
        missed_amount = positive_integer_id(
            payload.get("wage_cents", payload.get("amount_cents")))
        employment = None
        if firm_id is not None and employment_id is not None:
            employment = self.store.query_one(
                "SELECT wage_cents FROM employments "
                "WHERE id=? AND agent_id=? AND firm_id=?",
                (employment_id, agent_id, firm_id),
            )
        if firm_id is not None and missed_amount is None and employment is None:
            # Legacy wage_missed events did not identify the employment or
            # amount. Preserve their prior best-effort lookup as a fallback.
            employment = self.store.query_one(
                "SELECT wage_cents FROM employments WHERE agent_id=? AND firm_id=? "
                "ORDER BY id DESC LIMIT 1", (agent_id, firm_id))
        remedy_amount = (
            missed_amount
            if missed_amount is not None
            else positive_integer_id(employment["wage_cents"])
            if employment is not None
            else None
        )
        counsel_query = (
            "SELECT id FROM agents WHERE alive=1 "
            "AND (role='lawyer' OR lower(occupation)='lawyer') "
            "ORDER BY CASE WHEN role='lawyer' THEN 0 ELSE 1 END,pinned_core DESC,id")
        counsel = self.store.query_one(counsel_query + " LIMIT 1")
        if firm_id is None or remedy_amount is None or not counsel:
            return {"eligible_actions": [],
                    "rule": "copy at most one supplied action exactly"}
        event_id = int(missed["id"])
        action = {
            "type": "file_claim",
            "matter_type": "labor",
            "venue": "Northstar Labor Tribunal",
            "claimant": {"type": "agent", "id": agent_id},
            "respondent": {"type": "firm", "id": firm_id},
            "claim_type": "unpaid_wages",
            "counsel_agent_id": int(counsel["id"]),
            "requested_remedy": {
                "type": "damages", "amount_cents": remedy_amount,
            },
            "metadata": {"source_event_id": event_id,
                         "evidence_event_ids": [event_id]},
        }
        if self.engine_semantics_version >= 20:
            from engine.estates import EstateError
            try:
                scopes = self.e.wage_awards.preview(tick, agent_id, firm_id, [{
                    "claim_id": payload.get("claim_id"), "through_accrual_id": payload.get("through_accrual_id")}])
            except EstateError:
                return {"eligible_actions": [], "rule": "copy at most one supplied action exactly"}
            action["requested_remedy"].update(
                amount_cents=sum(s["end_cents"] - s["start_cents"] for s in scopes),
                currency_code=scopes[0]["currency_code"],
                wage_scopes=[{"claim_id": s["claim_id"], "through_accrual_id": s["through_accrual_id"]} for s in scopes])
        return {"eligible_actions": [action],
                "rule": "copy at most one supplied action exactly"}

    def _entrepreneurship_opportunity(
        self, agent_row, tick: int, context: dict, *, candidate_sector: str | None = None,
    ) -> Optional[dict]:
        """Return one deterministic, fully bounded native incorporation option."""
        settings = self.config.get("entrepreneurship", {})
        if not bool(settings.get("enabled", False)):
            return None
        activation_tick = max(0, int(settings.get("activation_tick", 0)))
        if tick < activation_tick:
            return None
        if (not bool(agent_row["alive"]) or str(agent_row["health"]) != "healthy"
                or bool(agent_row["retired"])):
            return None
        minimum_age = max(18, int(settings.get("minimum_age", 21)))
        risk_floor = max(0.0, min(1.0, float(
            settings.get("minimum_risk_tolerance", 0.65))))
        employed = bool(context.get("state", {}).get("employed"))
        allow_employed = bool(
            settings.get("allow_employed_applicants", False))
        if (int(agent_row["age"]) < minimum_age
                or float(agent_row["risk_tolerance"] or 0.5) < risk_floor
                or (employed and not allow_employed)):
            return None
        if self.store.query_one(
                "SELECT 1 FROM firms WHERE founder_agent_id=? AND status<>'bankrupt' LIMIT 1",
                (int(agent_row["id"]),)):
            return None
        civic_permits = (
            self.engine_semantics_version >= 12
            and self.e.city.enabled
            and self.e.city.permits_required
        )
        if civic_permits and (
            self.e.city.active_authorization(int(agent_row["id"]), tick) is not None
            or self.store.query_one(
                "SELECT 1 FROM service_cases WHERE applicant_agent_id=? "
                "AND status IN "
                "('applied','appointment_scheduled','submitted','under_review') "
                "LIMIT 1",
                (int(agent_row["id"]),),
            )
        ):
            return None

        arrived_tick = int(agent_row["arrived_tick"] or 0)
        if bool(settings.get("new_arrivals_only", True)) and arrived_tick <= 0:
            return None
        minimum_wait = max(0, int(settings.get("minimum_ticks_after_arrival", 1)))
        # Unemployed citizens are guaranteed a scheduler wake on their ID
        # parity. Align the first review to that parity so a 30-tick review
        # cadence cannot permanently miss every actual decision turn.
        review_interval = max(1, int(settings.get("review_interval_ticks", 30)))
        if review_interval % 2:
            review_interval += 1
        if activation_tick:
            # Spread an established population across the full review interval
            # instead of waking one large parity cohort on the activation day.
            first_review_tick = max(arrived_tick, activation_tick) + minimum_wait
            first_review_tick += (
                int(agent_row["id"]) - first_review_tick
            ) % review_interval
        else:
            # Preserve legacy scheduling for genesis and historical configs.
            first_review_tick = arrived_tick + minimum_wait
            first_review_tick += (int(agent_row["id"]) - first_review_tick) % 2
        elapsed = tick - first_review_tick
        if elapsed < 0 or elapsed % review_interval != 0:
            return None

        cash = max(0, int(context.get("state", {}).get("checking_balance", 0)))
        minimum_capital = max(
            1, int(settings.get("minimum_opening_capital_cents", 100_000)))
        personal_reserve = max(
            0, int(settings.get("personal_reserve_cents", 100_000)))
        permit_fee = self.e.city.application_fee_cents if civic_permits else 0
        affordable = max(0, cash - personal_reserve - permit_fee)
        if affordable < minimum_capital:
            return None
        share_bps = max(1, min(
            10_000, int(settings.get("opening_capital_share_bps", 3_500))))
        maximum_capital = max(minimum_capital, int(
            settings.get("maximum_opening_capital_cents", affordable)))
        opening_capital = min(
            affordable, maximum_capital,
            max(minimum_capital, (cash * share_bps) // 10_000),
        )
        if opening_capital < minimum_capital:
            return None

        region_id = (int(agent_row["region_id"])
                     if agent_row["region_id"] is not None else None)
        lawyer_query = (
            "SELECT id,name,region_id FROM agents WHERE alive=1 "
            "AND lower(COALESCE(occupation,''))='lawyer' ")
        lawyer_query += ("ORDER BY id" if region_id is None
                         else "ORDER BY CASE WHEN region_id=? THEN 0 ELSE 1 END,id")
        lawyer_params = () if region_id is None else (region_id,)
        lawyer = self.store.query_one(lawyer_query + " LIMIT 1", lawyer_params)
        if lawyer is None:
            return None

        configured = settings.get("eligible_sectors", DEFAULT_ENTREPRENEURSHIP_SECTORS)
        if not isinstance(configured, list):
            configured = list(DEFAULT_ENTREPRENEURSHIP_SECTORS)
        sectors = [str(item).strip().lower()[:40] for item in configured
                   if str(item).strip()]
        region_name = "the local market"
        if region_id is not None:
            region = self.store.query_one(
                "SELECT name,specialization_json FROM regions WHERE id=?", (region_id,))
            if region is not None:
                region_name = str(region["name"])
                specialization = load_json(region["specialization_json"], []) or []
                preferred = [str(item).strip().lower()[:40] for item in specialization
                             if str(item).strip()]
                sectors = preferred + sectors
        sectors = list(dict.fromkeys(sectors)) or list(DEFAULT_ENTREPRENEURSHIP_SECTORS)

        low_inventory = max(0, int(settings.get("stockout_inventory_threshold", 2)))
        active_rows = self.store.query(
            "SELECT lower(sector) AS sector,COUNT(*) AS competitors,"
            "COALESCE(SUM(inventory),0) AS inventory,"
            "COALESCE(SUM(CASE WHEN inventory<=? THEN 1 ELSE 0 END),0) AS low_stock_firms "
            "FROM firms WHERE status IN ('private','listed') "
            "AND (? IS NULL OR region_id=?) GROUP BY lower(sector)",
            (low_inventory, region_id, region_id))
        market = {str(row["sector"]): {
            "competitors": int(row["competitors"]),
            "inventory": int(row["inventory"]),
            "low_stock_firms": int(row["low_stock_firms"]),
            "recent_sales": 0,
        } for row in active_rows}
        lookback = max(1, int(settings.get("sales_lookback_ticks", 30)))
        sales_rows = self.store.query(
            "SELECT lower(f.sector) AS sector,COUNT(e.id) AS recent_sales "
            "FROM events e JOIN firms f "
            "ON f.id=CAST(json_extract(e.payload_json,'$.firm_id') AS INTEGER) "
            "WHERE e.kind='goods_sale' AND e.tick BETWEEN ? AND ? "
            "AND (? IS NULL OR f.region_id=?) GROUP BY lower(f.sector)",
            (max(0, tick - lookback + 1), tick, region_id, region_id))
        for row in sales_rows:
            facts = market.setdefault(str(row["sector"]), {
                "competitors": 0, "inventory": 0, "low_stock_firms": 0,
                "recent_sales": 0})
            facts["recent_sales"] = int(row["recent_sales"])
        maximum_competitors = max(
            0, int(settings.get("maximum_active_competitors", 3)))
        candidates = []
        for sector in sectors:
            facts = dict(market.get(sector, {
                "competitors": 0, "inventory": 0, "low_stock_firms": 0,
                "recent_sales": 0}))
            if (facts["competitors"] == 0
                    or (facts["competitors"] <= maximum_competitors
                        and (facts["recent_sales"] > 0
                             or facts["low_stock_firms"] > 0))):
                candidates.append((sector, facts))
        if candidate_sector is not None:
            candidates = [item for item in candidates if item[0] == candidate_sector]
        if not candidates:
            return None
        sector, facts = min(
            candidates,
            key=lambda item: (item[1]["competitors"],
                              -item[1]["low_stock_firms"],
                              -item[1]["recent_sales"], item[0]))
        facts["sales_lookback_ticks"] = lookback
        facts["region_id"] = region_id
        facts["region_name"] = region_name

        agent_id = int(agent_row["id"])
        surname = str(agent_row["name"] or "Founder").split()[-1]
        company_name = f"{surname} {sector.title()} {agent_id}"[:60]
        business_idea = {
            "mission": f"Build dependable {sector} capacity for customers in {region_name}.",
            "customer_problem": (
                f"Customers face limited {sector} supply: {facts['competitors']} active "
                f"competitors, {facts['low_stock_firms']} low-stock firms, and "
                f"{facts['recent_sales']} recent sales in the measured window."),
            "offering": f"Reliable locally delivered {sector} products",
        }
        action = {
            "type": (
                "apply_business_permit"
                if civic_permits else "found_company"
            ),
            "name": company_name,
            "sector": sector,
            "lawyer_agent_id": int(lawyer["id"]),
            "opening_capital": opening_capital,
            "business_idea": business_idea,
        }
        return {
            "review_tick": tick,
            "market": facts,
            "capital": {
                "cash_cents": cash,
                "personal_reserve_cents": personal_reserve,
                "permit_fee_cents": permit_fee,
                "affordable_capital_cents": affordable,
                "opening_capital_cents": opening_capital,
            },
            "lawyer": {"agent_id": int(lawyer["id"]), "name": lawyer["name"]},
            "traits": {"age": int(agent_row["age"]),
                       "risk_tolerance": float(agent_row["risk_tolerance"] or 0.5)},
            "business_idea": business_idea,
            "action": action,
        }

    def _insurance_offer(self, currency_code: str | None = None) -> Optional[dict]:
        ws = self._ws()
        if ws is not None:
            return ws.insurance_offer(self.e.lifecycle.h, currency_code)
        currency_clause = " AND currency_code=?" if currency_code is not None else ""
        params = (currency_code,) if currency_code is not None else ()
        insurer = self.store.query_one(
            "SELECT id, name FROM firms WHERE sector='insurance' AND status<>'bankrupt' "
            f"{currency_clause} ORDER BY id LIMIT 1", params)
        if not insurer:
            return None
        h = self.e.lifecycle.h
        return {"insurer_firm_id": int(insurer["id"]), "insurer": insurer["name"],
                "premium": int(h["premium_cents"]), "coverage_bps": int(h["coverage_bps"]),
                "interval_ticks": int(h["premium_interval_ticks"])}
