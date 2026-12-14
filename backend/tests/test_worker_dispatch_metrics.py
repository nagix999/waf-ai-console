"""Synthetic worker diagnostics: measured dispatch activity, never WAF content."""

from contextlib import contextmanager
from copy import deepcopy
from datetime import UTC, datetime, timedelta
import hashlib
import sqlite3
from threading import Event
from types import SimpleNamespace

import pytest
from sqlalchemy import event
from sqlalchemy.exc import OperationalError

from app.models import Analysis, ConcurrencyConfiguration, ServiceApiKey, WorkerHeartbeat
from app.services import runtime_status as runtime
from app.services import worker_coordinator_stable as coordinator
from app.services.concurrency import QUEUE_LIMIT_OBSERVATION
from app.services.worker_dispatch_metrics import DispatchMetrics, dispatch_document
from test_service_api_keys import login


NOW = datetime(2026, 12, 14, 12, 0, tzinfo=UTC)
PRIVATE = "SYNTHETIC-PRIVATE-WORKER-CONTENT"
STATUS = "/api/v1/admin/runtime/status"


def sample(*, limit=None, started=0, attempts=0, total=0, maximum=None, locks=0):
    return {"observed_limit": limit, "started": started, "claim_attempts": attempts,
            "claim_total_ms": total, "claim_max_ms": maximum, "sqlite_lock_retries": locks}


def report(seconds=15, *, production=None, test=None):
    return {"window_seconds": seconds, "purposes": {
        "production": sample() if production is None else production,
        "test": sample() if test is None else test}}


def worker_row(db, identifier, snapshot=None, *, age=0, kind="analysis"):
    row = WorkerHeartbeat(worker_id=identifier, worker_kind=kind,
                          observed_at=NOW - timedelta(seconds=age), queue_dispatch_json=snapshot)
    db.add(row)
    return row


def expected_purpose(*, configured=1, observed_min=None, observed_max=None, started=None,
                     rate=None, attempts=None, mean=None, maximum=None, locks=None):
    return {"configured_limit": configured, "observed_limit_min": observed_min,
            "observed_limit_max": observed_max, "started": started,
            "started_per_minute": rate, "claim_attempts": attempts, "claim_mean_ms": mean,
            "claim_max_ms": maximum, "sqlite_lock_retries": locks}


def status(client, monkeypatch, **params):
    monkeypatch.setattr(runtime, "utcnow", lambda: NOW)
    response = client.get(STATUS, params=params)
    assert response.status_code == 200, response.text
    assert response.headers["cache-control"] == "no-store"
    assert PRIVATE not in response.text
    return response.json()


def test_metrics_ignore_short_windows_and_idle_probes():
    metrics = DispatchMetrics(100)
    metrics.claim("test", 800)
    metrics.claim("production", 900, observed_limit=None, sqlite_locked=False)
    assert metrics.snapshot(100) is None
    assert metrics.snapshot(100.999) is None
    assert metrics.snapshot(101) == report(1)


def test_metrics_partition_claims_and_count_lock_attempts_without_an_observed_limit():
    metrics = DispatchMetrics(100)
    metrics.claim("test", 12, observed_limit=4)
    metrics.claim("test", 8, observed_limit=5)
    metrics.claim("test", 20, sqlite_locked=True)
    metrics.claim("test", 1000)  # A content-free idle probe must not skew latency.
    metrics.start("test")
    metrics.start("test")
    metrics.claim("production", 3, observed_limit=7)
    metrics.start("production")
    expected = report(10, production=sample(limit=7, started=1, attempts=1, total=3, maximum=3),
                      test=sample(limit=5, started=2, attempts=3, total=40, maximum=20, locks=1))
    assert metrics.snapshot(110) == expected
    # Returned documents must not mutate the live counters.
    metrics.snapshot(110)["purposes"]["test"]["started"] = 999
    assert metrics.snapshot(110) == expected
    metrics.reset(110)
    assert metrics.snapshot(110.5) is None
    assert metrics.snapshot(112) == report(2)


