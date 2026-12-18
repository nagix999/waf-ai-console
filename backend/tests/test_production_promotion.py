"""Release gate uses only synthetic data and local, mocked completions."""
from copy import deepcopy
from pathlib import Path

import pytest
from sqlalchemy import func, select, text
from app.models import ChangeEvent, ProductionPromotion, VLLMProfile
from app.services.evidence_display_jobs_v4 import capture_display_profile as real_capture_display_profile, editor_metadata
from test_candidate_configurations import candidate
from test_evidence_embedding_comparison_api import embedding_mock
from test_embedding_organization_lifecycle import complete_analysis, verify_embedding
from test_official_evaluations import approved_item, execute, finalize
from test_test_retries import finish
from test_validation_data import create_dataset

pytestmark = pytest.mark.usefixtures("registered_vllm_target", "legacy_evidence_editor_admissions")
BASE = "/api/v1/admin/production-configurations"


def qualified(client, event_payload, candidate):
    dataset = create_dataset(client)
    approved_item(client, dataset, {**event_payload, "vendor_score": 2}, "true_positive")
    run = execute(client, dataset, candidate)
    finish(client, run["items"][0]["analysis_id"])
    finalize(client, run)
    return run


def test_atomic_promotion_and_legacy_write_boundaries(client, event_payload, candidate):
    run = qualified(client, event_payload, candidate)
    baseline = client.get(BASE).json()
    response = client.get(f"{BASE}/preflight/{run['id']}")
    assert response.status_code == 200, response.text
    review = response.json()
    assert review["eligible"], review["checks"]
    body = {"candidate_test_run_id": run["id"], "expected_production_configuration_hash": baseline["configuration_hash"]}
    assert client.post(f"{BASE}/promote", json=body).json()["detail"] == "schema_change_ack_required"
    before_roles = client.get("/api/v1/admin/agent-settings").json()
    response = client.post(f"{BASE}/promote", json={**body, "acknowledge_schema_change": True})
    assert response.status_code == 200, response.text
    assert response.json()["configuration_hash"] == run["configuration_hash"]
    current = client.get(BASE).json()
    assert current["snapshot"] == run["configuration_snapshot"]
    assert not current["drifted"]
    assert current["configuration_id"] == response.json()["id"]
    after_roles = client.get("/api/v1/admin/agent-settings").json()
    assert after_roles["assignments"]["test"] == before_roles["assignments"]["test"]
    assert client.post(f"{BASE}/promote", json={**body, "acknowledge_schema_change": True}).json()["detail"] == "production_configuration_changed"
    assert client.post(f"/api/v1/model-profiles/{candidate['primary_profile_id']}/promote").json()["detail"] == "production_promotion_required"
    assert client.post(f"/api/v1/model-profiles/{candidate['primary_profile_id']}/disable").status_code == 409
    changed = {**after_roles["assignments"], "production": {**after_roles["assignments"]["production"], "primary_profile_id": None}}
    assert client.put("/api/v1/admin/agent-settings", json={"expected_state_token": after_roles["state_token"], **changed}).json()["detail"] == "production_promotion_required"
    with client.app.state.session_factory() as db:
        assert db.scalar(select(func.count()).select_from(ProductionPromotion)) == 2
        assert db.scalar(select(func.count()).select_from(ChangeEvent).where(ChangeEvent.category == "promotion")) == 1


@pytest.mark.parametrize("change", ["fingerprint", "disabled", "missing_evaluation", "snapshot", "incomplete", "legacy_purpose"])
def test_rejects_invalid_qualification_without_partial_mutations(client, event_payload, candidate, change):
    from app.models import TestRun, TestEvaluation, Analysis
    run = qualified(client, event_payload, candidate)
    before = client.get(BASE).json()
    with client.app.state.session_factory() as db:
        saved = db.get(TestRun, run["id"])
        if change == "fingerprint":
            db.get(VLLMProfile, candidate["verifier_profile_id"]).max_output_tokens += 1
        elif change == "disabled":
            db.get(VLLMProfile, candidate["evidence_editor_profile_id"]).status = "disabled"
        elif change == "missing_evaluation":
            for record in db.scalars(select(TestEvaluation).where(TestEvaluation.test_run_id == saved.id)):
                db.delete(record)
        elif change == "snapshot":
            saved.configuration_hash = "a" * 64
        elif change == "legacy_purpose":
            saved.test_purpose = "legacy_unknown"
        else:
            db.get(Analysis, run["items"][0]["analysis_id"]).status = "processing"
        db.commit()
    response = client.post(f"{BASE}/promote", json={"candidate_test_run_id": run["id"],
        "expected_production_configuration_hash": before["configuration_hash"], "acknowledge_schema_change": True})
    assert response.status_code == 409, response.text
    assert client.get(BASE).json()["snapshot"] == before["snapshot"]


