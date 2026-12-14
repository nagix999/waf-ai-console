"""Real file-backed SQLite contention, synthetic records, and no model I/O."""

import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from queue import Queue
from threading import Event, Lock, Thread
from types import SimpleNamespace

import pytest
from sqlalchemy import event, update
from sqlalchemy.exc import OperationalError

from app import worker
from app.database import Base, build_engine, build_session_factory
from app.models import AgentRun, Analysis, ConcurrencyConfiguration, LLMCallSlot, utcnow
from app.services import worker_coordinator_stable as coordinator
from app.services import worker_concurrency, worker_stability
from app.services.crypto import CryptoService
from app.services.worker_concurrency import AnalysisHeartbeat


class RetryGate(Event):
    """Synchronize on the retry wait instead of racing against wall-clock sleeps."""

    def __init__(self):
        super().__init__()
        self.busy_observed = Event()
        self.retry_waiting = Event()
        self.resume = Event()
        self.retry_delays = []

    def wait(self, timeout=None):
        if self.busy_observed.is_set() and not self.resume.is_set():
            self.retry_delays.append(timeout)
            self.retry_waiting.set()
            assert self.resume.wait(10), "test did not release the coordinated retry"
            return self.is_set()
        return super().wait(timeout)

    def set(self):
        super().set()
        self.resume.set()


@pytest.fixture
def sqlite_runtime(tmp_path, monkeypatch):
    path = tmp_path / "worker-stability.sqlite"
    engine = build_engine(f"sqlite+pysqlite:///{path}")

    @event.listens_for(engine, "connect")
    def fail_immediately_on_lock(connection, _record):
        # Only this test engine changes the normal 30-second busy timeout.
        connection.execute("PRAGMA busy_timeout=0")

    Base.metadata.create_all(engine)
    sessions = build_session_factory(engine)
    with sessions() as db:
        db.add(ConcurrencyConfiguration(id=1, revision=0, production=2, test=2,
                                        server_limits={}))
        db.commit()
    settings = SimpleNamespace(worker_role="analysis", worker_poll_seconds=.1,
                               job_lease_seconds=300, vllm_test_lease_seconds=300)
    crypto = CryptoService("AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA=", "synthetic-v1")
    # Isolate the claim transaction: these independent periodic writers have
    # their own tests and must not consume the intentional SQLite lock first.
    monkeypatch.setattr("app.services.runtime_status.heartbeat", lambda *_args: None)
    monkeypatch.setattr("app.services.official_evaluations.recover_pending_evaluations",
                        lambda *_args, **_kwargs: None)
    yield SimpleNamespace(path=path, engine=engine, sessions=sessions,
                          settings=settings, crypto=crypto)
    engine.dispose()


def seed(runtime, *, purpose="production", event_id="synthetic-event", **values):
    with runtime.sessions() as db:
        item = Analysis(
            source_system="synthetic-stability", event_id=event_id,
            analysis_purpose=purpose, company_name="Synthetic", src_ip="192.0.2.1",
            dest_ip="198.51.100.1", waf_vendor="generic", waf_action="D",
            payload_ciphertext=runtime.crypto.encrypt_text(
                "GET /synthetic HTTP/1.1\r\nHost: example.test\r\n\r\n"),
            encryption_key_version=runtime.crypto.key_version, **values)
        db.add(item)
        db.commit()
        return item.id


@contextmanager
def writer_lock(runtime):
    connection = sqlite3.connect(runtime.path, timeout=0)
    try:
        assert connection.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
        connection.execute("BEGIN IMMEDIATE")
        yield connection
    finally:
        connection.rollback()
        connection.close()


def observe_busy_claim(monkeypatch, stop):
    original = coordinator.claim_batch
    failures = []

    def claim(*args, **kwargs):
        try:
            return original(*args, **kwargs)
        except OperationalError as exc:
            failures.append(exc.orig.sqlite_errorcode)
            stop.busy_observed.set()
            raise

    monkeypatch.setattr(coordinator, "claim_batch", claim)
    return failures


def start_worker(runtime, stop):
    errors = []

    def run():
        try:
            coordinator.serve(runtime.sessions, runtime.crypto, runtime.settings,
                              "synthetic-worker", stop=stop, install_signals=False)
        except BaseException as exc:
            errors.append(exc)

    thread = Thread(target=run, name="synthetic-stability-worker", daemon=True)
    thread.start()
    return thread, errors


