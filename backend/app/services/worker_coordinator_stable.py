"""Supervise queued work across transient SQLite write contention."""
import logging
import signal
import uuid
from concurrent.futures import ThreadPoolExecutor
from threading import Event
from time import monotonic

from sqlalchemy.exc import OperationalError

from .concurrency import MAX_ANALYSES_PER_PURPOSE, QUEUE_LIMIT_OBSERVATION, retry_deferred_slot_releases
from .parser_job_dispatch import pending_parser_job, run_parser_job
from .worker_concurrency_v245 import run_model_test
from .worker_db_checks import build_worker_check_engine, build_worker_slot_engine, worker_db_check_scope
from .worker_dispatch_metrics import DispatchMetrics
from .worker_queue_claims import CLAIM_BATCH_SIZE, claim_batch
from .worker_stability import is_sqlite_lock_error, run_analysis

logger = logging.getLogger("waf-worker")


def _claim_analyses(sessions, worker_id, lease_seconds, purpose, metrics, limit):
    observed = {}
    phases = {}
    started = monotonic()
    sqlite_locked = False
    try:
        with sessions() as db:
            db.info[QUEUE_LIMIT_OBSERVATION] = observed
            return claim_batch(db, worker_id, lease_seconds, purpose=purpose, limit=limit, timings=phases)
    except OperationalError as exc:
        sqlite_locked = is_sqlite_lock_error(exc)
        raise
    finally:
        metrics.claim(purpose, (monotonic() - started) * 1000,
                      observed_limit=observed.get(purpose), sqlite_locked=sqlite_locked, phases=phases)


def serve(session_factory, crypto, settings, worker_id, *, stop=None, install_signals=True,
          coordination_sessions=None, slot_engine=None):
    from .. import worker
    stop = stop if stop is not None else Event()
    analysis_engine = session_factory.kw["bind"]
    check_engine = build_worker_check_engine(analysis_engine)
    owns_slot_engine = slot_engine is None
    if owns_slot_engine:
        slot_engine = build_worker_slot_engine(analysis_engine)

    def run_job(task, *args, **kwargs):
        # Set the route inside the worker thread so async role tasks inherit it.
        with worker_db_check_scope(analysis_engine, check_engine, slot_engine=slot_engine):
            return task(*args, **kwargs)

    previous = {}
    if install_signals:
        for signum in (signal.SIGINT, signal.SIGTERM):
            previous[signum] = signal.signal(signum, lambda *_: stop.set())
    jobs, model_job, turn = set(), None, 0
    administration_turn = 0
    next_evaluation_check, evaluation_cursor = 0, None
    next_runtime_heartbeat = 0
    next_slot_recovery = 0
    analysis_worker = settings.worker_role in {"analysis", "both"}
    dispatch = DispatchMetrics(monotonic())
    queue_sessions = coordination_sessions or session_factory
    lease_options = {"lease_engine": coordination_sessions.kw["bind"]} if coordination_sessions else {}
    retry_delay = 0.125
    lock_retries, lock_started = 0, None
    capacity = MAX_ANALYSES_PER_PURPOSE * 2
    try:
        with ThreadPoolExecutor(max_workers=capacity + 1, thread_name_prefix="waf-analysis") as pool:
            while not stop.is_set():
                if monotonic() >= next_runtime_heartbeat:
                    try:
                        from .runtime_status import heartbeat
                        observed_at = monotonic()
                        snapshot = dispatch.snapshot(observed_at) if analysis_worker else None
                        heartbeat(queue_sessions, worker_id, settings.worker_role, snapshot)
                        dispatch.reset(observed_at)
                    except Exception as exc:
                        logger.error("runtime heartbeat failed error_type=%s", type(exc).__name__)
                    next_runtime_heartbeat = monotonic() + 15
                if analysis_worker and monotonic() >= next_evaluation_check:
                    try:
                        from .official_evaluations import recover_pending_evaluations
                        evaluation_cursor = recover_pending_evaluations(queue_sessions, after=evaluation_cursor)
                    except Exception as exc:
                        logger.error("evaluation recovery failed error_type=%s", type(exc).__name__)
                    next_evaluation_check = monotonic() + 15
                for job in list(jobs):
                    if job.done():
                        jobs.remove(job)
                        try:
                            job.result()
                        except Exception as exc:
                            logger.error("worker job failed error_type=%s", type(exc).__name__)
                if model_job and model_job.done():
                    try:
                        model_job.result()
                    except Exception as exc:
                        logger.error("model test job failed error_type=%s", type(exc).__name__)
                    model_job = None
                if slot_engine is not None and not jobs and model_job is None and monotonic() >= next_slot_recovery:
                    retry_deferred_slot_releases(slot_engine)
                    next_slot_recovery = monotonic() + 1
                dispatched = False
                try:
                    if analysis_worker and len(jobs) < capacity:
                        for purpose in (("production", "test") if turn % 2 == 0 else ("test", "production")):
                            if stop.is_set() or len(jobs) >= capacity:
                                break
                            limit = min(CLAIM_BATCH_SIZE, capacity - len(jobs))
                            claims = _claim_analyses(queue_sessions, worker_id, settings.job_lease_seconds,
                                                    purpose, dispatch, limit)
                            # Once the transaction commits, submit the entire group and drain it on shutdown.
                            for args in claims:
                                jobs.add(pool.submit(run_job, run_analysis, session_factory, crypto, settings,
                                                     *args, **lease_options))
                                if args[2] == 1:
                                    dispatch.start(purpose)
                                dispatched = True
                        turn += 1
                    if settings.worker_role in {"model_test", "both"} and model_job is None and not stop.is_set():
                        parser_ready = pending_parser_job(queue_sessions)
                        args = None
                        if not parser_ready or not administration_turn % 2:
                            with queue_sessions() as db:
                                run = worker.claim_next_vllm_test(db, f"{worker_id}:{uuid.uuid4()}", settings.vllm_test_lease_seconds)
                                args = (run.id, run.lease_owner) if run else None
                        if args:
                            model_job = pool.submit(run_job, run_model_test, session_factory, crypto, settings, *args)
                            dispatched = True
                            administration_turn += 1
                        elif parser_ready:
                            model_job = pool.submit(run_job, run_parser_job, session_factory, crypto, settings, worker_id)
                            dispatched = True
                            administration_turn += 1
                except OperationalError as exc:
                    if not is_sqlite_lock_error(exc):
                        raise
                    if not lock_retries:
                        lock_started = monotonic()
                        logger.warning("worker queue waiting reason=sqlite_lock")
                    lock_retries += 1
                    stop.wait(retry_delay)
                    retry_delay = min(1.0, retry_delay * 2)
                    continue
                if lock_retries:
                    logger.info("worker queue resumed retries=%d elapsed_ms=%d", lock_retries,
                                (monotonic() - lock_started) * 1000)
                    lock_retries, lock_started = 0, None
                    retry_delay = 0.125
                if not dispatched:
                    stop.wait(settings.worker_poll_seconds)
    finally:
        if check_engine is not None:
            check_engine.dispose()
        if slot_engine is not None:
            retry_deferred_slot_releases(slot_engine)
            if owns_slot_engine:
                slot_engine.dispose()
        for signum, handler in previous.items():
            signal.signal(signum, handler)