def test_claim_phases_keep_their_own_sample_counts_and_reset_without_changing_legacy_shape():
    metrics = DispatchMetrics(0)
    metrics.claim("test", 10, observed_limit=4, phases={"connection": 1, "ready_check": 2})
    metrics.claim("test", 30, observed_limit=4,
                  phases={"connection": 3, "ready_check": 0, "assignment": 5})
    metrics.claim("test", 100, observed_limit=4)  # An older caller has no phase samples.
    metrics.claim("test", 999, phases={"assignment": 999})  # Idle probes stay excluded.
    expected = report(15, test=sample(limit=4, attempts=3, total=140, maximum=100))
    expected["purposes"]["test"]["claim_phases"] = {
        "connection": {"total_ms": 4, "samples": 2},
        "ready_check": {"total_ms": 2, "samples": 2},
        "assignment": {"total_ms": 5, "samples": 1}}
    assert metrics.snapshot(15) == expected
    metrics.reset(15)
    assert metrics.snapshot(30) == report(15)


def test_runtime_without_worker_observations_returns_null_instead_of_measured_zero(client, monkeypatch):
    login(client)
    body = status(client, monkeypatch)
    assert body["queue_dispatch"] == {
        "basis": "worker_dispatch_heartbeat", "scope": "all_api_keys_by_purpose",
        "freshness_seconds": 45, "workers_active": 0, "workers_reporting": 0,
        "purposes": {"production": expected_purpose(), "test": expected_purpose()}}
    assert body["health"]["assigned_models"]["status"] == "unknown"


@pytest.mark.parametrize("measured", [False, True])
def test_fresh_legacy_heartbeat_and_measured_idle_are_distinct(client, monkeypatch, measured):
    login(client)
    with client.app.state.session_factory() as db:
        worker_row(db, "synthetic-worker", report() if measured else None)
        db.commit()
    body = status(client, monkeypatch, purpose="test")
    dispatch = body["queue_dispatch"]
    assert dispatch["workers_active"] == 1
    assert dispatch["workers_reporting"] == int(measured)
    assert dispatch["purposes"] == {"test": expected_purpose(
        started=0 if measured else None, rate=0 if measured else None,
        attempts=0 if measured else None, locks=0 if measured else None)}
    assert body["health"]["analysis_worker"]["status"] == "healthy"
    assert body["health"]["assigned_models"]["status"] == "unknown"


def test_fresh_heartbeat_without_snapshot_clears_previous_measurements(client, monkeypatch):
    login(client)
    monkeypatch.setattr(runtime, "utcnow", lambda: NOW - timedelta(seconds=15))
    runtime.heartbeat(client.app.state.session_factory, "synthetic-worker", "analysis",
                      report(15, production=sample(started=2)))
    monkeypatch.setattr(runtime, "utcnow", lambda: NOW)
    runtime.heartbeat(client.app.state.session_factory, "synthetic-worker", "analysis")
    dispatch = status(client, monkeypatch, purpose="production")["queue_dispatch"]
    assert dispatch["workers_active"] == 1
    assert dispatch["workers_reporting"] == 0
    assert dispatch["purposes"] == {"production": expected_purpose()}


def test_real_claim_reports_test_limit_and_timing_in_runtime_status(client, monkeypatch):
    login(client)
    sessions, crypto = client.app.state.session_factory, client.app.state.crypto
    with sessions() as db:
        db.add(ConcurrencyConfiguration(id=1, production=3, test=128, server_limits={}))
        item = Analysis(source_system="synthetic-dispatch", event_id="synthetic-event", analysis_purpose="test",
                        company_name="Example", src_ip="192.0.2.1", dest_ip="192.0.2.2", waf_vendor="generic",
                        waf_action="D", payload_ciphertext=crypto.encrypt_text(PRIVATE),
                        encryption_key_version=crypto.key_version)
        db.add(item)
        db.commit()
        item_id = item.id
    metrics = DispatchMetrics(0)
    assert coordinator._claim_analyses(sessions, "synthetic-worker", 60, "production", metrics, 4) == []
    claims = coordinator._claim_analyses(sessions, "synthetic-worker", 60, "test", metrics, 4)
    assert len(claims) == 1
    assert claims[0][0] == item_id and claims[0][2] == 1
    metrics.start("test")
    monkeypatch.setattr(runtime, "utcnow", lambda: NOW)
    runtime.heartbeat(sessions, "synthetic-worker", "analysis", metrics.snapshot(15))

    dispatch = status(client, monkeypatch)["queue_dispatch"]
    assert dispatch["purposes"]["production"] == expected_purpose(configured=3, started=0, rate=0, attempts=0, locks=0)
    test_stats = dispatch["purposes"]["test"]
    duration = test_stats["claim_mean_ms"]
    assert duration >= 0
    phases = test_stats.pop("claim_phase_mean_ms")
    assert set(phases) == {"connection", "ready_check", "configuration", "assignment"}
    assert all(0 <= value <= duration for value in phases.values())
    assert test_stats == expected_purpose(configured=128, observed_min=128, observed_max=128,
                                          started=1, rate=4, attempts=1, mean=duration, maximum=duration, locks=0)


