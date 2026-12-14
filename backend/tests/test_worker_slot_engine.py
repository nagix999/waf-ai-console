"""Dedicated SQLite slot writers under synthetic pool/lock contention only."""
import asyncio
import math
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import timedelta
from threading import Barrier, Event
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine, event, select
from sqlalchemy.exc import TimeoutError as PoolTimeout
from sqlalchemy.orm import Session

from app.database import Base, build_engine, build_session_factory
from app.models import ConcurrencyConfiguration, LLMCallSlot, utcnow
from app.services.concurrency import (
    call_slot, model_call_purpose, release, retry_deferred_slot_releases, try_reserve,
)
from app.services.worker_db_checks import (
    build_worker_check_engine, build_worker_slot_engine, worker_db_check_scope,
    worker_slot_engine,
)


SERVER = "10.0.0.10:8000"
OTHER = "10.0.0.20:8000"
PROFILE = SimpleNamespace(base_url="http://" + SERVER + "/v1")
TIMINGS = {"authorization", "capacity_read", "writer_connection", "write_lock", "reserve",
           "retry_wait", "model_execution", "release"}


@pytest.fixture
def runtime(tmp_path):
    path = tmp_path / "synthetic-worker-slots.db"
    url = f"sqlite+pysqlite:///{path}"
    main = create_engine(url, pool_size=1, max_overflow=0, pool_timeout=.02,
                         connect_args={"check_same_thread": False})
    @event.listens_for(main, "connect")
    def configure(connection, _record):
        connection.execute("PRAGMA journal_mode=WAL")
        connection.execute("PRAGMA foreign_keys=ON")
    Base.metadata.create_all(main)
    sessions = build_session_factory(main)
    with sessions() as db:
        db.add(ConcurrencyConfiguration(id=1, revision=7, production=3, test=2,
            server_limits={SERVER: 3, OTHER: 2}, production_reservations={SERVER: 1}))
        db.commit()
    checks = build_worker_check_engine(main)
    slots = build_worker_slot_engine(main)
    outside = build_engine(url)
    try:
        assert checks is not None and slots is not None
        # Prewarm only the dedicated pool before intentional external locks.
        with slots.connect() as connection:
            connection.exec_driver_sql("SELECT 1")
        yield SimpleNamespace(main=main, checks=checks, slots=slots, outside=outside,
                              sessions=sessions, path=path)
    finally:
        for engine in (outside, slots, checks, main):
            if engine is not None:
                engine.dispose()


@contextmanager
def scoped(runtime):
    with worker_db_check_scope(runtime.main, runtime.checks, slot_engine=runtime.slots):
        yield


@contextmanager
def occupied_main(runtime):
    with runtime.sessions() as db:
        db.connection().exec_driver_sql("BEGIN")
        db.get(ConcurrencyConfiguration, 1)
        assert runtime.main.pool.checkedout() == 1
        yield


def saved_slots(runtime):
    with Session(runtime.checks) as db:
        return {row.id: (row.server_key, row.is_production) for row in db.scalars(select(LLMCallSlot))}


def test_dedicated_writer_avoids_occupied_main_pool_for_reserve_and_release(runtime):
    with occupied_main(runtime), worker_db_check_scope(runtime.main, runtime.checks):
        # A separate guard reader alone cannot solve slot writer starvation.
        with pytest.raises(PoolTimeout, match="QueuePool limit"):
            try_reserve(runtime.main, SERVER, 60)
        with scoped(runtime):
            token = try_reserve(runtime.main, SERVER, 60)
            assert token and saved_slots(runtime) == {token: (SERVER, False)}
            release(runtime.main, token)
            assert saved_slots(runtime) == {}
            assert runtime.main.pool.checkedout() == 1
    assert runtime.main.pool.checkedout() == runtime.slots.pool.checkedout() == 0


def test_full_read_precheck_does_not_checkout_writer_or_change_configuration(runtime):
    with Session(runtime.outside) as db:
        db.add_all(LLMCallSlot(id=f"synthetic-full-{index}", server_key=SERVER,
            expires_at=utcnow() + timedelta(minutes=5), is_production=False) for index in range(2))
        db.commit()
    checkouts = []
    def observe_checkout(*_args):
        checkouts.append(True)
    event.listen(runtime.slots, "checkout", observe_checkout)
    try:
        with occupied_main(runtime), scoped(runtime):
            assert try_reserve(runtime.main, SERVER, 60) is None
    finally:
        event.remove(runtime.slots, "checkout", observe_checkout)
    assert checkouts == []
    with Session(runtime.checks) as db:
        config = db.get(ConcurrencyConfiguration, 1)
        assert config.revision == 7 and config.production_reservations == {SERVER: 1}


