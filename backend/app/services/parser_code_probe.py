"""Ephemeral inspection of bundled HTTP parsers for administrators."""
from types import SimpleNamespace
from typing import Literal, get_args

from sqlalchemy import case, func, select

from ..models import Analysis, ParserConfiguration, ParserVersion, TestRunItem, ValidationDatasetItem
from . import parser_workbench as workbench
from .http_parser_v6 import HTTP_PARSER_VERSION as BODY_AWARE_ENGINE, observed_body_status
from .parser_engine import DEFAULT_OPTIONS, ENVELOPE_HTTP_ENGINE, parse_capture_payload, valid_source_spans
from .parser_management import COMPARISON_FIELDS, MAX_SOURCE_BYTES, audit, selected_sources
from .parser_versions import ParserVersionError, get_version
from .test_runs import MAX_TEST_ITEMS

CodeEngine = Literal["generic-http-v3", "generic-http-v4", "generic-http-v5", "generic-http-v6", "generic-http-v7"]
CODE_ENGINES = get_args(CodeEngine)
# A JSON string may escape each byte as a six-character Unicode sequence.
MAX_REQUEST_BYTES = MAX_SOURCE_BYTES * 6 + 4096
DATASET_READ_BATCH_SIZE = 16
RESULT_STATUSES = ("success", "partial", "failed", "unavailable")
HEADER_ONLY_WARNINGS = {"headers_terminator_missing", "capture_serialization_unverified"}


def catalog(db, actor):
    configuration = db.get(ParserConfiguration, 1)
    active_id = configuration.active_version_id if configuration else None
    active = db.get(ParserVersion, active_id) if active_id else None
    items = []
    for engine in CODE_ENGINES:
        row = active if active is not None and active.engine_version == engine else db.scalar(
            select(ParserVersion).where(ParserVersion.engine_version == engine)
            .order_by(ParserVersion.created_at.desc(), ParserVersion.id.desc()).limit(1))
        if row is not None:
            get_version(db, row.id, ensure_state=False)
        items.append({"engine_version": engine, "name": "Generic HTTP " + engine.rsplit("-", 1)[-1],
                      "version_id": row.id if row else None, "active": row is not None and row.id == active_id})
    audit(db, actor, "list_code_parsers", "all", "parser_version")
    return {"items": items, "active_version_id": active_id, "limits": {"source_bytes": MAX_SOURCE_BYTES}}


def _dataset_case_ids(version):
    case_ids = version.item_version_ids
    if (not isinstance(case_ids, list) or len(case_ids) > MAX_TEST_ITEMS
            or any(not isinstance(identifier, str) or not 1 <= len(identifier) <= 36 for identifier in case_ids)
            or len(set(case_ids)) != len(case_ids)
            or (version.is_published and version.membership_hash != workbench.digest(sorted(case_ids)))):
        raise ParserVersionError("parser_dataset_version_unavailable")
    return case_ids


def _dataset_source(db, crypto, source, actor):
    version = workbench._dataset_version(db, source.dataset_version_id)
    _dataset_case_ids(version)
    _, condition = workbench._dataset_members(version, [source.case_id])
    size = db.scalar(select(func.length(ValidationDatasetItem.event_ciphertext)).where(*condition))
    if size is None:
        raise ParserVersionError("parser_dataset_version_unavailable")
    if size > workbench.MAX_PREVIEW_CIPHERTEXT_BYTES:
        raise ParserVersionError("parser_source_size_limit", 413)
    row = db.execute(select(ValidationDatasetItem.event_ciphertext,
        func.substr(ValidationDatasetItem.case_name, 1, 240).label("case_name"))
                     .where(*condition)).one_or_none()
    if row is None:
        raise ParserVersionError("parser_dataset_version_unavailable")
    event = workbench._decrypt(crypto, row.event_ciphertext)
    audit(db, actor, "read_raw_for_code_parser", source.case_id, "validation_dataset_item")
    return event.get("payload"), {"kind": "dataset_version", "case_id": source.case_id, "case_name": row.case_name}


def _named_test_sources(db, identifier):
    run, query = workbench._test_source_query(db, identifier)
    return run.id, query.add_columns(func.substr(TestRunItem.case_name, 1, 240).label("case_name"))


def test_logs(db, identifier, actor):
    """List selectable test inputs without loading their encrypted payloads."""
    run_id, query = _named_test_sources(db, identifier)
    rows = db.execute(query.limit(MAX_TEST_ITEMS + 1)).all()
    if len(rows) > MAX_TEST_ITEMS:
        raise ParserVersionError("parser_test_run_too_large", 413)
    if any(not row.analysis_id for row in rows):
        raise ParserVersionError("parser_source_membership_changed")
    items = [{"case_id": row.analysis_id, "case_name": row.case_name} for row in rows]
    # A concurrent run update must not prevent committing the read audit.
    db.rollback()
    audit(db, actor, "list_code_parser_test_logs", run_id, "test_run")
    return {"test_run_id": run_id, "total": len(items), "items": items}


