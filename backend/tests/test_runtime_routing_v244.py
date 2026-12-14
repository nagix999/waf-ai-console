"""Keep compact multipart and historical execution pins on their own runtime."""

import json
from types import SimpleNamespace

import httpx
import pytest

from app import worker, worker_v244
from app.agent import evidence_pipeline_v243, evidence_pipeline_v244, legacy_prompts_v243, legacy_prompts_v244, prompts
from app.models import AgentRun, Analysis
from app.services import worker_coordinator_stable, worker_coordinator_v244, worker_runtime_v243, worker_runtime_v244
from app.services.parser_engine import BODY_AWARE_HTTP_ENGINE
from app.services.prompt_snapshots import PromptSnapshotError
from test_agent_openai import completion, install_http
from test_candidate_configurations import candidate, direct
from test_context_input_v244 import note_parts, request as multipart_request
from test_flat_evidence_v228 import wire
from test_source_repair_length_recovery_v239 import stage, user_document


@pytest.mark.parametrize("version,worker", [
    (legacy_prompts_v243.FIXED_RULES_VERSION, worker_runtime_v243),
    (legacy_prompts_v244.FIXED_RULES_VERSION, worker_v244),
])
def test_compact_multipart_runtime_routes_by_fixed_version(monkeypatch, version, worker):
    monkeypatch.setattr(worker_runtime_v244, "load_analysis_prompt",
                        lambda *_: SimpleNamespace(fixed_rules_version=version))
    calls = []
    monkeypatch.setattr(worker, "process_moduagent", lambda *args, **kwargs: calls.append((args, kwargs)))
    row = SimpleNamespace(prompt_snapshot_ciphertext="synthetic-snapshot")
    check = object()
    worker_runtime_v244.process_moduagent(None, None, row, "", .75, request_check=check)
    assert calls == [((None, None, row, "", .75), {"request_check": check})]


def test_newer_version_fails_closed_on_frozen_v244_runtime(monkeypatch):
    monkeypatch.setattr(worker_runtime_v244, "load_analysis_prompt",
                        lambda *_: SimpleNamespace(fixed_rules_version="waf-system-v2.45"))
    with pytest.raises(PromptSnapshotError):
        worker_runtime_v244.execution_rules(SimpleNamespace(prompt_snapshot_ciphertext="synthetic-snapshot"), None)


def test_compact_multipart_manifest_preserves_previous_files_and_shared_instructions():
    previous = evidence_pipeline_v243.pipeline_artifact()
    current = evidence_pipeline_v244.pipeline_artifact()
    assert previous["sha256"] == "fcec130b8190ba26ae2bc803331de60aaafa6a262e9acd29b9ea270e184eedb2"
    assert current["sha256"] == "6614d973bc89e2733f7696ab6ea3d02dcbc8bb2318998085c66995f58db4b393"
    assert evidence_pipeline_v244.pipeline_for_rules(legacy_prompts_v243.FIXED_RULES_VERSION) == previous
    assert current["version"] == "evidence-pipeline-v24"
    assert current["input_version"] == "agent-input-v9"
    assert current["source_catalog_version"] == previous["source_catalog_version"]
    assert current["relations_version"] == previous["relations_version"]
    assert set(previous["files"].items()) < set(current["files"].items())
    assert {"body_context_v244.py", "input_builder_v244.py"} <= set(current["files"])
    assert legacy_prompts_v244.build_role_instructions("Synthetic policy") == legacy_prompts_v243.build_role_instructions("Synthetic policy")
    with pytest.raises(ValueError, match="evidence_pipeline_snapshot_invalid"):
        evidence_pipeline_v244.validate_pipeline_snapshot(previous, legacy_prompts_v244.FIXED_RULES_VERSION)


