"""Tests for OpenRouter multi-LLM support, 6-model free cohorts, and LLM citizen communication."""
from __future__ import annotations

import asyncio
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import threading
from typing import Any

import httpx
import pytest

from engine.store import Store
from llm.adapters import AdapterHTTPError, OpenAICompatAdapter
from llm.gateway import Gateway, LLMRequest
from llm.readiness import (
    openrouter_route_error,
    validate_llm_config,
)
from run_config import load_config


EXPECTED_FREE_MODELS = (
    "nvidia/nemotron-3.5-super-vl:free",
    "nvidia/nemotron-3.5-lightning:free",
    "nvidia/nemotron-3-nano-omni-30b-a3b-reasoning:free",
    "recursive/flint-v1.1:free",
    "liquid/lfm-3-1.7b:free",
    "openrouter/free",
)


def test_openrouter_route_error_allows_openai_compat_chat_and_keeps_jev_pinned():
    # Ordinary OpenRouter chat routes are allowed over HTTPS or loopback.
    assert (
        openrouter_route_error(
            {
                "kind": "openai_compat",
                "base_url": "https://openrouter.ai/api/v1",
                "api_key_env": "OPENROUTER_API_KEY",
            },
            "nvidia/nemotron-3.5-super-vl:free",
        )
        is None
    )
    assert (
        openrouter_route_error(
            {
                "kind": "openai_compat",
                "base_url": "http://127.0.0.1:9999/api/v1",
                "api_key_env": "OPENROUTER_API_KEY",
            },
            "openrouter/free",
        )
        is None
    )

    # Jev 1.13 remains pinned to openrouter_decisions and disallowed on chat routes.
    assert (
        openrouter_route_error(
            {
                "kind": "openrouter_decisions",
                "endpoint": "https://openrouter.ai/api/alpha/decisions",
                "api_key_env": "OPENROUTER_API_KEY",
            },
            "typesafe/jev-1.13",
        )
        is None
    )
    assert (
        openrouter_route_error(
            {
                "kind": "openrouter_decisions",
                "endpoint": "https://openrouter.ai/api/alpha/decisions",
                "api_key_env": "OPENROUTER_API_KEY",
            },
            "openai/gpt-4.1-mini",
        )
        is not None
    )
    assert (
        openrouter_route_error(
            {
                "kind": "openai_compat",
                "base_url": "https://openrouter.ai/api/v1",
                "api_key_env": "OPENROUTER_API_KEY",
            },
            "typesafe/jev-1.13",
        )
        is not None
    )
    # Non-HTTPS non-loopback OpenRouter URL is rejected.
    assert (
        openrouter_route_error(
            {
                "kind": "openai_compat",
                "base_url": "http://openrouter.ai/api/v1",
                "api_key_env": "OPENROUTER_API_KEY",
            },
            "openrouter/free",
        )
        is not None
    )
    # Direct providers remain untouched.
    assert (
        openrouter_route_error(
            {
                "kind": "openai_compat",
                "base_url": "https://api.venice.ai/api/v1",
                "api_key_env": "VENICE_API_KEY",
            },
            "deepseek-v4-1-flash-uncensored",
        )
        is None
    )


