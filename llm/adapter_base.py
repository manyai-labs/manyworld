"""Base provider adapter protocol, error hierarchy, and offline adapters.

Extracted from ``llm.adapters`` so decision-transport adapters
(``openrouter_decisions`` and ``typesafe_decisions``) depend downward without
creating an import cycle with ``build_adapters``.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from difflib import SequenceMatcher
from email.utils import parsedate_to_datetime
import json
import math
import re
import time
from typing import Any, Callable, Optional
from urllib.parse import urlsplit


def _is_loopback_url(url: str) -> bool:
    """Return True when ``url`` targets a local loopback endpoint."""
    try:
        host = (urlsplit(url).hostname or "").strip().lower()
    except ValueError:
        return False
    return host in {"127.0.0.1", "localhost", "::1"}


def catalog_model_suggestions(
    requested: str, model_ids: set[str], *, limit: int = 3,
) -> list[str]:
    """Return bounded, catalog-derived suggestions without silently aliasing."""
    requested_key = str(requested).casefold()
    requested_version = re.search(r"\bm\d+(?:\.\d+)?\b", requested_key)

    def score(model: str) -> float:
        model_key = model.casefold()
        similarity = SequenceMatcher(None, requested_key, model_key).ratio()
        candidate_version = re.search(r"\bm\d+(?:\.\d+)?\b", model_key)
        if (
            requested_version is not None
            and candidate_version is not None
            and requested_version.group() == candidate_version.group()
        ):
            similarity += 0.5
        return similarity

    ranked = sorted(
        ((score(model), model) for model in model_ids),
        key=lambda item: (-item[0], item[1]),
    )
    return [
        model for score, model in ranked
        if score >= 0.35
    ][:max(0, int(limit))]


@dataclass
class AdapterResult:
    text: str
    in_tokens: int = 0
    out_tokens: int = 0
    cached_in_tokens: int = 0
    raw: dict[str, Any] = field(default_factory=dict)
    # Separate provider-reported totals from legacy fallback estimates. Keeping
    # the existing fields unchanged preserves historical gateway accounting.
    reported_usage: tuple[int, int] | None = None
    # Typed providers may expose an actual inference cost separately from tokens.
    reported_cost_usd: float | None = None


class AdapterHTTPError(RuntimeError):
    """HTTP failure with machine-readable retry metadata for the gateway."""

    def __init__(
        self,
        status_code: int,
        endpoint: str,
        detail: str,
        *,
        retry_after_s: Optional[float] = None,
    ):
        self.status_code = int(status_code)
        self.endpoint = endpoint
        self.detail = detail[:500]
        self.retry_after_s = retry_after_s
        super().__init__(f"HTTP {self.status_code} from {endpoint}: {self.detail}")

    @property
    def rate_limited(self) -> bool:
        # MiniMax uses the non-standard 529 status for an explicitly overloaded
        # provider cluster. Operationally it is the same transient throughput
        # condition as 429: wait provider-wide until capacity returns instead of
        # pausing an unattended production run.
        return self.status_code in {429, 529}


class AdapterTimeoutError(TimeoutError):
    """Provider transport exceeded its configured response deadline."""

    def __init__(self, endpoint: str, timeout_s: float):
        self.endpoint = endpoint
        self.timeout_s = float(timeout_s)
        super().__init__(
            f"provider request to {endpoint} timed out after {self.timeout_s:.1f}s"
        )


def _retry_after_seconds(value: Optional[str]) -> Optional[float]:
    if not value:
        return None
    try:
        return max(0.0, float(value))
    except ValueError:
        try:
            target = parsedate_to_datetime(value)
            if target.tzinfo is None:
                target = target.replace(tzinfo=timezone.utc)
            return max(0.0, (target - datetime.now(timezone.utc)).total_seconds())
        except (TypeError, ValueError, OverflowError):
            return None


def _rate_limit_reset_seconds(value: Any) -> Optional[float]:
    if value is None or isinstance(value, bool):
        return None
    try:
        numeric = float(str(value).strip())
    except (TypeError, ValueError):
        return None
    if not math.isfinite(numeric) or numeric <= 0:
        return None
    reset_epoch = numeric / 1000.0 if numeric > 1e11 else numeric
    if reset_epoch > 1e9:
        return max(1.0, reset_epoch - time.time())
    return max(0.0, numeric)


def _extract_retry_after_from_mapping(headers: Any) -> Optional[float]:
    if not hasattr(headers, "items"):
        return None
    lowered = {str(k).strip().lower(): v for k, v in headers.items()}
    retry_after = lowered.get("retry-after")
    if retry_after is not None:
        parsed = _retry_after_seconds(str(retry_after))
        if parsed is not None:
            return parsed
    reset_val = lowered.get("x-ratelimit-reset")
    if reset_val is not None:
        parsed = _rate_limit_reset_seconds(reset_val)
        if parsed is not None:
            return parsed
    return None


def _extract_retry_after_seconds(headers: Any, body_text: str) -> Optional[float]:
    from_headers = _extract_retry_after_from_mapping(headers)
    if from_headers is not None:
        return from_headers
    text = (body_text or "").strip()
    if text.startswith("{"):
        try:
            payload = json.loads(text)
        except ValueError:
            payload = None
        if isinstance(payload, dict):
            err = payload.get("error")
            if isinstance(err, dict):
                meta = err.get("metadata")
                if isinstance(meta, dict):
                    meta_headers = meta.get("headers")
                    from_meta = _extract_retry_after_from_mapping(meta_headers)
                    if from_meta is not None:
                        return from_meta
    return None


def _raise_http_error(resp: Any, endpoint: str, exc: Exception) -> None:
    raw_text = str(getattr(resp, "text", "") or "")
    detail = raw_text.strip().replace("\n", " ")[:500]
    raise AdapterHTTPError(
        resp.status_code,
        endpoint,
        detail,
        retry_after_s=_extract_retry_after_seconds(getattr(resp, "headers", None), raw_text),
    ) from exc


def estimate_tokens(text: str) -> int:
    return max(1, len(text) // 4)


class Adapter:
    name = "base"

    async def complete(
        self,
        model: str,
        messages: list[dict[str, Any]],
        *,
        purpose: str = "",
        context: Optional[dict[str, Any]] = None,
        max_tokens: int = 700,
        temperature: float = 0.7,
        cache_key: str = "",
    ) -> AdapterResult:
        raise NotImplementedError

    async def healthcheck(self, model: str) -> dict[str, Any]:
        return {"ok": True, "model": model, "live": False}


# ─────────────────────────────────────────────────────────────────────────────
# Scripted: deterministic policy decider (default provider for offline runs)
# ─────────────────────────────────────────────────────────────────────────────
class ScriptedAdapter(Adapter):
    name = "scripted"

    def __init__(self) -> None:
        # purpose -> callable(context) -> dict (already-valid decision envelope)
        self.policies: dict[str, Callable[[dict[str, Any]], dict[str, Any]]] = {}

    def register(self, purpose: str, fn: Callable[[dict[str, Any]], dict[str, Any]]) -> None:
        self.policies[purpose] = fn

    async def complete(
        self,
        model: str,
        messages: list[dict[str, Any]],
        *,
        purpose: str = "",
        context: Optional[dict[str, Any]] = None,
        max_tokens: int = 700,
        temperature: float = 0.7,
        cache_key: str = "",
    ) -> AdapterResult:
        fn = self.policies.get(purpose)
        context = context or {}
        if fn is None:
            payload: dict[str, Any] = {
                "reasoning": "no scripted policy",
                "actions": [{"type": "do_nothing"}],
            }
        else:
            payload = fn(context)
        text = json.dumps(payload)
        # Approximate token accounting from the assembled prompt for realistic logs.
        in_tok = (
            sum(estimate_tokens(m.get("content", "")) for m in messages)
            or estimate_tokens(str(context))
        )
        return AdapterResult(
            text=text,
            in_tokens=in_tok,
            out_tokens=estimate_tokens(text),
            raw={"scripted": True},
        )


class MockAdapter(Adapter):
    name = "mock"

    async def complete(
        self,
        model: str,
        messages: list[dict[str, Any]],
        *,
        purpose: str = "",
        context: Optional[dict[str, Any]] = None,
        max_tokens: int = 700,
        temperature: float = 0.7,
        cache_key: str = "",
    ) -> AdapterResult:
        payload = {"reasoning": "mock response", "actions": [{"type": "do_nothing"}]}
        text = json.dumps(payload)
        in_tok = sum(estimate_tokens(m.get("content", "")) for m in messages)
        return AdapterResult(
            text=text,
            in_tokens=in_tok,
            out_tokens=estimate_tokens(text),
            raw={"mock": True},
        )


__all__ = [
    "Adapter",
    "AdapterHTTPError",
    "AdapterResult",
    "AdapterTimeoutError",
    "MockAdapter",
    "ScriptedAdapter",
    "_extract_retry_after_from_mapping",
    "_is_loopback_url",
    "_raise_http_error",
    "_retry_after_seconds",
    "catalog_model_suggestions",
    "estimate_tokens",
]
