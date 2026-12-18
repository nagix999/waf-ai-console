"""Human-reviewed payload normalization authoring; v1 frozen sessions stay v1.

All rules, samples, previews and proposed values live in encrypted documents.
Read views never execute a model. A preview never exposes holdout samples.
"""
from copy import deepcopy
import json
import re
import uuid

from pydantic import TypeAdapter
from sqlalchemy import select

from ..time_display import as_kst
from ..models import ParserVersion, ParserWorkbenchJob, utcnow
from ..parser_rule_schemas_v2 import RuleProposalV2
from ..parser_rule_schemas_v3 import FramingV3, RuleProposalV3
from . import parser_workbench as old
from . import parser_rule_versions_v4, parser_rule_versions_v5
from .parser_engine import valid_source_spans
from .parser_management import audit, parse_version_payload
from .parser_rule_engine_v4 import inspect_rule, parse_rule_bundle, validate_bundle
from .parser_versions import ParserVersionError, get_version

SCHEMA = "parser-workbench-v2"
FIELDS = old.FIELDS
canonical, digest = old.canonical, old.digest

NORMALIZATION_CONTRACT = {
    "schema_version": "payload-normalization-v1",
    "fields": [
        {"name": name, "label_ko": ko, "label_en": en, "type": typ, "description_ko": description}
        for name, ko, en, typ, description in (
            ("method", "메서드", "Method", "string", "원문에서 확인한 HTTP 메서드입니다."),
            ("uri", "요청 경로", "Request path", "string", "추출한 요청 경로입니다. 쿼리는 별도 필드로 보존합니다."),
            ("protocol", "HTTP 버전", "HTTP version", "string", "원문에 있는 HTTP 버전만 기록합니다."),
            ("headers", "헤더", "Headers", "pairs", "반복 헤더의 값과 이름별 순서를 보존합니다. 전체 순서는 원문에서 확인합니다."),
            ("query", "쿼리", "Query", "pairs", "반복되는 키와 값을 제거하지 않습니다."),
            ("body", "본문", "Body", "string", "추출한 본문과 실제 원문의 위치를 연결합니다."),
        )
    ],
    "states": [{"value": value, "label_ko": ko, "label_en": en} for value, ko, en in (
        ("extracted", "추출됨", "Extracted"), ("uncollected", "수집 대상 아님", "Not collected"),
        ("absent", "값 없음", "Absent"), ("unknown", "확인 필요", "Unknown"), ("failed", "추출 실패", "Failed"))],
    "scopes": [{"value": value, "label_ko": ko, "label_en": en, "required_fields": required}
        for value, ko, en, required in (
            ("http_request", "HTTP 요청", "HTTP request", ["method", "uri"]),
            ("http_partial", "HTTP 일부", "Partial HTTP", ["method", "uri"]),
            ("body_only", "본문 전용", "Body only", ["body"]))],
    "principles": [{"ko": ko, "en": en} for ko, en in (
        ("원본을 보존하고 없는 필드를 만들지 않습니다.", "Keep the original and never invent missing fields."),
        ("장비가 붙인 구분 표기와 끝 표시를 제안하고 확인한 로그 형식에만 적용합니다.",
         "Propose device-added separators and end markers; apply them only to confirmed log formats."),
        ("규칙과 정규화 기준은 버전 관리하며 운영 적용에는 별도 승인이 필요합니다.",
         "Rules and normalization are versioned; Production requires separate approval."))],
}
for _field in NORMALIZATION_CONTRACT["fields"]:
    _field["description_en"] = {
        "method": "The HTTP method observed in the original input.",
        "uri": "The observed request path; query values are kept separately.",
        "protocol": "An HTTP version is recorded only when present in the source.",
        "headers": "Repeated values and order within each header name are retained; the raw source preserves full ordering.",
        "query": "Repeated query keys and values are retained.",
        "body": "The extracted body is linked to its original source positions.",
    }[_field["name"]]
for _state in NORMALIZATION_CONTRACT["states"]:
    _state["description_ko"], _state["description_en"] = {
        "extracted": ("값과 원문 위치를 확인했습니다.", "A value and its original source positions were identified."),
        "uncollected": ("사람이 확인한 수집 범위에 이 필드가 포함되지 않습니다.",
                        "This field is outside the human-confirmed collection scope."),
        "absent": ("읽을 수 있는 수집 구간에 값이 없음을 확인했습니다.",
                   "The field is confirmed empty or absent in the recognized collected content."),
        "unknown": ("미수집인지 읽지 못한 것인지 아직 구분할 수 없습니다.",
                    "It is not yet known whether this field was collected or could not be read."),
        "failed": ("필드를 읽는 과정에서 형식을 처리하지 못했습니다.",
                   "A field-reading step could not process the observed format."),
    }[_state["value"]]
for _scope in NORMALIZATION_CONTRACT["scopes"]:
    _scope["description_ko"], _scope["description_en"] = {
        "http_request": ("요청 시작 줄과 경로를 읽습니다. 성공해도 원문 수집의 완전성을 보장하지는 않습니다.",
                         "Recognizes the request line and path; success does not prove capture completeness."),
        "http_partial": ("메서드와 경로가 확인되는 HTTP 일부를 읽습니다. 헤더만 있는 입력은 아직 지원하지 않습니다.",
                         "Reads partial HTTP with an observed method and path. Header-only input is not supported yet."),
        "body_only": ("본문만 수집한 형식임을 사람이 확인합니다. 없는 메서드와 경로를 만들지 않습니다.",
                      "A person confirms that only the body was captured. Missing methods and paths are never invented."),
    }[_scope["value"]]


def _reader():
    return parser_rule_versions_v5.read_any_rule_bundle


def _bundle_runtime(baseline):
    if baseline.engine_version in parser_rule_versions_v5.SUPPORTED_BASELINES:
        return parser_rule_versions_v5
    return parser_rule_versions_v4


