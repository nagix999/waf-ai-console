"""Tiny real SQLite pools and synthetic guard state; no model/network calls."""
import asyncio
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine, event
from sqlalchemy.exc import OperationalError, TimeoutError as PoolTimeout
from sqlalchemy.orm import Session

from app.database import Base, build_engine, build_session_factory
from app.models import InternalEgressTarget, PromptPolicyVersion, TestRun as SavedTestRun, VLLMProfile, VLLMTestRun, utcnow
from app.services.agent_configuration import role_request_check
from app.services.analysis_retries import ExecutionSnapshot, RetryError, execution_request_check
from app.services.test_runs import named_test_request_check, selected_test_request_check
from app.services.vllm_profiles import TargetNotAllowedError, profile_fingerprint
from app.services.worker_db_checks import build_worker_check_engine, worker_check_engine, worker_db_check_scope


@pytest.fixture
def tiny_runtime(tmp_path):
    url = f"sqlite+pysqlite:///{tmp_path / 'synthetic-worker-checks.db'}"
    main = create_engine(url, pool_size=1, max_overflow=0, pool_timeout=.02,
                         connect_args={"check_same_thread": False})
    @event.listens_for(main, "connect")
    def sqlite_settings(connection, _record):
        connection.execute("PRAGMA journal_mode=WAL")
        connection.execute("PRAGMA foreign_keys=ON")
    Base.metadata.create_all(main)
    sessions = build_session_factory(main)
    with sessions() as db:
        target = InternalEgressTarget(ip_address="10.0.0.10", port=8000)
        primary = VLLMProfile(name="Synthetic primary", base_url="http://10.0.0.10:8000/v1",
                              model_name="synthetic-primary", status="verified")
        verifier = VLLMProfile(name="Synthetic verifier", base_url="http://10.0.0.10:8000/v1",
                               model_name="synthetic-verifier", status="verified")
        policy = PromptPolicyVersion(version_number=1, name="Synthetic policy", change_note="Synthetic only",
            policy_ciphertext="synthetic-encrypted-policy", encryption_key_version="test-v1",
            content_hash="a" * 64, created_by="synthetic-admin")
        db.add_all((target, primary, verifier, policy))
        db.flush()
        fingerprints = {profile.id: profile_fingerprint(profile) for profile in (primary, verifier)}
        probes = [VLLMTestRun(profile_id=profile.id, mode="full", status="passed",
                             profile_fingerprint=fingerprints[profile.id]) for profile in (primary, verifier)]
        db.add_all(probes)
        run = SavedTestRun(name="Synthetic saved test", idempotency_key="synthetic-worker-checks",
            request_hash="b" * 64, kind="direct", source_system="synthetic-checks", execution_mode="moduagent",
            profile_id=primary.id, profile_fingerprint=fingerprints[primary.id], profile_metadata={
                "verifier_profile": {"model_profile_id": verifier.id, "profile_fingerprint": fingerprints[verifier.id]}},
            prompt_snapshot_ciphertext="synthetic-encrypted-prompt", prompt_policy_version_id=policy.id,
            prompt_version="synthetic-fixed-rules", encryption_key_version="test-v1", created_by="synthetic-admin")
        db.add(run)
        db.commit()
        snapshot = ExecutionSnapshot(schema_version=2, execution_mode="moduagent", profile_id=primary.id,
            profile_fingerprint=fingerprints[primary.id], verifier_profile_id=verifier.id,
            verifier_profile_fingerprint=fingerprints[verifier.id], verifier_confidence_threshold=.75,
            instructions_hash="c" * 64, input_schema_version_id="synthetic-schema", source_system="synthetic-source",
            event_id="synthetic-event", event_fingerprint=None)
        identifiers = (target.id, run.id, probes[0].id)
    checks = build_worker_check_engine(main)
    writer = build_engine(url)
    try:
        assert checks is not None and checks is not main
        yield SimpleNamespace(main=main, checks=checks, writer=writer, sessions=sessions,
            primary=primary, verifier=verifier, snapshot=snapshot, target_id=identifiers[0],
            run_id=identifiers[1], probe_id=identifiers[2], fingerprints=fingerprints)
    finally:
        if checks is not None:
            checks.dispose()
        writer.dispose()
        main.dispose()


def guard(runtime, kind):
    # Construct outside the scope: routing must be chosen when invoked, not
    # captured by a callback before its worker thread enters the scoped route.
    if kind == "selected":
        return selected_test_request_check(runtime.main, runtime.primary.id, runtime.fingerprints[runtime.primary.id])
    if kind == "named":
        return named_test_request_check(runtime.main, runtime.run_id)
    if kind == "role":
        return role_request_check(runtime.main, runtime.primary)
    return execution_request_check(runtime.main, runtime.snapshot)


