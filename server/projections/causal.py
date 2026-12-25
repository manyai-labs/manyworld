"""Policy-filtered deterministic causal neighborhoods and semantic rows."""
from __future__ import annotations

from collections import deque

from causal import CausalLinkService
from communications.policy import CommunicationPolicy, MessageField, Principal
from engine.store import load_json
from .decisions import is_private_bank_funding_event, observer_event_payload, redact_firm_finance_action_result
from .education import (PRIVATE_ACTION_TYPES, PRIVATE_EVENT_TYPES, HOUSING_PRIVATE_ACTION_TYPES,
                        is_private_education_event, is_private_housing_event, private_action_receipt)

_EDGE_REDACTED_KEYS = frozenset({
    "body",
    "body_text",
    "text",
    "content",
    "excerpt",
    "memory_note",
    "subject",
    "message",
    "rationale",
    "rationale_summary",
    "prompt",
    "response",
    "secret",
    "password",
    "token",
    "cash_collateral_cents",
    "bank_after",
    "required_outflow_cents",
    "ledger_entry_frontier",
    "buyer_account_id",
    "seller_account_id",
    "settlement_payouts",
    "closing_shares",
    "ownership_frontiers",
})
_PRIVATE_ACTION_IDENTITY_KEYS = frozenset({
    "actor_id",
    "student_id",
    "payer_account_id",
    "household_id",
    "applicant_id",
})


def _parse_positive_int(value) -> int | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        return None
    return parsed if parsed > 0 else None


def _sanitize_edge_value(
    value,
    *,
    store,
    policy: CommunicationPolicy,
    principal: Principal,
    as_of_tick: int,
):
    if isinstance(value, dict):
        return _sanitize_edge_mapping(
            value, store=store, policy=policy, principal=principal, as_of_tick=as_of_tick
        )
    if isinstance(value, list):
        return [
            _sanitize_edge_value(
                item, store=store, policy=policy, principal=principal, as_of_tick=as_of_tick
            )
            for item in value
        ]
    return value


def _sanitize_edge_mapping(
    raw: dict,
    *,
    store,
    policy: CommunicationPolicy,
    principal: Principal,
    as_of_tick: int,
) -> dict:
    if not isinstance(raw, dict):
        return {}
    for key, raw_msg in raw.items():
        if str(key).casefold() == "message_id" and raw_msg is not None:
            msg_id = _parse_positive_int(raw_msg)
            if msg_id is None or not policy.can_read_field(
                principal, msg_id, MessageField.BODY, as_of_tick
            ).allowed:
                return {"visibility": "redacted"}
    action_type = raw.get("action_type")
    if not isinstance(action_type, str):
        action_obj = raw.get("action")
        if isinstance(action_obj, dict) and isinstance(action_obj.get("type"), str):
            action_type = action_obj["type"]
        elif isinstance(raw.get("type"), str):
            action_type = raw["type"]
    is_private_action = isinstance(action_type, str) and action_type in PRIVATE_ACTION_TYPES
    cleaned: dict = {}
    for key, value in raw.items():
        key_cf = str(key).casefold()
        if key_cf in _EDGE_REDACTED_KEYS:
            continue
        if key_cf == "transaction_id":
            txn_id = _parse_positive_int(value)
            if txn_id is not None and _firm_finance_private_node(store, "ledger_transaction", txn_id):
                continue
        if is_private_action and key_cf in _PRIVATE_ACTION_IDENTITY_KEYS:
            continue
        if key == "action_result":
            redacted = redact_firm_finance_action_result(store, action_type, value)
            if is_private_action:
                _, redacted = private_action_receipt(action_type, redacted)
            cleaned[key] = _sanitize_edge_value(
                redacted, store=store, policy=policy, principal=principal, as_of_tick=as_of_tick
            )
        elif key == "action" and is_private_action:
            cleaned[key] = {"type": action_type}
        else:
            cleaned[key] = _sanitize_edge_value(
                value, store=store, policy=policy, principal=principal, as_of_tick=as_of_tick
            )
    return cleaned