def create_session(db, crypto, payload, actor):
    from ..models import ParserWorkbench
    from .parser_versions import ensure_parser_state
    from .test_runs import read_snapshot, write_lock

    source = payload.source.model_dump(exclude_none=True)
    dataset_version_id = source.get("dataset_version_id")
    if dataset_version_id:
        # Item revisions are immutable. Work on a consistent read snapshot
        # without blocking unrelated writers while decrypting or grouping logs.
        read_snapshot(db)
        improvement = _improvement_context(db, crypto, payload, actor, read_only=True)
        kind, cases, summary = old._source_cases(db, crypto, source, payload.max_cases, actor, audit_access=False)
        split = split_cases(cases, allow_authoring_only=payload.allow_authoring_only,
            excluded_holdout_family_ids=improvement["excluded_holdout_family_ids"] if improvement is not None else None)
        cases = old.freeze_dataset_cases(cases)
        db.rollback()

    write_lock(db)
    configuration = ensure_parser_state(db)
    if dataset_version_id:
        old.recheck_dataset_source(db, summary, cases)
        audit(db, actor, "read_dataset_for_parser", dataset_version_id, "validation_dataset_version")
        if improvement is not None:
            parent = old.check_edit_session(db, improvement["parent_session_id"], improvement["parent_revision"])
            audit(db, actor, "read_parser_improvement_source", parent.id, "parser_workbench")
    else:
        improvement = _improvement_context(db, crypto, payload, actor)
        kind, cases, summary = old._source_cases(db, crypto, source, payload.max_cases, actor)
        split = split_cases(cases, allow_authoring_only=payload.allow_authoring_only,
            excluded_holdout_family_ids=improvement["excluded_holdout_family_ids"] if improvement is not None else None)
    baseline_id = payload.baseline_version_id or configuration.active_version_id
    if improvement is not None:
        parent_baseline = improvement["baseline_version_id"]
        if payload.baseline_version_id is not None and payload.baseline_version_id != parent_baseline:
            raise ParserVersionError("parser_improvement_baseline_mismatch")
        baseline_id = parent_baseline
    baseline = get_version(db, baseline_id)
    frozen = {"schema_version": SCHEMA, "cases": cases, "source_summary": summary,
              "split_summary": split, "baseline_content_hash": baseline.content_hash,
              "independent_validation": "observed-http-v1"}
    if dataset_version_id:
        frozen["source_storage"] = old.DATASET_REFERENCE_STORAGE
    if improvement is not None:
        improvement["fresh_holdout_count"] = split["holdout_count"]
        improvement["fresh_holdout_family_count"] = len({case["family_id"] for case in cases if case["role"] == "holdout"})
        frozen["improvement_context"] = improvement
    state = {"groups": [], "groups_confirmed": False, "expectations": [], "validation": None,
             "unclassified_case_ids": [], "group_attempts": [], "preview": None}
    row = ParserWorkbench(name=payload.name or f"Parser {as_kst(utcnow()).strftime('%Y-%m-%d %H:%M')}",
        status="draft", revision=1, source_kind=kind, dataset_version_id=dataset_version_id,
        baseline_version_id=baseline.id, input_ciphertext=crypto.encrypt_text(canonical(frozen)),
        state_ciphertext=crypto.encrypt_text(canonical(state)), encryption_key_version=crypto.key_version,
        metadata_json={"selected_count": len(cases), **split, "workbench_version": 2,
                       "normalization_contract_version": NORMALIZATION_CONTRACT["schema_version"]}, created_by=actor)
    db.add(row)
    db.flush()
    audit(db, actor, "create_parser_workbench", row.id, "parser_workbench")
    if improvement is not None:
        audit(db, actor, "continue_parser_improvement", row.id, "parser_workbench")
    return row


def _improvement_context(db, crypto, payload, actor, *, read_only=False):
    identifier = getattr(payload, "improvement_from_session_id", None)
    revision = getattr(payload, "improvement_parent_revision", None)
    if identifier is None and revision is None:
        return None
    if identifier is None or revision is None:
        raise ParserVersionError("parser_improvement_source_invalid", 422)
    parent = (old.check_edit_session if read_only else old.edit_session)(db, identifier, revision)
    frozen, _ = old.documents(parent, crypto, load_payloads=False)
    if frozen.get("schema_version") != SCHEMA:
        raise ParserVersionError("parser_workbench_version_mismatch", 422)
    ancestors = (frozen.get("improvement_context") or {}).get("excluded_holdout_family_ids", [])
    reserved = set(ancestors)
    # A parent's hidden holdout may be revealed after this child is created.
    # Reserve every frozen parent family, not only what is visible right now,
    # to prevent cross-workbench validation leakage under concurrent review.
    reserved.update(case["family_id"] for case in frozen["cases"])
    # Never prune reservation history and re-label previously frozen input as
    # independent validation data in a later improvement descendant.
    if len(reserved) > old.MAX_CASES * 100:
        raise ParserVersionError("parser_improvement_history_limit", 422)
    if not read_only:
        audit(db, actor, "read_parser_improvement_source", parent.id, "parser_workbench")
    return {"parent_session_id": parent.id, "parent_revision": parent.revision, "parent_name": parent.name,
            "baseline_version_id": parent.candidate_version_id or parent.baseline_version_id,
            "excluded_holdout_family_ids": sorted(reserved), "excluded_family_count": len(reserved)}


def _family(raw, vendor):
    """Keep meaningful body text while collapsing deterministic capture noise.

    Exact duplicates and these normalization-equivalent inputs cannot cross the
    split. This is not a proof of independent operational model quality.
    """
    def text(value):
        value = value.replace("\\r\\n", "\n").replace("\\n", "\n").replace("\r\n", "\n")
        value = re.sub(r"\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b", "UUID", value, flags=re.I)
        value = re.sub(r"\b\d{4}-\d{2}-\d{2}[T ][0-9:.+Z-]+", "TIMESTAMP", value)
        value = re.sub(r"\d+", "N", value)
        return re.sub(r"\s+", " ", value).strip()

    budget = [0]
    def shape(value, depth=0):
        budget[0] += 1
        if depth > 32 or budget[0] > 8192:
            raise ParserVersionError("parser_source_structure_limit", 422)
        if isinstance(value, dict):
            return {key: shape(item, depth + 1) for key, item in sorted(value.items())}
        if isinstance(value, list):
            return [shape(item, depth + 1) for item in value]
        if isinstance(value, str):
            if re.match(r"^[A-Z]+\s+(?:/|https?://|\*)", value):
                return {"http_family": old._family(value, vendor)}
            return text(value)
        if isinstance(value, (float, int)) and not isinstance(value, bool):
            return "NUMBER"
        return value
    if re.match(r"^[A-Z]+\s+(?:/|https?://|\*)", raw):
        return old._family(raw, vendor)
    try:
        value = json.loads(raw)
    except (ValueError, RecursionError):
        value = raw
    return digest({"vendor": vendor.strip().casefold(), "body_template": shape(value)})


def split_cases(cases, *, excluded_holdout_family_ids=None, allow_authoring_only=False):
    families = {}
    for case in cases:
        case["family_id"] = _family(case["raw_payload"], case["waf_vendor"])
        families.setdefault(case["family_id"], []).append(case)
    keys = sorted(set(families) - set(excluded_holdout_family_ids or []))
    if excluded_holdout_family_ids is not None and not keys:
        raise ParserVersionError("parser_improvement_fresh_holdout_required", 422)
    authoring_only = len(families) == 1 and allow_authoring_only and excluded_holdout_family_ids is None
    if len(families) < 2 and not authoring_only:
        raise ParserVersionError("parser_split_requires_distinct_families", 422)
    holdout = set() if authoring_only else set(keys[::3])
    for case in cases:
        case["role"] = "holdout" if case["family_id"] in holdout else "authoring"
    return {"authoring_count": sum(c["role"] == "authoring" for c in cases),
        "holdout_count": sum(c["role"] == "holdout" for c in cases), "family_count": len(families),
        "internal_only_count": sum(c["internal_only"] for c in cases),
        "strategy": "authoring-only-v1" if authoring_only else "payload-family-v2",
        "limitations": ["template_split_is_not_independent_quality_proof"]}


def _confirmation(group):
    value = group.get("format_confirmation") or {"scope": False, "framing": False}
    if set(value) != {"scope", "framing"} or any(type(v) is not bool for v in value.values()):
        raise ParserVersionError("parser_format_confirmation_invalid", 422)
    return dict(value)


