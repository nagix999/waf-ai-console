"""Claim a small group of ordinary analyses under the existing SQLite writer lock."""

from contextlib import contextmanager
from datetime import timedelta
from time import monotonic
from uuid import uuid4

from sqlalchemy import and_, case, func, or_, select, update

from ..models import Analysis, AnalysisStatus, utcnow
from .concurrency import active_analyses, lock_configuration, purpose_filter


CLAIM_BATCH_SIZE = 4


@contextmanager
def _measure(timings, name):
    if timings is None:
        yield
        return
    started = monotonic()
    try:
        yield
    finally:
        timings[name] = (monotonic() - started) * 1000


def _ready(now):
    return or_(Analysis.status == AnalysisStatus.pending.value,
               and_(Analysis.status == AnalysisStatus.processing.value, Analysis.lease_expires_at < now))


def claim_batch(db, worker_id, lease_seconds, *, purpose, limit=CLAIM_BATCH_SIZE, timings=None):
    from ..worker import _abandon_running_runs

    if limit <= 0:
        return []
    lane = (Analysis.model_test_run_id.is_(None), purpose_filter(purpose))
    with _measure(timings, "connection"):
        db.connection()
    with _measure(timings, "ready_check"):
        if db.scalar(select(Analysis.id).where(*lane, _ready(utcnow())).limit(1)) is None:
            return []
    with _measure(timings, "configuration"):
        # This serializes admission and settings changes across all workers.
        # The existence check above is advisory only.
        config = lock_configuration(db)
        available = min(CLAIM_BATCH_SIZE, limit, getattr(config, purpose) - active_analyses(db, purpose))
    if available <= 0:
        with _measure(timings, "assignment"):
            db.rollback()
        return []

    with _measure(timings, "assignment"):
        now = utcnow()
        candidates = db.execute(select(Analysis.id, Analysis.attempt_count)
                                .where(*lane, _ready(now))
                                .order_by(Analysis.created_at, Analysis.id).limit(available)).all()
        if not candidates:
            db.rollback()
            return []
        owners = {identifier: f"{worker_id}:{uuid4()}" for identifier, _ in candidates}
        updated = db.execute(update(Analysis).where(Analysis.id.in_(list(owners)), *lane, _ready(now))
                             .values(status=AnalysisStatus.processing.value,
                                     lease_owner=case(owners, value=Analysis.id),
                                     lease_expires_at=now + timedelta(seconds=lease_seconds),
                                     started_at=func.coalesce(Analysis.started_at, now),
                                     attempt_count=Analysis.attempt_count + 1, updated_at=now)
                             .execution_options(synchronize_session=False))
        if updated.rowcount != len(candidates):
            db.rollback()
            return []
        for identifier in owners:
            _abandon_running_runs(db, identifier)
        db.commit()
    return [(identifier, owners[identifier], attempts + 1) for identifier, attempts in candidates]
