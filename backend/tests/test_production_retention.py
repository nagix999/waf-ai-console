"""Only generated events and isolated databases. Never calls the provider."""
from datetime import UTC, datetime, timedelta
from pathlib import Path
import json

from alembic import command
from alembic.config import Config
import pytest
from sqlalchemy import create_engine, inspect, select, text

from app.api import dashboard
from app.api import retention as api
from app.config import Settings
from app.models import (Analysis, AnalysisLabel, AccessAudit, AgentRun, AgentStep, EvidenceDisplayJob,
                        ExpiredProductionEvent, RetentionDaily, RetentionPolicy, RetentionRun, Review,
                        ValidationDataset, ValidationDatasetItem, ValidationDatasetWorkingItem)
from app.services import retention
from test_dashboard import login, synthetic_analysis

NOW = datetime(2026, 10, 12, 16, tzinfo=UTC)
SLOT = NOW + timedelta(hours=2)
PATH = "/api/v1/admin/retention"
POLICY = {"revision": 0, "enabled": True, "detail_days": 30, "stats_days": 365, "minute_kst": 180}


def case(key, days=50, **kwargs):
    created = SLOT - timedelta(days=days)
    return synthetic_analysis(key, created_at=created, **{"status": "completed", "started_at": created + timedelta(seconds=1),
        "completed_at": created + timedelta(seconds=4), "verdict": "true_positive", "severity": "HIGH",
        "result_json": {"agent": {"framework": "moduagent"}, "verdict": "true_positive"}, **kwargs})


def enable(client, monkeypatch):
    login(client)
    monkeypatch.setattr(api, "utcnow", lambda: NOW)
    result = client.post(PATH + "/preview", json=POLICY)
    assert result.status_code == 200, result.text
    preview = result.json()
    response = client.put(PATH, json={"policy": POLICY, "confirmation": preview["confirmation"]})
    assert response.status_code == 200, response.text
    assert datetime.fromisoformat(response.json()["next_due"]) == SLOT
    return preview


def run_due(client, now=SLOT):
    for i in range(50):
        if retention.tick(client.app.state.session_factory, client.app.state.crypto, now + timedelta(seconds=2*i)) == 30:
            return
    pytest.fail("scheduler never drained")


def test_explicit_preview_expiry_admin_and_concurrent_change(client, service_headers, monkeypatch):
    monkeypatch.setattr(api, "utcnow", lambda: NOW)
    assert client.get(PATH).status_code == 401
    for method, url in [("GET", PATH), ("PUT", PATH), ("POST", PATH + "/preview"), ("GET", PATH + "/statistics")]:
        assert client.request(method, url, headers=service_headers).status_code == 403
    login(client)
    defaults = client.get(PATH).json()
    assert defaults["policy"] == {**POLICY, "enabled": False} and defaults["next_due"] is None
    assert client.put(PATH, json={"policy": POLICY}).status_code == 409
    assert client.post(PATH + "/preview", json={**POLICY, "detail_days": 0}).status_code == 422
    assert client.post(PATH + "/preview", json={**POLICY, "stats_days": 25}).status_code == 422
    approval = client.post(PATH + "/preview", json=POLICY).json()["confirmation"]
    payload = {"policy": POLICY, "confirmation": approval}
    assert client.put(PATH, json={**payload, "policy": {**POLICY, "detail_days": 1}}).status_code == 409
    monkeypatch.setattr(api, "utcnow", lambda: NOW + timedelta(minutes=12))
    assert client.put(PATH, json=payload).status_code == 409
    monkeypatch.setattr(api, "utcnow", lambda: NOW)
    with client.app.state.session_factory() as db:
        db.add(case("late")); db.commit()
    assert client.put(PATH, json=payload).status_code == 409
    run_due(client)
    assert client.get(PATH).json()["stored"] == 1


