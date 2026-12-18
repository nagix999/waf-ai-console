"""Additive, content-free summaries of expired Production requests, by UTC admission day."""
from collections import Counter, defaultdict
from datetime import timedelta
import json
from math import ceil
from typing import get_args

from sqlalchemy import select

from ..models import AgentRun, AgentStep, Analysis, EvidenceDisplayJob, RetentionDaily, Review
from ..schemas import FeedbackCategory
from .evaluation import evaluation_relation, latest_labels, summarize_evaluation_rows
from .execution_latency import OUTPUT_ERROR_CODES, SEVERITIES, _calls, _elapsed, _time

CATEGORIES = get_args(FeedbackCategory)
ERRORS = (*OUTPUT_ERROR_CODES, "primary_agent_failed", "verifier_agent_failed", "timeout",
          "llm_timeout", "model_timeout", "provider_error", "worker_failed")
TIMINGS = ("queue", "processing", "ready")


def add_summary(target, source):
    for name, counts in source.items():
        if name == "coverage":
            target[name]["until"] = max(target[name]["until"], counts["until"])
            continue
        target.setdefault(name, Counter()).update(counts)


def evaluation_rows(counts, day):
    for key, count in counts.get("evaluation", {}).items():
        outcome, kind, visible, expected, actual = json.loads(key)
        yield dict(date=day, outcome=outcome, source_kind=kind, ai_visible=visible,
                   reference_verdict=expected, prediction_verdict=actual, count=count)


def _timing(summary, metric, ms):
    if ms is None:
        return
    # Bounded cumulative histogram. Never retain individual request timestamps.
    width = 100 if ms <= 60000 else 1000 if ms <= 600000 else 60000
    summary[metric][str(ceil(ms / width) * width)] += 1
    summary["duration_sum"][metric] += ms


def _summary_row(summary, row, reviews):
    counts = summary["counts"]
    summary["feedback"]["registrations"] += len(reviews)
    for categories in reviews:
        summary["categories"].update(set(categories or []) & set(CATEGORIES))
    if row.retry_of_analysis_id:
        counts["retry_executions"] += 1
        return
    counts["total"] += 1
    counts[row.status] += 1
    counts["unreviewed"] += int(not reviews)
    if row.status == "completed":
        if row.verdict in ("true_positive", "false_positive", "inconclusive"):
            counts[row.verdict] += 1
        summary["severity"][row.severity if row.severity in SEVERITIES else "unrated"] += 1
        counts["critical_high_allowed"] += int(row.verdict == "true_positive"
            and row.severity in ("HIGH", "CRITICAL") and row.waf_action == "A")
        counts["false_positive_denied"] += int(row.verdict == "false_positive" and row.waf_action == "D")
        _timing(summary, "queue", _elapsed(row.created_at, row.started_at))
        _timing(summary, "processing", _elapsed(row.started_at, row.completed_at))
        end = _time(row.completed_at)
        if row.display_id:
            display = _time(row.display_end)
            end = max(end, display) if end and display else None
        _timing(summary, "ready", _elapsed(row.created_at, end))
    elif row.status == "failed":
        summary["errors"][row.error_code if row.error_code in ERRORS else "other"] += 1
    actual = row.prediction_verdict if row.prediction_verdict in ("true_positive", "false_positive", "inconclusive") else None
    summary["evaluation"][json.dumps([row.outcome, row.source_kind, row.ai_visible, row.reference_verdict, actual])] += 1