def test_runtime_unknown_and_content_free_change_history(client, candidate):
    response = client.get("/api/v1/admin/runtime/status?window=1h")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["health"]["analysis_worker"]["status"] == "unknown"
    assert body["health"]["assigned_models"]["status"] == "unknown"
    assert body["latency_summary"]["p95"] is None
    assert "CANDIDATE-INSTRUCTIONS-FIXTURE" not in response.text
    assert "profile-secret" not in client.get("/api/v1/admin/activity").text


def test_failed_transaction_rolls_back_all_five_components(client, event_payload, candidate, monkeypatch):
    run = qualified(client, event_payload, candidate)
    before = client.get(BASE).json()
    before_roles = client.get("/api/v1/admin/agent-settings").json()
    def fail_schema(*args, **kwargs):
        raise RuntimeError("synthetic-transaction-failure")
    monkeypatch.setattr("app.services.production_configurations.activate_schema_version", fail_schema)
    with pytest.raises(RuntimeError, match="synthetic-transaction-failure"):
        client.post(f"{BASE}/promote", json={"candidate_test_run_id": run["id"],
            "expected_production_configuration_hash": before["configuration_hash"], "acknowledge_schema_change": True})
    assert client.get(BASE).json() == before
    assert client.get("/api/v1/admin/agent-settings").json() == before_roles
    with client.app.state.session_factory() as db:
        assert db.scalar(select(func.count()).select_from(ProductionPromotion).where(ProductionPromotion.kind == "promotion")) == 0
        assert db.scalar(select(func.count()).select_from(ChangeEvent).where(ChangeEvent.category == "promotion")) == 0


def test_promotion_updates_live_contract_and_preserves_old_execution_snapshots(client, event_payload, candidate):
    from app.models import Analysis
    run = qualified(client, event_payload, candidate)
    with client.app.state.session_factory() as db:
        analysis = db.get(Analysis, run["items"][0]["analysis_id"])
        pinned = (analysis.prompt_snapshot_ciphertext, analysis.input_schema_snapshot_ciphertext)
    before = client.get(BASE).json()
    response = client.post(f"{BASE}/promote", json={"candidate_test_run_id": run["id"],
        "expected_production_configuration_hash": before["configuration_hash"], "acknowledge_schema_change": True})
    assert response.status_code == 200
    assert client.get("/api/v1/admin/input-schemas").json()["active_version_id"] == candidate["input_schema_version_id"]
    assert client.get("/api/v1/admin/prompt-policies").json()["active_version_id"] == candidate["prompt_policy_version_id"]
    assert client.post("/api/v1/analyses?wait_seconds=0", json={**event_payload, "event_id": "requires-new-field"}).status_code == 422
    assert client.post("/api/v1/analyses?wait_seconds=0", json={**event_payload, "event_id": "new-contract-ok", "vendor_score": 4}).status_code == 202
    with client.app.state.session_factory() as db:
        analysis = db.get(Analysis, run["items"][0]["analysis_id"])
        assert (analysis.prompt_snapshot_ciphertext, analysis.input_schema_snapshot_ciphertext) == pinned
    evaluation = client.get(BASE + "/evaluations").json()["items"][0]
    assert evaluation["summary"]["breakdowns"]["test_category"][0]["evaluation_summary"]["evaluable"] == 1


def test_test_default_update_omits_production_and_does_not_mutate_it(client, candidate):
    before = client.get(BASE).json()
    current = client.get("/api/v1/admin/agent-settings").json()
    response = client.put("/api/v1/admin/agent-settings", json={"expected_state_token": current["state_token"],
        "test": {"primary_profile_id": candidate["primary_profile_id"], "verifier_profile_id": None}})
    assert response.status_code == 200, response.text
    assert client.get(BASE).json()["snapshot"] == before["snapshot"]


