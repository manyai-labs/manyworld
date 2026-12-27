"""Provider adapters. One interface, several implementations (TECH-SPEC §8).

- `scripted`  : NOT a network call. A deterministic, policy-driven decider that
                lets the whole world run free and reproducibly (the spec mandates
                scripted agents before any LLM — build order step 1). Policies are
                injected by the agent runtime to avoid an llm→agents import cycle.
- `mock`      : returns a canned valid JSON envelope; exercises the real parsing
                path without an API key.
- `openai_compat`: Kimi (Moonshot) + MiniMax + OpenRouter/vLLM/Ollama — all speak
                the OpenAI wire format.
- `anthropic` : optional tier if an Anthropic key is present.
- `cli`       : runs a configured local CLI without a shell. Legacy Claude CLI
                routes remain restricted to {oracle_plan, oracle, dev}; agent
                purposes require an explicit provider opt-in and allowlist.
"""
from __future__ import annotations

import os
from typing import Any
from urllib.parse import quote

from .adapter_base import (
    Adapter,
    AdapterHTTPError,
    AdapterResult,
    AdapterTimeoutError,
    MockAdapter,
    ScriptedAdapter,
    _extract_retry_after_from_mapping,
    _is_loopback_url,
    _raise_http_error,
    _retry_after_seconds,
    catalog_model_suggestions,
    estimate_tokens,
)
from .adapter_cli import (
    CLIAdapter,
    SCRUBBED_CLI_ENV_ALLOWLIST,
    build_scrubbed_cli_env,
)
from .cache_config import normalize_prompt_cache_mode
from .decisions import finite_number
from .readiness import validate_extra_headers


__all__ = [
    "Adapter",
    "AdapterHTTPError",
    "AdapterResult",
    "AdapterTimeoutError",
    "AnthropicAdapter",
    "CLIAdapter",
    "MockAdapter",
    "OpenAICompatAdapter",
    "SCRUBBED_CLI_ENV_ALLOWLIST",
    "ScriptedAdapter",
    "_is_loopback_url",
    "_raise_http_error",
    "_retry_after_seconds",
    "build_adapters",
    "build_scrubbed_cli_env",
    "catalog_model_suggestions",
    "estimate_tokens",
]


# ─────────────────────────────────────────────────────────────────────────────
# OpenAI-compatible (Kimi / MiniMax / OpenRouter / vLLM / Ollama)
# ─────────────────────────────────────────────────────────────────────────────



