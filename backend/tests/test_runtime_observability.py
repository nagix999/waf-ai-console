"""Content-free queue and completion observations over synthetic SQLite only."""
from datetime import UTC, datetime, timedelta
import hashlib
from pathlib import Path
import uuid

import pytest
from sqlalchemy import event, select

from app.models import Analysis, ProductionPromotion, ServiceApiKey, VLLMProfile, VLLMTestRun
from app.services import runtime_status as runtime
from test_service_api_keys import login


NOW = datetime(2026, 12, 14, 12, 0, tzinfo=UTC)


def seed(db, *, status="pending", purpose="production", created=None, completed=None,
         lease=None, key=None, verdict=None):
    identifier = str(uuid.uuid4())
    row = Analysis(id=identifier, source_system="synthetic-source", event_id=identifier,
        company_name="Synthetic", src_ip="192.0.2.1", dest_ip="198.51.100.1",
        waf_vendor="generic", waf_action="D", payload_ciphertext="SYNTHETIC-PRIVATE-CONTENT",
        encryption_key_version="test-v1", extra_fields={"private": "SYNTHETIC-PRIVATE-CONTENT"},
        result_json={"private": "SYNTHETIC-PRIVATE-CONTENT"}, status=status,
        analysis_purpose=purpose, created_at=created or NOW - timedelta(minutes=10),
        completed_at=completed, lease_expires_at=lease, verdict=verdict,
        service_api_key_id=key)
    db.add(row)
    return row


def key(db, identifier, purpose="production"):
    row = ServiceApiKey(id=identifier, name=identifier, key_prefix=identifier,
        key_hash=hashlib.sha256(identifier.encode()).hexdigest(), source_system="synthetic-source",
        scopes_json=["ingest"], purpose=purpose, created_by="synthetic-admin")
    db.add(row)
    db.flush()
    return row


def test_empty_observations_do_not_invent_waits_or_live_workers(client):
    with client.app.state.session_factory() as db:
        queue = runtime._queue_observation(db, (), NOW)
        throughput = runtime._completion_throughput(db, (), NOW)
    assert queue == {"basis": "current_scope_all_admission_dates", "observed_at": NOW,
        "pending": 0, "processing": 0, "oldest_pending_at": None, "oldest_pending_age_ms": None,
        "processing_valid_lease": 0, "processing_expired_lease": 0, "processing_unrecorded_lease": 0}
    assert throughput == {"basis": "analysis_completed_at", "window_seconds": 300,
        "from": NOW - timedelta(minutes=5), "to": NOW, "completed": 0, "per_minute": 0}


def test_bad_approved_prompt_preserves_runtime_data_and_rejects_production(client, monkeypatch, event_payload, service_headers):
    login(client)
    assert client.get("/api/v1/admin/production-configurations/overview").status_code == 200
    monkeypatch.setattr(runtime, "utcnow", lambda: NOW)
    with client.app.state.session_factory() as db:
        approval = db.scalar(select(ProductionPromotion))
        expected_hash = approval.configuration_hash
        seed(db, purpose="test")
        db.commit()

    # Simulate a deployment that changed a file referenced by the approval.
    read_bytes = Path.read_bytes
    def changed_source(path):
        content = read_bytes(path)
        return content + b"\n# SYNTHETIC-PRIVATE-CONTENT\n" if path.name == "input_builder_v239.py" else content
    monkeypatch.setattr(Path, "read_bytes", changed_source)

    response = client.get("/api/v1/admin/runtime/status", params={"purpose": "test"})
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    assert "SYNTHETIC-PRIVATE-CONTENT" not in response.text
    status = response.json()
    assert status["queue"] == {"pending": 1, "processing": 0}
    assert status["queue_dispatch"]["purposes"]["test"]["configured_limit"] == 1
    assert status["production_configuration"] is None
    assert status["production_configuration_error"] == "prompt_snapshot_invalid"

    for path in ("/api/v1/admin/production-configurations", "/api/v1/admin/production-configurations/overview"):
        response = client.get(path)
        assert response.status_code == 503
        assert response.headers["cache-control"] == "no-store"
        assert response.json() == {"detail": "prompt_snapshot_invalid"}
    response = client.post("/api/v1/analyses?wait_seconds=0", json=event_payload, headers=service_headers)
    assert response.status_code == 503
    assert response.json() == {"detail": "prompt_snapshot_invalid"}
    with client.app.state.session_factory() as db:
        assert db.scalar(select(ProductionPromotion)).configuration_hash == expected_hash
        assert db.scalar(select(Analysis).where(Analysis.analysis_purpose == "production")) is None