@contextmanager
def held_snapshot(runtime):
    with runtime.sessions() as outer:
        outer.connection().exec_driver_sql("BEGIN")
        profile = outer.get(VLLMProfile, runtime.primary.id)
        assert runtime.main.pool.checkedout() == 1
        yield outer, profile


@pytest.mark.parametrize("kind", ("selected", "named", "role", "execution"))
def test_fresh_guard_uses_separate_pool_when_outer_transaction_holds_only_connection(tiny_runtime, kind):
    runtime = tiny_runtime
    check = guard(runtime, kind)
    with held_snapshot(runtime):
        # This is the original pool starvation, not a fake connect failure.
        with pytest.raises(PoolTimeout, match="QueuePool limit"):
            check()
        with worker_db_check_scope(runtime.main, runtime.checks):
            check()
            assert worker_check_engine(runtime.main) is runtime.checks
        assert runtime.main.pool.checkedout() == 1
        assert runtime.checks.pool.checkedout() == 0
    check()  # Existing helpers still work without worker routing when free.
    assert worker_check_engine(runtime.main) is runtime.main


@pytest.mark.parametrize("kind", ("selected", "named", "role", "execution"))
@pytest.mark.parametrize("change", ("disabled", "reconfigured", "egress_revoked", "verification_revoked"))
def test_every_guard_reads_committed_revocation_not_outer_snapshot(tiny_runtime, kind, change):
    runtime = tiny_runtime
    check = guard(runtime, kind)
    with held_snapshot(runtime) as (outer, cached):
        with worker_db_check_scope(runtime.main, runtime.checks):
            check()
            with Session(runtime.writer) as changed:
                if change == "egress_revoked":
                    changed.delete(changed.get(InternalEgressTarget, runtime.target_id))
                elif change == "verification_revoked":
                    changed.get(VLLMTestRun, runtime.probe_id).status = "failed"
                elif change == "disabled":
                    changed.get(VLLMProfile, runtime.primary.id).status = "disabled"
                else:
                    changed.get(VLLMProfile, runtime.primary.id).max_output_tokens += 1
                changed.commit()
            # Force a SQL refresh to prove that the held transaction still
            # sees the original WAL snapshot while the independent check does not.
            outer.refresh(cached)
            assert cached.status == "verified"
            assert profile_fingerprint(cached) == runtime.fingerprints[runtime.primary.id]
            expected_type = RetryError if kind == "execution" else TargetNotAllowedError
            with pytest.raises(expected_type):
                check()
            assert runtime.main.pool.checkedout() == 1
            assert runtime.checks.pool.checkedout() == 0


@pytest.mark.parametrize("kind", ("named", "execution"))
def test_second_role_revocation_is_still_checked(tiny_runtime, kind):
    runtime = tiny_runtime
    check = guard(runtime, kind)
    with held_snapshot(runtime), worker_db_check_scope(runtime.main, runtime.checks):
        check()
        with Session(runtime.writer) as changed:
            changed.get(VLLMProfile, runtime.verifier.id).status = "disabled"
            changed.commit()
        with pytest.raises(RetryError if kind == "execution" else TargetNotAllowedError):
            check()


def test_named_test_stop_remains_visible_inside_guard_scope(tiny_runtime):
    runtime = tiny_runtime
    check = guard(runtime, "named")
    with held_snapshot(runtime), worker_db_check_scope(runtime.main, runtime.checks):
        check()
        with Session(runtime.writer) as changed:
            changed.get(SavedTestRun, runtime.run_id).stopped_at = utcnow()
            changed.commit()
        with pytest.raises(TargetNotAllowedError, match="test_run_stopped"):
            check()


def test_role_prior_check_order_and_internal_only_rules_are_preserved(tiny_runtime):
    runtime = tiny_runtime
    called = []
    def reject_before_read():
        called.append(True)
        raise RuntimeError("synthetic-prior-stop")
    check = role_request_check(runtime.main, runtime.primary, reject_before_read)
    with held_snapshot(runtime), worker_db_check_scope(runtime.main, runtime.checks):
        with pytest.raises(RuntimeError, match="synthetic-prior-stop"):
            check()
        assert called == [True] and runtime.checks.pool.checkedout() == 0
        with Session(runtime.writer) as changed:
            changed.get(VLLMProfile, runtime.primary.id).provider = "openai"
            changed.commit()
        internal = role_request_check(runtime.main, runtime.primary, internal_only=True)
        with pytest.raises(TargetNotAllowedError, match="dataset_internal_models_required"):
            internal()


