"""Contract 11 synthetic generation/transport/checkpoint tests; no live model."""
from copy import deepcopy
import json

import pytest

from app.models import Analysis, ParserWorkbench, ParserWorkbenchJob
from app.services import parser_http_drafts_v2, parser_workbench_jobs as worker
from app.services import parser_workbench_jobs_v2 as jobs
from app.services import parser_schema_authoring as authoring
from app.services import parser_workbench as common
from app.services.parser_generation_schemas import (
    GENERATION_SCHEMA_POLICY, JsonCompatibleRuleGeneration, RegexRuleGeneration,
)
from app.services.parser_versions import ParserVersionError
from test_parser_code_first_authoring import create, detail, documents, enqueue
from test_parser_generation_schema import wire_value
from test_parser_workbench import PREFIX, login, run, sources
from test_parser_workbench_diagnostics import envelope, wire

pytestmark = pytest.mark.usefixtures("registered_vllm_target")


@pytest.fixture(autouse=True)
def queued_schema_contract(monkeypatch):
    """Exercise the same frozen contract 11 after the default advances."""
    enqueue_job = jobs.enqueue_job

    def historical(db, crypto, identifier, payload, actor, kind):
        row = enqueue_job(db, crypto, identifier, payload, actor, kind)
        if kind == "rule_generation":
            document = common._decrypt(crypto, row.request_ciphertext)
            document["rule_contract_version"] = 11
            document.pop("http_authoring_quality_policy", None)
            row.request_ciphertext = crypto.encrypt_text(common.canonical(document))
        return row

    monkeypatch.setattr(jobs, "enqueue_job", historical)


@pytest.fixture(autouse=True)
def deterministic_budget(monkeypatch):
    from app.services import parser_rule_engine, parser_authoring_guidance
    class Budget:
        def check(self): pass
    monkeypatch.setattr(parser_rule_engine, "_Budget", Budget)
    monkeypatch.setattr(parser_authoring_guidance, "_Budget", Budget)


@pytest.mark.parametrize("auto", [False, True])
def test_new_contract_keeps_code_success_at_zero_calls_and_original_call_cap(client, settings, monkeypatch, auto):
    session = create(client)
    identifier = enqueue(client, session, auto=auto)
    async def forbidden(*_args, **_kwargs):
        pytest.fail("Qualified code draft needs no provider call")
    monkeypatch.setattr(worker, "request_completion", forbidden)
    assert run(client, settings)
    request, result, metadata, status, _ = documents(client, session, identifier)
    assert status == "completed", metadata
    assert request["rule_contract_version"] == 11
    assert request["generation_schema_policy"] == result["generation_schema_policy"] == GENERATION_SCHEMA_POLICY
    assert metadata["call_count"] == 0 and metadata["call_limit"] == (19 if auto else 3)
    assert result["global_progress"]["total"] == result["global_progress"]["passed"]
    assert not detail(client, session)["rules_locked"]


@pytest.mark.parametrize("wrapped", [False, True])
def test_actual_provider_wire_is_narrow_and_final_candidate_provenance_is_separate(client, settings, monkeypatch, wrapped):
    session = create(client, wrapped=wrapped)
    monkeypatch.setattr(parser_http_drafts_v2, "compile_http_draft_v2", lambda *_args: None)
    value = wire_value(pointer="/capture" if wrapped else None)
    calls = wire(monkeypatch, lambda *_args: envelope(value))
    identifier = enqueue(client, session)
    assert run(client, settings)
    request, result, metadata, status, frozen = documents(client, session, identifier)
    assert status == "completed", (result, metadata)
    assert metadata["call_count"] == len(calls) == 1
    outgoing = calls[0]["body"]["response_format"]["json_schema"]["schema"]
    encoded = json.dumps(outgoing)
    assert "starts_with" not in encoded and "marker_pair_exists" not in encoded
    if not wrapped:
        assert '"all":' not in encoded and '"any":' not in encoded
    sent = calls[0]["document"]
    assert sent["samples"] == request["samples"]
    assert "common_http_match" not in sent
    assert authoring.HTTP_QUALITY_INSTRUCTIONS.strip() not in calls[0]["body"]["messages"][0]["content"]
    assert all(case["case_id"] not in json.dumps(sent) for case in frozen["cases"] if case["role"] == "holdout")
    entry = result["group_attempts"][0]["attempts"][-1]
    assert entry["model_proposal"] == value
    assert entry["generation_schema"]["profile"] == ("json_or_raw" if wrapped else "regex")
    assert entry["assembled_proposal"]["schema_version"] == "parser-rule-proposal-v3"
    assert entry["proposal"] == entry["assembled_proposal"] == result["groups"][0]["rule"]
    assert "model_proposal" not in json.dumps(metadata)


