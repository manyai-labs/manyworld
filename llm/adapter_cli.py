"""Bounded local-CLI provider adapter and scrubbed subprocess environment builder."""
from __future__ import annotations

import asyncio
import json
import os
import shutil
import subprocess
from typing import Any, Optional

from .adapter_base import Adapter, AdapterResult, AdapterTimeoutError, estimate_tokens


SCRUBBED_CLI_ENV_ALLOWLIST = frozenset({
    "PATH", "HOME", "USER", "LOGNAME", "SHELL", "TERM", "LANG", "LC_ALL", "LC_CTYPE",
    "TMPDIR", "TEMP", "TMP",
    "XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_CACHE_HOME",
    "SSL_CERT_FILE", "SSL_CERT_DIR", "NODE_EXTRA_CA_CERTS", "REQUESTS_CA_BUNDLE",
    "CLAUDE_CONFIG_DIR", "CODEX_HOME",
    "SYSTEMROOT", "COMSPEC", "USERPROFILE", "APPDATA", "LOCALAPPDATA", "PATHEXT", "WINDIR",
})


def build_scrubbed_cli_env(
    base_env: Optional[dict[str, str]] = None,
    extra_env: Optional[dict[str, str]] = None,
    *,
    pass_env: tuple[str, ...] | list[str] = (),
) -> dict[str, str]:
    """Build a minimal subprocess env that never leaks parent API keys or tokens."""
    source = os.environ if base_env is None else base_env
    allowed = set(SCRUBBED_CLI_ENV_ALLOWLIST) | {str(k) for k in pass_env if str(k).strip()}
    clean: dict[str, str] = {
        key: str(value)
        for key, value in source.items()
        if key in allowed
    }
    clean.setdefault("TERM", "dumb")
    clean.setdefault("LANG", "C.UTF-8")
    if extra_env:
        for key, value in extra_env.items():
            clean[str(key)] = str(value)
    return clean