def test_current_queue_includes_old_admissions_and_partitions_processing_leases(client):
    with client.app.state.session_factory() as db:
        seed(db, created=NOW - timedelta(days=3))
        seed(db, created=NOW - timedelta(seconds=1))
        seed(db, status="processing", lease=NOW + timedelta(seconds=1))
        seed(db, status="processing", lease=NOW - timedelta(seconds=1))
        seed(db, status="processing", lease=NOW)
        seed(db, status="processing")
        seed(db, status="completed", completed=NOW)
        seed(db, status="failed", completed=NOW)
        seed(db, status="canceled", completed=NOW)
        db.commit()
        queue = runtime._queue_observation(db, (), NOW)
    assert queue["pending"] == 2 and queue["processing"] == 4
    assert queue["oldest_pending_at"] == NOW - timedelta(days=3)
    assert queue["oldest_pending_age_ms"] == 3 * 24 * 60 * 60 * 1000
    assert queue["processing_valid_lease"] == 1
    assert queue["processing_expired_lease"] == 2
    assert queue["processing_unrecorded_lease"] == 1
    assert sum(queue[name] for name in (
        "processing_valid_lease", "processing_expired_lease", "processing_unrecorded_lease")) == queue["processing"]


def test_future_pending_clock_skew_has_zero_age_not_negative(client):
    with client.app.state.session_factory() as db:
        seed(db, created=NOW + timedelta(seconds=3))
        db.commit()
        queue = runtime._queue_observation(db, (), NOW)
    assert queue["oldest_pending_at"] == NOW + timedelta(seconds=3)
    assert queue["oldest_pending_age_ms"] == 0


def test_queue_lease_observation_includes_candidate_validation_work_already_in_legacy_queue(client):
    with client.app.state.session_factory() as db:
        profile = VLLMProfile(name="Synthetic candidate", base_url="http://10.0.0.10:8000/v1",
                              model_name="synthetic-model")
        db.add(profile)
        db.flush()
        validation = VLLMTestRun(profile_id=profile.id, mode="full", profile_fingerprint="a" * 64)
        db.add(validation)
        db.flush()
        analysis = seed(db, status="processing", purpose="test", lease=NOW + timedelta(minutes=1))
        analysis.model_test_run_id = validation.id
        db.commit()
        queue = runtime._queue_observation(db, (Analysis.analysis_purpose == "test",), NOW)
    assert queue["processing"] == queue["processing_valid_lease"] == 1
    assert queue["processing_expired_lease"] == queue["processing_unrecorded_lease"] == 0


def test_completion_rate_is_fixed_window_by_completion_not_admission(client):
    with client.app.state.session_factory() as db:
        # Old admission completing now is included, even with an inconclusive verdict.
        seed(db, status="completed", created=NOW - timedelta(days=3), completed=NOW,
             verdict="inconclusive")
        seed(db, status="completed", completed=NOW - timedelta(seconds=299))
        for completed in (None, NOW - timedelta(seconds=300), NOW - timedelta(seconds=301),
                          NOW + timedelta(microseconds=1)):
            seed(db, status="completed", completed=completed)
        for status in ("pending", "processing", "failed", "canceled"):
            seed(db, status=status, completed=NOW)
        db.commit()
        result = runtime._completion_throughput(db, (), NOW)
    assert result["completed"] == 2
    assert result["per_minute"] == 0.4
    assert result["window_seconds"] == 300


