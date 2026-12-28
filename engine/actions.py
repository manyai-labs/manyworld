"""Action validator + executor — the LLM→engine contract (TECH-SPEC §5).

Agents (and institutional roles) emit a list of JSON actions. This module is the
*only* path from a proposed action to a state change. Each action is validated
against hard, non-negotiable rules (does the money exist? does the share exist? is
the counterparty alive? is the rate within guardrails?). Invalid actions are
rejected back to the event log — itself interesting data (agents attempting to
overspend is realistic behaviour), never a crash.
"""
from __future__ import annotations

from contextlib import nullcontext
import json
import logging
from typing import TYPE_CHECKING, Any, Callable, Optional

from .action_handlers_civic import _CivicActionHandlersMixin
from .action_handlers_institutions import _InstitutionalActionHandlersMixin
from .action_handlers_markets import _MarketActionHandlersMixin
from .action_types import (
    COMMUNICATION_TYPES,
    EDUCATION_ACTION_TYPES,
    ESTATE_BID_TYPES,
    HOUSING_ACTION_TYPES,
    LIVING_CIV_ACTION_TYPES,
    PRODUCTION_ACTION_TYPES,
    VALID_TYPES,
    _ACTION_PROVENANCE_FIELDS,
    _authorization_payload,
    _json,
)
from .commands import CommandValidationError, default_registry
from .semantics import semantics_version
from .types import ActionEnvelope, ValidationError
from causal import CausalLinkService
from communications.handlers import CommunicationService
from communications.privacy import safe_action_for_diagnostic, safe_command_metadata
from observability import get_logger, log_event as operational_log

if TYPE_CHECKING:
    from .core import Economy


logger = get_logger("engine.actions")


__all__ = [
    "ActionExecutor",
    "COMMUNICATION_TYPES",
    "EDUCATION_ACTION_TYPES",
    "ESTATE_BID_TYPES",
    "HOUSING_ACTION_TYPES",
    "LIVING_CIV_ACTION_TYPES",
    "PRODUCTION_ACTION_TYPES",
    "VALID_TYPES",
    "_ACTION_PROVENANCE_FIELDS",
    "_authorization_payload",
    "_json",
    "logger",
]


