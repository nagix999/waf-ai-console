"""Keep bounded, content-free queue measurements between worker heartbeats."""

from collections import defaultdict
from dataclasses import asdict, dataclass

from sqlalchemy import select

from ..models import ConcurrencyConfiguration


ANALYSIS_PURPOSES = ("production", "test")
WORKER_FRESHNESS_SECONDS = 45
CLAIM_PHASES = ("connection", "ready_check", "configuration", "assignment")


@dataclass
class _PurposeMetrics:
    observed_limit: int | None = None
    started: int = 0
    claim_attempts: int = 0
    claim_total_ms: float = 0
    claim_max_ms: float | None = None
    sqlite_lock_retries: int = 0


@dataclass
class _PhaseMetrics:
    total_ms: float = 0
    samples: int = 0


class DispatchMetrics:
    def __init__(self, started_at):
        self.reset(started_at)

    def reset(self, now):
        self.started_at = now
        self.purposes = {purpose: _PurposeMetrics() for purpose in ANALYSIS_PURPOSES}
        self.phases = {purpose: defaultdict(_PhaseMetrics) for purpose in ANALYSIS_PURPOSES}

    def claim(self, purpose, elapsed_ms, *, observed_limit=None, sqlite_locked=False, phases=None):
        # Idle existence probes do not represent contention or a claim attempt.
        if observed_limit is None and not sqlite_locked:
            return
        metrics = self.purposes[purpose]
        if observed_limit is not None:
            metrics.observed_limit = observed_limit
        metrics.claim_attempts += 1
        metrics.claim_total_ms += elapsed_ms
        metrics.claim_max_ms = max(metrics.claim_max_ms or 0, elapsed_ms)
        metrics.sqlite_lock_retries += int(sqlite_locked)
        for name, duration in (phases or {}).items():
            if name in CLAIM_PHASES:
                phase = self.phases[purpose][name]
                phase.total_ms += duration
                phase.samples += 1

    def start(self, purpose):
        self.purposes[purpose].started += 1

    def snapshot(self, now):
        elapsed = now - self.started_at
        if elapsed < 1:
            return None
        purposes = {}
        for purpose, metrics in self.purposes.items():
            purposes[purpose] = asdict(metrics)
            if self.phases[purpose]:
                purposes[purpose]["claim_phases"] = {name: asdict(phase) for name, phase in self.phases[purpose].items()}
        return {"window_seconds": elapsed, "purposes": purposes}


def _duration(value):
    return type(value) in (float, int) and 0 <= value < float("inf")


def _valid_purpose(metrics):
    if not isinstance(metrics, dict) or not _PurposeMetrics.__dataclass_fields__.keys() <= metrics.keys():
        return False
    limit = metrics["observed_limit"]
    return ((limit is None or type(limit) is int and limit > 0)
            and all(type(metrics[key]) is int and metrics[key] >= 0
                    for key in ("started", "claim_attempts", "sqlite_lock_retries"))
            and _duration(metrics["claim_total_ms"])
            and (metrics["claim_max_ms"] is None or _duration(metrics["claim_max_ms"])))


def _report(snapshot):
    if not isinstance(snapshot, dict):
        return None
    seconds, purposes = snapshot.get("window_seconds"), snapshot.get("purposes")
    if not _duration(seconds) or seconds < 1 or not isinstance(purposes, dict) or not purposes:
        return None
    if any(purpose not in ANALYSIS_PURPOSES or not _valid_purpose(metrics) for purpose, metrics in purposes.items()):
        return None
    return seconds, purposes


def _phase_means(samples):
    totals = defaultdict(_PhaseMetrics)
    for _, sample in samples:
        phases = sample.get("claim_phases")
        if not isinstance(phases, dict):
            continue
        for name in CLAIM_PHASES:
            values = phases.get(name)
            if not isinstance(values, dict):
                continue
            count, ms = values.get("samples"), values.get("total_ms")
            if type(count) is int and count > 0 and _duration(ms):
                totals[name].samples += count
                totals[name].total_ms += ms
    return {name: phase.total_ms / phase.samples for name, phase in totals.items()}


def _purpose_document(reports, purpose, configured_limit):
    samples = [(seconds, purposes[purpose]) for seconds, purposes in reports if purpose in purposes]
    limits = [sample["observed_limit"] for _, sample in samples if sample["observed_limit"] is not None]
    attempts = sum(sample["claim_attempts"] for _, sample in samples)
    total_ms = sum(sample["claim_total_ms"] for _, sample in samples)
    max_ms = max((sample["claim_max_ms"] for _, sample in samples if sample["claim_max_ms"] is not None), default=None)
    document = {
        "configured_limit": configured_limit,
        "observed_limit_min": min(limits, default=None),
        "observed_limit_max": max(limits, default=None),
        "started": sum(sample["started"] for _, sample in samples) if samples else None,
        "started_per_minute": sum(sample["started"] * 60 / seconds for seconds, sample in samples) if samples else None,
        "claim_attempts": attempts if samples else None,
        "claim_mean_ms": total_ms / attempts if attempts else None,
        "claim_max_ms": max_ms,
        "sqlite_lock_retries": sum(sample["sqlite_lock_retries"] for _, sample in samples) if samples else None,
    }
    means = _phase_means(samples)
    if means:
        document["claim_phase_mean_ms"] = means
    return document


def dispatch_document(db, workers, purpose):
    limits = db.execute(select(ConcurrencyConfiguration.production, ConcurrencyConfiguration.test)
                        .where(ConcurrencyConfiguration.id == 1)).one_or_none()
    configured = dict(zip(ANALYSIS_PURPOSES, limits if limits is not None else (1, 1), strict=True))
    reports = []
    for worker in workers:
        report = _report(worker.queue_dispatch_json)
        if report is not None:
            reports.append(report)
    return {
        "basis": "worker_dispatch_heartbeat",
        "scope": "all_api_keys_by_purpose",
        "freshness_seconds": WORKER_FRESHNESS_SECONDS,
        "workers_active": len(workers),
        "workers_reporting": len(reports),
        "purposes": {key: _purpose_document(reports, key, configured[key])
                     for key in ANALYSIS_PURPOSES if purpose in ("all", key)},
    }
