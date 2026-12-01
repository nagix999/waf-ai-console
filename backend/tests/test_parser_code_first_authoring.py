"""Code-first draft work uses synthetic HTTP and no operational model calls."""
from copy import deepcopy
import json

import pytest

from app.models import Analysis, ParserConfiguration, ParserWorkbench, ParserWorkbenchJob, VLLMProfile
from app.parser_rule_schemas_v3 import RuleProposalV3
from app.services import parser_auto_authoring as automatic
from app.services import parser_http_drafts as compiler
from app.services import parser_workbench as common, parser_workbench_jobs as worker
from app.services import parser_workbench_jobs_v2 as jobs
from app.services.parser_versions import BASELINE_ID, ParserVersionError
from test_parser_workbench import PREFIX, login, profile, run, sources

pytestmark = pytest.mark.usefixtures("registered_vllm_target", "legacy_parser_code_first_contract")


@pytest.fixture(autouse=True)
def deterministic_local_inspection(monkeypatch):
    from app.services import parser_authoring_guidance, parser_authoring_preanalysis, parser_rule_engine
    class Budget:
        def check(self):
            pass
    monkeypatch.setattr(parser_rule_engine, "_Budget", Budget)
    monkeypatch.setattr(parser_authoring_guidance, "_Budget", Budget)


def create(client, *, separator="\r\n", wrapped=False, scope="http_request", body_size=0, complete_head=True, header_fields=2):
    login(client)
    paths = ("/alpha", "/beta", "/gamma", "/delta", "/epsilon", "/zeta", "/eta", "/theta")
    identifiers = sources(client, paths)
    with client.app.state.session_factory() as db:
        for index, identifier in enumerate(identifiers):
            lines = [f"{'GET' if index % 2 else 'POST'} /synthetic{paths[index]}?q=test HTTP/1.1",
                "Host: fixture.invalid"] + (["User-Agent: synthetic-client"] if header_fields > 1 else [])
            raw = separator.join(lines + (["", " /@/" + "X" * body_size] if complete_head else []))
            if wrapped:
                raw = json.dumps({"capture": raw})
            db.get(Analysis, identifier).payload_ciphertext = client.app.state.crypto.encrypt_text(raw)
        db.commit()
    response = client.post(PREFIX + "/sessions", json={"workbench_version": 2,
        "source": {"analysis_ids": identifiers}})
    assert response.status_code == 201, response.text
    session = response.json()
    members = [case["case_id"] for case in session["cases"] if case["role"] == "authoring"]
    response = client.post(PREFIX + f"/sessions/{session['id']}/groups", json={"expected_revision": session["revision"],
        "groups": [{"group_id": "http", "name": "Synthetic capture", "waf_vendor": "SyntheticVendor",
            "case_ids": members, "content_scope": scope, "framing": {"kind": "none"},
            "format_confirmation": {"scope": scope != "body_only", "framing": True}}]})
    assert response.status_code == 200, response.text
    return response.json()


def enqueue(client, session, *, auto=False):
    response = client.post(PREFIX + f"/sessions/{session['id']}/generate", json={
        "expected_revision": session["revision"], "profile_id": profile(client),
        "internal_data_confirmed": True, "auto_regroup_failed": auto})
    assert response.status_code == 202, response.text
    return response.json()["id"]


def detail(client, session):
    response = client.get(PREFIX + f"/sessions/{session['id']}")
    assert response.status_code == 200, response.text
    return response.json()


def documents(client, session, identifier):
    with client.app.state.session_factory() as db:
        row = db.get(ParserWorkbenchJob, identifier)
        request = common._decrypt(client.app.state.crypto, row.request_ciphertext)
        result = common._decrypt(client.app.state.crypto, row.result_ciphertext) if row.result_ciphertext else None
        metadata, status = deepcopy(row.metadata_json), row.status
        frozen, _ = common.documents(db.get(ParserWorkbench, session["id"]), client.app.state.crypto)
    return request, result, metadata, status, frozen