def test_broad_starts_with_response_is_rejected_and_schema_correction_stays_narrow(client, settings, monkeypatch):
    from test_parser_authoring_match_contract import proposal
    session = create(client)
    monkeypatch.setattr(parser_http_drafts_v2, "compile_http_draft_v2", lambda *_args: None)
    invalid = proposal(conflicting=True)
    calls = wire(monkeypatch, lambda _body, _doc, index: envelope(invalid if index == 1 else wire_value()))
    identifier = enqueue(client, session)
    assert run(client, settings)
    _, result, metadata, status, _ = documents(client, session, identifier)
    assert status == "completed" and metadata["call_count"] == len(calls) == 2
    assert calls[0]["body"]["response_format"] == calls[1]["body"]["response_format"]
    assert calls[1]["document"]["correction_code"] == "parser_workbench_schema_invalid"
    entries = result["group_attempts"][0]["attempts"]
    assert entries[0]["proposal"] is None and entries[0]["assembled_proposal"] is None
    assert entries[0]["model_proposal"] == invalid
    assert entries[-1]["model_proposal"] == wire_value()
    assert result["groups"][0]["rule"]["match"] == {"all": [wire_value()["match"]]}


@pytest.mark.parametrize("window", ["wire", "normalized"])
def test_received_response_checkpoint_resumes_without_another_provider_call(client, settings, monkeypatch, window):
    session, sent, interrupted = create(client), [], []
    monkeypatch.setattr(parser_http_drafts_v2, "compile_http_draft_v2", lambda *_args: None)
    original = jobs._persist_progress
    def persist(*args):
        original(*args)
        records = args[-1].get("group_attempts", [])
        if records and records[0].get("_generation_outputs") and not records[0]["attempts"] and not interrupted:
            pending = records[0].get("_provider_output")
            if bool(pending) == (window == "normalized"):
                interrupted.append(True)
                raise ParserVersionError("parser_workbench_lease_lost")
    monkeypatch.setattr(jobs, "_persist_progress", persist)
    async def completion(profile, key, text, guide, output_model, check):
        check(); sent.append(output_model)
        return output_model.model_validate(wire_value())
    monkeypatch.setattr(worker, "request_completion", completion)
    identifier = enqueue(client, session)
    assert run(client, settings)
    with client.app.state.session_factory() as db:
        row = db.get(ParserWorkbenchJob, identifier)
        assert row.metadata_json["call_count"] == len(sent) == 1
        assert row.error_code == "parser_workbench_lease_lost"
        row.status, row.error_code, row.completed_at = "pending", None, None
        db.commit()
    assert run(client, settings)
    _, result, metadata, status, _ = documents(client, session, identifier)
    assert status == "completed", (result, metadata)
    assert metadata["call_count"] == len(sent) == 1
    assert sent == [RegexRuleGeneration]
    assert result["group_attempts"][0]["attempts"][-1]["model_proposal"] == wire_value()


@pytest.mark.parametrize("field", ["generation_schema_policy", "wire_profile", "wire_output", "assembly"])
def test_unknown_policy_or_received_schema_checkpoint_tampering_fails_before_resend(client, settings, monkeypatch, field):
    session, sent, interrupted = create(client), [], []
    monkeypatch.setattr(parser_http_drafts_v2, "compile_http_draft_v2", lambda *_args: None)
    original = jobs._persist_progress
    def persist(*args):
        original(*args)
        records = args[-1].get("group_attempts", [])
        if records and records[0].get("_provider_output") and not interrupted:
            interrupted.append(True)
            raise ParserVersionError("parser_workbench_lease_lost")
    monkeypatch.setattr(jobs, "_persist_progress", persist)
    async def completion(profile, key, text, guide, output_model, check):
        check(); sent.append(output_model)
        return output_model.model_validate(wire_value())
    monkeypatch.setattr(worker, "request_completion", completion)
    identifier = enqueue(client, session)
    assert run(client, settings)
    with client.app.state.session_factory() as db:
        row = db.get(ParserWorkbenchJob, identifier)
        if field == "generation_schema_policy":
            document = common._decrypt(client.app.state.crypto, row.request_ciphertext)
            document["generation_schema_policy"]["version"] = "unrecognized"
            row.request_ciphertext = client.app.state.crypto.encrypt_text(common.canonical(document))
        else:
            result = common._decrypt(client.app.state.crypto, row.result_ciphertext)
            value = result["group_attempts"][0]["_generation_outputs"]["1"]
            if field == "wire_profile": value["generation_schema"]["profile"] = "json_or_raw"
            elif field == "wire_output": value["model_proposal"]["match"] = {"all": [{"kind": "starts_with", "value": "GET "}]}
            else: value["assembled_proposal"]["match"] = {"all": [{"kind": "starts_with", "value": "GET "}]}
            # Hash consistency alone cannot authorize another schema/assembly.
            value["checkpoint_hash"] = common.digest({key: item for key, item in value.items() if key != "checkpoint_hash"})
            row.result_ciphertext = client.app.state.crypto.encrypt_text(common.canonical(result))
        row.status, row.error_code, row.completed_at = "pending", None, None
        db.commit()
    assert run(client, settings)
    with client.app.state.session_factory() as db:
        row = db.get(ParserWorkbenchJob, identifier)
        assert row.status == "failed" and row.error_code == "parser_workbench_frozen_request_mismatch"
        assert row.metadata_json["call_count"] == len(sent) == 1


