"""Restricted output repair with mock provider transports only."""
import asyncio
from copy import deepcopy
import json

import httpx
import pytest

from app.agent.contracts_v238 import SecurityAnalysisOutputV238
from app.agent.executor_v246 import execute_structured_agent
from test_agent_openai import completion, install_http, openai_profile
from test_flat_evidence_v228 import wire, catalog


FP_ERROR = "false_positive_requires_none_severity"
MISMATCH = "signature_mismatch_requires_difference"
DIRECTION = "decisive_verdict_requires_directional_content"


def response(verdict="false_positive", severity="HIGH"):
    value = wire()
    value.update(verdict=verdict, decision_issue=None, interpretation_conflict=False,
                 summary_ko="목록 조회 요청에서 페이지 번호를 지정했습니다.")
    value["evidence"] = [{"source_id": "c1", "evidence_id": "e1", "supports": "normal_request",
                          "related_evidence_ids": [], "interpretation_ko": "페이지 번호를 전달한 일반 목록 조회입니다."}]
    value["threat_analysis"]["severity"] = severity
    return value


def run(monkeypatch, replies, reason="stop", provider="openai"):
    def receive(_request, number):
        output = replies[number - 1]
        return httpx.Response(200, json=completion(output if isinstance(output, str) else json.dumps(output),
                                                  finish_reason=reason if number == 1 else "stop"))
    requests, _ = install_http(monkeypatch, receive)
    options = ({"profile": openai_profile(), "api_key": "synthetic-key"} if provider == "openai" else
               {"profile": openai_profile(provider="vllm", base_url="http://10.0.0.10:8000/v1"),
                "api_key": None, "egress_check": lambda: None})
    call = asyncio.run(execute_structured_agent(**options,
        user_input=json.dumps({"event": {}, "evidence_candidates": catalog()}),
        instructions="Synthetic WAF analysis.", session_id="synthetic", agent_name="waf-primary",
        structured_output_recovery=True, output_model=SecurityAnalysisOutputV238,
        defer_source_support_validation=True, output_validation_max_attempts=len(replies)))
    assert len(requests) == len(replies)
    return call, call.telemetry["output_validation_retry"]["attempts"], requests


@pytest.mark.parametrize("verdict,expected,code", [
    ("false_positive", "NONE", FP_ERROR),
    ("inconclusive", "UNKNOWN", "inconclusive_requires_unknown_severity"),
])
def test_server_fixes_only_severity_after_strict_validation(monkeypatch, verdict, expected, code):
    original = response(verdict)
    call, attempts, _ = run(monkeypatch, [original])
    assert call.succeeded, attempts
    corrected = deepcopy(original)
    corrected["threat_analysis"]["severity"] = expected
    assert call.output.model_dump(mode="json") == corrected
    assert attempts[0]["severity_correction"] == {"type": code, "from": "HIGH", "to": expected}
    assert not attempts[0]["validation_issues"]
    assert original["summary_ko"] not in json.dumps(call.telemetry, ensure_ascii=False)


def test_aggregates_independent_faults_in_one_retry(monkeypatch):
    value = response()
    value["signature_assessment"] = {"relation": "mismatch", "matched_points": [],
                                     "mismatched_points": [], "uncertainty_ko": None}
    value["evidence"][0]["supports"] = "context"
    call, attempts, requests = run(monkeypatch, [value, response(severity="NONE")])
    assert call.succeeded
    problems = attempts[0]["validation_issues"]
    assert sorted(item["type"] for item in problems) == sorted([MISMATCH, DIRECTION, FP_ERROR])
    assert "severity_correction" not in attempts[0]
    feedback = json.dumps(json.loads(requests[1].content)["messages"], ensure_ascii=False)
    assert all(code in feedback for code in (MISMATCH, DIRECTION, FP_ERROR))
    assert value["summary_ko"] not in feedback


@pytest.mark.parametrize("case", ["invalid", "missing", "unsupported", "unknown_source", "conflict",
                                  "true_positive", "bad_condition", "malformed", "duplicate", "length"])
def test_recovery_never_invents_or_downgrades_a_decision(monkeypatch, case):
    value = response()
    if case == "invalid":
        value["threat_analysis"]["severity"] = "SYNTHETIC_UNTRUSTED"
    elif case == "missing":
        del value["threat_analysis"]["severity"]
    elif case in ("unsupported", "unknown_source"):
        value["evidence"][0]["source_id"] = "c3" if case == "unsupported" else "c99"
    elif case == "conflict":
        value["interpretation_conflict"] = True
    elif case == "true_positive":
        value["verdict"] = "true_positive"
        value["threat_analysis"]["severity"] = "NONE"
        value["evidence"][0]["supports"] = "attack_request"
    elif case == "bad_condition":
        value["decision_issue"] = {"evidence_ids": ["e1"], "missing_condition_ko": "권한이 필요합니다.",
                                   "point_ko": "접근 권한"}
    elif case == "malformed":
        value = json.dumps(value)[:-1]
    elif case == "duplicate":
        value = '{"verdict":"false_positive",' + json.dumps(value)[1:]
    call, attempts, _ = run(monkeypatch, [value], reason="length" if case == "length" else "stop")
    assert not call.succeeded and call.output is None, attempts
    assert "severity_correction" not in attempts[0]
    assert "SYNTHETIC_UNTRUSTED" not in json.dumps(attempts)
    if case == "length":
        assert attempts[0]["provider_finish_reason"] == "length" and not attempts[0]["validation_issues"]


