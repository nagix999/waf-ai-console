"""Read-only, content-free view of encrypted parser authoring progress.

Progress is operational guidance, never a claim that parsing or a candidate
has been approved. Historical jobs are not decrypted by this module's caller.
Only server-frozen authoring identifiers can be projected, including after a
held-out set has been opened. No source, rule text or model output is copied.
"""
import json
import re

from .parser_workbench_diagnostics import RULE_CODES

VERSION = "parser-authoring-progress-v1"
MAX_CASES = 100
MAX_RESULT_BYTES = 8 * 1024 * 1024
PHASES = frozenset({"pending", "generating", "checking", "correcting", "regrouping",
                    "regenerating", "rechecking", "completed", "partial", "failed"})
CASE_STATES = frozenset({"pending", "checking", "passed", "failed"})
MATCH_STATES = frozenset({"matched", "not_matched", "error", "unknown"})
EXTRACTION_STATES = frozenset({"success", "failed", "error", "unknown"})
RECOGNITION_STATES = frozenset({"qualified", "failed", "error", "unknown"})
CODES = RULE_CODES | frozenset({"ok", "pending", "checking", "unrecorded_error",
    "parser_rule_qualified", "parser_rule_not_matched", "parser_request_not_qualified",
    "parser_prefix_mismatch", "parser_json_value_mismatch", "parser_json_string_missing",
    "parser_match_condition_failed", "parser_source_encoding_invalid", "parser_rule_source_limit"})
CODES = CODES | {"parser_group_not_qualified", "parser_bundle_regression_failed"}
WARNING_CODES = frozenset({
    "request_protocol_not_recognized", "headers_terminator_missing",
    "request_line_not_recognized", "request_target_not_recognized",
    "escaped_line_endings_not_decoded", "header_line_not_recognized",
    "capture_serialization_unverified", "capture_line_endings_ambiguous",
    "capture_extracted_not_wire_format", "capture_http_partial", "capture_body_only",
    "capture_inspection_limit",
})
DIAGNOSTIC_FIELDS = ("match_code", "extraction_code", "recognition_code")
_IDENTIFIER = re.compile(r"^[a-zA-Z0-9_-]{1,36}$")
REGROUP_VERSION = "parser-auto-regroup-v1"
REGROUP_STOPS = frozenset({"replacement_requires_review", "no_structural_change", "group_limit",
    "invalid_regroup_proposal", "regroup_request_failed", "input_budget", "context_budget", "regroup_interrupted", "rule_limit"})


def _number(value, limit):
    return type(value) is int and 0 <= value <= limit


def _identifier(value):
    return isinstance(value, str) and _IDENTIFIER.fullmatch(value) is not None


def project_automatic_regrouping(value, *, membership_is_automatic=False):
    """Show bounded automatic membership history without claiming human review."""
    if (not isinstance(value, dict) or value.get("schema_version") != REGROUP_VERSION
            or not _identifier(value.get("job_id")) or not _number(value.get("round_count"), 1)):
        return None
    raw_lineage, raw_stops = value.get("lineage"), value.get("stops")
    if (not isinstance(raw_lineage, list) or len(raw_lineage) > 20
            or not isinstance(raw_stops, list) or len(raw_stops) > 20):
        return None
    lineage, parents, children, sample_total = [], set(), set(), 0
    for item in raw_lineage:
        if not isinstance(item, dict) or not _identifier(item.get("parent_group_id")):
            return None
        parent, descendants = item["parent_group_id"], item.get("child_group_ids")
        if (parent in parents or not isinstance(descendants, list) or not 1 <= len(descendants) <= 20
                or any(not _identifier(child) or child == parent for child in descendants)
                or len(descendants) != len(set(descendants)) or children.intersection(descendants)):
            return None
        retained, moved = item.get("retained_count"), item.get("moved_count")
        if (not _number(retained, MAX_CASES) or not _number(moved, MAX_CASES)
                or moved < len(descendants) or retained + moved > MAX_CASES):
            return None
        lineage.append({"parent_group_id": parent, "child_group_ids": list(descendants),
                        "retained_count": retained, "moved_count": moved})
        sample_total += retained + moved
        parents.add(parent)
        children.update(descendants)
    if len(children) > 20 or sample_total > MAX_CASES or lineage and value["round_count"] != 1:
        return None
    stops = []
    for item in raw_stops:
        if (not isinstance(item, dict) or not isinstance(item.get("code"), str)
                or item["code"] not in REGROUP_STOPS
                or item.get("group_id") is not None and not _identifier(item["group_id"])):
            return None
        stops.append({"group_id": item.get("group_id"), "code": item["code"]})
    result = {"schema_version": REGROUP_VERSION, "job_id": value["job_id"],
        "round_count": value["round_count"], "lineage": lineage, "stops": stops}
    if lineage or membership_is_automatic is True:
        result["grouping_source"] = "automatic"
    return result