def test_production_cascade_dataset_protection_retries_statistics_and_replay(client, monkeypatch, event_payload):
    sessions = client.app.state.session_factory
    with sessions() as db:
        db.add_all([case("sensitive-event"), case("active", status="processing"), case("in-test", analysis_purpose="test"),
                    case("unknown", analysis_purpose="legacy_unknown"), case("queued", status="pending"),
                    case("waiting-editor"), case("boundary", days=30), case("old-failure", status="failed"),
                    case("deferred-parent", status="failed"), case("very-old", days=410)])
        db.add(ValidationDataset(id="dataset", name="Synthetic", created_by="tester"))
        db.flush()
        db.add_all([case("old-child", retry_of_analysis_id="old-failure"),
                    case("new-child", days=1, retry_of_analysis_id="deferred-parent")])
        for model, data in [(ValidationDatasetItem, dict(revision=1)),
                            (ValidationDatasetWorkingItem, dict(content_hash="h", validation_state="valid"))]:
            db.add(model(id="copy", dataset_id="dataset", item_id="key", original_analysis_id="sensitive-event",
                internal_only=True, event_ciphertext="preserved", schema_snapshot_ciphertext="schema",
                encryption_key_version="dev", input_hash="h", created_by="test", **data))
        db.add(AnalysisLabel(analysis_id="sensitive-event", revision=1, verdict="true_positive",
            source_kind="reference", source_ref="sample", created_by="test", attachment_id="a", token_digest="x"))
        db.add(Review(analysis_id="sensitive-event", source_system="s", external_review_id="r",
                      event_id="sensitive-event", comment="sensitive comment", feedback_categories=["other"]))
        db.add(AgentRun(id="run", analysis_id="sensitive-event", status="completed"))
        db.add(EvidenceDisplayJob(analysis_id="waiting-editor", status="running", snapshot_ciphertext="job", encryption_key_version="v"))
        db.flush()
        db.add(AgentStep(run_id="run", sequence=1, name="v", step_type="llm_verifier", status="completed",
            metadata_json={"output_validation_retry":{"attempt_count":2,"attempts":[{},{}]}}))
        db.commit()
    preview = enable(client, monkeypatch)
    assert preview["scheduled_at"] == "2026-10-13T03:00:00+09:00"
    assert preview["cutoff"] == "2026-09-13T03:00:00+09:00"
    assert (preview["analyses"], preview["blocked"], preview["copies"], preview["outside_stats"]) == (4, 4, 2, 1)
    run_due(client, SLOT - timedelta(seconds=1))
    assert client.get(PATH).json()["stored"] == 10
    monkeypatch.setattr(dashboard, "utcnow", lambda: SLOT)
    before = client.get("/api/v1/dashboard/summary?days=90").json()
    run_due(client)
    after = client.get("/api/v1/dashboard/summary?days=90").json()
    for name in ("counts", "severity_counts", "evaluation_summary", "trend"):
        assert before[name] == after[name]
    assert after["archived_count"] == 2
    assert client.get(PATH).json()["runs"][0]["blocked"] == 4
    with sessions() as db:
        for model in (AgentRun, AgentStep, AnalysisLabel, Review):
            assert db.scalar(select(model)) is None
        for model in retention.COPIES:
            item = db.get(model, "copy")
            assert item.original_analysis_id is None and item.original_analysis_deleted
            assert item.internal_only and item.event_ciphertext == "preserved"
        assert set(db.scalars(select(Analysis.id))) == {"in-test","unknown","queued","boundary","active",
            "waiting-editor","deferred-parent","new-child"}
        assert not db.execute(text("PRAGMA foreign_key_check")).all()
        digest = client.app.state.crypto.expired_event_digest("synthetic-parser", "sensitive-event")
        assert db.get(ExpiredProductionEvent, digest)
        assert db.scalar(select(AccessAudit).where(AccessAudit.action == "delete_expired_analysis"))
    stats = client.get(PATH + "/statistics?date_from=2025-01-01&date_to=2026-12-31").json()
    assert stats["evaluation"]["matches"] == 1
    assert stats["counts"]["verified"] == stats["counts"]["model_retried"] == 1
    assert stats["counts"]["retry_executions"] == 1
    assert stats["timings"]["queue"]["mean_ms"] == 1000
    assert stats["timings"]["processing"]["p95_ms"] == 3000
    assert stats["categories"] == {"other": 1}
    assert "sensitive" not in json.dumps(stats)
    from app.services import analysis
    from app.schemas import AnalysisInput
    monkeypatch.setattr(analysis, "utcnow", lambda: SLOT)
    with sessions() as db, pytest.raises(analysis.AnalysisIngestError, match="event_retention_expired"):
        analysis.enqueue_analysis(db, client.app.state.crypto, "synthetic-parser",
            AnalysisInput(**{**event_payload, "event_id": "sensitive-event"}))


