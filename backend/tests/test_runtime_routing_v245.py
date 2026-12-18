"""Verify the wider original excerpt through a named analysis and public v3."""

import json

import httpx
import pytest

from app import worker, worker_entrypoint_embeddings
from app.agent import (
    evidence_pipeline_v244, evidence_pipeline_v245, evidence_pipeline_v246,
    legacy_prompts_v245, legacy_prompts_v246, legacy_prompts_v247, legacy_prompts_v248, legacy_prompts_v249, legacy_prompts_v250, legacy_prompts_v251, prompts,
)
from app.models import Analysis
from app.services import worker_coordinator_stable
from app.services.parser_engine import BODY_AWARE_HTTP_ENGINE, ENVELOPE_HTTP_ENGINE
from test_agent_openai import completion, install_http
import test_candidate_configurations as candidate_cases
from test_flat_evidence_v228 import wire
from test_source_repair_length_recovery_v239 import stage, user_document
from test_source_units_v245 import FILENAME, TAIL, syslog_csv


candidate = candidate_cases.candidate


def test_current_candidate_keeps_the_exact_previous_pipeline():
    previous = evidence_pipeline_v244.pipeline_artifact()
    assert previous["sha256"] == "6614d973bc89e2733f7696ab6ea3d02dcbc8bb2318998085c66995f58db4b393"
    assert evidence_pipeline_v245.pipeline_for_rules("waf-system-v2.44") == previous
    assert evidence_pipeline_v245.pipeline_artifact()["input_version"] == "agent-input-v10"
    assert worker_entrypoint_embeddings.serve_analyses is worker_coordinator_stable.serve
    assert prompts.TEST_CANDIDATE_RULES is legacy_prompts_v251
    assert evidence_pipeline_v245.pipeline_artifact()["sha256"] == "d76269e83e5ca33ca1cfeafa67de182157d367dd0c71342b59d5323014de6b32"
    assert evidence_pipeline_v246.pipeline_for_rules("waf-system-v2.45") == evidence_pipeline_v245.pipeline_artifact()


