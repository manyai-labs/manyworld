"""Regression tests for Track E second-ring privacy, security, and integrity fixes."""
from __future__ import annotations

import asyncio
import json
import logging
from pathlib import Path
import sys
import pytest

from causal import CausalLinkService
from communications.policy import CommunicationPolicy, MessageField, Principal
from engine.store import Store
from reports.generate import generate_report
from reports.scale_economic_health import _manifest_evidence
from research.export_bundle import export_bundle, validate_bundle
from research.hashing import HashContractError, VALID_HASH_CONTRACT_IDS, load_hash_contract
from server.projections.branch_diff import _safe_event_summary
from server.projections.causal import build_causal_projection
from server.projections.city_activity import build_city_activity
from server.projections.decisions import build_decision_workspace, observer_event_payload
from server.projections.events import build_events
from server.projections.search import build_search
from server.projections.workspaces import build_experiments_workspace, build_politics_law_workspace
from tests.conftest import make_agent, make_bank


def test_branch_diff_redacts_private_education_housing_bank_and_read_context(economy):
    store = economy.store
    policy = CommunicationPolicy(store)
    principal = Principal("observer:ordinary")
    bank_id = make_bank(economy)
    agent_id, _ = make_agent(economy, bank_id, name="Alice", cash=10_000)

    ev_ctx_id = store.log_event(
        2, "communication_read_context", {"agent_id": agent_id, "message_id": 999},
        subject_type="agent", subject_id=agent_id,
    )
    row_ctx = store.query_one("SELECT * FROM events WHERE id=?", (ev_ctx_id,))
    s_ctx = _safe_event_summary(row_ctx, policy, principal, 2)
    assert s_ctx is not None
    assert s_ctx["kind"] == "private_communication_redacted"
    assert s_ctx["redacted"] is True
    assert s_ctx["subject_id"] is None
    assert s_ctx["details"] == {}

    ev_non_comm_msg = store.log_event(
        2, "custom_note", {"message_id": 999, "agent_id": agent_id},
        subject_type="agent", subject_id=agent_id,
    )
    s_non_comm = _safe_event_summary(
        store.query_one("SELECT * FROM events WHERE id=?", (ev_non_comm_msg,)),
        policy, principal, 2,
    )
    assert s_non_comm is not None
    assert s_non_comm["kind"] == "private_communication_redacted"
    assert s_non_comm["subject_id"] is None

    ev_edu = store.log_event(
        2, "education_application", {"agent_id": agent_id, "student_id": agent_id, "amount_cents": 500},
        subject_type="agent", subject_id=agent_id,
    )
    s_edu = _safe_event_summary(
        store.query_one("SELECT * FROM events WHERE id=?", (ev_edu,)),
        policy, principal, 2,
    )
    assert s_edu is not None
    assert s_edu["kind"] == "private_event_redacted"
    assert s_edu["subject_id"] is None
    assert s_edu["redacted"] is True
    assert "agent_id" not in s_edu["details"]

    ev_housing = store.log_event(
        2, "external_action_rejected",
        {"action_type": "rent_construction_home", "agent_id": agent_id, "reason": "bad_lease"},
        subject_type="agent", subject_id=agent_id,
    )
    s_housing = _safe_event_summary(
        store.query_one("SELECT * FROM events WHERE id=?", (ev_housing,)),
        policy, principal, 2,
    )
    assert s_housing is not None
    assert s_housing["kind"] == "private_event_redacted"
    assert s_housing["subject_id"] is None
    assert s_housing["redacted"] is True

    ev_bank = store.log_event(
        2, "bank_underwriting",
        {"bank_id": bank_id, "regime": "capital_supplemented", "reason": "approved",
         "amount_cents": 10_000, "agent_id": agent_id},
        subject_type="agent", subject_id=agent_id,
    )
    s_bank = _safe_event_summary(
        store.query_one("SELECT * FROM events WHERE id=?", (ev_bank,)),
        policy, principal, 2,
    )
    assert s_bank is not None
    assert s_bank["redacted"] is True
    assert s_bank["subject_id"] is None
    assert "amount_cents" not in s_bank["details"]
    assert "agent_id" not in s_bank["details"]