def validate_groups(groups, cases, unclassified=None):
    """Every authoring case is either assigned once or explicitly unclassified."""
    expected = {c["case_id"]: c for c in cases if c["role"] == "authoring"}
    unknown = unclassified or []
    if len(unknown) != len(set(unknown)) or not set(unknown) <= set(expected):
        raise ParserVersionError("parser_group_membership_invalid", 422)
    if len(groups) > old.MAX_GROUPS:
        raise ParserVersionError("parser_groups_invalid", 422)
    seen, identifiers, result = set(unknown), set(), []
    for raw in groups:
        group = deepcopy(raw)
        gid, members, vendor = group["group_id"], group["case_ids"], group["waf_vendor"]
        if gid in identifiers or not members or len(members) != len(set(members)):
            raise ParserVersionError("parser_groups_invalid", 422)
        identifiers.add(gid)
        for identifier in members:
            case = expected.get(identifier)
            if case is None or identifier in seen or case["waf_vendor"].strip().casefold() != vendor.strip().casefold():
                raise ParserVersionError("parser_group_membership_invalid", 422)
            seen.add(identifier)
        group["format_confirmation"] = _confirmation(group)
        if group.get("framing") is not None:
            group["framing"] = TypeAdapter(FramingV3).validate_python(group["framing"]).model_dump(mode="json")
        if group.get("rule") is not None:
            rule = TypeAdapter(RuleProposalV2 | RuleProposalV3).validate_python(group["rule"]).model_dump(mode="json")
            group["rule"] = rule
            # Confirmation belongs to this exact scope/framing declaration,
            # never to a later model change or a differently edited proposal.
            if group.get("content_scope") not in (None, rule["content_scope"]):
                group["format_confirmation"]["scope"] = False
            if group.get("framing") not in (None, rule["framing"]):
                group["format_confirmation"]["framing"] = False
            group["content_scope"], group["framing"] = rule["content_scope"], rule["framing"]
            validate_bundle(_bundle([{**group, "rule_id": group.get("rule_id", gid)}], validate=False))
        result.append(group)
    if seen != set(expected):
        raise ParserVersionError("parser_group_partition_required", 422)
    return result


def _bundle(groups, *, validate=True):
    result = {"schema_version": "vendor-parser-bundle-v3", "selection_policy_version": "vendor-rule-selection-v3",
        "rules": [{"rule_id": g.get("rule_id", g["group_id"]), "rule_version": g.get("rule_version", 1),
            "waf_vendor": g["waf_vendor"], "name": g["name"], "definition": g["rule"],
            "format_confirmation": _confirmation(g)} for g in groups if g.get("rule")]}
    return validate_bundle(result) if validate else result


def _selected_groups(state):
    """An omitted selection retains the historical all-format contract.

    Explicit choices are kept in the encrypted revision, not inferred from a
    successful subset of a failed rule's samples.
    """
    groups = state.get("groups", [])
    identifiers = state.get("selected_group_ids")
    if identifiers is None:
        return groups
    if (not isinstance(identifiers, list) or not identifiers
            or any(not isinstance(identifier, str) for identifier in identifiers)
            or len(identifiers) != len(set(identifiers))
            or not set(identifiers) <= {group["group_id"] for group in groups}):
        raise ParserVersionError("parser_rule_selection_invalid", 422)
    chosen = set(identifiers)
    return [group for group in groups if group["group_id"] in chosen]


def selection_summary(state):
    identifiers = state.get("selected_group_ids")
    total = len(state.get("groups", []))
    selected = total if identifiers is None else len(identifiers)
    return {"explicit": identifiers is not None, "selected_count": selected,
            "excluded_count": max(0, total - selected)}


def generation_summary(state):
    groups = state.get("groups", [])
    prepared = sum(bool(group.get("rule")) and group.get("generation_status") != "failed" for group in groups)
    failed = sum(group.get("generation_status") == "failed" for group in groups)
    pending = len(groups) - prepared - failed
    outcome = ("all" if groups and prepared == len(groups) else "partial" if prepared
               else "none" if failed else "pending")
    return {"prepared": prepared, "failed": failed, "pending": pending,
            "total": len(groups), "outcome": outcome}


def _selection_hash(state):
    identifiers = state.get("selected_group_ids")
    return digest(None if identifiers is None else sorted(identifiers))


def select_rules(db, crypto, identifier, payload, actor):
    row = old.edit_session(db, identifier, payload.expected_revision)
    _, state = old.documents(row, crypto, load_payloads=False)
    if state.get("rules_locked"):
        raise ParserVersionError("parser_holdout_rules_locked")
    proposed = {**state, "selected_group_ids": list(payload.selected_group_ids)}
    groups = _selected_groups(proposed)
    if not state.get("groups_confirmed") or any(
            not group.get("rule") or group.get("generation_status") == "failed" for group in groups):
        raise ParserVersionError("parser_generated_rules_required")
    # Store canonical group order. Reordering checkboxes is not a mutation.
    identifiers = [group["group_id"] for group in groups]
    if state.get("selected_group_ids") == identifiers:
        return row
    state.update(selected_group_ids=identifiers, validation=None, preview=None, inspection_cache=None)
    old.store_state(row, crypto, state, status="generated")
    row.metadata_json = {**row.metadata_json, "validation_ready": False}
    audit(db, actor, "select_parser_rules", row.id, "parser_workbench")
    return row


def _preserve_group_generation(group, prior):
    """Keep server-owned progress only for the same reviewed declaration.

    A rejected proposal may be omitted by the edit form because it is not an
    eligible rule. Keep that proposal as rejected, never as a prepared draft.
    """
    if not prior or any(group.get(key) != prior.get(key) for key in (
            "case_ids", "waf_vendor", "target_rule_id", "content_scope", "framing", "format_confirmation")):
        return
    if group.get("rule") != prior.get("rule"):
        if group.get("rule") is not None or prior.get("generation_status") != "failed":
            return
        # Only a previously rejected proposal can be retained when omitted.
        # Its schema and current immutable bundle contract still must be valid.
        rule = prior.get("rule")
        if rule is not None:
            TypeAdapter(RuleProposalV2 | RuleProposalV3).validate_python(rule)
            validate_bundle(_bundle([{**group, "rule": rule}], validate=False))
            group["rule"] = deepcopy(rule)
    for key in ("generation_status", "generation_notes", "generation_error"):
        if key in prior:
            group[key] = deepcopy(prior[key])


def confirm_groups(db, crypto, identifier, payload, actor):
    row = old.edit_session(db, identifier, payload.expected_revision)
    frozen, state = old.documents(row, crypto, load_payloads=False)
    if state.get("rules_locked"):
        raise ParserVersionError("parser_holdout_rules_locked")
    # A user can create a format manually; no model call is required.
    groups = validate_groups([g.model_dump(mode="json", exclude_none=True) for g in payload.groups],
                             frozen["cases"], payload.unclassified_case_ids)
    baseline = get_version(db, row.baseline_version_id)
    previous = _reader()(baseline, crypto)
    old_rules = {r["rule_id"]: r for r in (previous or {}).get("rules", [])}
    prior_groups = {g["group_id"]: g for g in state.get("groups", [])}
    targets = set()
    for group in groups:
        target = group.get("target_rule_id")
        if target:
            prior = old_rules.get(target)
            if prior is None or prior["waf_vendor"].strip().casefold() != group["waf_vendor"].strip().casefold() or target in targets:
                raise ParserVersionError("parser_rule_target_invalid", 422)
            targets.add(target)
            group["rule_id"], group["rule_version"] = target, prior["rule_version"] + 1
        else:
            group["rule_id"], group["rule_version"] = str(uuid.uuid5(uuid.UUID(row.id), group["group_id"])), 1
        prior = prior_groups.get(group["group_id"])
        if prior and (prior.get("case_ids") != group["case_ids"] or prior.get("waf_vendor") != group["waf_vendor"]):
            group["format_confirmation"] = {"scope": False, "framing": False}
        _preserve_group_generation(group, prior)
    state.update(groups=groups, unclassified_case_ids=list(payload.unclassified_case_ids), groups_confirmed=True,
        groups_confirmed_by=actor, groups_confirmed_at=utcnow().isoformat(), validation=None, preview=None, inspection_cache=None)
    if "groups_confirmation_source" in state:
        state["groups_confirmation_source"] = "human"
    if (state.get("selected_group_ids") is not None
            and not set(state["selected_group_ids"]) <= {group["group_id"] for group in groups}):
        # Removing/renaming a format requires a fresh explicit selection before
        # a partial candidate can be reviewed; never keep dangling rule IDs.
        state["selected_group_ids"] = None
    old.store_state(row, crypto, state, status="generated" if groups and all(
        g.get("rule") and g.get("generation_status") != "failed" for g in groups) else "groups_confirmed")
    audit(db, actor, "confirm_parser_groups", row.id, "parser_workbench")
    return row


