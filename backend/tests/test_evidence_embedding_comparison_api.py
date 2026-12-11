"""Admin-only comparison writes, with the real transport on artificial inputs."""

from datetime import timedelta
import json

import httpx
import pytest
from sqlalchemy import select

from app.agent.legacy_prompts_v242 import FIXED_RULES_VERSION, PROMPT_VERSION
from app.models import AccessAudit, AgentRun, AgentStep, Analysis, utcnow
from app.services import bge_embedding_client
from test_core_evidence_meaning_groups import two_role_same_excerpt
from test_validation_data import key, login


STEP_TYPE = "embedding_evidence_comparison"
MODEL = "BAAI/bge-m3"


def save_completed_analysis(client, event, headers, *, legacy=False):
    created = client.post("/api/v1/analyses?wait_seconds=0", headers=headers, json=event)
    assert created.status_code == 202, created.text
    identifier = created.json()["id"]
    result = two_role_same_excerpt()
    if not legacy:
        result["policy"].update(fixed_rules_version=FIXED_RULES_VERSION, prompt_version=f"{PROMPT_VERSION}/policy-1")
    crypto = client.app.state.crypto
    with client.app.state.session_factory() as db:
        analysis = db.get(Analysis, identifier)
        analysis.status, analysis.result_json = "completed", result
        analysis.verdict, analysis.severity = result["verdict"], result["threat_analysis"]["severity"]
        analysis.summary_ko, analysis.confidence_score = result["summary_ko"], result["confidence_score"]
        now = utcnow()
        old_run = AgentRun(analysis_id=identifier, status="completed", created_at=now - timedelta(seconds=10))
        current = AgentRun(analysis_id=identifier, status="completed", created_at=now)
        db.add_all([old_run, current])
        db.flush()
        db.add_all([
            AgentStep(run_id=old_run.id, sequence=8, step_type=STEP_TYPE, name="Older comparison", status="completed",
                      output_ciphertext="synthetic-old-run-must-not-be-decrypted"),
            AgentStep(run_id=current.id, sequence=7, step_type="finalize", name="Synthetic finalize", status="completed",
                      output_ciphertext=crypto.encrypt_text(json.dumps(result))),
        ])
        run_id = current.id
        db.commit()
    return identifier, run_id, result


@pytest.fixture
def completed_test(client, event_payload):
    headers = key(client)
    return (*save_completed_analysis(client, event_payload, headers), headers)


@pytest.fixture
def embedding_mock(client, monkeypatch):
    monkeypatch.setattr(client.app.state.settings, "evidence_embedding_base_url", "http://10.0.0.10:8000/v1")
    monkeypatch.setattr(client.app.state.settings, "evidence_embedding_model", MODEL)
    monkeypatch.setattr(client.app.state.settings, "evidence_embedding_threshold", 0.95)
    mode = {"failure": None}
    requests = []
    real_client = httpx.AsyncClient

    def send(request):
        body = json.loads(request.content)
        requests.append((request.method, str(request.url), body))
        if mode["failure"] == "timeout":
            raise httpx.ReadTimeout("synthetic private connection detail", request=request)
        vector = [1.0] if mode["failure"] == "invalid_dimensions" else [1.0] + [0.0] * 1023
        return httpx.Response(200, json={"model": MODEL, "data": [
            {"index": index, "embedding": vector} for index in reversed(range(len(body["input"])))
        ]})

    monkeypatch.setattr(bge_embedding_client.httpx, "AsyncClient",
                        lambda **options: real_client(transport=httpx.MockTransport(send), **options))
    return requests, mode


def comparison_path(identifier):
    return f"/api/v1/analyses/{identifier}/evidence-embedding-comparison"


def test_comparison_routes_hide_production_and_reject_service_keys(
        client, completed_test, event_payload, service_headers, embedding_mock):
    identifier, _, _, test_headers = completed_test
    target = comparison_path(identifier)
    production_id, _, _ = save_completed_analysis(client, {**event_payload, "event_id": "synthetic-prod"}, service_headers)
    for method in (client.get, client.post):
        assert method(target).status_code == 401
        assert method(target, headers=test_headers).status_code == 403
        assert method(target, headers=service_headers).status_code == 403
    login(client)
    for method in (client.get, client.post):
        denied = method(comparison_path(production_id))
        assert denied.status_code == 404 and denied.json() == {"detail": "analysis_not_found"}
    assert embedding_mock[0] == []
    assert comparison_path("{analysis_id}") not in client.get("/openapi.json").json()["paths"]


