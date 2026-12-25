"""Per-model, per-role, and bucketed LLM cache-hit telemetry rollups."""
from __future__ import annotations

import json
import os
import sqlite3
from pathlib import Path
from typing import Any

from .budget import ADVISORY_SELECTION_PURPOSES


def compute_cache_hit_rate(cached_input: int, total_input: int) -> float:
    """Clamped prompt-prefix cache hit rate in [0.0, 1.0] (Spec 02 §5.2)."""
    if total_input <= 0:
        return 0.0
    return max(0.0, min(1.0, float(cached_input) / float(total_input)))


def build_llm_stats(conn: sqlite3.Connection) -> dict[str, Any]:
    """Aggregate per-model, per-role, and bucketed cache-hit stats (schema <=36 safe)."""
    cols = {str(r[1]) for r in conn.execute("PRAGMA table_info(llm_calls)").fetchall()}
    has_cached_col = "cached_in_tokens" in cols
    if has_cached_col:
        rows = conn.execute(
            "SELECT role, model, purpose, in_tokens, out_tokens, cached_in_tokens, cost_usd "
            "FROM llm_calls"
        ).fetchall()
    else:
        raw_rows = conn.execute(
            "SELECT role, model, purpose, in_tokens, out_tokens, response_json, cost_usd "
            "FROM llm_calls"
        ).fetchall()
        rows = []
        for role, model, purpose, in_tok, out_tok, resp_raw, cost_usd in raw_rows:
            cached_tok = 0
            if resp_raw:
                try:
                    doc = json.loads(resp_raw)
                    if isinstance(doc, dict) and not isinstance(doc.get("cached_in_tokens"), bool):
                        cached_tok = max(0, int(doc.get("cached_in_tokens") or 0))
                except (TypeError, ValueError, json.JSONDecodeError):
                    cached_tok = 0
            rows.append((role, model, purpose, in_tok, out_tok, cached_tok, cost_usd))

    def _empty_bucket() -> dict[str, Any]:
        return {
            "calls": 0,
            "in_tokens": 0,
            "out_tokens": 0,
            "cached_in_tokens": 0,
            "cost_usd": 0.0,
            "cache_hit_rate": 0.0,
        }

    def _acc(bucket: dict[str, Any], in_tok: int, out_tok: int, cached_tok: int, cost: float) -> None:
        bucket["calls"] += 1
        bucket["in_tokens"] += in_tok
        bucket["out_tokens"] += out_tok
        bucket["cached_in_tokens"] += cached_tok
        bucket["cost_usd"] += cost

    models: dict[str, dict[str, Any]] = {}
    roles: dict[str, dict[str, Any]] = {}
    buckets = {
        "agent_side": _empty_bucket(),
        "helper_side": _empty_bucket(),
        "oracle_side": _empty_bucket(),
        "report_side": _empty_bucket(),
    }
    totals = _empty_bucket()
    for role, model, purpose, in_tok, out_tok, cached_tok, cost_usd in rows:
        r_key = str(role or "")
        m_key = str(model or "")
        p_key = str(purpose or "")
        i_t = max(0, int(in_tok or 0))
        o_t = max(0, int(out_tok or 0))
        c_t = max(0, int(cached_tok or 0))
        cost = float(cost_usd or 0.0)
        _acc(models.setdefault(m_key, _empty_bucket()), i_t, o_t, c_t, cost)
        _acc(roles.setdefault(r_key, _empty_bucket()), i_t, o_t, c_t, cost)
        if p_key in ADVISORY_SELECTION_PURPOSES:
            bname = "helper_side"
        elif p_key in {"oracle", "oracle_plan"}:
            bname = "oracle_side"
        elif p_key == "report_narrative":
            bname = "report_side"
        else:
            bname = "agent_side"
        _acc(buckets[bname], i_t, o_t, c_t, cost)
        _acc(totals, i_t, o_t, c_t, cost)

    for group in (models.values(), roles.values(), buckets.values(), (totals,)):
        for bucket in group:
            bucket["cost_usd"] = round(bucket["cost_usd"], 8)
            bucket["cache_hit_rate"] = compute_cache_hit_rate(
                bucket["cached_in_tokens"], bucket["in_tokens"]
            )
    return {
        "schema_version": 1,
        "models": dict(sorted(models.items())),
        "roles": dict(sorted(roles.items())),
        "buckets": buckets,
        "totals": totals,
    }


def write_llm_stats_json(
    conn: sqlite3.Connection,
    run_dir: str | Path,
    filename: str = "LLM_STATS.json",
) -> Path:
    """Atomically write per-model/role/bucket cache-hit rollup into run_dir."""
    if (
        not filename
        or Path(filename).name != filename
        or ".." in filename
        or "/" in filename
        or "\\" in filename
        or not filename.endswith(".json")
    ):
        raise ValueError(f"invalid llm.telemetry.stats_filename: {filename!r}")
    out_dir = Path(run_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    target = out_dir / filename
    tmp = out_dir / f".{filename}.{os.getpid()}.tmp"
    payload = json.dumps(build_llm_stats(conn), sort_keys=True, indent=2, allow_nan=False) + "\n"
    tmp.write_text(payload, encoding="utf-8")
    os.replace(tmp, target)
    return target

__all__ = ["build_llm_stats", "compute_cache_hit_rate", "write_llm_stats_json"]