def test_runtime_aggregates_per_worker_rates_and_weighted_claim_latency(client, monkeypatch):
    login(client)
    first = report(10,
        production=sample(limit=2, started=1, attempts=1, total=3, maximum=3),
        test=sample(limit=4, started=2, attempts=2, total=30, maximum=20, locks=1))
    second = report(20, test=sample(limit=8, started=3, attempts=3, total=120, maximum=70, locks=2))
    first["raw_payload"] = PRIVATE
    first["purposes"]["test"]["error_message"] = PRIVATE
    with client.app.state.session_factory() as db:
        db.add(ConcurrencyConfiguration(id=1, production=9, test=11, server_limits={}))
        worker_row(db, PRIVATE, first, age=15)
        worker_row(db, "synthetic-both", second, age=30, kind="both")
        worker_row(db, "synthetic-legacy")
        db.commit()
    body = status(client, monkeypatch, window="1h", purpose="all")
    assert body["queue_dispatch"] == {
        "basis": "worker_dispatch_heartbeat", "scope": "all_api_keys_by_purpose",
        "freshness_seconds": 45, "workers_active": 3, "workers_reporting": 2,
        "purposes": {
            "production": expected_purpose(configured=9, observed_min=2, observed_max=2,
                started=1, rate=6, attempts=1, mean=3, maximum=3, locks=0),
            "test": expected_purpose(configured=11, observed_min=4, observed_max=8,
                started=5, rate=21, attempts=5, mean=30, maximum=70, locks=3)}}
    # Request-history windows cannot reweight worker heartbeat windows.
    assert status(client, monkeypatch, window="7d")["queue_dispatch"] == body["queue_dispatch"]
    assert body["health"]["model_worker"]["status"] == "healthy"
    assert body["health"]["assigned_models"]["status"] == "unknown"


def test_runtime_phase_means_weight_only_reported_samples_and_preserve_missing_fields(client, monkeypatch):
    login(client)
    first = report(10, test=sample(limit=4, attempts=2, total=60, maximum=40))
    first["purposes"]["test"]["claim_phases"] = {
        "connection": {"total_ms": 20, "samples": 2},
        "ready_check": {"total_ms": 0, "samples": 1},
        "configuration": {"total_ms": 12, "samples": 2}}
    second = report(20, test=sample(limit=4, attempts=1, total=40, maximum=40))
    second["purposes"]["test"]["claim_phases"] = {
        "connection": {"total_ms": 30, "samples": 1},
        "assignment": {"total_ms": 7, "samples": 1}}
    legacy = report(15, test=sample(limit=4, attempts=100, total=1000, maximum=10))
    stale = report(15, test=sample(limit=4, attempts=1, total=1000, maximum=1000))
    stale["purposes"]["test"]["claim_phases"] = {"connection": {"total_ms": 999, "samples": 1}}
    with client.app.state.session_factory() as db:
        worker_row(db, "synthetic-phases-a", first)
        worker_row(db, "synthetic-phases-b", second)
        worker_row(db, "synthetic-legacy", legacy)
        worker_row(db, "synthetic-stale", stale, age=46)
        db.commit()
    dispatch = status(client, monkeypatch)["queue_dispatch"]
    assert dispatch["workers_reporting"] == 3
    assert "claim_phase_mean_ms" not in dispatch["purposes"]["production"]
    measured = dispatch["purposes"]["test"]
    assert measured["claim_attempts"] == 103
    assert measured["claim_mean_ms"] == pytest.approx(1100 / 103)
    assert measured["claim_phase_mean_ms"] == {
        "connection": pytest.approx(50 / 3), "ready_check": 0, "configuration": 6, "assignment": 7}