def test_openrouter_extra_headers_validation_and_serialization(monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "test-openrouter-key")

    # Rejects header injection and protected header overrides during readiness check.
    bad_cfg = {
        "llm": {
            "providers": {
                "or_bad": {
                    "kind": "openai_compat",
                    "base_url": "https://openrouter.ai/api/v1",
                    "api_key_env": "OPENROUTER_API_KEY",
                    "extra_headers": {"Authorization": "Bearer spoofed"},
                }
            },
            "default_route": {
                "provider": "or_bad",
                "model": "nvidia/nemotron-3.5-super-vl:free",
            },
        }
    }
    report = validate_llm_config(bad_cfg, require_secrets=True, raise_on_error=False)
    assert report["ready"] is False
    assert any("extra_headers" in err for err in report["errors"])

    bad_crlf_cfg = {
        "llm": {
            "providers": {
                "or_crlf": {
                    "kind": "openai_compat",
                    "base_url": "https://openrouter.ai/api/v1",
                    "api_key_env": "OPENROUTER_API_KEY",
                    "extra_headers": {"X-OpenRouter-Title": "Manyworld\r\nX-Injected: 1"},
                }
            },
            "default_route": {
                "provider": "or_crlf",
                "model": "nvidia/nemotron-3.5-super-vl:free",
            },
        }
    }
    report_crlf = validate_llm_config(bad_crlf_cfg, require_secrets=True, raise_on_error=False)
    assert report_crlf["ready"] is False

    # Valid attribution headers and OpenRouter reasoning settings survive serialization.
    captured: list[dict[str, Any]] = []

    class _FakeResp:
        status_code = 200
        headers: dict[str, str] = {}
        text = "{}"

        def raise_for_status(self):
            return None

        def json(self):
            return {
                "choices": [{"finish_reason": "stop", "message": {"content": '{"ok": true}'}}],
                "usage": {"prompt_tokens": 12, "completion_tokens": 6, "cost": 0},
            }

    class _FakeClient:
        is_closed = False

        def __init__(self, *args, **kwargs):
            pass

        async def post(self, url, headers=None, json=None):
            captured.append({"url": url, "headers": dict(headers or {}), "body": dict(json or {})})
            return _FakeResp()

        async def aclose(self):
            self.is_closed = True

    monkeypatch.setattr(httpx, "AsyncClient", _FakeClient)
    adapter = OpenAICompatAdapter(
        {
            "base_url": "https://openrouter.ai/api/v1",
            "api_key_env": "OPENROUTER_API_KEY",
            "extra_headers": {
                "HTTP-Referer": "https://manyworld.local",
                "X-OpenRouter-Title": "Manyworld Living Civilization",
            },
            "request_defaults": {
                "stream": False,
                "temperature": 0.2,
                "reasoning": {"enabled": False},
            },
        }
    )
    try:
        res = asyncio.run(
            adapter.complete(
                "nvidia/nemotron-3.5-super-vl:free",
                [{"role": "user", "content": "hi"}],
                max_tokens=1600,
            )
        )
        assert res.text == '{"ok": true}'
        assert len(captured) == 1
        assert captured[0]["headers"]["HTTP-Referer"] == "https://manyworld.local"
        assert captured[0]["headers"]["X-OpenRouter-Title"] == "Manyworld Living Civilization"
        assert captured[0]["headers"]["Authorization"] == "Bearer test-openrouter-key"
        assert captured[0]["body"]["reasoning"] == {"enabled": False}
        assert captured[0]["body"]["response_format"] == {"type": "json_object"}
        assert captured[0]["body"]["max_tokens"] == 1600
    finally:
        adapter.close()


def test_openai_compat_adapter_fails_closed_on_openrouter_http200_errors(monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "test-openrouter-key")
    payloads: list[Any] = [
        {"error": {"code": 429, "message": "Provider temporarily rate-limited upstream"}},
        {"choices": []},
        {"choices": [{"finish_reason": "error", "message": {"content": ""}}]},
    ]
    idx = {"i": 0}

    class _FakeResp:
        status_code = 200
        headers: dict[str, str] = {}
        text = "{}"

        def raise_for_status(self):
            return None

        def json(self):
            val = payloads[idx["i"]]
            idx["i"] += 1
            return val

    class _FakeClient:
        is_closed = False

        def __init__(self, *args, **kwargs):
            pass

        async def post(self, url, headers=None, json=None):
            return _FakeResp()

        async def aclose(self):
            self.is_closed = True

    monkeypatch.setattr(httpx, "AsyncClient", _FakeClient)
    adapter = OpenAICompatAdapter(
        {
            "base_url": "https://openrouter.ai/api/v1",
            "api_key_env": "OPENROUTER_API_KEY",
        }
    )
    try:
        with pytest.raises(AdapterHTTPError) as exc1:
            asyncio.run(adapter.complete("openrouter/free", [{"role": "user", "content": "a"}]))
        assert exc1.value.status_code == 429
        assert exc1.value.rate_limited is True

        with pytest.raises(AdapterHTTPError) as exc2:
            asyncio.run(adapter.complete("openrouter/free", [{"role": "user", "content": "b"}]))
        assert exc2.value.status_code == 502

        with pytest.raises(AdapterHTTPError) as exc3:
            asyncio.run(adapter.complete("openrouter/free", [{"role": "user", "content": "c"}]))
        assert exc3.value.status_code == 502
    finally:
        adapter.close()


