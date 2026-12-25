"""Context + prompt assembly (TECH-SPEC §6).

`ContextBuilder` gathers everything an agent needs to decide — persona, state,
beliefs, retrieved memories, today's news, things heard — into one structured
`context` dict. That dict is consumed two ways:
  • scripted policies read it directly (offline runs);
  • `render_prompt` turns it into the cached system prefix + a per-wakeup user
    message for real LLMs.
Both paths therefore see identical information, so switching providers can't change
what an agent knew.
"""
from __future__ import annotations

import json
from typing import Optional

from communications.projections import AgentKnowledgeProjection
from engine.core import Economy
from engine.keyed_random import policy_seed
from engine.legal import DECISION_ROLES
from engine.recovery import recovery_settings
from engine.semantics import FIRM_FINANCE_SEMANTICS_VERSION, semantics_version
from engine.store import load_json
from llm.decision_config import POLICY_VERSION_V4
from .memory import Memory
from .prompt_constants import (
    DEFAULT_ENTREPRENEURSHIP_SECTORS,
    INSTITUTIONAL_DECISION_ROLES,
    NON_GOODS_FIRM_SECTORS,
    _OPERATIONAL_EVENT_KINDS,
    _OPERATIONAL_EVENT_KINDS_SORTED,
    _render_cents,
    _seed,
)
from .prompt_context_citizen import _PromptCitizenContextMixin
from .prompt_context_firms import _PromptFirmContextMixin
from .prompt_context_markets import _PromptMarketContextMixin
from .prompt_context_roles import _PromptRoleContextMixin
from .prompt_renderer import _PromptRendererMixin
from .prompt_slices import SYSTEM_PREFIX


__all__ = [
    "ContextBuilder",
    "DEFAULT_ENTREPRENEURSHIP_SECTORS",
    "INSTITUTIONAL_DECISION_ROLES",
    "NON_GOODS_FIRM_SECTORS",
    "SYSTEM_PREFIX",
    "_OPERATIONAL_EVENT_KINDS",
    "_OPERATIONAL_EVENT_KINDS_SORTED",
    "_render_cents",
    "_seed",
]


