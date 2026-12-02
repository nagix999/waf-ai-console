"""Contract 10 synthetic orchestration, provenance and bounded model mocks."""
from copy import deepcopy
import json

import pytest

from app.models import ParserWorkbenchJob
from app.services import parser_workbench_jobs as worker
from app.services import parser_iterative_authoring as iterative
from app.services import parser_workbench as common
from test_parser_code_first_authoring import create, detail, documents, enqueue
from test_parser_workbench import PREFIX, profile, run

pytestmark = pytest.mark.usefixtures("registered_vllm_target", "legacy_parser_iterative_contract")


@pytest.fixture(autouse=True)
def deterministic_budget(monkeypatch):
    from app.services import parser_rule_engine, parser_authoring_guidance
    class Budget:
        def check(self): pass
    monkeypatch.setattr(parser_rule_engine, "_Budget", Budget)
    monkeypatch.setattr(parser_authoring_guidance, "_Budget", Budget)


def two_groups(client):
    session = create(client)
    values = session["groups"][0]["case_ids"]
    response = client.post(PREFIX + f"/sessions/{session['id']}/groups", json={"expected_revision": session["revision"],
        "groups": [{"group_id": identifier, "name": identifier, "waf_vendor": "SyntheticVendor",
            "case_ids": members, "content_scope": "http_request", "framing": {"kind": "none"},
            "format_confirmation": {"scope": True, "framing": True}}
            for identifier, members in (("first", values[:2]), ("second", values[2:]))]})
    assert response.status_code == 200, response.text
    return response.json()


@pytest.mark.parametrize("auto", [False, True])
def test_new_admission_code_success_uses_global_unique_authoring_denominator(client, settings, monkeypatch, auto):
    session = create(client)
    identifier = enqueue(client, session, auto=auto)
    async def forbidden(*_args, **_kwargs):
        pytest.fail("Complete HTTP needs no model or regrouping call")
    monkeypatch.setattr(worker, "request_completion", forbidden)
    assert run(client, settings)
    request, result, metadata, status, frozen = documents(client, session, identifier)
    assert status == "completed", (result, metadata)
    assert request["rule_contract_version"] == 10
    assert request["authoring_strategy_policy"]["version"] == "parser-regex-authoring-v1"
    assert metadata["call_count"] == 0 and metadata["call_limit"] == (19 if auto else 3)
    expected = {case["case_id"] for case in frozen["cases"] if case["role"] == "authoring"}
    value = result["global_progress"]
    assert value["total"] == value["passed"] == value["target_total"] == len(expected)
    assert value["remaining"] == value["failed"] == value["unchecked"] == value["round"] == 0
    assert {row["case_id"] for row in value["cases"]} == expected
    current = detail(client, session)
    assert current["jobs"][0]["summary"]["progress"]["global_progress"] == value
    assert not current["rules_locked"] and not current["workflow_summary"]["can_save"]


def test_equivalent_http_rules_do_not_create_false_regression_and_subset_retry_keeps_verified_successes(client, settings, monkeypatch):
    session = two_groups(client)
    identifier = enqueue(client, session)
    async def forbidden(*_args, **_kwargs):
        pytest.fail("Equivalent regular HTTP groups use zero model calls")
    monkeypatch.setattr(worker, "request_completion", forbidden)
    assert run(client, settings)
    _, result, metadata, status, frozen = documents(client, session, identifier)
    assert status == "completed", (result, metadata)
    current = detail(client, session)
    retained = deepcopy(next(group for group in current["groups"] if group["group_id"] == "second"))
    response = client.post(PREFIX + f"/sessions/{session['id']}/generate", json={"expected_revision": current["revision"],
        "profile_id": current["jobs"][0]["profile_id"], "internal_data_confirmed": True, "group_ids": ["first"]})
    assert response.status_code == 202, response.text
    second_id = response.json()["id"]
    assert run(client, settings)
    request, result, metadata, status, _ = documents(client, session, second_id)
    assert status == "completed", (result, metadata)
    assert request["retained_groups"] == [retained]
    value = result["global_progress"]
    assert value["total"] == value["passed"] == sum(case["role"] == "authoring" for case in frozen["cases"])
    assert value["target_total"] == 2 and value["remaining"] == 0 and metadata["call_count"] == 0
    assert next(group for group in detail(client, session)["groups"] if group["group_id"] == "second") == retained


def test_new_regex_strategy_remains_in_dedicated_match_correction(client, settings, monkeypatch):
    from app.services import parser_http_drafts_v2
    from app.services.parser_iterative_contract import RULE_INSTRUCTIONS, REGEX_REPAIR_INSTRUCTIONS
    from test_parser_authoring_match_contract import proposal
    session, instructions = create(client), []
    monkeypatch.setattr(parser_http_drafts_v2, "compile_http_draft_v2", lambda *_args: None)
    async def completion(profile, key, text, guide, output_model, check):
        check(); instructions.append(guide)
        return output_model.model_validate(proposal(conflicting=len(instructions) == 1))
    monkeypatch.setattr(worker, "request_completion", completion)
    identifier = enqueue(client, session)
    assert run(client, settings)
    _, result, metadata, status, _ = documents(client, session, identifier)
    assert status == "completed" and metadata["call_count"] == 2
    assert instructions == [RULE_INSTRUCTIONS, REGEX_REPAIR_INSTRUCTIONS]
    assert "RE2" in instructions[1] and "포장 표식" in instructions[1]
    assert result["group_attempts"][0]["attempts"][-1]["server_preserved_fields"]


def test_local_match_repair_checkpoint_does_not_spend_an_extra_shared_slot(client, settings, monkeypatch):
    from app.services import parser_http_drafts_v2
    from app.services import parser_workbench_jobs_v2 as jobs
    from app.services.parser_versions import ParserVersionError
    from test_parser_authoring_match_contract import proposal
    session, sent, interrupted = create(client), [], []
    monkeypatch.setattr(parser_http_drafts_v2, "compile_http_draft_v2", lambda *_args: None)
    original = jobs._persist_progress
    def persist(*args):
        original(*args)
        records = args[-1].get("group_attempts", [])
        if records and records[0].get("_match_repair_plan") and not interrupted:
            interrupted.append(True)
            raise ParserVersionError("parser_workbench_lease_lost")
    monkeypatch.setattr(jobs, "_persist_progress", persist)
    async def completion(profile, key, text, guide, output_model, check):
        check(); sent.append(json.loads(text))
        return output_model.model_validate(proposal(conflicting=len(sent) == 1))
    monkeypatch.setattr(worker, "request_completion", completion)
    identifier = enqueue(client, session)
    assert run(client, settings)
    with client.app.state.session_factory() as db:
        row = db.get(ParserWorkbenchJob, identifier)
        assert row.metadata_json["call_count"] == 1
        row.status, row.error_code, row.completed_at = "pending", None, None
        db.commit()
    assert run(client, settings)
    _, result, metadata, status, _ = documents(client, session, identifier)
    assert status == "completed" and metadata["call_count"] == len(sent) == 2
    assert result["_auto_state"]["initial_repairs"] == 1