def _test_source(db, crypto, source, actor):
    _, query = _named_test_sources(db, source.test_run_id)
    selected = db.execute(query
        .where(query.selected_columns.analysis_id == source.case_id).limit(1)).one_or_none()
    if selected is None:
        raise ParserVersionError("parser_source_membership_changed")
    size = db.scalar(select(func.length(Analysis.payload_ciphertext)).where(Analysis.id == source.case_id))
    if size is not None and size > workbench.MAX_PREVIEW_CIPHERTEXT_BYTES:
        raise ParserVersionError("parser_source_size_limit", 413)
    logs, _ = selected_sources(db, crypto, SimpleNamespace(analysis_ids=[source.case_id]), actor)
    return logs[0]["raw_payload"], {"kind": "test_run", "case_id": source.case_id, "case_name": selected.case_name}


def _source_size(raw):
    if not isinstance(raw, str):
        raise ParserVersionError("parser_source_invalid", 422)
    try:
        size = len(raw.encode("utf-8"))
    except UnicodeError:
        raise ParserVersionError("parser_source_invalid", 422) from None
    if size > MAX_SOURCE_BYTES:
        raise ParserVersionError("parser_source_size_limit", 413)
    return size


def _comparison_status(engine, parsed):
    status = parsed["parse_status"]
    if engine not in {BODY_AWARE_ENGINE, ENVELOPE_HTTP_ENGINE}:
        return status
    if status == "success" and parsed.get("body_status") == "unrecognized":
        return "partial"
    if status == "partial" and parsed.get("body_status") == "absent":
        warnings = set(parsed["warnings"])
        if "headers_terminator_missing" in warnings and warnings <= HEADER_ONLY_WARNINGS:
            return "success"
    return status


def _query_status(parsed, spans_valid):
    if not spans_valid or not any(start < end for start, end in parsed["raw_source_spans"].get("request_target", [])):
        return "unrecognized"
    return "present" if parsed["query"] else "absent"


def compare_dataset(db, crypto, payload, actor):
    version = workbench._dataset_version(db, payload.dataset_version_id)
    case_ids = _dataset_case_ids(version)
    version_id, dataset_id = version.id, version.dataset_id
    engines = payload.engine_versions
    counts = {engine: dict.fromkeys(RESULT_STATUSES, 0) for engine in engines}
    items = []
    ciphertext = ValidationDatasetItem.event_ciphertext
    bounded_ciphertext = case((func.length(ciphertext) <= workbench.MAX_PREVIEW_CIPHERTEXT_BYTES, ciphertext))
    for offset in range(0, len(case_ids), DATASET_READ_BATCH_SIZE):
        batch = case_ids[offset:offset + DATASET_READ_BATCH_SIZE]
        rows = {row.id: row for row in db.execute(select(
            ValidationDatasetItem.id, func.substr(ValidationDatasetItem.case_name, 1, 240).label("case_name"),
            bounded_ciphertext.label("event_ciphertext"),
        ).where(ValidationDatasetItem.dataset_id == dataset_id, ValidationDatasetItem.id.in_(batch)))}
        if len(rows) != len(batch):
            raise ParserVersionError("parser_dataset_version_unavailable")
        for identifier in batch:
            row = rows[identifier]
            try:
                if row.event_ciphertext is None:
                    raise ParserVersionError("parser_source_size_limit", 413)
                raw = workbench._decrypt(crypto, row.event_ciphertext).get("payload")
                _source_size(raw)
            except ParserVersionError as exc:
                error_code = exc.code
                statuses = dict.fromkeys(engines, "unavailable")
            else:
                error_code = None
                statuses = {engine: _comparison_status(engine, parse_capture_payload(raw, engine, DEFAULT_OPTIONS))
                            for engine in engines}
            for engine, status in statuses.items():
                counts[engine][status] += 1
            items.append({"case_id": identifier, "case_name": row.case_name, "statuses": statuses,
                          "error_code": error_code})
    # Release this request's read snapshot before recording the audit. SQLite
    # cannot upgrade an older WAL snapshot after another session commits.
    db.rollback()
    audit(db, actor, "compare_code_parser_dataset", version_id, "validation_dataset_version")
    return {"dataset_version_id": version_id, "engine_versions": engines, "total": len(items),
            "counts": counts, "items": items}


def compare(db, crypto, payload, actor):
    source = None
    if payload.source is None:
        raw = payload.raw_payload
    elif payload.source.dataset_version_id is not None:
        raw, source = _dataset_source(db, crypto, payload.source, actor)
    else:
        raw, source = _test_source(db, crypto, payload.source, actor)
    size = _source_size(raw)

    results = []
    for engine in payload.engine_versions:
        parsed = parse_capture_payload(raw, engine, DEFAULT_OPTIONS)
        if "body_status" not in parsed:
            parsed["body_status"] = observed_body_status(parsed)
        spans_valid = valid_source_spans(raw, parsed)
        parsed["query_status"] = _query_status(parsed, spans_valid)
        results.append({"engine_version": engine, "parsed": parsed, "comparison_status": _comparison_status(engine, parsed),
                        "valid_source_spans": spans_valid})
    first = results[0]["parsed"]
    changed = [field for field in COMPARISON_FIELDS
               if any(first.get(field) != other["parsed"].get(field) for other in results[1:])]
    for field in ("body", "query"):
        key = f"{field}_status"
        if field not in changed and any(row["parsed"][key] != first[key] for row in results[1:]):
            changed.append(field)
    audit(db, actor, "compare_code_parsers", source["case_id"] if source else "manual", "parser_workbench")
    return {"raw_payload": raw, "source_bytes": size, "source": source, "results": results, "changed_fields": changed}