@pytest.mark.parametrize("legacy", [False, True], ids=["current", "legacy-v3"])
def test_only_post_calls_private_embeddings_and_saves_the_selected_completed_run(
        client, event_payload, embedding_mock, registered_vllm_target, legacy):
    identifier, run_id, original = save_completed_analysis(client, event_payload, key(client), legacy=legacy)
    requests, _ = embedding_mock
    path = comparison_path(identifier)
    login(client)
    detail = f"/api/v1/analyses/{identifier}?result_version=v3"
    before = client.get(detail).json()["result"]
    first = client.get(path)
    assert first.status_code == 200 and first.headers["cache-control"] == "no-store"
    assert first.json() == {"configured": True, "model": MODEL, "comparison": None}
    assert requests == []

    response = client.post(path)
    assert response.status_code == 200, response.text
    assert response.headers["cache-control"] == "no-store"
    assert len(requests) == 1
    method, url, document = requests[0]
    assert method == "POST" and url == "http://10.0.0.10:8000/v1/embeddings"
    assert document["model"] == MODEL and document["encoding_format"] == "float"
    assert set(document) == {"model", "input", "encoding_format"}
    interpretations = {item["evidence_id"]: item["interpretation_ko"] for item in original["evidence"]}
    assert sorted(document["input"]) == sorted(interpretations.values())
    assert all(item["excerpt"] not in json.dumps(document) for item in original["evidence"])

    comparison = response.json()["comparison"]
    pairs = comparison["comparisons"]
    assert comparison["status"] == "completed" and comparison["threshold"] == 0.95
    assert {(pair["primary_evidence_id"], pair["verifier_evidence_id"]) for pair in pairs} == {
        ("e1", "e3"), ("e1", "e4"), ("e2", "e3"), ("e2", "e4"),
    }
    for pair in pairs:
        assert pair["cosine_similarity"] == 1.0 and pair["possible_duplicate"] is True
        assert pair["primary_interpretation_ko"] == interpretations[pair["primary_evidence_id"]]
        assert pair["verifier_interpretation_ko"] == interpretations[pair["verifier_evidence_id"]]
        assert "excerpt" not in pair and "embedding" not in pair
    assert client.get(path).json() == response.json()
    assert len(requests) == 1
    assert client.get(detail).json()["result"] == before
    with client.app.state.session_factory() as db:
        row = db.get(Analysis, identifier)
        assert row.status == "completed" and row.verdict == original["verdict"] and row.result_json == original
        saved = db.scalar(select(AgentStep).where(AgentStep.run_id == run_id, AgentStep.step_type == STEP_TYPE))
        plaintext = client.app.state.crypto.decrypt_text(saved.output_ciphertext)
        assert saved.sequence == 8 and saved.input_ciphertext is None
        assert saved.output_ciphertext != plaintext and json.loads(plaintext)["comparisons"][0]["cosine_similarity"] == 1.0
        assert all(text not in plaintext for text in interpretations.values())
        actions = set(db.scalars(select(AccessAudit.action).where(AccessAudit.resource_id == identifier)))
        assert {"view_evidence_embedding_comparison", "compare_evidence_embeddings"} <= actions


@pytest.mark.parametrize("failure, status, code", [
    ("timeout", 504, "embedding_connection_timeout"),
    ("invalid_dimensions", 502, "embedding_response_invalid"),
])
def test_failed_comparison_keeps_saved_comparison_and_analysis(
        client, completed_test, embedding_mock, registered_vllm_target, failure, status, code):
    identifier, run_id, expected, _ = completed_test
    requests, mode = embedding_mock
    login(client)
    path = comparison_path(identifier)
    original = client.post(path)
    assert original.status_code == 200, original.text
    mode["failure"] = failure
    failed = client.post(path)
    assert failed.status_code == status and failed.json() == {"detail": code}
    assert failed.headers["cache-control"] == "no-store"
    assert client.get(path).json() == original.json()
    assert len(requests) == 2
    with client.app.state.session_factory() as db:
        row = db.get(Analysis, identifier)
        assert row.status == "completed" and row.verdict == expected["verdict"] and row.result_json == expected
        assert len(list(db.scalars(select(AgentStep).where(AgentStep.run_id == run_id,
                                                           AgentStep.step_type == STEP_TYPE)))) == 1


def test_comparison_never_contacts_a_target_missing_from_live_allowlist(client, completed_test, embedding_mock):
    identifier, _, _, _ = completed_test
    login(client)
    path = comparison_path(identifier)
    assert client.get(path).json() == {"configured": False, "model": None, "comparison": None}
    denied = client.post(path)
    assert denied.status_code == 409 and denied.json() == {"detail": "embedding_target_not_allowed"}
    assert embedding_mock[0] == []
