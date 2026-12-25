"""Workforce recovery hiring, pricing, and offer-acceptance coordination helpers."""
from __future__ import annotations


from engine.types import positive_integer_id
from engine.recovery import (
    assess_recovery,
    minimum_viable_price_cents,
)
from .policies import (
    workforce_recovery_actions,
)
from observability import get_logger


logger = get_logger("agents")


from .runtime_helpers import (
    RecoveryHiringState,
    _maximum_candidate_job_matching,
)


class _RuntimeRecoveryMixin:
    def _replace_operational_workforce_actions(
            self, tick: int, decisions: list[dict], *,
            participant_agent_id: int | None,
            excluded_agent_ids: set[int] | frozenset[int] = frozenset()) -> None:
        """Reserve recovery staffing transitions for the deterministic overlay."""
        firms_config = self.config.get("firms", {})
        activation_tick = firms_config.get(
            "workforce_recovery_operational_activation_tick")
        if activation_tick is None or tick < int(activation_tick):
            return
        excluded_sectors = {
            str(value).strip().lower()
            for value in firms_config.get(
                "workforce_recovery_excluded_sectors",
                ["health", "insurance"],
            )
        }
        eligible_founders = {
            int(row["founder_agent_id"])
            for row in self.store.query(
                f"SELECT {self.e.business_control.column} AS founder_agent_id,sector FROM {self.e.business_control.table} "
                f"WHERE {self.e.business_control.column} IS NOT NULL "
                f"AND status IN ('private','listed') ORDER BY {self.e.business_control.column}")
            if str(row["sector"] or "").strip().lower() not in excluded_sectors
            and (self.e.engine_semantics_version != 21
                 or self.e.population.is_local(int(row["founder_agent_id"]), tick))
        }
        controlled_types = {
            "post_job",
            "hire",
            "make_job_offer",
            "counter_job_offer",
            "accept_job_offer",
            "reject_job_offer",
        }
        for decision in decisions:
            agent_id = int(decision["agent_id"])
            if (
                agent_id not in eligible_founders
                or agent_id in excluded_agent_ids
                or (
                    participant_agent_id is not None
                    and agent_id == participant_agent_id
                )
            ):
                continue
            envelope = decision.get("envelope")
            if not isinstance(envelope, dict):
                continue
            actions = envelope.get("actions", [])
            if not isinstance(actions, list):
                continue
            overrides = [
                dict(action)
                for action in actions
                if (
                    isinstance(action, dict)
                    and action.get("type") in controlled_types
                )
            ]
            if not overrides:
                continue
            envelope["actions"] = [
                action for action in actions
                if not (
                    isinstance(action, dict)
                    and action.get("type") in controlled_types
                )
            ]
            decision["operational_overrides"] = overrides

    def _workforce_recovery_decisions(
            self, tick: int, existing_decisions: list[dict], *,
            participant_agent_id: int | None,
            excluded_agent_ids: set[int] | frozenset[int] = frozenset()) -> list[dict]:
        """Advance every eligible legacy firm's labor pipeline without LLM cadence."""
        firms_config = self.config.get("firms", {})
        activation_tick = firms_config.get(
            "workforce_recovery_operational_activation_tick")
        if activation_tick is None or tick < int(activation_tick):
            return []

        excluded_sectors = {
            str(value).strip().lower()
            for value in firms_config.get(
                "workforce_recovery_excluded_sectors",
                ["health", "insurance"],
            )
        }
        proposed_by_agent: dict[int, list[dict]] = {}
        for decision in existing_decisions:
            agent_id = int(decision["agent_id"])
            envelope = decision.get("envelope") or {}
            proposed_by_agent.setdefault(agent_id, []).extend(
                action for action in envelope.get("actions", [])
                if isinstance(action, dict)
            )

        recovery: list[dict] = []
        firms = self.store.query(
            "SELECT a.*,f.id AS recovery_firm_id,f.sector AS recovery_sector "
            f"FROM {self.e.business_control.table} f JOIN agents a ON a.id=f.{self.e.business_control.column} "
            "WHERE f.status IN ('private','listed') AND a.alive=1 "
            "ORDER BY f.id")
        for founder in firms:
            agent_id = int(founder["id"])
            firm_id = int(founder["recovery_firm_id"])
            if (
                agent_id in excluded_agent_ids
                or (
                    participant_agent_id is not None
                    and agent_id == participant_agent_id
                )
            ):
                continue
            if str(founder["recovery_sector"] or "").strip().lower() in excluded_sectors:
                continue
            context = self.ctx.build(founder, tick, firm_id=firm_id)
            actions = workforce_recovery_actions(
                context,
                proposed_actions=proposed_by_agent.get(agent_id, []),
            )
            if not actions:
                continue
            reasoning = (
                "advancing the configured forward-only workforce recovery "
                "pipeline from recorded vacancies and applications"
            )
            recovery.append({
                "agent_id": agent_id,
                "purpose": "workforce_recovery",
                "envelope": {
                    "reasoning": reasoning,
                    "actions": actions,
                    "belief_updates": [],
                },
                "reasoning": reasoning,
                "llm_call_id": None,
                "recovery_firm_id": firm_id,
            })
        return recovery

    def _workforce_recovery_firm_slots(self, tick: int) -> dict[int, int]:
        """Remaining hires each recovery firm may still accept this tick."""
        firms_config = self.config.get("firms", {})
        target = max(0, int(firms_config.get(
            "workforce_recovery_target_headcount",
            firms_config.get("target_headcount", 3),
        )))
        excluded_sectors = {
            str(value).strip().lower()
            for value in firms_config.get(
                "workforce_recovery_excluded_sectors",
                ["health", "insurance"],
            )
        }
        slots: dict[int, int] = {}
        for row in self.store.query(
                "SELECT f.id,f.sector,"
                "(SELECT COUNT(*) FROM employments e "
                " WHERE e.firm_id=f.id AND e.status='active') AS employees "
                "FROM firms f WHERE f.status IN ('private','listed') "
                "ORDER BY f.id"):
            if str(row["sector"] or "").strip().lower() in excluded_sectors:
                continue
            slots[int(row["id"])] = max(0, target - int(row["employees"] or 0))
        return slots

    def _offer_firm_id(self, offer_id: int) -> int | None:
        row = self.store.query_one(
            "SELECT j.firm_id FROM job_offers jo "
            "JOIN applications ap ON ap.id=jo.application_id "
            "JOIN jobs j ON j.id=ap.job_id WHERE jo.id=?",
            (offer_id,),
        )
        return int(row["firm_id"]) if row else None

    def _consume_accept_slots(
            self, decisions: list[dict], slots: dict[int, int], *, tick: int) -> None:
        """Debit firm hiring slots for already-planned accept_job_offer actions."""
        remaining = dict(slots)
        for decision in decisions:
            envelope = decision.get("envelope") or {}
            actions = envelope.get("actions", []) if isinstance(
                envelope, dict) else []
            if not isinstance(actions, list):
                continue
            for action in actions:
                if not (
                    isinstance(action, dict)
                    and action.get("type") == "accept_job_offer"
                ):
                    continue
                offer_id = positive_integer_id(action.get("offer_id"))
                if offer_id is None:
                    continue
                firm_id = self._offer_firm_id(offer_id)
                if firm_id is None or firm_id not in remaining:
                    continue
                remaining[firm_id] = max(0, remaining[firm_id] - 1)
        # Resolve every referenced actor before publishing a reservation batch.
        slots.update(remaining)

    def _select_offers_within_firm_slots(
            self, offers: list[dict], slots: dict[int, int]) -> list[dict]:
        """Match candidates to jobs then keep only accepts that fit firm capacity."""
        matched = _maximum_candidate_job_matching(offers)
        selected: list[dict] = []
        # Prefer higher wages so capacity is spent on the best recorded offers.
        for offer in sorted(
                matched,
                key=lambda row: (
                    -int(row["offered_wage"]),
                    int(row["candidate_agent_id"]),
                    int(row["offer_id"]),
                )):
            firm_id = int(offer["firm_id"])
            if slots.get(firm_id, 0) <= 0:
                continue
            slots[firm_id] -= 1
            selected.append(offer)
        return selected

    def _workforce_recovery_candidate_decisions(
            self, tick: int, existing_decisions: list[dict], *,
            participant_agent_id: int | None,
            excluded_agent_ids: set[int] | frozenset[int] = frozenset()) -> list[dict]:
        """Wake unscheduled candidates to answer fair, already-recorded offers."""
        firms_config = self.config.get("firms", {})
        activation_tick = firms_config.get(
            "workforce_recovery_operational_activation_tick")
        if activation_tick is None or tick < int(activation_tick):
            return []
        excluded_sectors = {
            str(value).strip().lower()
            for value in firms_config.get(
                "workforce_recovery_excluded_sectors",
                ["health", "insurance"],
            )
        }
        already_scheduled = {
            int(decision["agent_id"]) for decision in existing_decisions
        }
        slots = self._workforce_recovery_firm_slots(tick)
        # Firm recovery decisions are already in existing_decisions and must
        # share the same headcount budget as candidate auto-accepts.
        self._consume_accept_slots(existing_decisions, slots, tick=tick)
        eligible_offers: list[dict] = []
        rows = self.store.query(
            "SELECT jo.id AS offer_id,jo.wage_cents AS offered_wage,"
            "ap.agent_id AS candidate_agent_id,j.wage_cents AS posted_wage,"
            "j.id AS job_id,j.firm_id,f.sector,f.currency_code AS firm_currency,"
            "candidate_wallet.currency_code AS candidate_currency,a.alive,a.retired,"
            "EXISTS(SELECT 1 FROM employments e "
            "WHERE e.agent_id=ap.agent_id AND e.status='active') AS employed "
            "FROM job_offers jo "
            "JOIN applications ap ON ap.id=jo.application_id "
            "JOIN jobs j ON j.id=ap.job_id "
            "JOIN firms f ON f.id=j.firm_id "
            "JOIN agents a ON a.id=ap.agent_id "
            "JOIN accounts candidate_wallet ON candidate_wallet.id=a.checking_account_id "
            "WHERE jo.status='pending' AND ap.state='negotiating' "
            "AND jo.proposer_agent_id<>ap.agent_id AND j.status='open' "
            "AND f.status IN ('private','listed') "
            "ORDER BY ap.agent_id,jo.wage_cents DESC,jo.id")
        for offer in rows:
            candidate_id = int(offer["candidate_agent_id"])
            firm_id = int(offer["firm_id"])
            if (
                candidate_id in already_scheduled
                or candidate_id in excluded_agent_ids
                or (
                    participant_agent_id is not None
                    and candidate_id == participant_agent_id
                )
                or not bool(offer["alive"])
                or bool(offer["retired"])
                or bool(offer["employed"])
                or str(offer["sector"] or "").strip().lower() in excluded_sectors
                or int(offer["offered_wage"]) < int(offer["posted_wage"])
                or str(offer["candidate_currency"] or "USD")
                != str(offer["firm_currency"] or "USD")
                or slots.get(firm_id, 0) <= 0
            ):
                continue
            eligible_offers.append(dict(offer))

        decisions: list[dict] = []
        reasoning = "accepting a fair recorded recovery offer"
        for offer in self._select_offers_within_firm_slots(
                eligible_offers, slots):
            candidate_id = int(offer["candidate_agent_id"])
            decisions.append({
                "agent_id": candidate_id,
                "purpose": "workforce_recovery_candidate",
                "envelope": {
                    "reasoning": reasoning,
                    "actions": [{
                        "type": "accept_job_offer",
                        "offer_id": int(offer["offer_id"]),
                    }],
                    "belief_updates": [],
                },
                "reasoning": reasoning,
                "llm_call_id": None,
            })
        return decisions

    def _coordinate_workforce_recovery_candidate_acceptances(
            self, tick: int, decisions: list[dict], *,
            participant_agent_id: int | None,
            excluded_agent_ids: set[int] | frozenset[int] = frozenset()) -> None:
        """Make scheduled and recovery candidate acceptances race-free."""
        firms_config = self.config.get("firms", {})
        activation_tick = firms_config.get(
            "workforce_recovery_operational_activation_tick")
        if activation_tick is None or tick < int(activation_tick):
            return
        excluded_sectors = {
            str(value).strip().lower()
            for value in firms_config.get(
                "workforce_recovery_excluded_sectors",
                ["health", "insurance"],
            )
        }
        offer_cache: dict[int, dict | None] = {}

        def offer_row(offer_id: int) -> dict | None:
            if offer_id not in offer_cache:
                row = self.store.query_one(
                    "SELECT jo.id AS offer_id,jo.status AS offer_status,"
                    "jo.proposer_agent_id,jo.wage_cents AS offered_wage,"
                    "ap.agent_id AS candidate_agent_id,ap.state AS application_state,"
                    "j.id AS job_id,j.status AS job_status,"
                    "j.wage_cents AS posted_wage,f.status AS firm_status,"
                    "f.sector,f.currency_code AS firm_currency,"
                    "candidate_wallet.currency_code AS candidate_currency,"
                    "a.alive,a.retired,"
                    "EXISTS(SELECT 1 FROM employments e "
                    " WHERE e.agent_id=ap.agent_id AND e.status='active') AS employed "
                    "FROM job_offers jo "
                    "JOIN applications ap ON ap.id=jo.application_id "
                    "JOIN jobs j ON j.id=ap.job_id "
                    "JOIN firms f ON f.id=j.firm_id "
                    "JOIN agents a ON a.id=ap.agent_id "
                    "JOIN accounts candidate_wallet "
                    " ON candidate_wallet.id=a.checking_account_id "
                    "WHERE jo.id=?",
                    (offer_id,),
                )
                offer_cache[offer_id] = dict(row) if row else None
            return offer_cache[offer_id]

        controlled_by_agent: dict[int, set[int]] = {}
        eligible_by_offer: dict[int, dict] = {}
        participant_jobs: set[int] = set()
        participant_candidates: set[int] = set()
        for decision in decisions:
            candidate_id = int(decision["agent_id"])
            envelope = decision.get("envelope") or {}
            actions = envelope.get("actions", []) if isinstance(
                envelope, dict) else []
            if not isinstance(actions, list):
                continue
            for action in actions:
                if not (
                    isinstance(action, dict)
                    and action.get("type") == "accept_job_offer"
                ):
                    continue
                offer_id = positive_integer_id(action.get("offer_id"))
                if offer_id is None:
                    continue
                offer = offer_row(offer_id)
                if (
                    not offer
                    or int(offer["candidate_agent_id"]) != candidate_id
                    or int(offer["proposer_agent_id"]) == candidate_id
                    or str(offer["sector"] or "").strip().lower()
                    in excluded_sectors
                ):
                    continue
                valid = (
                    offer["offer_status"] == "pending"
                    and offer["application_state"] == "negotiating"
                    and offer["job_status"] == "open"
                    and offer["firm_status"] in ("private", "listed")
                    and bool(offer["alive"])
                    and (self.e.engine_semantics_version != 21
                         or self.e.population.is_local(candidate_id, tick))
                    and not bool(offer["retired"])
                    and not bool(offer["employed"])
                    and int(offer["offered_wage"]) >= int(offer["posted_wage"])
                    and str(offer["candidate_currency"] or "USD")
                    == str(offer["firm_currency"] or "USD")
                )
                if (
                    candidate_id in excluded_agent_ids
                    or (
                        participant_agent_id is not None
                        and candidate_id == participant_agent_id
                    )
                ):
                    if valid:
                        participant_jobs.add(int(offer["job_id"]))
                        participant_candidates.add(candidate_id)
                    continue
                controlled_by_agent.setdefault(candidate_id, set()).add(
                    offer_id)
                if valid:
                    eligible_by_offer[offer_id] = offer

        eligible = [
            offer for offer in eligible_by_offer.values()
            if int(offer["job_id"]) not in participant_jobs
            and int(offer["candidate_agent_id"]) not in participant_candidates
        ]
        # Share the remaining headcount budget with firm-side recovery accepts
        # already present on founder decisions (not candidate-controlled).
        slots = self._workforce_recovery_firm_slots(tick)
        self._consume_accept_slots(
            [decision for decision in decisions
             if int(decision["agent_id"]) not in controlled_by_agent],
            slots, tick=tick,
        )
        for offer in eligible:
            firm_id = self._offer_firm_id(int(offer["offer_id"]))
            if firm_id is not None:
                offer["firm_id"] = firm_id
        selected_by_candidate = {
            int(offer["candidate_agent_id"]): int(offer["offer_id"])
            for offer in self._select_offers_within_firm_slots(
                [row for row in eligible if "firm_id" in row], slots)
        }
        for decision in decisions:
            candidate_id = int(decision["agent_id"])
            controlled_ids = controlled_by_agent.get(candidate_id)
            if not controlled_ids:
                continue
            envelope = decision.get("envelope") or {}
            actions = envelope.get("actions", [])
            selected_offer_id = selected_by_candidate.get(candidate_id)
            selected_action = None
            removed = []
            retained = []
            for action in actions:
                offer_id = (
                    positive_integer_id(action.get("offer_id"))
                    if isinstance(action, dict)
                    and action.get("type") == "accept_job_offer"
                    else None
                )
                if offer_id not in controlled_ids:
                    retained.append(action)
                    continue
                if (
                    selected_offer_id == offer_id
                    and selected_action is None
                ):
                    selected_action = dict(action)
                else:
                    removed.append(dict(action))
            if selected_action is not None:
                retained.append(selected_action)
            envelope["actions"] = retained
            if removed or selected_action is None:
                decision["candidate_acceptance_overrides"] = {
                    "removed": removed,
                    "selected_offer_id": selected_offer_id,
                }

    def _recovery_employment_target(
            self, actor_id: int, action: dict, phase: str) -> tuple[int, int, str] | None:
        """Return only a currently authorized, live recovery employment action."""
        action_type = str(action.get("type") or "")
        if action_type not in {
                "post_job", "post_qualified_job", "make_job_offer", "counter_job_offer",
                "accept_job_offer", "hire"}:
            return None
        try:
            if action_type in {"post_job", "post_qualified_job"}:
                firm_id = int(action.get("firm_id", 0))
                if firm_id <= 0:
                    firm_id = int(self.executor._owned_firm(actor_id) or 0)
                if firm_id <= 0 or not self.executor._controls_firm(actor_id, firm_id):
                    return None
                return firm_id, int(action.get("wage", -1)), action_type
            if action_type == "make_job_offer":
                if self.executor.engine_semantics_version < 6:
                    return None
                application_id = int(action.get("application_id", 0))
                application = self.executor._job_offer_application(application_id)
                if application is None:
                    return None
                if not self.executor._controls_firm(actor_id, int(application["firm_id"])):
                    return None
                if int(application["agent_id"]) == actor_id:
                    return None
                if not self.executor._alive(int(application["agent_id"])):
                    return None
                wage_cents = int(action.get("wage", -1))
                if wage_cents < 0 or not self.executor._job_currency_matches(application):
                    return None
                pending_offer = self.store.query_one(
                    "SELECT 1 FROM job_offers WHERE application_id=? AND status='pending' LIMIT 1",
                    (application_id,),
                )
                if pending_offer is not None:
                    return None
                return int(application["firm_id"]), wage_cents, action_type
            if action_type == "hire":
                if self.executor.engine_semantics_version >= 6 and phase != "FIXTURE":
                    return None
                application_id = int(action.get("application_id", 0))
                application = self.store.query_one(
                    "SELECT * FROM applications WHERE id=? AND state='pending'", (application_id,))
                if application is None or not self.executor._alive(int(application["agent_id"])):
                    return None
                job = self.store.query_one(
                    "SELECT firm_id,wage_cents FROM jobs WHERE id=? AND status='open'",
                    (int(application["job_id"]),))
                if job is None or not self.executor._controls_firm(actor_id, int(job["firm_id"])):
                    return None
                return int(job["firm_id"]), int(job["wage_cents"]), action_type
            if self.executor.engine_semantics_version < 6:
                return None
            offer_id = int(action.get("offer_id", 0))
            offer = self.executor._job_offer(offer_id)
            if (self.executor._job_offer_counterparty_error(actor_id, offer)
                    or not self.executor._alive(int(offer["agent_id"]))
                    or not self.executor._job_currency_matches(offer)):
                return None
            wage = (int(action.get("wage", -1))
                    if action_type == "counter_job_offer" else int(offer["wage_cents"]))
            return int(offer["firm_id"]), wage, action_type
        except (KeyError, IndexError, TypeError, ValueError):
            return None

    def _recovery_hiring_state(
            self, tick: int, firm_id: int,
            wage_cents: int) -> RecoveryHiringState | None:
        """Reassess live firm economics at the actual action wage."""
        firm = self.store.query_one("SELECT * FROM firms WHERE id=?", (firm_id,))
        if firm is None:
            return None
        recovery = self.ctx._firm_view(firm, tick).get("recovery")
        if not isinstance(recovery, dict) or not bool(recovery.get("active")):
            return None
        settings = recovery.get("settings")
        inputs = recovery.get("inputs")
        if not isinstance(settings, dict) or not isinstance(inputs, dict):
            return RecoveryHiringState(
                0, None, 0, 1, "recovery pricing inputs are invalid")
        try:
            floor = int(settings["wage_floor_cents"])
            assessment = assess_recovery(
                enabled=True,
                settings=settings,
                price_cents=int(inputs["price_cents"]),
                input_cost_cents=int(inputs["input_cost_cents"]),
                output_per_worker=int(inputs["output_per_worker"]),
                pay_interval_ticks=int(inputs["pay_interval_ticks"]),
                wage_cents=int(wage_cents),
                cash_cents=int(inputs["cash_cents"]),
                current_payroll_cents=int(inputs["current_payroll_cents"]),
                current_headcount=int(inputs["current_headcount"]),
                target_headcount=int(inputs["target_headcount"]),
                recent_sales_units=int(inputs["recent_sales_units"]),
                unmet_demand_units=int(inputs.get("unmet_demand_units", 0)),
            )
            max_hires = max(0, int(settings["max_hires_per_firm_per_period"]))
            open_vacancies = max(0, int(recovery.get("open_vacancies", 1)))
        except (KeyError, TypeError, ValueError):
            return RecoveryHiringState(
                0, None, 0, 1, "recovery pricing inputs are invalid")
        return RecoveryHiringState(
            floor, assessment, max_hires, open_vacancies, None)

    @staticmethod
    def _recovery_hire_approval_key(
            tick: int, actor_id: int, action: dict,
            phase: str) -> tuple[int, int, str, str, int] | None:
        action_type = str(action.get("type") or "")
        target_field = {
            "hire": "application_id",
            "accept_job_offer": "offer_id",
        }.get(action_type)
        if target_field is None:
            return None
        try:
            target_id = int(action.get(target_field, 0))
        except (TypeError, ValueError):
            return None
        if target_id <= 0:
            return None
        return int(tick), int(actor_id), str(phase), action_type, target_id

    def _recovery_pricing_target(
            self, actor_id: int, action: dict) -> tuple[int, int] | None:
        """Return a controlled firm's requested price, if this is one."""
        if str(action.get("type") or "") != "set_price":
            return None
        try:
            firm_id = int(action.get("firm_id", 0))
            if firm_id <= 0:
                firm_id = int(self.executor._owned_firm(actor_id) or 0)
            price_cents = int(action.get("price", 0))
        except (TypeError, ValueError):
            return None
        if firm_id <= 0 or not self.executor._controls_firm(actor_id, firm_id):
            return None
        return firm_id, price_cents

    def _recovery_price_floor(
            self, tick: int, firm_id: int) -> tuple[int | None, str | None] | None:
        """Return the live recovery price floor or a fail-closed reason."""
        firm = self.store.query_one("SELECT * FROM firms WHERE id=?", (firm_id,))
        if firm is None:
            return None
        recovery = self.ctx._firm_view(firm, tick).get("recovery")
        if not isinstance(recovery, dict) or not bool(recovery.get("active")):
            return None
        settings = recovery.get("settings")
        inputs = recovery.get("inputs")
        if not isinstance(settings, dict) or not isinstance(inputs, dict):
            return None, "recovery pricing inputs are invalid"
        try:
            floor = int(settings["wage_floor_cents"])
            minimum_prices = [minimum_viable_price_cents(
                input_cost_cents=int(inputs["input_cost_cents"]),
                output_per_worker=int(inputs["output_per_worker"]),
                pay_interval_ticks=int(inputs["pay_interval_ticks"]),
                wage_cents=floor,
                settings=settings,
            )]
            for employment in self.store.query(
                    "SELECT wage_cents,pay_interval_ticks FROM employments "
                    "WHERE firm_id=? AND status='active' ORDER BY id", (firm_id,)):
                minimum_prices.append(minimum_viable_price_cents(
                    input_cost_cents=int(inputs["input_cost_cents"]),
                    output_per_worker=int(inputs["output_per_worker"]),
                    pay_interval_ticks=int(employment["pay_interval_ticks"]),
                    wage_cents=int(employment["wage_cents"]),
                    settings=settings,
                ))
        except (KeyError, TypeError, ValueError):
            return None, "recovery pricing inputs are invalid"
        if any(value is None for value in minimum_prices):
            return None, "nonpositive output cannot support a recovery wage"
        return max(int(value) for value in minimum_prices), None

    def _pre_recovery_employment_action(
            self, tick: int, actor_id: int, action: dict, phase: str) -> str | None:
        self._reset_recovery_hire_count(tick)
        approval_key = self._recovery_hire_approval_key(
            tick, actor_id, action, phase)
        if approval_key is not None:
            self._recovery_approved_hires.pop(approval_key, None)
        target = self._recovery_employment_target(actor_id, action, phase)
        if target is not None:
            firm_id, wage_cents, action_type = target
            state = self._recovery_hiring_state(tick, firm_id, wage_cents)
            if state is not None:
                if state.error is not None:
                    return f"recovery policy rejects action: {state.error}"
                if (state.assessment is None
                        or state.wage_floor_cents <= 0
                        or wage_cents < state.wage_floor_cents):
                    return "recovery policy rejects a wage below the configured floor"
                if state.assessment.allowed_new_hires < 1:
                    return f"recovery policy rejects action: {state.assessment.reason}"
                if action_type in {"post_job", "post_qualified_job"} and state.open_vacancies > 0:
                    return "recovery policy rejects duplicate live vacancy"
                if (action_type in {"hire", "accept_job_offer"}
                        and self._recovery_completed_hires.get(firm_id, 0)
                        >= state.max_hires):
                    return "recovery policy rejects hire cap for this period"
                if approval_key is not None:
                    self._recovery_approved_hires[approval_key] = firm_id

        pricing_target = self._recovery_pricing_target(actor_id, action)
        if pricing_target is None:
            return None
        firm_id, requested_price = pricing_target
        constraint = self._recovery_price_floor(tick, firm_id)
        if constraint is None:
            return None
        minimum_price, error = constraint
        if error is not None:
            return f"recovery policy rejects price: {error}"
        if requested_price < int(minimum_price):
            return "recovery policy rejects price below the recovery wage margin"
        return None

    def _post_recovery_employment_action(
            self, tick: int, actor_id: int, action: dict, phase: str, result: dict) -> None:
        approval_key = self._recovery_hire_approval_key(
            tick, actor_id, action, phase)
        approved_firm_id = (
            self._recovery_approved_hires.pop(approval_key, None)
            if approval_key is not None else None
        )
        if approved_firm_id is None or not result.get("ok"):
            return
        employment_id = int(result.get("employment_id") or 0)
        if employment_id <= 0:
            return
        employment = self.store.query_one(
            "SELECT firm_id,wage_cents FROM employments WHERE id=?", (employment_id,))
        if employment is None:
            return
        firm_key = int(employment["firm_id"])
        if firm_key != approved_firm_id:
            return
        self._recovery_completed_hires[firm_key] = (
            self._recovery_completed_hires.get(firm_key, 0) + 1)

    def _reset_recovery_hire_count(self, tick: int) -> None:
        if getattr(self, "_recovery_hire_tick", None) != int(tick):
            self._recovery_hire_tick = int(tick)
            self._recovery_completed_hires = {}
            self._recovery_approved_hires = {}
        elif not hasattr(self, "_recovery_completed_hires"):
            self._recovery_completed_hires = {}
        if not hasattr(self, "_recovery_approved_hires"):
            self._recovery_approved_hires = {}
