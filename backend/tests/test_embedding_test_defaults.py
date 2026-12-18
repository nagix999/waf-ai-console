"""Test grouping defaults are independently versioned and use verified models."""

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.models import EvidenceDisplayJob
from app.services.evidence_embedding_display_jobs_v2 import load_snapshot
from test_candidate_configurations import candidate_settings, direct
from test_evidence_embedding_comparison_api import PROFILES_PATH, embedding_mock, profile_action, register_profile
from test_model_test_role import get_profile, named, role
from test_validation_data import key


DEFAULTS = "/api/v1/admin/test-configuration-defaults"
PRODUCTION = "/api/v1/admin/production-configurations"


@pytest.mark.usefixtures("registered_vllm_target")
def test_test_settings_pin_threshold_for_new_runs_without_changing_production(client, candidate_settings, event_payload, embedding_mock):
    production = client.get(PRODUCTION).json()
    profile = register_profile(client)
    selected = dict(candidate_settings, evidence_editor_enabled=False, evidence_editor_profile_id=None,
                    evidence_embedding_profile_id=profile["id"])
    request = {"expected_revision": 0, "candidate_configuration": selected}
    refused = client.patch(DEFAULTS, json=request)
    assert refused.json() == {"detail": "embedding_profile_not_verified"}
    assert client.get(DEFAULTS).json()["revision"] == 0

    verified = profile_action(client, profile, "verify").json()
    assert verified["verification_status"] == "verified" and not verified["is_active"]
    saved = client.patch(DEFAULTS, json=request)
    assert saved.status_code == 200, saved.text
    assert saved.json()["candidate_configuration"]["evidence_embedding_threshold"] == 0.85
    assert role(client, get_profile(client, candidate_settings["primary_profile_id"]), "assign-test").status_code == 200
    first = named(client, event_payload)
    first_editor = first["configuration_snapshot"]["evidence_editor"]
    assert first_editor["method"] == "embedding" and first_editor["threshold"] == 0.85
    assert first_editor["profile_id"] == verified["id"]
    template = client.get(f"/api/v1/test-runs/{first['id']}/clone-template").json()["candidate_configuration"]
    assert template["evidence_embedding_profile_id"] == verified["id"]
    assert template["evidence_embedding_threshold"] == 0.85

    response = client.patch(DEFAULTS, json={"expected_revision": 1,
        "candidate_configuration": {**selected, "evidence_embedding_threshold": 0.92}})
    assert response.status_code == 200, response.text
    headers = key(client)
    event = {**event_payload, "event_id": "synthetic-test-default-threshold"}
    response = TestClient(client.app).post("/api/v1/analyses?wait_seconds=0", headers=headers, json=event)
    assert response.status_code == 202, response.text
    with client.app.state.session_factory() as db:
        job = db.scalar(select(EvidenceDisplayJob).where(EvidenceDisplayJob.analysis_id == response.json()["id"]))
        assert job is not None
        assert load_snapshot(client.app.state.crypto, job.snapshot_ciphertext).threshold == 0.92

    current = client.get(f"/api/v1/test-runs/{first['id']}").json()["configuration_snapshot"]
    assert current["evidence_editor"] == first_editor
    assert client.get(PRODUCTION).json()["configuration_hash"] == production["configuration_hash"]
    denied = client.delete(f"{PROFILES_PATH}/{verified['id']}", params={"expected_revision": verified["revision"]})
    assert denied.status_code == 409 and denied.json()["detail"] == "embedding_profile_in_test_defaults"
    assert len(embedding_mock[0]) == 1  # Only explicit connectivity verification ran.


@pytest.mark.usefixtures("registered_vllm_target")
def test_retired_llm_organization_cannot_be_newly_selected_but_old_test_replay_survives(
        client, candidate_settings, event_payload, monkeypatch):
    from app.services import candidate_configurations

    event = {**event_payload, "vendor_score": 2}
    identifier = str(uuid.uuid4())
    with monkeypatch.context() as archive:
        archive.setattr(candidate_configurations, "require_legacy_editor_admission", lambda: None)
        first = direct(client, event, candidate_settings, key=identifier)
    assert first.status_code == 202, first.text
    replay = direct(client, event, candidate_settings, key=identifier)
    assert replay.status_code == 202 and replay.json()["id"] == first.json()["id"]
    rejected = direct(client, event, candidate_settings)
    assert rejected.status_code == 422 and rejected.json() == {"detail": "candidate_llm_editor_retired"}
    defaults = client.patch(DEFAULTS, json={"expected_revision": 0, "candidate_configuration": candidate_settings})
    assert defaults.status_code == 422 and defaults.json() == rejected.json()
    template = client.get(f"/api/v1/test-runs/{first.json()['id']}/clone-template").json()
    assert not template["candidate_configuration"]["evidence_editor_enabled"]
    path = "/api/v1/admin/agent-settings"
    settings = client.get(path).json()
    test = {field: candidate_settings[field] for field in settings["assignments"]["test"]}
    assignment = client.put(path, json={"expected_state_token": settings["state_token"], "test": test})
    assert assignment.status_code == 422 and assignment.json() == rejected.json()
