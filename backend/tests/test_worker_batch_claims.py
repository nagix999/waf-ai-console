"""Bounded atomic claims against a temporary real SQLite WAL database."""
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
import math
from threading import Barrier

import pytest
from sqlalchemy import event, func, select

from app import worker
from app.models import AgentRun, AgentStep, Analysis, VLLMProfile, VLLMTestRun, utcnow
from app.services.worker_queue_claims import claim_batch
from test_concurrency import configure, runtime, seed


PHASES = {"connection", "ready_check", "configuration", "assignment"}


def take(runtime, *, purpose="production", owner="synthetic-batch-worker", limit=4, timings=None):
    with runtime[2]() as db:
        return claim_batch(db, owner, 300, purpose=purpose, limit=limit, timings=timings)


def set_live(runtime, identifier, *, owner="synthetic-existing-owner", attempt=2):
    with runtime[2]() as db:
        row = db.get(Analysis, identifier)
        row.status = "processing"
        row.lease_owner = owner
        row.lease_expires_at = utcnow() + timedelta(minutes=5)
        row.attempt_count = attempt
        row.started_at = utcnow() - timedelta(seconds=3)
        db.commit()


def validation_run(db):
    profile = VLLMProfile(name="Synthetic model validation", model_name="synthetic-model",
                          base_url="http://10.0.0.10:8000/v1")
    db.add(profile)
    db.flush()
    run = VLLMTestRun(profile_id=profile.id, profile_fingerprint="a" * 64, mode="full", include_dataset=True)
    db.add(run)
    db.flush()
    return run.id


@pytest.mark.parametrize("limit,expected", ((1, 1), (2, 2), (4, 4), (99, 4)))
def test_batch_is_hard_bounded_and_returns_only_durable_claim_tuples(runtime, limit, expected):
    configure(runtime, production=12, test=12)
    identifiers = seed(runtime, 8)
    timings, commits = {}, []
    with runtime[2]() as db:
        event.listen(db, "after_commit", lambda _session: commits.append(True))
        claims = claim_batch(db, "synthetic-worker", 300, purpose="production", limit=limit, timings=timings)
    assert len(claims) == expected and len(commits) == 1
    assert all(isinstance(item, tuple) and len(item) == 3 for item in claims)
    assert len({identifier for identifier, _owner, _attempt in claims}) == expected
    assert PHASES <= set(timings)
    assert all(type(timings[key]) in (int, float) and math.isfinite(timings[key]) and timings[key] >= 0 for key in PHASES)
    with runtime[2]() as db:
        for identifier, owner, attempt in claims:
            assert identifier in identifiers and isinstance(owner, str) and owner and attempt == 1
            row = db.get(Analysis, identifier)
            assert (row.status, row.lease_owner, row.attempt_count) == ("processing", owner, attempt)
            assert row.started_at is not None and row.lease_expires_at > utcnow().replace(tzinfo=None)


@pytest.mark.parametrize("purpose", ("production", "test"))
def test_existing_live_claim_counts_toward_selected_purpose_cap_only(runtime, purpose):
    configure(runtime, production=3, test=3)
    identifiers = seed(runtime, 6, purpose)
    other_purpose = "test" if purpose == "production" else "production"
    other = seed(runtime, 1, other_purpose)[0]
    set_live(runtime, identifiers[0])
    set_live(runtime, other)
    claims = take(runtime, purpose=purpose)
    assert len(claims) == 2
    assert identifiers[0] not in {row[0] for row in claims} and other not in {row[0] for row in claims}
    assert take(runtime, purpose=purpose) == []
    with runtime[2]() as db:
        live = db.get(Analysis, identifiers[0])
        assert (live.lease_owner, live.attempt_count) == ("synthetic-existing-owner", 2)
        assert db.get(Analysis, other).lease_owner == "synthetic-existing-owner"
        assert db.scalar(select(func.count()).select_from(Analysis).where(
            Analysis.status == "processing", Analysis.analysis_purpose == purpose)) == 3


