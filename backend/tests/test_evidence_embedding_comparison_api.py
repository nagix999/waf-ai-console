"""Admin-only comparison writes, with the real transport on artificial inputs."""

from datetime import timedelta
import json

import httpx
import pytest
from sqlalchemy import select

from app.agent.legacy_prompts_v242 import FIXED_RULES_VERSION, PROMPT_VERSION
from app.models import AccessAudit, AgentRun, AgentStep, Analysis, EvidenceEmbeddingProfile, utcnow
from app.services import bge_embedding_client
from app.services.concurrency import lock_configuration, release, try_reserve
from test_core_evidence_meaning_groups import two_role_same_excerpt
from test_validation_data import key, login


STEP_TYPE = "embedding_evidence_comparison"
MODEL = "BAAI/bge-m3"
PROFILES_PATH = "/api/v1/admin/embedding-profiles"


def save_completed_analysis(client, event, headers, *, legacy=False, result=None, relations=None):
    created = client.post("/api/v1/analyses?wait_seconds=0", headers=headers, json=event)
    assert created.status_code == 202, created.text
    identifier = created.json()["id"]
    if result is None:
        result = two_role_same_excerpt()
    if not legacy:
        result["policy"].update(fixed_rules_version=FIXED_RULES_VERSION, prompt_version=f"{PROMPT_VERSION}/policy-1")
    finalize = result if relations is None else {**result, "evidence_relations": relations}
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
                      output_ciphertext=crypto.encrypt_text(json.dumps(finalize))),
        ])
        run_id = current.id
        db.commit()
    return identifier, run_id, result


@pytest.fixture
def completed_test(client, event_payload):
    headers = key(client)
    return (*save_completed_analysis(client, event_payload, headers), headers)


@pytest.fixture
def embedding_mock(monkeypatch):
    mode = {"failure": None, "after_request": None}
    requests = []
    real_client = httpx.AsyncClient

    def send(request):
        body = json.loads(request.content)
        requests.append((request.method, str(request.url), body, request.headers.get("Authorization")))
        if mode["after_request"] is not None:
            mode["after_request"]()
        if mode["failure"] == "timeout":
            raise httpx.ReadTimeout("synthetic private connection detail", request=request)
        if type(mode["failure"]) is int:
            return httpx.Response(mode["failure"], json={"error": "synthetic private upstream body"}, headers={
                "X-Upstream-Detail": "synthetic private upstream header",
                "Location": "https://example.test/synthetic-private-redirect",
            })
        vector = [1.0] if mode["failure"] == "invalid_dimensions" else [1.0] + [0.0] * 1023
        response_model = "synthetic-first-served-model" if mode["failure"] == "model_mismatch" else body["model"]
        return httpx.Response(200, json={"model": response_model, "data": [
            {"index": index, "embedding": vector} for index in reversed(range(len(body["input"])))
        ]})

    monkeypatch.setattr(bge_embedding_client.httpx, "AsyncClient",
                        lambda **options: real_client(transport=httpx.MockTransport(send), **options))
    return requests, mode


def profile_payload(**overrides):
    return {"name": "Synthetic embedding", "base_url": "http://10.0.0.10:8000/v1",
            "model_name": MODEL, "threshold": 0.95, **overrides}


def register_profile(client, **overrides):
    response = client.post(PROFILES_PATH, json=profile_payload(**overrides))
    assert response.status_code == 201, response.text
    return response.json()


def profile_action(client, profile, action):
    return client.post(f"{PROFILES_PATH}/{profile['id']}/{action}", json={"expected_revision": profile["revision"]})


def register_active_profile(client, **overrides):
    draft = register_profile(client, **overrides)
    verified = profile_action(client, draft, "verify")
    assert verified.status_code == 200 and verified.json()["verification_status"] == "verified", verified.text
    activated = profile_action(client, verified.json(), "activate")
    assert activated.status_code == 200 and activated.json()["is_active"] is True, activated.text
    return activated.json()


def comparison_path(identifier):
    return f"/api/v1/analyses/{identifier}/evidence-embedding-comparison"


def test_only_admin_can_read_production_history_and_no_one_can_recompute_it(
        client, completed_test, event_payload, service_headers, embedding_mock, monkeypatch):
    from app.api import evidence_embedding_comparison as comparison_api

    identifier, _, _, test_headers = completed_test
    production_id, _, _ = save_completed_analysis(client, {**event_payload, "event_id": "synthetic-prod"}, service_headers)
    path = comparison_path(production_id)
    for target in (comparison_path(identifier), path):
        for method in (client.get, client.post):
            assert method(target).status_code == 401
            assert method(target, headers=test_headers).status_code == 403
            assert method(target, headers=service_headers).status_code == 403
    login(client)
    monkeypatch.setattr(comparison_api, "resolve_active_embedding_profile",
                        lambda *_: pytest.fail("Production must not resolve the manual Test profile"))
    history = client.get(path)
    assert history.status_code == 200 and history.headers["cache-control"] == "no-store"
    assert history.json() == {"status": "not_recorded", "comparison": None}
    denied = client.post(path)
    assert denied.status_code == 404 and denied.json() == {"detail": "analysis_not_found"}
    with client.app.state.session_factory() as db:
        actions = list(db.scalars(select(AccessAudit.action).where(AccessAudit.resource_id == production_id)))
        assert actions.count("view_evidence_embedding_comparison") == 1
        assert "compare_evidence_embeddings" not in actions
    assert embedding_mock[0] == []
    assert comparison_path("{analysis_id}") not in client.get("/openapi.json").json()["paths"]