def finish_without_model(runtime, identifier, owner, attempt):
    with runtime.sessions() as db:
        db.info["analysis_claim"] = (identifier, owner, attempt)
        worker._ensure_benchmark_owner(db)
        item = db.get(Analysis, identifier)
        item.status = "completed"
        item.completed_at = utcnow()
        item.lease_owner = item.lease_expires_at = None
        db.commit()


@pytest.mark.parametrize("purpose", ["production", "test"])
def test_writer_lock_release_resumes_claim_once_without_changing_pins(
    sqlite_runtime, monkeypatch, purpose,
):
    runtime, stop = sqlite_runtime, RetryGate()
    prompt_pin = runtime.crypto.encrypt_text("synthetic saved instructions")
    execution_pin = runtime.crypto.encrypt_text("synthetic model snapshot")
    active_id = seed(runtime, purpose=purpose, event_id="synthetic-active-event",
                     status="processing", lease_owner="synthetic-existing-owner", attempt_count=2,
                     lease_expires_at=utcnow() + timedelta(minutes=5))
    identifier = seed(runtime, purpose=purpose, prompt_version="synthetic-fixed-version",
                      prompt_snapshot_ciphertext=prompt_pin,
                      execution_snapshot_ciphertext=execution_pin)
    failures = observe_busy_claim(monkeypatch, stop)
    calls, task_errors = [], []

    def execute(_sessions, _crypto, _settings, analysis_id, owner, attempt):
        try:
            calls.append((analysis_id, owner, attempt))
            finish_without_model(runtime, analysis_id, owner, attempt)
        except BaseException as exc:
            task_errors.append(exc)
            raise
        finally:
            stop.set()

    monkeypatch.setattr(coordinator, "run_analysis", execute)
    with writer_lock(runtime) as writer:
        thread, errors = start_worker(runtime, stop)
        try:
            assert stop.retry_waiting.wait(5), "claim failure did not enter retry wait"
            assert failures and all(code & 0xFF == sqlite3.SQLITE_BUSY for code in failures)
            assert not calls
            with runtime.sessions() as db:
                pending = db.get(Analysis, identifier)
                assert pending.status == "pending" and pending.attempt_count == 0
                assert pending.lease_owner is None
            writer.rollback()
            stop.resume.set()
            thread.join(10)
        finally:
            stop.set()
            thread.join(5)
    assert not thread.is_alive() and not errors and not task_errors
    assert len(calls) == 1 and calls[0][0] == identifier and calls[0][2] == 1
    assert stop.retry_delays and all(delay is not None and delay > 0 for delay in stop.retry_delays)
    with runtime.sessions() as db:
        result = db.get(Analysis, identifier)
        assert result.status == "completed" and result.attempt_count == 1
        assert result.prompt_version == "synthetic-fixed-version"
        assert result.prompt_snapshot_ciphertext == prompt_pin
        assert result.execution_snapshot_ciphertext == execution_pin
        existing = db.get(Analysis, active_id)
        assert (existing.status, existing.lease_owner, existing.attempt_count) == (
            "processing", "synthetic-existing-owner", 2)
        assert existing.error_code is None


def test_stop_during_busy_backoff_exits_without_admission(sqlite_runtime, monkeypatch):
    runtime, stop = sqlite_runtime, RetryGate()
    identifier = seed(runtime)
    failures = observe_busy_claim(monkeypatch, stop)
    calls = []
    monkeypatch.setattr(coordinator, "run_analysis", lambda *args: calls.append(args))
    with writer_lock(runtime):
        thread, errors = start_worker(runtime, stop)
        try:
            assert stop.retry_waiting.wait(5), "busy retry was not reached"
            stop.set()
            # The writer remains locked. Exit must come from stop, not recovery.
            thread.join(5)
            assert not thread.is_alive() and not errors
        finally:
            stop.set()
            thread.join(5)
    assert failures and not calls
    with runtime.sessions() as db:
        item = db.get(Analysis, identifier)
        assert item.status == "pending" and item.attempt_count == 0
        assert item.lease_owner is None and item.error_code is None


def test_production_and_test_reach_their_separate_limits_under_mixed_load(sqlite_runtime, monkeypatch):
    runtime, stop = sqlite_runtime, Event()
    purposes = {seed(runtime, purpose=purpose, event_id=f"{purpose}-{index}"): purpose
                for purpose in ("production", "test") for index in range(3)}
    started, guard, ready, release = [], Lock(), Event(), Event()

    def execute(_sessions, _crypto, _settings, identifier, _owner, _attempt):
        with guard:
            started.append(purposes[identifier])
            if len(started) == 4:
                ready.set()
        assert release.wait(10)

    monkeypatch.setattr(coordinator, "run_analysis", execute)
    thread, errors = start_worker(runtime, stop)
    try:
        assert ready.wait(10)
        with runtime.sessions() as db:
            status = [db.get(Analysis, identifier).status for identifier in purposes]
        assert status.count("processing") == 4 and status.count("pending") == 2
    finally:
        stop.set()
        release.set()
        thread.join(10)
    assert not thread.is_alive() and not errors
    assert sorted(started) == ["production", "production", "test", "test"]