def test_openrouter_lane_429_falls_back_cleanly_to_alternate_free_lane(store, monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "test-openrouter-key")
    agent_id = store.insert(
        "agents",
        name="Ava",
        kind="citizen",
        occupation="worker",
        role="citizen",
        age=30,
        health="healthy",
        alive=1,
        model_tier="local",
        population_tier="core",
    )

    config = {
        "llm": {
            "concurrency": 4,
            "logical_deadline_s": 120,
            "provider_retries": 0,
            "providers": {
                "or_primary_lane": {
                    "kind": "openai_compat",
                    "base_url": "https://openrouter.ai/api/v1",
                    "api_key_env": "OPENROUTER_API_KEY",
                    "timeout_s": 30,
                },
                "or_backup_lane": {
                    "kind": "openai_compat",
                    "base_url": "https://openrouter.ai/api/v1",
                    "api_key_env": "OPENROUTER_API_KEY",
                    "timeout_s": 30,
                },
            },
            "default_route": {
                "provider": "or_backup_lane",
                "model": "nvidia/nemotron-3.5-super-vl:free",
            },
            "citizen_model_cohorts": [
                {
                    "name": "openrouter-free-auto",
                    "count": 1,
                    "primary": {"provider": "or_primary_lane", "model": "openrouter/free"},
                    "fallback": {
                        "provider": "or_backup_lane",
                        "model": "nvidia/nemotron-3.5-super-vl:free",
                    },
                }
            ],
            "pricing": {
                "openrouter/free": {"in": 0.0, "out": 0.0, "cache": 0.0},
                "nvidia/nemotron-3.5-super-vl:free": {"in": 0.0, "out": 0.0, "cache": 0.0},
            },
        }
    }

    gw = Gateway(store, config)
    try:
        async def _fail_429(*args, **kwargs):
            raise AdapterHTTPError(429, "https://openrouter.ai/api/v1", "upstream rate limited")

        async def _ok_backup(*args, **kwargs):
            from llm.adapter_base import AdapterResult

            return AdapterResult(
                text='{"text": "Hello from fallback", "rumor_bank": null}',
                in_tokens=20,
                out_tokens=12,
            )

        gw.adapters["or_primary_lane"].complete = _fail_429  # type: ignore[method-assign]
        gw.adapters["or_backup_lane"].complete = _ok_backup  # type: ignore[method-assign]

        resp = asyncio.run(
            gw.complete(
                LLMRequest(
                    role="citizen",
                    purpose="conversation",
                    system="Reply with JSON",
                    user="Say hi",
                    agent_id=agent_id,
                    tick=1,
                    max_tokens=256,
                ),
                schema_hint='{"text":"brief","rumor_bank":null}',
            )
        )
        assert resp.ok is True
        assert resp.provider == "or_backup_lane"
        assert resp.model == "nvidia/nemotron-3.5-super-vl:free"
        assert resp.cost_usd == 0.0
    finally:
        gw.close()


def test_primary_repair_429_falls_back_to_declared_fallback_lane(store, monkeypatch):
    """When primary exhausts tokens/returns invalid JSON and repair hits 429, use fallback lane."""
    monkeypatch.setenv("OPENROUTER_API_KEY", "test-openrouter-key")
    agent_id = store.insert(
        "agents",
        name="Maya",
        kind="citizen",
        occupation="worker",
        role="citizen",
        age=28,
        health="healthy",
        alive=1,
        model_tier="local",
        population_tier="core",
    )
    config = {
        "llm": {
            "concurrency": 4,
            "logical_deadline_s": 120,
            "provider_retries": 0,
            "providers": {
                "or_lfm3": {
                    "kind": "openai_compat",
                    "base_url": "https://openrouter.ai/api/v1",
                    "api_key_env": "OPENROUTER_API_KEY",
                    "timeout_s": 30,
                },
                "or_vl": {
                    "kind": "openai_compat",
                    "base_url": "https://openrouter.ai/api/v1",
                    "api_key_env": "OPENROUTER_API_KEY",
                    "timeout_s": 30,
                },
            },
            "default_route": {"provider": "or_vl", "model": "nvidia/nemotron-3.5-super-vl:free"},
            "citizen_model_cohorts": [
                {
                    "name": "lfm3-1.7b",
                    "count": 1,
                    "primary": {"provider": "or_lfm3", "model": "liquid/lfm-3-1.7b:free"},
                    "fallback": {"provider": "or_vl", "model": "nvidia/nemotron-3.5-super-vl:free"},
                }
            ],
            "pricing": {
                "liquid/lfm-3-1.7b:free": {"in": 0.0, "out": 0.0, "cache": 0.0},
                "nvidia/nemotron-3.5-super-vl:free": {"in": 0.0, "out": 0.0, "cache": 0.0},
            },
        }
    }
    gw = Gateway(store, config)
    try:
        from llm.adapter_base import AdapterResult

        calls = {"primary": 0}

        async def _primary_truncate_then_429(*args, **kwargs):
            calls["primary"] += 1
            if calls["primary"] == 1:
                return AdapterResult(text="", in_tokens=100, out_tokens=3200)
            raise AdapterHTTPError(429, "https://openrouter.ai/api/v1", "upstream rate limited")

        async def _backup_ok(*args, **kwargs):
            return AdapterResult(
                text='{"reasoning": "ok", "actions": [{"type": "do_nothing"}], "belief_updates": []}',
                in_tokens=100,
                out_tokens=30,
            )

        gw.adapters["or_lfm3"].complete = _primary_truncate_then_429  # type: ignore[method-assign]
        gw.adapters["or_vl"].complete = _backup_ok  # type: ignore[method-assign]

        resp = asyncio.run(
            gw.complete(
                LLMRequest(
                    role="citizen",
                    purpose="decision",
                    system="Reply with JSON",
                    user="Decide",
                    agent_id=agent_id,
                    tick=1,
                    max_tokens=3200,
                ),
                schema_hint='{"reasoning":"...","actions":[]}',
            )
        )
        assert resp.ok is True
        assert resp.provider == "or_vl"
        assert resp.model == "nvidia/nemotron-3.5-super-vl:free"
        assert resp.in_tokens == 200
        assert resp.out_tokens == 3230
        assert resp.cost_usd == 0.0
    finally:
        gw.close()