@pytest.mark.parametrize("separator", ["\r\n", r"\r\n", "#015#012"])
@pytest.mark.parametrize("wrapped", [False, True])
def test_regular_http_is_qualified_without_any_model_reservation(client, settings, monkeypatch, separator, wrapped):
    session = create(client, separator=separator, wrapped=wrapped)
    identifier = enqueue(client, session)
    async def forbidden(*args, **kwargs):
        pytest.fail("Code-qualified HTTP must not call a model")
    monkeypatch.setattr(worker, "request_completion", forbidden)
    assert run(client, settings)
    request, result, metadata, status, frozen = documents(client, session, identifier)
    assert status == "completed", (result, metadata)
    assert request["rule_contract_version"] == 9
    assert request["match_semantics_policy"] == automatic.MATCH_SEMANTICS_POLICY
    assert request["code_first_policy"] == automatic.CODE_FIRST_POLICY_V2
    assert request["match_repair_policy"] == automatic.MATCH_REPAIR_POLICY
    assert request["auto_regroup_failed"] is False and request["automatic_regroup_policy"] is None
    assert metadata["call_count"] == 0 and metadata["call_limit"] == 3
    assert result["live_progress"]["attempt"] == 0 and result["live_progress"]["proposal_source"] == "code"
    assert result["live_progress"]["checked"] == result["live_progress"]["passed"] == len(session["groups"][0]["case_ids"])
    assert {row["case_id"] for row in result["live_progress"]["cases"]} == {
        case["case_id"] for case in frozen["cases"] if case["role"] == "authoring"}
    group, record = result["groups"][0], result["group_attempts"][0]
    assert group["proposal_source"] == record["proposal_source"] == "code"
    assert record["calls"] == [] and record["attempts"][0]["attempt"] is None
    assert record["attempts"][0]["operation"] == "code_http_draft"
    assert "fixture.invalid" not in json.dumps(metadata)
    current = detail(client, session)
    assert current["groups"][0]["generation_status"] == "generated"
    assert not current["rules_locked"] and not current["workflow_summary"]["can_save"]
    if separator != "\r\n":
        assert current["groups"][0]["format_confirmation"]["framing"] is False
    response = client.post(PREFIX + f"/sessions/{session['id']}/preview", json={"expected_revision": current["revision"]})
    assert response.status_code == 200, response.text
    for case in response.json()["cases"]:
        if case["role"] == "authoring":
            assert case["rule_diagnostics"][0]["parsed"]["protocol"] == "HTTP/1.1"
    with client.app.state.session_factory() as db:
        assert db.get(ParserConfiguration, 1).active_version_id == BASELINE_ID


def test_code_first_with_auto_enabled_keeps_existing_extra_budget_unused(client, settings, monkeypatch):
    session = create(client, separator=r"\r\n")
    identifier = enqueue(client, session, auto=True)
    async def forbidden(*args, **kwargs):
        pytest.fail("Code-qualified groups do not need automatic regrouping or a model")
    monkeypatch.setattr(worker, "request_completion", forbidden)
    assert run(client, settings)
    request, result, metadata, status, _ = documents(client, session, identifier)
    assert status == "completed" and request["automatic_regroup_policy"] == automatic.POLICY
    assert metadata["call_count"] == 0 and metadata["call_limit"] == 11
    assert not result["_auto_state"]["regroup_attempted"]


@pytest.mark.parametrize("scope", ["http_request", "body_only"])
def test_oversized_originals_use_code_or_fail_before_model_reservation(client, settings, monkeypatch, scope):
    session = create(client, scope=scope, body_size=20000)
    identifier = enqueue(client, session)
    request, _, _, _, _ = documents(client, session, identifier)
    with client.app.state.session_factory() as db:
        row = db.get(ParserWorkbenchJob, identifier)
        configured = db.get(VLLMProfile, row.profile_id)
        with pytest.raises(ParserVersionError, match="parser_workbench_context_limit"):
            worker._budget(configured, common.canonical({"samples": request["samples"]}), jobs.FEEDBACK_RULE_INSTRUCTIONS)
    async def forbidden(*args, **kwargs):
        pytest.fail("Oversized originals must never be sent to a model")
    monkeypatch.setattr(worker, "request_completion", forbidden)
    assert run(client, settings)
    _, result, metadata, status, _ = documents(client, session, identifier)
    assert metadata["call_count"] == 0
    assert result["groups"][0]["case_ids"] == session["groups"][0]["case_ids"]
    if scope == "http_request":
        assert status == "completed" and result["groups"][0]["proposal_source"] == "code"
    else:
        assert status == "failed"
        assert result["group_attempts"][0]["stop_reason"] == "nonrepairable"
        record = result["group_attempts"][0]
        assert record["calls"] == []
        assert record["attempts"] == [{"attempt": None, "stage": "input_budget",
            "operation": "model_input_budget", "code": "parser_workbench_context_limit",
            "proposal_source": "model", "failed_sample_ids": []}]
        assert all(case["status"] == "pending" for case in result["live_progress"]["cases"])
        assert result["live_progress"]["failed"] == result["live_progress"]["checked"] == 0
        assert result["_auto_state"]["decisions"] == [{"parent_group_id": "http", "reason": "context_budget"}]