def test_only_current_analysis_workers_contribute_and_freshness_boundary_is_inclusive(client, monkeypatch):
    login(client)
    with client.app.state.session_factory() as db:
        worker_row(db, "synthetic-boundary", report(10, test=sample(started=1)), age=45)
        worker_row(db, "synthetic-stale", report(10, test=sample(started=100)), age=45.001)
        worker_row(db, "synthetic-future", report(10, test=sample(started=100)), age=-1)
        worker_row(db, "synthetic-model", report(10, test=sample(started=100)), kind="model_test")
        db.commit()
    dispatch = status(client, monkeypatch, purpose="test")["queue_dispatch"]
    assert dispatch["workers_active"] == dispatch["workers_reporting"] == 1
    assert dispatch["purposes"] == {"test": expected_purpose(started=1, rate=6, attempts=0, locks=0)}


@pytest.mark.parametrize("purpose", ["production", "test"])
def test_key_filtered_requests_explicitly_keep_worker_wide_purpose_metrics(client, monkeypatch, purpose):
    login(client)
    with client.app.state.session_factory() as db:
        db.add(ServiceApiKey(id="synthetic-key", name="Synthetic", key_prefix="synthetic",
            key_hash=hashlib.sha256(b"synthetic-key").hexdigest(), source_system="synthetic-source",
            scopes_json=["ingest"], purpose=purpose, created_by="synthetic-admin"))
        worker_row(db, "synthetic-worker", report(15,
            production=sample(started=1), test=sample(started=2)))
        db.commit()
    all_keys = status(client, monkeypatch, purpose=purpose)["queue_dispatch"]
    selected_key = status(client, monkeypatch, purpose=purpose,
                          service_api_key_id="synthetic-key")["queue_dispatch"]
    assert all_keys == selected_key
    assert selected_key["scope"] == "all_api_keys_by_purpose"
    assert set(selected_key["purposes"]) == {purpose}
    assert selected_key["purposes"][purpose]["started"] == (1 if purpose == "production" else 2)


@pytest.mark.parametrize("malformed", [
    {}, report(0), report("15"),
    {"window_seconds": 15, "purposes": {"production": sample(), "test": {"started": 1}}},
], ids=["empty", "zero-window", "string-window", "missing-counter"])
def test_malformed_snapshots_do_not_break_status_or_invent_measurements(client, monkeypatch, malformed):
    login(client)
    with client.app.state.session_factory() as db:
        worker_row(db, "synthetic-invalid", deepcopy(malformed))
        db.commit()
    dispatch = status(client, monkeypatch)["queue_dispatch"]
    assert dispatch["workers_active"] == 1
    assert dispatch["workers_reporting"] == 0
    assert dispatch["purposes"] == {"production": expected_purpose(), "test": expected_purpose()}


def test_dispatch_configuration_read_selects_only_limits(client):
    statements = []
    def record(_connection, _cursor, statement, _parameters, _context, _many):
        statements.append(statement.lower())
    def no_hydration(_target, _context):
        pytest.fail("Dispatch diagnostics must not hydrate server configuration")
    event.listen(client.app.state.engine, "after_cursor_execute", record)
    event.listen(ConcurrencyConfiguration, "load", no_hydration)
    try:
        with client.app.state.session_factory() as db:
            dispatch = dispatch_document(db, [], "all")
    finally:
        event.remove(client.app.state.engine, "after_cursor_execute", record)
        event.remove(ConcurrencyConfiguration, "load", no_hydration)
    assert len(statements) == 1
    assert statements[0].lstrip().startswith("select")
    assert "concurrency_configuration.production" in statements[0]
    assert "concurrency_configuration.test" in statements[0]
    assert not any(column in statements[0] for column in (
        "server_limits", "production_reservations", "payload_ciphertext", "result_json", "extra_fields"))
    assert dispatch["purposes"]["production"]["configured_limit"] == 1