@pytest.mark.parametrize("rounds,parents,calls", [(1, 2, 5), (2, 1, 8)])
def test_child_groups_and_second_round_keep_the_same_narrow_generation_boundary(client, settings, monkeypatch, rounds, parents, calls):
    from test_parser_iterative_pools import mixed_session
    from test_parser_auto_authoring import rule
    session, sent = mixed_session(client, wrappers=rounds + 1, parents=parents), []
    # Keep the model path even for uniform residual groups so this verifies the
    # child provider schema as well as pool bookkeeping and exact call budgets.
    monkeypatch.setattr(parser_http_drafts_v2, "compile_http_draft_v2", lambda *_args: None)
    async def completion(profile, key, text, guide, output_model, check):
        check(); document = json.loads(text); sent.append((output_model, document))
        if output_model is jobs.DiscoveryOutput:
            return output_model.model_validate({"groups": [{"group_id": "residual", "name": "Synthetic residual",
                "waf_vendor": "SyntheticVendor", "case_ids": [sample["case_id"] for sample in document["samples"]],
                "content_scope": "http_request", "framing": {"kind": "none"}}], "unclassified_case_ids": []})
        pointer = "/request"
        if document["group"]["group_id"].startswith("iter_"):
            pointer = "/alternate" if any("alternate" in json.loads(sample["raw_payload"]) for sample in document["samples"]) else "/third"
        value = rule(pointer); value["schema_version"] = "parser-rule-generation-v1"
        assert output_model is JsonCompatibleRuleGeneration
        return output_model.model_validate(value)
    monkeypatch.setattr(worker, "request_completion", completion)
    identifier = enqueue(client, session, auto=True)
    assert run(client, settings)
    _, result, metadata, status, frozen = documents(client, session, identifier)
    assert status == "completed", (result, metadata)
    # Contract 11 adds no calls: initial phase repairs and the same two pools
    # have exactly the previous logical budget. Uniform child model calls are
    # forced above instead of allowing the normal zero-call code draft.
    assert metadata["call_count"] == len(sent) == calls + 1
    assert metadata["call_limit"] == parents + 18
    assert result["global_progress"]["round"] == rounds
    assert result["global_progress"]["passed"] == result["global_progress"]["total"]
    for record in result["group_attempts"]:
        for entry in record["attempts"]:
            if entry.get("attempt") is not None:
                assert entry["generation_schema"]["profile"] == "json_or_raw"
                assert entry["model_proposal"]["schema_version"] == "parser-rule-generation-v1"
                assert entry["assembled_proposal"]["schema_version"] == "parser-rule-proposal-v3"
    sent_payloads = {sample["raw_payload"] for _, document in sent for sample in document.get("samples", [])}
    assert not sent_payloads & {case["raw_payload"] for case in frozen["cases"] if case["role"] == "holdout"}


def test_targeted_correction_uses_narrow_wire_and_preserves_actual_model_vs_inspected_v3(client, settings, monkeypatch):
    from app.services import parser_iterative_authoring as previous
    from app.services.parser_authoring_semantics import MATCH_CONTRADICTION_CODE
    from app.services.parser_workbench_diagnostics import WorkbenchOutputError
    session, sent, validation = create(client), [], []
    monkeypatch.setattr(parser_http_drafts_v2, "compile_http_draft_v2", lambda *_args: None)
    original = previous.validate_match_conditions
    def reject_once(value):
        validation.append(True)
        if len(validation) == 1:
            raise WorkbenchOutputError(MATCH_CONTRADICTION_CODE, "rule_validation", previous_rule=value,
                issues=[{"field": "match.all", "type": MATCH_CONTRADICTION_CODE}])
        return original(value)
    monkeypatch.setattr(previous, "validate_match_conditions", reject_once)
    async def completion(profile, key, text, guide, output_model, check):
        check(); sent.append((output_model, json.loads(text), guide))
        return output_model.model_validate(wire_value(scope="body_only" if len(sent) == 2 else "http_request"))
    monkeypatch.setattr(worker, "request_completion", completion)
    identifier = enqueue(client, session)
    assert run(client, settings)
    _, result, metadata, status, _ = documents(client, session, identifier)
    assert status == "completed" and metadata["call_count"] == len(sent) == 2
    assert [item[0] for item in sent] == [RegexRuleGeneration, RegexRuleGeneration]
    assert "match_repair" in sent[1][1]
    assert "parser-rule-generation-v1" in sent[1][2]
    entry = result["group_attempts"][0]["attempts"][-1]
    assert entry["model_proposal"]["content_scope"] == entry["assembled_proposal"]["content_scope"] == "body_only"
    assert entry["proposal"]["content_scope"] == "http_request"
    assert set(entry["server_preserved_fields"]) == {"extract", "capture", "content_scope", "framing"}