def test_observed_worker_health_expires_and_does_not_assert_model_readiness(client, candidate):
    from datetime import timedelta
    from app.models import WorkerHeartbeat, utcnow
    from app.services.runtime_status import heartbeat
    heartbeat(client.app.state.session_factory, "fixture-worker", "both")
    result = client.get("/api/v1/admin/runtime/status").json()
    assert result["health"]["analysis_worker"]["status"] == "healthy"
    assert result["health"]["model_worker"]["status"] == "healthy"
    assert result["health"]["assigned_models"]["status"] == "unknown"
    with client.app.state.session_factory() as db:
        db.get(WorkerHeartbeat, "fixture-worker").observed_at = utcnow() - timedelta(seconds=90)
        db.commit()
    assert client.get("/api/v1/admin/runtime/status").json()["health"]["analysis_worker"]["status"] == "stale"


def test_new_admin_reads_reject_service_keys_and_missing_csrf(client, candidate, service_headers):
    client.cookies.clear()
    for path in (BASE, "/api/v1/admin/runtime/status", "/api/v1/admin/activity"):
        assert client.get(path, headers=service_headers).status_code in (401, 403)
    from test_validation_data import login
    login(client)
    client.headers.pop("origin", None)
    response = client.post(BASE + "/promote", json={"candidate_test_run_id": candidate["primary_profile_id"],
        "expected_production_configuration_hash": "a" * 64})
    assert response.status_code == 403


@pytest.mark.parametrize("change", ["credential", "egress", "threshold", "pending", "evaluation_scope"])
def test_preflight_rechecks_changed_runtime_and_evaluation_evidence(client, candidate, event_payload, change):
    from app.models import InternalEgressTarget, TestRun, TestEvaluation
    run = qualified(client, event_payload, candidate)
    before = client.get(BASE).json()
    with client.app.state.session_factory() as db:
        if change == "credential":
            db.get(VLLMProfile, candidate["verifier_profile_id"]).api_key_ciphertext = "corrupt-synthetic-ciphertext"
        elif change == "egress":
            db.delete(db.scalar(select(InternalEgressTarget)))
        elif change == "threshold":
            client.app.state.settings.verifier_confidence_threshold = 0.91
        elif change == "pending":
            db.get(TestRun, run["id"]).official_evaluation_pending = True
        else:
            evaluation = db.scalar(select(TestEvaluation).where(TestEvaluation.test_run_id == run["id"]))
            evaluation.summary_json = {**evaluation.summary_json, "ground_truth": {"membership_hash": "changed"}}
        db.commit()
    preflight = client.get(f"{BASE}/preflight/{run['id']}")
    assert preflight.status_code == 200, preflight.text
    assert not preflight.json()["eligible"]
    current = client.get(BASE).json()
    response = client.post(BASE + "/promote", json={"candidate_test_run_id": run["id"],
        "expected_production_configuration_hash": current["configuration_hash"], "acknowledge_schema_change": True})
    assert response.status_code == 409
    assert response.json()["detail"] == "candidate_not_eligible_for_promotion"
    assert client.get(BASE).json()["configuration_id"] == before["configuration_id"]


def test_runtime_key_filter_and_activity_redaction(client, event_payload):
    from test_service_api_keys import login, logout, issue, headers, BASE as KEYS
    login(client)
    first = issue(client, name="first", source="first")
    second = issue(client, name="second", source="second")
    renamed = client.patch(f"{KEYS}/{first['item']['id']}", json={"name": "renamed"})
    assert renamed.status_code == 200, renamed.text
    logout(client)
    first_analysis = client.post("/api/v1/analyses?wait_seconds=0", json=event_payload, headers=headers(first)).json()
    client.post("/api/v1/analyses?wait_seconds=0", json=event_payload, headers=headers(second))
    login(client)
    runtime = client.get(f"/api/v1/admin/runtime/status?purpose=production&service_api_key_id={first['item']['id']}")
    assert runtime.status_code == 200, runtime.text
    assert runtime.json()["request_count"] == 1
    assert runtime.json()["recent_analyses"][0]["id"] == first_analysis["id"]
    assert client.get(f"/api/v1/admin/runtime/status?purpose=test&service_api_key_id={first['item']['id']}").status_code == 404
    activity = client.get("/api/v1/admin/activity?category=integration")
    change = next(row for row in activity.json()["items"] if row["action"] == "rename_service_api_key")
    assert change["before"]["name"] == "first" and change["after"]["name"] == "renamed"
    assert change["actor"] == "admin"
    for secret in (first["api_key"], second["api_key"], "session=fixture", "GET /search", "future_vendor_field"):
        assert secret not in activity.text and secret not in runtime.text
    assert activity.headers["cache-control"] == "no-store"


