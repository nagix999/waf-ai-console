"""Synthetic, mocked v5 rule correction; no model or operational data."""
from copy import deepcopy
import json
from types import SimpleNamespace

import pytest

from app.models import Analysis, ParserConfiguration, ParserWorkbenchJob
from app.services import parser_workbench as common, parser_workbench_jobs as worker
from app.services import parser_workbench_jobs_v2 as jobs
from app.services.parser_versions import BASELINE_ID, ParserVersionError
from app.services.parser_workbench_diagnostics import WorkbenchOutputError
from app.services.provider_options import CompletionRejected
from test_parser_workbench import PREFIX, login, profile, proposal, run, sources


pytestmark = pytest.mark.usefixtures("registered_vllm_target", "legacy_parser_authoring_contracts")


def _session(client, *, body=False):
    login(client)
    names = ("alpha", "beta", "gamma", "delta", "epsilon", "zeta", "eta", "theta")
    identifiers = sources(client, paths=tuple("/" + name for name in names))
    if body:
        with client.app.state.session_factory() as db:
            for name, identifier in zip(names, identifiers):
                raw = json.dumps({"message": f"sample body content {name}"})
                db.get(Analysis, identifier).payload_ciphertext = client.app.state.crypto.encrypt_text(raw)
            db.commit()
    response = client.post(PREFIX + "/sessions", json={"workbench_version": 2,
        "source": {"analysis_ids": identifiers}})
    assert response.status_code == 201, response.text
    session = response.json()
    authoring = [item["case_id"] for item in session["cases"] if item["role"] == "authoring"]
    assert len(authoring) == 5
    response = client.post(PREFIX + f"/sessions/{session['id']}/groups", json={
        "expected_revision": session["revision"], "groups": [{"group_id": "format1", "name": "Synthetic group",
            "waf_vendor": "SyntheticVendor", "case_ids": authoring,
            "content_scope": "http_request", "framing": {"kind": "none"},
            "format_confirmation": {"scope": False, "framing": False}}]})
    assert response.status_code == 200, response.text
    return response.json()


def _enqueue(client, session, *, contract=5):
    response = client.post(PREFIX + f"/sessions/{session['id']}/generate", json={
        "expected_revision": session["revision"], "profile_id": profile(client), "internal_data_confirmed": True})
    assert response.status_code == 202, response.text
    job_id = response.json()["id"]
    with client.app.state.session_factory() as db:
        row = db.get(ParserWorkbenchJob, job_id)
        document = common._decrypt(client.app.state.crypto, row.request_ciphertext)
        assert document["rule_contract_version"] == 5
        if contract is None:
            document.pop("rule_contract_version")
        else:
            document["rule_contract_version"] = contract
        row.request_ciphertext = client.app.state.crypto.encrypt_text(common.canonical(document))
        db.commit()
    return job_id


def _detail(client, session):
    response = client.get(PREFIX + f"/sessions/{session['id']}")
    assert response.status_code == 200, response.text
    return response.json()


def _proposal(*, contract=5, body=False):
    return {**proposal(), "schema_version": "parser-rule-proposal-v3" if contract in {3, 4, 5} else "parser-rule-proposal-v2",
        "content_scope": "body_only" if body else "http_request", "framing": {"kind": "none"},
        **({"match": {"all": [{"kind": "json_string_exists", "json_pointer": "/message"}]},
            "extract": {"kind": "raw_payload"}} if body else {})}


def test_case_specific_match_feedback_repairs_one_of_five_prefix_without_extra_calls(client, settings, monkeypatch):
    session, calls = _session(client), []
    job_id = _enqueue(client, session)
    authoring = [item for item in session["cases"] if item["role"] == "authoring"]
    heldout = {item["case_id"] for item in session["cases"] if item["role"] == "holdout"}

    async def complete(profile_row, key, text, instructions, output_model, check):
        check()
        inputs = json.loads(text)
        calls.append(inputs)
        assert len(inputs["samples"]) == 5
        assert not any(name in inputs for name in ("expected_verdict", "reference_verdict", "expectations"))
        assert instructions == jobs.FEEDBACK_RULE_INSTRUCTIONS
        result = _proposal()
        if len(calls) == 1:
            result["match"] = {"all": [{"kind": "starts_with", "value": inputs["samples"][0]["raw_payload"].split("?")[0]}]}
        else:
            feedback = inputs["correction_feedback"]
            assert len(feedback["failed_sample_ids"]) == len(feedback["case_checks"]) == 4
            coverage = feedback["match_coverage"]
            assert coverage["sample_count"] == coverage["checked_sample_count"] == 5
            assert coverage["conditions"][0]["matched_count"] == 1
            assert coverage["conditions"][0]["error_count"] == 0
            assert all(item["condition_index"] == 0 and item["code"] == "parser_prefix_mismatch"
                       for item in feedback["match_checks"])
            assert all(item["match_status"] == "not_matched" and item["extraction_status"] == "success"
                       and item["recognition_status"] == "qualified" and item["source_valid"]
                       for item in feedback["case_checks"])
            aliases = {item["case_id"] for item in inputs["samples"]}
            assert {item["sample_id"] for item in feedback["case_checks"]} <= aliases
        return output_model.model_validate(result)

    monkeypatch.setattr(worker, "request_completion", complete)
    assert run(client, settings)
    detail = _detail(client, session)
    assert detail["groups"][0]["generation_status"] == "generated"
    attempts = detail["group_attempts"][0]
    assert attempts["stop_reason"] == "completed" and len(attempts["attempts"]) == 2
    failure = attempts["attempts"][0]
    assert {item["sample_id"] for item in failure["case_checks"]} <= {item["case_id"] for item in authoring}
    assert not {item["sample_id"] for item in failure["case_checks"]} & heldout
    assert all(case["case_id"] not in json.dumps(calls) for case in authoring)
    with client.app.state.session_factory() as db:
        row = db.get(ParserWorkbenchJob, job_id)
        assert row.status == "completed" and row.metadata_json["call_count"] == 2
        assert row.metadata_json["call_limit"] == 3
        metadata = json.dumps(row.metadata_json)
        assert "case_checks" not in metadata and "match_checks" not in metadata
        assert "example.invalid" not in metadata and "GET " not in metadata
        assert db.get(ParserConfiguration, 1).active_version_id == BASELINE_ID
    assert not detail["rules_locked"] and not detail["holdout_revealed"]