class CLIAdapter(Adapter):
    """Run a bounded local model CLI and normalize its structured output.

    Child processes default to a scrubbed environment (``build_scrubbed_cli_env``)
    containing only safe OS/TLS/profile variables so parent API keys and tokens
    never leak. Pass required parent variables explicitly with ``pass_env``,
    supply literal overrides with ``env``, or opt in to legacy inheritance with
    ``inherit_env: true``.
    """
    name = "cli"
    ALLOWED_PURPOSES = {"oracle", "oracle_plan", "dev"}

    def __init__(self, config: str | dict[str, Any] = "claude"):
        if isinstance(config, str):
            config = {"command": config}
        elif not isinstance(config, dict):
            raise TypeError("CLI adapter config must be a command string or mapping")

        self.command = os.path.expandvars(str(config.get("command", "claude")))
        raw_args = config.get("args")
        self.args = (
            [str(arg) for arg in raw_args]
            if isinstance(raw_args, list)
            else ["-p", "{prompt}", "--output-format", "json"]
        )
        self.parser = str(config.get("parser", "claude_json")).strip().lower()
        if self.parser not in {"claude_json", "grok_json", "codex_jsonl", "plain"}:
            raise ValueError(f"unsupported CLI parser '{self.parser}'")
        self.stdin_prompt = bool(config.get("stdin_prompt", False))
        self.timeout_s = max(1.0, float(config.get("timeout_s", 120.0)))
        raw_cwd = str(config.get("cwd", "")).strip()
        self.cwd = os.path.expandvars(raw_cwd) if raw_cwd else None

        raw_env = config.get("env", {}) or {}
        if not isinstance(raw_env, dict):
            raise TypeError("CLI adapter env must be a mapping")
        self.env = {
            str(key): os.path.expandvars(str(value))
            for key, value in raw_env.items()
        }
        self.inherit_env = bool(config.get("inherit_env", False))
        raw_pass_env = config.get("pass_env", []) or []
        if not isinstance(raw_pass_env, list) or not all(isinstance(v, str) for v in raw_pass_env):
            raise TypeError("CLI adapter pass_env must be a list of strings")
        self.pass_env = tuple(v.strip() for v in raw_pass_env if v.strip())

        raw_purposes = config.get("allowed_purposes")
        if raw_purposes is None:
            self.allowed_purposes = set(self.ALLOWED_PURPOSES)
        elif not isinstance(raw_purposes, list) or not all(
                isinstance(value, str) and value.strip() for value in raw_purposes):
            raise ValueError("CLI adapter allowed_purposes must be a list of strings")
        else:
            self.allowed_purposes = {value.strip() for value in raw_purposes}
        if (self.allowed_purposes - self.ALLOWED_PURPOSES
                and not bool(config.get("allow_agent_purposes", False))):
            raise ValueError(
                "CLI agent purposes require allow_agent_purposes: true")

    @staticmethod
    def _prompt(messages: list[dict]) -> str:
        return "\n\n".join(
            f"[{str(message.get('role', 'user')).upper()}]\n"
            f"{message.get('content', '')}"
            for message in messages
        )

    @staticmethod
    def _usage_value(usage: dict, *names: str) -> int:
        for name in names:
            value = usage.get(name)
            if value is not None:
                try:
                    return max(0, int(value))
                except (TypeError, ValueError):
                    continue
        return 0

    @classmethod
    def _usage(cls, usage: Any) -> tuple[int, int, int]:
        if not isinstance(usage, dict):
            return 0, 0, 0
        nested = [
            value for value in usage.values()
            if isinstance(value, dict)
        ]
        direct_names = {
            "input_tokens", "inputTokens", "prompt_tokens", "promptTokens",
            "output_tokens", "outputTokens", "completion_tokens",
            "completionTokens", "cached_input_tokens", "cachedInputTokens",
            "cache_read_input_tokens", "cacheReadInputTokens",
        }
        if nested and not direct_names.intersection(usage):
            totals = [cls._usage(value) for value in nested]
            return (
                sum(value[0] for value in totals),
                sum(value[1] for value in totals),
                sum(value[2] for value in totals),
            )
        in_tokens = cls._usage_value(
            usage, "input_tokens", "inputTokens", "prompt_tokens", "promptTokens")
        out_tokens = cls._usage_value(
            usage, "output_tokens", "outputTokens",
            "completion_tokens", "completionTokens")
        cached_in_tokens = cls._usage_value(
            usage, "cached_input_tokens", "cachedInputTokens",
            "cache_read_input_tokens", "cacheReadInputTokens")
        return in_tokens, out_tokens, cached_in_tokens

    @classmethod
    def _parse_claude_json(cls, output: str) -> tuple[str, int, int, int, dict]:
        try:
            payload = json.loads(output)
        except json.JSONDecodeError:
            return output, 0, 0, 0, {}
        if not isinstance(payload, dict):
            return output, 0, 0, 0, {}
        text = payload.get("result", output)
        if not isinstance(text, str):
            text = json.dumps(text, separators=(",", ":"), ensure_ascii=False)
        in_tokens, out_tokens, cached = cls._usage(payload.get("usage", {}))
        return text, in_tokens, out_tokens, cached, {}

    @classmethod
    def _parse_grok_json(cls, output: str) -> tuple[str, int, int, int, dict]:
        try:
            payload = json.loads(output)
        except json.JSONDecodeError as exc:
            raise RuntimeError("Grok CLI did not return valid JSON") from exc
        if not isinstance(payload, dict):
            raise RuntimeError("Grok CLI returned a non-object response")
        text = payload.get("text", payload.get("result", payload.get("content", "")))
        if not isinstance(text, str):
            text = json.dumps(text, separators=(",", ":"), ensure_ascii=False)
        usage_source = payload.get("usage")
        if not isinstance(usage_source, dict):
            usage_source = payload.get("modelUsage", {})
        in_tokens, out_tokens, cached = cls._usage(usage_source)
        metadata = {
            key: payload[key]
            for key in (
                "session_id", "sessionId", "request_id", "requestId",
                "stop_reason", "stopReason", "cost", "model",
            )
            if key in payload
        }
        return text, in_tokens, out_tokens, cached, metadata

    @classmethod
    def _parse_codex_jsonl(cls, output: str) -> tuple[str, int, int, int, dict]:
        final_text = ""
        thread_id: str | None = None
        usage: dict = {}
        failure = ""
        event_count = 0
        for line in output.splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                event = json.loads(line)
            except json.JSONDecodeError:
                continue
            if not isinstance(event, dict):
                continue
            event_count += 1
            event_type = str(event.get("type", ""))
            if event_type == "thread.started":
                thread_id = str(event.get("thread_id") or "") or None
            elif event_type == "item.completed":
                item = event.get("item")
                if isinstance(item, dict) and item.get("type") == "agent_message":
                    candidate = item.get("text")
                    if isinstance(candidate, str):
                        final_text = candidate
            elif event_type == "turn.completed":
                if isinstance(event.get("usage"), dict):
                    usage = event["usage"]
            elif event_type in {"turn.failed", "error"}:
                detail = event.get("error", event.get("message", event_type))
                if isinstance(detail, dict):
                    detail = detail.get("message", event_type)
                failure = str(detail)[:500]
        if not final_text:
            detail = f": {failure}" if failure else ""
            raise RuntimeError(f"Codex CLI returned no final agent message{detail}")
        in_tokens, out_tokens, cached = cls._usage(usage)
        metadata: dict[str, Any] = {"event_count": event_count}
        if thread_id:
            metadata["thread_id"] = thread_id
        return final_text, in_tokens, out_tokens, cached, metadata

    def _parse_output(self, output: str) -> tuple[str, int, int, int, dict]:
        if self.parser == "claude_json":
            return self._parse_claude_json(output)
        if self.parser == "grok_json":
            return self._parse_grok_json(output)
        if self.parser == "codex_jsonl":
            return self._parse_codex_jsonl(output)
        return output, 0, 0, 0, {}

    @staticmethod
    def _render_arg(arg: str, *, prompt: str, model: str, purpose: str,
                    max_tokens: int, temperature: float) -> str:
        replacements = {
            "{prompt}": prompt,
            "{model}": str(model),
            "{purpose}": str(purpose),
            "{max_tokens}": str(max_tokens),
            "{temperature}": str(temperature),
        }
        rendered = os.path.expandvars(arg)
        for marker, value in replacements.items():
            rendered = rendered.replace(marker, value)
        return rendered

    async def complete(self, model, messages, *, purpose="", context=None, max_tokens=700,
                       temperature=0.7, cache_key="") -> AdapterResult:
        if purpose not in self.allowed_purposes:
            raise PermissionError(
                f"CLI adapter is restricted to {sorted(self.allowed_purposes)}; "
                f"refused purpose='{purpose}'.")
        prompt = self._prompt(messages)
        args = [
            self._render_arg(
                arg, prompt=prompt, model=model, purpose=purpose,
                max_tokens=max_tokens, temperature=temperature)
            for arg in self.args
        ]
        if self.inherit_env:
            process_env = {**os.environ, **self.env} if self.env else None
        else:
            process_env = build_scrubbed_cli_env(
                extra_env=self.env, pass_env=self.pass_env)
        process_kwargs: dict[str, Any] = {
            "stdout": asyncio.subprocess.PIPE,
            "stderr": asyncio.subprocess.PIPE,
        }
        if self.stdin_prompt:
            process_kwargs["stdin"] = asyncio.subprocess.PIPE
        if self.cwd:
            process_kwargs["cwd"] = self.cwd
        if process_env is not None:
            process_kwargs["env"] = process_env
        if os.name == "nt" and hasattr(subprocess, "CREATE_NO_WINDOW"):
            process_kwargs["creationflags"] = subprocess.CREATE_NO_WINDOW
        proc = await asyncio.create_subprocess_exec(
            self.command, *args, **process_kwargs)
        try:
            input_bytes = prompt.encode("utf-8") if self.stdin_prompt else None
            communicate = (
                proc.communicate(input_bytes) if input_bytes is not None
                else proc.communicate()
            )
            stdout, stderr = await asyncio.wait_for(
                communicate, timeout=self.timeout_s)
        except asyncio.CancelledError:
            try:
                proc.kill()
            except ProcessLookupError:
                pass
            await proc.wait()
            raise
        except asyncio.TimeoutError as exc:
            try:
                proc.kill()
            except ProcessLookupError:
                pass
            await proc.wait()
            raise AdapterTimeoutError(self.command, self.timeout_s) from exc
        out = stdout.decode("utf-8", errors="replace").strip()
        error_text = stderr.decode("utf-8", errors="replace").strip()
        if proc.returncode:
            detail = error_text or "no stderr output"
            raise RuntimeError(
                f"CLI provider exited with code {proc.returncode}: {detail[:500]}")
        text, in_tokens, out_tokens, cached, metadata = self._parse_output(out)
        metadata["stderr"] = error_text[:500]
        return AdapterResult(
            text=text,
            in_tokens=in_tokens or estimate_tokens(prompt),
            out_tokens=out_tokens or estimate_tokens(text),
            cached_in_tokens=cached,
            raw=metadata,
        )

    async def healthcheck(self, model: str) -> dict:
        command_found = (
            os.path.isfile(self.command) if os.path.dirname(self.command)
            else shutil.which(self.command) is not None
        )
        cwd_ready = self.cwd is None or os.path.isdir(self.cwd)
        return {
            "ok": command_found and cwd_ready,
            "model": model,
            "live": True,
        }


__all__ = [
    "CLIAdapter",
    "SCRUBBED_CLI_ENV_ALLOWLIST",
    "build_scrubbed_cli_env",
]