def confirm_group(db, crypto, identifier, group_id, payload, actor):
    """Review this revision's exact declaration without replacing other groups.

    Inline review is a human action, not a model proposal or an extraction
    answer. Rule edits and membership changes still use their existing paths.
    """
    row = old.edit_session(db, identifier, payload.expected_revision)
    _, state = old.documents(row, crypto, load_payloads=False)
    if state.get("rules_locked"):
        raise ParserVersionError("parser_holdout_rules_locked")
    group = next((item for item in state.get("groups", []) if item["group_id"] == group_id), None)
    if group is None:
        raise ParserVersionError("parser_group_not_found", 404)
    if (not state.get("groups_confirmed") or not group.get("rule")
            or group.get("generation_status") == "failed"):
        raise ParserVersionError("parser_generated_rules_required")
    confirmation = _confirmation({"format_confirmation": {
        "scope": payload.scope, "framing": payload.framing}})
    # Validate the current saved declaration rather than trusting any rule or
    # scope submitted by the caller. Historical engines are not rewritten.
    TypeAdapter(RuleProposalV2 | RuleProposalV3).validate_python(group["rule"])
    reviewed = {**group, "format_confirmation": confirmation}
    _bundle([reviewed])
    if _confirmation(group) == confirmation:
        return row
    group["format_confirmation"] = confirmation
    state.update(validation=None, preview=None, inspection_cache=None)
    old.store_state(row, crypto, state)
    row.metadata_json = {**row.metadata_json, "validation_ready": False}
    audit(db, actor, "confirm_parser_group", row.id, "parser_workbench")
    return row


def candidate_bundle(state, baseline, crypto):
    groups = _selected_groups(state)
    incoming = _bundle(groups)
    previous = _reader()(baseline, crypto)
    if previous:
        rules = {r["rule_id"]: r for r in previous["rules"]}
        targets = {g.get("target_rule_id") for g in groups if g.get("target_rule_id")}
        for rule in incoming["rules"]:
            prior = rules.get(rule["rule_id"])
            if prior and prior != rule and (rule["rule_id"] not in targets
                    or prior["waf_vendor"].strip().casefold() != rule["waf_vendor"].strip().casefold()
                    or rule["rule_version"] != prior["rule_version"] + 1):
                raise ParserVersionError("parser_rule_revision_conflict")
            rules[rule["rule_id"]] = rule
        incoming["rules"] = list(rules.values())
    return validate_bundle(incoming)


def _parse_candidate(raw, bundle, baseline, crypto, vendor):
    runtime = _bundle_runtime(baseline)
    if runtime is parser_rule_versions_v5:
        return runtime.parse_candidate(raw, bundle, baseline, crypto, waf_vendor=vendor)
    fallback = runtime.baseline_document(baseline, crypto)["fallback"]
    document = {"schema_version": runtime.DOCUMENT_VERSION, "bundle": bundle, "fallback": fallback}
    snapshot = runtime.RuntimeRuleSnapshot({"options": {"definition_hash": digest(document)}}, document)
    return runtime.apply_rule_snapshot(raw, snapshot, waf_vendor=vendor)


def _fields(parsed):
    supplied = parsed.get("normalization", {}).get("field_states", {})
    result = {}
    for field in FIELDS:
        status = supplied.get("request_target" if field == "uri" else field)
        if isinstance(status, dict):
            status = status.get("state")
        status = {"not_collected": "uncollected", "needs_confirmation": "unknown", "extraction_failed": "failed"}.get(status, status)
        value = old.field_value(parsed, field)
        result[field] = status if status in {"extracted", "uncollected", "absent", "unknown", "failed"} else (
            "extracted" if value not in (None, "", []) else "unknown")
    return result


def _compare_fields(parsed, expectations):
    comparisons = old._compare_fields(parsed, expectations)
    for item in comparisons:
        if item["field"] == "uri" and parsed.get("raw_source_spans", {}).get("path"):
            item["source_spans"] = [{"start": start, "end": end} for start, end in parsed["raw_source_spans"]["path"]]
        if item["expected"]["state"] == "uncollected":
            item["status"] = "match" if _fields(parsed)[item["field"]] == "uncollected" else "mismatch"
        elif item["expected"]["state"] == "absent":
            item["status"] = "match" if _fields(parsed)[item["field"]] == "absent" else "mismatch"
    return comparisons


def save_expectations(db, crypto, identifier, payload, actor):
    row = old.edit_session(db, identifier, payload.expected_revision)
    frozen, state = old.documents(row, crypto, load_payloads=False)
    cached_items = deepcopy((state.get("validation") or {}).get("items") or
                            (state.get("preview") or {}).get("items") or state.get("inspection_cache") or [])
    visible = {c["case_id"] for c in frozen["cases"] if c["role"] == "authoring" or state.get("rules_locked")}
    for item in payload.items:
        if item.case_id not in visible:
            raise ParserVersionError("parser_holdout_hidden", 422)
        for field, expected in item.fields.items():
            if expected.state == "uncollected":
                group = next((g for g in state.get("groups", []) if item.case_id in g["case_ids"]), None)
                # Holdout group is unknown until a qualified selection exists.
                if group is None and state.get("rules_locked"):
                    parsed = next((i.get("candidate", {}) for i in (state.get("validation") or {}).get("items", [])
                                   if i["case_id"] == item.case_id), {})
                    permitted = _fields(parsed).get(field) == "uncollected"
                else:
                    rule = (group or {}).get("rule") or {}
                    permitted = (field != "body" and rule.get("content_scope") == "body_only"
                                 and _confirmation(group or {})["scope"] is True)
                if not permitted:
                    raise ParserVersionError("parser_uncollected_not_confirmed", 422)
    result = old.save_expectations(db, crypto, identifier, payload, actor)
    updated = old._decrypt(crypto, result.state_ciphertext)
    updated["preview"] = None
    expected = {i["case_id"]: i["fields"] for i in updated.get("expectations", [])}
    for item in cached_items:
        item["comparisons"] = _compare_fields(item.get("candidate", {}), expected.get(item["case_id"], {}))
        if not item.get("valid_source_spans"):
            for comparison in item["comparisons"]:
                comparison["source_spans"] = []
        item["approval_current"] = False
    updated["inspection_cache"] = cached_items
    # Avoid a second revision increment for one atomic mutation.
    text = canonical(updated)
    if len(text.encode("utf-8")) > old.MAX_STATE_BYTES:
        raise ParserVersionError("parser_workbench_state_size_limit", 413)
    result.state_ciphertext = crypto.encrypt_text(text)
    return result


