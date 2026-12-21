"""Verification suite for Spec 06 (v041): directed asymmetric trust & non-monetary contagion."""
from __future__ import annotations

from pathlib import Path

import pytest

from engine.ledger import Ledger
from engine.migrations import registry as migration_registry
from engine.semantics import UnsupportedEngineSemantics
from engine.store import Store
from world.directed_trust import DirectedTrustService, validate_directed_trust_config


def test_directed_trust_config_validation():
    with pytest.raises(UnsupportedEngineSemantics):
        validate_directed_trust_config({"enabled": True}, engine_semantics_version=29)
    with pytest.raises(ValueError, match="hostile < wary < neutral < ally"):
        validate_directed_trust_config({"enabled": False, "wary_bps": 6000, "neutral_bps": 5000})
    with pytest.raises(ValueError, match="integer"):
        validate_directed_trust_config({"enabled": False, "neutral_bps": True})


def test_directed_trust_lazy_neutral_asymmetry_decay_and_reconcile(tmp_path: Path):
    store = Store(str(tmp_path / "trust.db"))
    try:
        ledger = Ledger(store)
        a1 = int(store.execute("INSERT INTO agents(kind,name,age,health,alive) VALUES('citizen','A1',30,'healthy',1)").lastrowid)
        a2 = int(store.execute("INSERT INTO agents(kind,name,age,health,alive) VALUES('citizen','A2',30,'healthy',1)").lastrowid)
        store.commit()
        cfg = {
            "engine_semantics_version": 30,
            "social": {"directed_trust": {"enabled": True, "decay_bps_per_tick": 600, "contagion_rate_bps": 4000}},
        }
        svc = DirectedTrustService(store, cfg)
        # Lazy neutral default allocates ZERO rows.
        assert svc.get_trust_bps(a1, a2) == 5000
        assert svc.get_rel_type(a1, a2) == "neutral"
        assert store.scalar("SELECT COUNT(*) FROM social_trust_edges") == 0

        # Self-edge rejected.
        with pytest.raises(ValueError, match="self trust edge"):
            svc.update_trust(a1, a1, 500, tick=1)

        # Asymmetric updates + clamping [0, 10000].
        r1 = svc.update_trust(a1, a2, 3000, tick=1)
        assert r1["trust_bps"] == 8000 and r1["rel_type"] == "ally"
        assert svc.get_trust_bps(a2, a1) == 5000  # asymmetric!
        r2 = svc.update_trust(a2, a1, -9000, tick=1)
        assert r2["trust_bps"] == 0 and r2["rel_type"] == "enemy"

        # Decay ALWAYS reclassifies rel_type (fixes Doxa RelationGraph.py:96-106!).
        svc.decay_all(tick=2)
        assert svc.get_trust_bps(a1, a2) == 7400 and svc.get_rel_type(a1, a2) == "neutral"
        assert svc.get_trust_bps(a2, a1) == 600 and svc.get_rel_type(a2, a1) == "enemy"
        svc.decay_all(tick=3, rate_bps=2500)
        assert svc.get_trust_bps(a2, a1) == 3100 and svc.get_rel_type(a2, a1) == "rival"

        # Integer-floor belief contagion weight (never mutates Ledger).
        # Note: tick 3 decay_all(rate_bps=2500) moved a1->a2 from 7400 back to neutral 5000.
        assert svc.get_trust_bps(a1, a2) == 5000
        assert svc.belief_contagion_weight_bps(a1, a2) == (4000 * 5000) // 10_000
        assert ledger.reconcile()[0] is True
    finally:
        store.close()


def test_directed_trust_schema_v35_compat(tmp_path: Path, monkeypatch):
    db_path = tmp_path / "old35.db"
    original = migration_registry._MIGRATIONS
    with monkeypatch.context() as old:
        old.setattr(migration_registry, "_MIGRATIONS", tuple(m for m in original if m.version <= 35))
        s_init = Store(str(db_path))
        s_init.close()
    store = Store(str(db_path), read_only=True)
    try:
        svc = DirectedTrustService(store, {"engine_semantics_version": 30})
        assert svc.has_table() is False
        assert svc.get_trust_bps(1, 2) == 5000
        assert svc.outgoing(1) == []
    finally:
        store.close()