def test_batch_resume_after_restart_disable_and_cleanup(client, monkeypatch):
    sessions, crypto = client.app.state.session_factory, client.app.state.crypto
    with sessions() as db:
        db.add_all([case(f"item-{i}") for i in range(45)])
        db.commit()
    enable(client, monkeypatch)
    retention.tick(sessions, crypto, SLOT)
    retention.tick(sessions, crypto, SLOT)
    assert client.get(PATH).json()["runs"][0]["removed"] == 20
    run_due(client, SLOT + timedelta(minutes=5))
    run_due(client, SLOT + timedelta(minutes=15))
    with sessions() as db:
        assert db.scalar(select(RetentionDaily)).counts["counts"]["total"] == 45
        assert len(db.scalars(select(RetentionRun)).all()) == 1
        db.add(case("another")); db.commit()
    retention.tick(sessions, crypto, SLOT + timedelta(days=1))
    saved = client.put(PATH, json={"policy": {**POLICY, "revision": 1, "enabled": False}})
    assert saved.status_code == 200 and saved.json()["runs"][0]["status"] == "stopped"
    run_due(client, SLOT + timedelta(days=3))
    assert client.get(PATH).json()["stored"] == 1


def test_statistics_rollback_and_catch_up(client, monkeypatch):
    sessions = client.app.state.session_factory
    with sessions() as db:
        db.add(case("protected"))
        db.commit()
    enable(client, monkeypatch)
    original = retention.archive_batch
    def fail(*args):
        original(*args)
        args[0].flush()
        raise ValueError("synthetic")
    with monkeypatch.context() as sub:
        sub.setattr(retention, "archive_batch", fail)
        with pytest.raises(ValueError, match="synthetic"):
            run_due(client)
    with sessions() as db:
        assert db.get(Analysis, "protected") and not db.scalar(select(RetentionDaily))
        assert retention.last_run(db).status == "failed"
    run_due(client, SLOT + timedelta(days=2))
    assert client.get(PATH).json()["stored"] == 0
    run_due(client, SLOT + timedelta(days=400))
    with sessions() as db:
        assert not db.scalar(select(RetentionDaily)) and not db.scalar(select(ExpiredProductionEvent))


def test_expired_event_api_is_scoped_and_released_even_when_policy_is_paused(
        client, service_headers, event_payload, monkeypatch):
    from app.services import analysis
    event_id = event_payload["event_id"]
    item = case("admission")
    item.source_system, item.event_id = "test-parser", event_id
    with client.app.state.session_factory() as db:
        db.add(item)
        db.commit()
    enable(client, monkeypatch)
    run_due(client)
    paused = client.put(PATH, json={"policy": {**POLICY, "revision": 1, "enabled": False}})
    assert paused.status_code == 200
    client.cookies.clear()
    monkeypatch.setattr(analysis, "utcnow", lambda: SLOT + timedelta(days=29))
    url = "/api/v1/analyses?wait_seconds=0"
    result = client.post(url, json=event_payload, headers=service_headers)
    assert result.status_code == 409 and result.json()["detail"] == "event_retention_expired"
    assert client.get("/api/v1/analyses/by-event", params={"event_id": event_id}, headers=service_headers).status_code == 404
    assert client.post("/api/v1/reviews", json={"event_id": event_id}, headers=service_headers).status_code == 404
    run_due(client, SLOT + timedelta(days=31))
    with client.app.state.session_factory() as db:
        assert db.scalar(select(ExpiredProductionEvent)) is None
        assert db.scalar(select(RetentionDaily)) is not None
    monkeypatch.setattr(analysis, "utcnow", lambda: SLOT + timedelta(days=31))
    assert client.post(url, json=event_payload, headers=service_headers).status_code == 202