def _case_preview(case, bundle, baseline, crypto, expectations, groups):
    raw, vendor = case["raw_payload"], case["waf_vendor"]
    before = parse_version_payload(raw, baseline, crypto, waf_vendor=vendor)
    after = _parse_candidate(raw, bundle, baseline, crypto, vendor)
    selection = after.get("capture_selection") or {}
    selected = selection.get("rule_id") or selection.get("selected_rule_id")
    proposed = [g["rule_id"] for g in groups if case["case_id"] in g["case_ids"]]
    diagnostics = [inspect_rule(raw, rule, waf_vendor=vendor) for rule in bundle["rules"]
                   if rule["waf_vendor"].strip().casefold() == vendor.strip().casefold()]
    # Do not duplicate a long body once per vendor rule. Keep full draft values
    # only for this sample's proposed rule and the actual selected rule; all
    # other rules retain complete match/extraction/recognition/source codes.
    for diagnostic in diagnostics:
        if diagnostic["rule_id"] not in {*proposed, selected}:
            diagnostic["parsed"] = None
    valid = valid_source_spans(raw, after)
    comparisons = _compare_fields(after, expectations)
    if not valid:
        for field in comparisons:
            field["source_spans"] = []
    qualified = {r["rule_id"] for r in selection.get("candidates", []) if r.get("reason_code") == "parser_rule_qualified"}
    return {"case_id": case["case_id"], "baseline": before, "candidate": after,
        "proposed_rule_ids": proposed,
        "selected_rule_id": selected,
        "rule_diagnostics": diagnostics, "field_states": _fields(after), "comparisons": comparisons,
        "group_ids": [g["group_id"] for g in groups if g["rule_id"] in qualified] if selection.get("status") in {"matched", "equivalent"} else [],
        "valid_source_spans": valid, "changed_fields": [f for f in FIELDS if before.get(f) != after.get(f)]}


def preview_session(db, crypto, identifier, payload, actor):
    from .parser_workbench_progress import progress_for_job

    row = old.edit_session(db, identifier, payload.expected_revision)
    frozen, state = old.documents(row, crypto, load_payloads=False)
    if state.get("rules_locked"):
        raise ParserVersionError("parser_holdout_rules_locked")
    groups = [g for g in _selected_groups(state) if g.get("rule")]
    if not groups:
        raise ParserVersionError("parser_generated_rules_required")
    latest = db.scalar(select(ParserWorkbenchJob).where(ParserWorkbenchJob.workbench_id == row.id)
        .order_by(ParserWorkbenchJob.created_at.desc(), ParserWorkbenchJob.id.desc()).limit(1))
    preserve_progress = bool(latest and latest.status in {"completed", "failed"} and progress_for_job(
        latest, crypto, current_revision=row.revision,
        authoring_case_ids={case["case_id"] for case in frozen["cases"] if case["role"] == "authoring"}))
    # A preview records a derived inspection only. Carry the last generation
    # view across this one mutation, never across a rule/selection/source edit.
    before = ((row.input_ciphertext, row.baseline_version_id,
        digest(state.get("groups", [])), digest(state.get("selected_group_ids")),
        digest(state.get("expectations", []))) if preserve_progress else None)
    baseline = get_version(db, row.baseline_version_id)
    bundle = candidate_bundle({**state, "groups": groups}, baseline, crypto)
    expectations = {i["case_id"]: i["fields"] for i in state.get("expectations", [])}
    samples = old.materialize_cases(row, crypto, frozen, [c for c in frozen["cases"] if c["role"] == "authoring"])
    items = [_case_preview(c, bundle, baseline, crypto, expectations.get(c["case_id"], {}), groups) for c in samples]
    state["preview"] = {"items": items, "authoring_only": True, "bundle_hash": digest(bundle),
        "created_by": actor, "created_at": utcnow().isoformat()}
    state["inspection_cache"] = None
    old.store_state(row, crypto, state)
    if preserve_progress and before == (row.input_ciphertext, row.baseline_version_id,
            digest(state.get("groups", [])), digest(state.get("selected_group_ids")),
            digest(state.get("expectations", []))):
        latest.metadata_json = {**latest.metadata_json, "progress_view_revision": row.revision}
    audit(db, actor, "preview_parser_authoring", row.id, "parser_workbench")
    return row


def _ready_rules(state):
    groups = _selected_groups(state)
    return (state.get("groups_confirmed") and groups
            and (state.get("selected_group_ids") is not None or not state.get("unclassified_case_ids"))
            and all(g.get("rule") and g.get("generation_status") != "failed" for g in groups))