def test_scope_resets_on_normal_exception_and_nested_exit(tiny_runtime):
    runtime = tiny_runtime
    second = build_worker_check_engine(runtime.main)
    try:
        assert worker_check_engine(runtime.main) is runtime.main
        with worker_db_check_scope(runtime.main, runtime.checks):
            assert worker_check_engine(runtime.main) is runtime.checks
            # Same URL is insufficient: only the exact main Engine is routed.
            assert worker_check_engine(runtime.writer) is runtime.writer
            with worker_db_check_scope(runtime.main, second):
                assert worker_check_engine(runtime.main) is second
            assert worker_check_engine(runtime.main) is runtime.checks
            with worker_db_check_scope(runtime.main, None):
                assert worker_check_engine(runtime.main) is runtime.main
            assert worker_check_engine(runtime.main) is runtime.checks
            with pytest.raises(RuntimeError, match="synthetic-scope-error"):
                with worker_db_check_scope(runtime.main, second):
                    raise RuntimeError("synthetic-scope-error")
            assert worker_check_engine(runtime.main) is runtime.checks
        assert worker_check_engine(runtime.main) is runtime.main
    finally:
        second.dispose()


def test_scope_propagates_to_async_tasks_but_does_not_leak_between_worker_threads(tiny_runtime):
    runtime = tiny_runtime
    async def inspect_async():
        await asyncio.sleep(0)
        return worker_check_engine(runtime.main)
    def scoped_job():
        with worker_db_check_scope(runtime.main, runtime.checks):
            return worker_check_engine(runtime.main)
    with worker_db_check_scope(runtime.main, runtime.checks):
        assert asyncio.run(inspect_async()) is runtime.checks
        with ThreadPoolExecutor(max_workers=1) as pool:
            assert pool.submit(worker_check_engine, runtime.main).result(timeout=2) is runtime.main
            assert pool.submit(scoped_job).result(timeout=2) is runtime.checks
            assert pool.submit(worker_check_engine, runtime.main).result(timeout=2) is runtime.main
    assert worker_check_engine(runtime.main) is runtime.main


def test_builder_creates_query_only_connections_without_disabling_main_writes(tiny_runtime):
    runtime = tiny_runtime
    assert runtime.checks.pool is not runtime.main.pool
    with runtime.checks.connect() as connection:
        assert connection.exec_driver_sql("PRAGMA query_only").scalar() == 1
        with pytest.raises(OperationalError, match="readonly"):
            connection.exec_driver_sql("UPDATE vllm_profiles SET model_name='synthetic-forbidden-write'")
        connection.rollback()
    with Session(runtime.main) as db:
        assert db.get(VLLMProfile, runtime.primary.id).model_name == "synthetic-primary"
        db.get(VLLMProfile, runtime.primary.id).name = "Synthetic writable main"
        db.commit()


@pytest.mark.parametrize("url", ("sqlite+pysqlite://", "sqlite+pysqlite:///:memory:",
    "sqlite+pysqlite:///file::memory:?cache=shared&uri=true",
    "sqlite+pysqlite:///file:synthetic?mode=memory&cache=shared&uri=true"))
def test_in_memory_engines_are_never_silently_replaced(url):
    engine = create_engine(url)
    try:
        assert build_worker_check_engine(engine) is None
        with worker_db_check_scope(engine, None):
            assert worker_check_engine(engine) is engine
    finally:
        engine.dispose()


def test_scope_rejects_same_pool_different_database_and_unsupported_main(tiny_runtime, tmp_path):
    runtime = tiny_runtime
    wrong = build_engine(f"sqlite+pysqlite:///{tmp_path / 'synthetic-different.db'}")
    memory = create_engine("sqlite+pysqlite:///:memory:")
    try:
        for base, checked in ((runtime.main, runtime.main), (runtime.main, runtime.main.execution_options()),
                              (runtime.main, wrong), (memory, runtime.checks)):
            with pytest.raises(ValueError, match="worker_check_engine_mismatch"):
                with worker_db_check_scope(base, checked):
                    pytest.fail("invalid check route must not be installed")
            assert worker_check_engine(runtime.main) is runtime.main
        # A failed nested admission must leave the outer valid route untouched.
        with worker_db_check_scope(runtime.main, runtime.checks):
            with pytest.raises(ValueError, match="worker_check_engine_mismatch"):
                with worker_db_check_scope(runtime.main, wrong):
                    pytest.fail("different database must remain rejected")
            assert worker_check_engine(runtime.main) is runtime.checks
    finally:
        wrong.dispose()
        memory.dispose()