def test_openrouter_free_multi_profile_and_cli_presets_leave_venice_unchanged(monkeypatch):
    from arena.civilization_cli import build_founding_town_config

    monkeypatch.setenv("OPENROUTER_API_KEY", "test-openrouter-key")
    monkeypatch.setenv("VENICE_API_KEY", "test-venice-key")

    # 1. YAML profile runs all 6 verified free models with independent fallback lanes.
    yaml_cfg = load_config("runs/openrouter-free-multi.yaml")
    report_yaml = validate_llm_config(yaml_cfg, require_secrets=True)
    assert report_yaml["ready"] is True
    assert report_yaml["mode"] == "network"

    cohorts = yaml_cfg["llm"]["citizen_model_cohorts"]
    assert len(cohorts) == 6
    assert sum(int(c["count"]) for c in cohorts) == int(yaml_cfg["population"]["size"])
    cohort_models = tuple(c["primary"]["model"] for c in cohorts)
    assert cohort_models == EXPECTED_FREE_MODELS
    for cohort in cohorts:
        assert cohort["primary"]["provider"] != cohort["fallback"]["provider"]
        fb_provider = cohort["fallback"]["provider"]
        fb_timeout = float(yaml_cfg["llm"]["providers"][fb_provider]["timeout_s"])
        assert float(yaml_cfg["llm"]["logical_deadline_s"]) - fb_timeout >= 60.0
        assert yaml_cfg["llm"]["pricing"][cohort["primary"]["model"]] == {
            "in": 0.0,
            "out": 0.0,
            "cache": 0.0,
        }

    # Communication tuning: richer LLM conversations + non-canned LLM messages.
    assert int(yaml_cfg["budget"]["conversation_pairs"]) >= 6
    assert int(yaml_cfg["conversations"]["turns"]) >= 3
    assert yaml_cfg["communications"]["autonomous_scripted_enabled"] is False
    assert yaml_cfg["llm"]["background_flash_purposes"] == []
    assert int(yaml_cfg["llm"]["conversation_max_tokens"]) >= 2000

    # 2. CLI presets: openrouter (single) & openrouter-free (6 cohorts scaled to --citizens).
    single_cfg = build_founding_town_config(models="openrouter", citizens=24)
    assert single_cfg["llm"]["default_route"]["model"] == "nvidia/nemotron-3.5-super-vl:free"
    assert validate_llm_config(single_cfg, require_secrets=True)["ready"] is True

    multi_cli = build_founding_town_config(models="openrouter-free", citizens=24)
    cli_cohorts = multi_cli["llm"]["citizen_model_cohorts"]
    assert len(cli_cohorts) == 6
    assert [int(c["count"]) for c in cli_cohorts] == [4, 4, 4, 4, 4, 4]
    assert tuple(c["primary"]["model"] for c in cli_cohorts) == EXPECTED_FREE_MODELS
    assert validate_llm_config(multi_cli, require_secrets=True)["ready"] is True

    # 3. Venice DeepSeek profile & preset remain completely untouched.
    venice_yaml = load_config("runs/venice-deepseek-uncensored.yaml")
    assert venice_yaml["llm"]["default_route"] == {
        "provider": "venice",
        "model": "deepseek-v4-1-flash-uncensored",
    }
    assert venice_yaml["llm"]["providers"]["venice"]["base_url"] == "https://api.venice.ai/api/v1"
    venice_cli = build_founding_town_config(models="venice")
    assert venice_cli["llm"]["default_route"] == {
        "provider": "venice",
        "model": "deepseek-v4-1-flash-uncensored",
    }
    assert validate_llm_config(venice_yaml, require_secrets=True)["ready"] is True
    assert validate_llm_config(venice_cli, require_secrets=True)["ready"] is True