@pytest.mark.usefixtures("registered_vllm_target")
@pytest.mark.parametrize("coordinator", [worker_coordinator_v244, worker_coordinator_stable], ids=["archived", "stable"])
def test_named_test_keeps_multipart_context_internal_and_public_quotes_exact(client, candidate, event_payload, monkeypatch, coordinator):
    monkeypatch.setattr(prompts, "TEST_CANDIDATE_RULES", legacy_prompts_v244)
    separator = "#015#12"
    raw = multipart_request(note_parts(separator), separator)
    prepared = client.post("/api/v1/admin/parsers/bundled-candidates")
    assert prepared.status_code == 200
    parser = next(row for row in prepared.json()["items"] if row["engine_version"] == BODY_AWARE_HTTP_ENGINE)
    configuration = {**candidate, "parser_version_id": parser["id"], "evidence_editor_enabled": False,
                     "evidence_editor_profile_id": None}
    queued = direct(client, {**event_payload, "payload": raw, "vendor_score": 2}, configuration)
    assert queued.status_code == 202, queued.text
    identifier = queued.json()["items"][0]["analysis_id"]
    documents, instructions = [], []

    def respond(request, _count):
        assert stage(request) == "analysis"
        instructions.append(next(message["content"] for message in json.loads(request.content)["messages"]
                                 if message["role"] == "system"))
        document = user_document(request)
        documents.append(document)
        sources = {item["source_id"]: item for item in document["evidence_candidates"]["items"] if item["field"] == "payload"}
        anchors = document["body_context_windows"]["multipart_parts"]
        assert len(anchors) == 2
        chosen = None
        for anchor, name, tail in zip(anchors, ("note", "preview"), ("첫 메모의 끝", "둘째 메모의 끝")):
            header = sources[anchor["header_source_id"]]
            value = next(sources[source_id] for source_id in anchor["value_source_ids"] if tail in sources[source_id]["excerpt"])
            assert f'name="{name}"' in header["excerpt"] and anchor["complete"]
            assert value["start"] > header["start"] + 600
            chosen = chosen or value
        reply = wire()
        reply.update(verdict="false_positive", confidence_score=.61, decision_issue=None,
                     summary_ko="폼에서 작성 메모와 미리 보기 값을 전달했습니다.")
        reply["threat_analysis"]["severity"] = "NONE"
        reply["evidence"] = [{"evidence_id": "e1", "source_id": chosen["source_id"],
                              "interpretation_ko": "작성 메모의 내용을 일반 제출 데이터로 담은 폼 요청입니다.",
                              "supports": "normal_request", "related_evidence_ids": []}]
        return httpx.Response(200, json=completion(json.dumps(reply)))

    requests, _ = install_http(monkeypatch, respond)
    app = client.app.state
    with app.session_factory() as db:
        analysis = worker.claim_next(db, "synthetic-v244", 60, purpose="test")
        assert analysis.id == identifier
        owner, attempt = analysis.lease_owner, analysis.attempt_count
    coordinator.run_analysis(app.session_factory, app.crypto, app.settings, identifier, owner, attempt)

    assert len(requests) == 2 and documents[0] == documents[1]
    expected_instructions = legacy_prompts_v243.build_role_instructions("CANDIDATE-INSTRUCTIONS-FIXTURE")
    assert all(expected in sent for expected, sent in zip(expected_instructions, instructions))
    with app.session_factory() as db:
        analysis = db.get(Analysis, identifier)
        assert analysis.status == "completed", analysis.error_code
        run = db.query(AgentRun).filter_by(analysis_id=identifier).one()
        input_step = next(step for step in run.steps if step.step_type == "agent_input")
        stored = json.loads(app.crypto.decrypt_text(input_step.output_ciphertext))
        assert json.loads(stored["user_input"]) == documents[0]
        assert "body_context_windows" not in input_step.metadata_json

    response = client.get(f"/api/v1/analyses/{identifier}?result_version=v3")
    assert response.status_code == 200, response.text
    result = response.json()["result"]
    assert result["schema_version"] == "waf-analysis-v3"
    assert result["policy"]["fixed_rules_version"] == legacy_prompts_v244.FIXED_RULES_VERSION
    assert "body_context_windows" not in result and "multipart_parts" not in response.text
    assert result["evidence"]
    for evidence in result["evidence"]:
        assert 0 < len(evidence["excerpt"]) <= 300
        assert evidence["source_spans"]
        for span in evidence["source_spans"]:
            assert raw[span["start"]:span["end"]] == evidence["excerpt"]