def _message_for_memory(store, memory_id: int) -> int | None:
    value = store.scalar(
        "SELECT message_id FROM comm_deliveries WHERE memory_id=?", (int(memory_id),),
        default=None)
    return int(value) if value is not None else None


def _housing_private_node(store, kind, object_id):
    if kind == "action_proposal":
        return store.scalar("SELECT action_type FROM action_proposals WHERE id=?", (object_id,)) in HOUSING_PRIVATE_ACTION_TYPES
    if kind == "ledger_transaction":
        return store.scalar("SELECT kind FROM transactions WHERE id=?", (object_id,)) == "construction_home_rent"
    if kind == "event":
        row = store.query_one("SELECT kind,payload_json FROM events WHERE id=?", (object_id,))
        return bool(row and is_private_housing_event(row["kind"], load_json(row["payload_json"], {}) or {}))
    return False


def _firm_finance_private_node(store, kind, object_id):
    if kind != "ledger_transaction":
        return False
    transaction = store.query_one("SELECT kind,tick FROM transactions WHERE id=?", (object_id,))
    if transaction is None or transaction["kind"] not in {"vc_investment", "equity_trade", "merger_close"}:
        return False
    event_kind = {"vc_investment": "vc_funded", "equity_trade": "trade",
                  "merger_close": "merger_closed"}[transaction["kind"]]
    predicate = (
        "kind=? AND json_extract(payload_json,'$.transaction_id')=? "
        "AND (kind='vc_funded' OR (kind='trade' AND json_type(payload_json,'$.trade_id') IS NOT NULL) "
        "OR (kind='merger_closed' AND (json_type(payload_json,'$.ownership_frontiers') IS NOT NULL "
        "OR json_type(payload_json,'$.settlement_payouts') IS NOT NULL "
        "OR json_type(payload_json,'$.closing_shares') IS NOT NULL)))")
    # Normal receipts share the settlement tick. A damaged finance receipt
    # can still carry a private marker; retain the conservative fallback only
    # for these three kinds, never search the journal for unrelated ledger legs.
    return bool(store.scalar(
        f"SELECT 1 FROM events WHERE tick=? AND {predicate} LIMIT 1",
        (transaction["tick"], event_kind, object_id)) or store.scalar(
        f"SELECT 1 FROM events WHERE {predicate} LIMIT 1", (event_kind, object_id)))


def _node_allowed(store, policy, principal, node: dict, as_of_tick: int) -> bool:
    kind = str(node["kind"])
    object_id = int(node["id"])
    if _housing_private_node(store, kind, object_id) or _firm_finance_private_node(store, kind, object_id):
        return False
    if kind == "message":
        return policy.can_read_field(
            principal, object_id, MessageField.EXISTENCE, as_of_tick).allowed
    if kind == "memory":
        message_id = _message_for_memory(store, object_id)
        if message_id is not None:
            return policy.can_read_field(
                principal, message_id, MessageField.EXISTENCE, as_of_tick).allowed
    return True