class ActionExecutor(
    _MarketActionHandlersMixin,
    _CivicActionHandlersMixin,
    _InstitutionalActionHandlersMixin,
):
    def __init__(self, economy: Economy, *,
                 pre_action_hook: Callable[[int, int, dict, str], Optional[str]] | None = None,
                 post_action_hook: Callable[[int, int, dict, str, dict], None] | None = None):
        self.e = economy
        self.store = economy.store
        self.pre_action_hook = pre_action_hook
        self.post_action_hook = post_action_hook
        self.local_currency_action_surfaces = bool(
            economy.config.get("llm", {}).get("local_currency_action_surfaces", False))
        self.engine_semantics_version = semantics_version(economy.config, default=2)
        self.command_registry = default_registry(VALID_TYPES)
        self.communications = CommunicationService(self.store, economy.config)
        self.causal = CausalLinkService(self.store)

    def _startup_authorization_error(
        self, tick: int, actor_id: int, action: dict,
    ) -> dict | None:
        settings = self.e.config.get("entrepreneurship", {})
        if not (
            bool(settings.get("enabled", False))
            and tick >= max(0, int(settings.get("activation_tick", 0)))
        ):
            return None
        supplied = getattr(
            self.e, "_startup_action_authorizations", {}).get((tick, actor_id), [])
        submitted = _authorization_payload(action)
        if not isinstance(supplied, list) or submitted is None or not any(
            submitted == _authorization_payload(expected)
            for expected in supplied if isinstance(expected, dict)
        ):
            return {
                "ok": False,
                "reason": "startup action must copy a current supplied action exactly",
            }
        return None

    # ── public entry ─────────────────────────────────────────────────────────
    def execute_actions(self, tick: int, actor_id: int, actions: list[dict], phase: str = "EXECUTION") -> list[dict]:
        if self.engine_semantics_version >= 12:
            appointment_indexes = [
                index for index, action in enumerate(actions or [])
                if isinstance(action, dict)
                and action.get("type") == "attend_civic_appointment"
            ]
            if appointment_indexes:
                selected = appointment_indexes[0]
                return [
                    self.execute_action(tick, actor_id, action, phase, seq=index)
                    if index == selected or (isinstance(action, dict)
                        and action.get("type") == "cast_election_vote" and self.e.ballots.active(tick)) else self._reject(
                        tick, actor_id, action,
                        "attend_civic_appointment consumes the citizen's action for this turn",
                        phase,
                    )
                    for index, action in enumerate(actions or [])
                ]
        if self.engine_semantics_version >= 11:
            study_indexes = [
                index for index, action in enumerate(actions or [])
                if isinstance(action, dict) and action.get("type") == "study_skill"
            ]
            if study_indexes:
                selected = study_indexes[0]
                return [
                    self.execute_action(tick, actor_id, action, phase, seq=index)
                    if index == selected or (isinstance(action, dict)
                        and action.get("type") == "cast_election_vote" and self.e.ballots.active(tick)) else self._reject(
                        tick, actor_id, action,
                        "study_skill consumes the citizen's action for this turn", phase)
                    for index, action in enumerate(actions or [])
                ]
        results = []
        for i, action in enumerate(actions or []):
            results.append(self.execute_action(tick, actor_id, action, phase, seq=i))
        return results

    def execute_action(self, tick: int, actor_id: int, action: dict, phase: str = "EXECUTION",
                       seq: int = 0) -> dict:
        try:
            envelope = ActionEnvelope.from_mapping(actor_id, action or {})
        except (TypeError, ValueError, ValidationError) as exc:
            return self._reject(tick, actor_id, action, f"invalid action envelope: {exc}", phase)
        action = envelope.engine_action()
        atype = envelope.action_type
        pack_spec = self.e.packs.action_spec(atype) if getattr(self.e, "packs", None) is not None else None
        definition = None
        if pack_spec is not None and pack_spec.validator is not None:
            try:
                validated = pack_spec.validator(dict(envelope.payload))
            except (TypeError, ValueError) as exc:
                return self._reject(
                    tick, actor_id, action, f"invalid {atype} pack command: {exc}", phase)
            action = {**validated, "type": atype}
            if envelope.evidence_event_ids:
                action["evidence_event_ids"] = list(envelope.evidence_event_ids)
            if envelope.model_call_id is not None:
                action["model_call_id"] = envelope.model_call_id
            if envelope.rationale_summary:
                action["rationale_summary"] = envelope.rationale_summary
        elif (self.engine_semantics_version >= 8 and atype in VALID_TYPES
                and not (atype in EDUCATION_ACTION_TYPES and self.engine_semantics_version < 22)
                and not (atype in PRODUCTION_ACTION_TYPES and self.engine_semantics_version < 23)
                and not (atype in HOUSING_ACTION_TYPES and self.engine_semantics_version < 24)
                and not (atype in LIVING_CIV_ACTION_TYPES and self.engine_semantics_version < 29)
                and not (atype in ESTATE_BID_TYPES
                         and (self.engine_semantics_version < 20
                              or not self.e.packs.is_enabled("estates")))):
            try:
                definition, payload = self.command_registry.validate(
                    atype, envelope.payload, self.engine_semantics_version)
            except CommandValidationError as exc:
                return self._reject(
                    tick, actor_id, action, f"invalid {atype} command: {exc}", phase)
            action = {"type": atype, **payload}
            if envelope.evidence_event_ids:
                action["evidence_event_ids"] = list(envelope.evidence_event_ids)
            if envelope.model_call_id is not None:
                action["model_call_id"] = envelope.model_call_id
            if envelope.rationale_summary:
                action["rationale_summary"] = envelope.rationale_summary
        proposal_payload = (
            safe_command_metadata(atype, envelope.payload)
            if atype in COMMUNICATION_TYPES else envelope.payload)
        proposal_id = self.store.insert(
            "action_proposals", tick=tick, actor_id=actor_id, action_type=atype,
            payload_json=(
                "{}" if not proposal_payload
                else json.dumps(proposal_payload, sort_keys=True, default=str)
            ),
            evidence_event_ids_json=(
                json.dumps(list(envelope.evidence_event_ids))
                if envelope.evidence_event_ids else "[]"
            ),
            model_call_id=envelope.model_call_id,
            rationale_summary=envelope.rationale_summary,
            validation_status="pending")
        # `withdraw_savings` did not exist in historical semantics. Preserve
        # the exact legacy unknown-action rejection so stored 1-6 runs cannot
        # acquire a new result/event payload merely because the v7 handler is
        # now present in this binary.
        if pack_spec is None and (
                atype not in VALID_TYPES
                or (atype in COMMUNICATION_TYPES and self.engine_semantics_version < 8)
                or (atype == "withdraw_savings" and self.engine_semantics_version < 7)
                or (atype in {"buy_compute_plan", "cancel_compute_plan",
                              "set_compute_sponsorship", "study_skill"}
                    and self.engine_semantics_version < 11)
                or (atype in {"apply_business_permit", "attend_civic_appointment",
                              "decide_business_permit"}
                    and self.engine_semantics_version < 12)
                or (atype in {
                        "propose_construction", "apply_construction_permit",
                        "decide_construction_permit",
                        "contribute_construction_funding",
                        "perform_construction_work", "cancel_construction",
                    } and self.engine_semantics_version < 13)
                or (atype in {"propose_partnership", "propose_household_move", "respond_household",
                              "cancel_household_proposal", "separate_household"}
                    and self.engine_semantics_version < 17)
                or (atype == "set_time_plan" and self.engine_semantics_version < 18)
                or (atype in EDUCATION_ACTION_TYPES and self.engine_semantics_version < 22)
                or (atype in PRODUCTION_ACTION_TYPES and self.engine_semantics_version < 23)
                or (atype in HOUSING_ACTION_TYPES and self.engine_semantics_version < 24)
                or (atype in LIVING_CIV_ACTION_TYPES and self.engine_semantics_version < 29)
                or (atype in ESTATE_BID_TYPES
                    and (self.engine_semantics_version < 20
                         or not self.e.packs.is_enabled("estates")))
                or (atype in {"construct_building", "cancel_urban_construction", "demolish_building"} and self.engine_semantics_version < 13)):
            result = self._reject(tick, actor_id, action, f"unknown action type: {atype}", phase)
            self.store.update("action_proposals", proposal_id, validation_status="rejected",
                              result_json=json.dumps(result, sort_keys=True))
            return result
        actor = self._agent(actor_id)
        if not actor:
            result = self._reject(tick, actor_id, action, "actor missing", phase)
            self.store.update("action_proposals", proposal_id, validation_status="rejected",
                              result_json=json.dumps(result, sort_keys=True))
            return result
        if not actor["alive"]:
            result = self._reject(tick, actor_id, action, "actor not alive", phase)
            self.store.update("action_proposals", proposal_id, validation_status="rejected",
                              result_json=json.dumps(result, sort_keys=True))
            return result
        if self.engine_semantics_version >= 15 and int(actor["age"]) < 18 and atype != "do_nothing":
            result = self._reject(tick, actor_id, action, "minor is not eligible for independent actions", phase)
            self.store.update("action_proposals", proposal_id, validation_status="rejected",
                              result_json=json.dumps(result, sort_keys=True))
            return result
        if pack_spec is not None:
            handler = lambda t, aid, act, ph, _spec=pack_spec: _spec.handler(self.e, t, aid, act, ph)
        else:
            handler_name = definition.handler_name if definition is not None else f"_do_{atype}"
            handler = getattr(self, handler_name, None)
        if handler is None:
            result = self._reject(tick, actor_id, action, f"unhandled action: {atype}", phase)
            self.store.update("action_proposals", proposal_id, validation_status="rejected",
                              result_json=json.dumps(result, sort_keys=True))
            return result
        if self.pre_action_hook is not None:
            try:
                reason = self.pre_action_hook(tick, actor_id, action, phase)
            except Exception as exc:
                operational_log(
                    logger,
                    logging.ERROR,
                    "action.pre_hook.failed",
                    tick=tick,
                    actor_id=actor_id,
                    action_type=atype,
                    phase=phase,
                    error_type=type(exc).__name__,
                    error=str(exc),
                )
                result = self._reject(
                    tick,
                    actor_id,
                    action,
                    f"pre-action hook error: {exc}",
                    phase,
                )
                self.store.update(
                    "action_proposals",
                    proposal_id,
                    validation_status="rejected",
                    result_json=json.dumps(result, sort_keys=True),
                )
                return result
            if reason:
                result = self._reject(tick, actor_id, action, reason, phase)
                self.store.update("action_proposals", proposal_id, validation_status="rejected",
                                  result_json=json.dumps(result, sort_keys=True))
                return result
        try:
            # A handler may perform several writes before an unexpected error.
            # Keep the tick alive, but never retain a partially-applied action.
            # Pure no-op `do_nothing` in semantics < 8 performs zero DB writes.
            need_sp = not (
                atype == "do_nothing"
                and self.engine_semantics_version < 8
                and getattr(handler, "__func__", None) is ActionExecutor._do_do_nothing
            )
            sp_ctx = (
                self.store.savepoint(f"action_{tick}_{actor_id}_{phase}_{seq}")
                if need_sp else nullcontext()
            )
            with sp_ctx:
                if self.engine_semantics_version >= 8:
                    last_event_id = int(self.store.scalar(
                        "SELECT COALESCE(MAX(id),0) FROM events", default=0))
                    last_transaction_id = int(self.store.scalar(
                        "SELECT COALESCE(MAX(id),0) FROM transactions", default=0))
                else:
                    last_event_id = 0
                    last_transaction_id = 0
                if atype == "study_skill":
                    action = {**action, "_proposal_id": proposal_id}
                purchase_audit = self.e.firms.inventory_audit if atype == "buy_goods" else None
                if purchase_audit is not None:
                    purchase_audit.record_purchase(
                        proposal_id, tick, actor_id, int(action.get("firm_id", 0)),
                        int(action.get("qty", 0)), self.e.firms)
                phase_scope = (
                    self.store.event_phase_override(phase)
                    if self.engine_semantics_version >= 20
                    else nullcontext()
                )
                with phase_scope:
                    result = handler(tick, actor_id, action, phase)
                if purchase_audit is not None:
                    purchase_audit.complete_purchase(proposal_id, result)
                # A receipt retry is auditable, but is not a second economic action.
                idempotent_retry = (
                    self.engine_semantics_version >= 13
                    and atype in ({"construct_building", "cancel_urban_construction", "demolish_building"} | EDUCATION_ACTION_TYPES | PRODUCTION_ACTION_TYPES)
                    and result.get("idempotent_retry") is True
                ) or (
                    self.engine_semantics_version >= 24
                    and atype in HOUSING_ACTION_TYPES
                    and result.get("idempotent") is True
                ) or (
                    self.engine_semantics_version >= 31
                    and atype in {"bid_bankrupt_asset", "file_personal_bankruptcy"}
                    and result.get("idempotent_retry") is True
                )
                if (self.engine_semantics_version >= 11 and result.get("ok")
                        and not idempotent_retry and atype not in (EDUCATION_ACTION_TYPES | PRODUCTION_ACTION_TYPES)):
                    self.e.cognition.record_accepted_action(
                        tick, actor_id, atype, proposal_id=proposal_id)
                if self.engine_semantics_version >= 8 and result.get("ok") and not idempotent_retry:
                    events = self.store.query(
                        "SELECT id FROM events WHERE id>? ORDER BY id", (last_event_id,))
                    transactions = self.store.query(
                        "SELECT id FROM transactions WHERE id>? ORDER BY id",
                        (last_transaction_id,),
                    )
                    for event in events:
                        self.causal.create(
                            "action_proposal", proposal_id,
                            "event", int(event["id"]),
                            "triggered", "engine", created_tick=tick,
                            provenance={
                                "action_type": atype,
                                "action_result": result,
                            })
                    for transaction in transactions:
                        transaction_id = int(transaction["id"])
                        entries = [
                            int(row["id"]) for row in self.store.query(
                                "SELECT id FROM ledger_entries WHERE txn_id=? ORDER BY id",
                                (transaction_id,),
                            )
                        ]
                        if events:
                            # Domain events are the settled economic fact.  Link
                            # their authoritative ledger effect directly, rather
                            # than making the proposal a second settlement truth.
                            self.causal.create(
                                "event", int(events[-1]["id"]),
                                "ledger_transaction", transaction_id,
                                "settled", "engine", created_tick=tick,
                                provenance={
                                    "action_type": atype,
                                    "proposal_id": proposal_id,
                                },
                                evidence={
                                    "transaction_id": transaction_id,
                                    "entry_ids": entries,
                                },
                            )
                        else:
                            self.causal.create(
                                "action_proposal", proposal_id,
                                "ledger_transaction", transaction_id,
                                "settled", "engine", created_tick=tick,
                                provenance={"action_type": atype},
                                evidence={
                                    "transaction_id": transaction_id,
                                    "entry_ids": entries,
                                },
                            )
        except Exception as exc:  # never let a bad action crash the tick
            self._invalidate_agent_cache()
            firms = getattr(self.e, "firms", None)
            if firms is not None:
                firms._invalidate_firm_cache()
            operational_log(logger, logging.ERROR, "action.execution.failed",
                            tick=tick, actor_id=actor_id, action_type=atype,
                            phase=phase, error_type=type(exc).__name__, error=str(exc))
            result = self._reject(tick, actor_id, action, f"error: {exc}", phase)
            self.store.update("action_proposals", proposal_id, validation_status="rejected",
                              result_json=json.dumps(result, sort_keys=True))
            return result
        if result.get("ok") and atype not in {
            "do_nothing", "buy_goods", "set_price", "place_order",
            "cancel_order", "say_public", "apply_job", "apply_loan",
            "buy_insurance", "post_job", "make_job_offer", "counter_job_offer",
            "reject_job_offer", "approve_loan", "deny_loan", "pitch_vc",
            "fund_pitch", "decline_pitch", "run_due_diligence",
            "offer_term_sheet", "accept_term_sheet", "decline_term_sheet",
            "set_policy_rate", "withdraw_savings",
        }:
            self._invalidate_agent_cache()
        if result.get("ok") and atype not in {
            "do_nothing", "buy_goods", "set_price", "place_order",
            "cancel_order", "say_public", "apply_job", "apply_loan",
            "buy_insurance", "post_job", "make_job_offer", "counter_job_offer",
            "reject_job_offer", "approve_loan", "deny_loan", "pitch_vc",
            "decline_pitch", "run_due_diligence",
            "offer_term_sheet", "accept_term_sheet", "decline_term_sheet",
            "set_policy_rate", "withdraw_savings", "hire", "quit_job", "fire",
            "accept_job_offer", "move_deposits", "transfer",
        }:
            firms = getattr(self.e, "firms", None)
            if firms is not None:
                firms._invalidate_firm_cache()
        if not result.get("ok"):
            self._reject(tick, actor_id, action, result.get("reason", "rejected"), phase)
        self.store.update(
            "action_proposals", proposal_id,
            validation_status="accepted" if result.get("ok") else "rejected",
            result_json=json.dumps(result, sort_keys=True, default=str))
        if self.post_action_hook is not None and not idempotent_retry:
            try:
                self.post_action_hook(tick, actor_id, action, phase, result)
            except Exception as exc:
                # The validated action and its authoritative effects are already
                # committed to the current phase transaction.  A best-effort
                # observer must never turn that success into an ambiguous retry.
                operational_log(
                    logger,
                    logging.ERROR,
                    "action.post_hook.failed",
                    tick=tick,
                    actor_id=actor_id,
                    action_type=atype,
                    phase=phase,
                    error_type=type(exc).__name__,
                    error=str(exc),
                )
        return result

    def _reject(self, tick: int, actor_id: int, action: dict, reason: str, phase: str) -> dict:
        public_action = safe_action_for_diagnostic(action)
        self.store.log_event(tick, "action_rejected", {
            "actor_id": actor_id, "action": public_action, "reason": reason},
            phase=phase, subject_type="agent", subject_id=actor_id, importance=0.5)
        return {"ok": False, "reason": reason}

    # ── helpers ──────────────────────────────────────────────────────────────
    def batch_cache(self, agent_ids: list[int] | None = None):
        """Preload immutable-during-execution agent lookup rows for one EXECUTION batch."""
        from contextlib import contextmanager

        @contextmanager
        def _ctx():
            cache: dict[int, Any] = {}
            if agent_ids is None:
                for row in self.store.query("SELECT * FROM agents"):
                    cache[int(row["id"])] = row
            else:
                unique_ids = sorted({int(aid) for aid in agent_ids})
                for start in range(0, len(unique_ids), 500):
                    chunk = unique_ids[start:start + 500]
                    marks = ",".join("?" for _ in chunk)
                    for row in self.store.query(
                        f"SELECT * FROM agents WHERE id IN ({marks})", chunk
                    ):
                        cache[int(row["id"])] = row
            prev = getattr(self, "_agent_batch_cache", None)
            self._agent_batch_cache = cache
            with self.e.firms.firm_batch_cache():
                try:
                    yield
                finally:
                    self._agent_batch_cache = prev

        return _ctx()

    def _invalidate_agent_cache(self) -> None:
        if getattr(self, "_agent_batch_cache", None) is not None:
            self._agent_batch_cache = None

    def _agent(self, agent_id: int):
        cache = getattr(self, "_agent_batch_cache", None)
        if cache is not None:
            cached = cache.get(int(agent_id))
            if cached is not None:
                return cached
        return self.store.query_one("SELECT * FROM agents WHERE id=?", (agent_id,))

    def _alive(self, agent_id: int) -> bool:
        v = self.store.scalar("SELECT alive FROM agents WHERE id=?", (agent_id,))
        return bool(v)

    # ── household / firm actions ─────────────────────────────────────────────
    def _do_do_nothing(self, tick, actor_id, action, phase) -> dict:
        return {"ok": True}

    def _owned_firm(self, agent_id: int) -> int:
        if self.e.business_control.enabled:
            firms = self.e.business_control.operated_firms(agent_id)
            return int(firms[0]["id"]) if firms else 0
        v = self.store.scalar("SELECT id FROM firms WHERE founder_agent_id=? AND status<>'bankrupt' LIMIT 1",
                              (agent_id,))
        return int(v) if v is not None else 0

    def _controls_firm(self, agent_id: int, firm_id: int) -> bool:
        if self.e.business_control.enabled:
            return self.e.business_control.controls(agent_id, firm_id)
        firm = self.store.query_one("SELECT founder_agent_id, status FROM firms WHERE id=?", (firm_id,))
        if not firm or firm["status"] == "bankrupt":
            return False
        if firm["founder_agent_id"] == agent_id:
            return True
        # Managers (staff employed by the firm with a management role) may act for it.
        a = self._agent(agent_id)
        return bool(a and a["employer_id"] == firm_id and (a["role"] or "") in ("manager", "founder"))

    def _is_credit_officer(self, agent_id: int) -> bool:
        a = self._agent(agent_id)
        return bool(a and a["role"] == "credit_officer" and a["alive"])

    def _is_vc_partner(self, agent_id: int) -> bool:
        a = self._agent(agent_id)
        return bool(a and a["role"] == "vc_partner" and a["alive"])

    def _job_offer_application(self, application_id: int):
        return self.store.query_one(
            "SELECT ap.*,j.firm_id,j.status AS job_status,f.currency_code "
            "FROM applications ap JOIN jobs j ON j.id=ap.job_id "
            "JOIN firms f ON f.id=j.firm_id WHERE ap.id=? "
            "AND ap.state IN ('pending','negotiating') AND j.status='open'",
            (application_id,))

    def _job_offer(self, offer_id: int):
        return self.store.query_one(
            "SELECT jo.*,ap.agent_id,ap.job_id,ap.state AS application_state,"
            "j.firm_id,j.status AS job_status,f.currency_code "
            "FROM job_offers jo JOIN applications ap ON ap.id=jo.application_id "
            "JOIN jobs j ON j.id=ap.job_id JOIN firms f ON f.id=j.firm_id "
            "WHERE jo.id=?", (offer_id,))

    def _job_offer_counterparty_error(self, actor_id: int, offer) -> Optional[str]:
        if not offer or offer["status"] != "pending":
            return "offer missing or stale"
        if offer["application_state"] != "negotiating" or offer["job_status"] != "open":
            return "application is no longer negotiable"
        candidate_id = int(offer["agent_id"])
        proposer_id = int(offer["proposer_agent_id"])
        if actor_id == proposer_id:
            return "proposer cannot respond to its own offer"
        if actor_id == candidate_id:
            return None
        if self._controls_firm(actor_id, int(offer["firm_id"])) and proposer_id == candidate_id:
            return None
        return "only the receiving candidate or hiring firm may respond"

    def _job_currency_matches(self, row) -> bool:
        candidate_currency = self.store.scalar(
            "SELECT ac.currency_code FROM agents a JOIN accounts ac "
            "ON ac.id=a.checking_account_id WHERE a.id=?", (int(row["agent_id"]),))
        return (candidate_currency is not None
                and str(candidate_currency or "USD") == str(row["currency_code"] or "USD"))