@pytest.mark.parametrize("change", ("slot_taken", "limit_lowered", "reservation_raised"))
def test_writer_rechecks_capacity_after_advisory_read_race(runtime, change):
    with Session(runtime.outside) as db:
        config = db.get(ConcurrencyConfiguration, 1)
        config.server_limits = {SERVER: 2, OTHER: 2}
        config.production_reservations = {}
        db.add(LLMCallSlot(id="synthetic-existing", server_key=SERVER,
                          expires_at=utcnow() + timedelta(minutes=5), is_production=False))
        db.commit()
    changed = []
    def change_before_writer_transaction(*_args):
        if changed:
            return
        changed.append(True)
        with Session(runtime.outside) as db:
            config = db.get(ConcurrencyConfiguration, 1)
            if change == "slot_taken":
                db.add(LLMCallSlot(id="synthetic-race-winner", server_key=SERVER,
                                  expires_at=utcnow() + timedelta(minutes=5), is_production=False))
            elif change == "limit_lowered":
                config.server_limits = {SERVER: 1, OTHER: 2}
            else:
                config.production_reservations = {SERVER: 1}
            db.commit()
    event.listen(runtime.slots, "checkout", change_before_writer_transaction)
    try:
        with occupied_main(runtime), scoped(runtime):
            assert try_reserve(runtime.main, SERVER, 60) is None
    finally:
        event.remove(runtime.slots, "checkout", change_before_writer_transaction)
    assert changed == [True]
    assert set(saved_slots(runtime)) == ({"synthetic-existing", "synthetic-race-winner"}
                                        if change == "slot_taken" else {"synthetic-existing"})


def test_mixed_thread_race_keeps_shared_cap_reserved_capacity_and_server_isolation(runtime):
    # Three total slots: two shared and one protected from Test calls.
    barrier = Barrier(9)
    def attempt(index):
        purpose = "production" if index >= 6 else "test"
        with scoped(runtime), model_call_purpose(purpose):
            barrier.wait(timeout=5)
            return purpose, try_reserve(runtime.main, SERVER, 60)
    with occupied_main(runtime), ThreadPoolExecutor(max_workers=8) as pool:
        futures = [pool.submit(attempt, index) for index in range(8)]
        barrier.wait(timeout=5)
        results = [future.result(timeout=10) for future in futures]
        with scoped(runtime):
            other = try_reserve(runtime.main, OTHER, 60)
            assert other is not None
    winners = [(purpose, token) for purpose, token in results if token]
    # Either Production may use an idle shared slot or Test fills it first.
    assert len(winners) == 3
    assert sum(purpose == "test" for purpose, _token in winners) <= 2
    assert sum(purpose == "production" for purpose, _token in winners) >= 1
    saved = saved_slots(runtime)
    assert len(saved) == 4 and saved[other] == (OTHER, False)
    for purpose, token in winners:
        assert saved[token] == (SERVER, purpose == "production")
    with scoped(runtime):
        for token in [other, *(token for _purpose, token in winners)]:
            release(runtime.main, token)
    assert saved_slots(runtime) == {}


def test_slot_transaction_does_not_write_configuration_or_rewrite_live_other_calls(runtime):
    with Session(runtime.outside) as db:
        db.add_all((LLMCallSlot(id="synthetic-other-live", server_key=OTHER,
            expires_at=utcnow() + timedelta(minutes=5), is_production=True),
            LLMCallSlot(id="synthetic-expired", server_key=SERVER,
            expires_at=utcnow() - timedelta(minutes=1), is_production=False)))
        db.commit()
    statements = []
    def observe(_connection, _cursor, statement, *_args):
        statements.append(statement.lower())
    event.listen(runtime.slots, "before_cursor_execute", observe)
    try:
        with occupied_main(runtime), scoped(runtime):
            token = try_reserve(runtime.main, SERVER, 60)
            assert token
            release(runtime.main, token)
    finally:
        event.remove(runtime.slots, "before_cursor_execute", observe)
    assert any("begin immediate" in statement for statement in statements)
    assert not any("concurrency_configuration" in statement
                   and statement.lstrip().split()[0] in {"update", "insert", "delete", "replace"}
                   for statement in statements)
    assert saved_slots(runtime)["synthetic-other-live"] == (OTHER, True)


