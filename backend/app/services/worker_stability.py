"""SQLite lock recovery around the versioned analysis engines."""

import logging
from contextlib import contextmanager
from datetime import UTC, timedelta
from importlib import import_module
from threading import Event, Thread

from sqlalchemy import select, update
from sqlalchemy.exc import OperationalError

from ..database import is_sqlite_lock_error
from ..models import Analysis, utcnow
from .concurrency import model_call_purpose
from .pipeline_artifacts import pipeline_artifact_scope
from .worker_concurrency import owned_conditions
from .worker_db_checks import worker_check_engine


logger = logging.getLogger("waf-worker")
COORDINATION_BUSY_TIMEOUT_MS = 500
_PINNED_WORKERS = {f"waf-system-v2.{version}": f"..worker_v2{version:02d}"
                   for version in range(21, 48) if version != 33}


class AnalysisLease:
    def __init__(self, engine, claim, expires_at, lease_seconds, *, read_engine=None):
        self.engine, self.claim, self.lease_seconds = engine, claim, lease_seconds
        self.read_engine = read_engine if read_engine is not None else engine
        self.expires_at = expires_at if expires_at.tzinfo else expires_at.replace(tzinfo=UTC)
        self.stop, self.lost = Event(), Event()

    def renew(self):
        with self.engine.begin() as connection:
            if connection.dialect.name == "sqlite":
                # Base the fence on the clock after obtaining the writer lock.
                # Waiting for a lock must not extend a lease that has expired.
                connection.exec_driver_sql("BEGIN IMMEDIATE")
            expiry = utcnow() + timedelta(seconds=self.lease_seconds)
            result = connection.execute(update(Analysis).where(*owned_conditions(*self.claim)).values(
                lease_expires_at=expiry, updated_at=Analysis.updated_at))
            if result.rowcount != 1:
                self.lost.set()
                return
        self.expires_at = expiry

    def check(self):
        from ..worker import WorkerExecutionError

        if self.lost.is_set():
            raise WorkerExecutionError("analysis_lease_lost")
        with self.read_engine.connect() as connection:
            if connection.scalar(select(Analysis.id).where(*owned_conditions(*self.claim))) is None:
                raise WorkerExecutionError("analysis_lease_lost")

    def pulse(self):
        interval = min(10, self.lease_seconds / 3)
        delay = interval
        while not self.stop.wait(delay):
            try:
                self.renew()
            except OperationalError as exc:
                remaining = (self.expires_at - utcnow()).total_seconds()
                if is_sqlite_lock_error(exc) and remaining > 0:
                    delay = min(0.5, remaining)
                    continue
                logger.warning("analysis lease renewal stopped reason=%s",
                               "sqlite_lock_expired" if is_sqlite_lock_error(exc) else type(exc).__name__)
                self.lost.set()
            except Exception as exc:
                logger.warning("analysis lease renewal stopped reason=%s", type(exc).__name__)
                self.lost.set()
            if self.lost.is_set():
                return
            delay = interval


@contextmanager
def _monitor_lease(engine, claim, expires_at, lease_seconds, *, read_engine=None):
    monitor = AnalysisLease(engine, claim, expires_at, lease_seconds, read_engine=read_engine)
    monitor.check()
    thread = Thread(target=monitor.pulse, name="analysis-heartbeat", daemon=True)
    thread.start()
    try:
        yield monitor
    finally:
        monitor.stop.set()
        thread.join()


def _analysis_processor(analysis, crypto):
    from .worker_runtime_v247 import execution_rules, process_moduagent

    # Resolve the encrypted pin once instead of revalidating its manifest at
    # each link in the archived runtime dispatch chain.
    module = _PINNED_WORKERS.get(execution_rules(analysis, crypto))
    return import_module(module, __package__).process_moduagent if module else process_moduagent


def run_analysis(session_factory, crypto, settings, identifier, owner, attempt, *, lease_engine=None):
    from .. import worker

    claim = (identifier, owner, attempt)
    with session_factory() as db:
        db.info["analysis_claim"] = claim
        try:
            analysis = db.get(Analysis, identifier)
            if analysis is None or analysis.lease_expires_at is None:
                return
            # The initial lookup has no writes. Return its connection before
            # checking implementation files. Subsequent writes stay fenced.
            db.commit()
            engine = db.get_bind()
            check_engine = worker_check_engine(engine)
            with (pipeline_artifact_scope(), model_call_purpose(analysis.analysis_purpose),
                  _monitor_lease(lease_engine or engine, claim, analysis.lease_expires_at,
                                 settings.job_lease_seconds,
                                 read_engine=check_engine if check_engine is not engine else lease_engine) as monitor):
                if settings.agent_mode == "stub":
                    worker.process_stub(db, crypto, analysis)
                else:
                    process = _analysis_processor(analysis, crypto)
                    process(db, crypto, analysis, "", settings.verifier_confidence_threshold,
                            request_check=monitor.check)
            logger.info("analysis completed id=%s", identifier)
        except Exception as exc:
            logger.error("analysis failed id=%s error_type=%s", identifier, type(exc).__name__)
            db.rollback()
            current = db.get(Analysis, identifier)
            if current is not None:
                worker.mark_failed(db, current, exc)
    try:
        from .official_evaluations import finalize_for_analysis

        finalize_for_analysis(session_factory, identifier)
    except Exception as exc:
        logger.error("evaluation save failed error_type=%s", type(exc).__name__)
