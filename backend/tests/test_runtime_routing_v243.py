"""Exercise the capture framing candidate through the normal Test worker."""

import json
from types import SimpleNamespace

import httpx
import pytest

from app import worker, worker_entrypoint_embeddings
from app.agent.legacy_prompts_v243 import FIXED_INSTRUCTIONS, FIXED_RULES_VERSION, PRIMARY_ROLE, VERIFIER_ROLE
from app.models import AgentRun, Analysis
from app.services.parser_engine import BODY_AWARE_HTTP_ENGINE
from app.services import worker_coordinator_v243, worker_runtime_v242, worker_runtime_v243
from test_agent_openai import completion, install_http
from test_candidate_configurations import candidate, direct
from test_flat_evidence_v228 import wire
from test_source_repair_length_recovery_v239 import stage, user_document


@pytest.mark.parametrize("version", ["waf-system-v2.39", "waf-system-v2.42"])
def test_existing_pins_delegate_to_the_frozen_dispatcher(monkeypatch, version):
    monkeypatch.setattr(worker_runtime_v243, "load_analysis_prompt",
                        lambda *_: SimpleNamespace(fixed_rules_version=version))
    recorded = []
    monkeypatch.setattr(worker_runtime_v242, "process_moduagent",
                        lambda *args, **kwargs: recorded.append((args, kwargs)))
    row = SimpleNamespace(prompt_snapshot_ciphertext="synthetic-snapshot")
    check = object()
    worker_runtime_v243.process_moduagent(None, None, row, "", .75, request_check=check)
    assert recorded == [((None, None, row, "", .75), {"request_check": check})]


def test_compose_entrypoint_uses_new_coordinator():
    assert worker_entrypoint_embeddings.serve_analyses is worker_coordinator_v243.serve


@pytest.mark.usefixtures("registered_vllm_target")
@pytest.mark.parametrize("separator", [" /@/ ", r"\r\n", "#015#012", "#015#12"])
def test_candidate_removes_only_captured_headers_framing_from_both_roles_and_api(
        client, candidate, event_payload, monkeypatch, separator):
    # The same characters inside real JSON are ordinary supplied values and
    # remain available in the original-coordinate catalog.
    literal = "/@/"
    body = json.dumps({"aggregation": "count(*)", "filter": "region|status", "label": literal})
    lines = ["POST /reports HTTP/1.1", "Host: example.test", "Content-Type: application/json", ""]
    raw = separator.join([*lines, body])
    excluded = []
    position = 0
    for line in lines:
        position += len(line)
        excluded.append((position, position + len(separator)))
        position += len(separator)

    catalog = client.post("/api/v1/admin/parsers/bundled-candidates")
    assert catalog.status_code == 200
    parser = next(item for item in catalog.json()["items"] if item["engine_version"] == BODY_AWARE_HTTP_ENGINE)
    configuration = {**candidate, "parser_version_id": parser["id"], "evidence_editor_enabled": False,
                     "evidence_editor_profile_id": None}
    queued = direct(client, {**event_payload, "payload": raw, "vendor_score": 2}, configuration)
    assert queued.status_code == 202, queued.text
    identifier = queued.json()["items"][0]["analysis_id"]

    documents, instructions = [], []
    summary = "요청 본문에서 조회 집계와 필터 항목을 지정했습니다."

    def respond(request, _count):
        assert stage(request) == "analysis"
        instructions.append(next(message["content"] for message in json.loads(request.content)["messages"]
                                 if message["role"] == "system"))
        document = user_document(request)
        documents.append(document)
        items = [item for item in document["evidence_candidates"]["items"] if item["field"] == "payload"]
        assert items and all(raw[item["start"]:item["end"]] == item["excerpt"] for item in items)
        assert not any(item["start"] < end and start < item["end"]
                       for item in items for start, end in excluded)
        assert all(any(needle in item["excerpt"] for item in items)
                   for needle in (literal, "count(*)", "region|status"))
        chosen = next(item for item in items if "count(*)" in item["excerpt"])
        result = wire()
        result.update(verdict="false_positive", confidence_score=.61, decision_issue=None, summary_ko=summary)
        result["threat_analysis"]["severity"] = "NONE"
        result["evidence"] = [{"evidence_id": "e1", "source_id": chosen["source_id"],
                               "interpretation_ko": "집계 옵션을 값으로 전달한 조회 요청입니다.",
                               "supports": "normal_request", "related_evidence_ids": []}]
        return httpx.Response(200, json=completion(json.dumps(result)))

    requests, _ = install_http(monkeypatch, respond)
    app = client.app.state
    with app.session_factory() as db:
        row = worker.claim_next(db, "synthetic-v243", 60, purpose="test")
        assert row.id == identifier
        owner, attempt = row.lease_owner, row.attempt_count
    worker_coordinator_v243.run_analysis(app.session_factory, app.crypto, app.settings, identifier, owner, attempt)
    with app.session_factory() as db:
        row = db.get(Analysis, identifier)
        assert row.status == "completed", row.error_code
        assert app.crypto.decrypt_text(row.payload_ciphertext) == raw
        run = db.query(AgentRun).filter_by(analysis_id=row.id).one()
        input_step = next(step for step in run.steps if step.step_type == "agent_input")
        stored = json.loads(app.crypto.decrypt_text(input_step.output_ciphertext))
        assert json.loads(stored["user_input"]) == documents[0]

    assert len(requests) == 2 and documents[0] == documents[1]
    assert all(FIXED_INSTRUCTIONS in value and "count(*)" in value for value in instructions)
    assert PRIMARY_ROLE in instructions[0] and VERIFIER_ROLE in instructions[1]
    public = client.get(f"/api/v1/analyses/{identifier}?result_version=v3")
    assert public.status_code == 200, public.text
    result = public.json()["result"]
    assert result["policy"]["fixed_rules_version"] == FIXED_RULES_VERSION
    assert result["summary_ko"] == summary and result["evidence"]
    for evidence in result["evidence"]:
        assert "count(*)" in evidence["excerpt"]
        for span in evidence["source_spans"]:
            assert raw[span["start"]:span["end"]] == evidence["excerpt"]