def test_openrouter_6_model_local_end_to_end_conversations_and_overview(tmp_path, monkeypatch):
    """End-to-end local test: 6 OpenRouter cohorts converse via LLM and expose cohort telemetry."""
    from arena.civilization_cli import build_founding_town_config, summarize_world_state
    from server.living_civ_api import _sanitize_hosted_overview
    from server.living_civ_citizen import build_citizen_biography, build_civilization_pulse
    from server.living_civ_overview import build_civilization_overview
    from world.bootstrap import open_run

    monkeypatch.setenv("OPENROUTER_API_KEY", "test-openrouter-key")
    seen_models: list[str] = []
    seen_lock = threading.Lock()

    class _StubOpenRouterHandler(BaseHTTPRequestHandler):
        def log_message(self, format, *args):
            return

        def do_GET(self):
            if self.path.endswith("/models"):
                payload = {"data": [{"id": mid} for mid in EXPECTED_FREE_MODELS]}
                raw = json.dumps(payload).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)
                return
            self.send_response(404)
            self.end_headers()

        def do_POST(self):
            length = int(self.headers.get("Content-Length", "0"))
            body = json.loads(self.rfile.read(length).decode("utf-8"))
            model = str(body.get("model", ""))
            with seen_lock:
                seen_models.append(model)
            messages = body.get("messages") or []
            sys_prompt = str((messages[0] if messages else {}).get("content", ""))
            user_prompt = str((messages[-1] if messages else {}).get("content", ""))

            if "rumor_bank" in sys_prompt:
                try:
                    ctx = json.loads(user_prompt)
                except Exception:
                    ctx = {}
                partner = str(ctx.get("partner_name") or "neighbor")
                turn_idx = int(ctx.get("turn_index") or 0)
                speaker_id = int(ctx.get("speaker_id") or 0)
                reply = {
                    "text": (
                        f"{partner}, checking in on local work and prices during turn "
                        f"{turn_idx + 1} from speaker {speaker_id}."
                    ),
                    "rumor_bank": None,
                }
            elif "headline" in sys_prompt.lower() or "article" in sys_prompt.lower():
                reply = {
                    "headline": "Foundersburg daily briefing",
                    "body": "Local markets and residents remained active today.",
                    "summary": "Steady trade across districts.",
                }
            elif "summary" in sys_prompt.lower() and "importance" in sys_prompt.lower():
                reply = {"summary": "Reviewed daily community activity.", "importance": 1.0}
            elif "persona" in sys_prompt.lower() or "biography" in sys_prompt.lower():
                reply = {"bio": "Active Foundersburg resident.", "traits": ["practical"]}
            else:
                reply = {
                    "reasoning": "Sharing a brief public community update.",
                    "actions": [{"type": "say_public", "text": f"Hello Foundersburg from {model}!"}],
                    "belief_updates": [],
                }

            payload = {
                "id": "gen-stub",
                "model": model,
                "choices": [
                    {
                        "index": 0,
                        "finish_reason": "stop",
                        "message": {"role": "assistant", "content": json.dumps(reply)},
                    }
                ],
                "usage": {"prompt_tokens": 40, "completion_tokens": 24, "cost": 0.0},
            }
            raw = json.dumps(payload).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

    server = ThreadingHTTPServer(("127.0.0.1", 0), _StubOpenRouterHandler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        cfg = build_founding_town_config(
            "runs/openrouter-free-multi.yaml",
            citizens=24,
            models="openrouter-free",
            openrouter_url=f"http://127.0.0.1:{port}/api/v1",
            seed=42,
        )
        cfg["behavior"] = {**cfg.get("behavior", {}), "act_every": 1, "institutional_act_every": 1}
        cfg["budget"] = {**cfg.get("budget", {}), "conversation_pairs": 6}
        cfg["conversations"] = {**cfg.get("conversations", {}), "turns": 3}
        cfg["llm"]["max_requests_per_minute"] = None

        store, world, _run_id = open_run(cfg, None, None, data_dir=tmp_path)
        try:
            asyncio.run(world.run(max_ticks=2))
            summary = summarize_world_state(store, world.economy, gateway=world.gateway)
            assert summary["ledger_reconciled"] is True
            assert summary["grand_sum_cents"] == 0
            assert len(summary["model_cohorts"]) == 6

            served_rows = store.query(
                "SELECT model, COUNT(*) AS calls, COALESCE(SUM(cost_usd), 0) AS spend "
                "FROM llm_calls WHERE provider <> 'scripted' GROUP BY model"
            )
            served_models = {str(r["model"]) for r in served_rows}
            assert set(EXPECTED_FREE_MODELS).issubset(served_models)
            assert sum(float(r["spend"]) for r in served_rows) == pytest.approx(0.0)

            conv_calls = int(
                store.scalar(
                    "SELECT COUNT(*) FROM llm_calls WHERE purpose='conversation'", default=0
                )
            )
            assert conv_calls >= 6
            conv_count = int(store.scalar("SELECT COUNT(*) FROM conversations", default=0))
            assert conv_count >= 2

            overview = build_civilization_overview(world)
            assert len(overview["model_cohorts"]) == 6
            cohort_names = [row["name"] for row in overview["model_cohorts"]]
            assert len(set(cohort_names)) == 6
            assert all(c.get("assigned_model") in EXPECTED_FREE_MODELS for c in overview["citizens"])
            assert all(c.get("model_cohort") in set(cohort_names) for c in overview["citizens"])
            assert sum(row["citizens_living"] for row in overview["model_cohorts"]) == len(
                overview["citizens"]
            )
            assert overview["active_conversations"]
            assert all(
                turn.get("model") in EXPECTED_FREE_MODELS
                for conv in overview["active_conversations"]
                for turn in conv.get("turns", [])
            )
            pulse = build_civilization_pulse(world)
            assert pulse["communications"]
            assert all(
                turn.get("model") in EXPECTED_FREE_MODELS
                and turn.get("cohort") in set(cohort_names)
                for conv in pulse["communications"]
                for turn in conv.get("turns", [])
            )
            assert all(
                part.get("cohort") in set(cohort_names)
                for conv in pulse["communications"]
                for part in conv.get("participants", [])
            )
            first_cit_id = int(overview["citizens"][0]["id"])
            bio = build_citizen_biography(world, first_cit_id)
            assert bio["profile"]["assigned_model"] in EXPECTED_FREE_MODELS
            assert bio["profile"]["model_cohort"]
            assert any(
                p.get("id") == "openrouter-free-multi" for p in overview["meta"]["presets"]
            )
            inkling_preset = next(
                (p for p in overview["meta"]["presets"] if p.get("id") == "local-inkling-360d"),
                None,
            )
            assert inkling_preset is not None
            assert inkling_preset["models"] == ["inkling-2-mini:latest"]

            assert overview["universities"]
            assert overview["universities"][0]["name"] == "Foundersburg University"
            assert overview["universities"][0].get("operator_name")
            assert len(overview.get("banks") or []) >= 2
            assert all(
                b.get("name") and b.get("status") for b in overview["banks"]
            )

            from world.narrative_director import build_season_broadcast

            broadcast = build_season_broadcast(store, include_citizen_standings=True)
            assert broadcast["citizen_standings"]
            assert all(
                row.get("model_cohort") in set(cohort_names)
                and row.get("assigned_model") in EXPECTED_FREE_MODELS
                for row in broadcast["citizen_standings"]
            )

            small_overview = {
                **overview,
                "model_cohorts": [
                    {**overview["model_cohorts"][0], "citizens_living": 2},
                    {**overview["model_cohorts"][1], "citizens_living": 4},
                ],
            }
            hosted = _sanitize_hosted_overview(small_overview)
            assert hosted["model_cohorts"][0]["avg_net_worth_cents"] is None
            assert hosted["model_cohorts"][1]["avg_net_worth_cents"] is not None
        finally:
            world.close()
    finally:
        server.shutdown()
        server.server_close()


def test_raise_http_error_extracts_openrouter_x_ratelimit_reset_metadata():
    import time as _time
    from llm.adapter_base import _raise_http_error

    reset_ms = int((_time.time() + 12.0) * 1000)

    class _Fake429Resp:
        status_code = 429
        headers: dict[str, str] = {}
        text = json.dumps(
            {
                "error": {
                    "code": 429,
                    "message": "Rate limit exceeded: free-models-per-min.",
                    "metadata": {
                        "headers": {
                            "X-RateLimit-Limit": "20",
                            "X-RateLimit-Remaining": "0",
                            "X-RateLimit-Reset": str(reset_ms),
                        }
                    },
                }
            }
        )

    with pytest.raises(AdapterHTTPError) as exc_info:
        _raise_http_error(_Fake429Resp(), "https://openrouter.ai/api/v1", RuntimeError("429"))
    assert exc_info.value.rate_limited is True
    assert exc_info.value.retry_after_s is not None
    assert 9.0 <= exc_info.value.retry_after_s <= 15.0

    # Also handles X-RateLimit-Reset directly in HTTP response headers.
    class _FakeHeaderResetResp:
        status_code = 429
        headers = {"X-RateLimit-Reset": str(reset_ms)}
        text = "rate limited"

    with pytest.raises(AdapterHTTPError) as exc_hdr:
        _raise_http_error(
            _FakeHeaderResetResp(), "https://openrouter.ai/api/v1", RuntimeError("429")
        )
    assert exc_hdr.value.retry_after_s is not None
    assert 9.0 <= exc_hdr.value.retry_after_s <= 15.0


def test_gateway_waits_for_short_rate_limit_cooldown_on_last_target_instead_of_pausing(
    store, monkeypatch
):
    from llm.adapter_base import AdapterResult
    from llm.gateway import ProviderUnavailable

    monkeypatch.setenv("OPENROUTER_API_KEY", "test-openrouter-key")
    agent_id = store.insert(
        "agents",
        name="Nora",
        kind="citizen",
        occupation="worker",
        role="citizen",
        age=29,
        health="healthy",
        alive=1,
        model_tier="local",
        population_tier="core",
    )
    config = {
        "llm": {
            "concurrency": 4,
            "logical_deadline_s": 30,
            "provider_retries": 0,
            "rate_limit_backoff_s": [0.05],
            "providers": {
                "or_primary": {
                    "kind": "openai_compat",
                    "base_url": "https://openrouter.ai/api/v1",
                    "api_key_env": "OPENROUTER_API_KEY",
                    "timeout_s": 10,
                },
                "or_fallback": {
                    "kind": "openai_compat",
                    "base_url": "https://openrouter.ai/api/v1",
                    "api_key_env": "OPENROUTER_API_KEY",
                    "timeout_s": 10,
                },
            },
            "default_route": {
                "provider": "or_fallback",
                "model": "nvidia/nemotron-3.5-super-vl:free",
            },
            "citizen_model_cohorts": [
                {
                    "name": "openrouter-free-auto",
                    "count": 1,
                    "primary": {"provider": "or_primary", "model": "openrouter/free"},
                    "fallback": {
                        "provider": "or_fallback",
                        "model": "nvidia/nemotron-3.5-super-vl:free",
                    },
                }
            ],
            "pricing": {
                "openrouter/free": {"in": 0.0, "out": 0.0, "cache": 0.0},
                "nvidia/nemotron-3.5-super-vl:free": {"in": 0.0, "out": 0.0, "cache": 0.0},
            },
        }
    }
    gw = Gateway(store, config)
    try:
        fb_calls = {"n": 0}

        async def _primary_429(*args, **kwargs):
            raise AdapterHTTPError(
                429, "https://openrouter.ai/api/v1", "free-models-per-min", retry_after_s=0.05
            )

        async def _fallback_429_then_ok(*args, **kwargs):
            fb_calls["n"] += 1
            if fb_calls["n"] == 1:
                raise AdapterHTTPError(
                    429,
                    "https://openrouter.ai/api/v1",
                    "free-models-per-min",
                    retry_after_s=0.05,
                )
            return AdapterResult(
                text='{"text": "Recovered after cooldown", "rumor_bank": null}',
                in_tokens=20,
                out_tokens=10,
            )

        gw.adapters["or_primary"].complete = _primary_429  # type: ignore[method-assign]
        gw.adapters["or_fallback"].complete = _fallback_429_then_ok  # type: ignore[method-assign]

        resp = asyncio.run(
            gw.complete(
                LLMRequest(
                    role="citizen",
                    purpose="conversation",
                    system="Reply JSON",
                    user="Hi",
                    agent_id=agent_id,
                    tick=1,
                    max_tokens=256,
                ),
                schema_hint='{"text":"brief","rumor_bank":null}',
            )
        )
        assert resp.ok is True
        assert resp.provider == "or_fallback"
        assert fb_calls["n"] == 2

        # Daily-quota-sized retry_after_s must fail fast instead of hanging.
        async def _fallback_daily_429(*args, **kwargs):
            raise AdapterHTTPError(
                429,
                "https://openrouter.ai/api/v1",
                "Rate limit exceeded: free-models-per-day.",
                retry_after_s=3600.0,
            )

        gw.adapters["or_fallback"].complete = _fallback_daily_429  # type: ignore[method-assign]
        with pytest.raises(ProviderUnavailable):
            asyncio.run(
                gw.complete(
                    LLMRequest(
                        role="citizen",
                        purpose="conversation",
                        system="Reply JSON",
                        user="Hi again",
                        agent_id=agent_id,
                        tick=2,
                        max_tokens=256,
                    ),
                    schema_hint='{"text":"brief","rumor_bank":null}',
                )
            )
    finally:
        gw.close()


def test_gateway_max_requests_per_minute_paces_concurrent_dispatches(store, monkeypatch):
    import time as _time
    from llm.adapter_base import AdapterResult

    monkeypatch.setenv("OPENROUTER_API_KEY", "test-openrouter-key")

    # Readiness validation rejects invalid max_requests_per_minute values.
    for bad_rpm in (0, -10, True, "fast"):
        bad_report = validate_llm_config(
            {
                "llm": {
                    "max_requests_per_minute": bad_rpm,
                    "default_route": {"provider": "scripted", "model": "scripted"},
                }
            },
            require_secrets=False,
            raise_on_error=False,
        )
        assert bad_report["ready"] is False
        assert any("max_requests_per_minute" in err for err in bad_report["errors"])

    config = {
        "llm": {
            "concurrency": 4,
            "max_in_flight": 4,
            "max_requests_per_minute": 600,  # 0.1s minimum interval between dispatches
            "logical_deadline_s": 30,
            "provider_retries": 0,
            "providers": {
                "or_fast": {
                    "kind": "openai_compat",
                    "base_url": "https://openrouter.ai/api/v1",
                    "api_key_env": "OPENROUTER_API_KEY",
                    "timeout_s": 10,
                }
            },
            "default_route": {
                "provider": "or_fast",
                "model": "nvidia/nemotron-3.5-super-vl:free",
            },
            "tier_routes": {
                "local": {
                    "primary": {
                        "provider": "or_fast",
                        "model": "nvidia/nemotron-3.5-super-vl:free",
                    }
                },
                "flash": {
                    "primary": {
                        "provider": "or_fast",
                        "model": "nvidia/nemotron-3.5-super-vl:free",
                    }
                },
            },
            "pricing": {
                "nvidia/nemotron-3.5-super-vl:free": {"in": 0.0, "out": 0.0, "cache": 0.0},
            },
        }
    }
    gw = Gateway(store, config)
    try:
        timestamps: list[float] = []

        async def _record_dispatch(*args, **kwargs):
            timestamps.append(_time.monotonic())
            return AdapterResult(
                text='{"reasoning": "ok", "actions": [{"type": "do_nothing"}]}',
                in_tokens=10,
                out_tokens=10,
            )

        gw.adapters["or_fast"].complete = _record_dispatch  # type: ignore[method-assign]

        async def _run_three():
            reqs = [
                LLMRequest(
                    role="citizen",
                    purpose="decision",
                    system="JSON",
                    user=f"turn {idx}",
                    tick=idx + 1,
                    max_tokens=128,
                )
                for idx in range(3)
            ]
            return await asyncio.gather(*(gw.complete(req) for req in reqs))

        results = asyncio.run(_run_three())
        assert all(r.ok for r in results)
        assert len(timestamps) == 3
        timestamps.sort()
        assert timestamps[2] - timestamps[0] >= 0.16
    finally:
        gw.close()


def test_openrouter_free_multi_profile_enables_rpm_pacing_and_reasoning_timeouts(monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "test-openrouter-key")
    yaml_cfg = load_config("runs/openrouter-free-multi.yaml")
    llm = yaml_cfg["llm"]
    rpm = llm.get("max_requests_per_minute")
    assert rpm is not None and 1 <= float(rpm) <= 20
    assert float(llm["logical_deadline_s"]) >= 180
    for slow_provider in ("openrouter_flint", "openrouter_lfm3", "openrouter_free_auto"):
        assert float(llm["providers"][slow_provider]["timeout_s"]) >= 40
    assert validate_llm_config(yaml_cfg, require_secrets=True)["ready"] is True


def test_classify_article_beat_avoids_education_false_positive_on_major_bill():
    from engine.journalism import classify_article_beat

    assert (
        classify_article_beat(
            "House Unveils AI Market Interoperability Act, Threatening Tech Giants with New Acquisition Disclosure and Competition Crackdown",
            "A new bill introduced in the House would address major market concentration and require acquisition disclosure.",
        )
        == "politics"
    )
    assert (
        classify_article_beat(
            "Gita Diaz Discloses Meeting in Support of Bill 1",
            "Lobbyist Gita Diaz disclosed a meeting activity supporting Bill 1.",
        )
        == "politics"
    )
    assert (
        classify_article_beat(
            "Foundersburg University Awards Finance Degrees to Three Graduates",
            "Students completed the finance major curriculum and received scholarships.",
        )
        == "education"
    )
    assert (
        classify_article_beat(
            "Court Delivers Verdict in Wage Claim Lawsuit",
            "The judge ruled for the claimant in the trial.",
        )
        == "courts"
    )
    assert (
        classify_article_beat(
            "General Hospital Expands Medical Clinic Capacity",
            "Doctors reported improved patient health outcomes.",
        )
        == "health"
    )
    assert (
        classify_article_beat(
            "Stock Exchange Trading Volume Surges After IPO",
            "Share prices rallied across listed equities.",
        )
        == "markets"
    )
    assert (
        classify_article_beat(
            "City Charters New Transit Corridor and Housing Ring",
            "Construction began on new residential parcels.",
        )
        == "urban"
    )
    assert (
        classify_article_beat(
            "Quiet Day Across Local Shops",
            "Merchants restocked daily staples.",
        )
        == "economy"
    )
