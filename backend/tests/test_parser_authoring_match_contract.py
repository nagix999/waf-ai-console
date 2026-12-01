"""Synthetic match-logic corrections; all model transport stays mocked."""
from copy import deepcopy
import json

import pytest

from app.models import ParserWorkbenchJob
from app.services import parser_auto_authoring as automatic
from app.services import parser_http_drafts as compiler
from app.services import parser_workbench as common, parser_workbench_jobs as worker
from app.services import parser_workbench_jobs_v2 as jobs
from app.services.parser_authoring_semantics import MATCH_CONTRADICTION_CODE, MATCH_SEMANTICS_POLICY
from app.services.parser_authoring_repair import MATCH_REPAIR_INSTRUCTIONS, MATCH_REPAIR_POLICY
from test_parser_code_first_authoring import create, detail, documents, enqueue
from test_parser_workbench import run

pytestmark = pytest.mark.usefixtures("registered_vllm_target", "legacy_parser_code_first_contract")


def proposal(*, conflicting=False):
    return {"schema_version": "parser-rule-proposal-v3", "name": "Synthetic HTTP",
        "content_scope": "http_request", "framing": {"kind": "none"},
        "match": {"all": [{"kind": "starts_with", "value": "GET "},
            {"kind": "starts_with", "value": "POST "}]} if conflicting else {
            "all": [{"kind": "regex_match", "pattern": r"^[A-Z]+ "}]},
        "extract": {"kind": "raw_payload"}, "capture": {"line_endings": "actual",
            "request_line_whitespace": "strict", "skip_leading_blank_lines": False},
        "reason_ko": "Synthetic common capture", "limitations_ko": "Needs independent review"}


@pytest.fixture(autouse=True)
def deterministic_inspection(monkeypatch):
    from app.services import parser_authoring_guidance, parser_rule_engine
    class Budget:
        def check(self):
            pass
    monkeypatch.setattr(parser_rule_engine, "_Budget", Budget)
    monkeypatch.setattr(parser_authoring_guidance, "_Budget", Budget)


@pytest.mark.parametrize("contract", [7, 8, 9])
def test_new_match_semantics_are_frozen_and_old_code_first_jobs_keep_prior_feedback(
    client, settings, monkeypatch, contract,
):
    session, sent, instructions_seen, inspected = create(client), [], [], []
    identifier = enqueue(client, session)
    if contract in (7, 8):
        with client.app.state.session_factory() as db:
            row = db.get(ParserWorkbenchJob, identifier)
            document = common._decrypt(client.app.state.crypto, row.request_ciphertext)
            assert document["rule_contract_version"] == 9
            document["rule_contract_version"] = contract
            document["code_first_policy"] = deepcopy(automatic.CODE_FIRST_POLICY)
            document.pop("match_repair_policy")
            if contract == 7:
                document.pop("match_semantics_policy")
            row.request_ciphertext = client.app.state.crypto.encrypt_text(common.canonical(document))
            db.commit()
    monkeypatch.setattr(compiler, "compile_http_draft", lambda *_args: None)
    original_inspect = automatic.AutoAuthoring.inspect
    async def inspect(self, group, samples, **kwargs):
        inspected.append(deepcopy(group["rule"]["match"]))
        return await original_inspect(self, group, samples, **kwargs)
    monkeypatch.setattr(automatic.AutoAuthoring, "inspect", inspect)
    async def completion(profile, key, text, instructions, output_model, check):
        check(); sent.append(json.loads(text)); instructions_seen.append(instructions)
        return output_model.model_validate(proposal(conflicting=len(sent) == 1))
    monkeypatch.setattr(worker, "request_completion", completion)
    assert run(client, settings)
    request, result, metadata, status, frozen = documents(client, session, identifier)
    assert status == "completed" and metadata["call_count"] == len(sent) == 2
    assert metadata["call_limit"] == 3
    assert {sample["raw_payload"].split(" ")[0] for sample in request["samples"]} == {"GET", "POST"}
    assert all(value["samples"] == request["samples"] for value in sent)
    assert all(case["case_id"] not in json.dumps(sent) for case in frozen["cases"] if case["role"] == "holdout")
    feedback = sent[1]["correction_feedback"]
    assert feedback["previous_rule"] == proposal(conflicting=True)
    if contract in (8, 9):
        assert request["match_semantics_policy"] == result["match_semantics_policy"] == MATCH_SEMANTICS_POLICY
        assert instructions_seen == ([jobs.SEMANTIC_RULE_INSTRUCTIONS] * 2 if contract == 8 else
            [jobs.SEMANTIC_RULE_INSTRUCTIONS, MATCH_REPAIR_INSTRUCTIONS])
        assert sent[1]["correction_code"] == MATCH_CONTRADICTION_CODE
        assert feedback["stage"] == "rule_validation"
        assert feedback["issues"] == [{"field": "match.all", "type": MATCH_CONTRADICTION_CODE}]
        # The contradictory proposal is not inspected, weakened or installed.
        assert inspected == [proposal()["match"]]
        first = result["group_attempts"][0]["attempts"][0]
        assert first["code"] == MATCH_CONTRADICTION_CODE and first["stage"] == "rule_validation"
        if contract == 9:
            assert request["match_repair_policy"] == result["match_repair_policy"] == MATCH_REPAIR_POLICY
            plan = sent[1]["match_repair"]
            assert plan["conflicting_condition_indexes"] == [[0, 1]] and plan["condition_index_base"] == 0
            assert plan["allowed_change"] == "match" and plan["preserved_fields"]["extract"] == proposal()["extract"]
            assert plan["observed_match_candidate"]["validation_scope"] == "matching_only"
            assert plan["observed_match_candidate"]["checked_sample_count"] == len(request["samples"])
            assert len(instructions_seen[1]) < len(instructions_seen[0])
        else:
            assert "match_repair" not in sent[1]
    else:
        assert "match_semantics_policy" not in request and "match_semantics_policy" not in result
        assert instructions_seen == [jobs.FEEDBACK_RULE_INSTRUCTIONS] * 2
        assert sent[1]["correction_code"] == "parser_workbench_authoring_failed"
        assert inspected == [proposal(conflicting=True)["match"], proposal()["match"]]
    assert result["groups"][0]["rule"]["match"] == proposal()["match"]
    assert not result["_auto_state"]["regroup_attempted"]


