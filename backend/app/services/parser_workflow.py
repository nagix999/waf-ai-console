"""Read-only administrator task summary for encrypted parser workbenches.

This is presentation guidance, never an admission/promotion decision. The
existing save endpoint remains authoritative. No model/parser is run here and
no payload, extracted value, free-form error, rule text or name is returned.
"""
import hashlib
import json
import re
from collections import Counter

VERSION = "parser-workflow-v1"
FIELDS = ("method", "uri", "protocol", "body", "headers", "query")
MAX_BLOCKERS = 80
_IDENTIFIER = re.compile(r"^[a-zA-Z0-9_-]{1,36}$")
_ACTIVE = frozenset(("pending", "running", "processing"))


def _digest(value):
    encoded = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(encoded.encode()).hexdigest()


def validation_is_current(state, frozen, baseline_hash, bundle_hash):
    """Match the non-mutating hash fences used by save_candidate, not row.status."""
    validation = state.get("validation") or {}
    summary = validation.get("summary") or {}
    if not validation or not isinstance(bundle_hash, str):
        return False
    identifiers = state.get("selected_group_ids")
    if identifiers is not None and (not isinstance(identifiers, list)
            or any(not isinstance(identifier, str) for identifier in identifiers)):
        return False
    selection_hash = _digest(None if identifiers is None else sorted(identifiers))
    return bool(frozen.get("baseline_content_hash") == baseline_hash
        and summary.get("baseline_content_hash") == baseline_hash
        and validation.get("expectations_hash") == _digest(state.get("expectations", []))
        and (identifiers is None or validation.get("selection_hash") == summary.get("selection_hash") == selection_hash)
        and summary.get("bundle_hash") == _digest(validation.get("bundle")) == bundle_hash)


def _id(value):
    return value if isinstance(value, str) and _IDENTIFIER.fullmatch(value) else None


def _action(kind, *, group_id=None, case_id=None, field=None):
    action = {"kind": kind}
    for key, value in (("group_id", group_id), ("case_id", case_id)):
        if _id(value):
            action[key] = value
    if field in FIELDS:
        action["field"] = field
    return action


def _number(value):
    return value if type(value) is int and 0 <= value <= 1000000 else 0


def _get(record, key, default=None):
    return record.get(key, default) if isinstance(record, dict) else getattr(record, key, default)


def _confirmation_missing(group):
    rule = group.get("rule") or {}
    flags = group.get("format_confirmation") or {}
    return ((rule.get("content_scope") == "body_only" and flags.get("scope") is not True),
            (rule.get("framing", {}).get("kind", "none") != "none" and flags.get("framing") is not True))


def _authoring_blockers(groups, expectation_map, items):
    blockers = []
    for group in groups:
        group_id = group["group_id"]
        scope, framing = _confirmation_missing(group)
        for missing, code, kind in ((scope, "scope_unconfirmed", "confirm_scope"),
                                   (framing, "framing_unconfirmed", "confirm_framing")):
            if missing:
                action = _action(kind, group_id=group_id)
                blockers.append({"code": code, "count": 1, "severity": "warning",
                    **{key: value for key, value in action.items() if key != "kind"}, "action": action})
        required = ("body",) if group["rule"]["content_scope"] == "body_only" else ("method", "uri")
        pending = []
        for case_id in group["case_ids"]:
            item = items.get(case_id, {})
            comparisons = {row["field"]: row["status"] for row in item.get("comparisons", [])}
            reference = expectation_map.get(case_id, {})
            fields = [field for field in required if reference.get(field, {}).get("state") != "present"
                      or comparisons.get(field) == "mismatch"]
            pending.append((len(fields), case_id, fields))
        if not pending:
            continue
        _, case_id, fields = min(pending, key=lambda entry: (entry[0], entry[1]))
        for field in fields:
            action = _action("review_expected", group_id=group_id, case_id=case_id, field=field)
            blockers.append({"code": "authoring_fields_unconfirmed", "count": 1, "severity": "warning",
                **{key: value for key, value in action.items() if key != "kind"}, "action": action})
    return blockers