def test_concurrent_promotions_have_one_winner_and_duplicate_confirmation_is_idempotent(client, candidate, event_payload, tmp_path):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier
    import sqlite3
    from app.api.production_configurations import PromotionRequest
    from app.database import build_engine, build_session_factory
    from app.services.analysis import AnalysisIngestError
    from app.services.production_configurations import promote, current_configuration
    run = qualified(client, event_payload, candidate)
    before = client.get(BASE).json()
    # Copy only this test's synthetic in-memory DB to a temporary WAL database.
    filename = tmp_path / "concurrent-promotions.db"
    source = client.app.state.engine.raw_connection()
    with sqlite3.connect(filename) as target:
        source.driver_connection.backup(target)
    source.close()
    engine = build_engine(f"sqlite+pysqlite:///{filename}")
    sessions = build_session_factory(engine)
    body = PromotionRequest(candidate_test_run_id=run["id"],
        expected_production_configuration_hash=before["configuration_hash"], acknowledge_schema_change=True)
    barrier = Barrier(2)
    def release():
        with sessions() as db:
            barrier.wait()
            try:
                return promote(db, client.app.state.crypto, client.app.state.settings, body, "synthetic-admin")
            except AnalysisIngestError as exc:
                db.rollback()
                return {"error": exc.code}
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _: release(), range(2)))
    assert sum("id" in result for result in results) == 1, results
    assert {result.get("error") for result in results} == {None, "production_configuration_changed"}
    with sessions() as db:
        current = current_configuration(db, client.app.state.crypto, client.app.state.settings)
        body.expected_production_configuration_hash = current["configuration_hash"]
        repeated = promote(db, client.app.state.crypto, client.app.state.settings, body, "synthetic-admin")
        assert repeated["id"] == current["configuration_id"]
        assert db.scalar(select(func.count()).select_from(ProductionPromotion).where(ProductionPromotion.kind == "promotion")) == 1
        assert db.execute(text("PRAGMA foreign_key_check")).all() == []
    engine.dispose()


def approved_display_baseline(client, candidate, monkeypatch):
    """Keep the real archived display binding in this synthetic approval."""
    from app.models import AgentConfiguration
    from app.services.candidate_configurations import configuration_digest
    from app.services.production_configurations import live_snapshot

    # This module's old fixtures replace display capture with the in-core
    # editor. These recovery cases require the real artifact-bound editor.
    monkeypatch.setattr("app.services.evidence_display_jobs_v4.capture_display_profile", real_capture_display_profile)
    initial = client.get(BASE)
    assert initial.status_code == 200, initial.text
    with client.app.state.session_factory() as db:
        baseline = db.scalar(select(ProductionPromotion).where(ProductionPromotion.kind == "baseline"))
        selected = real_capture_display_profile(db.get(VLLMProfile, candidate["evidence_editor_profile_id"]))
        config = db.get(AgentConfiguration, 1)
        if config is None:
            config = AgentConfiguration(id=1)
            db.add(config)
        db.get(VLLMProfile, candidate["primary_profile_id"]).status = "production"
        config.production_verifier_profile_id = candidate["verifier_profile_id"]
        config.production_evidence_editor_enabled = False
        db.flush()
        snapshot = live_snapshot(db, client.app.state.crypto, client.app.state.settings)
        baseline.snapshot_json = {**snapshot, "evidence_editor": editor_metadata(selected)}
        baseline.configuration_hash = configuration_digest(baseline.snapshot_json)
        config.production_evidence_editor_enabled = True
        config.production_evidence_editor_profile_id = selected.profile_id
        db.commit()
        approval = {"id": baseline.id, "snapshot": deepcopy(baseline.snapshot_json), "hash": baseline.configuration_hash}
    current = client.get(BASE)
    assert current.status_code == 200, current.text
    assert current.json()["configuration_hash"] == approval["hash"]
    return approval