class ContextBuilder(
    _PromptCitizenContextMixin,
    _PromptMarketContextMixin,
    _PromptFirmContextMixin,
    _PromptRoleContextMixin,
    _PromptRendererMixin,
):
    def __init__(self, economy: Economy, memory: Memory, config: dict):
        self.e = economy
        self.store = economy.store
        self.mem = memory
        self.config = config
        self.institutional_role_purposes = bool(
            config.get("llm", {}).get("institutional_role_purposes", False))
        self.local_currency_action_surfaces = bool(
            config.get("llm", {}).get("local_currency_action_surfaces", False))
        self.engine_semantics_version = semantics_version(config, default=2)
        behavior = config.get("behavior", {})
        self.inventory_aware_shopping = bool(
            behavior.get("inventory_aware_shopping", False))
        activation_tick = behavior.get(
            "inventory_aware_shopping_activation_tick")
        self.inventory_aware_shopping_activation_tick = (
            int(activation_tick) if activation_tick is not None else None)
        include_staff = behavior.get("inventory_aware_shopping_include_staff", False)
        if not isinstance(include_staff, bool):
            raise ValueError("behavior.inventory_aware_shopping_include_staff must be a boolean")
        self.inventory_shopper_kinds = (
            ("citizen", "staff") if include_staff else ("citizen",))
        reserve_bps = behavior.get("inventory_aware_shopping_reserve_bps", 0)
        if (isinstance(reserve_bps, bool) or not isinstance(reserve_bps, int)
                or not 0 <= reserve_bps < 10_000):
            raise ValueError(
                "behavior.inventory_aware_shopping_reserve_bps must be an integer from 0 to 9999")
        self.inventory_aware_shopping_reserve_bps = reserve_bps
        self._decision_cohort_tick: int | None = None
        self._decision_shoppers_by_region: dict[int | None, int] = {}
        self._cadence_cache: dict[str, dict] = {}
        self._diet_cache: dict[str, frozenset[int]] = {}
        self._recovery_cache_tick: int | None = None
        self._recovery_cache_value: dict | None = None
        self.communication_projection = AgentKnowledgeProjection(self.store, config)
        self.citizen_bank_visibility = str(
            config.get("information", {}).get(
                "citizen_bank_visibility", "full_balance_sheet"))
        if self.citizen_bank_visibility not in {
                "public_status", "full_balance_sheet"}:
            raise ValueError(
                "information.citizen_bank_visibility must be public_status or "
                "full_balance_sheet")

    def _service_sector_prompts_active(self) -> bool:
        config = getattr(self, "config", None) or {}
        sem_ver = int(
            getattr(
                self,
                "engine_semantics_version",
                config.get("engine_semantics_version") or 2,
            )
        )
        return sem_ver >= 28 or bool(
            (config.get("firms") or {}).get("service_sector_prompts", False)
        )

    def _active_recovery_settings(self, tick: int) -> dict | None:
        """Return the opt-in supply profile only after its activation tick."""
        t = int(tick)
        if self._recovery_cache_tick == t:
            return self._recovery_cache_value
        settings = recovery_settings(self.config)
        value = settings if (bool(settings["enabled"]) and t >= int(settings["activation_tick"])) else None
        self._recovery_cache_tick = t
        self._recovery_cache_value = value
        return value

    def _parse_cadence(self, raw) -> dict:
        if not raw:
            return {}
        if isinstance(raw, dict):
            return raw
        cached = self._cadence_cache.get(raw)
        if cached is not None:
            return cached
        parsed = load_json(raw, {}) or {}
        if len(self._cadence_cache) < 256:
            self._cadence_cache[raw] = parsed
        return parsed

    def _parse_diet(self, raw) -> frozenset[int]:
        if not raw or raw == "[]":
            return frozenset()
        if isinstance(raw, str):
            cached = self._diet_cache.get(raw)
            if cached is not None:
                return cached
            parsed = frozenset(int(x) for x in (load_json(raw, ()) or ()))
            if len(self._diet_cache) < 256:
                self._diet_cache[raw] = parsed
            return parsed
        return frozenset(int(x) for x in (load_json(raw, ()) or ()))

    def _ws(self, tick: Optional[int] = None, *, agent_id: Optional[int] = None):
        ws = getattr(getattr(self, "e", None), "world_state", None)
        if ws is None or not ws.valid:
            return None
        if tick is not None and ws.tick != int(tick):
            return None
        if (
            agent_id is not None
            and ws.cohort_agent_ids is not None
            and int(agent_id) not in ws.cohort_agent_ids
        ):
            return None
        return ws

    # ── public: assemble per-role context ────────────────────────────────────
    def prepare_decision_cohort(self, agents, tick: int) -> None:
        """Cache the morning shopper cohort and hydrate per-tick WorldState."""
        shoppers: dict[int | None, int] = {}
        for agent in agents:
            if (
                agent["kind"] not in self.inventory_shopper_kinds
                or not bool(agent["alive"])
                or agent["health"] == "critical"
            ):
                continue
            region_id = (
                int(agent["region_id"])
                if self.local_currency_action_surfaces
                and agent["region_id"] is not None
                else None
            )
            shoppers[region_id] = shoppers.get(region_id, 0) + 1
        self._decision_cohort_tick = int(tick)
        self._decision_shoppers_by_region = shoppers
        ws = getattr(getattr(self, "e", None), "world_state", None)
        if ws is not None and ws.enabled:
            ws.hydrate(
                int(tick),
                cohort_ids=(int(agent["id"]) for agent in agents),
                business_control_table=self.e.business_control.table,
                business_control_column=self.e.business_control.column,
                semantics_version=self.engine_semantics_version,
                include_memories=True,
            )

    def _workforce_recovery_enabled(
            self, tick: int, sector: str | None = None) -> bool:
        firms = self.config.get("firms", {})
        excluded = {
            str(value).strip().lower()
            for value in firms.get(
                "workforce_recovery_excluded_sectors",
                ["health", "insurance"],
            )
        }
        if sector is not None and str(sector).strip().lower() in excluded:
            return False
        if bool(firms.get("recruit_to_target", False)):
            return True
        activation_tick = firms.get("workforce_recovery_activation_tick")
        return (
            activation_tick is not None
            and tick >= int(activation_tick)
        )

    def _operational_workforce_recovery_enabled(
            self, tick: int, sector: str | None = None) -> bool:
        if not self._workforce_recovery_enabled(tick, sector):
            return False
        activation_tick = self.config.get("firms", {}).get(
            "workforce_recovery_operational_activation_tick")
        return (
            activation_tick is not None
            and tick >= int(activation_tick)
        )

    def build(self, agent_row, tick: int, *, firm_id: int | None = None,
              retrieve_memories: bool = True, read_only: bool = False) -> dict:
        role = agent_row["role"]
        if role == "central_banker":
            ctx = self._central_banker_context(agent_row, tick)
        elif role == "credit_officer":
            ctx = self._credit_officer_context(agent_row, tick)
        elif role == "vc_partner":
            ctx = self._vc_partner_context(agent_row, tick)
        elif role == "lawyer":
            ctx = self._lawyer_context(agent_row, tick, retrieve_memories=retrieve_memories, read_only=read_only)
        else:
            recovery = self._active_recovery_settings(tick)
            ctx = self._citizen_context(
                agent_row, tick, recovery_settings_at_tick=recovery,
                retrieve_memories=retrieve_memories, read_only=read_only)
            ws = self._ws(tick)
            if ws is not None:
                firm = ws.controller_firm(int(agent_row["id"]), firm_id)
            elif firm_id is not None:
                firm = self.store.query_one(
                    f"SELECT * FROM {self.e.business_control.table} WHERE id=? AND {self.e.business_control.column}=? "
                    "AND status<>'bankrupt'",
                    (int(firm_id), agent_row["id"]),
                )
            else:
                firm = self.store.query_one(
                    f"SELECT * FROM {self.e.business_control.table} WHERE {self.e.business_control.column}=? "
                    "AND status<>'bankrupt' LIMIT 1",
                    (agent_row["id"],),
                )
            if firm:
                ctx["my_firm"] = self._firm_view(
                    firm, tick, recovery_settings_at_tick=recovery)
                if self.engine_semantics_version >= FIRM_FINANCE_SEMANTICS_VERSION:
                    ctx["firm_finance_rules"] = True
                if (self.engine_semantics_version >= FIRM_FINANCE_SEMANTICS_VERSION
                        and firm["status"] == "listed" and self.e.legal.controls(int(agent_row["id"]), "firm", int(firm["id"]))):
                    last = self.store.scalar("SELECT MAX(tick) FROM firm_disclosures WHERE firm_id=? AND tick<?", (firm["id"], tick))
                    if last is None or tick - last >= 30:
                        ctx["firm_disclosure_action"] = {"type": "publish_disclosure", "firm_id": int(firm["id"]),
                                                         "disclosure_type": "earnings", "lookback_ticks": 30}
                ctx["firm_applications"] = self._firm_applications(
                    int(firm["id"]), include_posted_wage=recovery is not None,
                    actionable_only=recovery is not None,
                    exclude_agent_id=int(agent_row["id"]))
                if self.engine_semantics_version >= 6:
                    ctx["firm_job_offers"] = self._firm_job_offers(
                        int(firm["id"]), actionable_only=recovery is not None)
                if self._workforce_recovery_enabled(tick, firm["sector"]):
                    ctx["workforce_recovery_enabled"] = True
                if self._operational_workforce_recovery_enabled(
                        tick, firm["sector"]):
                    ctx["workforce_recovery_operational_enabled"] = True
                    ctx["workforce_recovery_batch_size"] = max(
                        1, int(self.config.get("firms", {}).get(
                            "workforce_recovery_batch_size", 1)))
                firms_cfg = self.config.get("firms") or {}
                if firms_cfg.get("default_wage_cents") is not None:
                    ctx["firm_default_wage_cents"] = max(
                        1, int(firms_cfg["default_wage_cents"]))
                if firms_cfg.get("wage_price_multiplier") is not None:
                    ctx["firm_wage_price_multiplier"] = max(
                        0, int(firms_cfg["wage_price_multiplier"]))
                ctx["purpose"] = "founder"
                if self.engine_semantics_version >= 7:
                    startup_work = self._startup_work(agent_row, tick, firm=firm)
                    if startup_work["eligible_actions"]:
                        ctx["startup_work"] = startup_work
            elif agent_row["kind"] == "citizen":
                opportunity = None
                if self.engine_semantics_version >= 12 and self.e.city.enabled:
                    opportunity = self.e.city.founding_opportunity(
                        int(agent_row["id"]), tick)
                if opportunity is None:
                    opportunity = self._entrepreneurship_opportunity(
                        agent_row, tick, ctx)
                if opportunity is not None:
                    ctx["entrepreneurship_opportunity"] = opportunity
                    supplied_action = opportunity["action"]
                    if supplied_action.get("type") == "apply_business_permit":
                        authorizations = getattr(
                            self.e,
                            "_business_permit_application_authorizations",
                            None,
                        )
                        if authorizations is None:
                            authorizations = {}
                            self.e._business_permit_application_authorizations = (
                                authorizations)
                        authorizations[(tick, int(agent_row["id"]))] = {
                            key: json.loads(json.dumps(
                                supplied_action[key], sort_keys=True))
                            for key in (
                                "name", "sector", "lawyer_agent_id",
                                "opening_capital", "business_idea",
                            )
                        }
                    else:
                        authorizations = getattr(
                            self.e, "_entrepreneurship_authorizations", None)
                        if authorizations is None:
                            authorizations = {}
                            self.e._entrepreneurship_authorizations = authorizations
                        authorizations[(tick, int(agent_row["id"]))] = json.loads(
                            json.dumps(supplied_action, sort_keys=True))
            elif (
                role == "permit_clerk"
                or (
                    self.institutional_role_purposes
                    and role in INSTITUTIONAL_DECISION_ROLES
                )
            ):
                ctx["purpose"] = role
                ctx["institutional_work"] = self._institutional_work(agent_row, tick)
            if self.engine_semantics_version >= 7:
                ctx.update(self.e.regions.decision_context(
                    int(agent_row["id"]), tick=tick,
                    exporter_firm_id=int(firm["id"]) if firm else None,
                    career_day=bool(ctx.get("career_day")),
                ))
        if self.engine_semantics_version >= 8:
            communication = self.communication_projection.build(int(agent_row["id"]), tick)
            ctx["authorized_inbox"] = communication["items"]
            ctx["communication_sources"] = communication["sources"]
            ctx["communication_read_context_key"] = communication["read_context_key"]
            directory = self.communication_projection.contact_directory(
                int(agent_row["id"]), tick, communication["items"])
            ctx["communication_directory"] = directory
            opportunity = self._goal_driven_communication_action(
                ctx, agent_row, tick, directory)
            if opportunity is not None:
                ctx["scripted_communication_action"] = opportunity
            self._add_supplier_warning_policy_input(ctx, agent_row, tick)
        if self.engine_semantics_version >= 11:
            ctx.update(self.e.cognition.decision_context(int(agent_row["id"]), tick))
        if self.engine_semantics_version >= 12 and self.e.city.enabled:
            ctx["attention"] = self.e.city.attention_for_agent(
                int(agent_row["id"]), tick)
            required_action = self.e.city.required_appointment_action(
                int(agent_row["id"]), tick)
            if required_action is not None:
                ctx["civic_required_action"] = required_action
        if self.engine_semantics_version >= 13 and self.e.construction.enabled:
            construction = self.e.construction.decision_context(
                int(agent_row["id"]), tick)
            if construction is not None:
                ctx["construction_work"] = construction
        if self.engine_semantics_version >= 24 and agent_row["kind"] == "citizen":
            # Institutional work prompts must not spend an official's personal
            # checking funds on a routine housing choice.
            rent_options = self.e.housing.rent_options(tick, int(agent_row["id"]))
            if rent_options:
                ctx["housing_rental"] = {
                    "rule": "Optional: copy an affordable quote exactly; do not replace required work or civic tasks.",
                    "eligible_actions": rent_options,
                    "rental_contract": "Pay the quoted rent for one household on this day only; no automatic renewal."}
        if self.engine_semantics_version >= 15:
            ctx["household"] = self.e.households.decision_context(int(agent_row["id"]), tick)
        if self.engine_semantics_version >= 17:
            ctx["household_decisions"] = self.e.families.decision_context(
                int(agent_row["id"]), tick, ctx.get("migration_options", []))
        if self.engine_semantics_version >= 18:
            ctx["daily_time"] = self.e.daily_time.decision_context(int(agent_row["id"]), tick)
            if ctx.get("household"):
                ctx["household"]["care_time_allocation"] = "recorded_daily_minutes"
        if self.engine_semantics_version >= 22:
            ctx["education"] = self.e.education.decision_context(int(agent_row["id"]), tick)
        if self.engine_semantics_version >= 23:
            ctx["production_network"] = self.e.production_network.decision_context(int(agent_row["id"]), tick)
        if self.engine_semantics_version >= 29 and agent_row["kind"] == "citizen":
            ctx["living_civilization"] = self._living_civilization_context(agent_row, tick)
        entrepreneurship = self.config.get("entrepreneurship", {})
        if (
            bool(entrepreneurship.get("enabled", False))
            and tick >= max(0, int(entrepreneurship.get("activation_tick", 0)))
            and ctx.get("startup_work", {}).get("eligible_actions")
        ):
            authorizations = getattr(
                self.e, "_startup_action_authorizations", None)
            if authorizations is None:
                authorizations = {}
                self.e._startup_action_authorizations = authorizations
            authorizations[(tick, int(agent_row["id"]))] = json.loads(
                json.dumps(
                    ctx["startup_work"]["eligible_actions"], sort_keys=True
                )
            )
        if self.engine_semantics_version >= 16:
            ctx["rng_seed"] = policy_seed(self.e, "policy." + str(ctx.get("purpose") or "decision"),
                tick, int(agent_row["id"]), 0, (ctx.get("my_firm") or {}).get("id"))
        if self.engine_semantics_version >= 20:
            estates_enabled = getattr(self.e, "packs", None) is None or self.e.packs.is_enabled("estates")
            if estates_enabled:
                ctx["estate_securities"] = self.e.estate_securities.context_for(int(agent_row["id"]), tick)
                ctx["estate_property_market"] = self.e.estate_property_sales.context_for(int(agent_row["id"]), tick)
                ctx["estate_unlisted_market"] = self.e.estate_unlisted_sales.context_for(int(agent_row["id"]), tick)
                ctx["estate_legal_work"] = self.e.estate_legal_work.context_for(int(agent_row["id"]), tick)
            ctx["legal_representation"] = self.e.legal_representation.context_for(int(agent_row["id"]), tick)
            ctx["represented_legal_matters"] = self.e.legal_representation.matter_views(int(agent_row["id"]), tick, estate=True)
            if "assigned_legal_matters" not in ctx:
                ctx["assigned_legal_matters"] = self.e.legal_representation.matter_views(int(agent_row["id"]), tick)
            if role in DECISION_ROLES and "institutional_work" not in ctx:
                # Legal duties follow the official even when business control
                # selects the founder purpose or role-specific purposes are off.
                ctx["institutional_work"] = self._institutional_work(agent_row, tick)
        if self.e.ballots.active(tick):
            ctx["election_work"] = self.e.ballots.context(int(agent_row["id"]), tick)
        if self.e.bank.funding_policy is not None:
            ctx["bank_funding_policy"] = self.e.bank.funding_policy.model_dump()
            startup = self.config.get("entrepreneurship", {})
            ctx["bank_funding_policy"]["startup_authorization_required"] = bool(
                startup.get("enabled", False) and tick >= max(0, int(startup.get("activation_tick", 0))))
            if ctx.get("my_firm"):
                ctx["bank_funding_policy"]["firm_bank_id"] = self.store.scalar(
                    "SELECT a.bank_id FROM firms f JOIN accounts a ON a.id=f.account_id WHERE f.id=?",
                    (ctx["my_firm"]["firm_id"],))
                ctx["bank_funding_policy"]["firm_prior_pledged_cents"] = self.e.bank.prior_pledged_cents(
                    "firm", ctx["my_firm"]["firm_id"])
        if (self.config.get("llm", {}).get("decision_policy") or {}).get("version") == POLICY_VERSION_V4:
            from .domain_observations import enrich_decision_context
            enrich_decision_context(self, agent_row, tick, ctx)
        behavior_cfg = self.config.get("behavior") if isinstance(self.config.get("behavior"), dict) else {}
        policy_mode = behavior_cfg.get("periphery_policy_mode")
        if policy_mode is None and getattr(self.e, "kernel_v2", False):
            policy_mode = "utility_v2"
        if policy_mode == "utility_v2":
            ctx["periphery_policy_mode"] = "utility_v2"
        if getattr(self.e, "packs", None) is not None:
            self.e.packs.collect_context_slices(self.e, agent_row, tick, ctx)
        return ctx

    def persist_inbox_read_context(self, agent_id: int, tick: int, context: dict) -> None:
        if self.engine_semantics_version < 8:
            return
        self.communication_projection.persist_read_context(
            int(agent_id),
            int(tick),
            {
                "sources": context.get("communication_sources", []),
                "read_context_key": context.get("communication_read_context_key"),
            },
        )

    def purpose_for(self, agent_row) -> str:
        role = agent_row["role"]
        if role in ("central_banker", "credit_officer", "vc_partner", "lawyer"):
            return role
        ws = self._ws()
        if ws is not None:
            if ws.controller_firm(int(agent_row["id"])) is not None:
                return "founder"
        elif self.store.query_one(f"SELECT 1 FROM {self.e.business_control.table} WHERE {self.e.business_control.column}=? AND status<>'bankrupt'",
                                (agent_row["id"],)):
            return "founder"
        if role == "permit_clerk":
            return "permit_clerk"
        if self.institutional_role_purposes and role in INSTITUTIONAL_DECISION_ROLES:
            return str(role)
        return "decision"