def test_two_coordinators_cannot_claim_duplicates_or_exceed_shared_cap(runtime):
    configure(runtime, production=7, test=1)
    identifiers = seed(runtime, 12)
    set_live(runtime, identifiers[0])
    barrier = Barrier(2)
    def coordinator(index):
        with runtime[2]() as db:
            barrier.wait(timeout=5)
            return claim_batch(db, f"synthetic-coordinator-{index}", 300, purpose="production", limit=4)
    with ThreadPoolExecutor(max_workers=2) as pool:
        batches = list(pool.map(coordinator, range(2)))
    assert all(len(batch) <= 4 for batch in batches)
    claims = [item for batch in batches for item in batch]
    assert len(claims) == 6 and len({row[0] for row in claims}) == 6
    with runtime[2]() as db:
        assert db.scalar(select(func.count()).select_from(Analysis).where(
            Analysis.status == "processing", Analysis.lease_expires_at > utcnow())) == 7
        assert db.get(Analysis, identifiers[0]).lease_owner == "synthetic-existing-owner"


def test_expired_attempt_recovery_preserves_pins_and_invalidates_only_unfinished_history(runtime):
    configure(runtime, production=3, test=1)
    expired, pending, active = seed(runtime, 3)
    set_live(runtime, active)
    original_started = (utcnow() - timedelta(minutes=10)).replace(tzinfo=None)
    finished_at = original_started + timedelta(seconds=1)
    with runtime[2]() as db:
        old = db.get(Analysis, expired)
        old.status, old.lease_owner, old.attempt_count = "processing", "synthetic-lost-owner", 2
        old.lease_expires_at = utcnow() - timedelta(seconds=1)
        old.started_at = original_started
        old.prompt_snapshot_ciphertext = "synthetic-immutable-prompt"
        old.execution_snapshot_ciphertext = "synthetic-immutable-execution"
        raw_pin = old.payload_ciphertext
        abandoned = AgentRun(analysis_id=expired, status="running", started_at=original_started)
        completed = AgentRun(analysis_id=expired, status="completed", started_at=original_started,
                             completed_at=finished_at)
        db.add_all((abandoned, completed))
        db.flush()
        unfinished_step = AgentStep(run_id=abandoned.id, sequence=2, step_type="llm_primary", name="Synthetic running",
            status="running", input_ciphertext="synthetic-encrypted-input", metadata_json={"duration_ms": 5,
                "timing_measured": True, "synthetic_counter": 1}, started_at=original_started)
        completed_step = AgentStep(run_id=abandoned.id, sequence=1, step_type="input", name="Synthetic completed",
            status="completed", metadata_json={"duration_ms": 7}, started_at=original_started, completed_at=finished_at)
        db.add_all((unfinished_step, completed_step))
        db.commit()
        run_ids, step_ids = (abandoned.id, completed.id), (unfinished_step.id, completed_step.id)
    claims = take(runtime)
    assert {row[0] for row in claims} == {expired, pending}
    recovered = next(row for row in claims if row[0] == expired)
    assert recovered[2] == 3 and recovered[1] != "synthetic-lost-owner"
    with runtime[2]() as db:
        old = db.get(Analysis, expired)
        assert old.started_at == original_started and old.attempt_count == 3
        assert old.payload_ciphertext == raw_pin
        assert old.prompt_snapshot_ciphertext == "synthetic-immutable-prompt"
        assert old.execution_snapshot_ciphertext == "synthetic-immutable-execution"
        abandoned, completed = (db.get(AgentRun, identifier) for identifier in run_ids)
        assert abandoned.status == "failed" and abandoned.failure_id == worker.LEASE_EXPIRED_FAILURE
        assert abandoned.completed_at is None
        assert completed.status == "completed" and completed.completed_at == finished_at
        unfinished, finished = (db.get(AgentStep, identifier) for identifier in step_ids)
        assert unfinished.status == "failed" and unfinished.completed_at is None
        assert unfinished.input_ciphertext == "synthetic-encrypted-input"
        assert unfinished.metadata_json["timing_incomplete"] is True
        assert unfinished.metadata_json["error_code"] == worker.LEASE_EXPIRED_FAILURE
        assert "duration_ms" not in unfinished.metadata_json
        assert unfinished.metadata_json["synthetic_counter"] == 1
        assert finished.status == "completed" and finished.completed_at == finished_at
        assert finished.metadata_json == {"duration_ms": 7}
        assert db.get(Analysis, active).lease_owner == "synthetic-existing-owner"