def test_expired_claim_recovers_after_busy_and_rejects_old_owner_writes(
    sqlite_runtime, monkeypatch,
):
    runtime, stop = sqlite_runtime, RetryGate()
    old_owner, old_attempt = "synthetic-old-owner", 3
    identifier = seed(runtime, status="processing", lease_owner=old_owner,
                      attempt_count=old_attempt,
                      lease_expires_at=utcnow() - timedelta(seconds=1))
    with runtime.sessions() as db:
        old_run = AgentRun(analysis_id=identifier, status="running")
        db.add(old_run)
        db.commit()
        old_run_id = old_run.id
    failures = observe_busy_claim(monkeypatch, stop)
    calls, task_errors = [], []

    def execute(_sessions, _crypto, _settings, analysis_id, owner, attempt):
        try:
            calls.append((analysis_id, owner, attempt))
            assert owner != old_owner and attempt == old_attempt + 1
            old_monitor = AnalysisHeartbeat(runtime.engine, identifier, old_owner, old_attempt, 300)
            old_monitor.renew()
            with pytest.raises(worker.WorkerExecutionError, match="analysis_lease_lost"):
                old_monitor.check()
            with runtime.sessions() as db:
                db.info["analysis_claim"] = (identifier, old_owner, old_attempt)
                worker.mark_failed(db, db.get(Analysis, identifier), RuntimeError("synthetic stale result"))
            with runtime.sessions() as db:
                current = db.get(Analysis, identifier)
                assert (current.status, current.lease_owner, current.attempt_count) == (
                    "processing", owner, old_attempt + 1)
                assert current.error_code is None
            finish_without_model(runtime, analysis_id, owner, attempt)
        except BaseException as exc:
            task_errors.append(exc)
            raise
        finally:
            stop.set()

    monkeypatch.setattr(coordinator, "run_analysis", execute)
    with writer_lock(runtime) as writer:
        thread, errors = start_worker(runtime, stop)
        try:
            assert stop.retry_waiting.wait(5)
            writer.rollback()
            stop.resume.set()
            thread.join(10)
        finally:
            stop.set()
            thread.join(5)
    assert not thread.is_alive() and not errors and not task_errors
    assert failures and len(calls) == 1
    with runtime.sessions() as db:
        current = db.get(Analysis, identifier)
        assert current.status == "completed" and current.attempt_count == old_attempt + 1
        previous = db.get(AgentRun, old_run_id)
        assert previous.status == "failed" and previous.failure_id == worker.LEASE_EXPIRED_FAILURE


@pytest.mark.parametrize("code", [sqlite3.SQLITE_IOERR, sqlite3.SQLITE_CORRUPT,
                                  sqlite3.SQLITE_FULL, None],
                         ids=["io-error", "corrupt", "disk-full", "message-only"])
def test_non_retryable_database_errors_propagate_without_resubmission(
    sqlite_runtime, monkeypatch, code,
):
    runtime = sqlite_runtime
    identifier = seed(runtime)
    # A message that mentions locking must not replace SQLite's actual code.
    underlying = sqlite3.OperationalError("synthetic database is locked")
    if code is not None:
        underlying.sqlite_errorcode = code
    failure = OperationalError("synthetic claim", {}, underlying)
    calls = []

    def fail_claim(*_args, **_kwargs):
        calls.append(True)
        raise failure

    class NoRetry(Event):
        def wait(self, timeout=None):
            pytest.fail("non-contention database error was retried")

    monkeypatch.setattr(coordinator, "claim_batch", fail_claim)
    with pytest.raises(OperationalError) as raised:
        coordinator.serve(runtime.sessions, runtime.crypto, runtime.settings,
                          "synthetic-worker", stop=NoRetry(), install_signals=False)
    assert raised.value is failure and len(calls) == 1
    with runtime.sessions() as db:
        item = db.get(Analysis, identifier)
        assert item.status == "pending" and item.attempt_count == 0