@pytest.mark.usefixtures("registered_vllm_target")
@pytest.mark.parametrize("repair_source", [False, True], ids=["direct", "source-repair"])
@pytest.mark.parametrize("rules", [legacy_prompts_v245, legacy_prompts_v246, legacy_prompts_v247, legacy_prompts_v248, legacy_prompts_v249, legacy_prompts_v250, legacy_prompts_v251])
def test_named_test_returns_a_complete_long_source_in_api_v3(client, candidate, event_payload, monkeypatch, repair_source, rules):
    monkeypatch.setattr(prompts, "TEST_CANDIDATE_RULES", rules)
    raw = syslog_csv() + (" /@/  \r\n" if rules is legacy_prompts_v248 else "")
    prepared = client.post("/api/v1/admin/parsers/bundled-candidates")
    assert prepared.status_code == 200
    engine = BODY_AWARE_HTTP_ENGINE
    if rules in (legacy_prompts_v249, legacy_prompts_v250, legacy_prompts_v251):
        engine = ENVELOPE_HTTP_ENGINE
        raw = "device=excluded-tag\r\nPOST /orders HTTP/1.1\r\nHost: example.test\r\n\r\n" + raw + " /@/"
    parser = next(row for row in prepared.json()["items"] if row["engine_version"] == engine)
    configuration = {**candidate, "parser_version_id": parser["id"], "evidence_editor_enabled": False,
                     "evidence_editor_profile_id": None}
    queued = candidate_cases.direct(client, {**event_payload, "payload": raw, "vendor_score": 2}, configuration)
    assert queued.status_code == 202, queued.text
    identifier = queued.json()["items"][0]["analysis_id"]
    submitted = []

    def respond(request, _count):
        current = stage(request)
        document = user_document(request)
        items = document["evidence_candidates"]["items"]
        if rules in (legacy_prompts_v249, legacy_prompts_v250, legacy_prompts_v251):
            assert "excluded-tag" not in json.dumps(document)
            assert any("POST /orders" in item["excerpt"] for item in items)
        if rules in (legacy_prompts_v248, legacy_prompts_v249, legacy_prompts_v250, legacy_prompts_v251):
            assert "/@/" not in json.dumps(document)
            assert any(item["excerpt"].endswith(",recorded") for item in items)
        first = next(item for item in items if FILENAME in item["excerpt"])
        if current == "source_repair":
            assert repair_source
            correction = {"corrections": [{"index": 0, "source_id": first["source_id"]}],
                          "requires_reanalysis": False}
            return httpx.Response(200, json=completion(json.dumps(correction)))
        assert current == "analysis"
        if rules in (legacy_prompts_v250, legacy_prompts_v251):
            structure = document["http_request"]
            assert structure["method"] == "POST" and structure["path"] == "/orders"
            assert structure["header_source_ids"]["host"] and structure["body"]["source_ids"]
            assert document["input_policy_version"] == "agent-input-v13"
        messages = json.loads(request.content)["messages"]
        system = next(message["content"] for message in messages if message["role"] == "system")
        assert rules.FIXED_INSTRUCTIONS in system
        assert (rules.PRIMARY_ROLE if not submitted else rules.VERIFIER_ROLE) in system
        submitted.append(document)
        second = next(item for item in items if TAIL in item["excerpt"])
        assert 300 < len(first["excerpt"]) <= 500 and first["source_id"] != second["source_id"]
        reply = wire()
        reply.update(verdict="false_positive", confidence_score=.61, decision_issue=None,
                     summary_ko="파일 이름과 처리 범위를 포함한 업무 기록입니다.")
        reply["threat_analysis"]["severity"] = "LOW" if rules in (legacy_prompts_v246, legacy_prompts_v247, legacy_prompts_v248) and not repair_source else "NONE"
        source = next(item for item in items if item["field"] == "signature") if repair_source else first
        reply["evidence"] = [{"evidence_id": "e1", "source_id": source["source_id"],
                              "interpretation_ko": "업무 보고서의 파일 이름이 인용 필드에 기록되어 있습니다.",
                              "supports": "normal_request", "related_evidence_ids": []}]
        return httpx.Response(200, json=completion(json.dumps(reply)))

    requests, _ = install_http(monkeypatch, respond)
    app = client.app.state
    with app.session_factory() as db:
        row = worker.claim_next(db, "synthetic-v245", 60, purpose="test")
        assert row.id == identifier
        owner, attempt = row.lease_owner, row.attempt_count
    worker_coordinator_stable.run_analysis(app.session_factory, app.crypto, app.settings, identifier, owner, attempt)
    with app.session_factory() as db:
        row = db.get(Analysis, identifier)
        assert row.status == "completed", row.error_code
    assert len(requests) == (4 if repair_source else 2)
    assert len(submitted) == 2 and submitted[0] == submitted[1]

    response = client.get(f"/api/v1/analyses/{identifier}?result_version=v3")
    assert response.status_code == 200, response.text
    result = response.json()["result"]
    assert result["policy"]["fixed_rules_version"] == rules.FIXED_RULES_VERSION
    assert result["agent"]["parser"]["engine_version"] == engine
    assert "severity_correction" not in response.text
    if rules in (legacy_prompts_v246, legacy_prompts_v247, legacy_prompts_v248) and not repair_source:
        stats = client.post(f"/api/v1/test-runs/{queued.json()['id']}/performance-summary", json={})
        assert stats.status_code == 200
        for role in ("primary", "verifier"):
            failures = stats.json()["roles"][role]["output_failures"]
            assert failures["issue_cases"][0]["type"] == "false_positive_requires_none_severity"
            assert failures["issue_cases"][0]["auto_corrected_cases"] == 1
            assert failures["issue_cases"][0]["recovery_rate"] == 1
    assert result["evidence"] and "body_context_windows" not in result
    for item in result["evidence"]:
        assert FILENAME in item["excerpt"] and 300 < len(item["excerpt"]) <= 500
        assert item["source_spans"]
        for span in item["source_spans"]:
            assert raw[span["start"]:span["end"]] == item["excerpt"]