def _validate_cases(row, crypto, frozen, state, baseline, *, authoring_only=False):
    from .parser_independent_validation import check_observed_http

    if not _ready_rules(state):
        raise ParserVersionError("parser_generated_rules_required")
    if baseline.content_hash != frozen["baseline_content_hash"]:
        raise ParserVersionError("parser_baseline_changed")
    groups = _selected_groups(state)
    explicit_selection = state.get("selected_group_ids") is not None
    bundle = candidate_bundle(state, baseline, crypto)
    incoming_rules = _bundle(groups)["rules"]
    confirmations = all(not inspect_rule("", r, waf_vendor=r["waf_vendor"])["confirmation_required"] for r in incoming_rules)
    if not confirmations:
        raise ParserVersionError("parser_format_confirmation_required", 422)
    expectations = {i["case_id"]: i["fields"] for i in state.get("expectations", [])}
    items, all_fields, roles = [], [], {"authoring": [], "holdout": []}
    covered = {"authoring": set(), "holdout": set()}
    selected_fields, selected_roles = [], {"authoring": [], "holdout": []}
    excluded_cases = unimproved_cases = unexpected_matches = 0
    regressions = source_errors = authoring_unqualified = cross_checks = cross_matches = 0
    independent_checked = independent_mismatches = independent_unreviewed = 0
    independent_validation = frozen.get("independent_validation") == "observed-http-v1"
    required = {g["rule_id"]: g["rule"] for g in groups}
    samples = [case for case in frozen["cases"] if not authoring_only or case["role"] == "authoring"]
    for case in old.materialize_cases(row, crypto, frozen, samples):
        fields_expected = expectations.get(case["case_id"], {})
        item = _case_preview(case, bundle, baseline, crypto, fields_expected, groups)
        items.append(item)
        fields = item["comparisons"]
        before = {i["field"]: i for i in _compare_fields(item["baseline"], fields_expected)}
        regressions += sum(i["status"] == "mismatch" and before[i["field"]]["status"] == "match" for i in fields)
        source_errors += not item["valid_source_spans"]
        own = {g["group_id"] for g in groups if case["case_id"] in g["case_ids"]}
        selected_scope = bool(own) if case["role"] == "authoring" else bool(item["group_ids"])
        # With no explicit selection, historical all-format validation remains
        # strict over every expected field, including unmatched holdout cases.
        selected_scope = selected_scope or not explicit_selection
        item["validation_scope"] = "selected" if selected_scope else "baseline_preserved"
        if selected_scope:
            selected_fields.extend(fields)
            selected_roles[case["role"]].extend(fields)
            if independent_validation:
                reviewed_fields = {field["field"] for field in fields
                    if field["status"] == "match" and field["expected"]["state"] == "present"}
                checks = check_observed_http(case["raw_payload"], item["candidate"], old.field_value)
                item["independent_checks"] = [{**check, "reviewed": check["field"] in reviewed_fields} for check in checks]
                for check in item["independent_checks"]:
                    independent_checked += 1
                    if check["status"] == "mismatch":
                        independent_mismatches += 1
                        independent_unreviewed += not check["reviewed"]
        else:
            excluded_cases += 1
            unchanged = all(old.field_value(item["baseline"], field) == old.field_value(item["candidate"], field)
                            for field in FIELDS)
            unimproved_cases += unchanged
        if case["role"] == "authoring":
            if own or not explicit_selection:
                authoring_unqualified += not bool(own & set(item["group_ids"]))
        own_group = next((g["group_id"] for g in state["groups"] if case["case_id"] in g["case_ids"]), None)
        outside_matches = False
        for group in groups:
            if group["group_id"] == own_group or group["waf_vendor"].strip().casefold() != case["waf_vendor"].strip().casefold():
                continue
            cross = parse_rule_bundle(case["raw_payload"], _bundle([group]), waf_vendor=case["waf_vendor"])
            cross_checks += 1
            matched = cross.get("capture_selection", {}).get("status") in {"matched", "equivalent"}
            cross_matches += matched
            outside_matches = outside_matches or matched
        if explicit_selection and case["role"] == "authoring" and not own:
            # These cases belong to an excluded or unclassified format. Check
            # isolated rules too, so ambiguity cannot hide an overbroad match.
            # Unlabelled holdout membership is never guessed from raw payload.
            unexpected_matches += outside_matches
        all_fields.extend(fields)
        roles[case["role"]].extend(fields)
        selection = item["candidate"].get("capture_selection", {})
        if not item["valid_source_spans"] or selection.get("status") not in {"matched", "equivalent"}:
            continue
        actual_qualified = {r["rule_id"] for r in selection.get("candidates", []) if r.get("reason_code") == "parser_rule_qualified"}
        reviewed = {i["field"] for i in fields if i["status"] == "match" and i["expected"]["state"] == "present"}
        if case["role"] == "authoring":
            actual_qualified.intersection_update(g["rule_id"] for g in groups if g["group_id"] in own)
            reviewed.intersection_update(i["field"] for i in fields if any(
                span["end"] > span["start"] for span in i["source_spans"]))
        for diag in item["rule_diagnostics"]:
            rid = diag["rule_id"]
            if rid not in required or rid not in actual_qualified or not diag.get("runtime_eligible"):
                continue
            needed = {"body"} if required[rid]["content_scope"] == "body_only" else {"method", "uri"}
            if needed <= reviewed:
                covered[case["role"]].add(rid)
    edge_raw = ("", "not an HTTP request", "GET /edge HTTP/1.1\r\nHost: example.invalid\r\n\r\n",
        '{"request":null}', 'prefix GET /fake HTTP/1.1', '{"request":"one","request":"two"}',
        '{"message":"literal /@/ remains"}', "arbitrary /@/ middle /@/ content")
    vendors = {g["waf_vendor"] for g in state["groups"]}
    edge_failures = sum(not valid_source_spans(raw, _parse_candidate(raw, bundle, baseline, crypto, v))
                        for raw in edge_raw for v in vendors)
    summary = {"completed": True, **old._counts(all_fields), **{role: old._counts(fs) for role, fs in roles.items()},
        "regression_count": regressions, "source_error_count": source_errors, "negative_format_checks": cross_checks,
        "negative_format_matches": cross_matches, "edge_case_count": len(edge_raw) * len(vendors), "edge_case_failures": edge_failures,
        "baseline_content_hash": baseline.content_hash, "bundle_hash": digest(bundle), "human_confirmed_fields_only": True,
        "holdout_rule_count": len(covered["holdout"]), "required_rule_count": len(required),
        "minimum_holdout_fields_confirmed": set(required) <= covered["holdout"],
        "format_confirmations_complete": confirmations, "authoring_unqualified_count": authoring_unqualified,
        "expectations_amended_after_validation": bool(state.get("expectation_amendments"))}
    selected_counts = old._counts(selected_fields)
    summary.update(**{f"selected_{key}": value for key, value in selected_counts.items()},
        selected_authoring=old._counts(selected_roles["authoring"]),
        selected_holdout=old._counts(selected_roles["holdout"]),
        selected_group_ids=state.get("selected_group_ids"), selection_hash=_selection_hash(state),
        excluded_case_count=excluded_cases, unimproved_case_count=unimproved_cases,
        unexpected_selected_match_count=unexpected_matches)
    if independent_validation:
        summary.update(independent_checked_count=independent_checked, independent_mismatches=independent_mismatches,
            independent_unreviewed_mismatches=independent_unreviewed)
    checks_pass = _validation_checks_pass(summary)
    summary["ready"] = bool(not authoring_only and selected_counts["field_total"] and summary["selected_holdout"]["field_total"]
        and summary["minimum_holdout_fields_confirmed"] and checks_pass)
    summary["authoring_ready"] = bool(set(required) <= covered["authoring"]
        and summary["selected_authoring"]["field_total"] and checks_pass)
    return bundle, items, summary


def _validation_checks_pass(summary):
    return not any(summary.get(field) for field in (
        "selected_field_mismatches", "regression_count", "source_error_count", "edge_case_failures",
        "authoring_unqualified_count", "unexpected_selected_match_count", "independent_unreviewed_mismatches"))


def validate_session(db, crypto, identifier, payload, actor):
    row = old.edit_session(db, identifier, payload.expected_revision)
    frozen, state = old.documents(row, crypto, load_payloads=False)
    if not any(case["role"] == "holdout" for case in frozen["cases"]):
        raise ParserVersionError("parser_workbench_holdout_unavailable", 422)
    baseline = get_version(db, row.baseline_version_id)
    bundle, items, summary = _validate_cases(row, crypto, frozen, state, baseline)
    state["validation"] = {"summary": summary, "items": items, "bundle": bundle,
        "expectations_hash": digest(state.get("expectations", [])), "selection_hash": _selection_hash(state),
        "validated_by": actor, "validated_at": utcnow().isoformat()}
    state["rules_locked"] = True
    state["preview"] = None
    state["inspection_cache"] = None
    old.store_state(row, crypto, state, status="validated")
    row.metadata_json = {**row.metadata_json, "validation_ready": summary["ready"], "confirmed_field_count": summary["field_total"]}
    audit(db, actor, "validate_parser_workbench", row.id, "parser_workbench")
    return row


def _authoring_review_hash(frozen, state):
    authoring = {case["case_id"] for case in frozen["cases"] if case["role"] == "authoring"}
    expectations = {item["case_id"]: item["fields"] for item in state.get("expectations", [])
                    if item["case_id"] in authoring}
    return digest([state["groups"], _selection_hash(state), expectations])


def _saved_authoring_version(state, baseline, candidate, bundle_hash):
    record = state.get("authoring_save") or {}
    return bool(candidate and record.get("candidate_version_id") == candidate.id
        and record.get("candidate_content_hash") == candidate.content_hash
        and candidate.parent_id == baseline.id and record.get("baseline_content_hash") == baseline.content_hash
        and bundle_hash is not None and record.get("bundle_hash") == bundle_hash)


