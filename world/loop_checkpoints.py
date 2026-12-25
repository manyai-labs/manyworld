"""Checkpoint preparation, incremental recording, retention pruning, and PRNG state."""
from __future__ import annotations

import asyncio
import json
import logging
import random
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional


from .phases import (
    LEGACY_PHASE_SPECS,
    STANDARD_PHASE_SPECS,
    SEMANTICS_8_PHASE_SPECS,
)
from observability import get_logger, log_event as operational_log, scrub_error_text
from engine.storage_policy import database_bytes
from engine.checkpoint_retention import (
    pin_path, prune_checkpoints, verify_for_retention, write_recovery_checkpoint,
)

LEGACY_PHASES = tuple(spec.name for spec in LEGACY_PHASE_SPECS)
PHASES = tuple(spec.name for spec in STANDARD_PHASE_SPECS)
SEMANTICS_8_PHASES = tuple(spec.name for spec in SEMANTICS_8_PHASE_SPECS)
logger = get_logger("world")





def _prng_state_from_raw(s):
    return [s[0], list(s[1]), s[2]]


def _prng_state(r: random.Random):
    return _prng_state_from_raw(r.getstate())


def _from_state(s):
    return (s[0], tuple(s[1]), s[2])


def new_run_id() -> str:
    return uuid.uuid4().hex[:10]