def test_recognition_feedback_distinguishes_body_from_http_without_inventing_fields(client, settings, monkeypatch):
    session, calls = _session(client, body=True), []
    _enqueue(client, session)

    async def complete(profile_row, key, text, instructions, output_model, check):
        check()
        inputs = json.loads(text); calls.append(inputs)
        rule = _proposal(body=True)
        if len(calls) == 1:
            rule["content_scope"] = "http_request"
        else:
            feedback = inputs["correction_feedback"]
            assert len(feedback["case_checks"]) == 5
            assert all(item["match_status"] == "matched" and item["extraction_status"] == "success"
                       and item["recognition_status"] == "failed"
                       and "request_line_not_recognized" in item["warning_codes"]
                       for item in feedback["case_checks"])
            assert all(item["content_scope"] == "http_request" for item in feedback["case_checks"])
            assert not feedback.get("match_checks")
            assert feedback["match_coverage"]["conditions"][0]["matched_count"] == 5
        return output_model.model_validate(rule)

    monkeypatch.setattr(worker, "request_completion", complete)
    assert run(client, settings)
    detail = _detail(client, session)
    assert len(calls) == 2 and detail["group_attempts"][0]["stop_reason"] == "completed"
    assert detail["groups"][0]["rule"]["content_scope"] == "body_only"
    assert detail["groups"][0]["format_confirmation"] == {"scope": False, "framing": False}
    assert not detail["holdout_revealed"]


@pytest.mark.parametrize("contract", [None, 3, 4])
def test_queued_old_rule_jobs_keep_prior_instructions_feedback_and_progress(client, settings, monkeypatch, contract):
    session, calls = _session(client), []
    _enqueue(client, session, contract=contract)

    async def complete(profile_row, key, text, instructions, output_model, check):
        check()
        inputs = json.loads(text); calls.append(inputs)
        assert instructions == {None: jobs.RULE_INSTRUCTIONS, 3: jobs.LAYOUT_RULE_INSTRUCTIONS,
                                4: jobs.HEADER_RULE_INSTRUCTIONS}[contract]
        rule = _proposal(contract=contract)
        if len(calls) == 1:
            rule["match"] = {"all": [{"kind": "starts_with", "value": "GET "}]}
        else:
            assert not any(key in inputs["correction_feedback"] for key in ("case_checks", "match_checks", "match_coverage"))
        return output_model.model_validate(rule)

    monkeypatch.setattr(worker, "request_completion", complete)
    assert run(client, settings)
    attempt = _detail(client, session)["group_attempts"][0]
    assert len(calls) == 2 and attempt["status"] == "generated"
    assert "stop_reason" not in attempt
    assert not any(key in attempt["attempts"][0] for key in ("case_checks", "match_checks", "match_coverage"))


def test_shared_repair_budget_is_honest_for_later_groups_and_never_reset(client, settings, monkeypatch):
    session, calls = _session(client), []
    original = session["groups"][0]
    members = original["case_ids"]
    groups = [{**original, "group_id": f"format{index + 1}", "case_ids": ids}
              for index, ids in enumerate((members[:1], members[1:2], members[2:]))]
    groups = [{key: value for key, value in item.items() if key in {
        "group_id", "name", "waf_vendor", "case_ids", "content_scope", "framing", "format_confirmation"}}
              for item in groups]
    response = client.post(PREFIX + f"/sessions/{session['id']}/groups", json={
        "expected_revision": session["revision"], "groups": groups})
    assert response.status_code == 200, response.text
    session = response.json(); job_id = _enqueue(client, session)

    async def complete(profile_row, key, text, instructions, output_model, check):
        check(); calls.append(json.loads(text))
        rule = _proposal(); rule["match"] = {"all": [{"kind": "starts_with", "value": "GET "}]}
        return output_model.model_validate(rule)

    monkeypatch.setattr(worker, "request_completion", complete)
    assert run(client, settings)
    detail = _detail(client, session)
    assert [len(item["attempts"]) for item in detail["group_attempts"]] == [3, 1, 1]
    assert all(item["stop_reason"] == "shared_repair_budget_exhausted" for item in detail["group_attempts"])
    assert all(item["generation_status"] == "failed" for item in detail["groups"])
    with client.app.state.session_factory() as db:
        row = db.get(ParserWorkbenchJob, job_id)
        assert len(calls) == row.metadata_json["call_count"] == row.metadata_json["call_limit"] == 5