def test_embedding_probe_and_manual_comparison_respect_reserved_slots(
        client, completed_test, embedding_mock, registered_vllm_target, monkeypatch):
    from app.api import evidence_embedding_comparison as comparison_api
    from app.services import embedding_profiles

    login(client)
    profile = register_active_profile(client)
    requests, _ = embedding_mock
    requests.clear()
    server = "10.0.0.10:8000"
    with client.app.state.session_factory() as db:
        config = lock_configuration(db)
        config.server_limits = {server: 2}
        config.production_reservations = {server: 1}
        db.commit()
        engine = db.get_bind()
    token = try_reserve(engine, server, 30)
    assert token
    monkeypatch.setattr(embedding_profiles, "ADMIN_EMBEDDING_SLOT_WAIT_SECONDS", 0.01)
    monkeypatch.setattr(comparison_api, "ADMIN_EMBEDDING_SLOT_WAIT_SECONDS", 0.01)
    try:
        probe = profile_action(client, profile, "verify")
        assert probe.status_code == 409 and probe.json() == {"detail": "embedding_profile_busy"}
        compare = client.post(comparison_path(completed_test[0]))
        assert compare.status_code == 409 and compare.json() == {"detail": "embedding_comparison_busy"}
        assert requests == []
        with client.app.state.session_factory() as db:
            saved = db.get(EvidenceEmbeddingProfile, profile["id"])
            assert saved.verification_status == "verified" and saved.is_active
    finally:
        release(engine, token)


@pytest.mark.parametrize("legacy", [False, True], ids=["current", "legacy-v3"])
def test_only_post_calls_private_embeddings_and_saves_the_selected_completed_run(
        client, event_payload, embedding_mock, registered_vllm_target, legacy):
    identifier, run_id, original = save_completed_analysis(client, event_payload, key(client), legacy=legacy)
    requests, _ = embedding_mock
    path = comparison_path(identifier)
    login(client)
    register_active_profile(client)
    requests.clear()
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
    method, url, document, _ = requests[0]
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
        assert "linked_context_differs" not in pair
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


def test_related_context_difference_is_shown_only_in_admin_comparison_after_reload(
        client, event_payload, embedding_mock, registered_vllm_target):
    raw = event_payload["payload"].replace("q=test", "q=sample&sort=recent&view=list")
    evidence_result = two_role_same_excerpt()
    indexed = {item["evidence_id"]: item for item in evidence_result["evidence"]}
    for identifier, quote, supports in (("e1", "q=sample", "attack_request"), ("e2", "sort=recent", "normal_request"),
                                        ("e3", "q=sample", "attack_request"), ("e4", "view=list", "normal_request")):
        start = raw.index(quote)
        indexed[identifier].update(excerpt=quote, supports=supports,
                                   source_spans=[{"start": start, "end": start + len(quote)}])
    relations = {"version": "evidence-relations-v2", "groups": [
        {"role": "primary", "representative_evidence_id": "e1", "related_evidence_ids": ["e2"]},
        {"role": "verifier", "representative_evidence_id": "e3", "related_evidence_ids": ["e4"]},
    ]}
    identifier, run_id, original = save_completed_analysis(client, {**event_payload, "payload": raw}, key(client),
                                                            result=evidence_result, relations=relations)
    requests, _ = embedding_mock
    login(client)
    register_active_profile(client)
    requests.clear()
    detail = f"/api/v1/analyses/{identifier}?result_version=v3"
    before = client.get(detail)
    assert before.status_code == 200
    original_response = before.json()["result"]
    path = comparison_path(identifier)

    response = client.post(path)
    assert response.status_code == 200, response.text
    pairs = response.json()["comparison"]["comparisons"]
    assert len(pairs) == 1
    pair = pairs[0]
    assert (pair["primary_evidence_id"], pair["verifier_evidence_id"], pair["supports"]) == ("e1", "e3", "attack_request")
    assert pair["cosine_similarity"] == 1.0 and pair["linked_context_differs"] is True
    assert pair["possible_duplicate"] is True
    assert len(requests) == 1
    assert requests[0][2]["input"] == [indexed["e1"]["interpretation_ko"], indexed["e3"]["interpretation_ko"]]
    assert client.get(path).json() == response.json()
    assert len(requests) == 1
    assert client.get(detail).json()["result"] == original_response
    with client.app.state.session_factory() as db:
        analysis = db.get(Analysis, identifier)
        assert analysis.verdict == original["verdict"] and analysis.result_json == original
        saved = db.scalar(select(AgentStep).where(AgentStep.run_id == run_id, AgentStep.step_type == STEP_TYPE))
        stored_comparison = json.loads(client.app.state.crypto.decrypt_text(saved.output_ciphertext))
        stored_pair = stored_comparison["comparisons"][0]
        assert stored_pair["possible_duplicate"] is True and "linked_context_differs" not in stored_pair