def test_search_event_group_hides_private_education_housing_and_bank_subjects(economy):
    store = economy.store
    principal = Principal("observer:ordinary")
    secret_agent_id = 777123
    store.log_event(
        2, "education_application", {"student_id": secret_agent_id},
        subject_type="agent", subject_id=secret_agent_id,
    )
    store.log_event(
        2, "external_action_executed", {"action_type": "rent_construction_home"},
        subject_type="agent", subject_id=secret_agent_id,
    )
    store.log_event(
        2, "action_rejected",
        {"action": {"type": "apply_loan", "cash_collateral_cents": 500}},
        subject_type="agent", subject_id=secret_agent_id,
    )
    store.commit()

    by_id = build_search(store, principal, query=str(secret_agent_id), as_of_tick=2)
    by_id_events = next(g for g in by_id["groups"] if g["kind"] == "event")["items"]
    assert by_id_events == []

    by_kind = build_search(store, principal, query="education_application", as_of_tick=2)
    items = next(g for g in by_kind["groups"] if g["kind"] == "event")["items"]
    assert len(items) == 1
    assert str(secret_agent_id) not in items[0]["sublabel"]
    assert "subject withheld" in items[0]["sublabel"]


def test_workspaces_redact_withheld_legal_matters_and_counterfactual_causal_trace(economy):
    store = economy.store
    cfg = json.loads(store.get_meta()["config_json"])
    cfg["engine_semantics_version"] = 20
    store.set_meta(tick=5, config_json=json.dumps(cfg))
    bank_id = make_bank(economy)
    periph_id, _ = make_agent(economy, bank_id, name="PeripheryPerson", population_tier="periphery", cash=5_000)
    core_id, _ = make_agent(economy, bank_id, name="CorePerson", population_tier="core", cash=5_000)

    store.insert(
        "legal_matters",
        matter_type="contract_dispute",
        venue="civil_court",
        claimant_type="agent",
        claimant_id=periph_id,
        respondent_type="agent",
        respondent_id=core_id,
        contract_id=99,
        claim_type="secret_claim_canary",
        filed_tick=2,
        response_due_tick=4,
        resolved_tick=None,
        requested_remedy_json=json.dumps({"damages_cents": 99999, "note": "secret_remedy_canary"}),
        settlement_json=json.dumps({"agreed_tick": 2, "note": "secret_settlement_canary"}),
        metadata_json=json.dumps({"private_meta": "secret_meta_canary"}),
    )
    ev_id = store.log_event(2, "seed", {}, importance=0.1)
    thread_id = store.insert(
        "comm_threads", created_tick=2, created_by_agent_id=core_id,
        subject="SEALED-SUBJ", status="open", root_event_id=ev_id,
    )
    msg_id = store.insert(
        "comm_messages", thread_id=thread_id, sender_agent_id=core_id,
        created_tick=2, deliver_at_tick=3, visibility="participants",
        body_text="SEALED-BODY-CANARY", created_event_id=ev_id, status="delivered",
    )
    exp_id = store.insert(
        "counterfactual_experiments",
        experiment_key="exp-1",
        scenario_key="base",
        created_at="2026-01-01T00:00:00Z",
        checkpoint_hash="abc",
        paired_seeds_json="[1]",
        treatment_variables_json="{}",
        status="completed",
    )
    store.insert(
        "counterfactual_results",
        experiment_id=exp_id,
        arm="treatment",
        seed=1,
        run_id="run-1",
        replay_hash="hash-1",
        metrics_json=json.dumps({"gdp": 100}),
        causal_trace_json=json.dumps({
            "root": {"kind": "message", "id": msg_id, "content": "ROOT-SEALED-CANARY"},
            "source": {"kind": "memory", "id": 1, "excerpt": "SOURCE-MEM-CANARY"},
            "nodes": [
                {"kind": "message", "id": msg_id, "body": "SEALED-BODY-CANARY"},
                {"kind": "memory", "id": 1, "text": "PRIVATE-MEM-CANARY"},
                {"kind": "event", "id": ev_id, "label": "public_event", "rationale": "SECRET-RATIONALE"},
            ],
            "note": {"message_id": msg_id, "secret": "TOP-SECRET"},
            "bool_msg": {"message_id": True, "Content": "BOOL-BYPASS-CANARY"},
        }),
    )
    store.commit()

    pol = build_politics_law_workspace(store, as_of_tick=5)
    matter = pol["matters"][0]
    assert matter["monetary_relief"]["visibility"] == "withheld"
    assert matter["requested_remedy"] is None
    assert matter["settlement"] is None
    assert matter["metadata"] == {}
    assert matter["contract_id"] is None
    assert matter["claim_type"] is None
    dumped_pol = json.dumps(matter)
    for canary in ("secret_claim_canary", "secret_remedy_canary", "secret_settlement_canary", "secret_meta_canary"):
        assert canary not in dumped_pol

    exp = build_experiments_workspace(store, as_of_tick=5)
    trace = exp["results"][0]["causal_trace"]
    dumped_exp = json.dumps(trace)
    for canary in (
        "ROOT-SEALED-CANARY", "SOURCE-MEM-CANARY", "SEALED-BODY-CANARY",
        "PRIVATE-MEM-CANARY", "SECRET-RATIONALE", "TOP-SECRET", "BOOL-BYPASS-CANARY",
    ):
        assert canary not in dumped_exp
    assert [n["kind"] for n in trace["nodes"]] == ["event"]
    assert trace["root"] == {"visibility": "redacted"}
    assert trace["source"] == {"visibility": "redacted"}
    assert trace["note"] == {"visibility": "redacted"}
    assert trace["bool_msg"] == {"visibility": "redacted"}