def _semantic_row(
    store,
    node: dict,
    *,
    policy: CommunicationPolicy | None = None,
    principal: Principal | None = None,
    as_of_tick: int | None = None,
) -> dict:
    kind = str(node["kind"])
    object_id = int(node["id"])
    base = {"stable_ref": node, "kind": kind, "id": object_id}
    if kind == "event":
        row = store.query_one(
            "SELECT tick,phase,kind,subject_type,subject_id,importance,payload_json "
            "FROM events WHERE id=?", (object_id,))
        if row:
            payload = load_json(row["payload_json"], {}) or {}
            anonymous = (
                row["kind"] in PRIVATE_EVENT_TYPES
                or is_private_education_event(row["kind"], payload)
                or is_private_housing_event(row["kind"], payload)
                or (
                    is_private_bank_funding_event(row["kind"], payload)
                    and str(row["subject_type"] or "").casefold() == "agent"
                )
            )
            base.update({
                "tick": int(row["tick"]), "phase": row["phase"], "label": row["kind"],
                "subject_type": None if anonymous else row["subject_type"], "subject_id": None if anonymous else row["subject_id"],
                "importance": float(row["importance"]),
                "payload": observer_event_payload(row["kind"], payload),
            })
    elif kind == "action_proposal":
        row = store.query_one(
            "SELECT tick,actor_id,action_type,payload_json,validation_status,result_json "
            "FROM action_proposals WHERE id=?", (object_id,))
        if row:
            prop_payload = load_json(row["payload_json"], {}) or {}
            result = load_json(row["result_json"], None)
            result = redact_firm_finance_action_result(store, row["action_type"], result)
            is_private_action = row["action_type"] in PRIVATE_ACTION_TYPES
            is_private_collateral_loan = (
                row["action_type"] == "apply_loan"
                and isinstance(prop_payload, dict)
                and "cash_collateral_cents" in prop_payload
            )
            if is_private_action:
                _, result = private_action_receipt(row["action_type"], result)
            elif is_private_collateral_loan:
                result = {
                    "ok": result.get("ok") if isinstance(result, dict) else None,
                    "visibility": "private_bank_funding",
                }
            base.update({
                "tick": int(row["tick"]), "label": row["action_type"],
                "actor_id": None if (is_private_action or is_private_collateral_loan) else int(row["actor_id"]),
                "status": row["validation_status"],
                "result": result,
            })
    elif kind == "ledger_transaction":
        row = store.query_one(
            "SELECT tick,kind,memo,currency_code FROM transactions WHERE id=?", (object_id,))
        if row:
            # Exclude interbank reserve settlement legs posted alongside cross-bank transfers
            # so a single customer transfer is never double-counted; fall back to full positive
            # sum for pure bank-reserve transactions.
            non_reserve_amount = int(store.scalar(
                "SELECT COALESCE(SUM(CASE WHEN le.delta_cents > 0 THEN le.delta_cents ELSE 0 END), 0) "
                "FROM ledger_entries le JOIN accounts a ON a.id=le.account_id "
                "WHERE le.txn_id=? AND NOT (a.owner_type='bank' AND a.kind='reserve')",
                (object_id,),
                default=0,
            ) or 0)
            amount_cents = (
                non_reserve_amount
                if non_reserve_amount > 0
                else int(store.scalar(
                    "SELECT COALESCE(SUM(CASE WHEN delta_cents > 0 THEN delta_cents ELSE 0 END), 0) "
                    "FROM ledger_entries WHERE txn_id=?",
                    (object_id,),
                    default=0,
                ) or 0)
            )
            base.update({
                "tick": int(row["tick"]),
                "label": row["kind"],
                "memo": row["memo"],
                "amount_cents": amount_cents,
                "currency_code": str(row["currency_code"] or "USD"),
            })
    elif kind == "message":
        row = store.query_one(
            "SELECT m.created_tick,m.sender_agent_id,m.visibility,m.status,t.subject,"
            "a.name AS sender_name "
            "FROM comm_messages m JOIN comm_threads t ON t.id=m.thread_id "
            "LEFT JOIN agents a ON a.id=m.sender_agent_id WHERE m.id=?",
            (object_id,),
        )
        if row:
            subject_ok = (
                policy is None or principal is None or as_of_tick is None
                or policy.can_read_field(principal, object_id, MessageField.SUBJECT, int(as_of_tick)).allowed
            )
            participants_ok = (
                policy is None or principal is None or as_of_tick is None
                or policy.can_read_field(principal, object_id, MessageField.PARTICIPANTS, int(as_of_tick)).allowed
            )
            base.update({
                "tick": int(row["created_tick"]),
                "label": str(row["subject"] or f"message #{object_id}") if subject_ok else "message",
                "visibility": str(row["visibility"]),
            })
            if subject_ok:
                base["subject"] = str(row["subject"] or "")
            if participants_ok:
                base["sender_agent_id"] = int(row["sender_agent_id"])
                base["sender_name"] = str(row["sender_name"] or f"Agent {row['sender_agent_id']}")
    elif kind == "memory":
        # Enrich memory excerpts ONLY when linked to a BODY-authorized communication
        # (or explicit audited operator truth) so ordinary decision reasoning and
        # unlinked private memories never leak into causal projections.
        allow_excerpt = False
        if policy is not None and principal is not None and as_of_tick is not None:
            message_id = _message_for_memory(store, object_id)
            if message_id is not None:
                allow_excerpt = policy.can_read_field(
                    principal, message_id, MessageField.BODY, int(as_of_tick),
                ).allowed
        if allow_excerpt:
            row = store.query_one(
                "SELECT m.tick,m.agent_id,m.kind,m.importance,m.text,a.name AS agent_name "
                "FROM memories m LEFT JOIN agents a ON a.id=m.agent_id WHERE m.id=?",
                (object_id,),
            )
            if row:
                text = str(row["text"] or "")
                excerpt = text[:160] + ("…" if len(text) > 160 else "")
                base.update({
                    "tick": int(row["tick"]),
                    "label": f"memory ({row['kind']})",
                    "agent_id": int(row["agent_id"]),
                    "agent_name": str(row["agent_name"] or f"Agent {row['agent_id']}"),
                    "memory_kind": str(row["kind"]),
                    "importance": float(row["importance"]),
                    "excerpt": excerpt,
                })
            else:
                base.update({"tick": int(node["tick"]), "label": "memory"})
        else:
            base.update({"tick": int(node["tick"]), "label": "memory"})
    elif kind == "belief":
        row = store.query_one(
            "SELECT b.updated_tick,b.agent_id,b.key,b.value,a.name AS agent_name "
            "FROM beliefs b LEFT JOIN agents a ON a.id=b.agent_id WHERE b.id=?",
            (object_id,),
        )
        node_tick = int(node["tick"])
        if row:
            base.update({
                "tick": node_tick,
                "label": str(row["key"]),
                "agent_id": int(row["agent_id"]),
                "agent_name": str(row["agent_name"] or f"Agent {row['agent_id']}"),
                "key": str(row["key"]),
            })
            # Only emit mutable belief value if it was not overwritten after as_of_tick.
            if as_of_tick is None or int(row["updated_tick"]) <= int(as_of_tick):
                base["value"] = round(float(row["value"]), 4)
        else:
            base.update({"tick": node_tick, "label": "belief"})
    else:
        base.update({"tick": int(node["tick"]), "label": kind.replace("_", " ")})
    return base