@pytest.mark.parametrize("failure, status, code", [
    ("timeout", 504, "embedding_connection_timeout"),
    ("invalid_dimensions", 502, "embedding_response_invalid"),
    ("model_mismatch", 502, "embedding_response_invalid"),
    (401, 502, "embedding_provider_rejected"),
])
def test_failed_comparison_keeps_saved_comparison_and_analysis(
        client, completed_test, embedding_mock, registered_vllm_target, failure, status, code):
    identifier, run_id, expected, _ = completed_test
    requests, mode = embedding_mock
    login(client)
    register_active_profile(client)
    requests.clear()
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


def test_comparison_never_contacts_an_active_target_removed_from_allowlist(
        client, completed_test, embedding_mock, registered_vllm_target):
    identifier, _, _, _ = completed_test
    requests, _ = embedding_mock
    login(client)
    register_active_profile(client)
    requests.clear()
    revoked = client.delete(f"/api/v1/admin/internal-egress/{registered_vllm_target}?expected_revision=1")
    assert revoked.status_code == 204, revoked.text
    path = comparison_path(identifier)
    assert client.get(path).json() == {"configured": False, "model": None, "comparison": None}
    denied = client.post(path)
    assert denied.status_code == 409 and denied.json() == {"detail": "embedding_target_not_allowed"}
    assert requests == []

    replacement = client.post("/api/v1/admin/internal-egress", json={"ip_address": "10.0.0.10", "port": 8000})
    assert replacement.status_code == 201 and replacement.json()["id"] != registered_vllm_target
    assert client.get(path).json()["configured"] is False
    assert client.post(path).status_code == 409
    assert client.get(PROFILES_PATH).json()["items"][0]["verification_status"] == "unverified"
    assert requests == []


def test_comparison_resolves_current_db_profile_and_threshold_on_each_request(
        client, completed_test, embedding_mock, registered_vllm_target):
    identifier, _, original, _ = completed_test
    requests, _ = embedding_mock
    path = comparison_path(identifier)
    login(client)
    assert client.get(path).json() == {"configured": False, "model": None, "comparison": None}
    inactive = client.post(path)
    assert inactive.status_code == 409 and inactive.json() == {"detail": "embedding_not_configured"}
    assert requests == []
    register_active_profile(client)
    requests.clear()
    first = client.post(path)
    assert first.status_code == 200 and first.json()["comparison"]["threshold"] == 0.95
    assert len(requests) == 1 and requests[0][2]["model"] == MODEL

    second_model = "synthetic-bge-m3-alias"
    register_active_profile(client, name="Second synthetic embedding", model_name=second_model, threshold=None)
    requests.clear()
    second = client.post(path)
    assert second.status_code == 200 and second.json()["model"] == second_model
    comparison = second.json()["comparison"]
    assert comparison["threshold"] is None and all("possible_duplicate" not in pair for pair in comparison["comparisons"])
    assert len(requests) == 1 and requests[0][2]["model"] == second_model
    with client.app.state.session_factory() as db:
        assert db.get(Analysis, identifier).result_json == original


def test_inflight_comparison_cannot_replace_saved_score_after_profile_deactivation(
        client, completed_test, embedding_mock, registered_vllm_target):
    identifier, run_id, original, _ = completed_test
    requests, mode = embedding_mock
    path = comparison_path(identifier)
    login(client)
    profile = register_active_profile(client)
    first = client.post(path)
    assert first.status_code == 200, first.text
    saved_step = select(AgentStep.output_ciphertext).where(AgentStep.run_id == run_id, AgentStep.step_type == STEP_TYPE)
    with client.app.state.session_factory() as db:
        original_ciphertext = db.scalar(saved_step)

    def deactivate():
        with client.app.state.session_factory() as db:
            current = db.get(EvidenceEmbeddingProfile, profile["id"])
            current.is_active = False
            current.revision += 1
            db.commit()

    mode["after_request"] = deactivate
    requests.clear()
    changed = client.post(path)
    assert changed.status_code == 409 and changed.json() == {"detail": "embedding_profile_changed"}
    assert len(requests) == 1
    current = client.get(path).json()
    assert current["configured"] is False and current["comparison"] == first.json()["comparison"]
    with client.app.state.session_factory() as db:
        assert db.scalar(saved_step) == original_ciphertext
        row = db.get(Analysis, identifier)
        assert row.status == "completed" and row.verdict == original["verdict"] and row.result_json == original