def test_causal_projection_blanks_private_action_actor_and_sanitizes_edges(economy):
    store = economy.store
    bank_id = make_bank(economy)
    actor_id, _ = make_agent(economy, bank_id, name="StudentA", cash=5_000)

    ev_pub = store.log_event(2, "seed_public", {}, importance=0.5)
    prop_id = store.insert(
        "action_proposals",
        tick=2,
        actor_id=actor_id,
        action_type="enroll_education",
        payload_json=json.dumps({"student_id": actor_id, "program_id": 1}),
        validation_status="executed",
        result_json=json.dumps({"ok": True, "enrollment_id": 44}),
    )
    thread_id = store.insert(
        "comm_threads", created_tick=2, created_by_agent_id=actor_id,
        subject="PRIVATE-EDGE-SUBJ", status="open", root_event_id=ev_pub,
    )
    sealed_msg_id = store.insert(
        "comm_messages", thread_id=thread_id, sender_agent_id=actor_id,
        created_tick=2, deliver_at_tick=3, visibility="participants",
        body_text="PRIVATE-EDGE-BODY", created_event_id=ev_pub, status="delivered",
    )
    links = CausalLinkService(store)
    links.create(
        "action_proposal", prop_id,
        "event", ev_pub,
        "triggered", "engine",
        created_tick=2,
        provenance={
            "action_type": "enroll_education",
            "actor_id": actor_id,
            "student_id": actor_id,
            "action_result": {"ok": True, "enrollment_id": 44},
            "rationale": "SECRET-EDGE-RATIONALE",
            "items": [{"message_id": sealed_msg_id, "content": "LIST-EDGE-SECRET"}],
            "actions": [{"type": "enroll_education", "student_id": actor_id}],
        },
        evidence={"message_id": sealed_msg_id, "body_text": "PRIVATE-EDGE-BODY"},
    )
    store.commit()

    proj = build_causal_projection(
        store, Principal("observer:ordinary"), "event", ev_pub, as_of_tick=3, depth=2
    )
    prop_rows = [r for r in proj["semantic_rows"] if r["kind"] == "action_proposal"]
    assert len(prop_rows) == 1
    assert prop_rows[0]["actor_id"] is None
    assert prop_rows[0]["result"]["visibility"] == "private_education"

    assert len(proj["edges"]) == 1
    edge = proj["edges"][0]
    assert "actor_id" not in edge["provenance"]
    assert "student_id" not in edge["provenance"]
    assert "rationale" not in edge["provenance"]
    assert edge["provenance"]["items"] == [{"visibility": "redacted"}]
    assert "student_id" not in edge["provenance"]["actions"][0]
    assert edge["provenance"]["action_result"]["visibility"] == "private_education"
    assert edge["evidence"] == {"visibility": "redacted"}


