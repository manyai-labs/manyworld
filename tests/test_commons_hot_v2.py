"""Verification suite for Spec 06: Commons hot ranking v2 & historical v1 replay parity."""
from __future__ import annotations

import math
from pathlib import Path
import time

import pytest

from engine.migrations import v041_social_trust_and_hot_v2 as v041
from engine.semantics import UnsupportedEngineSemantics
from engine.store import Store
from world.commons import (
    DEFAULT_HOT_V2_WEIGHTS,
    CommonsService,
    compute_hot_v2_score_milli,
    validate_hot_ranking_config,
)


def test_hot_v2_scoring_damping_and_wall_clock_independence(monkeypatch):
    # Extreme ticks remain finite and never hit log(<=0).
    s0, c0 = compute_hot_v2_score_milli({}, 0, DEFAULT_HOT_V2_WEIGHTS)
    assert s0 == 0 and c0["hot_v2_score_milli"] == 0
    s_hi, _ = compute_hot_v2_score_milli({"like": 1000}, 100_000, DEFAULT_HOT_V2_WEIGHTS)
    assert math.isfinite(s_hi)

    # Disagree lowers score; repost/quote boost score.
    s_pos, _ = compute_hot_v2_score_milli({"like": 2}, 10, DEFAULT_HOT_V2_WEIGHTS)
    s_dis, _ = compute_hot_v2_score_milli({"like": 2, "disagree": 2}, 10, DEFAULT_HOT_V2_WEIGHTS)
    s_rep, _ = compute_hot_v2_score_milli({"like": 2, "repost": 3, "quote": 2}, 10, DEFAULT_HOT_V2_WEIGHTS)
    assert s_dis < s_pos < s_rep

    # Log damping: 100 likes vs 10 likes differs by 1.0 (=1000 milli), not 90x!
    s_10, _ = compute_hot_v2_score_milli({"like": 10}, 10, DEFAULT_HOT_V2_WEIGHTS)
    s_100, _ = compute_hot_v2_score_milli({"like": 100}, 10, DEFAULT_HOT_V2_WEIGHTS)
    assert s_100 - s_10 == 1000

    # Wall-clock independence.
    monkeypatch.setattr(time, "time", lambda: 1.0)
    a, _ = compute_hot_v2_score_milli({"like": 5}, 12, DEFAULT_HOT_V2_WEIGHTS)
    monkeypatch.setattr(time, "time", lambda: 9_999_999_999.0)
    b, _ = compute_hot_v2_score_milli({"like": 5}, 12, DEFAULT_HOT_V2_WEIGHTS)
    assert a == b


def test_hot_ranking_config_validation():
    with pytest.raises(UnsupportedEngineSemantics):
        validate_hot_ranking_config({"version": 2}, engine_semantics_version=29)
    with pytest.raises(ValueError, match="decay_ticks"):
        validate_hot_ranking_config({"version": 2, "weights": {"decay_ticks": 0}}, engine_semantics_version=30)
    with pytest.raises(ValueError, match="integer 1 or 2"):
        validate_hot_ranking_config({"version": True}, engine_semantics_version=30)
    with pytest.raises(ValueError, match="integer"):
        validate_hot_ranking_config({"version": 2, "weights": {"like": True}}, engine_semantics_version=30)


class _DummyEcon:
    def __init__(self, store: Store, config: dict):
        self.store = store
        self.config = config
        self.engine_semantics_version = int(config.get("engine_semantics_version", 30))


def test_historical_public_overview_keeps_hot_v1_under_sem29(tmp_path: Path):
    store = Store(str(tmp_path / "hot.db"))
    try:
        v041.verify(store.conn)
        aid = int(store.execute(
            "INSERT INTO agents(kind,name,age,health,alive) VALUES('citizen','Alice',30,'healthy',1)"
        ).lastrowid)
        ev_id = store.log_event(1, "commons_post_created", {"author_agent_id": aid}, phase="COMMONS")
        store.execute(
            "INSERT INTO commons_entries(author_agent_id,entry_type,body_text,created_tick,created_event_id,status) "
            "VALUES(?,'post','hello',1,?,'published')",
            (aid, ev_id),
        )
        store.execute(
            "INSERT INTO run_meta(id,run_id,seed,schema_version,config_json,tick,next_phase,created_at,updated_at) "
            "VALUES(1,'hot-test',1,41,'{}',5,'MORNING','2026-01-01T00:00:00Z','2026-01-01T00:00:00Z')"
        )
        store.commit()

        # Critical trap guard: historical projection (as_of_tick=2 < 5) under Semantics 29
        # MUST pick ('hot', 1), NEVER the seeded inactive ('hot', 2) row!
        econ29 = _DummyEcon(store, {"engine_semantics_version": 29, "social": {"hot_ranking": {"version": 1}}})
        cs29 = CommonsService(econ29)
        hist = cs29.public_overview(kind="hot", as_of_tick=2)
        assert hist["feed"]["policy"]["version"] == 1

        # Under Semantics 30 with version=2, picks ('hot', 2).
        econ30 = _DummyEcon(store, {"engine_semantics_version": 30, "social": {"hot_ranking": {"version": 2}}})
        cs30 = CommonsService(econ30)
        hist30 = cs30.public_overview(kind="hot", as_of_tick=2)
        assert hist30["feed"]["policy"]["version"] == 2
        assert "hot_v2_score_milli" in hist30["feed"]["entries"][0]["score_components"]
    finally:
        store.close()