class OpenAICompatAdapter(Adapter):
    name = "openai_compat"
    API_MODES = {"chat_completions", "responses"}

    def __init__(self, config: dict):
        self.base_url = str(config["base_url"]).rstrip("/")
        self.auth_none = str(config.get("auth", "bearer")).lower() == "none"
        self.api_key_env = str(config.get("api_key_env", ""))
        self.api_key = os.environ.get(self.api_key_env, "")
        self.timeout = float(config.get("timeout_s", 60.0))
        self.healthcheck_path = str(config.get("healthcheck_path", "/models"))
        self.max_tokens_field = str(config.get("max_tokens_field", "max_tokens"))
        self.send_temperature = bool(config.get("send_temperature", True))
        self.send_response_format = bool(config.get("send_response_format", True))
        self.api_mode = str(config.get("api_mode", "chat_completions")).strip().lower()
        if self.api_mode not in self.API_MODES:
            raise ValueError(
                f"unsupported openai_compat api_mode '{self.api_mode}'; "
                f"expected one of {sorted(self.API_MODES)}"
            )
        self.request_defaults = dict(config.get("request_defaults", {}) or {})
        raw_headers = config.get("extra_headers")
        hdr_errors = validate_extra_headers(raw_headers)
        if hdr_errors:
            raise ValueError("; ".join(hdr_errors))
        self.extra_headers: dict[str, str] = (
            {str(k).strip(): str(v) for k, v in raw_headers.items()}
            if isinstance(raw_headers, dict)
            else {}
        )
        # `prompt_cache_key` is the backwards-compatible alias for profiles
        # that predate the explicit provider cache contract.
        self.prompt_cache_mode = normalize_prompt_cache_mode(
            config.get("prompt_cache_mode"),
            legacy_prompt_cache_key=bool(config.get("prompt_cache_key")))
        self._client: Any = None
        self._client_loop: Any = None

    @staticmethod
    def _retire_client(client: Any, owner_loop: Any, current_loop: Any = None) -> None:
        if client is None or getattr(client, "is_closed", True):
            return
        if owner_loop is not None and not owner_loop.is_closed() and owner_loop.is_running():
            if owner_loop is current_loop:
                owner_loop.create_task(client.aclose())
            else:
                owner_loop.call_soon_threadsafe(owner_loop.create_task, client.aclose())
            return
        if current_loop is not None and not current_loop.is_closed() and current_loop.is_running():
            current_loop.create_task(client.aclose())
            return
        import asyncio
        try:
            asyncio.run(client.aclose())
        except Exception:
            pass

    async def aclose(self) -> None:
        client = self._client
        self._client = None
        self._client_loop = None
        if client is not None and not getattr(client, "is_closed", True):
            await client.aclose()

    def close(self) -> None:
        import asyncio
        client = self._client
        owner_loop = self._client_loop
        self._client = None
        self._client_loop = None
        try:
            running_loop = asyncio.get_running_loop()
        except RuntimeError:
            running_loop = None
        self._retire_client(client, owner_loop, running_loop)

    def _get_client(self):
        import asyncio
        import httpx
        loop = asyncio.get_running_loop()
        if (
            self._client is None
            or self._client.is_closed
            or self._client_loop is not loop
        ):
            old_client = self._client
            old_loop = self._client_loop
            self._client = httpx.AsyncClient(
                timeout=self.timeout,
                trust_env=not _is_loopback_url(self.base_url),
                limits=httpx.Limits(
                    max_connections=32,
                    max_keepalive_connections=16,
                ),
            )
            self._client_loop = loop
            self._retire_client(old_client, old_loop, loop)
        return self._client

    def _extract_chat_choice(self, data: Any) -> dict[str, Any]:
        """Fail closed on OpenRouter/OpenAI HTTP 200 error envelopes or empty choices."""
        if not isinstance(data, dict):
            raise AdapterHTTPError(
                502, self.base_url, "provider returned non-object JSON payload"
            )
        if data.get("error") is not None:
            err = data["error"]
            status_code = 502
            retry_after_s = None
            if isinstance(err, dict):
                raw_code = err.get("code")
                if isinstance(raw_code, int) and 400 <= raw_code <= 599:
                    status_code = raw_code
                meta = err.get("metadata")
                if isinstance(meta, dict):
                    retry_after_s = _extract_retry_after_from_mapping(meta.get("headers"))
                detail = str(err.get("message") or err)
            else:
                detail = str(err)
            raise AdapterHTTPError(
                status_code, self.base_url, detail[:500], retry_after_s=retry_after_s
            )
        choices = data.get("choices")
        if not isinstance(choices, list) or not choices or not isinstance(choices[0], dict):
            raise AdapterHTTPError(502, self.base_url, "provider returned empty choices")
        choice = choices[0]
        if str(choice.get("finish_reason") or "").lower() == "error" or choice.get("error") is not None:
            err = choice.get("error")
            detail = (
                str(err.get("message") if isinstance(err, dict) else err)
                if err is not None
                else "provider choice terminated with finish_reason=error"
            )
            raise AdapterHTTPError(502, self.base_url, detail[:500])
        return choice

    async def complete(self, model, messages, *, purpose="", context=None, max_tokens=700,
                       temperature=0.7, cache_key="") -> AdapterResult:
        if self.api_mode == "responses":
            return await self._complete_responses(
                model, messages, purpose=purpose, context=context,
                max_tokens=max_tokens, temperature=temperature, cache_key=cache_key)
        import httpx
        headers = {**self.extra_headers, "Content-Type": "application/json"}
        if not self.auth_none:
            headers["Authorization"] = f"Bearer {self.api_key}"
        body: dict[str, Any] = {
            "model": model, "messages": messages,
        }
        if self.send_response_format:
            body["response_format"] = {"type": "json_object"}
        if self.send_temperature:
            body["temperature"] = temperature
        body.update(self.request_defaults)
        if not self.send_response_format or body.get("response_format") is None:
            body.pop("response_format", None)
        if not self.send_temperature or body.get("temperature") is None:
            body.pop("temperature", None)
        # Provider extras are defaults; the purpose-specific gateway budget is
        # the authoritative output limit for this logical call.
        body[self.max_tokens_field] = max_tokens
        if self.prompt_cache_mode == "openai_key" and cache_key:
            body["prompt_cache_key"] = cache_key
        endpoint = f"{self.base_url}/chat/completions"
        try:
            client = self._get_client()
            resp = await client.post(endpoint, headers=headers, json=body)
            try:
                resp.raise_for_status()
            except httpx.HTTPStatusError as exc:
                _raise_http_error(resp, self.base_url, exc)
            data = resp.json()
        except httpx.TimeoutException as exc:
            raise AdapterTimeoutError(self.base_url, self.timeout) from exc
        choice = self._extract_chat_choice(data)
        message = choice.get("message") or {}
        content = message.get("content")
        if isinstance(content, list):
            text = "".join(
                str(part.get("text", "")) for part in content
                if isinstance(part, dict))
        else:
            text = str(content or "")
        usage = data.get("usage", {})
        details = usage.get("prompt_tokens_details", {}) or {}
        cached_in = int(
            details.get("cached_tokens", 0)
            or usage.get("cache_read_input_tokens", 0)
            or usage.get("prompt_cache_hit_tokens", 0)
            or 0
        )
        return AdapterResult(
            text=text,
            in_tokens=int(usage.get("prompt_tokens", 0)) or sum(estimate_tokens(m["content"]) for m in messages),
            out_tokens=int(usage.get("completion_tokens", 0)) or estimate_tokens(text),
            cached_in_tokens=cached_in,
            raw=data,
            reported_cost_usd=float(usage["cost"]) if (context or {}).get("_evaluation") is not None
                and finite_number(usage.get("cost"), 0, 1_000_000) else None,
            reported_usage=(usage["prompt_tokens"], usage["completion_tokens"])
            if "prompt_tokens" in usage and "completion_tokens" in usage else None)

    async def _complete_responses(self, model, messages, *, purpose="", context=None,
                                  max_tokens=700, temperature=0.7, cache_key="") -> AdapterResult:
        """OpenAI/xAI Responses API (`/v1/responses`) wire path (`store: false`)."""
        import httpx
        headers = {**self.extra_headers, "Content-Type": "application/json"}
        if not self.auth_none:
            headers["Authorization"] = f"Bearer {self.api_key}"
        instructions = "\n".join(
            str(m.get("content", "")) for m in messages if m.get("role") == "system"
        )
        input_items = [
            {"role": str(m.get("role", "user")), "content": str(m.get("content", ""))}
            for m in messages if m.get("role") != "system"
        ]
        body: dict[str, Any] = {
            "model": model,
            "input": input_items,
            "store": False,
            "text": {"format": {"type": "json_object"}},
        }
        if self.send_temperature:
            body["temperature"] = temperature
        if instructions:
            body["instructions"] = instructions
        # Apply only Responses-compatible defaults while protecting fixed fields
        # (`store: False`, JSON format, and `max_output_tokens`) and dropping
        # Chat Completions-only fields that `/responses` would reject.
        chat_only_keys = {"response_format", "max_completion_tokens", "max_tokens", "messages"}
        protected_keys = {"model", "input", "instructions", "store", "text", "max_output_tokens"}
        for key, value in self.request_defaults.items():
            if key in chat_only_keys or key in protected_keys:
                continue
            body[key] = value
        if not self.send_temperature or body.get("temperature") is None:
            body.pop("temperature", None)
        raw_text_defaults = self.request_defaults.get("text")
        if isinstance(raw_text_defaults, dict):
            merged_text = dict(raw_text_defaults)
            merged_text["format"] = {"type": "json_object"}
            body["text"] = merged_text
        body["store"] = False
        body["max_output_tokens"] = max_tokens
        if self.prompt_cache_mode == "openai_key" and cache_key:
            body["prompt_cache_key"] = cache_key
        endpoint = f"{self.base_url}/responses"
        try:
            client = self._get_client()
            resp = await client.post(endpoint, headers=headers, json=body)
            try:
                resp.raise_for_status()
            except httpx.HTTPStatusError as exc:
                _raise_http_error(resp, self.base_url, exc)
            data = resp.json()
        except httpx.TimeoutException as exc:
            raise AdapterTimeoutError(self.base_url, self.timeout) from exc
        text = str(data.get("output_text") or "")
        if not text and isinstance(data.get("output"), list):
            parts: list[str] = []
            for item in data["output"]:
                if not isinstance(item, dict):
                    continue
                for block in item.get("content") or []:
                    if isinstance(block, dict) and block.get("type") in {"output_text", "text"}:
                        parts.append(str(block.get("text", "")))
            text = "".join(parts)
        usage = data.get("usage", {}) or {}
        in_details = usage.get("input_tokens_details", {}) or {}
        cached_in = int(
            in_details.get("cached_tokens", 0)
            or usage.get("cache_read_input_tokens", 0)
            or 0
        )
        in_tok_raw = usage.get("input_tokens")
        out_tok_raw = usage.get("output_tokens")
        return AdapterResult(
            text=text,
            in_tokens=int(in_tok_raw or 0) or sum(estimate_tokens(m["content"]) for m in messages),
            out_tokens=int(out_tok_raw or 0) or estimate_tokens(text),
            cached_in_tokens=cached_in,
            raw=data,
            reported_cost_usd=float(usage["cost"]) if (context or {}).get("_evaluation") is not None
                and finite_number(usage.get("cost"), 0, 1_000_000) else None,
            reported_usage=(int(in_tok_raw), int(out_tok_raw))
            if in_tok_raw is not None and out_tok_raw is not None else None)

    async def healthcheck(self, model: str) -> dict:
        import httpx
        headers = dict(self.extra_headers)
        if not self.auth_none:
            headers["Authorization"] = f"Bearer {self.api_key}"
        timeout_s = min(self.timeout, 15.0)
        try:
            async with httpx.AsyncClient(
                timeout=timeout_s,
                trust_env=not _is_loopback_url(self.base_url),
            ) as client:
                resp = await client.get(
                    f"{self.base_url}{self.healthcheck_path}", headers=headers)
                try:
                    resp.raise_for_status()
                except httpx.HTTPStatusError as exc:
                    _raise_http_error(resp, self.base_url, exc)
                data = resp.json()
        except httpx.TimeoutException as exc:
            raise AdapterTimeoutError(self.base_url, timeout_s) from exc
        model_ids = {str(row.get("id")) for row in data.get("data", []) if isinstance(row, dict)}
        available = model in model_ids
        return {
            "ok": available,
            "model": model,
            "model_available": available,
            "live": True,
            "models_returned": len(model_ids),
            "suggested_models": (
                [] if available else catalog_model_suggestions(model, model_ids)
            ),
        }