def _qualified(diagnostic):
    return (diagnostic.get("match", {}).get("status") == "matched"
        and diagnostic.get("extraction", {}).get("status") == "success"
        and diagnostic.get("recognition", {}).get("status") == "qualified"
        and diagnostic.get("source", {}).get("valid") is True
        and diagnostic.get("runtime_eligible") is True)


def _failure_kinds(attempt, job):
    last = (attempt.get("attempts") or [{}])[-1]
    if last.get("code") == "parser_match_conditions_contradictory":
        return ["matching"]
    fields = {item.get("field") for item in last.get("issues", []) if isinstance(item, dict)}
    stage = last.get("stage")
    kinds = [kind for kind, names in (("matching", {"match"}),
        ("extraction", {"extraction", "extract", "framing"}),
        ("recognition", {"recognition"}), ("source", {"source"})) if fields & names]
    if kinds:
        return kinds
    if stage in {"response", "json", "schema", "rule_validation"}:
        return ["model_output"]
    metadata = _get(job, "metadata_json", {}) or {}
    if metadata.get("call_limit") and _number(metadata.get("call_count")) >= _number(metadata.get("call_limit")):
        return ["call_budget"]
    if _get(job, "error_code") in {"parser_profile_unavailable", "parser_profile_changed",
            "parser_workbench_lease_lost", "parser_internal_data_confirmation_required"}:
        return ["execution"]
    return ["unknown"]