@pytest.mark.parametrize("failure", ("normal", "model_error", "canceled"))
def test_call_slot_keeps_telemetry_and_releases_via_writer_on_every_exit(runtime, failure):
    info = None
    async def invoke():
        nonlocal info
        async with call_slot(runtime.main, PROFILE, timeout_seconds=2, wait_timeout_seconds=3) as observed:
            info = observed
            assert saved_slots(runtime)
            if failure == "model_error":
                raise RuntimeError("synthetic-model-error")
            if failure == "canceled":
                raise asyncio.CancelledError()
            await asyncio.sleep(0)
    with occupied_main(runtime), scoped(runtime):
        if failure == "normal":
            asyncio.run(invoke())
        else:
            with pytest.raises(RuntimeError if failure == "model_error" else asyncio.CancelledError):
                asyncio.run(invoke())
    assert info["limited"] is True and isinstance(info["wait_ms"], int) and info["wait_ms"] >= 0
    assert set(info["timings_ms"]) == TIMINGS
    assert all(type(value) in (int, float) and math.isfinite(value) and value >= 0
               for value in info["timings_ms"].values())
    assert type(info["slot_busy_retries"]) is int and info["slot_busy_retries"] >= 0
    assert info["slot_release_deferred"] is False
    assert saved_slots(runtime) == {}


@pytest.mark.parametrize("phase", ("admission", "release"))
def test_real_writer_lock_is_retried_then_recovers_after_rollback(runtime, phase):
    busy, entered, finish_body, continue_error = Event(), Event(), Event(), Event()
    errors = []
    def observe_error(context):
        original = context.original_exception
        code = getattr(original, "sqlite_errorcode", 0)
        if isinstance(original, sqlite3.OperationalError) and code & 0xFF in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED):
            errors.append(code)
            busy.set()
            assert continue_error.wait(5), "test did not release the intentional write lock"
    event.listen(runtime.slots, "handle_error", observe_error)
    locker = sqlite3.connect(runtime.path, timeout=0)
    def invoke():
        async def run():
            with scoped(runtime):
                async with call_slot(runtime.main, PROFILE, timeout_seconds=3, wait_timeout_seconds=4) as info:
                    entered.set()
                    assert finish_body.wait(5), "test did not release the fake model body"
                return info
        return asyncio.run(run())
    try:
        with occupied_main(runtime), ThreadPoolExecutor(max_workers=1) as pool:
            if phase == "admission":
                locker.execute("BEGIN IMMEDIATE")
                finish_body.set()
            future = pool.submit(invoke)
            if phase == "release":
                assert entered.wait(5), "slot admission did not complete"
                locker.execute("BEGIN IMMEDIATE")
                finish_body.set()
            try:
                assert busy.wait(5), "intentional SQLite lock was not observed"
                if phase == "admission":
                    assert not entered.is_set()
                locker.rollback()
                continue_error.set()
                info = future.result(timeout=8)
            finally:
                locker.rollback()
                continue_error.set()
                finish_body.set()
            assert entered.is_set() and errors
            if phase == "admission":
                assert info["slot_busy_retries"] >= 1
            else:
                assert info["timings_ms"]["release"] > 0
            assert info["slot_release_deferred"] is False
        assert saved_slots(runtime) == {}
    finally:
        locker.rollback()
        locker.close()
        event.remove(runtime.slots, "handle_error", observe_error)