class PulseGate(Event):
    """Let the test advance each heartbeat wait without sleeping or patching SQL."""

    def __init__(self):
        super().__init__()
        self.waits = Queue()
        self.current = None

    def wait(self, timeout=None):
        if self.is_set():
            return True
        current = Event()
        self.current = current
        if self.is_set():
            return True
        self.waits.put((timeout, current))
        assert current.wait(10), "test did not advance the heartbeat wait"
        return self.is_set()

    def next_wait(self):
        return self.waits.get(timeout=5)

    def set(self):
        super().set()
        if self.current is not None:
            self.current.set()


@pytest.fixture
def lease_clock(monkeypatch):
    clock = SimpleNamespace(now=datetime(2030, 1, 2, 3, 4, 5, tzinfo=UTC))
    monkeypatch.setattr(worker_stability, "utcnow", lambda: clock.now)
    # The renewal's SQL ownership predicate imports its clock from this module.
    monkeypatch.setattr(worker_concurrency, "utcnow", lambda: clock.now)
    return clock


def start_lease_pulse(runtime, identifier, owner, attempt, expiry):
    monitor = worker_stability.AnalysisLease(runtime.engine, (identifier, owner, attempt), expiry, 300)
    gate = PulseGate()
    monitor.stop = gate
    errors = []

    def pulse():
        try:
            monitor.pulse()
        except BaseException as exc:
            errors.append(exc)

    thread = Thread(target=pulse, name="synthetic-lease-pulse", daemon=True)
    thread.start()
    return monitor, gate, thread, errors


def normalized_expiry(item):
    expiry = item.lease_expires_at
    return expiry if expiry.tzinfo else expiry.replace(tzinfo=UTC)


def test_lease_pulse_retries_real_busy_before_expiry_and_renews_after_release(
    sqlite_runtime, lease_clock,
):
    runtime, clock = sqlite_runtime, lease_clock
    owner, attempt = "synthetic-pulse-owner", 2
    expiry = clock.now + timedelta(seconds=20)
    identifier = seed(runtime, status="processing", lease_owner=owner, attempt_count=attempt,
                      lease_expires_at=expiry)
    with writer_lock(runtime) as writer:
        monitor, gate, thread, errors = start_lease_pulse(runtime, identifier, owner, attempt, expiry)
        try:
            delay, proceed = gate.next_wait()
            assert delay == 10
            proceed.set()
            retry_delay, retry = gate.next_wait()
            assert retry_delay == .5
            assert not monitor.lost.is_set() and monitor.expires_at == expiry
            monitor.check()  # A SQLite writer must not invalidate the read fence.
            with runtime.sessions() as db:
                assert normalized_expiry(db.get(Analysis, identifier)) == expiry
            writer.rollback()
            clock.now += timedelta(seconds=1)
            retry.set()
            next_delay, _next_pulse = gate.next_wait()
            assert next_delay == 10
            expected = clock.now + timedelta(seconds=300)
            assert not monitor.lost.is_set() and monitor.expires_at == expected
            with runtime.sessions() as db:
                current = db.get(Analysis, identifier)
                assert normalized_expiry(current) == expected
                assert (current.lease_owner, current.attempt_count) == (owner, attempt)
        finally:
            gate.set()
            thread.join(5)
    assert not thread.is_alive() and not errors


@pytest.mark.parametrize("release_before_retry", [False, True], ids=["still-locked", "lock-released"])
def test_lease_pulse_cannot_renew_at_known_expiry_after_busy(
    sqlite_runtime, lease_clock, release_before_retry,
):
    runtime, clock = sqlite_runtime, lease_clock
    owner, attempt = "synthetic-expiring-owner", 4
    expiry = clock.now + timedelta(seconds=2)
    identifier = seed(runtime, status="processing", lease_owner=owner, attempt_count=attempt,
                      lease_expires_at=expiry)
    with writer_lock(runtime) as writer:
        monitor, gate, thread, errors = start_lease_pulse(runtime, identifier, owner, attempt, expiry)
        try:
            _delay, proceed = gate.next_wait()
            proceed.set()
            retry_delay, retry = gate.next_wait()
            assert retry_delay == .5 and not monitor.lost.is_set()
            clock.now = expiry
            if release_before_retry:
                writer.rollback()
            retry.set()
            thread.join(5)
            assert not thread.is_alive() and not errors and monitor.lost.is_set()
            assert monitor.expires_at == expiry
        finally:
            gate.set()
            thread.join(5)
    with runtime.sessions() as db:
        current = db.get(Analysis, identifier)
        assert normalized_expiry(current) == expiry
        assert (current.status, current.lease_owner, current.attempt_count) == ("processing", owner, attempt)
    with pytest.raises(worker.WorkerExecutionError, match="analysis_lease_lost"):
        monitor.check()


