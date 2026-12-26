"""Market, job, IPO, listed-firm, banking, news, institutional, and macro context views."""
from __future__ import annotations

from typing import Optional

from engine.firm_finance import public_listings
from engine.semantics import FIRM_FINANCE_SEMANTICS_VERSION
from engine.legal import DECISION_ROLES
from engine.store import load_json




class _PromptMarketContextMixin:
    def _query_entities(self, bank_id: Optional[int]) -> list[str]:
        ents = ["economy"]
        if bank_id is not None:
            ents.append(f"bank:{bank_id}")
        return ents

    def _heard(self, agent_id: int, tick: int) -> list[dict]:
        ws = self._ws(tick)
        if ws is not None:
            return list(ws.rumor_heard_by_agent.get(int(agent_id), ()))
        rows = self.store.query(
            "SELECT text, entities_json FROM memories WHERE agent_id=? AND tick>=? AND kind='observation'",
            (agent_id, tick - 1))
        heard = []
        for r in rows:
            ents = load_json(r["entities_json"], []) or []
            rumor_bank = None
            for e in ents:
                if isinstance(e, str) and e.startswith("rumor_bank:"):
                    rumor_bank = int(e.split(":")[1])
            if rumor_bank is not None:
                heard.append({"text": r["text"], "rumor_bank": rumor_bank})
        return heard

    def _goods_offers(self, currency_code: str | None = None) -> list[dict]:
        ws = self._ws()
        if ws is not None:
            return ws.goods_offers(self.engine_semantics_version, currency_code)
        inventory_clause = "inventory>0" if self.engine_semantics_version >= 2 else "inventory>=0"
        currency_clause = " AND currency_code=?" if currency_code is not None else ""
        params = (currency_code,) if currency_code is not None else ()
        firms = self.store.query(
            "SELECT id, product_json, inventory, currency_code FROM firms "
            f"WHERE status IN ('private','listed') AND {inventory_clause} "
            f"{currency_clause} ORDER BY inventory DESC, id", params)
        out = []
        for f in firms:
            prod = load_json(f["product_json"], {}) or {}
            offer = {"firm_id": int(f["id"]), "product": prod.get("product", "goods"),
                     "price": int(prod.get("unit_price_cents", 500)),
                     "inventory": int(f["inventory"])}
            if currency_code is not None:
                offer["currency_code"] = str(f["currency_code"] or "USD")
            out.append(offer)
        return out

    def _open_jobs(self, currency_code: str | None = None, *,
                   applicant_agent_id: int | None = None) -> list[dict]:
        ws = self._ws()
        # Qualification is person-specific and must precede the twenty-job
        # visibility cap. The legacy shared WorldState menu remains untouched.
        education_filter = self.engine_semantics_version >= 22 and applicant_agent_id is not None
        if ws is not None and not education_filter:
            return ws.open_jobs_for(currency_code, applicant_agent_id=applicant_agent_id)
        currency_clause = " AND f.currency_code=?" if currency_code is not None else ""
        own_firm_clause = (
            " AND COALESCE(f.founder_agent_id,0)<>?"
            if applicant_agent_id is not None else "")
        params = tuple(
            value for value in (currency_code, applicant_agent_id)
            if value is not None)
        qualification_clause = ""
        if education_filter:
            qualification_clause = (
                " AND NOT EXISTS (SELECT 1 FROM job_education_requirements q WHERE q.job_id=j.id "
                "AND (COALESCE((SELECT level FROM agent_skills k WHERE k.agent_id=? AND k.skill_key=q.skill_key),0)<q.min_level "
                "OR (q.curriculum_id IS NOT NULL AND NOT EXISTS "
                "(SELECT 1 FROM education_credentials c WHERE c.student_id=? AND c.curriculum_id=q.curriculum_id))))")
            params += (applicant_agent_id, applicant_agent_id)
        order_clause = (
            " ORDER BY j.wage_cents DESC,j.id LIMIT 20" if currency_code is not None or education_filter
            else " ORDER BY j.wage_cents DESC LIMIT 20")
        out = []
        for j in self.store.query(
                "SELECT j.*,f.currency_code AS firm_currency,"
                "(SELECT COUNT(*) FROM applications ap "
                " WHERE ap.job_id=j.id "
                " AND ap.state IN ('pending','negotiating')) "
                "AS application_count FROM jobs j "
                "JOIN firms f ON f.id=j.firm_id "
                f"WHERE j.status='open'{currency_clause}{own_firm_clause}{qualification_clause} "
                f"{order_clause}", params):
            item = {"job_id": int(j["id"]), "firm_id": int(j["firm_id"]),
                    "title": j["title"], "wage": int(j["wage_cents"]),
                    "application_count": int(j["application_count"])}
            if currency_code is not None:
                item["currency_code"] = str(j["firm_currency"] or "USD")
            out.append(item)
        return out

    def _incoming_job_offers(self, agent_id: int) -> list[dict]:
        ws = self._ws()
        if ws is not None:
            return list(ws.pending_job_offers_by_agent.get(int(agent_id), ()))
        rows = self.store.query(
            "SELECT jo.id AS offer_id,jo.application_id,jo.wage_cents,"
            "jo.proposer_agent_id,ap.job_id,j.firm_id,j.title,j.wage_cents AS posted_wage,"
            "f.name AS firm_name,f.currency_code FROM job_offers jo "
            "JOIN applications ap ON ap.id=jo.application_id "
            "JOIN jobs j ON j.id=ap.job_id JOIN firms f ON f.id=j.firm_id "
            "WHERE jo.status='pending' AND ap.state='negotiating' "
            "AND ap.agent_id=? AND jo.proposer_agent_id<>ap.agent_id ORDER BY jo.id",
            (agent_id,))
        return [{
            "offer_id": int(row["offer_id"]),
            "application_id": int(row["application_id"]),
            "job_id": int(row["job_id"]), "firm_id": int(row["firm_id"]),
            "firm_name": row["firm_name"], "title": row["title"],
            "posted_wage": int(row["posted_wage"]),
            "offered_wage": int(row["wage_cents"]),
            "proposer_agent_id": int(row["proposer_agent_id"]),
            "currency_code": str(row["currency_code"] or "USD"),
        } for row in rows]

    def _ipo_offerings(self, currency_code: str | None = None) -> list[dict]:
        ws = self._ws()
        if ws is not None:
            return ws.ipo_offerings_for(currency_code)
        currency_clause = " AND f.currency_code=?" if currency_code is not None else ""
        params = (currency_code,) if currency_code is not None else ()
        rows = self.store.query(
            "SELECT io.id AS offering_id,io.firm_id,io.shares_offered,"
            "io.reserve_price_cents,io.minimum_subscription_bps,f.name,f.currency_code,"
            "COALESCE(SUM(CASE WHEN b.status='open' THEN b.qty ELSE 0 END),0) AS demand "
            "FROM ipo_offerings io JOIN firms f ON f.id=io.firm_id "
            "LEFT JOIN ipo_bids b ON b.offering_id=io.id "
            f"WHERE io.status='building'{currency_clause} "
            "GROUP BY io.id ORDER BY io.id", params)
        return [{
            "offering_id": int(row["offering_id"]), "firm_id": int(row["firm_id"]),
            "firm_name": row["name"], "shares_offered": int(row["shares_offered"]),
            "reserve_price": int(row["reserve_price_cents"]),
            "minimum_subscription_bps": int(row["minimum_subscription_bps"]),
            "book_demand": int(row["demand"]),
            "currency_code": str(row["currency_code"] or "USD"),
        } for row in rows]

    def _listed_firms(self, tick: int, currency_code: str | None = None) -> list[dict]:
        ws = self._ws(tick)
        if ws is not None:
            return ws.listed_firms(tick, currency_code)
        if self.engine_semantics_version >= FIRM_FINANCE_SEMANTICS_VERSION:
            return public_listings(self.store, tick, currency_code)
        out = []
        currency_clause = " AND currency_code=?" if currency_code is not None else ""
        params = (currency_code,) if currency_code is not None else ()
        for f in self.store.query(
                "SELECT id,name,account_id,inventory,product_json,currency_code FROM firms "
                f"WHERE status='listed'{currency_clause} ORDER BY id", params):
            firm_id = int(f["id"])
            product = load_json(f["product_json"], {}) or {}
            shares = int(self.store.scalar(
                "SELECT COALESCE(SUM(qty),0) FROM shares WHERE firm_id=?",
                (firm_id,), default=0))
            cash = self.e.ledger.balance(int(f["account_id"]))
            revenue_7 = int(self.store.scalar(
                "SELECT COALESCE(SUM(json_extract(payload_json,'$.total_cents')),0) "
                "FROM events WHERE kind='goods_sale' AND tick>? "
                "AND json_extract(payload_json,'$.firm_id')=?",
                (tick - 7, firm_id), default=0))
            item = {
                "firm_id": firm_id, "name": f["name"],
                "last_price": self.e.exchange.last_price(firm_id),
                "book_value_per_share": round(cash / shares) if shares else None,
                "cash": cash, "inventory": int(f["inventory"]),
                "goods_price": int(product.get("unit_price_cents", 500)),
                "recent_revenue_7": revenue_7,
            }
            if currency_code is not None:
                item["currency_code"] = str(f["currency_code"] or "USD")
            out.append(item)
        return out

    def _bank_views(
        self,
        visibility: str = "full_balance_sheet",
        *,
        own_bank_id: Optional[int] = None,
        currency_code: str | None = None,
    ) -> list[dict]:
        ws = self._ws()
        if ws is not None:
            return ws.bank_views(
                visibility,
                semantics_version=self.engine_semantics_version,
                own_bank_id=own_bank_id,
                currency_code=currency_code,
            )
        out = []
        currency_clause = " WHERE currency_code=?" if currency_code is not None else ""
        params = (currency_code,) if currency_code is not None else ()
        order_clause = " ORDER BY id" if currency_code is not None else ""
        for b in self.store.query(
                f"SELECT * FROM banks{currency_clause}{order_clause}", params):
            bank_id = int(b["id"])
            view = {"id": bank_id, "name": b["name"], "status": b["status"]}
            if currency_code is not None:
                view["currency_code"] = str(b["currency_code"] or "USD")
            if self.engine_semantics_version >= 7:
                # Citizens receive a coarse public signal, not the underlying
                # reserve ratio. This gives trust an evidence-based path to
                # move while preserving role-scoped balance-sheet privacy.
                reserve_ratio = self.e.bank.reserve_ratio(bank_id)
                requirement = int(b["reserve_requirement_bps"] or 0) / 10_000.0
                buffer = reserve_ratio - requirement
                if b["status"] != "open":
                    confidence_signal = "failed"
                elif buffer < 0:
                    confidence_signal = "critical"
                elif buffer < 0.05:
                    confidence_signal = "strained"
                elif buffer < 0.20:
                    confidence_signal = "stable"
                else:
                    confidence_signal = "strong"
                view["confidence_signal"] = confidence_signal
            if visibility == "full_balance_sheet" or bank_id == own_bank_id:
                view["reserve_ratio"] = round(self.e.bank.reserve_ratio(bank_id), 4)
            out.append(view)
        return out

    def _legal_decision_work(self, agent_id, tick, work):
        """Find an unanswered due matter this existing official may adjudicate."""
        work["adjudication_policy"] = self.e.legal_authority.POLICY
        skipped = []
        blocked = []
        for matter in self.store.query("SELECT m.* FROM legal_matters m WHERE m.status IN ('hearing','settlement_offered') "
                "AND m.response_due_tick<=? AND NOT EXISTS (SELECT 1 FROM legal_decisions d WHERE d.matter_id=m.id) "
                "AND NOT EXISTS (SELECT 1 FROM legal_filings f WHERE f.matter_id=m.id AND f.tick<=? "
                "AND f.filer_type=m.respondent_type AND f.filer_id=m.respondent_id) ORDER BY m.id", (tick, tick)):
            assessment = self.e.legal_authority.assess(tick, agent_id, matter)
            if not assessment["eligible"]:
                if len(skipped) < 5:
                    skipped.append({"matter_id": matter["id"], "reason": assessment["reason"]})
                continue
            evidence = set()
            for filing in self.store.query("SELECT evidence_event_ids_json FROM legal_filings "
                    "WHERE matter_id=? AND admitted=1 AND tick<=? ORDER BY id", (matter["id"], tick)):
                evidence.update(int(item) for item in (load_json(filing["evidence_event_ids_json"], []) or []))
            remedy = load_json(matter["requested_remedy_json"], {}) or {}
            if not evidence or not remedy:
                continue
            try:
                error = (self.e.legal._validate_remedy(matter, remedy) if isinstance(remedy, dict)
                         else "requested remedy must be an object")
            except (TypeError, ValueError, OverflowError):
                error = "requested remedy has invalid values"
            if error:
                if len(blocked) < 5:
                    blocked.append({"matter_id": matter["id"], "reason": error})
                continue
            work["due_legal_matters"] = [{"matter_id": matter["id"], "response_due_tick": matter["response_due_tick"],
                                         "evidence_event_ids": sorted(evidence)}]
            work["eligible_actions"].insert(0, {"type": "issue_legal_decision", "matter_id": matter["id"],
                "outcome": "claimant", "findings": [{"key": "unanswered_claim", "value": True}],
                "evidence_event_ids": sorted(evidence), "remedy": remedy})
            break
        if skipped:
            work["recused_legal_matters"] = skipped
        if blocked:
            work["blocked_legal_matters"] = blocked

    def _institutional_work(self, a, tick: int) -> dict:
        """Return a bounded queue of actions that are valid in the current state.

        Concurrent decisions receive the same morning snapshot. Legislative
        queues therefore expose only the smallest quorum-needed set of unvoted
        members so the final same-tick vote advances the bill without making
        later proposals stale.
        """
        agent_id = int(a["id"])
        role = str(a["role"] or "")
        work: dict = {"role": role, "eligible_actions": []}
        primary = self.store.query_one(
            "SELECT ac.id,ac.balance_cents,ac.currency_code,ac.bank_id FROM agents ag "
            "JOIN accounts ac ON ac.id=ag.checking_account_id WHERE ag.id=?", (agent_id,))
        if primary:
            work["wallet"] = {
                "account_id": int(primary["id"]),
                "balance_cents": int(primary["balance_cents"]),
                "currency_code": str(primary["currency_code"] or "USD"),
                "bank_id": int(primary["bank_id"]) if primary["bank_id"] is not None else None,
            }

        if role == "permit_clerk" and self.engine_semantics_version >= 12:
            civic_work = self.e.city.clerk_work(agent_id, tick)
            if "wallet" in work:
                civic_work["wallet"] = work["wallet"]
            return civic_work
        if role in {"legislator_house", "legislator_senate"}:
            self._legislative_work(agent_id, work)
        elif role == "executive":
            bill = self.store.query_one(
                "SELECT id,title,status FROM bills WHERE status='executive' ORDER BY id LIMIT 1")
            if bill:
                work["bills"] = [dict(bill)]
                work["eligible_actions"].append({
                    "type": "executive_bill_action", "bill_id": int(bill["id"]),
                    "action": "sign", "effective_delay_ticks": 1,
                })
        elif role == "lobbyist":
            bill = self.store.query_one(
                "SELECT b.id,b.title,b.status,l.agent_id AS sponsor_agent_id FROM bills b "
                "JOIN legislators l ON l.id=b.sponsor_legislator_id "
                "WHERE b.status NOT IN ('failed','enacted') ORDER BY b.id LIMIT 1")
            first_lobbyist = self.store.scalar(
                "SELECT MIN(id) FROM agents WHERE role='lobbyist' AND alive=1")
            already = self.store.query_one(
                "SELECT 1 FROM lobbying_activities WHERE lobbyist_agent_id=? AND bill_id=?",
                (agent_id, int(bill["id"]))) if bill else None
            if bill:
                work["bills"] = [{"id": int(bill["id"]), "title": bill["title"],
                                  "status": bill["status"]}]
            if bill and agent_id == int(first_lobbyist or 0) and not already:
                work["eligible_actions"].append({
                    "type": "lobby", "sponsor_type": "agent", "sponsor_id": agent_id,
                    "authorized_by_agent_id": agent_id,
                    "target_agent_id": int(bill["sponsor_agent_id"]),
                    "bill_id": int(bill["id"]), "activity_type": "meeting",
                    "position": "support", "amount_cents": 1000,
                })
        elif role in {"regulator", "competition_regulator", "labor_regulator"}:
            agency = self.store.query_one(
                "SELECT id,name,mandate,capacity FROM agencies WHERE leader_agent_id=?",
                (agent_id,))
            if agency:
                work["agency"] = dict(agency)
            if role == "competition_regulator":
                merger = self.store.query_one(
                    "SELECT id,acquirer_firm_id,target_firm_id,price_cents,currency_code,status "
                    "FROM mergers WHERE status='pending_review' ORDER BY id LIMIT 1")
                if merger:
                    work["pending_mergers"] = [dict(merger)]
                    work["eligible_actions"].append({
                        "type": "review_merger", "merger_id": int(merger["id"]),
                        "remedy": {"type": "interoperability", "duration_ticks": 180},
                    })
            if role == "labor_regulator" and self.engine_semantics_version < 20:
                matter = self.store.query_one(
                    "SELECT * FROM legal_matters WHERE matter_type='labor' "
                    "AND status IN ('hearing','settlement_offered') "
                    "AND response_due_tick<=? "
                    "AND NOT EXISTS (SELECT 1 FROM legal_decisions d "
                    "WHERE d.matter_id=legal_matters.id) ORDER BY id LIMIT 1",
                    (tick,))
                if matter:
                    evidence_ids: list[int] = []
                    for filing in self.store.query(
                            "SELECT evidence_event_ids_json FROM legal_filings "
                            "WHERE matter_id=? AND admitted=1 ORDER BY id",
                            (int(matter["id"]),)):
                        evidence_ids.extend(int(item) for item in (
                            load_json(filing["evidence_event_ids_json"], []) or []))
                    evidence_ids = sorted(set(evidence_ids))
                    remedy = load_json(matter["requested_remedy_json"], {}) or {}
                    if evidence_ids and remedy:
                        work["due_legal_matters"] = [{
                            "matter_id": int(matter["id"]),
                            "response_due_tick": int(matter["response_due_tick"]),
                            "evidence_event_ids": evidence_ids,
                        }]
                        work["eligible_actions"].append({
                            "type": "issue_legal_decision",
                            "matter_id": int(matter["id"]),
                            "outcome": "claimant",
                            "findings": [{"key": "unanswered_claim", "value": True}],
                            "evidence_event_ids": evidence_ids,
                            "remedy": remedy,
                        })
        elif role == "exchange" and primary:
            prior = self.store.query_one(
                "SELECT 1 FROM fx_orders WHERE actor_id=? LIMIT 1", (agent_id,))
            foreign = self.store.query_one(
                "SELECT code FROM currencies WHERE code<>? ORDER BY code LIMIT 1",
                (str(primary["currency_code"] or "USD"),))
            if not prior and foreign and int(primary["balance_cents"]) >= 1000:
                base = str(foreign["code"])
                quote = str(primary["currency_code"] or "USD")
                rate = int(self.e.regions.current_rate(base, quote))
                work["fx_market"] = {"pair": f"{base}/{quote}", "current_rate_ppm": rate}
                work["eligible_actions"].append({
                    "type": "place_fx_order", "pair": f"{base}/{quote}",
                    "side": "buy", "qty": 1000, "limit_rate_ppm": rate,
                })
        if self.engine_semantics_version >= 20 and role in DECISION_ROLES:
            self._legal_decision_work(agent_id, tick, work)
        return work

    def _legislative_work(self, agent_id: int, work: dict) -> None:
        recorded = self.e.ballots.active(int(self.store.get_meta()["active_tick"] or self.store.tick))
        legislator = self.store.query_one(
            "SELECT l.id,l.chamber,l.seat_number,l.party_id FROM legislators l "
            "WHERE l.agent_id=? AND l.active=1", (agent_id,))
        if not legislator:
            return
        committee_ids = [int(row["committee_id"]) for row in self.store.query(
            "SELECT committee_id FROM committee_members WHERE legislator_id=? ORDER BY committee_id",
            (int(legislator["id"]),))]
        work["legislator"] = {**dict(legislator), "committee_ids": committee_ids}
        bills = self.store.query(
            "SELECT id,title,status,current_version,committee_id,origin_chamber "
            "FROM bills ORDER BY id DESC LIMIT 8")
        work["bills"] = [dict(row) for row in bills]

        if not bills:
            first = int(self.store.scalar(
                "SELECT MIN(agent_id) FROM legislators WHERE active=1", default=0) or 0)
            if agent_id == first:
                work["eligible_actions"].append({
                    "type": "sponsor_bill", "title": "AI Market Interoperability Act",
                    "topic": "competition",
                    "summary": "Require acquisition disclosure and strengthen competition review.",
                    "policy_changes": {
                        "competition.agency_capacity": 1.25,
                        "ai.mandatory_acquisition_disclosure": True,
                    },
                })
            return

        if recorded:
            work["voting_contract"] = "recorded-voting-v1"
            return
        bill = next((row for row in reversed(bills)
                     if row["status"] in {"committee", "floor_house", "floor_senate"}), None)
        if bill is None:
            return
        status = str(bill["status"])
        if status == "committee":
            members = self.store.query(
                "SELECT l.id,l.agent_id FROM committee_members cm JOIN legislators l "
                "ON l.id=cm.legislator_id WHERE cm.committee_id=? AND l.active=1 ORDER BY l.id",
                (int(bill["committee_id"]),))
            stage = "committee"
            threshold = len(members) // 2 + 1
        else:
            chamber = status.removeprefix("floor_")
            members = self.store.query(
                "SELECT id,agent_id FROM legislators WHERE chamber=? AND active=1 ORDER BY id",
                (chamber,))
            stage = chamber
            threshold = len(members) // 2 + 1
        voted = {int(row["legislator_id"]): str(row["vote"]) for row in self.store.query(
            "SELECT legislator_id,vote FROM legislative_votes WHERE bill_id=? AND version=? "
            "AND stage=?", (int(bill["id"]), int(bill["current_version"]), stage))}
        yes = sum(1 for vote in voted.values() if vote == "yes")
        needed = max(0, threshold - yes)
        eligible = [int(row["agent_id"]) for row in members
                    if int(row["id"]) not in voted][:needed]
        if agent_id in eligible:
            action_type = "committee_vote" if stage == "committee" else "cast_legislative_vote"
            work["eligible_actions"].append({
                "type": action_type, "bill_id": int(bill["id"]), "vote": "yes",
            })

    def _news_for(self, a, tick: int) -> list[dict]:
        diet = self._parse_diet(a["media_diet_json"])
        ws = self._ws(tick)
        if self.engine_semantics_version >= 4:
            if ws is not None and ws.news_exposures_hydrated:
                rows = ws.recent_news_exposures_by_agent.get(int(a["id"]), ())
            else:
                # In v2 an article is visible only after a persisted exposure.  This
                # is the information-asymmetry boundary: querying the newsroom is
                # not equivalent to an agent having observed every publication.
                rows = self.store.query(
                    "SELECT n.* FROM information_exposures e "
                    "JOIN information_items i ON i.id=e.item_id "
                    "JOIN news_articles n ON n.id=i.news_article_id "
                    "WHERE e.agent_id=? AND e.tick>=? ORDER BY e.tick DESC, e.id DESC LIMIT 12",
                    (int(a["id"]), tick - 1))
        else:
            if ws is not None:
                rows = ws.recent_news
            else:
                rows = self.store.query(
                    "SELECT * FROM news_articles WHERE tick>=? ORDER BY tick DESC LIMIT 12", (tick - 1,))
        out = []
        for r in rows:
            if diet and int(r["outlet_id"]) not in diet:
                continue
            head = (r["headline"] or "")
            out.append({"headline": head, "outlet": r["outlet_name"], "tone": float(r["tone"]),
                        "mentions_inflation": ("rate" in head.lower() or "inflation" in head.lower())})
        return out

    def _configured_target_inflation(self) -> float:
        cb = self.config.get("central_bank", {})
        if isinstance(cb, dict):
            if cb.get("target_inflation") is not None:
                return float(cb["target_inflation"])
            if self.engine_semantics_version >= 8 and cb.get("target_inflation_bps") is not None:
                return float(cb["target_inflation_bps"]) / 10_000.0
        return 0.02

    def _metrics_snapshot(self, tick: int) -> dict:
        ws = self._ws(tick)
        if ws is not None:
            return ws.metrics_snapshot(
                self.engine_semantics_version, self._configured_target_inflation())
        names = [
            "cpi", "cpi_yoy", "inflation_30d", "unemployment", "index",
            "index_change_10", "gdp_proxy", "gdp_proxy_30d", "labor_income",
            "money_supply", "gini", "sentiment", "policy_rate",
        ]
        if self.engine_semantics_version < 3:
            return {n: self.store.metric_latest(n, 0.0) for n in names}
        out = {}
        for name in names:
            value = self.store.metric_latest(name, None)
            if value is not None:
                out[name] = value
        out["inflation_signal"] = self.inflation_signal()
        return out

    def inflation_signal(self) -> float:
        """Bounded annual policy signal without pretending short runs are YoY."""
        target = self._configured_target_inflation()
        ws = self._ws()
        if ws is not None:
            return ws.inflation_signal(self.engine_semantics_version, target)
        if self.engine_semantics_version < 3:
            return self.store.metric_latest("cpi_yoy", target)
        year_over_year = self.store.metric_latest("cpi_yoy", None)
        if year_over_year is not None:
            return max(-0.5, min(0.5, year_over_year))
        change_30d = self.store.metric_latest("inflation_30d", None)
        if change_30d is not None:
            return max(-0.5, min(0.5, 12.0 * change_30d))
        return target