def build_workflow_summary(row, frozen, state, jobs, *, current_validation=False,
                           saved_current=False, production_applied=None, compare_fields=None,
                           group_attempts=None, saved_authoring=False, automatic_failure=False):
    """Derive one next task from authoritative state and current stored checks.

    A held-out rule without a qualified, actually selected sample is different
    from an eligible sample whose required extraction values need human review.
    Historical null selections mean all groups, never a successful subset.
    """
    groups = state.get("groups") or []
    by_group = {group["group_id"]: group for group in groups}
    selected_ids = state.get("selected_group_ids")
    invalid_selection = (selected_ids is not None and (not isinstance(selected_ids, list) or not selected_ids
        or any(not isinstance(item, str) for item in selected_ids)
        or len(selected_ids) != len(set(selected_ids)) or not set(selected_ids) <= set(by_group)))
    chosen = groups if selected_ids is None else [] if invalid_selection else [group for group in groups if group["group_id"] in selected_ids]
    chosen_set = {group["group_id"] for group in chosen}
    attempts = {attempt["group_id"]: attempt for attempt in (group_attempts or state.get("group_attempts") or [])}
    failed = lambda group: (group.get("generation_status") == "failed"
        or not group.get("rule") and attempts.get(group["group_id"], {}).get("status") == "failed")
    prepared = lambda group: bool(group.get("rule")) and not failed(group)
    prepared_count = sum(prepared(group) for group in groups)
    failed_count = sum(failed(group) for group in groups)
    locked = state.get("rules_locked") is True
    has_holdout = any(case.get("role") == "holdout" for case in frozen.get("cases", []))
    known_cases = {case["case_id"]: case for case in frozen.get("cases", [])
                   if case.get("role") == "authoring" or locked and case.get("role") == "holdout"}
    expectation_map = {item["case_id"]: item.get("fields", {}) for item in state.get("expectations", [])}
    validation = state.get("validation") or {}
    summary = validation.get("summary") or {}
    cached = state.get("inspection_cache") or []
    # A stale validation's comparisons must not be mistaken for current errors.
    items = (validation.get("items") or []) if current_validation else (cached if not validation else [])
    if not locked and not items:
        items = (state.get("preview") or {}).get("items") or []
    items = [item for item in items if item.get("case_id") in known_cases]
    item_by_case = {item["case_id"]: item for item in items}
    active = next((job for job in jobs if _get(job, "status") in _ACTIVE
                   and _get(job, "session_revision") == row.revision), None)
    latest = jobs[0] if jobs else None
    blockers, totals = [], Counter()
    eligible_authoring = [group for group in chosen if prepared(group)]
    requires_authoring_selection = bool(selected_ids is None and eligible_authoring
        and (len(eligible_authoring) < len(chosen) or state.get("unclassified_case_ids")))
    authoring_blockers = _authoring_blockers(eligible_authoring, expectation_map,
        {} if requires_authoring_selection else item_by_case)
    authoring_eligible = bool(not invalid_selection and active is None and state.get("groups_confirmed")
        and eligible_authoring and (selected_ids is None or len(eligible_authoring) == len(chosen))
        and not authoring_blockers and not automatic_failure)
    result = {"version": VERSION, "revision": row.revision, "stage": "groups", "state": "groups_unconfirmed",
        "can_save": False, "rules_locked": locked, "production_applied": production_applied,
        "saved_current": saved_current, "saved_authoring": saved_authoring,
        "can_save_authoring": authoring_eligible and not (saved_current or saved_authoring),
        "authoring_selection_required": requires_authoring_selection,
        "authoring_blockers": authoring_blockers,
        "independent_validation_available": bool(has_holdout and not invalid_selection and not saved_current
            and active is None and state.get("groups_confirmed") and eligible_authoring),
        "active_job_kind": _get(active, "kind") if _get(active, "kind") in {"format_discovery", "rule_generation"} else None,
        "selection": {"explicit": selected_ids is not None, "selected_count": len(chosen),
            "excluded_count": len(groups) - len(chosen), "prepared_count": prepared_count, "failed_count": failed_count},
        "notices": [], "blockers": blockers, "blockers_truncated": False, "counts": {}}

    def add(code, kind, count=1, *, group=None, case_id=None, field=None, severity="error", **detail):
        totals[code] += count
        action = _action(kind, group_id=group.get("group_id") if group else None, case_id=case_id, field=field)
        item = {"code": code, "count": count, "severity": severity, "action": action}
        item.update({key: value for key, value in action.items() if key != "kind"})
        item.update(detail)
        if len(blockers) >= MAX_BLOCKERS:
            result["blockers_truncated"] = True
            # Keep at least one target for each cause even when many values
            # mismatch; a later safety blocker must not disappear from view.
            present = Counter(blocker["code"] for blocker in blockers)
            if code not in present:
                index = next((i for i in reversed(range(len(blockers))) if present[blockers[i]["code"]] > 1), None)
                if index is not None:
                    blockers[index] = item
            return
        blockers.append(item)

    def finish(stage, status, action=None):
        result.update(stage=stage, state=status, counts=dict(totals), next_action=action or (
            blockers[0]["action"] if blockers else _action("review_rule")))
        return result

    excluded_failures = sum(failed(group) for group in groups if group["group_id"] not in chosen_set)
    if excluded_failures:
        result["notices"].append({"code": "excluded_generation_failed", "count": excluded_failures})
    if invalid_selection:
        add("selection_invalid", "confirm_groups")
        return finish("groups", "selection_invalid")
    if active is not None:
        return finish("generation", "generation_running", _action("wait"))
    if saved_current:
        return finish("saved", "saved", _action("create_official_test"))
    if saved_authoring and not locked:
        return finish("saved", "saved_for_test", _action("create_official_test"))
    if not state.get("groups_confirmed") or not groups:
        if not groups and _get(latest, "kind") == "format_discovery" and _get(latest, "status") == "failed":
            add("grouping_failed", "group_logs")
            return finish("groups", "grouping_failed")
        add("groups_unconfirmed", "confirm_groups" if groups else "group_logs", severity="warning")
        return finish("groups", "groups_unconfirmed")
    if selected_ids is None and state.get("unclassified_case_ids"):
        add("unclassified_cases", "confirm_groups", len(state["unclassified_case_ids"]), severity="warning")
    for group in chosen:
        if failed(group):
            attempt = attempts.get(group["group_id"], {})
            last = (attempt.get("attempts") or [{}])[-1]
            target = next((identifier for identifier in last.get("failed_sample_ids", [])
                           if identifier in known_cases and known_cases[identifier].get("role") == "authoring"), None)
            kinds = _failure_kinds(attempt, latest)
            stop_reason = attempt.get("stop_reason")
            add("generation_failed", "review_generation", group=group, case_id=target,
                failure_kind=kinds[0], failure_kinds=kinds, stop_reason=stop_reason if stop_reason in {
                    "completed", "shared_repair_budget_exhausted", "call_limit", "nonrepairable"} else None)
        elif not prepared(group):
            add("generation_pending", "generate_rules", group=group, severity="warning")
    if (totals["generation_pending"] and not totals["generation_failed"]
            and _get(latest, "kind") == "rule_generation" and _get(latest, "status") == "failed"
            and _get(latest, "session_revision") == row.revision):
        # A profile/lease/transport failure cannot apply its drafts to state.
        # Report that failed job, rather than silently label it "not started".
        kinds = _failure_kinds({}, latest)
        add("generation_failed", "review_generation", failure_kind=kinds[0], failure_kinds=kinds, stop_reason=None)
    if totals["generation_failed"] or totals["generation_pending"]:
        state_name = ("generation_partial" if any(prepared(group) for group in chosen) else "generation_failed") if totals["generation_failed"] else "generation_pending"
        primary = "generation_failed" if totals["generation_failed"] else "generation_pending"
        first = next((item for item in blockers if item["code"] == primary), blockers[0])
        return finish("generation", state_name, first["action"])
    if totals["unclassified_cases"]:
        return finish("groups", "groups_unconfirmed")
    for group in chosen:
        scope, framing = _confirmation_missing(group)
        if scope:
            add("scope_unconfirmed", "confirm_scope", group=group, severity="warning")
        if framing:
            add("framing_unconfirmed", "confirm_framing", group=group, severity="warning")
    if totals["scope_unconfirmed"] or totals["framing_unconfirmed"]:
        return finish("review", "scope_confirmation_required" if totals["scope_unconfirmed"] else "framing_confirmation_required")

    for case_id, item in item_by_case.items():
        case = known_cases[case_id]
        own = [group for group in chosen if case_id in group.get("case_ids", [])]
        selected_scope = (bool(own) if case["role"] == "authoring" else bool(chosen_set & set(item.get("group_ids", []))))
        if item.get("validation_scope") in {"selected", "baseline_preserved"}:
            selected_scope = item["validation_scope"] == "selected"
        selected_scope = selected_scope or selected_ids is None
        if item.get("valid_source_spans") is False:
            add("source_invalid", "review_rule", case_id=case_id)
        if case["role"] == "authoring":
            for group in own:
                if group["group_id"] not in item.get("group_ids", []):
                    add("authoring_unqualified", "review_rule", group=group, case_id=case_id)
        if not selected_scope:
            continue
        baseline = {comparison["field"]: comparison for comparison in compare_fields(
            item.get("baseline", {}), expectation_map.get(case_id, {}))} if compare_fields else {}
        for comparison in item.get("comparisons", []):
            field = comparison.get("field")
            if field not in FIELDS or comparison.get("status") != "mismatch":
                continue
            add("extraction_mismatch", "review_mismatch", case_id=case_id, field=field)
            if baseline.get(field, {}).get("status") == "match":
                add("baseline_regression", "review_mismatch", case_id=case_id, field=field)
        if locked and current_validation:
            for check in item.get("independent_checks", []):
                field = check.get("field")
                if field in FIELDS and check.get("status") == "mismatch" and check.get("reviewed") is not True:
                    add("independent_field_mismatch", "review_mismatch", case_id=case_id, field=field)
    if not requires_authoring_selection and any(totals[code] for code in (
            "source_invalid", "authoring_unqualified", "extraction_mismatch", "independent_field_mismatch")):
        result["can_save_authoring"] = False
    if not locked:
        if totals["source_invalid"] or totals["authoring_unqualified"] or totals["extraction_mismatch"]:
            return finish("review", "source_invalid" if totals["source_invalid"]
                          else "authoring_failed" if totals["authoring_unqualified"] else "extraction_mismatch")
        if not has_holdout:
            action = authoring_blockers[0]["action"] if authoring_blockers else _action("save_authoring_candidate")
            return finish("review", "validation_not_started", action)
        return finish("validation", "validation_not_started", _action("start_validation"))

    if validation and not current_validation:
        add("validation_stale", "refresh_validation", severity="warning")
        return finish("validation", "validation_stale")
    complete_records = set(known_cases) <= set(item_by_case)
    if not complete_records:
        add("validation_record_missing", "refresh_validation", severity="warning")
    else:
        for group in chosen:
            required = ("body",) if group["rule"]["content_scope"] == "body_only" else ("method", "uri")
            candidates = []
            for case_id, item in item_by_case.items():
                if known_cases[case_id]["role"] != "holdout" or item.get("valid_source_spans") is not True:
                    continue
                selection = item.get("candidate", {}).get("capture_selection", {})
                if selection.get("status") not in {"matched", "equivalent"}:
                    continue
                qualified_ids = {record.get("rule_id") for record in selection.get("candidates", [])
                                 if record.get("reason_code") == "parser_rule_qualified"}
                diagnostic = next((record for record in item.get("rule_diagnostics", []) if record.get("rule_id") == group["rule_id"]), {})
                if group["rule_id"] not in qualified_ids or not _qualified(diagnostic):
                    continue
                expected = expectation_map.get(case_id, {})
                comparisons = {record["field"]: record for record in item.get("comparisons", [])}
                covered = all(expected.get(field, {}).get("state") == "present"
                    and comparisons.get(field, {}).get("status") == "match" for field in required)
                missing = [field for field in required if expected.get(field, {}).get("state") != "present"]
                candidates.append((covered, missing, case_id))
            if any(covered for covered, _, _ in candidates):
                continue
            if not candidates:
                add("holdout_match_missing", "review_rule", group=group)
                continue
            _, missing, target = min(candidates, key=lambda candidate: (len(candidate[1]), candidate[2]))
            for field in missing:
                add("expected_values_unconfirmed", "review_expected", group=group, case_id=target, field=field, severity="warning")
        if current_validation:
            for key, code, action in (("regression_count", "baseline_regression", "review_mismatch"),
                ("source_error_count", "source_invalid", "review_rule"),
                ("authoring_unqualified_count", "authoring_unqualified", "review_rule"),
                ("edge_case_failures", "edge_case_failed", "review_rule"),
                ("independent_unreviewed_mismatches", "independent_field_mismatch", "review_mismatch"),
                ("unexpected_selected_match_count", "unexpected_group_match", "review_rule")):
                remainder = max(0, _number(summary.get(key)) - totals[code])
                if remainder:
                    add(code, action, remainder)
    priorities = (("source_invalid", "source_invalid"), ("baseline_regression", "regression_detected"),
        ("unexpected_group_match", "wrong_group_match"), ("edge_case_failed", "boundary_check_failed"),
        ("authoring_unqualified", "authoring_failed"), ("extraction_mismatch", "extraction_mismatch"),
        ("independent_field_mismatch", "independent_field_mismatch"),
        ("holdout_match_missing", "holdout_match_missing"), ("expected_values_unconfirmed", "expected_values_required"),
        ("validation_record_missing", "validation_stale"))
    for code, name in priorities:
        if totals[code]:
            return finish("validation", name, next((item["action"] for item in blockers if item["code"] == code),
                _action("refresh_validation" if code == "validation_record_missing" else "review_rule")))
    if not current_validation:
        add("validation_stale", "refresh_validation", severity="warning")
        return finish("validation", "validation_stale")
    if (summary.get("ready") is True and chosen
            and _number(summary.get("selected_field_total")) > 0
            and _number((summary.get("selected_holdout") or {}).get("field_total")) > 0):
        result["can_save"] = True
        return finish("save", "ready_to_save", _action("save_candidate"))
    add("validation_failed", "review_rule")
    return finish("validation", "validation_failed")