def test_unattempted_call_limit_is_not_reported_as_three_failed_model_answers(client, settings, monkeypatch):
    session = _session(client); job_id = _enqueue(client, session)
    with client.app.state.session_factory() as db:
        row = db.get(ParserWorkbenchJob, job_id)
        row.metadata_json = {**row.metadata_json, "call_count": row.metadata_json["call_limit"]}
        db.commit()
    async def forbidden(*args, **kwargs):
        pytest.fail("No calls are permitted after the shared reservation limit")
    monkeypatch.setattr(worker, "request_completion", forbidden)
    assert run(client, settings)
    attempt = _detail(client, session)["group_attempts"][0]
    assert attempt["stop_reason"] == "call_limit" and attempt["attempts"] == []


def test_refusal_stops_without_using_repair_budget(client, settings, monkeypatch):
    session = _session(client); job_id = _enqueue(client, session)
    async def refusal(*args, **kwargs):
        raise CompletionRejected("vllm_refusal")
    monkeypatch.setattr(worker, "request_completion", refusal)
    assert run(client, settings)
    attempt = _detail(client, session)["group_attempts"][0]
    assert attempt["stop_reason"] == "nonrepairable" and len(attempt["attempts"]) == 1
    with client.app.state.session_factory() as db:
        assert db.get(ParserWorkbenchJob, job_id).metadata_json["call_count"] == 1


@pytest.mark.parametrize("helper", ["diagnose_rule_match", "summarize_rule_match", "_authoring_case_check"])
def test_optional_feedback_failure_does_not_change_qualification_or_leak_exception(client, settings, monkeypatch, helper):
    session, calls = _session(client), []
    _enqueue(client, session)
    def unavailable(*args, **kwargs):
        raise RuntimeError("SYNTHETIC_PRIVATE_EXCEPTION")
    monkeypatch.setattr(jobs, helper, unavailable)
    async def complete(profile_row, key, text, instructions, output_model, check):
        check(); calls.append(json.loads(text)); rule = _proposal()
        if len(calls) == 1:
            rule["match"] = {"all": [{"kind": "starts_with", "value": "GET "}]}
        return output_model.model_validate(rule)
    monkeypatch.setattr(worker, "request_completion", complete)
    assert run(client, settings)
    detail = _detail(client, session)
    assert detail["group_attempts"][0]["status"] == "generated" and len(calls) == 2
    assert "SYNTHETIC_PRIVATE_EXCEPTION" not in json.dumps(detail)
    assert "SYNTHETIC_PRIVATE_EXCEPTION" not in json.dumps(calls)


def test_optional_case_checks_are_omitted_before_losing_original_samples(monkeypatch):
    payload = {"samples": [{"case_id": "c001", "raw_payload": "synthetic original"}]}
    failure = WorkbenchOutputError("parser_workbench_authoring_failed", "authoring",
        case_checks=[{"sample_id": "c001", "recognition_code": "parser_request_not_qualified"}])
    def budget(profile_row, text, instructions):
        value = json.loads(text)
        assert value["samples"] == payload["samples"]
        if "case_checks" in value.get("correction_feedback", {}):
            raise ParserVersionError("parser_workbench_context_limit", 413)
    monkeypatch.setattr(worker, "_budget", budget)
    rendered = json.loads(worker._correction_payload(SimpleNamespace(), payload, "", failure))
    assert rendered["correction_feedback"]["case_checks_omitted"]
    assert "case_checks" not in rendered["correction_feedback"]
    assert payload == {"samples": [{"case_id": "c001", "raw_payload": "synthetic original"}]}


def test_case_checks_never_include_parsed_values_or_unknown_warning_strings():
    diagnostic = {"content_scope": "http_request", "match": {"status": "matched"},
        "extraction": {"status": "success"}, "recognition": {"status": "failed", "code": "parser_request_not_qualified"},
        "source": {"valid": False}, "parsed": {"parse_status": "failed", "method": "SYNTHETIC_PRIVATE_METHOD",
            "body": "SYNTHETIC_PRIVATE_BODY", "warnings": ["SYNTHETIC_PRIVATE_WARNING", "request_line_not_recognized"]}}
    check = jobs._authoring_case_check("c001", diagnostic)
    assert check["warning_codes"] == ["request_line_not_recognized"] and check["source_valid"] is False
    assert "SYNTHETIC_PRIVATE" not in json.dumps(check)