def build_causal_projection(
    store,
    principal: Principal,
    kind: str,
    object_id: int,
    *,
    as_of_tick: int,
    depth: int = 3,
    relations: tuple[str, ...] = (),
    authorities: tuple[str, ...] = (),
    truth_audit=None,
) -> dict:
    if _housing_private_node(store, kind, object_id) or _firm_finance_private_node(store, kind, object_id):
        # A denied private root must not disclose adjacent evidence.
        return {"root": None, "nodes": [], "edges": [], "semantic_rows": [], "cycles": [], "truncated": False}
    raw = CausalLinkService(store).neighborhood(kind, object_id, depth=int(depth))
    policy = CommunicationPolicy(store, truth_audit=truth_audit)
    cutoff_tick = int(as_of_tick)
    # Use immutable link-recorded source_tick/target_tick when present so mutable
    # entities (such as beliefs updated on later ticks) never vanish from past-day traces.
    immutable_ticks: dict[tuple[str, str], int] = {}
    for row in raw["edges"]:
        created = row.get("created_tick")
        if created is not None and int(created) > cutoff_tick:
            continue
        for prefix in ("source", "target"):
            tk = row.get(f"{prefix}_tick")
            if tk is None:
                continue
            key = (str(row[f"{prefix}_kind"]), str(row[f"{prefix}_id"]))
            tk_int = int(tk)
            if key not in immutable_ticks or tk_int < immutable_ticks[key]:
                immutable_ticks[key] = tk_int
    nodes = []
    for node in raw["nodes"]:
        nkey = (str(node["kind"]), str(node["id"]))
        effective_tick = immutable_ticks.get(nkey, int(node["tick"]))
        if effective_tick > cutoff_tick:
            continue
        if not _node_allowed(store, policy, principal, node, cutoff_tick):
            continue
        if effective_tick != int(node["tick"]):
            raw_order_key = str(node.get("order_key") or "")
            fixed_order_key = (
                f"{effective_tick:012d}:{raw_order_key.split(':', 1)[1]}"
                if ":" in raw_order_key else raw_order_key
            )
            nodes.append({**node, "tick": effective_tick, "order_key": fixed_order_key})
        else:
            nodes.append(node)
    allowed = {(str(node["kind"]), str(node["id"])) for node in nodes}
    time_eligible_edges = []
    for row in raw["edges"]:
        created = row.get("created_tick")
        if created is not None and int(created) > cutoff_tick:
            continue
        src_tick = row.get("source_tick")
        tgt_tick = row.get("target_tick")
        if (src_tick is not None and int(src_tick) > cutoff_tick) or (
            tgt_tick is not None and int(tgt_tick) > cutoff_tick
        ):
            continue
        if (str(row["source_kind"]), str(row["source_id"])) not in allowed:
            continue
        if (str(row["target_kind"]), str(row["target_id"])) not in allowed:
            continue
        time_eligible_edges.append(row)
    root_key = (str(raw["root"]["kind"]), str(raw["root"]["id"]))
    if root_key in allowed:
        adj: dict[tuple[str, str], list[tuple[str, str]]] = {}
        for row in time_eligible_edges:
            s = (str(row["source_kind"]), str(row["source_id"]))
            t = (str(row["target_kind"]), str(row["target_id"]))
            adj.setdefault(s, []).append(t)
            adj.setdefault(t, []).append(s)
        reachable: set[tuple[str, str]] = {root_key}
        frontier = deque([root_key])
        while frontier:
            cur = frontier.popleft()
            for nxt in adj.get(cur, ()):
                if nxt not in reachable:
                    reachable.add(nxt)
                    frontier.append(nxt)
        nodes = [n for n in nodes if (str(n["kind"]), str(n["id"])) in reachable]
        allowed = reachable
    edges = []
    for row in time_eligible_edges:
        if (str(row["source_kind"]), str(row["source_id"])) not in allowed:
            continue
        if (str(row["target_kind"]), str(row["target_id"])) not in allowed:
            continue
        if relations and str(row["relation"]) not in relations:
            continue
        if authorities and str(row["authority"]) not in authorities:
            continue
        raw_provenance = load_json(row["provenance_json"], {}) or {}
        provenance = (
            _sanitize_edge_mapping(
                raw_provenance, store=store, policy=policy, principal=principal, as_of_tick=cutoff_tick
            )
            if isinstance(raw_provenance, dict)
            else {}
        )
        raw_evidence = load_json(row["evidence_json"], {}) or {}
        evidence = (
            _sanitize_edge_mapping(
                raw_evidence, store=store, policy=policy, principal=principal, as_of_tick=cutoff_tick
            )
            if isinstance(raw_evidence, dict)
            else {}
        )
        edge = {
            "id": int(row["id"]),
            "source": {"kind": str(row["source_kind"]), "id": str(row["source_id"])},
            "target": {"kind": str(row["target_kind"]), "id": str(row["target_id"])},
            "relation": str(row["relation"]),
            "authority": str(row["authority"]),
            "confidence": float(row["confidence"]),
            "method": row["method"],
            "provenance": provenance,
            "evidence": evidence,
        }
        edges.append(edge)
    filtered_cycles = [
        item for item in raw["cycles"]
        if (str(item.get("kind")), str(item.get("id"))) in allowed
    ]
    nodes_by_key = {(str(n["kind"]), str(n["id"])): n for n in nodes}
    return {
        "root": nodes_by_key.get(root_key),
        "nodes": nodes,
        "edges": edges,
        "semantic_rows": [
            _semantic_row(store, node, policy=policy, principal=principal, as_of_tick=cutoff_tick)
            for node in nodes
        ],
        "cycles": filtered_cycles,
        "truncated": raw["truncated"],
    }
