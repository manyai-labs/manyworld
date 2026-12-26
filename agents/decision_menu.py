"""Leaf menu types and integer validation for candidate compilation.

Extracted from ``agents.decision_candidates`` so ``domain_candidates`` and
``domain_options`` depend downward without forming an import cycle.
"""
from __future__ import annotations

from dataclasses import dataclass
import json
from typing import Any

from llm.decision_config import (
    POLICY_VERSION,
    POLICY_VERSION_V2,
    POLICY_VERSION_V3,
    POLICY_VERSION_V4,
)
from llm.decisions import decision_hash


COMPILER_VERSION = "shopping-job-bundles-v1"
COMPILER_VERSIONS = {
    POLICY_VERSION: COMPILER_VERSION,
    POLICY_VERSION_V2: "shopping-job-bundles-v2",
    POLICY_VERSION_V3: "shopping-job-bundles-v3",
    POLICY_VERSION_V4: "domain-bundles-v1",
}


@dataclass(frozen=True)
class DecisionMenu:
    observation_hash: str
    candidates_json: str
    evaluation_json: str
    baseline_choice: str
    unsupported_reason: str | None = None
    compiler_version: str = COMPILER_VERSION
    metadata_json: str = "{}"

    @property
    def metadata(self) -> dict[str, Any]:
        return json.loads(self.metadata_json)

    @property
    def candidates(self) -> list[dict[str, Any]]:
        return json.loads(self.candidates_json)

    @property
    def evaluation(self) -> dict[str, Any]:
        return json.loads(self.evaluation_json)

    @property
    def menu_hash(self) -> str:
        candidates = self.candidates
        if self.compiler_version == "domain-bundles-v1":
            from .decision_references import BINDINGS_KEY, normalize_references
            candidates = normalize_references(candidates, self.metadata.get(BINDINGS_KEY, []))
        return decision_hash({
            "compiler": self.compiler_version,
            "observation": self.observation_hash,
            "candidates": candidates,
        })

    def actions_for(self, candidate_id: str) -> list[dict[str, Any]]:
        candidate = next((c for c in self.candidates if c["id"] == candidate_id), None)
        if candidate is None or candidate_id == "escalate":
            raise ValueError("selection is not an executable candidate")
        return candidate["actions"] or [{"type": "do_nothing"}]


def _integer(value: Any, label: str, *, minimum: int = 0) -> int:
    if type(value) is not int or not minimum <= value <= 10**15:
        raise ValueError(f"candidate {label} must be an exact bounded integer")
    return value


__all__ = [
    "COMPILER_VERSION",
    "COMPILER_VERSIONS",
    "DecisionMenu",
    "_integer",
]