@pytest.mark.parametrize("changed_fence", ["owner", "attempt"])
def test_lease_pulse_does_not_overwrite_reassigned_claim_after_busy(
    sqlite_runtime, lease_clock, changed_fence,
):
    runtime, clock = sqlite_runtime, lease_clock
    owner, attempt = "synthetic-previous-owner", 3
    expiry = clock.now + timedelta(seconds=20)
    identifier = seed(runtime, status="processing", lease_owner=owner, attempt_count=attempt,
                      lease_expires_at=expiry)
    replacement_owner = "synthetic-replacement-owner" if changed_fence == "owner" else owner
    replacement_attempt = attempt + 1 if changed_fence == "attempt" else attempt
    replacement_expiry = clock.now + timedelta(seconds=90)
    with writer_lock(runtime) as writer:
        monitor, gate, thread, errors = start_lease_pulse(runtime, identifier, owner, attempt, expiry)
        try:
            _delay, proceed = gate.next_wait()
            proceed.set()
            retry_delay, retry = gate.next_wait()
            assert retry_delay == .5 and not monitor.lost.is_set()
            writer.rollback()
            with runtime.engine.begin() as connection:
                connection.execute(update(Analysis).where(Analysis.id == identifier).values(
                    lease_owner=replacement_owner, attempt_count=replacement_attempt,
                    lease_expires_at=replacement_expiry))
            retry.set()
            thread.join(5)
            assert not thread.is_alive() and not errors and monitor.lost.is_set()
        finally:
            gate.set()
            thread.join(5)
    with runtime.sessions() as db:
        current = db.get(Analysis, identifier)
        assert (current.status, current.lease_owner, current.attempt_count) == (
            "processing", replacement_owner, replacement_attempt)
        assert normalized_expiry(current) == replacement_expiry
        assert current.error_code is None


@pytest.mark.parametrize("purpose", ["production", "test", "legacy_unknown"])
def test_ordinary_worker_uses_saved_purpose_for_real_slot_and_restores_thread_context(
    sqlite_runtime, monkeypatch, purpose,
):
    from app.services.concurrency import configured_server_limit, release, try_reserve

    runtime = sqlite_runtime
    key = "10.0.0.10:8000"
    profile = SimpleNamespace(base_url=f"http://{key}/v1")
    with runtime.sessions() as db:
        config = db.get(ConcurrencyConfiguration, 1)
        config.server_limits = {key: 2}
        config.production_reservations = {key: 1}
        db.commit()
    runtime.settings.agent_mode = "moduagent"
    runtime.settings.verifier_confidence_threshold = .75
    identifier = seed(runtime, purpose=purpose, status="processing", attempt_count=1,
                      lease_owner="synthetic-context-owner",
                      lease_expires_at=utcnow() + timedelta(seconds=300))
    observed = []

    def synthetic_process(db, _crypto, analysis, _targets, _threshold, *, request_check):
        request_check()
        limit = configured_server_limit(runtime.engine, profile)
        token = try_reserve(runtime.engine, key, 300)
        assert token is not None
        try:
            with runtime.sessions() as latest:
                slot = latest.get(LLMCallSlot, token)
                observed.append((analysis.analysis_purpose, limit, slot.is_production))
        finally:
            release(runtime.engine, token)
        worker._ensure_benchmark_owner(db)
        analysis.status = "completed"
        analysis.completed_at = utcnow()
        analysis.lease_owner = analysis.lease_expires_at = None
        db.commit()

    monkeypatch.setattr(worker_stability, "_analysis_processor", lambda *_args: synthetic_process)
    monkeypatch.setattr("app.services.official_evaluations.finalize_for_analysis", lambda *_args: None)
    with ThreadPoolExecutor(max_workers=1) as pool:
        pool.submit(worker_stability.run_analysis, runtime.sessions, runtime.crypto, runtime.settings,
                    identifier, "synthetic-context-owner", 1).result(timeout=10)
        # The same reused worker thread must not retain the previous job's purpose.
        default_limit = pool.submit(configured_server_limit, runtime.engine, profile).result(timeout=5)
    expected_production = purpose == "production"
    assert observed == [(purpose, 2 if expected_production else 1, expected_production)]
    assert default_limit == configured_server_limit(runtime.engine, profile) == 1
    with runtime.sessions() as db:
        assert db.get(Analysis, identifier).status == "completed"