def test_statistics_preserve_key_and_admission_version_and_audit_access(client, service_headers, monkeypatch):
    from app.models import ProductionPromotion, ServiceApiKey
    with client.app.state.session_factory() as db:
        key = db.scalar(select(ServiceApiKey))
        db.add(ProductionPromotion(id="config", configuration_hash="fixture", snapshot_json={
            "prompt": {"fixed_rules_version": "waf-system-vTest", "content": "fixture-not-for-display"}},
            kind="baseline", actor_id="admin"))
        db.flush()
        db.add_all([case("with-version", service_api_key_id=key.id, production_configuration_id="config"),
                    case("older", service_api_key_id=key.id), case("missing-key")])
        db.commit()
    enable(client, monkeypatch)
    run_due(client)
    url = PATH + "/statistics?date_from=2026-01-01&date_to=2026-12-31"
    result = client.get(url + f"&key_id={key.id}&configuration_id=config")
    assert result.status_code == 200 and result.headers["cache-control"] == "no-store"
    assert result.json()["counts"]["total"] == 1
    assert result.json()["versions"][0]["name"].startswith("vTest")
    assert "fixture-not-for-display" not in result.text
    assert client.get(url + f"&key_id={key.id}").json()["counts"]["total"] == 2
    assert client.get(url + "&key_id=missing").status_code == 404
    monkeypatch.setattr(dashboard, "utcnow", lambda: SLOT)
    summary = client.get(f"/api/v1/dashboard/summary?days=90&service_api_key_id={key.id}").json()
    assert summary["archived_count"] == summary["counts"]["total"] == 2
    with client.app.state.session_factory() as db:
        assert db.scalar(select(AccessAudit).where(AccessAudit.action == "view_retention_statistics"))


def test_sqlite_yields_to_writer_and_throttles_overlapping_workers(tmp_path, settings):
    from app.database import Base, build_engine, build_session_factory
    from app.services.crypto import CryptoService
    engine = build_engine(f"sqlite+pysqlite:///{tmp_path / 'busy.sqlite'}", sqlite_busy_timeout_ms=20)
    sessions = build_session_factory(engine)
    crypto = CryptoService(settings.data_encryption_key, settings.encryption_key_version)
    try:
        Base.metadata.create_all(engine)
        with sessions() as db:
            db.add(RetentionPolicy(id=1, **{**POLICY, "revision": 1}, next_due=SLOT))
            db.add_all([case(f"old-{i}") for i in range(15)])
            db.add(case("busy", status="pending", analysis_purpose="test"))
            db.commit()
        with engine.connect() as other:
            other.exec_driver_sql("BEGIN IMMEDIATE")
            assert retention.tick(sessions, crypto, SLOT) == 2
        assert retention.tick(sessions, crypto, SLOT) == retention.PAUSE
        assert retention.tick(sessions, crypto, SLOT) == 1
        assert retention.tick(sessions, crypto, SLOT + timedelta(milliseconds=100)) > 0.8
        with sessions() as db:
            run = retention.last_run(db)
            assert run.status == "running" and run.removed == 5
            assert db.scalar(select(RetentionDaily)).counts["counts"]["total"] == 5
            assert db.get(Analysis, "busy")
    finally:
        engine.dispose()