def change_only_legacy_display_artifact(monkeypatch):
    original = Path.read_bytes

    def read(path):
        contents = original(path)
        return contents + b"\n# synthetic legacy display drift\n" if path.name == "evidence_display_jobs.py" else contents

    monkeypatch.setattr(Path, "read_bytes", read)


def configuration_check(review, name):
    return next(check["passed"] for check in review["checks"] if check["code"] == name)


@pytest.mark.parametrize("grouping", ["disabled", "embedding"])
def test_official_promotion_recovers_isolated_legacy_display_drift(
        client, event_payload, candidate, monkeypatch, embedding_mock, grouping):
    from app.models import Analysis, TestEvaluation as SavedEvaluation, TestRun as SavedRun
    from app.services.evidence_embedding_display_jobs_v2 import claim_next, process_job

    selected = {**candidate, "evidence_editor_enabled": False, "evidence_editor_profile_id": None}
    if grouping == "embedding":
        selected["evidence_embedding_profile_id"] = verify_embedding(client, "Synthetic recovery embedding")
        dataset = create_dataset(client)
        event = {**event_payload, "vendor_score": 2, "payload": event_payload["payload"].replace("q=test", "q=sample")}
        approved_item(client, dataset, event, "false_positive")
        run = execute(client, dataset, selected)
        complete_analysis(client, run["items"][0]["analysis_id"], event["payload"])
        with client.app.state.session_factory() as db:
            job_id = claim_next(db, "synthetic-recovery-display")
        assert job_id is not None
        process_job(client.app.state.session_factory, client.app.state.crypto, job_id, "synthetic-recovery-display")
        finalize(client, run)  # The display worker may already have frozen it.
        with client.app.state.session_factory() as db:
            assert db.scalar(select(SavedEvaluation.id).where(SavedEvaluation.test_run_id == run["id"])) is not None
    else:
        run = qualified(client, event_payload, selected)
    approval = approved_display_baseline(client, candidate, monkeypatch)
    with client.app.state.session_factory() as db:
        saved = db.get(SavedRun, run["id"])
        pinned = (deepcopy(saved.configuration_snapshot_json), saved.prompt_snapshot_ciphertext,
                  saved.input_schema_snapshot_ciphertext, saved.display_editor_snapshot_ciphertext)
    change_only_legacy_display_artifact(monkeypatch)
    rejected = client.post("/api/v1/analyses?wait_seconds=0", json={**event_payload,
        "event_id": f"synthetic-blocked-{grouping}"})
    assert rejected.status_code == 503, rejected.text
    assert rejected.json()["detail"] == "display_editor_configuration_unavailable"
    with client.app.state.session_factory() as db:
        assert db.scalar(select(Analysis.id).where(Analysis.event_id == f"synthetic-blocked-{grouping}")) is None
    review_response = client.get(f"{BASE}/preflight/{run['id']}")
    assert review_response.status_code == 200, review_response.text
    review = review_response.json()
    assert review["current"]["configuration_warning"] == "production_evidence_editor_implementation_mismatch"
    assert review["current"]["configuration_hash"] == approval["hash"]
    assert configuration_check(review, "current_production_configuration_consistent")
    assert review["eligible"], review["checks"]
    requests_before = len(embedding_mock[0])
    promoted = client.post(f"{BASE}/promote", json={"candidate_test_run_id": run["id"],
        "expected_production_configuration_hash": approval["hash"], "acknowledge_schema_change": True})
    assert promoted.status_code == 200, promoted.text
    assert len(embedding_mock[0]) == requests_before
    assert promoted.json()["configuration_hash"] == run["configuration_hash"]
    current = client.get(BASE)
    assert current.status_code == 200, current.text
    assert current.json()["snapshot"] == run["configuration_snapshot"]
    assert not current.json().get("configuration_warning") and not current.json()["drifted"]
    # New Production admission must still pass strict configuration binding.
    admitted = client.post("/api/v1/analyses?wait_seconds=0", json={**event_payload,
        "event_id": f"synthetic-recovered-{grouping}", "vendor_score": 2})
    assert admitted.status_code == 202, admitted.text
    with client.app.state.session_factory() as db:
        original = db.get(ProductionPromotion, approval["id"])
        assert original.snapshot_json == approval["snapshot"] and original.configuration_hash == approval["hash"]
        saved = db.get(SavedRun, run["id"])
        assert (saved.configuration_snapshot_json, saved.prompt_snapshot_ciphertext,
                saved.input_schema_snapshot_ciphertext, saved.display_editor_snapshot_ciphertext) == pinned