def body_session(client, *, wrapped):
    login(client)
    identifiers = sources(client, tuple("/sample" + str(index) for index in range(8)))
    words = ("alpha", "beta", "gamma", "delta", "epsilon", "zeta", "eta", "theta")
    with client.app.state.session_factory() as db:
        for index, identifier in enumerate(identifiers):
            raw = json.dumps({"capture": "synthetic body " + words[index]}) if wrapped else json.dumps({"message": "business data " + words[index]})
            db.get(Analysis, identifier).payload_ciphertext = client.app.state.crypto.encrypt_text(raw)
        db.commit()
    response = client.post(PREFIX + "/sessions", json={"workbench_version": 2, "source": {"analysis_ids": identifiers}})
    assert response.status_code == 201, response.text
    session = response.json()
    response = client.post(PREFIX + f"/sessions/{session['id']}/groups", json={"expected_revision": session["revision"],
        "groups": [{"group_id": "body", "name": "Synthetic body", "waf_vendor": "SyntheticVendor",
            "case_ids": [case["case_id"] for case in session["cases"] if case["role"] == "authoring"],
            "content_scope": "body_only", "framing": {"kind": "none"},
            "format_confirmation": {"scope": False, "framing": True}}]})
    assert response.status_code == 200, response.text
    return response.json()


@pytest.mark.parametrize("wrapped", [False, True])
def test_json_business_body_and_json_string_wrapped_body_both_remain_supported(client, settings, monkeypatch, wrapped):
    session, sent = body_session(client, wrapped=wrapped), []
    async def completion(profile, key, text, guide, output_model, check):
        check(); sent.append(output_model)
        value = wire_value(pointer="/capture" if wrapped else None, scope="body_only")
        if not wrapped:
            value["match"] = {"kind": "regex_match", "pattern": r"^\{"}
        return output_model.model_validate(value)
    monkeypatch.setattr(worker, "request_completion", completion)
    identifier = enqueue(client, session)
    assert run(client, settings)
    _, result, metadata, status, _ = documents(client, session, identifier)
    assert status == "completed", (result, metadata)
    assert metadata["call_count"] == 1 and sent == [JsonCompatibleRuleGeneration]
    value = result["groups"][0]
    assert value["rule"]["extract"] == ({"kind": "json_string", "json_pointer": "/capture"} if wrapped else {"kind": "raw_payload"})
    assert value["format_confirmation"]["scope"] is False and not detail(client, session)["rules_locked"]


def test_application_rejects_final_candidate_disconnected_from_actual_model_wire(client, settings, monkeypatch):
    session = create(client)
    with client.app.state.session_factory() as db:
        _, state = common.documents(db.get(ParserWorkbench, session["id"]), client.app.state.crypto)
        before = deepcopy(state)
    monkeypatch.setattr(parser_http_drafts_v2, "compile_http_draft_v2", lambda *_args: None)
    async def completion(profile, key, text, guide, output_model, check):
        check(); return output_model.model_validate(wire_value())
    monkeypatch.setattr(worker, "request_completion", completion)
    identifier = enqueue(client, session)
    assert run(client, settings)
    _, result, _, status, _ = documents(client, session, identifier)
    assert status == "completed"
    with client.app.state.session_factory() as db:
        job = db.get(ParserWorkbenchJob, identifier)
        workbench = db.get(ParserWorkbench, session["id"])
        authoring.prepare_application(workbench, deepcopy(before), deepcopy(result), job, client.app.state.crypto)
        changed = deepcopy(result)
        group = changed["groups"][0]
        group["rule"]["reason_ko"] = "A different synthetic candidate"
        state = changed["_auto_state"]
        state["authoring_result_hashes"][group["group_id"]] = state["regression_hashes"][group["group_id"]] = common.digest(group["rule"])
        state["success_snapshots"][group["group_id"]] = common.digest(group)
        with pytest.raises(ParserVersionError, match="parser_workbench_frozen_request_mismatch"):
            authoring.prepare_application(workbench, deepcopy(before), changed, job, client.app.state.crypto)
