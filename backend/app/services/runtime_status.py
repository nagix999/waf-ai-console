"""Telemetry only: never decrypt or select WAF content or agent input/output."""
from datetime import UTC, timedelta
from math import ceil
from sqlalchemy import case, func, select, text
from ..models import Analysis, ChangeEvent, ServiceApiKey, WorkerHeartbeat, utcnow
from .analysis import AnalysisIngestError
from .production_configurations import current_configuration
from .performance_timings import completed_timing_summary
from .prompt_snapshots import PromptSnapshotError
from .worker_dispatch_metrics import WORKER_FRESHNESS_SECONDS, dispatch_document


THROUGHPUT_WINDOW_SECONDS = 300


def _queue_observation(db, scope, now):
    """Current scoped DB state, not live threads or GPU requests.

    All admission dates are included, just like the legacy queue counts. Keep
    these observations in one grouped query and never hydrate analysis rows.
    """
    rows = db.execute(select(
        Analysis.status,
        func.count().label("cases"),
        func.min(Analysis.created_at).label("oldest_created_at"),
        func.sum(case((Analysis.lease_expires_at > now, 1), else_=0)).label("valid_lease"),
        func.sum(case((Analysis.lease_expires_at <= now, 1), else_=0)).label("expired_lease"),
        func.sum(case((Analysis.lease_expires_at.is_(None), 1), else_=0)).label("unrecorded_lease"),
    ).where(*scope, Analysis.status.in_(("pending", "processing"))).group_by(Analysis.status)).mappings()
    states = {row["status"]: row for row in rows}
    pending, processing = states.get("pending", {}), states.get("processing", {})
    oldest = pending.get("oldest_created_at")
    if oldest is not None and oldest.tzinfo is None:
        oldest = oldest.replace(tzinfo=UTC)
    return {
        "basis": "current_scope_all_admission_dates", "observed_at": now,
        "pending": pending.get("cases", 0), "processing": processing.get("cases", 0),
        "oldest_pending_at": oldest,
        "oldest_pending_age_ms": max(0, int((now - oldest).total_seconds() * 1000)) if oldest is not None else None,
        "processing_valid_lease": processing.get("valid_lease", 0),
        "processing_expired_lease": processing.get("expired_lease", 0),
        "processing_unrecorded_lease": processing.get("unrecorded_lease", 0),
    }


def _completion_throughput(db, scope, now):
    """Technical analysis completions in (from, to], not result-ready or quality.

    Do not restrict created_at: a long-queued analysis completed now belongs in
    this fixed window. The status/completed_at index bounds this history read.
    """
    start = now - timedelta(seconds=THROUGHPUT_WINDOW_SECONDS)
    completed = db.scalar(select(func.count()).select_from(Analysis).where(
        *scope, Analysis.status == "completed", Analysis.completed_at > start, Analysis.completed_at <= now))
    return {"basis": "analysis_completed_at", "window_seconds": THROUGHPUT_WINDOW_SECONDS,
        "from": start, "to": now, "completed": completed,
        "per_minute": completed * 60 / THROUGHPUT_WINDOW_SECONDS}


def heartbeat(session_factory, worker_id, kind, queue_dispatch=None):
    with session_factory() as db:
        row = db.get(WorkerHeartbeat, worker_id)
        if row is None:
            row = WorkerHeartbeat(worker_id=worker_id, worker_kind=kind)
            db.add(row)
        row.observed_at = utcnow()
        row.queue_dispatch_json = queue_dispatch
        db.commit()


