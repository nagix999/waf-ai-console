"""Exercise the real candidate, HTTP codec, worker, encrypted trace and core v3 API offline."""
import json

import httpx
import pytest
from sqlalchemy import select

from app import worker
from app.agent import legacy_prompts_v250, legacy_prompts_v251, prompts
from app.models import AgentRun, AgentStep, Analysis
from app.services import worker_coordinator_stable
from app.services.parser_engine import ENVELOPE_HTTP_ENGINE
from test_agent_openai import completion, install_http
import test_candidate_configurations as candidate_cases
from test_flat_evidence_v228 import wire
from test_source_repair_length_recovery_v239 import user_document


candidate = candidate_cases.candidate
TP, FP, HOLD = "true_positive", "false_positive", "inconclusive"
DIRECTION = {TP: "attack_request", FP: "normal_request", HOLD: "context"}
SEVERITY = {TP: "HIGH", FP: "NONE", HOLD: "UNKNOWN"}
EXPLANATIONS = {
    TP: ("file=../../private.csv",
         "보고서 파일명에 상위 경로 이동이 두 번 들어 있어 보고서 디렉터리 밖의 파일을 지정하려는 시도입니다."),
    FP: ("columns=count(*)&groupBy=day",
         "집계 열에 count(*)를 넣고 날짜별로 묶도록 지정해 일별 건수를 산출하는 보고서 조회와 맞습니다."),
}


def response_for(verdict, role, source, scenario):
    data = wire()
    data.update(verdict=verdict, confidence_score=.42 if verdict == HOLD else .93,
                summary_ko=f"{role} 요청 해석", decision_issue=None)
    if scenario == "low" and role == "primary":
        data["confidence_score"] = .5
    data["threat_analysis"].update(severity=SEVERITY[verdict], category=role)
    data["signature_assessment"].update(relation="mismatch", uncertainty_ko=None,
                                         mismatched_points=[f"{role} 관측 차이"])
    support = "attack_request" if scenario == "opposite" and verdict == HOLD else DIRECTION[verdict]
    data["evidence"] = [{"evidence_id": "e1", "source_id": source,
                         "interpretation_ko": f"{role} 요청의 용도를 해석했습니다.",
                         "supports": support, "related_evidence_ids": []}]
    if scenario == "simple" and verdict in EXPLANATIONS:
        data["evidence"][0]["interpretation_ko"] = EXPLANATIONS[verdict][1]
    if scenario == "condition" and verdict == HOLD:
        data["decision_issue"] = {"point_ko": "처리 범위 판단", "evidence_ids": ["e1"],
                                  "missing_condition_ko": "해당 값의 처리 규칙 확인이 필요합니다."}
    return data


