"""Communication-goal, startup/M&A, VC, lawyer, and central-banker context views."""
from __future__ import annotations

from typing import Optional

from engine.semantics import FIRM_FINANCE_SEMANTICS_VERSION
from engine.store import load_json
from engine.types import positive_integer_id
from .prompt_constants import (
    INSTITUTIONAL_DECISION_ROLES,
    NON_GOODS_FIRM_SECTORS,
    _seed,
)




class _PromptRoleContextMixin:
    def _goal_driven_communication_action(
        self, context: dict, agent_row, tick: int, directory: list[dict],
    ) -> dict | None:
        """Build one bounded optional communication action from agent-visible facts."""
        communication = self.config.get("communications", {})
        if not bool(communication.get("autonomous_scripted_enabled", True)):
            return None
        purpose = str(context.get("purpose") or "decision")
        reply = next(
            (
                item for item in reversed(context.get("authorized_inbox", []))
                if bool(item.get("can_reply"))
            ),
            None,
        )
        if reply is not None:
            if purpose == "founder":
                body = (
                    "Thanks for the update. I will weigh it against my firm's operating "
                    "and growth goals before deciding what to do.")
            elif bool(context.get("career_day")):
                body = (
                    "Thanks for the update. I am reviewing my employment options and will "
                    "consider it in that decision.")
            else:
                body = (
                    "Thanks for the update. I will consider it alongside my current work "
                    "and household priorities.")
            return {
                "type": "reply_message",
                "parent_message_id": int(reply["message_id"]),
                "body": body,
            }
        if not directory:
            return None
        cadence = max(
            1, min(365, int(communication.get("autonomous_cadence_ticks", 7))))
        agent_id = int(agent_row["id"])
        if tick % cadence != agent_id % cadence:
            return None
        recipient_id = int(directory[0]["agent_id"])
        if purpose == "founder":
            subject = "Operations coordination"
            sector = str(
                (context.get("my_firm") or {}).get("sector") or ""
            ).strip().lower()
            if (
                self._service_sector_prompts_active()
                and sector in NON_GOODS_FIRM_SECTORS
            ):
                body = (
                    "I am reviewing my firm's operations, staffing, and service capacity "
                    "priorities. Do you have relevant demand, supplier, or hiring information?"
                )
            else:
                body = (
                    "I am reviewing my firm's inventory, staffing, and growth priorities. "
                    "Do you have relevant demand, supplier, or hiring information?")
        elif bool(context.get("career_day")):
            subject = "Career coordination"
            body = (
                "I am reviewing my employment options. Do you know of relevant work, "
                "skills, or hiring information?")
        elif purpose in INSTITUTIONAL_DECISION_ROLES or purpose in {
                "central_banker", "credit_officer", "vc_partner", "lawyer"}:
            subject = "Role coordination"
            body = (
                f"I am reviewing my {purpose.replace('_', ' ')} responsibilities. "
                "Please share any relevant facts or concerns you are authorized to discuss.")
        else:
            subject = "Household coordination"
            body = (
                "I am reviewing today's work and spending choices. Do you have relevant "
                "information about jobs, prices, or local conditions?")
        return {
            "type": "send_message",
            "audience": {"kind": "direct", "agent_ids": [recipient_id]},
            "subject": subject,
            "body": body,
        }

    def _add_supplier_warning_policy_input(self, context: dict, agent_row, tick: int) -> None:
        """Attach only the frozen branch-blind policy input to its fixture buyer."""
        policy = self.config.get("communications", {}).get("supplier_warning_policy")
        if not isinstance(policy, dict) or tick != 6:
            return
        try:
            retailer_agent_id = int(policy["retailer_agent_id"])
            supplier_firm_id = int(policy["supplier_firm_id"])
        except (KeyError, TypeError, ValueError) as exc:
            raise ValueError(
                "communications.supplier_warning_policy requires positive retailer_agent_id "
                "and supplier_firm_id") from exc
        if retailer_agent_id <= 0 or supplier_firm_id <= 0:
            raise ValueError(
                "communications.supplier_warning_policy ids must be positive")
        if int(agent_row["id"]) != retailer_agent_id:
            return
        firm = self.store.query_one(
            "SELECT id,inventory,product_json FROM firms WHERE id=? AND status<>'bankrupt'",
            (supplier_firm_id,),
        )
        if firm is None:
            raise ValueError("supplier-warning fixture firm is unavailable")
        product = load_json(firm["product_json"], {}) or {}
        inbox = [
            {
                "sender_role": str(item["sender_role"]),
                "subject": str(item["subject"]),
                "body": str(item["body"]),
                "delivery_tick": int(item["delivery_tick"]),
            }
            for item in context.get("authorized_inbox", [])
        ]
        context["supplier_warning_policy_input"] = {
            "authorized_inbox": inbox,
            "cash_cents": int(context.get("state", {}).get("checking_balance", 0)),
            "firm_id": supplier_firm_id,
            "firm_inventory": int(firm["inventory"]),
            "unit_price_cents": int(product.get("unit_price_cents", 0)),
        }

    def _startup_work(self, a, tick: int, *, firm=None,
                      pending_pitches: list[dict] | None = None,
                      fund_cash: int = 0, fund_currency: str | None = None) -> dict:
        """Return actor-authorized, state-derived startup actions.

        The model or scripted policy may copy one action, but cannot invent a
        firm, term sheet, amount, valuation, or lifecycle transition.
        """
        actor_id = int(a["id"])
        role = a["role"] or ""
        eligible: list[dict] = []
        entrepreneurship = self.config.get("entrepreneurship", {})
        activation_tick = max(0, int(
            entrepreneurship.get("activation_tick", 0)))
        entrepreneurship_active = (
            bool(entrepreneurship.get("enabled", False))
            and tick >= activation_tick
        )

        operating_term = (
            "AND EXISTS (SELECT 1 FROM firms f WHERE f.id=ts.firm_id AND f.status IN ('private','listed')) "
            if self.engine_semantics_version >= FIRM_FINANCE_SEMANTICS_VERSION else "")
        operating_merger = self._operating_merger_filter()
        if role == "vc_partner":
            closeable = self.store.query_one(
                "SELECT ts.id FROM term_sheets ts WHERE ts.investor_agent_id=? "
                "AND ts.status='accepted' AND ts.currency_code=? AND ts.amount_cents<=? "
                "AND EXISTS (SELECT 1 FROM due_diligence_checks dd "
                "WHERE dd.term_sheet_id=ts.id AND dd.status IN ('pass','qualified')) "
                "AND NOT EXISTS (SELECT 1 FROM funding_rounds fr WHERE fr.term_sheet_id=ts.id) "
                + operating_term + "ORDER BY ts.id LIMIT 1",
                (actor_id, str(fund_currency or "USD"), int(fund_cash)))
            if closeable:
                eligible.append({"type": "close_funding_round",
                                 "term_sheet_id": int(closeable["id"])})
            else:
                for pitch in pending_pitches or []:
                    ask = int(pitch.get("ask_cents", 0))
                    traction = (int(pitch.get("revenue_30", 0)) > 0
                                or int(pitch.get("employees", 0)) > 0
                                or bool(pitch.get("native_startup")))
                    affordable = ask > 0 and ask <= int(fund_cash * 0.4) and fund_cash >= ask
                    if not traction or not affordable:
                        continue
                    dilution = min(
                        1.0, ask / max(1, int(pitch.get("firm_cash", 0)) + ask))
                    equity_bps = 1500 + int(1500 * dilution)
                    pre_money = max(1, round(ask * (10000 - equity_bps) / equity_bps))
                    eligible.append({
                        "type": "propose_term_sheet",
                        "firm_id": int(pitch["firm_id"]),
                        "investor_agent_id": actor_id,
                        "instrument_type": "preferred_equity",
                        "amount_cents": ask,
                        "currency_code": str(pitch.get("currency") or fund_currency or "USD"),
                        "pre_money_cents": pre_money,
                        "equity_bps": equity_bps,
                        "liquidation_preference_bps": 10000,
                        "pro_rata": True,
                        "board_seat": False,
                        "metadata": {"pitch_id": int(pitch["pitch_id"]),
                                     "source": "state_derived_pitch"},
                    })
                    break
        elif role == "lawyer":
            sheet = self.store.query_one(
                "SELECT ts.id FROM term_sheets ts "
                "WHERE ts.status IN ('offered','accepted') "
                "AND NOT EXISTS (SELECT 1 FROM due_diligence_checks dd "
                "WHERE dd.term_sheet_id=ts.id) "
                "ORDER BY CASE ts.status WHEN 'accepted' THEN 0 ELSE 1 END,ts.id LIMIT 1")
            if sheet:
                eligible.append({"type": "run_due_diligence",
                                 "term_sheet_id": int(sheet["id"])})
        elif firm is not None:
            firm_id = int(firm["id"])
            offered = self.store.query_one(
                "SELECT id FROM term_sheets WHERE firm_id=? AND status='offered' "
                "AND founder_accepted_tick IS NULL ORDER BY id LIMIT 1", (firm_id,))
            if offered:
                eligible.append({"type": "accept_term_sheet",
                                 "term_sheet_id": int(offered["id"])})
            else:
                target_deal = self.store.query_one(
                    "SELECT id FROM mergers m WHERE target_firm_id=? "
                    "AND status='proposed' " + operating_merger + "ORDER BY id LIMIT 1", (firm_id,))
                closeable_deal = self.store.query_one(
                    "SELECT id FROM mergers m WHERE acquirer_firm_id=? "
                    "AND status IN ('approved','approved_with_remedy') "
                    + operating_merger + "ORDER BY id LIMIT 1", (firm_id,))
                has_closed_financing = bool(self.store.query_one(
                    "SELECT 1 FROM funding_rounds WHERE firm_id=? "
                    "AND status='closed' LIMIT 1", (firm_id,)))
                has_open_financing = bool(self.store.query_one(
                    "SELECT 1 FROM pitches WHERE firm_id=? "
                    "AND status IN ('pending','term_sheeted') LIMIT 1", (firm_id,)))
                has_ip = bool(self.store.query_one(
                    "SELECT 1 FROM ip_assets WHERE firm_id=? AND status='registered' LIMIT 1",
                    (firm_id,)))
                if entrepreneurship_active and target_deal:
                    eligible.append({
                        "type": "approve_merger",
                        "merger_id": int(target_deal["id"]),
                    })
                elif entrepreneurship_active and closeable_deal:
                    eligible.append({
                        "type": "close_merger",
                        "merger_id": int(closeable_deal["id"]),
                    })
                elif (str(firm["sector"]).lower() in {"tech", "technology"}
                        and has_closed_financing and not has_ip):
                    product = load_json(firm["product_json"], {}) or {}
                    product_name = str(product.get("product") or firm["name"]).replace("_", " ").strip()
                    eligible.append({
                        "type": "register_ip", "firm_id": firm_id,
                        "creator_agent_id": actor_id, "asset_type": "trade_secret",
                        "title": product_name[:180],
                        "scope": f"Registered product: {product_name}"[:1000],
                        "valuation_cents": 0,
                        "metadata": {"source": "declared_firm_product"},
                    })
                elif (entrepreneurship_active
                        and bool(entrepreneurship.get(
                            "autonomous_preseed", True))):
                    product = load_json(firm["product_json"], {}) or {}
                    business_idea = product.get("business_idea")
                    prior_pitch = self.store.query_one(
                        "SELECT 1 FROM pitches WHERE firm_id=? LIMIT 1", (firm_id,))
                    delay = max(0, int(entrepreneurship.get(
                        "preseed_pitch_delay_ticks", 1)))
                    if (
                        int(firm["founded_tick"] or 0) >= activation_tick
                        and tick >= int(firm["founded_tick"] or 0) + delay
                        and isinstance(business_idea, dict)
                        and not prior_pitch
                    ):
                        eligible.append({
                            "type": "pitch_vc",
                            "firm_id": firm_id,
                            "ask": max(1, int(entrepreneurship.get(
                                "preseed_raise_cents", 250_000))),
                            "summary": str(
                                business_idea.get("mission")
                                or f"Pre-seed capital for {firm['name']}"
                            )[:300],
                        })
                if (
                    not eligible
                    and not has_open_financing
                    and entrepreneurship_active
                    and bool(entrepreneurship.get("autonomous_mergers", True))
                ):
                    merger_action = self._autonomous_merger_action(
                        firm, tick, entrepreneurship)
                    if merger_action is not None:
                        eligible.append(merger_action)

        return {"eligible_actions": eligible,
                "rule": "copy at most one supplied action exactly"}

    def _operating_merger_filter(self) -> str:
        if self.engine_semantics_version < FIRM_FINANCE_SEMANTICS_VERSION:
            return ""
        return ("AND EXISTS (SELECT 1 FROM firms a WHERE a.id=m.acquirer_firm_id AND a.status IN ('private','listed')) "
                "AND EXISTS (SELECT 1 FROM firms t WHERE t.id=m.target_firm_id AND t.status IN ('private','listed')) ")

    def _autonomous_merger_action(
        self, firm, tick: int, settings: dict,
    ) -> Optional[dict]:
        """Return one cash-funded acquisition whose terms come from engine state."""
        firm_id = int(firm["id"])
        minimum_age = max(0, int(settings.get("minimum_merger_age_ticks", 30)))
        if tick - int(firm["founded_tick"] or 0) < minimum_age:
            return None
        if self.store.query_one(
            "SELECT 1 FROM mergers m WHERE status NOT IN ('closed','challenged') "
            "AND (acquirer_firm_id=? OR target_firm_id=?) " + self._operating_merger_filter() + "LIMIT 1",
            (firm_id, firm_id),
        ):
            return None
        if self.engine_semantics_version >= FIRM_FINANCE_SEMANTICS_VERSION:
            if firm["status"] not in {"private", "listed"}:
                return None
            # An acquirer can use its own wallet, but cannot rank or price
            # another issuer by its private current cash. Use only completed
            # publication facts for prepared consideration in this version.
            target = self.store.query_one(
                "SELECT f.id,f.currency_code,json_extract(d.facts_json,'$.cash_cents') cash_cents "
                "FROM firms f JOIN agents founder ON founder.id=f.founder_agent_id AND founder.alive=1 "
                "JOIN firm_disclosures d ON d.id=(SELECT x.id FROM firm_disclosures x WHERE x.firm_id=f.id "
                "AND x.tick<=? AND x.period_start_tick>=0 AND x.period_end_tick BETWEEN x.period_start_tick AND x.tick "
                "ORDER BY x.tick DESC,x.id DESC LIMIT 1) "
                "WHERE f.id<>? AND lower(f.sector)=lower(?) AND f.status IN ('private','listed') "
                "AND f.currency_code=? AND json_type(d.facts_json,'$.cash_cents')='integer' "
                "AND json_extract(d.facts_json,'$.cash_cents')>=0 "
                "AND NOT EXISTS (SELECT 1 FROM mergers m WHERE m.status NOT IN ('closed','challenged') "
                "AND (m.acquirer_firm_id=f.id OR m.target_firm_id=f.id) " + self._operating_merger_filter() + ") "
                "ORDER BY cash_cents,f.id LIMIT 1",
                (min(tick - 1, self.store.committed_tick), firm_id, str(firm["sector"]), str(firm["currency_code"] or "USD")))
            if target is None:
                return None
            own_cash = self.e.ledger.balance(int(firm["account_id"]))
            maximum_share_bps = max(1, min(10_000, int(settings.get("maximum_merger_cash_share_bps", 4_000))))
            premium_bps = max(0, int(settings.get("merger_premium_bps", 1_000)))
            price = max(1, (max(1, int(target["cash_cents"])) * (10_000 + premium_bps)) // 10_000)
            if price > (own_cash * maximum_share_bps) // 10_000:
                return None
            return {"type": "propose_merger", "acquirer_firm_id": firm_id,
                    "target_firm_id": int(target["id"]), "price_cents": price,
                    "currency_code": str(target["currency_code"] or "USD"),
                    "metadata": {"source": "published_cash_consolidation"}}
        leader = self.store.query_one(
            "SELECT f.id,a.balance_cents FROM firms f "
            "JOIN accounts a ON a.id=f.account_id "
            "WHERE lower(f.sector)=lower(?) "
            "AND f.status IN ('private','listed') "
            "ORDER BY a.balance_cents DESC,f.id LIMIT 1",
            (str(firm["sector"]),),
        )
        if leader is None or int(leader["id"]) != firm_id:
            return None
        acquirer_cash = int(leader["balance_cents"] or 0)
        maximum_share_bps = max(1, min(10_000, int(
            settings.get("maximum_merger_cash_share_bps", 4_000))))
        target = self.store.query_one(
            "SELECT f.id,a.balance_cents,f.currency_code FROM firms f "
            "JOIN accounts a ON a.id=f.account_id "
            "JOIN agents founder ON founder.id=f.founder_agent_id "
            "AND founder.alive=1 "
            "WHERE f.id<>? AND lower(f.sector)=lower(?) "
            "AND f.status IN ('private','listed') AND f.currency_code=? "
            "AND NOT EXISTS (SELECT 1 FROM mergers m "
            "WHERE m.status NOT IN ('closed','challenged') "
            "AND (m.acquirer_firm_id=f.id OR m.target_firm_id=f.id) " + self._operating_merger_filter() + ") "
            "ORDER BY a.balance_cents,f.id LIMIT 1",
            (
                firm_id,
                str(firm["sector"]),
                str(firm["currency_code"] or "USD"),
            ),
        )
        if target is None:
            return None
        premium_bps = max(0, int(settings.get("merger_premium_bps", 1_000)))
        target_cash = max(1, int(target["balance_cents"] or 0))
        price = max(1, (target_cash * (10_000 + premium_bps)) // 10_000)
        if price > (acquirer_cash * maximum_share_bps) // 10_000:
            return None
        return {
            "type": "propose_merger",
            "acquirer_firm_id": firm_id,
            "target_firm_id": int(target["id"]),
            "price_cents": price,
            "currency_code": str(target["currency_code"] or "USD"),
            "metadata": {"source": "state_derived_operating_consolidation"},
        }

    def _vc_partner_context(self, a, tick: int) -> dict:
        agent_id = int(a["id"])
        acct = self.e.ledger.agent_checking_id(agent_id)
        fund_cash = self.e.ledger.balance(acct) if acct else 0
        fund_currency = self.store.scalar(
            "SELECT currency_code FROM accounts WHERE id=?", (acct,), default="USD")
        pending = []
        for p in self.store.query(
                "SELECT p.*, f.name AS firm_name, f.sector AS sector, "
                "f.account_id AS firm_acct, f.product_json AS product_json, "
                "f.founded_tick AS founded_tick, fa.currency_code AS firm_currency "
                "FROM pitches p JOIN firms f ON f.id=p.firm_id "
                "JOIN accounts fa ON fa.id=f.account_id "
                "WHERE p.status='pending' AND fa.currency_code=? "
                + ("AND f.status='private' " if self.engine_semantics_version >= FIRM_FINANCE_SEMANTICS_VERSION else "")
                + "ORDER BY p.id", (fund_currency,)):
            firm_id = int(p["firm_id"])
            revenue_30 = int(self.store.scalar(
                "SELECT COALESCE(SUM(json_extract(payload_json,'$.total_cents')),0) FROM events "
                "WHERE kind='goods_sale' AND tick>? AND json_extract(payload_json,'$.firm_id')=?",
                (tick - 30, firm_id), default=0))
            employees = int(self.store.scalar(
                "SELECT COUNT(*) FROM employments WHERE firm_id=? AND status='active'",
                (firm_id,), default=0))
            pending.append({
                "pitch_id": int(p["id"]), "firm_id": firm_id, "firm_name": p["firm_name"],
                "sector": p["sector"], "ask_cents": int(p["ask_cents"]),
                "summary": p["summary"], "follow_on": bool(p["follow_on"]),
                "currency": p["firm_currency"],
                "firm_cash": self.e.ledger.balance(int(p["firm_acct"])) if p["firm_acct"] else 0,
                "revenue_30": revenue_30, "employees": employees,
                "firm_age_ticks": tick - int(p["founded_tick"] or 0),
                "native_startup": bool(
                    self.config.get("entrepreneurship", {}).get("enabled", False)
                    and int(p["founded_tick"] or 0) >= max(0, int(
                        self.config.get("entrepreneurship", {}).get(
                            "activation_tick", 0)))
                    and isinstance((load_json(
                        p["product_json"], {}) or {}).get("business_idea"), dict)
                ),
            })
        ctx = {"tick": tick, "purpose": "vc_partner", "rng_seed": _seed(agent_id, tick),
               "agent": {"id": agent_id, "name": a["name"], "role": "vc_partner"},
               "fund_cash": fund_cash, "fund_currency": fund_currency,
               "pending_pitches": pending,
               "portfolio": self.e.vc.portfolio(agent_id),
               "metrics": self._metrics_snapshot(tick)}
        if self.engine_semantics_version >= 7:
            startup_work = self._startup_work(
                a, tick, pending_pitches=pending, fund_cash=fund_cash,
                fund_currency=str(fund_currency or "USD"))
            if startup_work["eligible_actions"]:
                ctx["startup_work"] = startup_work
        return ctx

    def _lawyer_context(self, a, tick: int, *, retrieve_memories: bool = True, read_only: bool = False) -> dict:
        agent_id = int(a["id"])
        ctx = self._citizen_context(a, tick, retrieve_memories=retrieve_memories, read_only=read_only)
        matters = []
        legacy_matters = self.store.query(
                "SELECT * FROM legal_matters WHERE counsel_agent_id=? "
                "AND status NOT IN ('decided','dismissed','settled') ORDER BY id",
                (agent_id,)) if self.engine_semantics_version < 20 else []
        for matter in legacy_matters:
            matter_id = int(matter["id"])
            contract_id = int(matter["contract_id"] or 0)
            explicit_evidence = []
            metadata = load_json(matter["metadata_json"], {}) or {}
            raw_source_ids = metadata.get("evidence_event_ids", [])
            if not isinstance(raw_source_ids, list):
                raw_source_ids = []
            raw_source_ids = [metadata.get("source_event_id"), *raw_source_ids]
            source_ids = []
            for item in raw_source_ids:
                event_id = positive_integer_id(item)
                if event_id is not None and event_id not in source_ids:
                    source_ids.append(event_id)
            if source_ids:
                placeholders = ",".join("?" for _ in source_ids)
                for event in self.store.query(
                        f"SELECT id,tick,kind,payload_json FROM events WHERE id IN ({placeholders}) "
                        "ORDER BY id", tuple(source_ids)):
                    explicit_evidence.append({
                        "event_id": int(event["id"]), "tick": int(event["tick"]),
                        "kind": event["kind"],
                        "facts": load_json(event["payload_json"], {}) or {},
                    })
            evidence_ids = {
                item["event_id"] for item in explicit_evidence
            }
            related_evidence = []
            for event in self.store.query(
                    "SELECT id,tick,kind,payload_json FROM events WHERE "
                    "(subject_type='legal_matter' AND subject_id=?) OR "
                    "(subject_type='contract' AND subject_id=?) ORDER BY id",
                    (matter_id, contract_id)):
                if int(event["id"]) not in evidence_ids:
                    related_evidence.append({
                        "event_id": int(event["id"]), "tick": int(event["tick"]),
                        "kind": event["kind"],
                        "facts": load_json(event["payload_json"], {}) or {},
                    })
            evidence = explicit_evidence[:12]
            evidence.extend(related_evidence[:max(0, 12 - len(evidence))])
            filings = [{
                "filing_id": int(filing["id"]),
                "filing_type": filing["filing_type"],
                "admitted": bool(filing["admitted"]),
                "evidence_event_ids": load_json(filing["evidence_event_ids_json"], []) or [],
            } for filing in self.store.query(
                "SELECT id,filing_type,admitted,evidence_event_ids_json FROM legal_filings "
                "WHERE matter_id=? ORDER BY id", (matter_id,))]
            matters.append({
                "matter_id": matter_id,
                "status": matter["status"],
                "matter_type": matter["matter_type"],
                "claim_type": matter["claim_type"],
                "contract_id": contract_id or None,
                "claimant": {"type": matter["claimant_type"], "id": int(matter["claimant_id"])},
                "respondent": {"type": matter["respondent_type"], "id": int(matter["respondent_id"])},
                "response_due_tick": (
                    int(matter["response_due_tick"])
                    if matter["response_due_tick"] is not None
                    else None
                ),
                "requested_remedy": load_json(matter["requested_remedy_json"], {}) or {},
                "settlement": load_json(matter["settlement_json"], {}) or {},
                "evidence_events": evidence,
                "filings": filings,
            })
        ctx["purpose"] = "lawyer"
        if self.engine_semantics_version >= 20:
            matters = self.e.legal_representation.matter_views(agent_id, tick)
        ctx["assigned_legal_matters"] = matters
        if self.engine_semantics_version >= 20:
            ctx["monetary_award_policy"] = {
                "basis": "total_entitlement_for_linked_obligations",
                "prior_payments": "credited; adjudicated obligations cannot be collected again",
                "obligation_ids": "use explicit supplied IDs, or admitted obligation breach/performance evidence",
                "independent_damages": "true only for additional relief independent of those debts",
                "estate": "known disputes reserve actual cash; heirs never become personal debtors",
                "wage_compensation": "filed wage_scopes fix the earned period; total gross relief credits earlier gross pay and replaces that unpaid receivable",
                "wage_collection": "only actual employer cash pays; income tax is withheld and the net follows any deceased claimant's estate",
            }
        if self.engine_semantics_version >= 7:
            startup_work = self._startup_work(a, tick)
            if startup_work["eligible_actions"]:
                ctx["startup_work"] = startup_work
        return ctx

    def _central_banker_context(self, a, tick: int) -> dict:
        cb = self.config.get("central_bank", {})
        m = self._metrics_snapshot(tick)
        ctx = {"tick": tick, "purpose": "central_banker", "rng_seed": _seed(int(a["id"]), tick),
               "agent": {"id": int(a["id"]), "name": a["name"], "role": "central_banker"},
               "policy_rate_bps": self.e.policy_rate_bps(), "metrics": m,
               "banks": self._bank_views("full_balance_sheet"),
               "liquidity_support_requests": (
                   self.e.bank.pending_liquidity_requests(limit=8)
                   if self.engine_semantics_version >= 6 else []),
               "neutral_rate_bps": int(cb.get("neutral_rate_bps", 500)),
               "target_inflation": self._configured_target_inflation(),
               "natural_unemployment": float(cb.get("natural_unemployment", 0.05))}
        if isinstance(cb, dict):
            if cb.get("taylor_inflation_weight") is not None:
                ctx["taylor_inflation_weight"] = float(cb["taylor_inflation_weight"])
            if cb.get("taylor_unemployment_weight") is not None:
                ctx["taylor_unemployment_weight"] = float(cb["taylor_unemployment_weight"])
            if cb.get("taylor_preset") is not None:
                ctx["taylor_preset"] = str(cb["taylor_preset"])
                ctx["engine_semantics_version"] = int(self.engine_semantics_version)
        return ctx