def _save_authoring_candidate(db, crypto, row, frozen, state, baseline, payload, actor):
    from .parser_workflow import validation_is_current

    if row.metadata_json.get("validation_ready") is True and row.metadata_json.get("review_revision") == row.revision:
        raise ParserVersionError("parser_workbench_validation_required")
    bundle, items, summary = _validate_cases(row, crypto, frozen, state, baseline, authoring_only=True)
    # Do not set aside an actual mismatch already found against this exact
    # rule and reference set. Missing independent coverage only gates promotion.
    if not _validation_checks_pass(summary) or (
            validation_is_current(state, frozen, baseline.content_hash, summary["bundle_hash"])
            and not _validation_checks_pass(state["validation"]["summary"])):
        raise ParserVersionError("parser_workbench_authoring_checks_failed")
    if not summary["authoring_ready"]:
        raise ParserVersionError("parser_workbench_authoring_review_required")
    existing = db.get(ParserVersion, row.candidate_version_id) if row.candidate_version_id else None
    version = (existing if _saved_authoring_version(state, baseline, existing, summary["bundle_hash"])
            and existing.name == payload.name else _bundle_runtime(baseline).create_rule_bundle_version(
                db, crypto, bundle, name=payload.name, parent_id=baseline.id, actor=actor))
    row.candidate_version_id = version.id
    state["authoring_save"] = {"candidate_version_id": version.id, "candidate_content_hash": version.content_hash,
        "baseline_content_hash": baseline.content_hash, "bundle_hash": summary["bundle_hash"],
        "review_hash": _authoring_review_hash(frozen, state)}
    if not state.get("rules_locked"):
        state["inspection_cache"] = items
        state["preview"] = None
    old.store_state(row, crypto, state, status="saved")
    row.metadata_json = {**row.metadata_json, "candidate_content_hash": version.content_hash,
        "baseline_content_hash": baseline.content_hash, "validation_ready": False, "review_revision": row.revision,
        "confirmed_field_count": summary["selected_authoring"]["field_total"]}
    audit(db, actor, "save_parser_workbench_authoring_candidate", row.id, "parser_workbench")
    return row


def save_candidate(db, crypto, identifier, payload, actor):
    row = old.edit_session(db, identifier, payload.expected_revision)
    frozen, state = old.documents(row, crypto, load_payloads=False)
    validation = state.get("validation") or {}
    summary = validation.get("summary") or {}
    baseline = get_version(db, row.baseline_version_id)
    if payload.parent_id and payload.parent_id != baseline.id:
        raise ParserVersionError("parser_workbench_parent_mismatch")
    if getattr(payload, "review_scope", "independent") == "authoring":
        return _save_authoring_candidate(db, crypto, row, frozen, state, baseline, payload, actor)
    if (not summary.get("ready") or not _ready_rules(state)
            or (frozen.get("independent_validation") == "observed-http-v1"
                and summary.get("independent_unreviewed_mismatches") != 0)
            or frozen.get("baseline_content_hash") != baseline.content_hash
            or summary.get("baseline_content_hash") != baseline.content_hash
            or validation.get("expectations_hash") != digest(state.get("expectations", []))
            or (state.get("selected_group_ids") is not None
                and (validation.get("selection_hash") != _selection_hash(state)
                     or summary.get("selection_hash") != _selection_hash(state)))
            or summary.get("bundle_hash") != digest(validation.get("bundle"))
            or summary.get("bundle_hash") != digest(candidate_bundle(state, baseline, crypto))):
        raise ParserVersionError("parser_workbench_validation_required")
    existing = db.get(ParserVersion, row.candidate_version_id) if row.candidate_version_id else None
    version = (existing if _saved_authoring_version(state, baseline, existing, summary["bundle_hash"])
            and existing.name == payload.name else _bundle_runtime(baseline).create_rule_bundle_version(
                db, crypto, validation["bundle"], name=payload.name, parent_id=baseline.id, actor=actor))
    row.candidate_version_id = version.id
    state["validation"]["summary"]["candidate_content_hash"] = version.content_hash
    old.store_state(row, crypto, state, status="saved")
    row.metadata_json = {**row.metadata_json, "candidate_content_hash": version.content_hash,
        "baseline_content_hash": baseline.content_hash, "validation_ready": True, "review_revision": row.revision}
    audit(db, actor, "save_parser_workbench_candidate", row.id, "parser_workbench")
    return row


def _case_comparisons(state):
    return {item["case_id"]: item for items in (state.get("inspection_cache") or [],
            (state.get("preview") or {}).get("items", []), (state.get("validation") or {}).get("items", []))
            for item in items}


def _holds_case(case, state):
    return case["role"] == "holdout" and not state.get("rules_locked")


def _full_case(case, comparison, baseline, crypto):
    item = {key: case[key] for key in (*old.CASE_METADATA_FIELDS, "raw_payload")}
    item.update(comparison)
    if "baseline" not in item:
        item["baseline"] = parse_version_payload(case["raw_payload"], baseline, crypto, waf_vendor=case["waf_vendor"])
    return item


def _summary_case(case, state, comparison, memberships):
    item = {key: case[key] for key in old.CASE_METADATA_FIELDS}
    if _holds_case(case, state):
        return {**item, "heldout_hidden": True, "group_ids": [], "validation_scope": None}
    candidate = comparison.get("candidate", {})
    item.update({key: comparison[key] for key in ("selected_rule_id", "proposed_rule_ids",
        "changed_fields", "valid_source_spans") if key in comparison})
    return {**item, "heldout_hidden": False,
        "group_ids": comparison.get("group_ids", memberships.get(case["case_id"], [])),
        "validation_scope": comparison.get("validation_scope"),
        "parse_status": candidate.get("parse_status"),
        "selection_status": (candidate.get("capture_selection") or {}).get("status")}


def case_detail(db, crypto, row, case_id, expected_revision, actor):
    if row.revision != expected_revision:
        raise ParserVersionError("parser_workbench_revision_conflict")
    frozen, state = old.documents(row, crypto, load_payloads=False)
    case = next((case for case in frozen["cases"] if case["case_id"] == case_id), None)
    if case is None:
        raise ParserVersionError("parser_workbench_case_not_found", 404)
    if _holds_case(case, state):
        raise ParserVersionError("parser_holdout_hidden", 422)
    materialized, = old.materialize_cases(row, crypto, frozen, [case])
    baseline = get_version(db, row.baseline_version_id, ensure_state=False)
    comparison = _case_comparisons(state).get(case_id, {})
    expectation = next((item for item in state.get("expectations", []) if item["case_id"] == case_id), None)
    audit(db, actor, "view_parser_workbench_case_raw", case_id, "parser_workbench_case")
    return {"revision": row.revision, "case": _full_case(materialized, comparison, baseline, crypto),
        "expectation": expectation}