def test_decisions_events_and_city_activity_redact_all_action_lifecycle_kinds(economy):
    store = economy.store
    bank_id = make_bank(economy)
    agent_id, _ = make_agent(economy, bank_id, name="PrivateLearner", cash=5_000)

    ev_exec = store.log_event(
        2, "participant_action_executed",
        {"action_type": "enroll_education", "agent_id": agent_id, "student_id": agent_id},
        subject_type="agent", subject_id=agent_id,
    )
    ev_ext_rej = store.log_event(
        2, "external_action_rejected",
        {"action": {"type": "apply_loan", "cash_collateral_cents": 2500}, "agent_id": agent_id},
        subject_type="agent", subject_id=agent_id,
    )
    store.log_event(
        2, "typed_decision",
        {
            "selected_candidate": 0,
            "candidates": [{"id": 0, "actions": [{"type": "enroll_education", "student_id": agent_id}]}],
            "calls": [],
            "outcomes": [{"ok": True}],
        },
        subject_type="agent", subject_id=agent_id,
    )
    store.commit()

    assert observer_event_payload(
        "participant_action_executed", {"action_type": "enroll_education", "student_id": agent_id}
    ) == {"action": {"type": "enroll_education"}, "visibility": "private_education"}

    events = build_events(store, as_of_tick=2)["items"]
    by_id = {e["id"]: e for e in events}
    assert by_id[ev_exec]["subject_id"] is None
    assert by_id[ev_exec]["payload"]["visibility"] == "private_education"
    assert by_id[ev_ext_rej]["subject_id"] is None
    assert by_id[ev_ext_rej]["payload"]["visibility"] == "private_bank_funding"

    ws = build_decision_workspace(store, as_of_tick=2)
    assert ws["items"][0]["agent_id"] is None
    assert "enroll_education" not in ws["items"][0]["action_types"]

    activity = build_city_activity(store, as_of_tick=2)
    for item in activity["items"]:
        if item["id"] in {ev_exec, ev_ext_rej}:
            assert item["actors"] == []
            assert "PrivateLearner" not in item["title"]


def test_communication_policy_rejects_bool_lag_undeliverable_unseal_and_checks_all_fields(
    economy, caplog
):
    store = economy.store
    bank_id = make_bank(economy)
    sender_id, _ = make_agent(economy, bank_id, name="Sender", cash=5_000)
    recip_dead_id, _ = make_agent(economy, bank_id, name="RecipDead", cash=5_000)
    recip_live_id, _ = make_agent(economy, bank_id, name="RecipLive", cash=5_000)
    ev_id = store.log_event(1, "seed", {}, importance=0.1)
    thread_id = store.insert(
        "comm_threads", created_tick=1, created_by_agent_id=sender_id,
        subject="UNDELIVERABLE-SUBJ", status="open", root_event_id=ev_id,
    )
    msg_id = store.insert(
        "comm_messages", thread_id=thread_id, sender_agent_id=sender_id,
        created_tick=1, deliver_at_tick=2, visibility="participants",
        body_text="UNDELIVERABLE-BODY", created_event_id=ev_id, status="undeliverable",
    )
    store.insert(
        "comm_audiences", message_id=msg_id, audience_key=f"agent:{recip_dead_id}",
        audience_kind="agent", audience_agent_id=recip_dead_id,
        resolved_tick=2, resolution_status="undeliverable", resolved_recipient_count=0,
    )
    deliv_thread = store.insert(
        "comm_threads", created_tick=1, created_by_agent_id=sender_id,
        subject="DELIVERED-SUBJ", status="open", root_event_id=ev_id,
    )
    deliv_msg = store.insert(
        "comm_messages", thread_id=deliv_thread, sender_agent_id=sender_id,
        created_tick=1, deliver_at_tick=2, visibility="participants",
        body_text="DELIVERED-BODY", created_event_id=ev_id, status="delivered",
    )
    store.insert(
        "comm_audiences", message_id=deliv_msg, audience_key=f"agent:{recip_live_id}",
        audience_kind="agent", audience_agent_id=recip_live_id,
        resolved_tick=2, resolution_status="delivered", resolved_recipient_count=1,
    )
    store.commit()

    policy = CommunicationPolicy(store)
    obs_lag1 = Principal("observer:ordinary", unseal_lag_ticks=1)
    assert policy.can_read_field(obs_lag1, msg_id, MessageField.BODY, 10).allowed is False
    assert policy.can_read_field(obs_lag1, deliv_msg, MessageField.BODY, 10).allowed is True

    obs_bool = Principal("observer:ordinary", unseal_lag_ticks=True)  # type: ignore[arg-type]
    assert policy.can_read_field(obs_bool, deliv_msg, MessageField.BODY, 10).allowed is False

    def existence_only_audit(_principal, _mid, field, _tick):
        return field is MessageField.EXISTENCE

    scoped_policy = CommunicationPolicy(store, truth_audit=existence_only_audit)
    truth_principal = Principal("operator:audit", operator_truth=True)
    assert scoped_policy.authorized_message(
        truth_principal, deliv_msg, as_of_tick=2, include_body=False
    ) is None

    def failing_audit(_principal, _mid, _field, _tick):
        raise RuntimeError("audit sink offline")

    err_policy = CommunicationPolicy(store, truth_audit=failing_audit)
    with caplog.at_level(logging.WARNING, logger="agent_economy.communications.policy"):
        assert err_policy.can_read_field(truth_principal, deliv_msg, MessageField.BODY, 2).allowed is False
    assert any("communications.policy.truth_audit_error" in rec.message for rec in caplog.records)


