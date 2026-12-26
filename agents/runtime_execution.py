"""Decision preparation, completion, deterministic action execution, and recording."""
from __future__ import annotations

import hashlib
import json
from typing import Optional

from llm.gateway import (
    LLMRequest,
)
from .numeric_grounding import (
    model_grounding_active,
    sanitize_model_numeric_narrative,
)
from .policies import (
    SUPPLIER_WARNING_POLICY_CONTRACT_HASH,
    SUPPLIER_WARNING_POLICY_ID,
    scripted_decision,
    probe_consumption_demand,
)
from .typed_policy import record_execution_receipt
from observability import get_logger


logger = get_logger("agents")


from .runtime_helpers import (
    PreparedDecision,
    _decision_numeric_sources,
    _decision_output_budget,
    _normalize_model_action,
)


class _RuntimeExecutionMixin:
    def _attach_civic_decision_context(self, tick: int, decision: dict) -> None:
        if (
            int(self.config.get("engine_semantics_version", 1)) < 12
            or not self.e.city.enabled
            or decision.get("attention_context_key")
        ):
            return
        agent_id = int(decision["agent_id"])
        agent = self.store.query_one(
            "SELECT * FROM agents WHERE id=? AND alive=1", (agent_id,))
        if agent is None:
            return
        context = self.ctx.build(agent, tick)
        purpose = str(decision.get("purpose") or context.get("purpose") or "decision")
        context_key, source_event_ids = self.e.city.persist_attention_context(
            agent_id,
            tick,
            purpose,
            context.get("attention", {}),
        )
        decision["attention_context_key"] = context_key or None
        decision["attention_source_event_ids"] = source_event_ids

    def _prepare_decision(self, tick: int, a) -> PreparedDecision:
        """Build and persist one authoritative prompt context synchronously."""
        context = self.ctx.build(a, tick)
        agent_id = int(a["id"])
        self.ctx.persist_inbox_read_context(agent_id, tick, context)
        purpose = context.get("purpose", "decision")
        if self.inventory_audit is not None:
            currency = str(self.store.scalar(
                "SELECT currency_code FROM accounts WHERE id=?",
                (a["checking_account_id"],), default="USD"))
            observation = probe_consumption_demand(
                str(purpose), context, self.inventory_audit.goods_catalog(currency))
            self.inventory_audit.record_demand(tick, a, currency, observation)
        attention_context_key, attention_source_event_ids = (
            self.e.city.persist_attention_context(
                agent_id,
                tick,
                str(purpose),
                context.get("attention", {}),
            )
            if int(self.config.get("engine_semantics_version", 1)) >= 12
            else ("", [])
        )
        semantics = int(self.config.get("engine_semantics_version", 1))
        if 7 <= semantics < 11 and a["population_tier"] != "core":
            return PreparedDecision(
                agent_id=agent_id,
                purpose=str(purpose),
                context=context,
                request=None,
                scripted_envelope=scripted_decision(purpose, context),
                attention_context_key=attention_context_key,
                attention_source_event_ids=attention_source_event_ids,
            )

        system, user = self.ctx.render_prompt(context)
        llm_config = self.config.get("llm", {})
        request = LLMRequest(
            role=a["role"] or "citizen",
            purpose=purpose,
            system=system,
            user=user,
            context=context,
            agent_id=agent_id,
            tick=tick,
            max_tokens=_decision_output_budget(llm_config, str(purpose)),
        )
        return PreparedDecision(
            agent_id=agent_id,
            purpose=str(purpose),
            context=context,
            request=request,
            scripted_envelope=None,
            attention_context_key=attention_context_key,
            attention_source_event_ids=attention_source_event_ids,
            typed_menu=self.typed_policy.prepare(context, tick),
        )

    async def _complete_prepared_decision(
        self,
        prepared: PreparedDecision,
    ) -> Optional[dict]:
        """Dispatch a prepared request and normalize its decision envelope."""
        context = prepared.context
        if prepared.scripted_envelope is not None:
            env = prepared.scripted_envelope
            return {
                "agent_id": prepared.agent_id,
                "purpose": prepared.purpose,
                "envelope": env,
                "reasoning": env.get("reasoning", ""),
                "llm_call_id": None,
                "communication_sources": context.get("communication_sources", []),
                "communication_read_context_key": context.get(
                    "communication_read_context_key"),
                "attention_context_key": prepared.attention_context_key or None,
                "attention_source_event_ids": prepared.attention_source_event_ids,
            }

        if prepared.request is None:
            raise RuntimeError("prepared model decision has no request")
        from .selection_services import SelectionService
        selector = SelectionService(self.gw, self.config)
        selection_receipts = []
        if selector.enabled("attention", prepared.request.tick) and context.get("memories"):
            from dataclasses import replace
            memories, receipt = await selector.rank_attention(
                prepared.agent_id, prepared.request.tick, context["memories"],
                goals=context.get("decision_goals", context.get("beliefs", {})), record_event=False)
            if receipt:
                selection_receipts.append(receipt)
            context = {**context, "memories": memories}
            system, user = self.ctx.render_prompt(context)
            prepared = prepared._replace(context=context,
                request=replace(prepared.request, context=context, system=system, user=user),
                typed_menu=self.typed_policy.prepare(context, prepared.request.tick))
        typed = (await self.typed_policy.complete(prepared.request, prepared.typed_menu)
                 if prepared.typed_menu is not None else None)
        resp = typed.response if typed is not None else await self.gw.complete(prepared.request)
        env = typed.envelope if typed is not None else (dict(resp.parsed) if isinstance(resp.parsed, dict) else {})
        raw_reasoning = str(env.get("reasoning", "")).strip()
        ws = getattr(self.e, "world_state", None)
        claims_cache = (
            ws.numeric_claims_cache
            if ws is not None and ws.is_ready(prepared.request.tick)
            else None
        )
        sem_ver = int(
            getattr(
                getattr(self, "e", None),
                "engine_semantics_version",
                (self.config or {}).get("engine_semantics_version") or 2,
            )
        )
        ground_civic_attention = (
            sem_ver >= 28
            or bool(
                ((self.config or {}).get("beliefs") or {}).get(
                    "ground_civic_attention_numbers",
                    False,
                )
            )
        )
        public_reasoning = sanitize_model_numeric_narrative(
            raw_reasoning,
            grounding_enabled=model_grounding_active(
                self.config, prepared.request.tick),
            fallback=(
                "I used the current structured engine facts to choose this action."
            ),
            sources=_decision_numeric_sources(
                context,
                include_civic_attention=ground_civic_attention,
            ),
            claims_cache=claims_cache,
        )
        if typed is not None and typed.suppress_reasoning:
            public_reasoning = ""
        if raw_reasoning or public_reasoning:
            env["reasoning"] = public_reasoning
        return {
            "agent_id": prepared.agent_id,
            "purpose": prepared.purpose,
            "envelope": env,
            "reasoning": public_reasoning,
            "numeric_claims_redacted": public_reasoning != raw_reasoning,
            "llm_call_id": getattr(resp, "call_id", None),
            **({"typed_receipt": typed.receipt} if typed is not None else {}),
            "selection_receipts": selection_receipts,
            "communication_sources": context.get("communication_sources", []),
            "communication_read_context_key": context.get(
                "communication_read_context_key"),
            "attention_context_key": prepared.attention_context_key or None,
            "attention_source_event_ids": prepared.attention_source_event_ids,
        }

    def execute_decisions(self, tick: int, decisions: list[dict]) -> None:
        self._reset_recovery_hire_count(tick)
        agent_ids = [int(d["agent_id"]) for d in decisions]
        with self.executor.batch_cache(agent_ids), self.mem.cache_beliefs(agent_ids):
            self._execute_decisions_inner(tick, decisions)

    def _execute_decisions_inner(self, tick: int, decisions: list[dict]) -> None:
        decision_memories: list[tuple[int, int, str, str, float, str, int, int]] = []
        for d in decisions:
            agent_id = d["agent_id"]
            if d.get("numeric_claims_redacted"):
                self.store.log_event(
                    tick,
                    "model_numeric_narrative_redacted",
                    {
                        "agent_id": int(agent_id),
                        "model_call_id": d.get("llm_call_id"),
                        "purpose": str(d.get("purpose") or "decision"),
                        "reason": "ungrounded_numeric_claim",
                    },
                    phase="EXECUTION",
                    subject_type="agent",
                    subject_id=int(agent_id),
                    importance=1.0,
                )
            operational_overrides = d.get("operational_overrides") or []
            if operational_overrides:
                self.store.log_event(
                    tick,
                    "workforce_recovery_model_action_replaced",
                    {
                        "agent_id": int(agent_id),
                        "model_call_id": d.get("llm_call_id"),
                        "actions": operational_overrides,
                        "replacement": "deterministic_workforce_recovery",
                    },
                    phase="EXECUTION",
                    subject_type="agent",
                    subject_id=int(agent_id),
                    importance=1.5,
                )
            candidate_overrides = d.get(
                "candidate_acceptance_overrides") or {}
            if candidate_overrides:
                self.store.log_event(
                    tick,
                    "workforce_recovery_candidate_actions_coordinated",
                    {
                        "agent_id": int(agent_id),
                        "model_call_id": d.get("llm_call_id"),
                        **candidate_overrides,
                    },
                    phase="EXECUTION",
                    subject_type="agent",
                    subject_id=int(agent_id),
                    importance=1.0,
                )
            env = d["envelope"] or {}
            actions = env.get("actions", []) if isinstance(env, dict) else []
            if not isinstance(actions, list):
                # Model output is a proposal: a malformed action list is
                # rejected, never allowed to crash the phase into a stuck pause.
                actions = []
            supplier_warning_protocol = (
                d.get("llm_call_id") is None
                and any(
                    isinstance(action, dict)
                    and action.get("policy_contract_hash")
                    == SUPPLIER_WARNING_POLICY_CONTRACT_HASH
                    for action in actions
                )
            )
            decision_id = None
            method = None
            if int(self.config.get("engine_semantics_version", 1)) >= 8:
                decision_id, method = self._record_decision(tick, d)
                if int(self.config.get("engine_semantics_version", 1)) >= 12:
                    self.e.city.bind_attention_decision(
                        d.get("attention_context_key"), decision_id)
                    for source_event_id in d.get(
                            "attention_source_event_ids", []):
                        self.causal.create(
                            "event",
                            int(source_event_id),
                            "decision",
                            decision_id,
                            "cited",
                            "actor_claim",
                            created_tick=tick,
                            actor_agent_id=int(agent_id),
                            method=method,
                            provenance={
                                "attention_context_key": d.get(
                                    "attention_context_key"),
                                "lane_limit": self.e.city.lane_limit,
                            },
                        )
                if not supplier_warning_protocol:
                    for source in d.get("communication_sources", []):
                        self.causal.create(
                            "memory", int(source["memory_id"]),
                            "decision", decision_id,
                            "motivated", "actor_claim",
                            actor_agent_id=int(agent_id),
                            method=method,
                            provenance={
                                "message_id": int(source["message_id"]),
                                "read_context_key": d.get("communication_read_context_key"),
                            },
                        )
            model_call_id = d.get("llm_call_id")
            rationale = str(d.get("reasoning") or "").strip()[:500]
            attributed_actions = []
            for action in actions:
                if model_call_id is not None:
                    action = _normalize_model_action(action)
                if not isinstance(action, dict):
                    attributed_actions.append(action)
                    continue
                attributed = dict(action)
                # Provenance is execution metadata, not model-controlled state.
                # Always bind an LLM-originated action to the authoritative call
                # record returned by the gateway, regardless of model output.
                if model_call_id is not None:
                    attributed["model_call_id"] = model_call_id
                if rationale and not attributed.get("rationale_summary"):
                    attributed["rationale_summary"] = rationale
                attributed_actions.append(attributed)
            ext_sub_id = d.get("external_submission_id")
            need_proposals = decision_id is not None and not supplier_warning_protocol or supplier_warning_protocol
            need_events = ext_sub_id is not None
            last_proposal_id = (
                int(self.store.scalar(
                    "SELECT COALESCE(MAX(id),0) FROM action_proposals", default=0))
                if need_proposals else 0
            )
            last_event_id = (
                int(self.store.scalar(
                    "SELECT COALESCE(MAX(id),0) FROM events", default=0))
                if need_events else 0
            )
            results = self.executor.execute_actions(
                tick, agent_id, attributed_actions, phase="EXECUTION")
            record_execution_receipt(self.store, tick, d, results)
            proposals = (
                self.store.query(
                    "SELECT id,payload_json FROM action_proposals WHERE id>? AND tick=? AND actor_id=? "
                    "ORDER BY id",
                    (last_proposal_id, tick, agent_id),
                )
                if need_proposals else []
            )
            if decision_id is not None and not supplier_warning_protocol:
                for proposal in proposals:
                    self.causal.create(
                        "decision", decision_id,
                        "action_proposal", int(proposal["id"]),
                        "triggered", "engine",
                        created_tick=tick,
                        provenance={"execution_order": "agent_id_action_sequence"},
                    )
            if d.get("participant_action_id") is not None:
                self.participant.complete(d.get("participant_action_id"), results, tick)
            external = getattr(self, "external", None)
            if external is not None and ext_sub_id is not None:
                self.mem.flush_belief_updates()
                external_event_ids = [int(row["id"]) for row in self.store.query(
                    "SELECT id FROM events WHERE id>? ORDER BY id", (last_event_id,))]
                external.complete(
                    ext_sub_id, results, tick,
                    event_ids=external_event_ids,
                    resulting_state_hash=external.state_hash(agent_id))
            belief_updates = env.get("belief_updates", [])
            self.mem.apply_belief_updates(
                agent_id, belief_updates, tick,
                source=str(d.get("purpose") or "decision"),
                source_llm_call_id=d.get("llm_call_id"))
            if decision_id is not None:
                if belief_updates:
                    self.mem.flush_belief_updates()
                for update in belief_updates or []:
                    if not isinstance(update, dict) or update.get("key") is None:
                        continue
                    belief = self.store.query_one(
                        "SELECT id FROM beliefs WHERE agent_id=? AND key=?",
                        (agent_id, str(update["key"])),
                    )
                    if belief is None:
                        continue
                    for source in d.get("communication_sources", []):
                        self.causal.create(
                            "memory", int(source["memory_id"]),
                            "belief", int(belief["id"]),
                            "triggered", "engine",
                            created_tick=tick,
                            provenance={
                                "decision_id": decision_id,
                                "rule": (
                                    SUPPLIER_WARNING_POLICY_ID
                                    if supplier_warning_protocol else "decision_belief_update"
                                ),
                            },
                        )
                    if supplier_warning_protocol:
                        for action, proposal in zip(attributed_actions, proposals):
                            if (not isinstance(action, dict)
                                    or action.get("causal_belief_key") != str(update["key"])):
                                continue
                            self.causal.create(
                                "belief", int(belief["id"]),
                                "action_proposal", int(proposal["id"]),
                                "motivated", "actor_claim",
                                created_tick=tick,
                                actor_agent_id=int(agent_id),
                                method=SUPPLIER_WARNING_POLICY_ID,
                                provenance={
                                    "decision_id": decision_id,
                                    "policy_contract_hash": action["policy_contract_hash"],
                                    "policy_input_hash": action["policy_input_hash"],
                                    "read_context_key": d.get(
                                        "communication_read_context_key"),
                                },
                            )
            reasoning = (d.get("reasoning") or "").strip()
            if reasoning:
                decision_memories.append((
                    agent_id, tick, "observation", f"I decided: {reasoning}",
                    1.0, '["self"]', tick, 0,
                ))
        if decision_memories:
            self.mem.observe_many(decision_memories)

    def _record_decision(self, tick: int, decision: dict) -> tuple[int, str]:
        agent_id = int(decision["agent_id"])
        purpose = str(decision.get("purpose") or "decision")
        if decision.get("participant_action_id") is not None:
            method = "participant"
        elif decision.get("llm_call_id") is not None:
            method = "model_call"
        else:
            method = "scripted_policy"
        identity = {
            "tick": int(tick),
            "agent_id": agent_id,
            "purpose": purpose,
            "method": method,
        }
        dedupe_key = hashlib.sha256(
            json.dumps(identity, sort_keys=True, separators=(",", ":")).encode("utf-8")
        ).hexdigest()
        reasoning_fingerprint = hashlib.sha256(
            str(decision.get("reasoning") or "").encode("utf-8")
        ).hexdigest()
        self.store.execute(
            "INSERT OR IGNORE INTO agent_decisions "
            "(dedupe_key,tick,agent_id,purpose,method,model_call_id,read_context_key,"
            "attention_context_key,reasoning_fingerprint) VALUES (?,?,?,?,?,?,?,?,?)",
            (
                dedupe_key, tick, agent_id, purpose, method,
                decision.get("llm_call_id"),
                decision.get("communication_read_context_key"),
                decision.get("attention_context_key"),
                reasoning_fingerprint,
            ),
        )
        row = self.store.query_one(
            "SELECT id,reasoning_fingerprint,attention_context_key "
            "FROM agent_decisions WHERE dedupe_key=?",
            (dedupe_key,),
        )
        if row["reasoning_fingerprint"] != reasoning_fingerprint:
            raise RuntimeError("decision replay identity mismatch")
        if row["attention_context_key"] != decision.get("attention_context_key"):
            raise RuntimeError("decision attention context replay identity mismatch")
        return int(row["id"]), method