def test_body_only_keeps_model_fallback_and_human_collection_confirmation(client, settings, monkeypatch):
    session, sent = create(client, scope="body_only"), []
    identifier = enqueue(client, session)
    async def completion(profile_row, key, text, instructions, output_model, check):
        check()
        inputs = json.loads(text)
        sent.append(inputs)
        return output_model.model_validate({"schema_version": "parser-rule-proposal-v3", "name": "Synthetic body",
            "content_scope": "body_only", "framing": {"kind": "none"},
            "match": {"all": [{"kind": "regex_match", "pattern": r"^[A-Z]+ "}]},
            "extract": {"kind": "raw_payload"}, "capture": {"line_endings": "actual", "request_line_whitespace": "strict", "skip_leading_blank_lines": False},
            "reason_ko": "Synthetic body collection", "limitations_ko": "Human scope review required"})
    monkeypatch.setattr(worker, "request_completion", completion)
    assert run(client, settings)
    request, result, metadata, status, frozen = documents(client, session, identifier)
    assert status == "completed" and len(sent) == metadata["call_count"] == 1
    assert result["groups"][0]["proposal_source"] == "model"
    assert result["groups"][0]["format_confirmation"]["scope"] is False
    assert result["group_attempts"][0]["code_draft_outcome"] == "not_applicable"
    authoring = {case["raw_payload"] for case in frozen["cases"] if case["role"] == "authoring"}
    assert {case["raw_payload"] for case in sent[0]["samples"]} == authoring
    assert not any(key in sent[0] for key in ("expectations", "expected_verdict", "reference_verdict"))
    assert detail(client, session)["workflow_summary"]["state"] == "scope_confirmation_required"


@pytest.mark.parametrize("bad_kind", ["schema", "qualification", "scope"])
def test_bad_local_draft_cannot_skip_full_qualification_and_falls_back(client, settings, monkeypatch, bad_kind):
    session, sent = create(client, separator=r"\r\n"), []
    identifier = enqueue(client, session)
    request, _, _, _, _ = documents(client, session, identifier)
    group = request["groups"][0]
    originals = [sample for sample in request["samples"] if request["case_map"][sample["case_id"]] in group["case_ids"]]
    correct = compiler.compile_http_draft(originals, group)
    assert correct is not None
    bad = {"proposal": {"unexpected": "synthetic"}} if bad_kind == "schema" else deepcopy(correct)
    if bad_kind == "qualification":
        bad["proposal"]["match"] = {"all": [{"kind": "starts_with", "value": "NEVER "}]}
        bad["proposal"]["framing"] = {"kind": "none"}
    elif bad_kind == "scope":
        bad["proposal"]["content_scope"] = "body_only"
        bad["proposal"]["framing"] = {"kind": "none"}
    monkeypatch.setattr(compiler, "compile_http_draft", lambda *args: bad)
    async def completion(profile_row, key, text, instructions, output_model, check):
        check(); sent.append(json.loads(text))
        return output_model.model_validate(correct["proposal"])
    monkeypatch.setattr(worker, "request_completion", completion)
    assert run(client, settings)
    _, result, metadata, status, _ = documents(client, session, identifier)
    assert status == "completed" and len(sent) == metadata["call_count"] == 1
    record = result["group_attempts"][0]
    assert record["code_draft_outcome"] == "rejected" and record["proposal_source"] == "model"
    assert record["attempts"][0]["operation"] == "code_http_draft"
    assert all(row["status"] == "passed" for row in result["live_progress"]["cases"])


def test_recovery_of_pending_local_inspection_does_not_reserve_a_model_call(client, settings, monkeypatch):
    session, calls = create(client, separator=r"\r\n"), []
    identifier = enqueue(client, session)
    original, interrupted = jobs._persist_progress, []
    def checkpoint(*args):
        original(*args)
        result = args[-1]
        if any(record.get("code_draft_pending") for record in result["group_attempts"]) and not interrupted:
            interrupted.append(True)
            raise ParserVersionError("parser_workbench_lease_lost")
    async def forbidden(*args, **kwargs):
        pytest.fail("Local inspection recovery must not call a provider")
    monkeypatch.setattr(worker, "request_completion", forbidden)
    monkeypatch.setattr(jobs, "_persist_progress", checkpoint)
    assert run(client, settings)
    _, _, metadata, status, _ = documents(client, session, identifier)
    assert status == "failed" and metadata["call_count"] == 0
    with client.app.state.session_factory() as db:
        row = db.get(ParserWorkbenchJob, identifier)
        row.status, row.error_code, row.completed_at = "pending", None, None
        db.commit()
    monkeypatch.setattr(compiler, "compile_http_draft", lambda *args: pytest.fail("Persisted local draft must be reused"))
    assert run(client, settings)
    _, result, metadata, status, _ = documents(client, session, identifier)
    assert status == "completed" and metadata["call_count"] == 0
    assert result["group_attempts"][0]["proposal_source"] == "code"