def test_report_generate_rejects_run_id_path_traversal(economy, tmp_path: Path):
    store = economy.store
    out_dir = tmp_path / "reports_out"
    for bad_run_id in ("../escape", "sub/escape", r"..\escape", "bad..id", ""):
        store.execute("UPDATE run_meta SET run_id=?, tick=1, phase='FINALIZE' WHERE id=1", (bad_run_id,))
        store.commit()
        with pytest.raises(ValueError, match="unsafe run_id"):
            generate_report(store, out_dir=str(out_dir))
    assert list(tmp_path.glob("run_*")) == []

    store.execute("UPDATE run_meta SET run_id=?, tick=1, phase='FINALIZE' WHERE id=1", ("safe-run_01",))
    store.commit()
    generated = Path(generate_report(store, out_dir=str(out_dir)))
    assert generated.is_file()
    assert generated.resolve().is_relative_to(out_dir.resolve())


def test_scale_economic_health_manifest_blocks_symlink_escape_before_reading(tmp_path: Path):
    root = tmp_path / "artifact_root"
    root.mkdir()
    outside = tmp_path / "outside_secret.txt"
    outside.write_text("TOP-SECRET-CONTENT", encoding="utf-8")
    link = root / "escape.txt"
    link.symlink_to(outside)

    ok, detail = _manifest_evidence(
        [{"artifact": "escape.txt", "present": True, "bytes": outside.stat().st_size, "sha256": "anything"}],
        root=root,
    )
    assert ok is False
    obs = detail["observed"][0]
    assert obs["valid"] is False
    assert obs["present"] is False
    assert obs["bytes"] == 0
    assert obs["sha256"] is None


def test_hash_contract_rejects_v15_and_export_bundle_supports_v16_v17(tmp_path: Path):
    assert "hash-contract-v15" not in VALID_HASH_CONTRACT_IDS
    for expected in ("hash-contract-v11", "hash-contract-v16", "hash-contract-v17"):
        assert expected in VALID_HASH_CONTRACT_IDS

    fake_v15 = tmp_path / "hash-contract-v15.json"
    fake_v15.write_text(json.dumps({"id": "hash-contract-v15", "schema_version": 34}), encoding="utf-8")
    with pytest.raises(HashContractError, match="unsupported hash contract"):
        load_hash_contract(fake_v15)

    db_path = tmp_path / "s30.db"
    store = Store(str(db_path))
    try:
        store.init_run_meta("s30-export", 42, {"engine_semantics_version": 30, "seed": 42})
        store.set_meta(tick=0, status="paused", phase="FINALIZE")
        store.commit()
        bundle_dir = tmp_path / "bundle_v17"
        exported_path = export_bundle(
            store,
            bundle_dir,
            contract_path=Path(__file__).resolve().parents[1] / "research" / "hash-contract-v17.json",
        )
        manifest = validate_bundle(exported_path, database=store)
        assert manifest["contract_id"] == "hash-contract-v17"
    finally:
        store.close()