@pytest.mark.parametrize("scenario", ["idle", "limit", "sqlite-locked"])
def test_claim_instrumentation_uses_observed_limit_and_counts_sqlite_retry(monkeypatch, scenario):
    db = SimpleNamespace(info={})
    @contextmanager
    def sessions():
        yield db
    def claim(_db, _owner, seconds, *, purpose, limit, timings):
        assert seconds == 60 and purpose == "test" and limit == 4
        assert isinstance(timings, dict)
        if scenario == "sqlite-locked":
            failure = sqlite3.OperationalError("database is locked")
            failure.sqlite_errorcode = sqlite3.SQLITE_BUSY
            raise OperationalError("synthetic statement", {}, failure)
        if scenario == "limit":
            _db.info[QUEUE_LIMIT_OBSERVATION]["test"] = 7
            return [("synthetic-analysis", "synthetic-owner", 1)]
        return []
    clock = iter((1, 1.025))
    monkeypatch.setattr(coordinator, "monotonic", lambda: next(clock))
    monkeypatch.setattr(coordinator, "claim_batch", claim)
    metrics = DispatchMetrics(0)
    if scenario == "sqlite-locked":
        with pytest.raises(OperationalError):
            coordinator._claim_analyses(sessions, "synthetic-worker", 60, "test", metrics, 4)
    else:
        actual = coordinator._claim_analyses(sessions, "synthetic-worker", 60, "test", metrics, 4)
        assert actual == ([("synthetic-analysis", "synthetic-owner", 1)] if scenario == "limit" else [])
    measured = metrics.snapshot(2)["purposes"]["test"]
    expected = sample() if scenario == "idle" else sample(
        limit=7 if scenario == "limit" else None, attempts=1,
        total=pytest.approx(25), maximum=pytest.approx(25), locks=int(scenario == "sqlite-locked"))
    assert measured == expected


@pytest.mark.parametrize("attempts,submission_fails", [
    ((1,), False), ((2,), False), ((1,), True), ((1, 2, 1, 1), False),
], ids=["first-start", "reclaim", "submission-rejected", "stop-after-four-claims"])
def test_only_successful_first_submissions_increment_start_count(client, monkeypatch, attempts, submission_fails):
    stop, submissions = Event(), []
    metrics = DispatchMetrics(0)
    class Pool:
        def __init__(self, **_kwargs):
            pass
        def __enter__(self):
            return self
        def __exit__(self, *_args):
            return False
        def submit(self, *args, **kwargs):
            submissions.append((args, kwargs))
            if submission_fails:
                raise RuntimeError("synthetic submission failure")
            return object()
    def claim(_sessions, _worker_id, _lease, purpose, measured, limit):
        assert purpose == "production" and measured is metrics
        assert limit == 4
        # Every acquired lease still needs submission when stop arrives after claim.
        stop.set()
        return [(f"synthetic-analysis-{index}", f"synthetic-owner-{index}", attempt)
                for index, attempt in enumerate(attempts)]
    monkeypatch.setattr(coordinator, "ThreadPoolExecutor", Pool)
    monkeypatch.setattr(coordinator, "DispatchMetrics", lambda _now: metrics)
    monkeypatch.setattr(coordinator, "build_worker_check_engine", lambda _engine: None)
    monkeypatch.setattr(coordinator, "build_worker_slot_engine", lambda _engine: None)
    monkeypatch.setattr(coordinator, "_claim_analyses", claim)
    monkeypatch.setattr(runtime, "heartbeat", lambda *_args: None)
    monkeypatch.setattr("app.services.official_evaluations.recover_pending_evaluations", lambda *_args, **_kwargs: None)
    settings = SimpleNamespace(worker_role="analysis", job_lease_seconds=60, worker_poll_seconds=.01)
    def serve():
        coordinator.serve(client.app.state.session_factory, None, settings,
                          "synthetic-worker", stop=stop, install_signals=False)
    if submission_fails:
        with pytest.raises(RuntimeError, match="synthetic submission failure"):
            serve()
    else:
        serve()
    assert len(submissions) == (1 if submission_fails else len(attempts))
    for index, (args, _kwargs) in enumerate(submissions):
        assert args[-3:] == (f"synthetic-analysis-{index}", f"synthetic-owner-{index}", attempts[index])
    measured = metrics.snapshot(coordinator.monotonic() + 1)["purposes"]
    assert measured["production"]["started"] == (0 if submission_fails else attempts.count(1))
    assert measured["test"]["started"] == 0


def test_dispatch_diagnostics_remain_admin_only(client, service_headers):
    assert client.get(STATUS, headers=service_headers).status_code == 403
    assert client.get(STATUS).status_code == 401