def test_candidate_model_validation_is_not_claimed_or_counted_as_ordinary_lane_work(runtime):
    configure(runtime, production=1, test=4)
    candidate_pending, candidate_live, candidate_expired = seed(runtime, 3, "test")
    ordinary = seed(runtime, 5, "test")
    set_live(runtime, candidate_live)
    with runtime[2]() as db:
        validation_id = validation_run(db)
        for identifier in (candidate_pending, candidate_live, candidate_expired):
            db.get(Analysis, identifier).model_test_run_id = validation_id
        expired = db.get(Analysis, candidate_expired)
        expired.status, expired.lease_owner, expired.attempt_count = "processing", "synthetic-validation-owner", 2
        expired.lease_expires_at = utcnow() - timedelta(seconds=1)
        db.commit()
    claims = take(runtime, purpose="test")
    assert len(claims) == 4 and {row[0] for row in claims} <= set(ordinary)
    with runtime[2]() as db:
        assert db.get(Analysis, candidate_pending).status == "pending"
        assert db.get(Analysis, candidate_live).lease_owner == "synthetic-existing-owner"
        assert db.get(Analysis, candidate_expired).attempt_count == 2


def test_production_lane_keeps_legacy_unknown_eligibility(runtime):
    configure(runtime, production=2, test=1)
    legacy = seed(runtime, 1, "legacy_unknown")[0]
    test = seed(runtime, 1, "test")[0]
    claims = take(runtime, purpose="production")
    assert [row[0] for row in claims] == [legacy]
    with runtime[2]() as db:
        assert db.get(Analysis, test).status == "pending"


@pytest.mark.parametrize("idle", ("empty", "other-purpose", "validation-only"))
def test_idle_batch_only_reads_and_returns_empty_without_configuration_writes(runtime, idle):
    if idle == "other-purpose":
        seed(runtime, 1, "test")
    elif idle == "validation-only":
        identifier = seed(runtime, 1, "production")[0]
        with runtime[2]() as db:
            db.get(Analysis, identifier).model_test_run_id = validation_run(db)
            db.commit()
    statements = []
    def observe(_connection, _cursor, statement, *_args):
        statements.append(statement.lstrip().lower())
    event.listen(runtime[1], "before_cursor_execute", observe)
    try:
        assert take(runtime) == []
    finally:
        event.remove(runtime[1], "before_cursor_execute", observe)
    assert not any(statement.startswith(("insert", "update", "delete", "replace", "begin immediate"))
                   for statement in statements)


def test_batch_commit_failure_rolls_back_claims_and_previous_history_changes(runtime):
    configure(runtime, production=4, test=1)
    identifiers = seed(runtime, 4)
    with runtime[2]() as db:
        running = AgentRun(analysis_id=identifiers[0], status="running")
        db.add(running)
        db.commit()
        run_id = running.id
    with runtime[2]() as db:
        def fail_commit(_session):
            raise RuntimeError("synthetic-batch-commit-failure")
        event.listen(db, "before_commit", fail_commit)
        try:
            with pytest.raises(RuntimeError, match="synthetic-batch-commit-failure"):
                claim_batch(db, "synthetic-failing-worker", 300, purpose="production")
        finally:
            event.remove(db, "before_commit", fail_commit)
            db.rollback()
    with runtime[2]() as db:
        for identifier in identifiers:
            row = db.get(Analysis, identifier)
            assert row.status == "pending" and row.attempt_count == 0 and row.lease_owner is None
        old = db.get(AgentRun, run_id)
        assert old.status == "running" and old.failure_id is None and old.completed_at is None
