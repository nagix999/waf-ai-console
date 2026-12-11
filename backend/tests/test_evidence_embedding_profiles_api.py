"""Administrator lifecycle and real transport validation for embedding profiles."""

from app.models import EvidenceEmbeddingProfile
from test_evidence_embedding_comparison_api import (
    PROFILES_PATH,
    embedding_mock,
    profile_action,
    profile_payload,
    register_active_profile,
    register_profile,
)
from test_validation_data import login


def test_profile_registration_requires_admin_and_a_registered_private_target(
        client, service_headers, registered_vllm_target, embedding_mock):
    assert client.get(PROFILES_PATH).status_code == 401
    assert client.get(PROFILES_PATH, headers=service_headers).status_code == 403
    assert client.post(PROFILES_PATH, headers=service_headers, json=profile_payload()).status_code == 403
    login(client)
    assert client.get(PROFILES_PATH).json() == {"items": [], "active_profile_id": None}
    for base_url in ("http://10.0.0.10:9000/v1", "https://example.test/v1"):
        denied = client.post(PROFILES_PATH, json=profile_payload(base_url=base_url))
        assert denied.status_code == 422 and denied.json() == {"detail": "embedding_target_not_allowed"}

    credential = "synthetic-embedding-profile-key"
    created = register_profile(client, api_key=credential)
    assert created["verification_status"] == "unverified" and created["is_active"] is False
    assert created["has_api_key"] is True and "api_key" not in created
    listed = client.get(PROFILES_PATH)
    assert listed.headers["cache-control"] == "no-store"
    assert credential not in listed.text and "api_key_ciphertext" not in listed.text
    with client.app.state.session_factory() as db:
        stored = db.get(EvidenceEmbeddingProfile, created["id"])
        ciphertext = stored.api_key_ciphertext
        assert ciphertext != credential and client.app.state.crypto.decrypt_text(ciphertext) == credential
    assert embedding_mock[0] == []


def test_verification_requires_valid_vectors_and_does_not_activate_profile(
        client, registered_vllm_target, embedding_mock):
    requests, mode = embedding_mock
    login(client)
    credential = "synthetic-embedding-verification-key"
    draft = register_profile(client, api_key=credential)
    blocked = profile_action(client, draft, "activate")
    assert blocked.status_code == 409 and blocked.json() == {"detail": "embedding_profile_not_verified"}
    assert requests == []

    mode["failure"] = "invalid_dimensions"
    rejected = profile_action(client, draft, "verify")
    assert rejected.status_code == 200, rejected.text
    failed = rejected.json()
    assert failed["verification_status"] == "failed" and failed["verification_error"] == "embedding_response_invalid"
    assert profile_action(client, failed, "activate").status_code == 409
    assert failed["is_active"] is False and failed["last_verified_at"] is None

    mode["failure"] = None
    checked = profile_action(client, failed, "verify")
    assert checked.status_code == 200, checked.text
    verified = checked.json()
    assert verified["verification_status"] == "verified" and verified["verification_error"] is None
    assert verified["last_verified_at"] and verified["is_active"] is False
    assert client.get(PROFILES_PATH).json()["active_profile_id"] is None
    assert len(requests) == 2
    for method, url, body, authorization in requests:
        assert method == "POST" and url == "http://10.0.0.10:8000/v1/embeddings"
        assert body["model"] == verified["model_name"] and body["encoding_format"] == "float"
        assert len(set(body["input"])) == 2 and all(0 < len(text) < 120 for text in body["input"])
        assert authorization == "Bearer " + credential
    activated = profile_action(client, verified, "activate")
    assert activated.status_code == 200 and activated.json()["is_active"] is True
    assert len(requests) == 2


def test_new_selection_is_exclusive_and_material_changes_require_reverification(
        client, registered_vllm_target, embedding_mock):
    login(client)
    primary = register_active_profile(client)
    secondary = register_active_profile(client, name="Secondary embedding", model_name="synthetic-bge-m3-alias")
    profiles = client.get(PROFILES_PATH).json()
    assert profiles["active_profile_id"] == secondary["id"]
    assert {item["id"] for item in profiles["items"] if item["is_active"]} == {secondary["id"]}
    assert next(item for item in profiles["items"] if item["id"] == primary["id"])["verification_status"] == "verified"

    path = f"{PROFILES_PATH}/{secondary['id']}"
    renamed = client.patch(path, json={"expected_revision": secondary["revision"], "name": "Renamed profile"})
    assert renamed.status_code == 200, renamed.text
    assert renamed.json()["verification_status"] == "verified" and renamed.json()["is_active"] is True
    stale = client.patch(path, json={"expected_revision": secondary["revision"], "threshold": 0.8})
    assert stale.status_code == 409 and stale.json() == {"detail": "embedding_profile_changed"}
    settings = client.patch(path, json={"expected_revision": renamed.json()["revision"], "threshold": 0.8})
    assert settings.status_code == 200 and settings.json()["threshold"] == 0.8
    assert settings.json()["verification_status"] == "verified" and settings.json()["is_active"] is True
    changed = client.patch(path, json={"expected_revision": settings.json()["revision"],
                                       "model_name": "new-synthetic-bge-alias"})
    assert changed.status_code == 200, changed.text
    assert changed.json()["verification_status"] == "unverified" and changed.json()["is_active"] is False
    assert client.get(PROFILES_PATH).json()["active_profile_id"] is None
    assert profile_action(client, changed.json(), "activate").status_code == 409
    assert len(embedding_mock[0]) == 2


def test_changing_target_never_reuses_a_stored_api_key(client, registered_vllm_target, embedding_mock):
    login(client)
    permitted = client.post("/api/v1/admin/internal-egress", json={"ip_address": "10.0.0.10", "port": 8001})
    assert permitted.status_code == 201, permitted.text
    draft = register_profile(client, api_key="synthetic-old-profile-key")
    path = f"{PROFILES_PATH}/{draft['id']}"
    update = {"expected_revision": draft["revision"], "base_url": "http://10.0.0.10:8001/v1"}
    blocked = client.patch(path, json=update)
    assert blocked.status_code == 422 and blocked.json() == {"detail": "embedding_profile_secret_update_required"}
    replaced = client.patch(path, json={**update, "api_key": None})
    assert replaced.status_code == 200 and replaced.json()["has_api_key"] is False
    assert profile_action(client, replaced.json(), "verify").status_code == 200
    assert len(embedding_mock[0]) == 1 and embedding_mock[0][0][3] is None