class AnthropicAdapter(Adapter):
    name = "anthropic"
    AUTH_MODES = {"x-api-key", "bearer"}

    def __init__(self, config: dict | str | None = None, *, timeout: float = 60.0):
        # Accept the historical string constructor for third-party callers.
        if isinstance(config, str):
            config = {"api_key_env": config}
        config = config or {}
        api_key_env = str(config.get("api_key_env", "ANTHROPIC_API_KEY"))
        self.api_key = os.environ.get(api_key_env, "")
        self.base_url = str(config.get("base_url", "https://api.anthropic.com")).rstrip("/")
        self.auth_mode = str(config.get("auth_mode", "x-api-key")).strip().lower()
        if self.auth_mode not in self.AUTH_MODES:
            raise ValueError(
                f"unsupported anthropic auth_mode '{self.auth_mode}'; "
                f"expected one of {sorted(self.AUTH_MODES)}"
            )
        self.anthropic_version = str(config.get("anthropic_version", "2023-06-01"))
        self.timeout = float(config.get("timeout_s", timeout))
        self.prompt_cache_mode = normalize_prompt_cache_mode(
            config.get("prompt_cache_mode"))

    def _messages_endpoint(self) -> str:
        if self.base_url.endswith("/v1/messages"):
            return self.base_url
        if self.base_url.endswith("/v1"):
            return f"{self.base_url}/messages"
        return f"{self.base_url}/v1/messages"

    async def complete(self, model, messages, *, purpose="", context=None, max_tokens=700,
                       temperature=0.7, cache_key="") -> AdapterResult:
        import httpx
        system_text = "\n".join(m["content"] for m in messages if m["role"] == "system")
        system: str | list[dict[str, Any]] = system_text
        if self.prompt_cache_mode == "anthropic_ephemeral" and system_text:
            system = [{
                "type": "text", "text": system_text,
                "cache_control": {"type": "ephemeral"},
            }]
        convo = [{"role": m["role"], "content": m["content"]} for m in messages if m["role"] != "system"]
        headers = {
            "anthropic-version": self.anthropic_version,
            "content-type": "application/json",
        }
        if self.auth_mode == "bearer":
            headers["Authorization"] = f"Bearer {self.api_key}"
        else:
            headers["x-api-key"] = self.api_key
        body = {"model": model, "system": system, "messages": convo,
                "max_tokens": max_tokens, "temperature": temperature}
        endpoint = self._messages_endpoint()
        try:
            async with httpx.AsyncClient(
                timeout=self.timeout,
                trust_env=not _is_loopback_url(self.base_url),
            ) as client:
                resp = await client.post(endpoint, headers=headers, json=body)
                try:
                    resp.raise_for_status()
                except httpx.HTTPStatusError as exc:
                    _raise_http_error(resp, endpoint, exc)
                data = resp.json()
        except httpx.TimeoutException as exc:
            raise AdapterTimeoutError(endpoint, self.timeout) from exc
        text = "".join(block.get("text", "") for block in data.get("content", []))
        usage = data.get("usage", {})
        cached_in = int(usage.get("cache_read_input_tokens", 0) or 0)
        cache_write = int(usage.get("cache_creation_input_tokens", 0) or 0)
        reported = None
        if "input_tokens" in usage and "output_tokens" in usage and all(
                type(usage.get(key, 0)) is int for key in (
                    "input_tokens", "output_tokens", "cache_read_input_tokens", "cache_creation_input_tokens")):
            reported = ((usage["input_tokens"] + cached_in + cache_write, usage["output_tokens"])
                        if min(usage["input_tokens"], cached_in, cache_write, usage["output_tokens"]) >= 0
                        else (-1, -1))
        return AdapterResult(text=text, in_tokens=int(usage.get("input_tokens", 0)) + cached_in + cache_write,
                             out_tokens=int(usage.get("output_tokens", 0)),
                             cached_in_tokens=cached_in, raw=data, reported_usage=reported)

    def _models_endpoint(self) -> str:
        if self.base_url.endswith("/v1/messages"):
            return self.base_url[: -len("/messages")] + "/models"
        if self.base_url.endswith("/v1"):
            return f"{self.base_url}/models"
        return f"{self.base_url}/v1/models"

    async def healthcheck(self, model: str) -> dict:
        import httpx
        headers = {"anthropic-version": self.anthropic_version}
        if self.auth_mode == "bearer":
            headers["Authorization"] = f"Bearer {self.api_key}"
        else:
            headers["x-api-key"] = self.api_key
        timeout_s = min(self.timeout, 15.0)
        endpoint = self._models_endpoint()
        retrieve_endpoint = f"{endpoint}/{quote(str(model), safe='')}"
        try:
            async with httpx.AsyncClient(
                timeout=timeout_s,
                trust_env=not _is_loopback_url(self.base_url),
            ) as client:
                # Retrieve resolves Anthropic model aliases (e.g. claude-sonnet-4-6)
                # directly without depending on catalog page ordering.
                retrieve_resp = await client.get(retrieve_endpoint, headers=headers)
                if retrieve_resp.status_code == 200:
                    payload = retrieve_resp.json()
                    resolved = (
                        str(payload.get("id") or model)
                        if isinstance(payload, dict)
                        else model
                    )
                    return {
                        "ok": True,
                        "model": model,
                        "resolved_model": resolved,
                        "model_available": True,
                        "live": True,
                        "models_returned": 1,
                        "suggested_models": [],
                    }
                if retrieve_resp.status_code not in {404, 405}:
                    try:
                        retrieve_resp.raise_for_status()
                    except httpx.HTTPStatusError as exc:
                        _raise_http_error(retrieve_resp, retrieve_endpoint, exc)

                # Fall back to paginated catalog listing for suggestions (or proxies
                # that only expose GET /v1/models).
                model_ids: set[str] = set()
                seen_cursors: set[str] = set()
                after_id: str | None = None
                for _ in range(10):
                    params: dict[str, Any] = {"limit": 100}
                    if after_id:
                        params["after_id"] = after_id
                    resp = await client.get(endpoint, headers=headers, params=params)
                    try:
                        resp.raise_for_status()
                    except httpx.HTTPStatusError as exc:
                        _raise_http_error(resp, endpoint, exc)
                    data = resp.json()
                    for row in data.get("data", []):
                        if isinstance(row, dict) and row.get("id"):
                            model_ids.add(str(row["id"]))
                    if not data.get("has_more"):
                        break
                    next_cursor = str(data.get("last_id") or "").strip()
                    if not next_cursor or next_cursor in seen_cursors:
                        break
                    seen_cursors.add(next_cursor)
                    after_id = next_cursor
        except httpx.TimeoutException as exc:
            raise AdapterTimeoutError(endpoint, timeout_s) from exc
        available = model in model_ids
        return {
            "ok": available,
            "model": model,
            "model_available": available,
            "live": True,
            "models_returned": len(model_ids),
            "suggested_models": (
                [] if available else catalog_model_suggestions(model, model_ids)
            ),
        }




# Default provider registry factory ------------------------------------------------
def build_adapters(config: dict) -> dict[str, Adapter]:
    providers = config.get("providers", {})
    adapters: dict[str, Adapter] = {
        "scripted": ScriptedAdapter(),
        "mock": MockAdapter(),
    }
    for pname, pcfg in providers.items():
        kind = pcfg.get("kind")
        if kind == "openai_compat":
            adapters[pname] = OpenAICompatAdapter(pcfg)
        elif kind == "typesafe_decisions":
            from .typesafe_decisions import TypeSafeDecisionsAdapter
            adapters[pname] = TypeSafeDecisionsAdapter(pcfg)
        elif kind == "openrouter_decisions":
            from .openrouter_decisions import OpenRouterDecisionsAdapter
            adapters[pname] = OpenRouterDecisionsAdapter(pcfg)
        elif kind == "anthropic":
            adapters[pname] = AnthropicAdapter(pcfg)
        elif kind == "cli":
            adapters[pname] = CLIAdapter(pcfg)
    return adapters