def test_legacy_display_recovery_does_not_accept_additional_live_configuration_drift(
        client, event_payload, candidate, monkeypatch):
    from app.models import InputSchemaState

    run = qualified(client, event_payload, {**candidate, "evidence_editor_enabled": False, "evidence_editor_profile_id": None})
    approval = approved_display_baseline(client, candidate, monkeypatch)
    with client.app.state.session_factory() as db:
        db.get(InputSchemaState, 1).active_version_id = candidate["input_schema_version_id"]
        db.commit()
    change_only_legacy_display_artifact(monkeypatch)
    response = client.get(f"{BASE}/preflight/{run['id']}")
    assert response.status_code == 200, response.text
    review = response.json()
    assert review["current"]["configuration_warning"] == "production_evidence_editor_implementation_mismatch"
    assert not configuration_check(review, "current_production_configuration_consistent")
    assert not review["eligible"]
    promoted = client.post(f"{BASE}/promote", json={"candidate_test_run_id": run["id"],
        "expected_production_configuration_hash": review["current"]["configuration_hash"], "acknowledge_schema_change": True})
    assert promoted.status_code == 409 and promoted.json()["detail"] == "candidate_not_eligible_for_promotion"
    with client.app.state.session_factory() as db:
        assert db.scalar(select(func.count()).select_from(ProductionPromotion).where(ProductionPromotion.kind == "promotion")) == 0
        assert db.get(ProductionPromotion, approval["id"]).snapshot_json == approval["snapshot"]


@pytest.mark.parametrize("problem,check", [
    ("pending", "official_approved_evaluation"),
    ("incomplete", "candidate_completed_without_failures"),
    ("missing_evaluation", "official_snapshot_matches_candidate"),
])
def test_legacy_display_recovery_keeps_official_evaluation_gates(
        client, event_payload, candidate, monkeypatch, problem, check):
    from app.models import Analysis, TestEvaluation as SavedEvaluation, TestRun as SavedRun

    run = qualified(client, event_payload, {**candidate, "evidence_editor_enabled": False, "evidence_editor_profile_id": None})
    approval = approved_display_baseline(client, candidate, monkeypatch)
    with client.app.state.session_factory() as db:
        if problem == "pending":
            db.get(SavedRun, run["id"]).official_evaluation_pending = True
        elif problem == "incomplete":
            db.get(Analysis, run["items"][0]["analysis_id"]).status = "processing"
        else:
            for row in db.scalars(select(SavedEvaluation).where(SavedEvaluation.test_run_id == run["id"])):
                db.delete(row)
        db.commit()
    change_only_legacy_display_artifact(monkeypatch)
    response = client.get(f"{BASE}/preflight/{run['id']}")
    assert response.status_code == 200, response.text
    review = response.json()
    assert configuration_check(review, "current_production_configuration_consistent")
    assert not configuration_check(review, check) and not review["eligible"]
    promoted = client.post(f"{BASE}/promote", json={"candidate_test_run_id": run["id"],
        "expected_production_configuration_hash": approval["hash"], "acknowledge_schema_change": True})
    assert promoted.status_code == 409 and promoted.json()["detail"] == "candidate_not_eligible_for_promotion"
    with client.app.state.session_factory() as db:
        assert db.scalar(select(func.count()).select_from(ProductionPromotion).where(ProductionPromotion.kind == "promotion")) == 0
        assert db.get(ProductionPromotion, approval["id"]).snapshot_json == approval["snapshot"]