@pytest.mark.usefixtures("registered_vllm_target")
@pytest.mark.parametrize("first,second,scenario,expected,adopted,reason", [
    (TP, HOLD, "simple", TP, "primary", "other_role_abstained"),
    (FP, HOLD, "simple", FP, "primary", "other_role_abstained"),
    (HOLD, TP, "simple", TP, "verifier", "other_role_abstained"),
    (HOLD, FP, "simple", FP, "verifier", "other_role_abstained"),
    (HOLD, TP, "condition", HOLD, None, "decision_condition_unresolved"),
    (FP, HOLD, "opposite", HOLD, None, "opposing_evidence"),
    (TP, FP, "disagreement", HOLD, None, "opposite_verdicts"),
    (TP, None, "length", TP, "primary", "technical_verifier_failure"),
    (FP, None, "length", FP, "primary", "technical_verifier_failure"),
    (TP, None, "invalid_json", TP, "primary", "technical_verifier_failure"),
    (TP, None, "connection", TP, "primary", "technical_verifier_failure"),
    (TP, None, "refusal", HOLD, None, "unresolved_verifier_failure"),
    (FP, None, "low", HOLD, None, "required_review_incomplete"),
    (HOLD, FP, "short_body", HOLD, None, "input_integrity_limited"),
    (HOLD, FP, "legacy", HOLD, None, None),
])
def test_candidate_finalization(client, event_payload, candidate, monkeypatch, first, second,
                                scenario, expected, adopted, reason):
    legacy = scenario == "legacy"
    if legacy:
        monkeypatch.setattr(prompts, "TEST_CANDIDATE_RULES", legacy_prompts_v250)
    parser = next(row for row in client.post("/api/v1/admin/parsers/bundled-candidates").json()["items"]
                  if row["engine_version"] == ENVELOPE_HTTP_ENGINE)
    configuration = {**candidate, "parser_version_id": parser["id"], "evidence_editor_enabled": False,
                     "evidence_editor_profile_id": None}
    payload = "sample|test||POST /report HTTP/1.1\r\nHost: demo.test\r\nContent-Length: "
    body = EXPLANATIONS[expected][0] if scenario == "simple" else "item=abc"
    payload += ("40" if scenario == "short_body" else str(len(body))) + "\r\n\r\n" + body
    queued = candidate_cases.direct(client, {**event_payload, "payload": payload, "vendor_score": 2}, configuration)
    assert queued.status_code == 202, queued.text
    identifier = queued.json()["items"][0]["analysis_id"]

    def respond(request, count):
        doc = user_document(request)
        assert doc["input_policy_version"] == "agent-input-v13"
        role = "primary" if count == 1 else "verifier"
        verdict = first if count == 1 else second
        if verdict is None:
            if scenario == "connection":
                raise httpx.ConnectError("synthetic", request=request)
            if scenario == "refusal":
                return httpx.Response(200, json=completion("", refusal="synthetic"))
            if scenario == "invalid_json":
                return httpx.Response(200, json=completion("not json"))
            return httpx.Response(200, json=completion('{"evidence":[', finish_reason="length"))
        source = doc["http_request"]["body"]["source_ids"][0]
        reply = response_for(verdict, role, source, scenario)
        return httpx.Response(200, json=completion(json.dumps(reply)))

    requests, _ = install_http(monkeypatch, respond)
    app = client.app.state
    with app.session_factory() as db:
        row = worker.claim_next(db, "synthetic-v251", 60, purpose="test")
        assert row.id == identifier
        owner, attempt = row.lease_owner, row.attempt_count
    worker_coordinator_stable.run_analysis(app.session_factory, app.crypto, app.settings, identifier, owner, attempt)
    with app.session_factory() as db:
        row = db.get(Analysis, identifier)
        assert row.status == "completed", row.error_code
        steps = {step.step_type: step for step in db.scalars(select(AgentStep).join(AgentRun).where(
            AgentRun.analysis_id == identifier))}
        trace = steps["finalize"].metadata_json.get("verdict_resolution")
        if legacy:
            assert trace is None
        else:
            assert trace == {"policy_version": "security-analysis-policy-v3",
                             "reason": reason, "adopted_role": adopted}
        assert steps["llm_verifier"].status == ("completed" if second else "failed")
        assert row.verdict == expected and row.severity == SEVERITY[expected]
        stored = row.result_json
    if scenario == "connection":
        assert 2 <= len(requests) <= 3
    else:
        assert len(requests) == (2 if second or scenario == "refusal" else 5)
    response = client.get(f"/api/v1/analyses/{identifier}?result_version=v3")
    assert response.status_code == 200, response.text
    result = response.json()["result"]
    assert result["policy"]["disagreement_or_failure_becomes_inconclusive"] is legacy
    assert result["verdict"] == expected and result["verifier"]["agreement"] is False
    assert result["primary"]["verdict"] == first and result["verifier"]["executed"]
    assert "verdict_resolution" not in result
    if second:
        assert result["verifier"]["output"]["verdict"] == second
    else:
        assert result["verifier"]["output"] is None
        assert result["diagnostics"]["roles"]["verifier"]["failure_category"] == {
            "connection": "invocation_failed", "refusal": "model_refusal", "invalid_json": "output_validation_failed",
        }.get(scenario, "output_incomplete")
        assert result["analyst_guidance"]["limitations"]
    if adopted:
        assert not result["diagnostics"]["inconclusive_reasons"]
        selected = stored["primary"] if adopted == "primary" else stored["verifier"]["output"]
        assert stored["policy"]["decision_evidence_ids"] == selected["evidence_ids"]
        for field in ("summary_ko", "signature_assessment", "threat_analysis", "confidence_score"):
            assert result[field] == stored[field] == selected[field]
        assert result["analyst_guidance"]["summary_ko"] == selected["summary_ko"]
        assert any(adopted in {author["role"] for author in item["origins"]}
                   and item["supports"] == DIRECTION[expected] for item in result["evidence"])
        if scenario == "simple":
            assert any(item["interpretation_ko"] == EXPLANATIONS[expected][1]
                       and item["supports"] == DIRECTION[expected] for item in result["evidence"])
    else:
        assert result["diagnostics"]["inconclusive_reasons"]


def test_both_roles_explain_the_direction_of_each_observation():
    assert prompts.TEST_CANDIDATE_RULES is legacy_prompts_v251
    assert legacy_prompts_v251.FIXED_RULES_VERSION != legacy_prompts_v250.FIXED_RULES_VERSION
    assert legacy_prompts_v251.DEFAULT_POLICY_TEXT == legacy_prompts_v250.DEFAULT_POLICY_TEXT
    for text in (legacy_prompts_v250.DEFAULT_POLICY_TEXT, "관리자 정책 예시"):
        before = legacy_prompts_v250.build_role_instructions(text)
        after = legacy_prompts_v251.build_role_instructions(text)
        for old, new in zip(before, after, strict=True):
            # Preserve request-first analysis, linking, output, policy text and the independent role.
            assert new[:new.index("- 각 공격/정상")] == old[:old.index("- interpretation_ko에")]
            assert new[new.index("- 같은 논점은"):] == old[old.index("- 같은 논점은"):]
            assert "관측 사실과 그 사실이 해당 해석을 지지하는 이유" in new
            assert "attack_request는 대상과 동작이 어떻게" in new
            assert "normal_request는 값의 위치와 주변 정보가 어떤 기능이나 업무 흐름에 왜 부합하는지" in new
            assert "꼭 필요한 중립적 사실만 context" in new
            assert "사실 나열이나 판정 반복은 이유가 아니다" in new
            assert len(new) - len(old) < 180
