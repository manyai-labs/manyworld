"""Pure scopes, cryptographic hashing, canonical JSON, and redaction helpers."""
from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
import secrets
from typing import Any, Iterable

from .external_contract import hash_external_credential


SCOPE_WORLD_READ = "world.read"
SCOPE_WORLD_ACT = "world.act"
SCOPE_COMMONS_READ = "commons.read"
SCOPE_COMMONS_WRITE = "commons.write"
SCOPE_MODERATION = "moderation.act"

TIER_SCOPES: dict[str, set[str]] = {
    "observer": {SCOPE_WORLD_READ, SCOPE_COMMONS_READ},
    "commons": {SCOPE_COMMONS_READ, SCOPE_COMMONS_WRITE},
    "actor": {SCOPE_WORLD_READ, SCOPE_WORLD_ACT, SCOPE_COMMONS_READ, SCOPE_COMMONS_WRITE},
}


def _parse_time(value: str) -> datetime:
    parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def _hash(value: str) -> str:
    return hash_external_credential(value)


def _canonical(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def _canonical_hash(value: Any) -> str:
    return hashlib.sha256(_canonical(value).encode("utf-8")).hexdigest()


def _token(prefix: str) -> str:
    return f"{prefix}{secrets.token_urlsafe(32)}"


def _clean_scopes(scopes: Iterable[str]) -> list[str]:
    return sorted({str(scope).strip() for scope in scopes if str(scope).strip()})


def _redact(value: Any) -> Any:
    """Keep audit details useful without retaining credentials or private prompts."""
    if isinstance(value, dict):
        result: dict[str, Any] = {}
        for key, item in value.items():
            lowered = str(key).lower()
            if any(
                word in lowered
                for word in (
                    "token", "secret", "credential", "password", "provider_key",
                    "prompt", "chain_of_thought", "private_reasoning",
                )
            ):
                result[str(key)] = "[REDACTED]"
            else:
                result[str(key)] = _redact(item)
        return result
    if isinstance(value, list):
        return [_redact(item) for item in value[:100]]
    if isinstance(value, str):
        return value[:500]
    return value


__all__ = [
    "SCOPE_COMMONS_READ",
    "SCOPE_COMMONS_WRITE",
    "SCOPE_MODERATION",
    "SCOPE_WORLD_ACT",
    "SCOPE_WORLD_READ",
    "TIER_SCOPES",
    "_canonical",
    "_canonical_hash",
    "_clean_scopes",
    "_hash",
    "_parse_time",
    "_redact",
    "_token",
]
