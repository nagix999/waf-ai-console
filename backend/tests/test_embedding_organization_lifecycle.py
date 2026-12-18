"""Exercise embedding settings through a synthetic official Test and promotion."""
import json

import pytest
from sqlalchemy import select

from app.agent.legacy_prompts_v242 import FIXED_RULES_VERSION, PROMPT_VERSION
from app.models import AgentRun, AgentStep, Analysis, EvidenceDisplayJob, utcnow
from test_candidate_configurations import candidate
from test_core_evidence_meaning_groups import two_role_same_excerpt
from test_evidence_embedding_comparison_api import PROFILES_PATH, comparison_path, embedding_mock, profile_action, register_profile
from test_official_evaluations import approved_item, execute, finalize
from test_validation_data import create_dataset


PRODUCTION = "/api/v1/admin/production-configurations"
DEFAULTS = "/api/v1/admin/test-configuration-defaults"


def verify_embedding(client, name):
    result = profile_action(client, register_profile(client, name=name), "verify")
    assert result.status_code == 200 and result.json()["verification_status"] == "verified", result.text
    return result.json()["id"]


def complete_analysis(client, identifier, raw):
    value = two_role_same_excerpt()
    value["policy"].update(fixed_rules_version=FIXED_RULES_VERSION, prompt_version=f"{PROMPT_VERSION}/policy-1")
    for item in value["evidence"]:
        start = raw.index(item["excerpt"])
        item["source_spans"] = [{"start": start, "end": start + len(item["excerpt"])}]
    with client.app.state.session_factory() as db:
        analysis = db.get(Analysis, identifier)
        analysis.status, analysis.result_json = "completed", value
        analysis.completed_at = utcnow()
        analysis.verdict, analysis.severity = value["verdict"], value["threat_analysis"]["severity"]
        analysis.summary_ko, analysis.confidence_score = value["summary_ko"], value["confidence_score"]
        run = AgentRun(analysis_id=identifier, status="completed")
        db.add(run)
        db.flush()
        db.add(AgentStep(run_id=run.id, sequence=1, step_type="finalize", name="Synthetic finalize", status="completed",
            output_ciphertext=client.app.state.crypto.encrypt_text(json.dumps({**value,
                "evidence_relations": {"version": "evidence-relations-v2", "groups": []}}))))
        db.commit()
    return value


@pytest.mark.usefixtures("registered_vllm_target")
@pytest.mark.parametrize("historical", [False, True], ids=["union", "existing-v1"])
def test_official_embedding_promotion_pins_settings_and_test_defaults_remain_independent(
        client, candidate, event_payload, embedding_mock, historical, monkeypatch):
    from app.services import evidence_embedding_display_jobs_v2 as jobs
    from app.services.evidence_embedding_display_jobs_v2 import claim_next, load_snapshot, process_job

    requests, _ = embedding_mock
    first_profile = verify_embedding(client, "Synthetic official embedding")
    later_profile = verify_embedding(client, "Synthetic Test default embedding")
    candidate = {key: value for key, value in candidate.items() if not key.startswith("evidence_editor_")}
    candidate["evidence_embedding_profile_id"] = first_profile
    baseline = client.get(PRODUCTION).json()

    dataset = create_dataset(client)
    raw = event_payload["payload"].replace("q=test", "q=sample")
    event = {**event_payload, "payload": raw, "vendor_score": 2}
    approved_item(client, dataset, event, "false_positive")
    with monkeypatch.context() as patch:
        if historical:
            capture = jobs.capture_embedding_profile
            patch.setattr(jobs, "capture_embedding_profile",
                          lambda *args, **kwargs: capture(*args, **{**kwargs, "version": jobs.previous.VERSION}))
        official = execute(client, dataset, candidate)
    identifier = official["items"][0]["analysis_id"]
    snapshot = official["configuration_snapshot"]["evidence_editor"]
    assert snapshot["version"] == (jobs.previous.VERSION if historical else jobs.VERSION)
    assert snapshot["profile_id"] == first_profile and snapshot["threshold"] == 0.85

    defaults = client.get(DEFAULTS).json()
    selected_test = {**candidate, "evidence_embedding_profile_id": later_profile, "evidence_embedding_threshold": 0.93}
    changed = client.patch(DEFAULTS, json={"expected_revision": defaults["revision"], "candidate_configuration": selected_test})
    assert changed.status_code == 200, changed.text
    assert client.get(PRODUCTION).json()["configuration_hash"] == baseline["configuration_hash"]

    original = complete_analysis(client, identifier, raw)
    requests.clear()
    before = client.get(comparison_path(identifier)).json()
    assert before["mode"] == "automatic" and before["status"] == "pending" and not requests
    detail_path = f"/api/v1/analyses/{identifier}?result_version=v3"
    pending_detail = client.get(detail_path).json()
    assert pending_detail["status"] == "processing" and pending_detail["result"] is None
    assert finalize(client, official) is None

    session_factory, crypto = client.app.state.session_factory, client.app.state.crypto
    with session_factory() as db:
        job_id = claim_next(db, "synthetic-display")
        fixed = load_snapshot(crypto, db.get(EvidenceDisplayJob, job_id).snapshot_ciphertext)
        assert fixed.profile_id == first_profile and fixed.threshold == 0.85
    process_job(session_factory, crypto, job_id, "synthetic-display")
    after = client.get(comparison_path(identifier)).json()
    assert after["mode"] == "automatic" and after["status"] == "completed"
    assert len(requests) == 1
    assert set(requests[0][2]["input"]) == {item["interpretation_ko"] for item in original["evidence"]}
    pairs = after["comparison"]["comparisons"]
    assert len(pairs) == 4 and sum(pair["editor_grouped"] for pair in pairs) == 2
    assert client.post(comparison_path(identifier)).status_code == 409
    assert client.get(comparison_path(identifier)).json() == after and len(requests) == 1
    projected = client.get(detail_path).json()["result"]
    assert projected["verdict"] == original["verdict"] and len(projected["evidence"]) == 2
    with session_factory() as db:
        assert db.get(Analysis, identifier).result_json == original

    finalize(client, official)  # The display worker may already have finalized the same run.
    review = client.get(f"{PRODUCTION}/preflight/{official['id']}").json()
    assert review["eligible"], [check["code"] for check in review["checks"] if not check["passed"]]
    promoted = client.post(f"{PRODUCTION}/promote", json={"candidate_test_run_id": official["id"],
        "expected_production_configuration_hash": baseline["configuration_hash"], "acknowledge_schema_change": True})
    assert promoted.status_code == 200, promoted.text
    current = client.get(PRODUCTION).json()
    assert not current["drifted"] and current["snapshot"]["evidence_editor"] == snapshot
    first = next(profile for profile in client.get(PROFILES_PATH).json()["items"] if profile["id"] == first_profile)
    blocked_edit = client.patch(f"{PROFILES_PATH}/{first_profile}",
        json={"expected_revision": first["revision"], "model_name": "synthetic-other-model"})
    assert blocked_edit.status_code == 409
    saved_test = client.get(DEFAULTS).json()["candidate_configuration"]
    assert saved_test["evidence_embedding_profile_id"] == later_profile and saved_test["evidence_embedding_threshold"] == 0.93

    submitted = client.post("/api/v1/analyses?wait_seconds=0", json={**event, "event_id": "synthetic-embedded-production"})
    assert submitted.status_code == 202, submitted.text
    with session_factory() as db:
        job = db.scalar(select(EvidenceDisplayJob).where(EvidenceDisplayJob.analysis_id == submitted.json()["id"]))
        assert load_snapshot(crypto, job.snapshot_ciphertext) == fixed
