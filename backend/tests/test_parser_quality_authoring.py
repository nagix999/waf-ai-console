"""Synthetic v12 generation checks through the API, worker and wire schema."""
import json

import pytest

from app.services import parser_http_drafts_v2, parser_schema_authoring, parser_workbench
from app.services.parser_http_authoring_quality import FIELD_ISSUE, MATCH_ISSUE
from test_parser_code_first_authoring import create, detail, documents, enqueue
from test_parser_generation_schema import wire_value
from test_parser_schema_authoring import deterministic_budget  # noqa: F401
from test_parser_workbench import run
from test_parser_workbench_diagnostics import envelope, wire

pytestmark = pytest.mark.usefixtures("registered_vllm_target")


@pytest.mark.parametrize("separator", ["\r\n", "#015#012"])
def test_model_repairs_broad_match_and_lost_fields_in_same_retry(client, settings, monkeypatch, separator):
    session = create(client, separator=separator, body_size=14)
    monkeypatch.setattr(parser_http_drafts_v2, "compile_http_draft_v2", lambda *_args: None)
    weak = wire_value()
    weak["match"]["pattern"] = r"^(?:GET|POST|PUT|DELETE|PATCH|OPTIONS|HEAD|CONNECT|TRACE) .*"
    if separator == "\r\n":
        weak["extract"] = {"kind": "regex_capture", "pattern": r"^(?P<request>[^\r\n]+)"}

    def respond(_body, document, index):
        if index == 1:
            return envelope(weak)
        repaired = wire_value()
        repaired["match"] = document["common_http_match"]["match"]
        if separator != "\r\n":
            repaired["framing"] = {"kind": "capture_layout", "line_separator": separator, "terminal_marker": None}
        return envelope(repaired)

    calls = wire(monkeypatch, respond)
    identifier = enqueue(client, session)
    assert run(client, settings)
    request, result, metadata, status, frozen = documents(client, session, identifier)
    assert status == "completed", result["group_attempts"]
    assert request["rule_contract_version"] == 12
    assert request["http_authoring_quality_policy"] == result["http_authoring_quality_policy"] == parser_schema_authoring.HTTP_QUALITY_POLICY
    assert metadata["call_count"] == len(calls) == 2
    assert parser_schema_authoring.HTTP_QUALITY_INSTRUCTIONS.strip() in calls[0]["body"]["messages"][0]["content"]
    assert calls[0]["document"]["common_http_match"]["match"]["kind"] == "regex_match"
    feedback = calls[1]["document"]["correction_feedback"]
    assert {"field": "match", "type": MATCH_ISSUE} in feedback["issues"]
    fields = {issue["field"] for issue in feedback["issues"] if issue["type"] == FIELD_ISSUE}
    assert {"headers", "body"} <= fields
    assert {case["raw_payload"] for case in frozen["cases"] if case["role"] == "holdout"}.isdisjoint(
        sample["raw_payload"] for request in calls for sample in request["document"]["samples"])
    assert all(case["raw_payload"] not in json.dumps(metadata) for case in frozen["cases"])
    original, repaired = result["group_attempts"][0]["attempts"]
    assert original["model_proposal"] == weak and repaired["code"] == "ok"
    assert result["global_progress"]["passed"] == result["global_progress"]["total"]
    assert not detail(client, session)["rules_locked"]


def test_repeated_method_only_pattern_never_qualifies(client, settings, monkeypatch):
    session = create(client)
    monkeypatch.setattr(parser_http_drafts_v2, "compile_http_draft_v2", lambda *_args: None)
    calls = wire(monkeypatch, lambda *_args: envelope(wire_value()))
    identifier = enqueue(client, session)
    assert run(client, settings)
    _, result, metadata, status, _ = documents(client, session, identifier)
    assert status == "failed" and metadata["call_count"] == len(calls) == 3
    assert result["groups"][0]["generation_status"] == "failed"
    assert result["global_progress"]["passed"] == 0
    assert all(row["match_code"] == MATCH_ISSUE for row in result["global_progress"]["cases"])


def test_code_draft_with_serialized_headers_and_body_stays_local(client, settings, monkeypatch):
    session = create(client, separator="#015#012", body_size=20)
    calls = wire(monkeypatch, lambda *_args: pytest.fail("Reused code draft is sufficient"))
    identifier = enqueue(client, session)
    assert run(client, settings)
    request, result, metadata, status, _ = documents(client, session, identifier)
    assert status == "completed", result["group_attempts"]
    assert request["rule_contract_version"] == 12 and metadata["call_count"] == len(calls) == 0
    assert result["groups"][0]["proposal_source"] == "code"


@pytest.mark.parametrize("code, regroup", [(FIELD_ISSUE, True), (MATCH_ISSUE, False)])
def test_only_structural_field_failures_qualify_for_regrouping(code, regroup):
    from app.services.parser_iterative_authoring import IterativeAuthoring

    group = {"group_id": "http", "case_ids": ["first", "second"], "rule": wire_value()}
    authoring = object.__new__(IterativeAuthoring)
    authoring.groups = {"http": group}
    authoring.aliases = {"first": "c001", "second": "c002"}
    authoring.samples = {"c001": {"case_id": "c001"}, "c002": {"case_id": "c002"}}
    authoring.attempts = {"http": {"attempts": [{"stage": "authoring"}]}}
    authoring.state = {"accepted_groups": [], "authoring_result_hashes": {"http": parser_workbench.digest(group["rule"])},
        "authoring_results": {"http": [{"case_id": "first", "status": "passed"},
                                       {"case_id": "second", "status": "failed", "code": code}]}}

    samples, parents = authoring.eligible()

    assert samples == ([{"case_id": "c002", "previous_group_id": "http"}] if regroup else [])
    assert parents == ({"http": group} if regroup else {})