class _WorldCheckpointsMixin:
    def _checkpoint_prepare(self, tick: int) -> tuple[Path, str]:
        """Everything that must happen on the owning thread, before the copy."""
        self._save_prng_state()
        # SQLite backup only sees committed pages from its separate source
        # connection. Commit status/events/PRNG before taking the snapshot.
        self.store.commit()
        ckpt_dir = Path(
            self.config.get("checkpoint_dir", "data/checkpoints")).resolve()
        ckpt_dir.mkdir(parents=True, exist_ok=True)
        if self.storage_policy is not None:
            self.storage_policy.check_free(
                ckpt_dir, additional_bytes=2 * database_bytes(self.store.path))
        run_id = self.store.get_meta()["run_id"]
        from engine.checkpoint_formats import checkpoint_path
        return checkpoint_path(ckpt_dir, run_id, tick, self.config), run_id

    def _incremental_request(self, dest: Path, run_id: str) -> dict:
        """Read the catalog on its owner before dispatching archive I/O."""
        from engine.checkpoint_formats import checkpoint_path
        candidates = []
        for row in self.store.query("SELECT tick,path FROM checkpoints ORDER BY tick DESC,id DESC"):
            candidate = checkpoint_path(dest.parent, run_id, int(row["tick"]), self.config)
            if str(candidate) == row["path"] and candidate not in candidates:
                candidates.append(candidate)
        base = candidates[0] if candidates else None
        keep = (self.storage_policy.checkpoint_keep_last if self.storage_policy
                else self.config.get("checkpoint_keep_last"))
        discard = ()
        ordered = []
        max_archive_bytes = self.storage_policy.checkpoint_max_bytes if self.storage_policy else 0
        if type(keep) is int and keep > 0:
            ordered = sorted(set(candidates + [dest]),
                             key=lambda p: int(p.name.rsplit("_t", 1)[1].split(".", 1)[0]),
                             reverse=True)
            unpinned = [p for p in ordered if not pin_path(p).exists()]
            discard = tuple(p for p in unpinned[keep:] if p != dest)
        return {"base": base, "discard": discard,
                "recover_base": True,
                "collect": type(keep) is int and keep > 0,
                "budget_candidates": tuple(ordered) if max_archive_bytes else (),
                "max_archive_bytes": max_archive_bytes,
                "min_free_bytes": self.storage_policy.min_free_bytes if self.storage_policy else 0}

    def _incremental_catalog_cleanup(self, receipt: dict) -> None:
        if receipt.get("base_rejected"):
            operational_log(logger, logging.WARNING, "world.checkpoint.base_rejected",
                            run_id=self.store.get_meta()["run_id"], tick=self.store.tick,
                            recovery="fresh_base", reason=receipt.get("base_rejection_reason"))
        for path in (receipt.get("retention") or {}).get("removed", []):
            self.store.execute("DELETE FROM checkpoints WHERE path=?", (path,))
        if receipt.get("retention_error"):
            self.store.log_event(self.store.tick, "checkpoint_prune_failed",
                                 {"error_type": receipt["retention_error"]}, importance=2.0)
        if receipt.get("budget_exceeded"):
            operational_log(logger, logging.WARNING, "world.storage.checkpoint_budget",
                            run_id=self.store.get_meta()["run_id"], tick=self.store.tick,
                            retained_bytes=receipt["retained_bytes"])
        self.store.commit()

    def _checkpoint_failed(self, tick: int, reason: str, exc: Exception) -> None:
        self.store.log_event(
            tick, "checkpoint_failed", {"error": scrub_error_text(exc)}, importance=2.0)
        operational_log(logger, logging.ERROR, "world.checkpoint.failed",
                        run_id=self.gateway.run_id, tick=tick, reason=reason,
                        error_type=type(exc).__name__, error=str(exc))
        return None

    async def checkpoint_async(self, tick: int, reason: str = "interval") -> Optional[str]:
        """The same checkpoint, with the page copy off the serving event loop.

        Used from the async paths — the interval checkpoint inside a tick and
        the one on pause/stop — because the world shares its loop with the HTTP
        server, and a blocking copy there takes every reader down with it.
        """
        try:
            dest, run_id = self._checkpoint_prepare(tick)
            if self.checkpoint_format == "incremental-v2":
                from engine.incremental_checkpoint import save_incremental
                request = self._incremental_request(dest, run_id)
                request["catalog_tick"] = tick
                receipt = await asyncio.to_thread(save_incremental, self.store.path, dest, **request)
                self._incremental_catalog_cleanup(receipt)
                return self._checkpoint_record(tick, dest, run_id, reason)
            writer = write_recovery_checkpoint if self.storage_policy else self._checkpoint_write
            await asyncio.to_thread(writer, self.store.path, dest)
            if self.storage_policy is not None:
                paths = [dest]
                for row in self.store.query("SELECT tick,path FROM checkpoints"):
                    candidate = dest.parent / f"{run_id}_t{int(row['tick'])}.db"
                    if row["path"] == str(candidate):
                        paths.append(candidate)
                verified = await asyncio.to_thread(verify_for_retention, list(dict.fromkeys(paths)))
                return self._checkpoint_record(tick, dest, run_id, reason, verified=verified)
            return self._checkpoint_record(tick, dest, run_id, reason)
        except Exception as exc:
            return self._checkpoint_failed(tick, reason, exc)

    def checkpoint(self, tick: int, reason: str = "interval") -> Optional[str]:
        """Blocking checkpoint, for the CLI and halt paths that have no loop."""
        try:
            dest, run_id = self._checkpoint_prepare(tick)
            if self.checkpoint_format == "incremental-v2":
                from engine.incremental_checkpoint import save_incremental
                receipt = save_incremental(self.store.path, dest,
                                           catalog_tick=tick, **self._incremental_request(dest, run_id))
                self._incremental_catalog_cleanup(receipt)
                return self._checkpoint_record(tick, dest, run_id, reason)
            writer = write_recovery_checkpoint if self.storage_policy else self._checkpoint_write
            writer(self.store.path, dest)
            return self._checkpoint_record(tick, dest, run_id, reason)
        except Exception as exc:
            return self._checkpoint_failed(tick, reason, exc)

    def _checkpoint_record(self, tick: int, dest: Path, run_id: str,
                           reason: str, *, verified: dict | None = None) -> Optional[str]:
        try:
            created_at = datetime.now(timezone.utc).isoformat()
            existing = self.store.query_one(
                "SELECT id FROM checkpoints WHERE tick=? AND path=? ORDER BY id LIMIT 1",
                (tick, str(dest)),
            )
            if existing is None:
                self.store.insert(
                    "checkpoints", tick=tick, path=str(dest), created_at=created_at)
            else:
                # Interval completion, Run teardown, and an explicit Stop can all
                # checkpoint the same committed tick. The snapshot should be
                # refreshed, but its catalog entry is one logical artifact.
                self.store.execute(
                    "UPDATE checkpoints SET created_at=? WHERE id=?",
                    (created_at, int(existing["id"])),
                )
            self.store.commit()
            keep_last = (self.storage_policy.checkpoint_keep_last
                         if self.storage_policy is not None
                         else self.config.get("checkpoint_keep_last"))
            if (self.checkpoint_format != "incremental-v2"
                    and type(keep_last) is int and keep_last > 0):
                try:
                    if self.storage_policy is not None:
                        receipt = prune_checkpoints(self.store, dest.parent, self.storage_policy,
                                                    verified=verified)
                        if receipt["budget_exceeded"]:
                            operational_log(
                                logger, logging.WARNING, "world.storage.checkpoint_budget",
                                run_id=run_id, tick=tick,
                                retained_bytes=receipt["retained_bytes"])
                    else:
                        self._prune_checkpoints(run_id, keep_last)
                except Exception as exc:
                    # Retention is maintenance after the snapshot, manifest,
                    # and catalog row have already committed. Preserve that
                    # successful checkpoint while making pruning observable.
                    self.store.log_event(
                        tick,
                        "checkpoint_prune_failed",
                        {"error": type(exc).__name__,
                         "error_type": type(exc).__name__},
                        importance=2.0,
                    )
                    self.store.commit()
                    operational_log(
                        logger, logging.WARNING, "world.checkpoint.prune_failed",
                        run_id=run_id, tick=tick, reason=reason,
                        error_type=type(exc).__name__,
                    )
            operational_log(logger, logging.INFO, "world.checkpoint.created",
                            run_id=run_id, tick=tick, reason=reason, path=str(dest))
            return str(dest)
        except Exception as exc:
            # Both entry points wrap this too; catching here as well keeps the
            # failure attributable to the catalog step rather than the copy.
            return self._checkpoint_failed(tick, reason, exc)

    def _prune_checkpoints(self, run_id: str, keep_last: int) -> None:
        """Retain only the newest safe, current-run checkpoint rows and artifacts."""
        if keep_last <= 0:
            return
        checkpoint_dir = Path(
            self.config.get("checkpoint_dir", "data/checkpoints")).resolve()
        candidates = []
        for row in self.store.query("SELECT id,tick,path FROM checkpoints"):
            try:
                tick = int(row["tick"])
                database = checkpoint_dir / f"{run_id}_t{tick}.db"
                if not isinstance(row["path"], str) or row["path"] != str(database):
                    continue
                if database.parent != checkpoint_dir:
                    continue
                manifest = Path(f"{database}.manifest.json")
                if pin_path(database).exists():
                    continue
                if database.is_symlink() or manifest.is_symlink():
                    continue
                resolved_database = database.resolve()
            except (OSError, OverflowError, RuntimeError, TypeError, ValueError):
                continue
            if (resolved_database != database
                    or not resolved_database.is_relative_to(checkpoint_dir)):
                continue
            candidates.append((row, database))
        candidates.sort(
            key=lambda item: (int(item[0]["tick"]), int(item[0]["id"])),
            reverse=True)
        retained_paths = set()
        stale_rows = []
        for row, database in candidates:
            manifest = Path(f"{database}.manifest.json")
            try:
                complete = database.is_file() and manifest.is_file()
            except OSError:
                complete = False
            if not complete:
                stale_rows.append((row, database))
            elif database not in retained_paths and len(retained_paths) < keep_last:
                retained_paths.add(database)
            else:
                stale_rows.append((row, database))
        for row, database in stale_rows:
            if database not in retained_paths:
                deletion_failed = False
                manifest = Path(f"{database}.manifest.json")
                try:
                    if database.is_symlink() or manifest.is_symlink():
                        continue
                except OSError:
                    continue
                for artifact in (manifest, database):
                    try:
                        artifact.unlink()
                    except FileNotFoundError:
                        continue
                    except OSError as exc:
                        self.store.log_event(
                            self.store.tick,
                            "checkpoint_prune_failed",
                            {
                                "checkpoint_id": int(row["id"]),
                                "checkpoint_tick": int(row["tick"]),
                                "path": artifact.name,
                                "error": type(exc).__name__,
                                "error_type": type(exc).__name__,
                            },
                            importance=2.0,
                        )
                        self.store.commit()
                        deletion_failed = True
                        break
                if deletion_failed:
                    continue
            self.store.execute(
                "DELETE FROM checkpoints WHERE id=?", (int(row["id"]),))
            self.store.commit()

    def _prng_meta_columns(self) -> dict:
        eng_raw = self.engine_prng.getstate()
        per_raw = self.persona_prng.getstate() if self.engine_semantics_version >= 7 else None
        if (
            self._last_engine_prng_json is None
            or eng_raw != self._last_engine_prng_raw
            or per_raw != self._last_persona_prng_raw
        ):
            engine_state = _prng_state_from_raw(eng_raw)
            if self.engine_semantics_version >= 7:
                engine_state = {
                    "engine": engine_state,
                    "persona": _prng_state_from_raw(per_raw),
                }
            self._last_engine_prng_json = json.dumps(engine_state)
            self._last_engine_prng_raw = eng_raw
            self._last_persona_prng_raw = per_raw
        life_raw = self.lifecycle_prng.getstate()
        if (
            self._last_lifecycle_prng_json is None
            or life_raw != self._last_lifecycle_prng_raw
        ):
            self._last_lifecycle_prng_json = json.dumps(_prng_state_from_raw(life_raw))
            self._last_lifecycle_prng_raw = life_raw
        return {
            "prng_state": self._last_engine_prng_json,
            "lifecycle_prng_state": self._last_lifecycle_prng_json,
            "governor_json": json.dumps(self.gateway.governor.status()),
        }

    def _save_prng_state(self) -> None:
        self.store.set_meta(**self._prng_meta_columns())

    def _capture_prng_snapshot(self) -> tuple[Any, Any, Any]:
        return (
            self.engine_prng.getstate(),
            self.persona_prng.getstate(),
            self.lifecycle_prng.getstate(),
        )

    def _restore_prng_snapshot(self, snapshot: tuple[Any, Any, Any]) -> None:
        eng_state, per_state, life_state = snapshot
        self.engine_prng.setstate(eng_state)
        self.persona_prng.setstate(per_state)
        self.lifecycle_prng.setstate(life_state)
        self._last_engine_prng_json = None
        self._last_lifecycle_prng_json = None
        self._last_engine_prng_raw = None
        self._last_persona_prng_raw = None
        self._last_lifecycle_prng_raw = None

    def restore_prng_state(self) -> None:
        meta = self.store.get_meta()
        self._last_engine_prng_json = None
        self._last_lifecycle_prng_json = None
        self._last_engine_prng_raw = None
        self._last_persona_prng_raw = None
        self._last_lifecycle_prng_raw = None
        if meta["prng_state"]:
            engine_state = json.loads(meta["prng_state"])
            if isinstance(engine_state, dict):
                self.engine_prng.setstate(_from_state(engine_state["engine"]))
                self.persona_prng.setstate(_from_state(engine_state["persona"]))
            else:
                # Stored semantics 1-6 and pre-fix semantics-7 runs retain the
                # historical list-form resume contract.
                self.engine_prng.setstate(_from_state(engine_state))
        if meta["lifecycle_prng_state"]:
            self.lifecycle_prng.setstate(_from_state(json.loads(meta["lifecycle_prng_state"])))