def test_recovery_after_code_completion_before_queue_marker_does_not_regenerate(client, settings, monkeypatch):
    session = create(client, separator=r"\r\n")
    identifier = enqueue(client, session)
    original, interrupted = jobs._persist_progress, []
    def checkpoint(*args):
        original(*args)
        result = args[-1]
        if (result["group_attempts"] and result["group_attempts"][0].get("status") == "generated"
                and not result["_auto_state"]["initial_done"] and not interrupted):
            interrupted.append(True)
            raise ParserVersionError("parser_workbench_lease_lost")
    async def forbidden(*args, **kwargs):
        pytest.fail("A completed code draft must not call a model")
    monkeypatch.setattr(worker, "request_completion", forbidden)
    monkeypatch.setattr(jobs, "_persist_progress", checkpoint)
    assert run(client, settings)
    with client.app.state.session_factory() as db:
        row = db.get(ParserWorkbenchJob, identifier)
        row.status, row.error_code, row.completed_at = "pending", None, None
        db.commit()
    monkeypatch.setattr(compiler, "compile_http_draft", lambda *args: pytest.fail("Already qualified code result must be reused"))
    assert run(client, settings)
    _, result, metadata, status, _ = documents(client, session, identifier)
    assert status == "completed" and metadata["call_count"] == 0
    assert len(result["group_attempts"][0]["attempts"]) == 1
    assert result["live_progress"]["proposal_source"] == "code"


def test_new_policy_is_frozen_and_tampering_is_rejected_without_model_calls(client, settings, monkeypatch):
    session = create(client)
    identifier = enqueue(client, session)
    with client.app.state.session_factory() as db:
        row = db.get(ParserWorkbenchJob, identifier)
        request = common._decrypt(client.app.state.crypto, row.request_ciphertext)
        request["code_first_policy"]["version"] = "unknown-policy"
        row.request_ciphertext = client.app.state.crypto.encrypt_text(common.canonical(request))
        db.commit()
    async def forbidden(*args, **kwargs):
        pytest.fail("An unsupported frozen policy must not reach a model")
    monkeypatch.setattr(worker, "request_completion", forbidden)
    assert run(client, settings)
    with client.app.state.session_factory() as db:
        row = db.get(ParserWorkbenchJob, identifier)
        assert row.status == "failed" and row.error_code == "parser_workbench_frozen_request_mismatch"
        assert row.metadata_json["call_count"] == 0


@pytest.mark.parametrize("change", ["policy", "request_hash", "rule_hash", "partition", "kind"])
def test_local_result_cannot_bypass_frozen_apply_gates(client, settings, monkeypatch, change):
    session = create(client, separator=r"\r\n")
    identifier = enqueue(client, session)
    async def forbidden(*args, **kwargs):
        pytest.fail("An HTTP code draft must not reserve a model call")
    monkeypatch.setattr(worker, "request_completion", forbidden)
    assert run(client, settings)
    _, result, metadata, status, _ = documents(client, session, identifier)
    assert status == "completed" and metadata["call_count"] == 0
    result = deepcopy(result)
    if change == "policy":
        result.pop("code_first_policy")
        result.pop("automatic_regroup_policy")
    elif change == "request_hash":
        result["request_hash"] = "different-request"
    elif change == "rule_hash":
        result["groups"][0]["rule"]["reason_ko"] = "Changed after qualification"
    elif change == "partition":
        result["groups"][0]["case_ids"] = result["groups"][0]["case_ids"][:-1]
    else:
        result["kind"] = "format_discovery"
    with client.app.state.session_factory() as db:
        job = db.get(ParserWorkbenchJob, identifier)
        workbench = db.get(ParserWorkbench, session["id"])
        _, state = common.documents(workbench, client.app.state.crypto)
        with pytest.raises(ParserVersionError):
            jobs.apply_result(workbench, state, result, job, client.app.state.crypto)


