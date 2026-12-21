"""Verification suite for Spec 07: strict-batch replication locks & resume disqualification."""
from __future__ import annotations

import json
from pathlib import Path
import sqlite3

import pytest

from research.strict_batch import (
    acquire_batch_lock,
    create_strict_plan,
    verify_completed_runs,
    verify_strict_plan,
)


def test_strict_plan_tamper_and_symlink_and_lock(tmp_path: Path):
    batch = tmp_path / "batch"
    plan = create_strict_plan(
        batch,
        {"seeds": [1, 2], "arms": ["control", "treatment"], "ticks": 5, "llm_temperatures": {"default": 0.0}},
    )
    loaded = verify_strict_plan(batch)
    assert loaded.code_identity_sha256 == plan.code_identity_sha256
    assert loaded.seeds == (1, 2)

    # Concurrent second writer fails immediately (timeout=0).
    with acquire_batch_lock(batch, timeout_s=0.0):
        with pytest.raises(sqlite3.OperationalError):
            with acquire_batch_lock(batch, timeout_s=0.0):
                pass
    # After exit, lock is released and re-acquirable.
    with acquire_batch_lock(batch, timeout_s=0.0):
        pass

    # Completed run verification & resume disqualification.
    for seed in (1, 2):
        ad = batch / "runs" / str(seed) / "attempt-1"
        ad.mkdir(parents=True)
        (batch / "runs" / str(seed) / "completed.json").write_text(
            json.dumps({"attempt": "attempt-1", "code_identity_sha256": plan.code_identity_sha256}),
            encoding="utf-8",
        )
    assert len(verify_completed_runs(batch)) == 2

    # Inject run_manifest.resume.json -> disqualified!
    (batch / "runs" / "1" / "attempt-1" / "run_manifest.resume.json").write_text("{}", encoding="utf-8")
    with pytest.raises(ValueError, match="disqualified"):
        verify_completed_runs(batch)

    # Mismatched code_identity_sha256 -> rejected!
    (batch / "runs" / "1" / "attempt-1" / "run_manifest.resume.json").unlink()
    (batch / "runs" / "2" / "completed.json").write_text(
        json.dumps({"attempt": "attempt-1", "code_identity_sha256": "0" * 64}),
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="code_identity_sha256 mismatch"):
        verify_completed_runs(batch)

    # Tampered plan.json -> rejected!
    (batch / "plan.json").write_text('{"tampered": true}', encoding="utf-8")
    with pytest.raises(ValueError, match="sha256 mismatch"):
        verify_strict_plan(batch)

    # Duplicate seeds rejected.
    with pytest.raises(ValueError, match="distinct"):
        create_strict_plan(tmp_path / "dup", {"seeds": [1, 1], "ticks": 2})

    # Symlink lock rejected.
    sym_dir = tmp_path / "sym"
    sym_dir.mkdir()
    real_lock = tmp_path / "real.lock"
    real_lock.write_text("")
    (sym_dir / "execution.lock.sqlite3").symlink_to(real_lock)
    with pytest.raises(ValueError, match="symbolic link"):
        with acquire_batch_lock(sym_dir):
            pass