def test_worker_maintenance_lane_runs_only_on_configured_file(tmp_path, settings, monkeypatch):
    from app.database import Base, build_engine, build_session_factory
    from app.services.crypto import CryptoService
    from app.worker_entrypoint_embeddings import serve_retention
    url = f"sqlite+pysqlite:///{tmp_path / 'worker.sqlite'}"
    engine = build_engine(url)
    Base.metadata.create_all(engine)
    with engine.begin() as db:
        db.execute(RetentionPolicy.__table__.insert().values(**POLICY, id=1, next_due=SLOT))
    sessions = build_session_factory(engine)
    with sessions() as db:
        db.add(case("worker"))
        db.commit()
    pauses = []
    class StopAfterRun:
        def is_set(self):
            return len(pauses) >= 5 or pauses[-1:] == [30]

        def wait(self, seconds):
            pauses.append(seconds)

    monkeypatch.setattr(retention, "utcnow", lambda: SLOT + timedelta(seconds=len(pauses)*2))
    try:
        serve_retention(settings.model_copy(update={"database_url": url}),
                        CryptoService(settings.data_encryption_key, settings.encryption_key_version), StopAfterRun())
        assert pauses == [retention.PAUSE, retention.PAUSE, 30]
        with sessions() as db:
            assert retention.last_run(db).removed == 1 and db.get(Analysis, "worker") is None
    finally:
        engine.dispose()


def test_dashboard_does_not_count_a_partial_expired_day_as_a_full_day(client, monkeypatch):
    with client.app.state.session_factory() as db:
        db.add_all([case("first", days=90), case("second", days=89)])
        db.commit()
    enable(client, monkeypatch)
    run_due(client)
    monkeypatch.setattr(dashboard, "utcnow", lambda: SLOT)
    summary = client.get("/api/v1/dashboard/summary?days=90").json()
    assert summary["archive_day_aligned"] is True
    assert summary["archived_count"] == summary["counts"]["total"] == 1
    assert summary["trend"][0]["date"] == (SLOT - timedelta(days=89)).date().isoformat()
    assert summary["attribution_unknown_count"] == 1


def test_archive_before_rolling_window_preserves_live_first_day(client, monkeypatch):
    with client.app.state.session_factory() as db:
        db.add_all([case("expired", days=30.1), case("retained", days=29.9)])
        db.commit()
    enable(client, monkeypatch)
    run_due(client)
    monkeypatch.setattr(dashboard, "utcnow", lambda: SLOT + timedelta(hours=1))
    summary = client.get("/api/v1/dashboard/summary?days=30").json()
    assert summary["archive_day_aligned"] is False and summary["archived_count"] == 0
    assert summary["counts"]["total"] == 1


@pytest.mark.parametrize("existing", [True, False])
def test_retention_migration(tmp_path, monkeypatch, existing):
    root = Path(__file__).resolve().parents[1]
    url = f"sqlite+pysqlite:///{tmp_path / 'retention-test.db'}"
    monkeypatch.setattr("app.config.get_settings", lambda: Settings(_env_file=None, database_url=url))
    config = Config(str(root / "alembic.ini"))
    config.set_main_option("script_location", str(root / "alembic"))
    engine = create_engine(url)
    if existing:
        command.upgrade(config, "head")
        command.downgrade(config, "0039_worker_queue_dispatch")
        with engine.begin() as conn:
            assert "retention_policy" not in inspect(conn).get_table_names()
            conn.execute(Analysis.__table__.insert().values(id="prior", source_system="s", event_id="id", company_name="s",
                src_ip="192.0.2.1", dest_ip="192.0.2.2", waf_vendor="v", waf_action="D", analysis_purpose="production",
                payload_ciphertext="preserve", encryption_key_version="v"))
    command.upgrade(config, "head")
    with engine.begin() as conn:
        assert conn.scalar(select(RetentionPolicy.id)) is None
        if existing:
            assert conn.scalar(select(Analysis.payload_ciphertext)) == "preserve"
        conn.execute(text("PRAGMA foreign_keys=ON"))
        for table in ("analyses", "analysis_labels"):
            plan = conn.execute(text(f"EXPLAIN QUERY PLAN DELETE FROM {table} WHERE id='synthetic'"))
            assert not any("SCAN " in row[-1] for row in plan)
        assert not conn.execute(text("pragma foreign_key_check")).all()
    engine.dispose()
