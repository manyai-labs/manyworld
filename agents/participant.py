"""Server-authoritative participant control for local sandbox runs.

Participant commands are durable inputs, but they still travel through the
normal ActionExecutor during EXECUTION.  This module never mutates economic
state directly.
"""
from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

from engine.semantics import FIRM_FINANCE_SEMANTICS_VERSION, semantics_version
from engine.store import Store, load_json, open_read_only_connection
from .citizen_actions import citizen_world_action_types


PARTICIPANT_TYPES = citizen_world_action_types()


def _utcnow() -> str:
    return datetime.now(timezone.utc).isoformat()


def _path_value(source: dict, path: list[str], default: Any = None) -> Any:
    value: Any = source
    for part in path:
        if not isinstance(value, dict) or part not in value:
            return default
        value = value[part]
    return value


def _path_assign(target: dict, path: list[str], value: Any) -> None:
    cursor = target
    for part in path[:-1]:
        child = cursor.get(part)
        if not isinstance(child, dict):
            child = {}
            cursor[part] = child
        cursor = child
    cursor[path[-1]] = value


class ParticipantError(RuntimeError):
    def __init__(self, status_code: int, detail: str):
        super().__init__(detail)
        self.status_code = status_code
        self.detail = detail


class ParticipantService:
    """Persist one local participant lease and one command per future tick."""

    def __init__(self, store: Store, context_builder, config: dict):
        self.store = store
        self.ctx = context_builder
        self.config = config
        self.local_currency_action_surfaces = bool(
            config.get("llm", {}).get("local_currency_action_surfaces", False))
        self.engine_semantics_version = semantics_version(config, default=2)
        from engine.bank_funding import FundingPolicy
        self.funding_policy = FundingPolicy.from_config(config, self.engine_semantics_version)
        self.population = None
        self.enabled = bool(config.get("participant_mode", {}).get("enabled", False))
        if self.enabled and config.get("acceptance"):
            raise ValueError("participant mode cannot be enabled for an acceptance run")

    def _control(self):
        return self.store.query_one("SELECT * FROM participant_control WHERE id=1")

    def active_agent_id(self) -> Optional[int]:
        row = self._control()
        if not row or not row["active"] or row["agent_id"] is None:
            return None
        agent = self.store.query_one(
            "SELECT id, alive, kind, age FROM agents WHERE id=?", (int(row["agent_id"]),))
        if not self._controllable(agent) or not self._lease_continuous(row):
            return None
        return int(agent["id"])

    def _available(self, agent) -> bool:
        return bool(agent and agent["alive"] and agent["kind"] == "citizen")

    def _controllable(self, agent) -> bool:
        return self._available(agent)

    def _lease_continuous(self, row) -> bool:
        return True

    def release_if_unavailable(self, tick: int, *, commit: bool) -> bool:
        """Close a stale lease after the citizen dies or otherwise disappears."""
        row = self._control()
        if not row or not row["active"] or row["agent_id"] is None:
            return False
        agent_id = int(row["agent_id"])
        agent = self.store.query_one(
            "SELECT id,alive,kind,age FROM agents WHERE id=?", (agent_id,))
        if self._controllable(agent) and self._lease_continuous(row):
            return False
        self.store.execute(
            "UPDATE participant_control SET active=0,updated_at=? WHERE id=1", (_utcnow(),))
        self.store.execute(
            "UPDATE participant_actions SET status='cancelled' "
            "WHERE agent_id=? AND target_tick>=? AND status='queued'",
            (agent_id, int(tick)),
        )
        self.store.log_event(
            int(tick), "participant_control_released",
            {"agent_id": agent_id, "reason": "citizen_unavailable"}, phase="CONTROL",
            subject_type="agent", subject_id=agent_id, importance=1.5)
        if commit:
            self.store.commit()
        return True

    def _require_enabled(self) -> None:
        if not self.enabled:
            raise ParticipantError(403, "participant mode is disabled for this run")

    def _require_boundary(self, expected_tick: int, running: bool) -> None:
        self._require_enabled()
        if running:
            raise ParticipantError(409, "pause the world before changing participant control")
        meta = self.store.get_meta()
        if meta["active_tick"] is not None:
            raise ParticipantError(409, "participant changes require a completed-day boundary")
        if int(expected_tick) != self.store.tick:
            raise ParticipantError(
                409, f"stale participant state: expected day {expected_tick}, current day {self.store.tick}")

    def acquire(self, agent_id: int, expected_tick: int, *, running: bool) -> dict:
        self._require_boundary(expected_tick, running)
        agent = self.store.query_one(
            "SELECT id, name, kind, alive, age FROM agents WHERE id=?", (int(agent_id),))
        if not agent:
            raise ParticipantError(404, "citizen not found")
        if not self._controllable(agent):
            raise ParticipantError(409, "only a living citizen can be controlled")
        current = self.active_agent_id()
        if current is not None and current != int(agent_id):
            raise ParticipantError(409, f"citizen {current} is already under participant control")
        self.store.execute(
            "INSERT INTO participant_control(id,agent_id,active,acquired_tick,updated_at) "
            "VALUES(1,?,1,?,?) ON CONFLICT(id) DO UPDATE SET "
            "agent_id=excluded.agent_id,active=1,acquired_tick=excluded.acquired_tick,"
            "updated_at=excluded.updated_at",
            (int(agent_id), self.store.tick, _utcnow()),
        )
        self.store.set_meta(participant_influenced=1)
        self.store.log_event(
            self.store.tick, "participant_control_acquired",
            {"agent_id": int(agent_id), "name": agent["name"]}, phase="CONTROL",
            subject_type="agent", subject_id=int(agent_id), importance=1.5)
        self.store.commit()
        return self.status(running=False)

    def release(self, expected_tick: int, *, running: bool, reason: str = "released") -> dict:
        self._require_boundary(expected_tick, running)
        agent_id = self.active_agent_id()
        if agent_id is None:
            raise ParticipantError(409, "no citizen is under participant control")
        self.store.execute(
            "UPDATE participant_control SET active=0,updated_at=? WHERE id=1", (_utcnow(),))
        self.store.execute(
            "UPDATE participant_actions SET status='cancelled' "
            "WHERE agent_id=? AND target_tick>? AND status='queued'",
            (agent_id, self.store.tick),
        )
        self.store.log_event(
            self.store.tick, "participant_control_released",
            {"agent_id": agent_id, "reason": reason}, phase="CONTROL",
            subject_type="agent", subject_id=agent_id, importance=1.2)
        self.store.commit()
        return self.status(running=False)

    def has_queued_action(self) -> bool:
        agent_id = self.active_agent_id()
        if agent_id is None:
            return False
        return bool(self.store.scalar(
            "SELECT COUNT(*) FROM participant_actions "
            "WHERE agent_id=? AND target_tick=? AND status='queued'",
            (agent_id, self.store.tick + 1), default=0))

    def queue_action(
        self, expected_tick: int, action: dict, reasoning: str = "", *, running: bool,
    ) -> dict:
        self._require_boundary(expected_tick, running)
        agent_id = self.active_agent_id()
        if agent_id is None:
            raise ParticipantError(409, "take control of a citizen before choosing an action")
        normalized = self._normalize_action(agent_id, action)
        target_tick = self.store.tick + 1
        prior = self.store.query_one(
            "SELECT id FROM participant_actions WHERE agent_id=? AND target_tick=?",
            (agent_id, target_tick))
        self.store.execute(
            "INSERT INTO participant_actions(agent_id,target_tick,action_json,reasoning,status,"
            "result_json,created_at,executed_at) VALUES(?,?,?,?,'queued',NULL,?,NULL) "
            "ON CONFLICT(agent_id,target_tick) DO UPDATE SET action_json=excluded.action_json,"
            "reasoning=excluded.reasoning,status='queued',result_json=NULL,executed_at=NULL",
            (agent_id, target_tick, json.dumps(normalized), str(reasoning).strip()[:500], _utcnow()),
        )
        event = "participant_action_replaced" if prior else "participant_action_queued"
        self.store.set_meta(participant_influenced=1)
        self.store.log_event(
            self.store.tick, event,
            {"agent_id": agent_id, "target_tick": target_tick, "action": normalized},
            phase="CONTROL", subject_type="agent", subject_id=agent_id, importance=1.2)
        self.store.commit()
        return self.status(running=False)

    def status(self, *, running: bool) -> dict:
        if not self.enabled:
            reason = "disabled for acceptance runs" if self.config.get("acceptance") else "disabled by config"
            return {"enabled": False, "reason": reason, "active": False}
        meta = self.store.get_meta()
        if not running and meta["active_tick"] is None:
            self.release_if_unavailable(self.store.tick, commit=True)
        agent_id = self.active_agent_id()
        control = None
        catalog: list[dict] = []
        queued = None
        if agent_id is not None:
            agent = self.store.query_one(
                "SELECT id,name,occupation,age,health,retired FROM agents WHERE id=?", (agent_id,))
            control = dict(agent) if agent else {"id": agent_id}
            catalog = self.action_catalog(agent_id)
            row = self.store.query_one(
                "SELECT * FROM participant_actions WHERE agent_id=? AND target_tick=? "
                "ORDER BY id DESC LIMIT 1", (agent_id, self.store.tick + 1))
            if row:
                queued = {
                    "id": int(row["id"]), "target_tick": int(row["target_tick"]),
                    "action": load_json(row["action_json"], {}), "reasoning": row["reasoning"],
                    "status": row["status"],
                }
        last = self.store.query_one(
            "SELECT * FROM participant_actions WHERE status IN ('executed','rejected') "
            "ORDER BY executed_at DESC,id DESC LIMIT 1")
        education = (self.ctx.e.education.decision_context(agent_id, self.store.tick)
                     if self.engine_semantics_version >= 22 and agent_id is not None
                     and meta["active_tick"] is None else None)
        production = (self.ctx.e.production_network.decision_context(agent_id, self.store.tick)
                      if self.engine_semantics_version >= 23 and agent_id is not None
                      and meta["active_tick"] is None else None)
        return {
            "enabled": True, "active": agent_id is not None, "running": bool(running),
            **({"production_network": production} if production is not None else {}),
            **({"education": education} if education is not None else {}),
            "controlled_agent": control, "completed_tick": self.store.tick,
            "next_tick": self.store.tick + 1, "queued_action": queued,
            "action_catalog": catalog,
            "last_result": ({
                "agent_id": int(last["agent_id"]), "target_tick": int(last["target_tick"]),
                "action": load_json(last["action_json"], {}), "status": last["status"],
                "result": load_json(last["result_json"], []),
            } if last else None),
        }

    def history(
        self, agent_id: int, *, limit: int = 50, before_id: Optional[int] = None,
    ) -> dict:
        """Return a bounded, newest-first audit history for one citizen."""
        self._require_enabled()
        agent = self.store.query_one(
            "SELECT id,name,kind FROM agents WHERE id=?", (int(agent_id),))
        if not agent:
            raise ParticipantError(404, "citizen not found")
        if agent["kind"] != "citizen":
            raise ParticipantError(409, "participant history is available only for citizens")
        bounded_limit = max(1, min(100, int(limit)))
        params: list[Any] = [int(agent_id)]
        before = ""
        if before_id is not None:
            before = " AND id<?"
            params.append(int(before_id))
        params.append(bounded_limit + 1)
        rows = list(self.store.query(
            "SELECT id,agent_id,target_tick,action_json,reasoning,status,result_json,"
            "source_action_id,created_at,executed_at FROM participant_actions "
            f"WHERE agent_id=?{before} ORDER BY id DESC LIMIT ?", tuple(params)))
        has_more = len(rows) > bounded_limit
        rows = rows[:bounded_limit]
        items = [{
            "id": int(row["id"]),
            "agent_id": int(row["agent_id"]),
            "target_tick": int(row["target_tick"]),
            "action": load_json(row["action_json"], {}),
            "reasoning": row["reasoning"] or "",
            "status": row["status"],
            "result": load_json(row["result_json"], None),
            "source_action_id": (
                int(row["source_action_id"])
                if row["source_action_id"] is not None else None),
            "created_at": row["created_at"],
            "executed_at": row["executed_at"],
        } for row in rows]
        return {
            "agent": {"id": int(agent["id"]), "name": agent["name"]},
            "items": items,
            "next_before_id": int(rows[-1]["id"]) if has_more and rows else None,
        }

    def action_catalog(self, agent_id: int, *, target_tick: int | None = None) -> list[dict]:
        agent = self.store.query_one("SELECT * FROM agents WHERE id=?", (int(agent_id),))
        if not self._available(agent):
            return []
        eval_tick = self.store.tick + 1 if target_tick is None else int(target_tick)
        ctx = self.ctx.build(agent, eval_tick, read_only=True)
        prices = ctx.get("prices", [])
        jobs = ctx.get("jobs", [])
        listed = ctx.get("listed_firms", [])
        banks = [bank for bank in ctx.get("banks", []) if bank.get("status") == "open"]
        current_bank = ctx.get("state", {}).get("bank_id")
        destinations = [bank for bank in banks if bank.get("id") != current_bank]
        if self.local_currency_action_surfaces:
            primary_currency = str(self.store.scalar(
                "SELECT ac.currency_code FROM agents a JOIN accounts ac "
                "ON ac.id=a.checking_account_id WHERE a.id=?", (int(agent_id),),
                default="USD") or "USD")
            account_rows = self.store.query(
                "SELECT ac.id,ac.owner_type,ac.owner_id,ac.label,ac.currency_code,"
                "COALESCE(a.name,f.name,ac.label) AS name "
                "FROM accounts ac LEFT JOIN agents a ON ac.owner_type='agent' AND a.id=ac.owner_id "
                "LEFT JOIN firms f ON ac.owner_type='firm' AND f.id=ac.owner_id "
                "WHERE ac.id<>? AND ac.currency_code=? "
                "AND (ac.owner_type<>'agent' OR a.alive=1) ORDER BY ac.id LIMIT 250",
                (int(agent["checking_account_id"] or 0), primary_currency))
        else:
            account_rows = self.store.query(
                "SELECT ac.id,ac.owner_type,ac.owner_id,ac.label,"
                "COALESCE(a.name,f.name,ac.label) AS name "
                "FROM accounts ac LEFT JOIN agents a ON ac.owner_type='agent' AND a.id=ac.owner_id "
                "LEFT JOIN firms f ON ac.owner_type='firm' AND f.id=ac.owner_id "
                "WHERE ac.id<>? AND (ac.owner_type<>'agent' OR a.alive=1) "
                "ORDER BY ac.id LIMIT 250", (int(agent["checking_account_id"] or 0),))
        accounts = [dict(row) for row in account_rows if not (self.engine_semantics_version >= 22
                    and row["owner_type"] == "education_enrollment")]
        firm = ctx.get("my_firm")
        applications = ctx.get("firm_applications", [])
        incoming_job_offers = ctx.get("incoming_job_offers", [])
        firm_job_offers = ctx.get("firm_job_offers", [])
        ipo_offerings = ctx.get("ipo_offerings", [])
        lawyers = [dict(row) for row in self.store.query(
            "SELECT id,name FROM agents WHERE alive=1 AND lower(COALESCE(occupation,''))='lawyer' "
            "ORDER BY id")]

        from .participant_catalog import build_citizen_catalog_items
        from .participant_catalog_firm import append_firm_and_civ_catalog_items

        items = build_citizen_catalog_items(
            self,
            agent=agent,
            agent_id=agent_id,
            eval_tick=eval_tick,
            ctx=ctx,
            prices=prices,
            jobs=jobs,
            listed=listed,
            banks=banks,
            current_bank=current_bank,
            destinations=destinations,
            accounts=accounts,
            incoming_job_offers=incoming_job_offers,
            ipo_offerings=ipo_offerings,
            lawyers=lawyers,
        )
        return append_firm_and_civ_catalog_items(
            self,
            items,
            agent=agent,
            agent_id=agent_id,
            eval_tick=eval_tick,
            ctx=ctx,
            banks=banks,
            firm=firm,
            applications=applications,
            firm_job_offers=firm_job_offers,
        )

    def _normalize_action(self, agent_id: int, action: Any, *, catalog: list[dict] | None = None,
                          target_tick: int | None = None) -> dict:
        if not isinstance(action, dict):
            raise ParticipantError(400, "action must be a JSON object")
        action_type = str(action.get("type", ""))
        if action_type not in PARTICIPANT_TYPES:
            raise ParticipantError(400, f"action type {action_type or '<missing>'} is not available")
        exact_bid_terms = self.engine_semantics_version >= 20 and action_type in {"place_estate_property_bid", "place_estate_unlisted_bid"}
        exact_credit = self.funding_policy is not None and action_type == "apply_loan"
        variant = str(action.get("variant", "default"))
        descriptors = [item for item in (self.action_catalog(agent_id, target_tick=target_tick)
                                         if catalog is None else catalog)
                       if item["type"] == action_type and item.get("variant", "default") == variant]
        if not descriptors:
            raise ParticipantError(400, "action is not available to the controlled citizen")
        descriptor = descriptors[0]
        if not descriptor.get("enabled", True):
            raise ParticipantError(409, descriptor.get("disabled_reason", "action is currently unavailable"))
        normalized: dict[str, Any] = {"type": action_type}
        allowed = {"type", "variant"}
        nested_allowed: dict[str, set[str]] = {}
        for field in descriptor.get("fields", []):
            name = field["name"]
            path = list(field.get("action_path") or [name])
            allowed.add(path[0])
            if len(path) > 1:
                nested_allowed.setdefault(path[0], set()).add(path[1])
            kind = field.get("kind")
            exact_production = action_type in {"purchase_production_input", "install_production_capital"}
            exact_housing = action_type in {"rent_construction_home", "specify_construction_materials"}
            if kind == 'hidden' and exact_housing:
                # A housing capability binds the exact project, terms and day.
                # Missing fields must not inherit a different current offer.
                if _path_value(action, path, None) != field.get("default"):
                    raise ParticipantError(409, f'{name} is stale or unavailable')
            if kind == 'hidden' and (exact_production or (
                    action_type in {'found_company', 'pitch_vc'} and descriptor.get('available') is True)):
                supplied = _path_value(action, path, field.get('default'))
                if supplied != field.get('default'):
                    raise ParticipantError(409, f'{name} is stale or unavailable')
            # Hidden fields are server-owned capability data. A client may echo
            # them, but it cannot redirect an action to another firm or role.
            value = (field.get("default") if kind == "hidden" else
                     _path_value(action, path, field.get("default")))
            if value is None or value == "":
                if field.get("required", True):
                    raise ParticipantError(400, f"{name} is required")
                continue
            if kind in {"number", "hidden"} and isinstance(field.get("default"), bool):
                value = bool(value)
            elif kind == "number":
                if isinstance(value, bool):
                    raise ParticipantError(400, f"{name} must be an integer")
                # Exact prices and deadlines must never be rounded by form coercion.
                strict_number = exact_credit or exact_bid_terms or (exact_housing and name == "daily_rent_cents")
                if strict_number and not isinstance(value, (int, str)):
                    raise ParticipantError(400, f"{name} must be an integer")
                try:
                    value = int(value)
                except (TypeError, ValueError):
                    raise ParticipantError(400, f"{name} must be an integer") from None
                if value < int(field.get("min", value)):
                    raise ParticipantError(400, f"{name} must be at least {field['min']}")
                if strict_number and value > int(field.get("max", value)):
                    raise ParticipantError(400, f"{name} must be at most {field['max']}")
            elif kind == "select":
                if exact_credit and name == "bank_id" and type(value) is not int:
                    raise ParticipantError(400, "bank_id must be an integer")
                values = [option["value"] for option in field.get("options", [])]
                if value not in values:
                    raise ParticipantError(409, f"{name} is stale or unavailable")
            elif kind == "text":
                value = str(value).strip()
                if field.get("required", True) and not value:
                    raise ParticipantError(400, f"{name} is required")
                value = value[:int(field.get("max_length", 500))]
            elif kind == "float":
                if isinstance(value, bool):
                    raise ParticipantError(400, f"{name} must be a number")
                try:
                    value = float(value)
                except (TypeError, ValueError):
                    raise ParticipantError(400, f"{name} must be a number") from None
                import math
                if not math.isfinite(value):
                    raise ParticipantError(400, f"{name} must be finite")
                if "min" in field and value < float(field["min"]):
                    raise ParticipantError(400, f"{name} must be at least {field['min']}")
                if "max" in field and value > float(field["max"]):
                    raise ParticipantError(400, f"{name} must be at most {field['max']}")
            elif kind in {'people', 'care', 'json'}:
                if isinstance(value, str):
                    if len(value) > int(field.get('max_length', 16384)):
                        raise ParticipantError(400, f'{name} is too long')
                    try:
                        value = json.loads(value)
                    except ValueError:
                        raise ParticipantError(400, f'{name} must be valid JSON') from None
            _path_assign(normalized, path, value)
        for root, names in nested_allowed.items():
            supplied = action.get(root)
            if supplied is not None and not isinstance(supplied, dict):
                raise ParticipantError(400, f"{root} must be a JSON object")
            if isinstance(supplied, dict):
                nested_extras = set(supplied).difference(names)
                if nested_extras:
                    raise ParticipantError(
                        400, f"unexpected {root} fields: {sorted(nested_extras)}")
        extras = set(action).difference(allowed)
        if extras:
            raise ParticipantError(400, f"unexpected action fields: {sorted(extras)}")
        if exact_credit and normalized["cash_collateral_cents"] > normalized["amount"]:
            raise ParticipantError(400, "cash collateral cannot exceed the requested loan amount")
        return normalized

    def normalize_action(self, agent_id: int, action: Any, *, target_tick: int | None = None) -> dict:
        """Validate an action against the shared, state-filtered participant catalog."""
        return self._normalize_action(agent_id, action, target_tick=target_tick)

    def decision_for_tick(self, tick: int) -> Optional[dict]:
        row = self._replay_action(tick)
        if isinstance(row, dict) and row.get("replay_idle"):
            self.store.log_event(tick, "participant_idle", {"agent_id": row["agent_id"]}, phase="MORNING",
                                 subject_type="agent", subject_id=row["agent_id"], importance=0.8)
            return {"agent_id": row["agent_id"], "purpose": "participant_idle",
                    "envelope": {"actions": [{"type": "do_nothing"}], "belief_updates": []},
                    "reasoning": "Participant explicitly supplied no command.",
                    "llm_call_id": None, "participant_action_id": None}
        if row is None:
            self.release_if_unavailable(tick, commit=False)
            agent_id = self.active_agent_id()
            if agent_id is None:
                return None
            row = self.store.query_one(
                "SELECT * FROM participant_actions WHERE agent_id=? AND target_tick=? "
                "AND status='queued' ORDER BY id DESC LIMIT 1", (agent_id, tick))
            if row is None:
                self.store.log_event(
                    tick, "participant_idle", {"agent_id": agent_id}, phase="MORNING",
                    subject_type="agent", subject_id=agent_id, importance=0.8)
                return {"agent_id": agent_id, "purpose": "participant_idle",
                        "envelope": {"actions": [{"type": "do_nothing"}], "belief_updates": []},
                        "reasoning": "Participant explicitly supplied no command.",
                        "llm_call_id": None, "participant_action_id": None}
        action = load_json(row["action_json"], {})
        return {
            "agent_id": int(row["agent_id"]), "purpose": "participant",
            "envelope": {"actions": [action], "belief_updates": []},
            "reasoning": str(row["reasoning"] or "Participant-selected action."),
            "llm_call_id": None, "participant_action_id": int(row["id"]),
        }

    def _replay_action(self, tick: int):
        source_path = self.config.get("replay_source_path")
        if not source_path:
            return None
        path = Path(str(source_path))
        if not path.exists():
            return None
        if self.config.get("replay_source_closed") is True:
            conn = open_read_only_connection(str(path), require_closed=True)
        else:
            conn = sqlite3.connect(f"file:{path.resolve().as_posix()}?mode=ro", uri=True)
        conn.row_factory = sqlite3.Row
        try:
            exists = conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='participant_actions'").fetchone()
            if not exists:
                return None
            source = conn.execute(
                "SELECT * FROM participant_actions WHERE target_tick=? "
                "AND status IN ('executed','rejected') ORDER BY id LIMIT 1", (tick,)).fetchone()
            if not source:
                if self.engine_semantics_version >= 13:
                    idle = conn.execute("SELECT payload_json FROM events WHERE tick=? AND kind='participant_idle' ORDER BY id LIMIT 1", (tick,)).fetchone()
                    if idle:
                        return {"replay_idle": True, "agent_id": int(json.loads(idle["payload_json"])["agent_id"])}
                return None
            self.store.execute(
                "INSERT OR IGNORE INTO participant_actions(agent_id,target_tick,action_json,reasoning,"
                "status,source_action_id,created_at) VALUES(?,?,?,?,'queued',?,?)",
                (int(source["agent_id"]), tick, source["action_json"], source["reasoning"],
                 int(source["id"]), _utcnow()),
            )
            self.store.set_meta(participant_influenced=1)
            return self.store.query_one(
                "SELECT * FROM participant_actions WHERE agent_id=? AND target_tick=?",
                (int(source["agent_id"]), tick))
        finally:
            conn.close()

    def complete(self, action_id: Optional[int], results: list[dict], tick: int) -> None:
        if action_id is None:
            return
        row = self.store.query_one("SELECT * FROM participant_actions WHERE id=?", (int(action_id),))
        if not row or row["status"] != "queued":
            return
        ok = bool(results) and all(bool(result.get("ok")) for result in results)
        status = "executed" if ok else "rejected"
        self.store.execute(
            "UPDATE participant_actions SET status=?,result_json=?,executed_at=? WHERE id=?",
            (status, json.dumps(results), _utcnow(), int(action_id)))
        action = load_json(row["action_json"], {})
        public_results = results
        if (self.engine_semantics_version >= FIRM_FINANCE_SEMANTICS_VERSION
                and action.get("type") in {"publish_disclosure", "close_merger"}):
            # The participant's private receipt retains the raw executor result.
            # Its public completion event is status-only, including before commit.
            public_results = [{k: v for k, v in result.items()
                               if k in {"ok", "reason", "status", "disclosure_id", "merger_id"}}
                              for result in results]
        self.store.log_event(
            tick, f"participant_action_{status}",
            {"participant_action_id": int(action_id), "agent_id": int(row["agent_id"]),
             "action": action, "results": public_results},
            phase="EXECUTION", subject_type="agent", subject_id=int(row["agent_id"]),
            importance=1.5 if ok else 1.0)