def test_cohort_hardening_https_utf8_cost_inf_cli_cap_and_idempotency(tmp_path: Path):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "clients" / "python" / "src"))
    from agent_economy.cohort import (
        BackendResponse,
        CallableBackend,
        CitizenSpec,
        CohortBudget,
        DirectApiBackend,
        ModelRoute,
        ScrubbedCliBackend,
        StrategicCohortRunner,
    )

    with pytest.raises(ValueError, match="https://"):
        ModelRoute(provider="openai_compat", model="m", base_url="http://api.example.com/v1")
    with pytest.raises(ValueError, match="https://"):
        ModelRoute(provider="openai_compat", model="m", base_url="http://testserver")
    with pytest.raises(ValueError, match="embedded credentials"):
        ModelRoute(provider="openai_compat", model="m", base_url="https://user:pass@api.example.com/v1")
    ModelRoute(provider="openai_compat", model="m", base_url="http://127.0.0.1:8000/v1")
    https_route = ModelRoute(
        provider="openai_compat", model="m", base_url="https://api.example.com/v1",
        input_cost_per_million=100.0, output_cost_per_million=100.0, max_tokens=10,
    )

    backend = DirectApiBackend(https_route)
    ascii_cost = backend.estimate_max_cost("sys", "a" * 100)
    utf8_cost = backend.estimate_max_cost("sys", "世" * 100)
    assert utf8_cost > ascii_cost

    class FakeClient:
        def turn(self, **_kw):
            return {
                "target_tick": 1,
                "projection_hash": "ph-1",
                "turn_status": "open",
                "action_catalog": [{"type": "do_nothing", "enabled": True}],
                "observations": {},
            }

        def submit_action(self, **kw):
            return {"status": "queued", "submission_id": "sub-1", **kw}

    def inf_backend_fn(*_args):
        return BackendResponse(
            text=json.dumps({"action": {"type": "do_nothing"}}),
            in_tokens=10, out_tokens=5, cost_usd=float("inf"), provider="fake", model="fake",
        )

    citizen = CitizenSpec(name="Citizen Alpha", token="tok-1", persona="p", inbox_enabled=False, commons_enabled=False)
    runner = StrategicCohortRunner(
        base_url="http://127.0.0.1:8000",
        citizens=[citizen],
        backend=CallableBackend(inf_backend_fn, max_cost_per_call=0.0),
        budget=CohortBudget(max_steps_per_turn=1, max_usd_per_turn=1.0, max_usd_total=1.0),
        receipts_dir=tmp_path / "receipts",
    )
    runner._clients[citizen.name] = FakeClient()  # type: ignore[assignment]
    summary = asyncio.run(runner.run_day())
    assert runner.total_cost_usd == 0.0
    assert summary.receipts[0].fallback_reason == "backend_error:ValueError"
    receipt_file = tmp_path / "receipts" / "cohort-receipts.jsonl"
    assert receipt_file.is_file()
    assert (receipt_file.stat().st_mode & 0o777) == 0o600

    # NaN estimate from backend must trigger InvalidCostEstimate instead of clamping to 0.0.
    class NanEstimateBackend(CallableBackend):
        def estimate_max_cost(self, _s: str, _u: str) -> float:
            return float("nan")

    nan_runner = StrategicCohortRunner(
        base_url="http://127.0.0.1:8000",
        citizens=[citizen],
        backend=NanEstimateBackend(inf_backend_fn),
        budget=CohortBudget(max_steps_per_turn=1, max_usd_per_turn=1.0, max_usd_total=1.0),
    )
    nan_runner._clients[citizen.name] = FakeClient()  # type: ignore[assignment]
    nan_summary = asyncio.run(nan_runner.run_day())
    assert nan_summary.receipts[0].fallback_reason == "backend_error:InvalidCostEstimate"

    cli = ScrubbedCliBackend(cli_kind="claude", command=sys.executable)
    with pytest.raises(RuntimeError, match="invalid JSON"):
        cli._parse_output("not-json", "prompt")
    with pytest.raises(RuntimeError, match="non-object JSON"):
        cli._parse_output("[1, 2, 3]", "prompt")

    cli.MAX_OUTPUT_BYTES = 128

    async def _run_noisy() -> None:
        proc = await asyncio.create_subprocess_exec(
            sys.executable, "-c", "print('x' * 1024)",
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        try:
            await cli._communicate_capped(proc, b"")
        finally:
            cli._terminate_process_tree(proc)
            await proc.wait()

    with pytest.raises(RuntimeError, match="exceeded cap"):
        asyncio.run(_run_noisy())

    c1 = CitizenSpec(name="A" * 35 + "-one", token="t1", persona="p")
    c2 = CitizenSpec(name="A" * 35 + "-two", token="t2", persona="p")
    assert c1.slug == c2.slug
    k1 = StrategicCohortRunner._build_idempotency_key(c1, 5, "hash-x")
    k2 = StrategicCohortRunner._build_idempotency_key(c2, 5, "hash-x")
    assert k1 != k2
