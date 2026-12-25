"""Event observation capture, nightly memory compression, and weekly rollups."""
from __future__ import annotations

import json
from typing import Optional

from engine.keyed_random import policy_seed
from engine.local_participation import is_local
from engine.semantics import AGENT_HARNESS_SEMANTICS_VERSION, is_external_research_semantics
from engine.store import load_json
from llm.gateway import (
    BudgetExceeded, LLMRequest,
)
from .numeric_grounding import (
    model_grounding_active,
    sanitize_model_numeric_narrative,
)
from observability import get_logger
from .runtime_helpers import _gather_fail_fast


logger = get_logger("agents")


class _RuntimeMemoryMixin:
    # ── observation capture from engine events ───────────────────────────────
    _STATIC_OBSERVATION_TEXT = {
        "hired": "I got a job.",
        "fired": "I was let go from my job.",
        "loan_default": "I defaulted on a loan.",
        "loan_arrears": "I missed a loan payment.",
        "illness_onset": "I fell ill.",
        "recovery": "I recovered.",
        "goods_sale": "I bought goods.",
        "retirement": "I retired.",
        "benefit_paid": "I received an unemployment benefit payment.",
        "policy_bought": "I took out health insurance.",
        "policy_lapsed": "My health insurance lapsed - I couldn't pay the premium.",
        "insurance_claim": "My insurance covered part of my medical bill.",
        "pitch_made": "I pitched my company to the venture fund.",
        "vc_funded": "My company raised a venture round.",
    }
    _PAYLOAD_OBSERVATION_KINDS = frozenset({
        "wage_paid", "loan_originated", "deposit_move", "birth",
        "parenthood", "household_child_support", "bank_failure", "death",
    })

    def capture_event_observations(self, tick: int) -> None:
        events = self.store.query_tuples(
            "SELECT kind, subject_type, subject_id, importance, payload_json "
            "FROM events WHERE tick=? AND kind NOT IN "
            "('action_rejected','metrics_snapshot','arrival_scheduled',"
            "'belief_updated','belief_update_normalized','belief_update_rejected',"
            "'model_numeric_narrative_redacted') "
            "ORDER BY id", (tick,))
        semantics = int(self.config.get("engine_semantics_version", 1))
        static_desc = self._STATIC_OBSERVATION_TEXT
        payload_kinds = self._PAYLOAD_OBSERVATION_KINDS
        obs_rows: list[tuple[int, int, str, str, float, str, int, int]] = []
        for kind, subject_type, subject_id, importance_raw, payload_raw in events:
            needs_payload = (
                kind in payload_kinds
                or (
                    isinstance(payload_raw, str)
                    and ("bank_id" in payload_raw or "to_bank" in payload_raw or "firm_id" in payload_raw)
                )
            )
            payload = (load_json(payload_raw, {}) or {}) if needs_payload else None
            importance = float(importance_raw)
            # Direct-subject observation.
            if subject_type == "agent" and subject_id:
                if payload is None:
                    desc = static_desc.get(kind) or f"Something happened: {kind}."
                    ents_json = '["self"]'
                else:
                    desc = self._describe(kind, payload)
                    ents = self._entities(kind, payload)
                    ents_json = '["self"]' if len(ents) == 1 else json.dumps(ents)
                obs_rows.append((
                    int(subject_id), tick, "observation",
                    desc, importance, ents_json, tick, 0,
                ))
            # Bank failure / rumor concern depositors of that bank.
            if kind == "bank_failure":
                bank_id = payload.get("bank_id") if payload else None
                ents_json = json.dumps([f"bank:{bank_id}", f"rumor_bank:{bank_id}"])
                text = f"My bank (bank {bank_id}) failed."
                for dep in self._depositors(bank_id):
                    obs_rows.append((dep, tick, "observation", text, 5.0, ents_json, tick, 0))
            if kind == "death":
                text = f"{(payload or {}).get('name','Someone')} has died."
                for tie in self._ties((payload or {}).get("agent_id")):
                    obs_rows.append((tie, tick, "observation", text, 3.0, '["death"]', tick, 0))
        if obs_rows:
            self.mem.observe_many(obs_rows)

    def _describe(self, kind: str, payload: dict) -> str:
        static = self._STATIC_OBSERVATION_TEXT.get(kind)
        if static is not None:
            return static
        if kind == "wage_paid":
            return f"I was paid {payload.get('wage_cents',0)}c."
        if kind == "loan_originated":
            return f"My loan of {payload.get('amount_cents',0)}c was approved."
        if kind == "deposit_move":
            return f"I moved my deposits to bank {payload.get('to_bank')}."
        if kind == "birth":
            return ("I was born." if int(self.config.get("engine_semantics_version", 1)) >= 15
                    and "birth_key" in payload else "A new dependent joined my household.")
        if kind == "parenthood":
            return f"I became responsible for child {payload.get('child_agent_id')}'s household needs."
        if kind == "household_child_support":
            return (
                f"Child {payload.get('child_agent_id')} received {payload.get('purchased_units', 0)} food units "
                f"from my budget for {payload.get('spent_cents', 0)} {payload.get('currency_code', '')} minor units; "
                f"{payload.get('unmet_units', 0)} units remain unmet."
            )
        return f"Something happened: {kind}."

    def _entities(self, kind: str, payload: dict) -> list[str]:
        ents = ["self"]
        if "bank_id" in payload:
            ents.append(f"bank:{payload['bank_id']}")
        if "to_bank" in payload:
            ents.append(f"bank:{payload['to_bank']}")
        if "firm_id" in payload:
            ents.append(f"firm:{payload['firm_id']}")
        return ents

    def _depositors(self, bank_id) -> list[int]:
        if bank_id is None:
            return []
        rows = self.store.query(
            "SELECT DISTINCT owner_id FROM accounts WHERE bank_id=? AND owner_type='agent'", (bank_id,))
        return [int(r["owner_id"]) for r in rows if r["owner_id"] is not None]

    def _ties(self, agent_id) -> list[int]:
        if agent_id is None:
            return []
        rows = self.store.query(
            "SELECT CASE WHEN agent_a=? THEN agent_b ELSE agent_a END AS other FROM social_ties "
            "WHERE agent_a=? OR agent_b=?", (agent_id, agent_id, agent_id))
        return [int(r["other"]) for r in rows]

    # ── MEMORY: nightly compression + belief extraction ──────────────────────
    async def compress_memories(self, tick: int) -> None:
        # Only agents with observations today need compressing.
        living_world = int(self.config.get("engine_semantics_version", 1)) >= 5
        if living_world:
            rows = self.store.query(
                "SELECT DISTINCT m.agent_id,a.population_tier FROM memories m "
                "JOIN agents a ON a.id=m.agent_id "
                "WHERE m.tick=? AND m.kind='observation' "
                "AND m.agent_id NOT IN (SELECT agent_id FROM memories "
                "WHERE tick=? AND kind='summary') ORDER BY m.agent_id", (tick, tick))
        else:
            rows = self.store.query(
                "SELECT DISTINCT agent_id,NULL AS population_tier FROM memories "
                "WHERE tick=? AND kind='observation' "
                "AND agent_id NOT IN (SELECT agent_id FROM memories "
                "WHERE tick=? AND kind='summary') ORDER BY agent_id", (tick, tick))
        rollup_every = max(1, int(
            self.config.get("cognition", {}).get("memory_rollup_every", 7)))
        # Semantics-v5 uses deterministic daily compression for everyone and a
        # model-capable weekly reflection for the core below. Older semantics
        # retain their daily model path unchanged.
        agent_ids = [] if living_world else [int(r["agent_id"]) for r in rows]
        ext_research = is_external_research_semantics(self.config)
        use_lineage = ext_research and self.mem.lineage_enabled and self.mem._has_lineage_cols()
        use_entities = ext_research and self.mem.preserve_entities_on_rollup
        if living_world and rows:
            obs_by_agent: dict[int, list[tuple[int, str, float, str, int]]] = {}
            for obs_row in self.store.query(
                "SELECT id, agent_id, text, importance, entities_json, "
                + ("depth" if use_lineage else "0 AS depth")
                + " FROM memories WHERE tick=? AND kind='observation' ORDER BY id",
                (tick,),
            ):
                obs_by_agent.setdefault(int(obs_row["agent_id"]), []).append(
                    (
                        int(obs_row["id"]),
                        str(obs_row["text"]),
                        float(obs_row["importance"]),
                        str(obs_row["entities_json"] or "[]"),
                        int(obs_row["depth"] or 0),
                    )
                )
            summary_rows: list[tuple] = []
            for row in rows:
                aid = int(row["agent_id"])
                observations = obs_by_agent.get(aid)
                if not observations:
                    continue
                summary = " | ".join(text for _, text, _, _, _ in observations)[:1800]
                if not summary:
                    continue
                importance = max((imp for _, _, imp, _, _ in observations), default=1.0)
                if use_entities:
                    from .memory import merge_memory_entities
                    ent_json = json.dumps(merge_memory_entities([ent for _, _, _, ent, _ in observations]))
                else:
                    ent_json = "[]"
                if use_lineage:
                    p_ids = sorted(oid for oid, _, _, _, _ in observations)
                    p_depth = 1 + max((d for _, _, _, _, d in observations), default=0)
                    summary_rows.append(
                        (aid, tick, "summary", summary, float(importance), ent_json, tick, 0,
                         json.dumps(p_ids, separators=(",", ":")), p_depth)
                    )
                else:
                    summary_rows.append(
                        (aid, tick, "summary", summary, float(importance), ent_json, tick, 0)
                    )
            if summary_rows:
                with self.store.savepoint(f"tick_{tick}_compress_daily"):
                    self.mem.observe_many(summary_rows)
        sem_tasks = [self._compress_one(tick, aid) for aid in agent_ids]
        results = await _gather_fail_fast(sem_tasks)
        for aid, res in zip(agent_ids, results):
            if isinstance(res, BudgetExceeded):
                raise res
            if isinstance(res, Exception):
                raise res
            if res is None:
                continue
            summary, importance, belief_updates, llm_call_id = res
            self.mem.apply_belief_updates(
                aid, belief_updates, tick, source="memory",
                source_llm_call_id=llm_call_id)
            self.mem.write_summary(aid, tick, summary, importance)

        if tick % rollup_every == 0:
            rollup_start = tick - rollup_every + 1
            if living_world:
                weekly_rows = self.store.query(
                    "SELECT DISTINCT m.agent_id,a.population_tier FROM memories m "
                    "JOIN agents a ON a.id=m.agent_id WHERE m.kind='summary' "
                    "AND m.demoted=0 AND m.tick BETWEEN ? AND ? ORDER BY m.agent_id",
                    (rollup_start, tick))
            else:
                weekly_rows = self.store.query(
                    "SELECT DISTINCT agent_id,NULL AS population_tier FROM memories "
                    "WHERE kind='summary' AND demoted=0 AND tick BETWEEN ? AND ? "
                    "ORDER BY agent_id", (rollup_start, tick))
            if int(self.config.get("engine_semantics_version", 1)) >= 15:
                minors = {int(row["id"]) for row in self.store.query("SELECT id FROM agents WHERE age<18")}
                weekly_rows = [dict(row, population_tier="periphery") if int(row["agent_id"]) in minors else row
                               for row in weekly_rows]
            if int(self.config.get("engine_semantics_version", 1)) >= AGENT_HARNESS_SEMANTICS_VERSION:
                external_ids = {
                    int(row["actor_id"]) for row in self.store.query(
                        "SELECT DISTINCT actor_id FROM external_agent_connections WHERE actor_id IS NOT NULL"
                    )
                }
                if external_ids:
                    weekly_rows = [row for row in weekly_rows if int(row["agent_id"]) not in external_ids]
            weekly_ids = [
                int(r["agent_id"]) for r in weekly_rows
                if not living_world or r["population_tier"] == "core"
            ]
            periphery_weekly = [
                int(r["agent_id"]) for r in weekly_rows
                if living_world and r["population_tier"] != "core"
            ]
            if periphery_weekly:
                daily_by_agent: dict[int, list[tuple[int, str, float, str]]] = {}
                for d_id, d_aid, d_text, d_imp, d_ents in self.store.query_tuples(
                    "SELECT id, agent_id, text, importance, entities_json FROM memories "
                    "WHERE kind='summary' AND demoted=0 AND tick BETWEEN ? AND ? "
                    "ORDER BY tick, id",
                    (rollup_start, tick),
                ):
                    daily_by_agent.setdefault(int(d_aid), []).append(
                        (int(d_id), str(d_text), float(d_imp), str(d_ents or "[]"))
                    )
                periphery_rollups: list[tuple] = []
                for aid in periphery_weekly:
                    daily = daily_by_agent.get(aid)
                    if daily:
                        summary = "Week summary: " + " | ".join(
                            text for _, text, _, _ in daily)[:1800]
                        importance = max(imp for _, _, imp, _ in daily)
                        if ext_research:
                            from .memory import merge_memory_entities
                            ents = merge_memory_entities([e for _, _, _, e in daily]) if use_entities else None
                            pids = [mid for mid, _, _, _ in daily] if use_lineage else None
                            periphery_rollups.append((aid, summary, importance, ents, pids))
                        else:
                            periphery_rollups.append((aid, summary, importance))
                if periphery_rollups:
                    with self.store.savepoint(f"tick_{tick}_compress_weekly"):
                        self.mem.weekly_rollup_many(
                            tick, periphery_rollups, window_start=rollup_start
                        )
            weekly_daily_by_agent: Optional[dict[int, list[dict]]] = None
            weekly_meta_by_agent: Optional[dict[int, list[tuple[int, str]]]] = None
            weekly_obs_by_agent: Optional[dict[int, list[dict]]] = None
            if weekly_ids:
                if ext_research:
                    weekly_ids = [aid for aid in weekly_ids if self.mem.consolidation_allowed(aid, tick)]
            if weekly_ids:
                weekly_daily_by_agent = {}
                if ext_research:
                    weekly_meta_by_agent = {}
                    for start_i in range(0, len(weekly_ids), 500):
                        chunk = weekly_ids[start_i:start_i + 500]
                        marks = ",".join("?" for _ in chunk)
                        for w_id, w_aid, w_tick, w_text, w_imp, w_ents in self.store.query_tuples(
                            f"SELECT id, agent_id, tick, text, importance, entities_json FROM memories "
                            f"WHERE agent_id IN ({marks}) AND kind='summary' AND demoted=0 "
                            f"AND tick BETWEEN ? AND ? ORDER BY tick, id",
                            (*chunk, rollup_start, tick),
                        ):
                            aid_int = int(w_aid)
                            weekly_daily_by_agent.setdefault(aid_int, []).append({
                                "tick": int(w_tick),
                                "text": w_text,
                                "importance": float(w_imp),
                            })
                            weekly_meta_by_agent.setdefault(aid_int, []).append(
                                (int(w_id), str(w_ents or "[]"))
                            )
                else:
                    for start_i in range(0, len(weekly_ids), 500):
                        chunk = weekly_ids[start_i:start_i + 500]
                        marks = ",".join("?" for _ in chunk)
                        for w_aid, w_tick, w_text, w_imp in self.store.query_tuples(
                            f"SELECT agent_id, tick, text, importance FROM memories "
                            f"WHERE agent_id IN ({marks}) AND kind='summary' AND demoted=0 "
                            f"AND tick BETWEEN ? AND ? ORDER BY tick, id",
                            (*chunk, rollup_start, tick),
                        ):
                            weekly_daily_by_agent.setdefault(int(w_aid), []).append({
                                "tick": int(w_tick),
                                "text": w_text,
                                "importance": float(w_imp),
                            })
                if model_grounding_active(self.config, tick):
                    weekly_obs_by_agent = {}
                    for start_i in range(0, len(weekly_ids), 500):
                        chunk = weekly_ids[start_i:start_i + 500]
                        marks = ",".join("?" for _ in chunk)
                        for o_aid, o_tick, o_text in self.store.query_tuples(
                            f"SELECT agent_id, tick, text FROM memories "
                            f"WHERE agent_id IN ({marks}) AND kind='observation' "
                            f"AND tick BETWEEN ? AND ? ORDER BY tick, id",
                            (*chunk, rollup_start, tick),
                        ):
                            weekly_obs_by_agent.setdefault(int(o_aid), []).append({
                                "tick": int(o_tick),
                                "text": o_text,
                            })
                else:
                    weekly_obs_by_agent = {}
            weekly_results = await _gather_fail_fast(
                self._rollup_week(
                    tick,
                    aid,
                    rollup_start,
                    prefetched_daily=(
                        weekly_daily_by_agent.get(aid, [])
                        if weekly_daily_by_agent is not None else None
                    ),
                    prefetched_obs=(
                        weekly_obs_by_agent.get(aid, [])
                        if weekly_obs_by_agent is not None else None
                    ),
                )
                for aid in weekly_ids
            )
            weekly_batch: list[tuple] = []
            for aid, res in zip(weekly_ids, weekly_results, strict=True):
                if isinstance(res, Exception):
                    raise res
                daily_meta = weekly_meta_by_agent.get(aid, []) if weekly_meta_by_agent is not None else []
                max_src_id = max((mid for mid, _ in daily_meta), default=0)
                if res is None:
                    if ext_research:
                        self.mem.record_consolidation_result(
                            aid, tick,
                            had_new_episodes=bool(daily_meta),
                            produced_output=False,
                            max_source_mem_id=max_src_id,
                        )
                    continue
                summary, importance = res
                if ext_research:
                    produced = bool(str(summary or "").strip())
                    self.mem.record_consolidation_result(
                        aid, tick,
                        had_new_episodes=bool(daily_meta),
                        produced_output=produced,
                        max_source_mem_id=max_src_id,
                    )
                    if not produced:
                        continue
                    from .memory import merge_memory_entities
                    ents = merge_memory_entities([ents_j for _, ents_j in daily_meta]) if use_entities else None
                    pids = [mid for mid, _ in daily_meta] if use_lineage else None
                    weekly_batch.append((aid, summary, importance, ents, pids))
                else:
                    weekly_batch.append((aid, summary, importance))
            if weekly_batch:
                self.mem.weekly_rollup_many(
                    tick, weekly_batch, window_start=rollup_start
                )

    async def _compress_one(
        self, tick: int, agent_id: int,
    ) -> Optional[tuple[str, float, list[dict], Optional[int]]]:
        if not is_local(self.e, agent_id, tick=tick):
            return None
        obs = self.mem.todays_observations(agent_id, tick)
        if not obs:
            return
        context = {"observations": obs, "tick": tick, "rng_seed": agent_id * 7 + tick,
                   "infl_hint": self.ctx.inflation_signal()}
        context["rng_seed"] = policy_seed(self.e, "policy.daily_memory", tick, agent_id, context["rng_seed"])
        schema = '{"summary":"concise memory","importance":1.0,"belief_updates":[]}'
        req = LLMRequest(
            role="citizen", purpose="memory",
            system=(
                "Compress today's observations into one concise first-person memory. "
                "Respond ONLY with JSON matching " + schema
                + ". importance must be a number from 0 to 5. belief_updates must "
                  "contain only objects with key and numeric value fields."),
            user=json.dumps(context)[:4000], context=context,
            agent_id=agent_id, tick=tick,
            max_tokens=int(self.config.get("llm", {}).get(
                "memory_max_tokens", 200)))
        resp = await self.gw.complete(req, schema_hint=schema)
        env = resp.parsed if isinstance(resp.parsed, dict) else {}
        raw_summary = str(env.get("summary", "")).strip()
        if raw_summary:
            summary = sanitize_model_numeric_narrative(
                raw_summary,
                grounding_enabled=model_grounding_active(self.config, tick),
                fallback="I reviewed today's recorded observations.",
                sources=[
                    {"tick": tick, "text": str(item.get("text", item))}
                    for item in obs
                ],
            )
        else:
            summary = " | ".join(str(item.get("text", item)) for item in obs)[:1800]
        try:
            importance = float(env.get("importance", 1.0))
        except (TypeError, ValueError):
            importance = 1.0
        updates = env.get("belief_updates", [])
        return (summary, importance, updates if isinstance(updates, list) else [],
                getattr(resp, "call_id", None))

    async def _rollup_week(
        self,
        tick: int,
        agent_id: int,
        rollup_start: Optional[int] = None,
        *,
        prefetched_daily: Optional[list[dict]] = None,
        prefetched_obs: Optional[list[dict]] = None,
    ) -> Optional[tuple[str, float]]:
        if not is_local(self.e, agent_id, tick=tick):
            return None
        start = tick - 6 if rollup_start is None else int(rollup_start)
        if prefetched_daily is not None:
            daily = prefetched_daily
            if not daily:
                return None
        else:
            rows = self.store.query(
                "SELECT tick, text, importance FROM memories WHERE agent_id=? "
                "AND kind='summary' AND demoted=0 AND tick BETWEEN ? AND ? ORDER BY tick, id",
                (agent_id, start, tick))
            if not rows:
                return None
            daily = [{"tick": int(r["tick"]), "text": r["text"],
                      "importance": float(r["importance"])} for r in rows]
        grounding = model_grounding_active(self.config, tick)
        if prefetched_obs is not None:
            observations = prefetched_obs
        else:
            observations = (
                [
                    {"tick": int(row["tick"]), "text": row["text"]}
                    for row in self.store.query(
                        "SELECT tick,text FROM memories WHERE agent_id=? "
                        "AND kind='observation' AND tick BETWEEN ? AND ? ORDER BY tick,id",
                        (agent_id, start, tick),
                    )
                ]
                if grounding else []
            )
        context = {"weekly_summaries": daily, "tick": tick,
                   "rng_seed": agent_id * 701 + tick}
        context["rng_seed"] = policy_seed(self.e, "policy.weekly_memory", tick, agent_id, context["rng_seed"])
        schema = '{"summary":"concise weekly memory","importance":1.0}'
        req = LLMRequest(
            role="citizen", purpose="memory",
            system=("Synthesize the daily summaries into one concise weekly memory. "
                    "Respond ONLY with JSON matching " + schema + "."),
            user=json.dumps(daily)[:4000], context=context,
            agent_id=agent_id, tick=tick,
            max_tokens=int(self.config.get("llm", {}).get(
                "memory_max_tokens", 240)))
        resp = await self.gw.complete(req, schema_hint=schema)
        env = resp.parsed if isinstance(resp.parsed, dict) else {}
        raw_summary = str(env.get("summary", "")).strip()
        if raw_summary:
            summary = sanitize_model_numeric_narrative(
                raw_summary,
                grounding_enabled=model_grounding_active(self.config, tick),
                fallback="I reviewed the recorded weekly summaries.",
                sources=observations + [
                    {"tick": item["tick"], "text": item["text"]}
                    for item in daily
                ],
            )
        else:
            summary = "Week summary: " + " | ".join(r["text"] for r in daily)[:1800]
        fallback_importance = max(r["importance"] for r in daily)
        try:
            importance = float(env.get("importance", fallback_importance))
        except (TypeError, ValueError):
            importance = fallback_importance
        return summary, importance