def session_detail(db, crypto, identifier, actor, *, view="full"):
    from ..models import ParserConfiguration
    from .parser_workflow import build_workflow_summary, validation_is_current
    from .parser_workbench_progress import project_automatic_regrouping
    from .parser_iterative_progress import project_history

    row = old.get_session(db, identifier)
    frozen, state = old.documents(row, crypto, load_payloads=False)
    baseline = get_version(db, row.baseline_version_id, ensure_state=False)
    previous = _reader()(baseline, crypto)
    validation = state.get("validation") or {}
    comparisons = _case_comparisons(state)
    preview = state.get("preview")
    expectations = state.get("expectations", [])
    if view == "summary":
        memberships = {case_id: [group["group_id"]] for group in state.get("groups", []) for case_id in group["case_ids"]}
        cases = [_summary_case(case, state, comparisons.get(case["case_id"], {}), memberships) for case in frozen["cases"]]
        if preview is not None:
            preview = {key: value for key, value in preview.items() if key != "items"} | {"case_count": len(preview["items"])}
        visible_ids = {case["case_id"] for case in cases if not case["heldout_hidden"]}
        expectations = [{"case_id": item["case_id"], "fields": {field: {"state": expected["state"]}
                for field, expected in item["fields"].items()}}
            for item in expectations if item["case_id"] in visible_ids]
    else:
        visible = {case["case_id"]: case for case in old.materialize_cases(row, crypto, frozen,
            [case for case in frozen["cases"] if not _holds_case(case, state)])}
        cases = [_full_case(visible[case["case_id"]], comparisons.get(case["case_id"], {}), baseline, crypto)
            if case["case_id"] in visible else {key: case[key] for key in old.CASE_METADATA_FIELDS} | {"heldout_hidden": True}
            for case in frozen["cases"]]
    jobs = list(db.scalars(select(ParserWorkbenchJob).where(ParserWorkbenchJob.workbench_id == row.id)
        .order_by(ParserWorkbenchJob.created_at.desc(), ParserWorkbenchJob.id.desc()).limit(20)))
    group_attempts = state.get("group_attempts", [])
    progress = None
    # A hard profile/lease/transport failure cannot mutate the session, but its
    # completed proposals remain available through this audited encrypted view.
    latest = jobs[0] if jobs else None
    if latest is not None and latest.result_ciphertext and latest.session_revision == row.revision:
        progress = old._decrypt(crypto, latest.result_ciphertext)
        prior = {a["group_id"]: a for a in group_attempts}
        prior.update({a["group_id"]: a for a in progress.get("group_attempts", [])})
        group_attempts = list(prior.values())
    current_validation, bundle_hash = False, None
    try:
        if (validation or state.get("authoring_save")) and _ready_rules(state):
            bundle_hash = digest(candidate_bundle(state, baseline, crypto))
        current_validation = validation_is_current(state, frozen, baseline.content_hash, bundle_hash)
    except (ParserVersionError, ValueError):
        # A stale/invalid candidate must block saving, never block the audited
        # detail needed to understand and improve that workbench.
        pass
    candidate = db.get(ParserVersion, row.candidate_version_id) if row.candidate_version_id else None
    configuration = db.get(ParserConfiguration, 1)
    saved_current = bool(candidate and row.status == "saved" and row.metadata_json.get("validation_ready") is True
        and current_validation and validation.get("summary", {}).get("ready")
        and row.metadata_json.get("review_revision") == row.revision
        and candidate.content_hash == row.metadata_json.get("candidate_content_hash")
        == validation.get("summary", {}).get("candidate_content_hash"))
    saved_authoring = bool(not saved_current and _saved_authoring_version(state, baseline, candidate, bundle_hash)
        and state["authoring_save"]["review_hash"] == _authoring_review_hash(frozen, state))
    workflow = build_workflow_summary(row, frozen, state, jobs, current_validation=current_validation,
        saved_current=saved_current, saved_authoring=saved_authoring,
        automatic_failure=current_validation and not _validation_checks_pass(validation["summary"]),
        production_applied=(configuration.active_version_id == candidate.id if candidate and configuration
                            else False if not candidate else None),
        compare_fields=_compare_fields, group_attempts=group_attempts)
    authoring_ids = {case["case_id"] for case in frozen["cases"] if case["role"] == "authoring"}
    audit(db, actor, "view_parser_workbench_summary" if view == "summary" else "view_parser_workbench_raw", row.id, "parser_workbench")
    return {**({"view": "summary"} if view == "summary" else {}),
        "id": row.id, "name": row.name, "status": row.status, "revision": row.revision, "workbench_version": 2,
        "normalization_contract": deepcopy(NORMALIZATION_CONTRACT), "baseline_version_id": row.baseline_version_id,
        "candidate_version_id": row.candidate_version_id, "candidate_name": candidate.name if candidate else None,
        "baseline_rules": [{k: r.get(k) for k in (
            "rule_id", "name", "waf_vendor", "rule_version")} for r in (previous or {}).get("rules", [])],
        "source_summary": frozen["source_summary"], "split_summary": frozen["split_summary"],
        "groups": state.get("groups", []), "groups_confirmed": bool(state.get("groups_confirmed")),
        "selected_group_ids": state.get("selected_group_ids"), "selection_summary": selection_summary(state),
        "generation_summary": generation_summary(state),
        "automatic_regrouping": project_automatic_regrouping(state.get("automatic_regrouping"),
            membership_is_automatic=state.get("groups_confirmation_source") == "automatic_regroup"),
        "iterative_authoring": project_history(state.get("iterative_authoring")),
        "workflow_summary": workflow,
        "improvement_context": ({key: value for key, value in frozen["improvement_context"].items()
                                 if key != "excluded_holdout_family_ids"}
                                if frozen.get("improvement_context") else None),
        "unclassified_case_ids": state.get("unclassified_case_ids", []), "group_attempts": group_attempts,
        "job_progress": progress,
        "preview": preview, "rules_locked": bool(state.get("rules_locked")),
        "holdout_revealed": bool(state.get("rules_locked")), "expectations": expectations,
        "validation_summary": validation.get("summary"), "cases": cases,
        "jobs": [old.job_summary(j, crypto=crypto if j is latest else None,
            current_revision=row.revision,
            authoring_case_ids=authoring_ids) for j in jobs]}


def rule_detail(db, crypto, version_id, rule_id, actor):
    version = get_version(db, version_id)
    bundle = _reader()(version, crypto)
    rule = next((r for r in (bundle or {}).get("rules", []) if r["rule_id"] == rule_id), None)
    if rule is None:
        raise ParserVersionError("parser_rule_not_found", 404)
    audit(db, actor, "view_parser_rule_definition", version.id, "parser_version")
    return {"version_id": version.id, "version_name": version.name, "rule": rule,
            "normalization_contract": deepcopy(NORMALIZATION_CONTRACT)}


def catalog(db, crypto, actor):
    result = old.catalog(db, crypto, actor, include_protocol_baseline=True)
    payload_engines = ("vendor-payload-v3", "vendor-payload-v4", parser_rule_versions_v5.RULE_ENGINE_VERSION)
    versions = list(db.scalars(select(ParserVersion).where(ParserVersion.engine_version.in_(
        payload_engines))
        .order_by(ParserVersion.created_at.desc(), ParserVersion.id).limit(1)))
    if result["active_version_id"] not in {v.id for v in versions}:
        active = get_version(db, result["active_version_id"])
        if active.engine_version in payload_engines:
            versions.append(active)
    for version in versions:
        for rule in (_reader()(version, crypto) or {}).get("rules", []):
            result["rules"].append({"rule_id": rule["rule_id"], "name": rule.get("name", rule["definition"]["name"]),
                "waf_vendor": rule["waf_vendor"], "method": rule["definition"]["extract"]["kind"],
                "content_scope": rule["definition"].get("content_scope", "http_request"),
                "rule_version": rule["rule_version"], "version_id": version.id, "version_name": version.name,
                "in_production": version.id == result["active_version_id"]})
    result.update(normalization_contract=deepcopy(NORMALIZATION_CONTRACT), workbench_versions=[1, 2])
    return result