def status_document(db, crypto, settings, window, purpose="all", service_api_key_id=None):
    hours = {"1h": 1, "6h": 6, "24h": 24, "7d": 168}[window]
    now = utcnow()
    start = now - timedelta(hours=hours)
    scope = []
    if purpose != "all":
        scope.append(Analysis.analysis_purpose == purpose)
    if service_api_key_id:
        key = db.get(ServiceApiKey, service_api_key_id)
        if not key or key.deleted_at is not None or (purpose != "all" and key.purpose != purpose):
            raise AnalysisIngestError("service_api_key_not_found", 404)
        scope.append(Analysis.service_api_key_id == key.id)
    condition = (*scope, Analysis.created_at >= start, Analysis.created_at <= now)
    counts = dict(db.execute(select(Analysis.status, func.count()).where(*condition).group_by(Analysis.status)).all())
    queue_observation = _queue_observation(db, scope, now)
    completion_throughput = _completion_throughput(db, scope, now)
    # Only timestamps/status/counters are selected, never result_json or raw input.
    rows = db.execute(select(Analysis.created_at, Analysis.completed_at, Analysis.status, Analysis.attempt_count)
        .where(*condition)).all()
    buckets = [{"from": start + timedelta(hours=hours * i / 12), "completed": 0, "failed": 0, "pending": 0, "processing": 0, "canceled": 0, "retry": 0} for i in range(12)]
    latencies = []
    retries = 0
    for created, completed, state, attempts in rows:
        created = created.replace(tzinfo=UTC) if created.tzinfo is None else created
        index = min(11, max(0, int((created - start).total_seconds() / (hours * 3600 / 12))))
        if state in buckets[index]:
            buckets[index][state] += 1
        if attempts > 1:
            retries += 1
            buckets[index]["retry"] += 1
        if completed is not None and state in ("completed", "failed"):
            completed = completed.replace(tzinfo=UTC) if completed.tzinfo is None else completed
            latencies.append(max(0, (completed - created).total_seconds() * 1000))
    latencies.sort()
    workers = [(row, row.observed_at.replace(tzinfo=UTC) if row.observed_at.tzinfo is None else row.observed_at)
               for row in db.scalars(select(WorkerHeartbeat))]
    freshness = timedelta(seconds=WORKER_FRESHNESS_SECONDS)
    active_analysis_workers = [row for row, seen in workers
                               if row.worker_kind in ("analysis", "both") and now - freshness <= seen <= now]
    queue_dispatch = dispatch_document(db, active_analysis_workers, purpose)
    health = {"api": {"status": "healthy", "observed_at": now, "basis": "request_succeeded"}}
    for name, kinds in (("analysis_worker", ("analysis", "both")), ("model_worker", ("model_test", "both"))):
        recent = max((seen for row, seen in workers if row.worker_kind in kinds), default=None)
        health[name] = {"status": "unknown" if recent is None else "healthy" if now - recent <= freshness else "stale",
            "observed_at": recent, "basis": "worker_loop_heartbeat", "freshness_seconds": WORKER_FRESHNESS_SECONDS}
    health["assigned_models"] = {"status": "unknown", "observed_at": None, "basis": "no_readiness_probe"}
    recent = db.execute(select(Analysis.id, Analysis.status, Analysis.verdict, Analysis.error_code,
        Analysis.analysis_purpose, Analysis.created_at, Analysis.completed_at).where(*condition)
        .order_by(Analysis.created_at.desc()).limit(20)).mappings().all()
    failures = db.execute(select(Analysis.error_code, func.count()).where(*condition, Analysis.status == "failed").group_by(Analysis.error_code)).all()
    cases = select(Analysis.id.label("analysis_id"), Analysis.status,
        Analysis.created_at, Analysis.started_at, Analysis.completed_at).where(*condition).cte(
            "runtime_performance_cases").prefix_with("MATERIALIZED", dialect="sqlite")
    performance = completed_timing_summary(db, cases)
    try:
        production = {"production_configuration": current_configuration(db, crypto, settings, allow_unavailable_editor=True)}
    except PromptSnapshotError as exc:
        db.rollback()
        production = {"production_configuration": None, "production_configuration_error": exc.code}
    return {"window": window, "purpose": purpose, "service_api_key_id": service_api_key_id, "updated_at": now, **production,
        "health": health, "queue": {k: queue_observation[k] for k in ("pending", "processing")},
        "queue_observation": queue_observation, "completion_throughput": completion_throughput, "queue_dispatch": queue_dispatch,
        "outcome_summary": {k: counts.get(k, 0) for k in ("completed", "failed", "pending", "processing", "canceled")},
        "request_volume_series": buckets, "request_count": len(rows), "retry_count": retries,
        "retry_basis": "queue_claim_attempts", "failure_types": [{"code": c, "count": n} for c, n in failures],
        "completed_cases": performance["completed_cases"], "completed_timings": performance["completed_timings"],
        "latency_summary": {**{f"p{p}": latencies[max(0, ceil(len(latencies) * p / 100) - 1)] if latencies else None for p in (50, 95, 99)},
            "sample_count": len(latencies), "basis": "enqueue_to_terminal_ms"}, "recent_analyses": [dict(r) for r in recent]}


def deployment_document(db, settings):
    # No infrastructure control, no guessed image/commit/deployment timestamp.
    from .. import __version__
    try:
        revisions = list(db.scalars(text("SELECT version_num FROM alembic_version")))
    except Exception:
        revisions = []
    return {"api_version": __version__, "agent_mode": settings.agent_mode, "db_revisions": revisions,
        "frontend_image": None, "api_image": None, "worker_image": None, "git_commit": None, "deployed_at": None}