@pytest.mark.parametrize("retry_while_busy", (False, True), ids=("retry-after-unlock", "retry-stays-scheduled-while-busy"))
def test_persistent_release_lock_defers_only_slot_cleanup_without_losing_completed_body(runtime, retry_while_busy):
    locker = sqlite3.connect(runtime.path, timeout=0)
    completed = []
    async def invoke():
        async with call_slot(runtime.main, PROFILE, timeout_seconds=2, wait_timeout_seconds=3) as info:
            completed.append("synthetic-model-completed")
            # Keep this intentional lock through the bounded release attempts.
            locker.execute("BEGIN IMMEDIATE")
        return info
    try:
        with occupied_main(runtime), scoped(runtime):
            info = asyncio.run(invoke())
            if retry_while_busy:
                # Another recovery pass while the same external lock is held
                # must neither raise nor forget the deferred token.
                retry_deferred_slot_releases(runtime.slots)
                assert len(saved_slots(runtime)) == 1
    finally:
        locker.rollback()
        locker.close()
    assert completed == ["synthetic-model-completed"]
    assert info["slot_release_deferred"] is True
    assert info["timings_ms"]["release"] > 0
    with Session(runtime.checks) as db:
        remaining = list(db.scalars(select(LLMCallSlot)))
        assert len(remaining) == 1
        # Deferred cleanup keeps the original finite expiry, not a leaked
        # permanent slot or a falsely completed remote cancellation.
        assert remaining[0].expires_at > utcnow().replace(tzinfo=None)
        token = remaining[0].id
    with Session(runtime.outside) as db:
        db.add_all((LLMCallSlot(id="synthetic-unrelated-live", server_key=SERVER, is_production=False,
            expires_at=utcnow() + timedelta(minutes=5)),
            LLMCallSlot(id="synthetic-unrelated-expired", server_key=OTHER, is_production=True,
            expires_at=utcnow() - timedelta(seconds=1))))
        db.commit()
    expected = {"synthetic-unrelated-live": (SERVER, False), "synthetic-unrelated-expired": (OTHER, True)}
    assert token in saved_slots(runtime)
    retry_deferred_slot_releases(runtime.slots)
    assert saved_slots(runtime) == expected
    retry_deferred_slot_releases(runtime.slots)
    assert saved_slots(runtime) == expected


def test_busy_release_keeps_model_failure_and_leaves_expiring_slot(runtime):
    locker = sqlite3.connect(runtime.path, timeout=0)
    observed = None

    async def invoke():
        nonlocal observed
        async with call_slot(runtime.main, PROFILE, timeout_seconds=3) as admission:
            observed = admission
            locker.execute("BEGIN IMMEDIATE")
            raise ValueError("synthetic-model-failure")

    try:
        with runtime.slots.connect() as connection:
            connection.exec_driver_sql("PRAGMA busy_timeout=1")
        with scoped(runtime), pytest.raises(ValueError, match="synthetic-model-failure"):
            asyncio.run(invoke())
        assert observed["slot_release_deferred"] is True
        locker.rollback()
        with Session(runtime.checks) as db:
            slot = db.scalars(select(LLMCallSlot)).one()
            identifier = slot.id
            assert slot.expires_at.replace(tzinfo=None) > utcnow().replace(tzinfo=None)
        with scoped(runtime):
            release(runtime.main, identifier)
        assert saved_slots(runtime) == {}
    finally:
        locker.rollback()
        locker.close()


def test_writer_factory_and_scope_are_bounded_same_file_and_not_read_only(runtime, tmp_path):
    assert worker_slot_engine(runtime.main) is runtime.main
    assert runtime.slots.url == runtime.main.url
    assert runtime.slots.pool is not runtime.main.pool and runtime.slots.pool is not runtime.checks.pool
    assert runtime.slots.pool.size() == 4 and runtime.slots.pool._max_overflow == 0
    with runtime.slots.connect() as connection:
        assert connection.exec_driver_sql("PRAGMA query_only").scalar() == 0
        assert connection.exec_driver_sql("PRAGMA busy_timeout").scalar() == 500
    wrong = build_engine(f"sqlite+pysqlite:///{tmp_path / 'synthetic-other-database.db'}")
    try:
        with scoped(runtime):
            assert worker_slot_engine(runtime.main) is runtime.slots
            assert worker_slot_engine(runtime.outside) is runtime.outside
            for invalid in (runtime.main, runtime.main.execution_options(), runtime.checks, wrong):
                with pytest.raises(ValueError, match="worker_slot_engine_mismatch"):
                    with worker_db_check_scope(runtime.main, runtime.checks, slot_engine=invalid):
                        pytest.fail("invalid slot writer must not be installed")
                assert worker_slot_engine(runtime.main) is runtime.slots
        assert worker_slot_engine(runtime.main) is runtime.main
    finally:
        wrong.dispose()


@pytest.mark.parametrize("url", ("sqlite+pysqlite://", "sqlite+pysqlite:///:memory:",
    "sqlite+pysqlite:///file:synthetic-slots?mode=memory&cache=shared&uri=true"))
def test_writer_factory_does_not_create_an_unrelated_memory_database(url):
    main = create_engine(url)
    try:
        assert build_worker_slot_engine(main) is None
        assert worker_slot_engine(main) is main
    finally:
        main.dispose()