@pytest.mark.parametrize("purpose,key_id,expected_pending,expected_completed", [
    ("production", None, 2, 2), ("test", None, 1, 1),
    ("production", "key-a", 1, 1), ("production", "key-b", 1, 1),
])
def test_observations_apply_same_purpose_and_key_scope(client, purpose, key_id, expected_pending, expected_completed):
    with client.app.state.session_factory() as db:
        key(db, "key-a")
        key(db, "key-b")
        key(db, "key-test", "test")
        for selected, kind in (("key-a", "production"), ("key-b", "production"), ("key-test", "test")):
            seed(db, purpose=kind, key=selected)
            seed(db, purpose=kind, key=selected, status="completed", completed=NOW)
        db.commit()
        scope = [Analysis.analysis_purpose == purpose]
        if key_id is not None:
            scope.append(Analysis.service_api_key_id == key_id)
        queue = runtime._queue_observation(db, scope, NOW)
        throughput = runtime._completion_throughput(db, scope, NOW)
    assert queue["pending"] == expected_pending
    assert throughput["completed"] == expected_completed


def test_runtime_adds_observations_without_changing_existing_window_contract(client, monkeypatch):
    login(client)
    monkeypatch.setattr(runtime, "utcnow", lambda: NOW)
    with client.app.state.session_factory() as db:
        seed(db, created=NOW - timedelta(days=3))
        seed(db, status="completed", created=NOW - timedelta(days=2), completed=NOW)
        seed(db, status="failed", created=NOW - timedelta(minutes=10), completed=NOW)
        seed(db, purpose="test")
        db.commit()
    response = client.get("/api/v1/admin/runtime/status?window=1h&purpose=production")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["queue"] == {"pending": 1, "processing": 0}
    assert body["queue_observation"]["oldest_pending_age_ms"] == 3 * 24 * 60 * 60 * 1000
    assert body["completion_throughput"]["completed"] == 1
    assert body["completion_throughput"]["per_minute"] == 0.2
    assert body["request_count"] == 1
    assert body["outcome_summary"]["completed"] == 0
    assert body["outcome_summary"]["failed"] == 1
    assert body["retry_basis"] == "queue_claim_attempts"
    assert body["health"]["assigned_models"]["status"] == "unknown"
    assert response.headers["cache-control"] == "no-store"
    assert "SYNTHETIC-PRIVATE-CONTENT" not in response.text


def test_runtime_observations_honor_key_filter_and_admin_auth(client, monkeypatch, service_headers):
    login(client)
    monkeypatch.setattr(runtime, "utcnow", lambda: NOW)
    with client.app.state.session_factory() as db:
        key(db, "key-a")
        key(db, "key-b")
        seed(db, key="key-a", created=NOW - timedelta(days=2))
        seed(db, key="key-b", created=NOW - timedelta(days=3))
        seed(db, key="key-b", status="completed", completed=NOW)
        db.commit()
    response = client.get("/api/v1/admin/runtime/status?window=1h&purpose=production&service_api_key_id=key-a")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["queue_observation"]["pending"] == 1
    assert body["queue_observation"]["oldest_pending_age_ms"] == 2 * 24 * 60 * 60 * 1000
    assert body["completion_throughput"]["completed"] == 0
    assert client.get("/api/v1/admin/runtime/status?purpose=test&service_api_key_id=key-a").status_code == 404
    client.cookies.clear()
    assert client.get("/api/v1/admin/runtime/status", headers=service_headers).status_code == 403
    assert client.get("/api/v1/admin/runtime/status").status_code == 401


def test_observations_use_two_aggregate_reads_without_hydration_or_sensitive_columns(client):
    with client.app.state.session_factory() as db:
        seed(db)
        seed(db, status="completed", completed=NOW)
        db.commit()
    engine = client.app.state.engine
    statements = []
    forbidden = {"payload_ciphertext", "result_json", "extra_fields", "input_ciphertext", "output_ciphertext"}
    def inspect_query(_connection, cursor, statement, _parameters, _context, _many):
        statements.append(statement)
        assert statement.lstrip().upper().startswith("SELECT")
        assert not any(column in statement for column in forbidden)
        assert cursor.description is not None
    def no_hydration(_target, _context):
        pytest.fail("Runtime observations must not hydrate Analysis")
    event.listen(engine, "after_cursor_execute", inspect_query)
    event.listen(Analysis, "load", no_hydration)
    try:
        with client.app.state.session_factory() as db:
            assert runtime._queue_observation(db, (), NOW)["pending"] == 1
            assert runtime._completion_throughput(db, (), NOW)["completed"] == 1
    finally:
        event.remove(engine, "after_cursor_execute", inspect_query)
        event.remove(Analysis, "load", no_hydration)
    assert len(statements) == 2
