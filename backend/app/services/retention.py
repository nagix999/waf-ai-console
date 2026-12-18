"""Opt-in retention for terminal Production rows. Replay digests expire independently."""
from datetime import UTC, datetime, timedelta, timezone
import hashlib
import logging
from time import monotonic

from sqlalchemy import delete, exists, func, or_, select, update
from sqlalchemy.dialects.sqlite import insert
from sqlalchemy.exc import OperationalError

from ..database import build_engine, build_session_factory, is_sqlite_lock_error
from ..models import (AccessAudit, AgentRun, Analysis, AnalysisLabel, EvidenceDisplayJob, ExpiredProductionEvent,
                      RetentionDaily, RetentionPolicy, RetentionRun, TestRunItem, ValidationDatasetItem,
                      ValidationDatasetWorkingItem, utcnow)
from .retention_stats import archive_batch
from .test_runs import write_lock

KST = timezone(timedelta(hours=9))
BATCH = 20
PAUSE = 0.050
COPIES = (ValidationDatasetItem, ValidationDatasetWorkingItem)
logger = logging.getLogger("waf-worker")


def as_utc(instant):
    return instant.replace(tzinfo=UTC) if instant.tzinfo is None else instant.astimezone(UTC)


def next_slot(now, minute):
    local = as_utc(now).astimezone(KST)
    at = local.replace(hour=minute // 60, minute=minute % 60, second=0, microsecond=0)
    return (at if at > local else at + timedelta(days=1)).astimezone(UTC)


def get_policy(db):
    return db.get(RetentionPolicy, 1) or RetentionPolicy(id=1, revision=0, enabled=False,
                                                        detail_days=30, stats_days=365, minute_kst=180)


def _scope(cutoff):
    return (Analysis.analysis_purpose == "production", Analysis.created_at < cutoff)


def _protected():
    return or_(
        Analysis.status.not_in(("completed", "failed", "canceled")),
        Analysis.lease_owner.is_not(None),
        exists().where(AgentRun.analysis_id == Analysis.id, AgentRun.status.in_(("pending", "running"))),
        exists().where(EvidenceDisplayJob.analysis_id == Analysis.id,
                       EvidenceDisplayJob.status.not_in(("completed", "skipped", "failed", "canceled"))),
        exists().where(TestRunItem.analysis_id == Analysis.id),
        exists(select(AnalysisLabel.id).join(TestRunItem, TestRunItem.label_id == AnalysisLabel.id)
               .where(AnalysisLabel.analysis_id == Analysis.id)),
    )


def _eligible_leaves(cutoff):
    child = Analysis.__table__.alias("child")
    return select(Analysis.id).where(*_scope(cutoff), ~_protected(),
        ~exists(select(child.c.id).where(child.c.retry_of_analysis_id == Analysis.id)))


def preview(db, policy, slot):
    """Walk all removable descendants without treating a newer retry as expired."""
    cutoff = slot - timedelta(days=policy.detail_days)
    oldest = (slot - timedelta(days=policy.stats_days)).date().isoformat()
    # Carry the next PK through the recursion. Scanning all candidate parents
    # for each leaf gets quadratic on databases without SQLite statistics.
    columns = (Analysis.id, Analysis.retry_of_analysis_id.label("parent_id"), Analysis.created_at)
    removable = _eligible_leaves(cutoff).with_only_columns(*columns).cte("eligible", recursive=True)
    parents = select(*columns).select_from(removable).join(Analysis, Analysis.id == removable.c.parent_id).where(
        removable.c.parent_id.is_not(None), *_scope(cutoff), ~_protected())
    # retry_of_analysis_id is unique. A parent has at most one child.
    removable = removable.union_all(parents)
    copy_counts = [select(func.count()).select_from(table).where(
        table.original_analysis_id == removable.c.id).correlate(removable).scalar_subquery() for table in COPIES]
    target = select(removable.c.id, removable.c.created_at, *copy_counts).order_by(removable.c.id)
    digest = hashlib.sha256()
    count = copies = outside = 0
    first_day = datetime.fromisoformat(oldest).date()
    for identifier, created, saved, working in db.execute(target.execution_options(yield_per=512)):
        digest.update(identifier.encode() + b"\0")
        count += 1
        copies += saved + working
        outside += int(created.date() < first_day)
    expired = db.scalar(select(func.count()).select_from(Analysis).where(*_scope(cutoff)))
    groups = db.scalar(select(func.count()).select_from(RetentionDaily).where(RetentionDaily.day < oldest))
    return {"scheduled_at": slot.isoformat(), "cutoff": cutoff.isoformat(), "analyses": count,
            "blocked": expired - count, "copies": copies, "expired_groups": groups,
            "outside_stats": outside, "scope": digest.hexdigest()}


def _audit(db, action, identifier):
    db.add(AccessAudit(actor_kind="system", actor_id="retention", action=action,
                       resource_type="retention_run", resource_id=str(identifier)))


def _remove(db, crypto, ids, oldest, cutoff, now):
    archive_batch(db, ids, oldest, cutoff)
    db.flush()
    copies = 0
    for table in COPIES:
        rows = db.scalars(select(table.id).where(table.original_analysis_id.in_(ids))).all()
        for identifier in rows:
            db.add(AccessAudit(actor_kind="system", actor_id="retention", action="detach_deleted_analysis_source",
                               resource_type="validation_dataset_item" if table is ValidationDatasetItem
                               else "validation_dataset_working_item", resource_id=identifier))
        if rows:
            copies += db.execute(update(table).where(table.original_analysis_id.in_(ids)).values(
                original_analysis_id=None, original_analysis_deleted=True)).rowcount
    originals = db.execute(select(Analysis.source_system, Analysis.event_id).where(
            Analysis.id.in_(ids), Analysis.retry_of_analysis_id.is_(None)))
    expires = now + timedelta(days=30)
    events = [{"digest": crypto.expired_event_digest(source, event), "expires_at": expires}
              for source, event in originals]
    if events:
        statement = insert(ExpiredProductionEvent).values(events)
        db.execute(statement.on_conflict_do_update(index_elements=["digest"], set_={"expires_at": expires}))
    for key in ids:
        db.add(AccessAudit(actor_kind="system", actor_id="retention", action="delete_expired_analysis",
                           resource_type="analysis", resource_id=key))
    removed = db.execute(delete(Analysis).where(Analysis.id.in_(ids), Analysis.analysis_purpose == "production")).rowcount
    if removed != len(ids):
        raise ValueError("retention_scope_changed")
    return copies


def _due(policy, now):
    return policy.enabled and policy.next_due is not None and as_utc(policy.next_due) <= now


def last_run(db):
    return db.scalar(select(RetentionRun).order_by(RetentionRun.id.desc()).limit(1))


def _batch(db, crypto, now):
    write_lock(db)
    started = monotonic()
    policy = get_policy(db)
    if not _due(policy, now):
        # Disabling a schedule must not leave replay tokens behind forever.
        # No analysis or statistics are deleted outside a scheduled run.
        if policy.revision and _expire_digests(db, now):
            db.commit()
            return 1
        return 30
    run = last_run(db)
    if not run or run.status != "running":
        # Catch up once after downtime rather than replaying every missed date.
        slot = next_slot(now, policy.minute_kst) - timedelta(days=1)
        run = RetentionRun(revision=policy.revision, scheduled_at=slot, started_at=now, status="running")
        db.add(run)
        db.flush()
        _audit(db, "retention_started", run.id)
        db.commit()
        return PAUSE
    if run.revision != policy.revision:
        raise ValueError("retention_revision_changed")
    if run.next_batch and as_utc(run.next_batch) > now:
        return max(PAUSE, (as_utc(run.next_batch) - now).total_seconds())
    cutoff = as_utc(run.scheduled_at) - timedelta(days=policy.detail_days)
    oldest = (as_utc(run.scheduled_at) - timedelta(days=policy.stats_days)).date().isoformat()
    busy = db.scalar(select(Analysis.id).where(Analysis.status == "pending").limit(1)) is not None
    delay = 1.0 if busy else PAUSE
    limit = 5 if busy else BATCH
    expired = _expire_digests(db, now)
    stale = db.scalars(select(RetentionDaily).where(RetentionDaily.day < oldest).limit(limit)).all()
    if stale:
        for item in stale:
            db.delete(item)
        run.expired_groups += len(stale)
    if not expired and not stale:
        ids = db.scalars(_eligible_leaves(cutoff).order_by(Analysis.created_at).limit(limit)).all()
        if ids:
            run.copies += _remove(db, crypto, ids, oldest, cutoff, now)
            run.removed += len(ids)
        else:
            run.blocked = db.scalar(select(func.count()).select_from(Analysis).where(*_scope(cutoff)))
            run.status = "completed"
            run.finished_at = now + timedelta(seconds=monotonic() - started)
            policy.next_due = next_slot(run.scheduled_at, policy.minute_kst)
            _audit(db, "retention_completed", run.id)
            delay = 30
    run.next_batch = now + timedelta(seconds=delay + monotonic() - started)
    db.commit()
    if run.status == "completed":
        logger.info("Retention completed removed=%d deferred=%d copies=%d expired_groups=%d elapsed_ms=%d",
                    run.removed, run.blocked, run.copies, run.expired_groups,
                    int((as_utc(run.finished_at) - as_utc(run.started_at)).total_seconds() * 1000))
    return delay


def _expire_digests(db, now):
    expired = select(ExpiredProductionEvent.digest).where(ExpiredProductionEvent.expires_at <= now).limit(200)
    return db.execute(delete(ExpiredProductionEvent).where(ExpiredProductionEvent.digest.in_(expired))
                      .execution_options(synchronize_session=False)).rowcount


def tick(sessions, crypto, now=None):
    """One bounded, crash-resumable transaction. Other replicas recheck under the same lock."""
    now = as_utc(now or utcnow())
    with sessions() as db:
        policy = get_policy(db)
        if not _due(policy, now):
            if not policy.revision or not db.scalar(select(exists().where(ExpiredProductionEvent.expires_at <= now))):
                return 30
        elif (run := last_run(db)) and run.status == "running" and run.next_batch and as_utc(run.next_batch) > now:
            return max(PAUSE, (as_utc(run.next_batch) - now).total_seconds())
        revision = policy.revision
    try:
        with sessions() as db:
            return _batch(db, crypto, now)
    except Exception as error:
        if isinstance(error, OperationalError) and is_sqlite_lock_error(error):
            return 2
        with sessions() as db:
            write_lock(db)
            policy = get_policy(db)
            if policy.revision == revision and _due(policy, now):
                run = last_run(db)
                if run and run.status == "running" and run.revision == revision:
                    run.status, run.finished_at, run.error_code = "failed", now, "retention_batch_failed"
                    policy.next_due = next_slot(now, policy.minute_kst)
                    _audit(db, "retention_failed", run.id)
                    db.commit()
        raise


def serve(settings, crypto, stop):
    # Dedicated pool: no PRAGMA/busy-timeout changes on API or inference connections.
    from sqlalchemy import event
    engine = build_engine(settings.database_url, sqlite_busy_timeout_ms=100, pool_size=1)

    @event.listens_for(engine, "connect")
    def secure_delete(connection, _):
        connection.execute("PRAGMA secure_delete=ON")

    sessions = build_session_factory(engine)
    try:
        while not stop.is_set():
            try:
                delay = tick(sessions, crypto)
            except Exception as exc:
                logger.error("Retention job unavailable (%s)", type(exc).__name__)
                delay = 30
            stop.wait(delay)
    finally:
        engine.dispose()