def project_progress(value, authoring_case_ids):
    """Return a bounded closed projection, or omit malformed progress entirely."""
    if (not isinstance(value, dict) or value.get("schema_version") != VERSION
            or not isinstance(value.get("phase"), str) or value["phase"] not in PHASES
            or not _number(value.get("sequence"), 1_000_000_000)):
        return None
    try:
        known = set(authoring_case_ids)
    except (TypeError, ValueError):
        return None
    if not known or len(known) > MAX_CASES or any(not _identifier(item) for item in known):
        return None
    counts = {key: value.get(key) for key in ("checked", "total", "passed", "failed")}
    if (any(not _number(count, MAX_CASES) for count in counts.values())
            or counts["total"] > len(known)
            or counts["checked"] != counts["passed"] + counts["failed"]
            or counts["checked"] > counts["total"]):
        return None
    rows = value.get("cases", [])
    if not isinstance(rows, list) or len(rows) > counts["total"]:
        return None
    cases, seen = [], set()
    for row in rows:
        if not isinstance(row, dict):
            return None
        identifier, status = row.get("case_id"), row.get("status")
        if (not _identifier(identifier) or identifier not in known or identifier in seen
                or not isinstance(status, str) or status not in CASE_STATES):
            return None
        fields = {"match_status": row.get("match_status", "unknown"),
            "extraction_status": row.get("extraction_status", "unknown"),
            "recognition_status": row.get("recognition_status", "unknown")}
        if (any(not isinstance(item, str) for item in fields.values())
                or fields["match_status"] not in MATCH_STATES
                or fields["extraction_status"] not in EXTRACTION_STATES
                or fields["recognition_status"] not in RECOGNITION_STATES
                or type(row.get("source_valid", False)) is not bool):
            return None
        if status == "passed" and (fields != {"match_status": "matched",
                "extraction_status": "success", "recognition_status": "qualified"}
                or row.get("source_valid") is not True):
            return None
        raw_code = row.get("code", "pending" if status == "pending" else "checking" if status == "checking" else "unrecorded_error")
        code = raw_code if isinstance(raw_code, str) and raw_code in CODES else "unrecorded_error"
        projected = {"case_id": identifier, "status": status, **fields,
            "source_valid": row.get("source_valid", False), "code": code}
        # Old records do not gain invented diagnoses. New records may explain
        # independent stage failures, using fixed codes rather than raw values.
        for key in DIAGNOSTIC_FIELDS:
            if key in row:
                stage_code = row[key]
                projected[key] = stage_code if isinstance(stage_code, str) and stage_code in CODES else "unrecorded_error"
        if isinstance(row.get("warning_codes"), list):
            projected["warning_codes"] = list(dict.fromkeys(
                warning for warning in row["warning_codes"][:12]
                if isinstance(warning, str) and warning in WARNING_CODES))
        cases.append(projected)
        seen.add(identifier)
    # Counts may summarize a prefix of the current pass. They may not claim
    # fewer successes/failures than the visible per-case records establish.
    if (sum(row["status"] == "passed" for row in cases) > counts["passed"]
            or sum(row["status"] == "failed" for row in cases) > counts["failed"]):
        return None
    result = {"schema_version": VERSION, "sequence": value["sequence"], "phase": value["phase"],
        **counts, "cases": cases}
    if "global_progress" in value:
        from .parser_iterative_progress import project_global
        global_progress = project_global(value["global_progress"], known)
        if global_progress is not None:
            result["global_progress"] = global_progress
    proposal_source = value.get("proposal_source")
    if isinstance(proposal_source, str) and proposal_source in {"code", "model"}:
        result["proposal_source"] = proposal_source
    if value.get("group_id") is not None:
        if not _identifier(value["group_id"]):
            return None
        result["group_id"] = value["group_id"]
    for key, limit in (("group_index", 20), ("group_total", 20), ("attempt", 1000),
                       ("regrouped_group_count", 20), ("remaining_call_budget", 1000)):
        if key in value:
            if not _number(value[key], limit):
                return None
            result[key] = value[key]
    if result.get("group_index", 0) > result.get("group_total", 20):
        return None
    return result


def progress_job_is_current(job, current_revision):
    """An applied terminal result belongs to its resulting workbench revision."""
    if (job.kind != "rule_generation" or job.status not in {"pending", "running", "completed", "failed"}
            or not job.result_ciphertext
            or not _number(current_revision, 1_000_000_000)):
        return False
    metadata = job.metadata_json or {}
    if metadata.get("progress_schema_version") != VERSION:
        return False
    current = job.session_revision == current_revision
    applied = (job.status in {"completed", "failed"}
        and type(metadata.get("applied_revision")) is int
        and metadata["applied_revision"] == current_revision)
    viewed = (job.status in {"completed", "failed"}
        and type(metadata.get("progress_view_revision")) is int
        and metadata["progress_view_revision"] == current_revision)
    return current or applied or viewed


def progress_for_job(job, crypto, *, current_revision, authoring_case_ids):
    """Decrypt only an explicitly chosen current authoring job's result."""
    if not crypto or not progress_job_is_current(job, current_revision):
        return None
    try:
        text = crypto.decrypt_text(job.result_ciphertext)
        if not isinstance(text, str) or len(text.encode("utf-8")) > MAX_RESULT_BYTES:
            return None
        document = json.loads(text)
        result = project_progress(document.get("live_progress"), authoring_case_ids) if isinstance(document, dict) else None
        if result is not None and job.status == "failed" and result["phase"] not in {"partial", "failed"}:
            result["phase"] = "failed"
        if result is not None and job.status == "completed" and result["phase"] not in {"completed", "partial"}:
            return None
        return result
    except Exception:
        # This optional view must not turn an audited read into an error or
        # expose cryptographic exceptions, provider text or source values.
        return None