def test_only_unsupported_group_is_sent_to_model_and_code_group_is_preserved(client, settings, monkeypatch):
    session, calls = create(client), []
    members = session["groups"][0]["case_ids"]
    response = client.post(PREFIX + f"/sessions/{session['id']}/groups", json={"expected_revision": session["revision"],
        "groups": [{"group_id": "code", "name": "Synthetic HTTP", "waf_vendor": "SyntheticVendor",
            "case_ids": members[:2], "content_scope": "http_request", "framing": {"kind": "none"}},
            {"group_id": "body", "name": "Synthetic explicit body", "waf_vendor": "SyntheticVendor",
            "case_ids": members[2:], "content_scope": "body_only", "framing": {"kind": "none"}}]})
    assert response.status_code == 200, response.text
    session = response.json()
    identifier = enqueue(client, session)
    async def completion(profile_row, key, text, instructions, output_model, check):
        check(); inputs = json.loads(text); calls.append(inputs)
        assert inputs["group"]["group_id"] == "body"
        return output_model.model_validate({"schema_version": "parser-rule-proposal-v3", "name": "Synthetic body",
            "content_scope": "body_only", "framing": {"kind": "none"},
            "match": {"all": [{"kind": "regex_match", "pattern": r"^[A-Z]+ "}]},
            "extract": {"kind": "raw_payload"}, "capture": {"line_endings": "actual", "request_line_whitespace": "strict", "skip_leading_blank_lines": False},
            "reason_ko": "Synthetic collection", "limitations_ko": "Needs human review"})
    monkeypatch.setattr(worker, "request_completion", completion)
    assert run(client, settings)
    _, result, metadata, status, _ = documents(client, session, identifier)
    assert status == "completed" and len(calls) == metadata["call_count"] == 1
    assert {group["group_id"]: group["proposal_source"] for group in result["groups"]} == {"code": "code", "body": "model"}
    assert not result["_auto_state"]["regroup_attempted"]


def test_code_first_keeps_existing_shared_repair_and_call_limits(client, settings, monkeypatch):
    session, sent = create(client, scope="body_only"), []
    identifier = enqueue(client, session)
    async def completion(profile_row, key, text, instructions, output_model, check):
        check(); sent.append(json.loads(text))
        return output_model.model_validate({"schema_version": "parser-rule-proposal-v3", "name": "Synthetic rejected body",
            "content_scope": "body_only", "framing": {"kind": "none"},
            "match": {"all": [{"kind": "starts_with", "value": "NEVER-A-SYNTHETIC-MATCH"}]},
            "extract": {"kind": "raw_payload"}, "capture": {"line_endings": "actual", "request_line_whitespace": "strict", "skip_leading_blank_lines": False},
            "reason_ko": "Synthetic rejection", "limitations_ko": "Needs correction"})
    monkeypatch.setattr(worker, "request_completion", completion)
    assert run(client, settings)
    request, result, metadata, status, _ = documents(client, session, identifier)
    assert status == "failed" and metadata["call_count"] == metadata["call_limit"] == len(sent) == 3
    assert result["_auto_state"]["initial_repairs"] == 2
    assert not result["_auto_state"]["regroup_attempted"]
    assert all(value["samples"] == request["samples"] for value in sent)
    assert result["groups"][0]["case_ids"] == session["groups"][0]["case_ids"]


def test_per_case_diagnostics_keep_both_failures_and_safe_line_ending_warning():
    diagnostic = {"match": {"status": "not_matched", "code": "parser_rule_not_matched", "checks": [
        {"kind": "starts_with", "matched": False, "code": "parser_rule_not_matched"}]},
        "extraction": {"status": "success", "code": "ok"},
        "recognition": {"status": "failed", "code": "parser_request_not_qualified"}, "source": {"valid": True},
        "parsed": {"warnings": ["request_protocol_not_recognized", "headers_terminator_missing",
            "escaped_line_endings_not_decoded", "UNTRUSTED PRIVATE VALUE"]}}
    row = automatic.case_result({"case_id": "c001"}, diagnostic, {"c001": "authoring"})
    assert row["match_code"] == "parser_prefix_mismatch"
    assert row["recognition_code"] == "parser_request_not_qualified" and row["extraction_code"] == "ok"
    assert row["warning_codes"] == ["request_protocol_not_recognized", "headers_terminator_missing", "escaped_line_endings_not_decoded"]
    assert "UNTRUSTED" not in json.dumps(row)
