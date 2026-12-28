"""Deterministic night-close, market, finalize, reconciliation, and arrival phases."""
from __future__ import annotations

import json
import random
from pathlib import Path


from engine.ledger import (
    Leg,
    ReconciliationError,
    SYS_EXTERNAL,
)
from engine.semantics import (
    DISTRESS_CREDIT_GROWTH_SEMANTICS_VERSION,
    PUBLIC_DISCLOSURE_AND_LABOR_SEMANTICS_VERSION,
)
from engine.keyed_random import daily_draw, daily_seed, person_key
from agents.personas.library import (
    configured_outlet_ids, sample_arrival_persona,
)
from .recovery import recovery_settings
from .phases import (
    LEGACY_PHASE_SPECS,
    STANDARD_PHASE_SPECS,
    SEMANTICS_8_PHASE_SPECS,
)
from observability import get_logger

LEGACY_PHASES = tuple(spec.name for spec in LEGACY_PHASE_SPECS)
PHASES = tuple(spec.name for spec in STANDARD_PHASE_SPECS)
SEMANTICS_8_PHASES = tuple(spec.name for spec in SEMANTICS_8_PHASE_SPECS)
logger = get_logger("world")




class _WorldPhasesMixin:
    def _phase_night_close(self, tick: int) -> None:
        e = self.economy
        if self.runtime.inventory_audit is not None:
            self.runtime.inventory_audit.open_tick(tick)
        # A legacy semantics-7 run may opt into a forward-only supply recovery.
        # Its one-time endowment is a normal balanced ledger transaction and is
        # applied before payroll/production at the configured untouched tick.
        self._apply_supply_recovery_recapitalization(tick)
        self._enforce_workforce_recovery_job_floor(tick)
        if 12 <= self.engine_semantics_version < 18:
            # Fixed-slot presence is resolved before production. An office
            # appointment removes a worker from output, but not from payroll.
            e.city.run_nightly(tick)
        # Interest on savings (annual rate ≈ policy - 200bps, floored at 0).
        self._accrue_savings_interest(tick)
        # Loan payments + defaults.
        e.bank.process_due_loans(tick)
        # Semantics 31+: nightly credit recovery, rent arrears, and eviction/shelter state
        # runs before lifecycle health hazards and routine shelter lease assignment.
        if self.engine_semantics_version >= DISTRESS_CREDIT_GROWTH_SEMANTICS_VERSION:
            e.credit_bureau.run_nightly(tick)
        # Payroll.
        if self.engine_semantics_version < 18:
            e.firms.process_payroll(tick)
        # Production.
        if self.engine_semantics_version < 18:
            e.firms.produce(tick)
        # Lifecycle draws (illness, deaths + estates, aging, retirement, births).
        from engine.education import EducationError
        try:
            e.lifecycle.run_nightly(tick)
        except EducationError as error:
            raise ReconciliationError(f"tick {tick} NIGHT_CLOSE: {error}") from error
        # Government: unemployment benefits + periodic elections (P1 R12).
        e.gov.run_nightly(tick)
        # VC portfolio sweep: write-offs + stale pitches (P1 R13).
        e.vc.run_nightly(tick)
        # v2 legal kernel: activate contracts, detect due breaches, and expire orders.
        if self.engine_semantics_version >= 4:
            e.legal.run_nightly(tick)
            e.information.run_nightly(tick)
            e.politics.run_nightly(tick)
            if self.engine_semantics_version >= 5:
                e.regions.run_nightly(tick)
        if self.engine_semantics_version >= 17:
            e.families.run_nightly(tick)
        if self.engine_semantics_version >= 11:
            e.cognition.run_nightly(tick)
        # Arrivals due today (stable population).
        self._spawn_due_arrivals(tick)
        from engine.personal_names import assign_personal_names
        assign_personal_names(self.store, self.config, tick)
        # Bank liquidity check: any open bank below required reserves seeks support.
        if self.engine_semantics_version < 18:
            self._bank_liquidity_sweep(tick)
        # Shock evaluation.
        self.shocks.evaluate(tick)
        if self.engine_semantics_version >= 15:
            e.households.register_new_people(tick)
            e.households.reconcile_residence(tick)
            e.households.reconcile_custody(tick)
        if self.engine_semantics_version >= 20:
            e.legal_representation.reconcile(tick)
            e.business_control.refresh_custody(tick)
            if e.packs.is_enabled("estates"):
                e.project_rights.refresh(tick)
        if self.engine_semantics_version >= 18:
            # Resolve population and location before allocating this day's time.
            e.city.run_nightly(tick)
            e.daily_time.prepare_day(tick)
            try:
                e.education.settle_day(tick)
            except EducationError as error:
                raise ReconciliationError(f"tick {tick} NIGHT_CLOSE: {error}") from error
            e.firms.process_payroll(tick)
            from engine.production_network import ProductionError
            try:
                e.firms.produce(tick)
            except ProductionError as error:
                raise ReconciliationError(f"tick {tick} NIGHT_CLOSE: {error}") from error
            self._bank_liquidity_sweep(tick)
        if self.engine_semantics_version >= 30:
            from world.directed_trust import DirectedTrustService
            trust_svc = DirectedTrustService(self.store, self.config)
            if (
                trust_svc.cfg["enabled"]
                and trust_svc.cfg["decay_bps_per_tick"] > 0
                and trust_svc.has_table()
            ):
                trust_svc.decay_all(tick=tick)
        if self.engine_semantics_version < 2:
            # Markerless historical databases retain their original tick contract.
            self.metrics.snapshot(tick)
            self.oracle.resolve_open(tick)
        self.economy.ballots.open_day(tick)
        self.economy.packs.run_phase_hook("on_night_close", self.economy, tick)
        # Reconcile scheduled/opening mechanics before any LLM decisions.
        self._assert_reconciled(tick, "NIGHT_CLOSE")

    def _apply_supply_recovery_recapitalization(self, tick: int) -> None:
        firms_config = self.config.get("firms", {})
        activation_tick = firms_config.get(
            "workforce_recovery_recapitalization_tick")
        if activation_tick is None or int(tick) < int(activation_tick):
            return
        if self.store.query_one(
                "SELECT 1 FROM events "
                "WHERE kind='supply_recovery_recapitalization_applied' LIMIT 1"):
            return

        target_headcount = max(0, int(firms_config.get(
            "workforce_recovery_target_headcount",
            firms_config.get("target_headcount", 0),
        )))
        capital_per_worker = max(0, int(firms_config.get(
            "workforce_recovery_capital_per_worker_cents", 0)))
        target_capital = target_headcount * capital_per_worker
        excluded = [
            str(value).strip().lower()
            for value in firms_config.get(
                "workforce_recovery_excluded_sectors",
                ["health", "insurance"],
            )
        ]
        where = "status IN ('private','listed')"
        params: list[object] = []
        if excluded:
            where += (
                " AND lower(COALESCE(sector,'')) NOT IN ("
                + ",".join("?" for _ in excluded)
                + ")"
            )
            params.extend(excluded)
        eligible = self.store.query(
            "SELECT id,account_id,currency_code,sector FROM firms "
            f"WHERE {where} ORDER BY id",
            params,
        )

        total_endowment = 0
        funded_firms = 0
        for firm in eligible:
            account_id = int(firm["account_id"])
            previous_balance = self.economy.ledger.balance(account_id)
            shortfall = max(0, target_capital - previous_balance)
            if shortfall <= 0:
                continue
            currency = str(firm["currency_code"] or "USD")
            external = self.economy.ledger.system_account(
                SYS_EXTERNAL, currency_code=currency)
            self.economy.ledger.post(
                tick,
                "supply_recovery_recapitalization",
                [
                    Leg(account_id, shortfall, "legacy operating-capital correction"),
                    Leg(external, -shortfall, "external recovery endowment"),
                ],
                memo=f"forward-only supply recovery firm {int(firm['id'])}",
            )
            self.store.log_event(
                tick,
                "supply_recovery_recapitalized",
                {
                    "firm_id": int(firm["id"]),
                    "sector": str(firm["sector"] or ""),
                    "currency_code": currency,
                    "previous_balance_cents": previous_balance,
                    "target_balance_cents": target_capital,
                    "endowment_cents": shortfall,
                    "source_account": SYS_EXTERNAL,
                },
                phase="NIGHT_CLOSE",
                subject_type="firm",
                subject_id=int(firm["id"]),
                importance=2.5,
            )
            total_endowment += shortfall
            funded_firms += 1

        self.store.log_event(
            tick,
            "supply_recovery_recapitalization_applied",
            {
                "activation_tick": int(activation_tick),
                "eligible_firms": len(eligible),
                "funded_firms": funded_firms,
                "target_headcount": target_headcount,
                "capital_per_worker_cents": capital_per_worker,
                "target_balance_cents": target_capital,
                "total_endowment_cents": total_endowment,
                "excluded_sectors": excluded,
            },
            phase="NIGHT_CLOSE",
            importance=3.0,
        )

    def _enforce_workforce_recovery_job_floor(self, tick: int) -> None:
        firms_config = self.config.get("firms", {})
        activation_tick = firms_config.get(
            "workforce_recovery_wage_floor_activation_tick")
        operational_tick = firms_config.get(
            "workforce_recovery_operational_activation_tick")
        if (
            activation_tick is None
            or operational_tick is None
            or tick < int(activation_tick)
        ):
            return
        minimum_wage = max(0, int(firms_config.get(
            "workforce_recovery_min_wage_cents", 0)))
        excluded = {
            str(value).strip().lower()
            for value in firms_config.get(
                "workforce_recovery_excluded_sectors",
                ["health", "insurance"],
            )
        }
        self.economy.labor.enforce_wage_floor(
            tick,
            operational_tick=int(operational_tick),
            minimum_wage=minimum_wage,
            excluded_sectors=excluded,
            phase="NIGHT_CLOSE",
        )

    def _phase_finalize(self, tick: int) -> None:
        self.economy.ballots.close_day(tick)
        if self.engine_semantics_version >= 12:
            # Civic maintenance stays inside the existing single-writer phase.
            self.economy.city.finalize(tick)
        if self.engine_semantics_version >= 15:
            self.economy.households.register_new_people(tick)
            self.economy.households.reconcile_residence(tick)
            self.economy.households.reconcile_custody(tick)
            from engine.households import HouseholdError
            try:
                self.economy.households.record_census(tick)
            except HouseholdError as error:
                raise ReconciliationError(f"tick {tick} FINALIZE: {error}") from error
        self.economy.urban.finalize(tick)
        if self.engine_semantics_version >= DISTRESS_CREDIT_GROWTH_SEMANTICS_VERSION:
            self.economy.distress.finalize(tick)
            self.economy.urban.snapshot(tick)
        from engine.education import EducationError
        try:
            with self.store.event_phase_override("FINALIZE"):
                self.economy.education.reconcile(tick, end_of_day=True)
        except EducationError as error:
            raise ReconciliationError(f"tick {tick} FINALIZE: {error}") from error
        self.economy.packs.run_phase_hook("on_finalize", self.economy, tick)
        if self.engine_semantics_version >= 24:
            from engine.production_network import ProductionError
            try:
                self.economy.city.finalize_housing(tick)
            except ProductionError as error:
                raise ReconciliationError(f"tick {tick} FINALIZE: {error}") from error
        if self.engine_semantics_version >= DISTRESS_CREDIT_GROWTH_SEMANTICS_VERSION:
            self.economy.city_growth.snapshot(tick)
        # Tick-T metrics describe the completed day, including its settled actions.
        self.metrics.snapshot(tick)
        # Predictions resolve against completed-day state.
        self.oracle.resolve_open(tick)
        # The completed-tick invariant includes every action settled today.
        self._assert_reconciled(tick, "FINALIZE")
        if self.runtime.inventory_audit is not None:
            self.runtime.inventory_audit.close_tick(tick)
        if self.engine_semantics_version >= 8:
            domains = [
                "summary", "events", "communications", "causal", "snapshot",
            ]
            if self.engine_semantics_version >= 12:
                domains.extend(["city", "attention"])
            self.store.execute(
                "INSERT OR IGNORE INTO projection_commits (tick,phase,domains_json) "
                "VALUES (?,'FINALIZE',?)",
                (
                    int(tick),
                    json.dumps(domains, separators=(",", ":")),
                ),
            )

    def _assert_reconciled(self, tick: int, phase: str) -> None:
        if self.engine_semantics_version >= 20:
            from engine.business_control import BusinessControlError
            try:
                self.economy.business_control.check_invariants()
            except BusinessControlError as error:
                raise ReconciliationError(f"tick {tick} {phase}: {error}") from error
        if self.engine_semantics_version >= 19:
            from engine.estates import EstateError
            try:
                if self.economy.packs.is_enabled("estates"):
                    self.economy.cash_estates.check_invariants()
                    if self.engine_semantics_version >= 20:
                        self.economy.estate_cases.check_invariants()
                        self.economy.project_rights.check_invariants()
                if self.engine_semantics_version >= 20:
                    self.economy.legal_awards.check_invariants()
            except EstateError as error:
                raise ReconciliationError(f"tick {tick} {phase}: {error}") from error
        if self.engine_semantics_version >= 18:
            from engine.daily_time import TimeBudgetError
            from engine.earned_wages import WageClaimError
            from engine.education import EducationError
            from engine.production_network import ProductionError
            try:
                self.economy.daily_time.check_invariants()
                self.economy.earned_wages.check_invariants()
                self.economy.education.check_invariants(tick=tick)
                self.economy.production_network.check_invariants(tick=tick)
                self.economy.housing.check_invariants(
                    tick=tick, completed_through=tick if phase == "FINALIZE" else self.store.tick)
            except (TimeBudgetError, WageClaimError, EducationError, ProductionError) as error:
                raise ReconciliationError(f"tick {tick} {phase}: {error}") from error
        if self.engine_semantics_version >= 15:
            from engine.households import HouseholdError
            try:
                self.economy.households.check_invariants(tick)
            except HouseholdError as error:
                raise ReconciliationError(f"tick {tick} {phase}: {error}") from error
        if self.engine_semantics_version >= DISTRESS_CREDIT_GROWTH_SEMANTICS_VERSION:
            try:
                self.economy.distress.check_invariants()
            except RuntimeError as error:
                raise ReconciliationError(f"tick {tick} {phase}: {error}") from error
        self.economy.packs.run_phase_hook("on_reconcile", self.economy, tick, phase)
        ok, diag = self.economy.ledger.reconcile()
        if not ok:
            dump_path = Path(self.store.path).with_suffix(f".halt_t{tick}.json")
            dump_path.write_text(json.dumps(diag, indent=2))
            exc = ReconciliationError(
                f"tick {tick} {phase}: books do not reconcile → {dump_path}")
            exc.diagnostic = diag
            raise exc

    def _accrue_savings_interest(self, tick: int) -> None:
        rate_bps = max(0, self.economy.policy_rate_bps() - 200)
        if rate_bps <= 0:
            return
        daily = rate_bps / 10000.0 / 365.0
        rows = self.store.query_tuples(
            "SELECT a.id, a.balance_cents, b.equity_account_id "
            "FROM accounts a JOIN banks b ON b.id=a.bank_id "
            "WHERE a.kind='savings' AND a.balance_cents>0 AND b.status='open'"
        )
        transfers: list[tuple[int, int, int]] = []
        append = transfers.append
        cap_to_equity = (
            self.economy.ledger.enforce_non_negative_balances
            and not self.economy.ledger.allow_negative_equity
        )
        remaining_equity: dict[int, int] = {}
        for acct_id, bal_cents, eq_id in rows:
            interest = int(bal_cents * daily)
            if interest <= 0:
                continue
            eq_int = int(eq_id)
            if cap_to_equity:
                if eq_int not in remaining_equity:
                    remaining_equity[eq_int] = max(0, self.economy.ledger.balance(eq_int))
                interest = min(interest, remaining_equity[eq_int])
                if interest <= 0:
                    continue
                remaining_equity[eq_int] -= interest
            # Legacy Semantics 1-20 allows equity to go negative (a weak bank);
            # Kernel v2 enforces strict non-negativity on every non-external account.
            append((int(acct_id), eq_int, interest))
        if transfers:
            self.economy.ledger.post_pair_transfers_batch(
                tick,
                "savings_interest",
                transfers,
                credit_memo="interest",
                debit_memo="interest expense",
            )

    def _bank_liquidity_sweep(self, tick: int) -> None:
        for b in self.store.query("SELECT * FROM banks WHERE status='open'"):
            bid = int(b["id"])
            cb = self.economy.central_bank_reserve_acct(
                str(b["currency_code"] or "USD"))
            required = int(self.economy.bank.deposits(bid) *
                           int(b["reserve_requirement_bps"]) / 10000)
            net_reserves = (
                self.economy.bank.reserves(bid)
                - self.economy.bank.clearing_overdraft_cents(bid)
            )
            shortfall = required - net_reserves
            if self.economy.bank.funding_policy is not None:
                shortfall = self.economy.bank.funding_shortfall(bid)
                shortfall -= self.economy.bank.capital_liquidity_support(tick, bid, shortfall)
            if shortfall > 0:
                supported = False
                if cb is not None:
                    supported = self.economy.bank.attempt_liquidity_support(
                        tick, bid, shortfall, cb,
                        require_authorized_decision=self.engine_semantics_version >= 6,
                        phase="NIGHT_CLOSE", source="night_close")
                # ``None`` is a durable semantics-6 request awaiting the normal
                # MORNING decision/EXECUTION proposal path. Only an explicit
                # legacy denial or missing central bank fails immediately.
                if supported is False:
                    self.economy.bank.fail_bank(tick, bid)
        if self.economy.bank.funding_policy is not None:
            # A later bank's interbank support must not invalidate an earlier
            # decision to retire a now-funded request. Check all live needs last.
            for row in self.store.query("SELECT id FROM banks WHERE status='open' ORDER BY id"):
                self.economy.bank.resolve_satisfied_liquidity_request(tick, row["id"], phase="NIGHT_CLOSE")

    def _phase_market(self, tick: int) -> None:
        self.economy.households.provision_children(tick)
        for f in self.store.query("SELECT id FROM firms WHERE status='listed'"):
            self.economy.exchange.match_firm(tick, int(f["id"]))
        self.economy.exchange.expire_session(tick)
        if self.engine_semantics_version >= 5:
            self.economy.regions.match_fx(tick)
        recovery = recovery_settings(self.config)
        recovery_active = (
            bool(recovery["enabled"])
            and int(tick) >= int(recovery["activation_tick"])
        )
        terminalize_stale_applications = (
            recovery_active
            or self.engine_semantics_version >= PUBLIC_DISCLOSURE_AND_LABOR_SEMANTICS_VERSION
            or bool((self.config.get("firms") or {}).get("terminalize_stale_applications", False))
        )
        self.economy.labor.expire_stale_jobs(
            tick,
            terminalize_stale_applications=terminalize_stale_applications,
            phase="MARKET")
        # Expire stale pending loan applications (older than a week).
        self.economy.bank.expire_stale_applications(tick, max_age_ticks=7)
        self.economy.packs.run_phase_hook("on_market", self.economy, tick)

    # ── arrivals (R11: minted from population_inflow, visible + conserved) ────
    def _spawn_due_arrivals(self, tick: int) -> None:
        due_ids = self.economy.lifecycle.pending_arrivals(tick)
        if not due_ids:
            return
        banks = [int(r["id"]) for r in self.store.query("SELECT id FROM banks WHERE status='open'")]
        if self.engine_semantics_version >= 16:
            banks.sort()
        if not banks:
            return
        outlets = self.config.get("outlets", [{"id": 1}, {"id": 2}])
        outlet_ids = configured_outlet_ids(outlets)
        for sched_id in due_ids:
            arrival_key = None
            if self.engine_semantics_version >= 16:
                arrival_key = self.store.scalar(
                    "SELECT json_extract(payload_json,'$.random_key') FROM events WHERE id=?", (sched_id,))
                if not arrival_key:
                    raise ValueError("Semantics 16 arrival schedule lacks its random identity")
                p = sample_arrival_persona(random.Random(daily_seed(
                    int(self.config.get("seed", 42)), "arrival.persona", tick, arrival_key)), outlet_ids)
            elif self.engine_semantics_version >= 7:
                p = sample_arrival_persona(self.persona_prng, outlet_ids)
            else:
                p = self._sample_persona(self.persona_prng, n_outlets=len(outlets))
            external_identity = self.runtime.external.arrival_overrides(sched_id)
            # The public identity is decided once so the agents row and the
            # public arrival event never disagree about who moved to town.
            arrival_name = (
                external_identity["name"] if external_identity else p.name)
            arrival_occupation = (
                external_identity["occupation"]
                if external_identity and external_identity["occupation"]
                else p.occupation)
            region_id = self.economy.regions.region_for_new_citizen() \
                if self.economy.regions.enabled else None
            bank_rng = (random.Random(daily_seed(int(self.config.get("seed", 42)),
                        "arrival.bank", tick, arrival_key)) if arrival_key else self.engine_prng)
            bank_id = self.economy.regions.bank_for_region(banks, region_id, rng=bank_rng) \
                if self.economy.regions.enabled else bank_rng.choice(banks)
            currency = self.economy.regions.currency_for_region(region_id)
            baseline_core = (
                self.engine_semantics_version >= 7
                and bool(self.config.get("population", {}).get(
                    "baseline_citizens_core", False))
                and not self.economy.regions.enabled)
            from engine.arrivals import admit_arrival_citizen, seed_arrival_ties_and_beliefs
            housing_cost = max(0, int(self.config.get("lifecycle", {}).get(
                "housing_cost_cents", 75_000)))
            agent_id, checking_cents, savings_cents = admit_arrival_citizen(
                self.economy,
                tick=tick,
                arrival_name=arrival_name,
                arrival_occupation=arrival_occupation,
                persona=p,
                bank_id=bank_id,
                region_id=region_id,
                currency=currency,
                baseline_core=baseline_core,
                arrival_key=arrival_key,
                housing_cost_cents=housing_cost,
                engine_semantics_version=self.engine_semantics_version,
            )
            # Social ties to a few residents + starting beliefs.
            residents = [int(r["id"]) for r in self.store.query(
                "SELECT id FROM agents WHERE alive=1 AND id<>? ORDER BY id", (agent_id,))]
            if arrival_key:
                seed = int(self.config.get("seed", 42))
                resident_keys = {other: person_key(self.store, other) for other in residents}
                contacts = sorted(residents, key=lambda other: (
                    daily_seed(seed, "arrival.contact", tick, arrival_key, resident_keys[other]),
                    resident_keys[other]))[:3]
            else:
                contacts = self.engine_prng.sample(residents, min(3, len(residents)))
            weighted_contacts = [
                (
                    other,
                    (
                        0.2 + 0.5 * daily_draw(
                            seed, "arrival.tie_weight", tick, arrival_key, resident_keys[other]
                        )
                        if arrival_key
                        else self.engine_prng.uniform(0.2, 0.7)
                    ),
                )
                for other in contacts
            ]
            seed_arrival_ties_and_beliefs(
                self.store,
                tick=tick,
                agent_id=agent_id,
                weighted_contacts=weighted_contacts,
                bank_ids=banks,
            )
            self.runtime.mem.observe(agent_id, tick,
                                     "I just moved to town. I need to find work and settle in.",
                                     importance=3.0, entities=["self", "arrival"])
            self.store.log_event(
                tick, "job_search_started", {"agent_id": agent_id, "reason": "arrival"},
                phase="NIGHT_CLOSE", subject_type="agent", subject_id=agent_id,
                importance=1.5)
            self.runtime.external.bind_arrival(sched_id, agent_id, tick)
            arrival_payload = {
                "agent_id": agent_id, "name": arrival_name,
                "occupation": arrival_occupation,
                "schedule_event_id": sched_id}
            if self.engine_semantics_version >= 7:
                arrival_payload.update({
                    "checking_cents": checking_cents,
                    "savings_cents": savings_cents,
                })
            self.store.log_event(tick, "arrival", arrival_payload, phase="NIGHT_CLOSE",
                subject_type="agent", subject_id=agent_id, importance=2.0)
            self.economy.households.register_person(tick, agent_id, "arrival")