def archive_batch(db, ids, oldest_day, cutoff):
    """Caller owns the short writer transaction. Any failure rolls the deletion back too."""
    relation = evaluation_relation(latest_labels(ids))
    rows = db.execute(select(Analysis.id, Analysis.service_api_key_id, Analysis.production_configuration_id,
        Analysis.retry_of_analysis_id, Analysis.status, Analysis.verdict, Analysis.severity, Analysis.error_code,
        Analysis.waf_action, Analysis.created_at, Analysis.started_at, Analysis.completed_at,
        EvidenceDisplayJob.id.label("display_id"), EvidenceDisplayJob.completed_at.label("display_end"),
        relation.c.outcome, relation.c.source_kind, relation.c.ai_visible, relation.c.reference_verdict,
        relation.c.prediction_verdict).select_from(Analysis)
        .join(relation, relation.c.analysis_id == Analysis.id)
        .outerjoin(EvidenceDisplayJob, EvidenceDisplayJob.analysis_id == Analysis.id)
        .where(Analysis.id.in_(ids), Analysis.analysis_purpose == "production")).all()
    if len(rows) != len(ids):
        raise ValueError("retention_scope_changed")
    reviews = defaultdict(list)
    for key, categories in db.execute(select(Review.analysis_id, Review.feedback_categories).where(Review.analysis_id.in_(ids))):
        reviews[key].append(categories)
    verified, retried = set(), set()
    for key, stage, meta in db.execute(select(AgentRun.analysis_id, AgentStep.step_type, AgentStep.metadata_json)
            .join(AgentStep, AgentStep.run_id == AgentRun.id).where(AgentRun.analysis_id.in_(ids),
            AgentStep.step_type.in_(("llm_verifier", "llm_primary")), AgentStep.status != "skipped")):
        if stage == "llm_verifier":
            verified.add(key)
        calls = _calls(meta) if isinstance(meta, dict) else None
        if calls and sum(map(len, calls)) > 1:
            retried.add(key)
    buckets = defaultdict(lambda: defaultdict(Counter))
    for row in rows:
        day = _time(row.created_at).date().isoformat()
        if day < oldest_day:
            continue
        target = buckets[(day, row.service_api_key_id or "", row.production_configuration_id or "")]
        _summary_row(target, row, reviews[row.id])
        if not row.retry_of_analysis_id:
            target["counts"]["verified"] += int(row.id in verified)
            target["counts"]["model_retried"] += int(row.id in retried)
    for dims, counters in buckets.items():
        # Only the schedule boundary is retained, never the time of an event.
        # The live 30-day window may start later on that very same UTC day.
        counters["coverage"]["until"] = (cutoff.hour * 60 + cutoff.minute
            if dims[0] == cutoff.date().isoformat() else 1440)
        record = db.get(RetentionDaily, dims)
        if record is None:
            record = RetentionDaily(day=dims[0], key_id=dims[1], configuration_id=dims[2])
            db.add(record)
        else:
            add_summary(counters, record.counts)
        record.counts = dict(counters)


def _distribution(counts, name):
    bins = sorted((int(k), v) for k, v in counts.get(name, {}).items())
    total = sum(n for _, n in bins)
    def percentile(p):
        current = 0
        for upper, n in bins:
            current += n
            if current >= ceil(total * p / 100):
                return upper
    return {"samples": total, "mean_ms": counts["duration_sum"][name] / total if total else None,
            **{f"p{p}_ms": percentile(p) for p in (50, 95, 99)}}


def archived_stats(db, start, end, key_id=None, configuration_id=None):
    query = select(RetentionDaily).where(RetentionDaily.day.between(start, end))
    if key_id:
        query = query.where(RetentionDaily.key_id == key_id)
    if configuration_id:
        query = query.where(RetentionDaily.configuration_id == configuration_id)
    counts = defaultdict(Counter)
    daily = defaultdict(Counter)
    for row in db.scalars(query.execution_options(yield_per=100)):
        add_summary(counts, row.counts)
        daily[row.day].update(row.counts["counts"])
    return {"counts": counts["counts"], "severity": counts["severity"], "categories": counts["categories"],
            "errors": counts["errors"], "feedback_count": counts["feedback"]["registrations"],
            "timings": {k: _distribution(counts, k) for k in TIMINGS},
            "evaluation": summarize_evaluation_rows(evaluation_rows(counts, "")),
            "daily": [{"day": day, **v} for day, v in sorted(daily.items())]}


def dashboard_archive(db, start, end, key_id):
    # Include only whole archived UTC days. If the first day was partially
    # discarded, move the shared lower bound forward to the next whole day.
    query = select(RetentionDaily).where(RetentionDaily.day.between(start.date().isoformat(), end.date().isoformat()))
    if key_id:
        query = query.where(RetentionDaily.key_id == key_id)
    counts, grouped = Counter(), []
    unknown = 0
    lower = start
    for row in db.scalars(query.execution_options(yield_per=100)):
        if row.day == start.date().isoformat() and start.time() != start.min.time():
            if row.counts["counts"].get("total") and row.counts["coverage"]["until"] > start.hour * 60 + start.minute:
                lower = (start + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
            continue
        counts.update(row.counts["counts"])
        counts.update({"severity_" + k: v for k, v in row.counts.get("severity", {}).items()})
        grouped.extend(evaluation_rows(row.counts, row.day))
        if not row.key_id:
            unknown += row.counts["counts"].get("total", 0)
    return lower, counts, grouped, unknown