def signature_error():
    value = response(severity="NONE")
    value["signature_assessment"] = {"relation": "mismatch", "matched_points": [],
                                     "mismatched_points": [], "uncertainty_ko": None}
    return value


def patch():
    return {"signature_assessment": {**signature_error()["signature_assessment"],
        "mismatched_points": ["요청은 페이지 번호를 지정하며 탐지 설명의 명령을 포함하지 않습니다."]}}


def schema(request):
    return json.loads(request.content)["response_format"]["json_schema"]["schema"]


@pytest.mark.parametrize("provider", ["openai", "vllm"])
def test_signature_retry_accepts_only_the_comparison_and_rechecks_entire_output(monkeypatch, provider):
    value = signature_error()
    call, attempts, requests = run(monkeypatch, [value, patch()], provider=provider)
    assert call.succeeded, attempts
    assert set(schema(requests[1])["properties"]) == {"signature_assessment"}
    assert schema(requests[1])["additionalProperties"] is False
    assert value["summary_ko"] not in json.dumps(json.loads(requests[1].content), ensure_ascii=False)
    assert attempts[1]["repair_scope"] == "signature_assessment"
    assert call.output.model_dump(mode="json") == {**value, **patch()}
    assert call.telemetry["output_validation_retry"]["attempt_count"] == 2


@pytest.mark.parametrize("invalid", [
    {**patch(), "verdict": "true_positive"}, {**patch(), "evidence": []},
    {"signature_assessment": {**patch()["signature_assessment"], "relation": "unknown",
                              "uncertainty_ko": "비교 대상이 다릅니다."}},
    {"signature_assessment": signature_error()["signature_assessment"]}, '{"signature_assessment":',
])
def test_rejected_patch_uses_remaining_budget_for_a_fresh_analysis(monkeypatch, invalid):
    fresh = response(severity="NONE")
    fresh["summary_ko"] = "새로운 전체 분석에서 목록 조회를 확인했습니다."
    call, attempts, requests = run(monkeypatch, [signature_error(), invalid, fresh])
    assert call.succeeded, attempts
    assert attempts[1]["repair_scope"] == "signature_assessment"
    assert attempts[1]["error_code"] == "output_validation_failed"
    assert "repair_scope" not in attempts[2]
    assert set(schema(requests[2])["properties"]) == set(schema(requests[0])["properties"])
    assert call.output.model_dump(mode="json") == fresh


def test_partial_repair_never_extends_or_restarts_the_attempt_budget(monkeypatch):
    call, attempts, requests = run(monkeypatch, [signature_error()] * 4)
    assert not call.succeeded
    assert len(requests) == 4
    assert [item.get("repair_scope") for item in attempts] == [None, "signature_assessment", None, None]
    assert call.telemetry["output_validation_retry"]["stop_reason"] == "attempt_limit"


def test_forbidden_or_unavailable_source_does_not_enter_signature_patch(monkeypatch):
    value = signature_error()
    value["evidence"][0]["source_id"] = "c3"
    call, attempts, requests = run(monkeypatch, [value, response(severity="NONE")])
    assert call.succeeded
    assert "evidence_source_support_forbidden" in {item["type"] for item in attempts[0]["validation_issues"]}
    assert "verdict" in schema(requests[1])["properties"]


def test_collects_both_independent_exact_signature_errors(monkeypatch):
    value = response(severity="NONE")
    value["signature_assessment"] = {**patch()["signature_assessment"], "relation": "exact"}
    corrected = {"signature_assessment": {"relation": "exact", "matched_points": ["요청 대상이 일치합니다."],
                                           "mismatched_points": [], "uncertainty_ko": None}}
    call, attempts, _ = run(monkeypatch, [value, corrected])
    assert call.succeeded
    assert {issue["type"] for issue in attempts[0]["validation_issues"]} == {
        "signature_exact_disallows_mismatch", "signature_exact_requires_match"}


def test_retained_decision_can_only_correct_severity_after_source_validation(monkeypatch):
    from app.agent import grounded_agent_v246
    import test_source_repair_length_recovery_v239 as old
    data = old.case(normal=True)
    reviewed = old.review(verdict="false_positive")
    reviewed["threat_analysis"]["severity"] = "HIGH"
    old.install(monkeypatch, data, reviewed)
    monkeypatch.setattr(old, "worker", grounded_agent_v246)
    call = old.run(data)
    assert call.succeeded and call.output.verdict.value == "false_positive"
    assert call.output.threat_analysis.severity.value == "NONE"
    assert call.telemetry["output_validation_retry"]["attempts"][0]["severity_correction"]["from"] == "HIGH"
    assert call.telemetry["evidence_source_recovery"]["recovered"] is True
    assert old.BAD_CLAIM not in json.dumps(call.output.model_dump(mode="json"))


def test_only_signature_patch_cannot_mask_invalid_source_even_if_supplied_directly():
    from moduagent.output import PydanticOutputCodec
    from app.agent.output_recovery_v246 import RecoveryCodec
    codec = RecoveryCodec(PydanticOutputCodec(SecurityAnalysisOutputV238), output_model=SecurityAnalysisOutputV238,
                          structured_output_recovery=True, user_input=json.dumps({"evidence_candidates": catalog()}),
                          defer_source_support_validation=True)
    original = signature_error()
    original["evidence"][0]["source_id"] = "c3"
    codec.signature_base = original
    with pytest.raises(ValueError):
        codec.decode(json.dumps(patch()))
    assert codec.validation_issues == [{"field": "evidence", "type": "evidence_source_support_forbidden"}]