@pytest.mark.parametrize("auto", [False, True])
def test_impossible_prefixes_use_existing_repairs_without_fabricated_sample_failures(
    client, settings, monkeypatch, auto,
):
    session, sent = create(client), []
    identifier = enqueue(client, session, auto=auto)
    monkeypatch.setattr(compiler, "compile_http_draft", lambda *_args: None)
    async def inspect(*_args, **_kwargs):
        pytest.fail("A contradictory proposal cannot enter HTTP inspection")
    monkeypatch.setattr(automatic.AutoAuthoring, "inspect", inspect)
    async def completion(profile, key, text, instructions, output_model, check):
        check(); sent.append(json.loads(text))
        return output_model.model_validate(proposal(conflicting=True))
    monkeypatch.setattr(worker, "request_completion", completion)
    assert run(client, settings)
    request, result, metadata, status, _ = documents(client, session, identifier)
    assert status == "failed" and metadata["call_count"] == len(sent) == 3
    assert metadata["call_limit"] == (11 if auto else 3)
    assert result["_auto_state"]["initial_repairs"] == 2
    assert not result["_auto_state"]["regroup_attempted"]
    assert result["_auto_state"]["authoring_results"] == {}
    assert result["live_progress"]["checked"] == result["live_progress"]["failed"] == 0
    assert all(case["status"] == "pending" for case in result["live_progress"]["cases"])
    assert all(value["samples"] == request["samples"] for value in sent)
    record = result["group_attempts"][0]
    assert [item["code"] for item in record["attempts"]] == [MATCH_CONTRADICTION_CODE] * 3
    assert all(item["failed_sample_ids"] == [] for item in record["attempts"])
    assert metadata["diagnostics"]["last_error_code"] == MATCH_CONTRADICTION_CODE
    current = detail(client, session)
    blockers = current["workflow_summary"]["blockers"]
    assert any(item["code"] == "generation_failed" and item["failure_kinds"] == ["matching"] for item in blockers)


@pytest.mark.parametrize("change", ["missing", "unknown"])
def test_frozen_match_policy_mismatch_is_rejected_before_any_model_call(client, settings, monkeypatch, change):
    session = create(client)
    identifier = enqueue(client, session)
    with client.app.state.session_factory() as db:
        row = db.get(ParserWorkbenchJob, identifier)
        document = common._decrypt(client.app.state.crypto, row.request_ciphertext)
        if change == "missing":
            document.pop("match_semantics_policy")
        else:
            document["match_semantics_policy"]["version"] = "unrecognized-version"
        row.request_ciphertext = client.app.state.crypto.encrypt_text(common.canonical(document))
        db.commit()
    async def forbidden(*_args, **_kwargs):
        pytest.fail("An unknown authoring policy cannot reach a model")
    monkeypatch.setattr(worker, "request_completion", forbidden)
    assert run(client, settings)
    with client.app.state.session_factory() as db:
        row = db.get(ParserWorkbenchJob, identifier)
        assert row.status == "failed" and row.error_code == "parser_workbench_frozen_request_mismatch"
        assert row.metadata_json["call_count"] == 0
