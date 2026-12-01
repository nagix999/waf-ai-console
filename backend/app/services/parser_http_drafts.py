"""Code-derived regular HTTP drafts, never an approved runtime configuration.

Only the current group's authoring inputs are inspected. A single shared draft
must preserve provenance and qualify on every input. Unsupported or ambiguous
inputs return no draft so the existing model authoring path can handle them.
The proposal may contain JSON key names and belongs in encrypted job history;
its summary is deliberately limited to fixed labels and counters.
"""
from copy import deepcopy

from ..parser_rule_schemas_v3 import RuleProposalV3
from .parser_authoring_preanalysis import authoring_preanalysis
from .parser_engine_v1 import DEFAULT_OPTIONS
from .parser_rule_engine_v4 import inspect_rule, validate_bundle

VERSION = "parser-http-draft-v1"
MAX_SAMPLES = 100
_VERDICT_FIELDS = frozenset({"expected_verdict", "reference_verdict", "initial_verdict", "verdict"})
_UNRECOGNIZED = frozenset({"request_line_not_recognized", "request_protocol_not_recognized",
    "request_target_not_recognized", "headers_terminator_missing", "header_line_not_recognized",
    "capture_line_endings_ambiguous", "capture_inspection_limit"})
# The matcher records HTTP syntax, never a method, URI or other sample value.
# The actual reader and all-input check, not this prefix, qualify the draft.
_REQUEST_PREFIX = r"^[!#$%&'*+.^_`|~0-9A-Za-z-]+[ \t]+[^ \t\r\n]+[ \t]+HTTP/[0-9](?:\.[0-9])?"
_REGEX_META = frozenset("\\.^$*+?{}[]|()")


def _literal_pattern(value):
    return "".join("\\" + char if char in _REGEX_META else char for char in value)


def _observation(sample):
    # One bounded pass per input avoids treating the pre-analysis helper's
    # first 16 candidates as proof that a larger group has complete coverage.
    value = authoring_preanalysis([sample])
    if (not isinstance(value, dict) or value.get("sample_count") != 1
            or value.get("inspected_sample_count") != 1
            or value.get("code_inspected_sample_count") != 1
            or value.get("truncated") is not False or value.get("code_truncated") is not False):
        return None
    candidates = value.get("request_candidates")
    if not isinstance(candidates, list) or len(candidates) != 1:
        return None
    candidate = candidates[0]
    if (not isinstance(candidate, dict) or candidate.get("case_id") != sample["case_id"]
            or candidate.get("source_spans_verified") is not True
            or candidate.get("header_boundary_observed") is not True
            or "json_pointer" not in candidate or "line_separator" not in candidate
            or any(code in _UNRECOGNIZED for code in candidate.get("warning_codes", []))):
        return None
    fields = candidate.get("fields") or {}
    for name in ("method", "http_version"):
        item = fields.get(name) or {}
        if not isinstance(item.get("value"), str) or not item["value"] or not item.get("source_spans"):
            return None
    target = fields.get("request_target") or {}
    if (not target.get("source_spans") or not (
            isinstance(target.get("value"), str) and target["value"]
            or target.get("value_omitted") is True)):
        return None
    pointer, separator = candidate["json_pointer"], candidate["line_separator"]
    if (pointer is not None and not isinstance(pointer, str)
            or separator is not None and (not isinstance(separator, str) or not separator)):
        return None
    return pointer, separator


def _framing(group, separator):
    declared = group.get("framing") or {"kind": "none"}
    if not isinstance(declared, dict):
        return None
    kind, terminal = declared.get("kind"), None
    if kind == "capture_layout":
        terminal = declared.get("terminal_marker")
    elif kind == "terminal_marker":
        # Preserve the earlier strict suffix semantics. Combining a stored
        # separator with this strict operation needs model/human review.
        return deepcopy(declared) if separator is None else None
    elif kind == "reserved_separator":
        return deepcopy(declared) if separator == declared.get("value") else None
    elif kind != "none":
        return None
    if separator is None and terminal is None:
        return {"kind": "none"}
    # The observed head separator is a draft. In particular, an observed /@/
    # suffix is never added as a terminal marker without a declared role.
    return {"kind": "capture_layout", "line_separator": separator, "terminal_marker": terminal}


def compile_http_draft(samples, group):
    """Return one fully inspected draft plus content-free summary, or None.

    The caller supplies exactly this group's frozen authoring inputs, clears
    confirmations if a declaration changes and retains its normal human and
    official-evaluation gates. Exceptions and source values never escape this
    optional compiler. No input or existing rule is mutated.

    Request-local aliases can differ from the group's persisted case IDs; the
    worker validates that mapping. This helper verifies unique supplied aliases
    and the membership count before inspecting every supplied original.
    """
    try:
        return _compile_http_draft(samples, group)
    except Exception:
        # Budgets, malformed captures and unavailable RE2 select the existing
        # authoring path; they cannot become an exception containing a payload.
        return None


def _compile_http_draft(samples, group):
    if (not isinstance(group, dict) or group.get("content_scope") not in {"http_request", "http_partial"}
            or not isinstance(samples, list) or not 1 <= len(samples) <= MAX_SAMPLES):
        return None
    members = group.get("case_ids")
    if members is not None and (not isinstance(members, list) or len(members) != len(samples)):
        return None
    vendor = group.get("waf_vendor")
    if not isinstance(vendor, str) or not vendor.strip():
        return None
    identifiers, observed = set(), None
    for sample in samples:
        if (not isinstance(sample, dict) or sample.get("role", "authoring") != "authoring"
                or sample.get("heldout_hidden") is True or _VERDICT_FIELDS.intersection(sample)
                or not isinstance(sample.get("case_id"), str) or not 1 <= len(sample["case_id"]) <= 64
                or sample["case_id"] in identifiers or not isinstance(sample.get("raw_payload"), str)
                or not isinstance(sample.get("waf_vendor"), str)
                or sample["waf_vendor"].strip().casefold() != vendor.strip().casefold()):
            return None
        identifiers.add(sample["case_id"])
        found = _observation(sample)
        if found is None or observed is not None and observed != found:
            return None
        observed = found
    pointer, separator = observed
    framing = _framing(group, separator)
    if framing is None:
        return None
    match = ({"kind": "json_string_exists", "json_pointer": pointer} if pointer is not None else
        {"kind": "regex_match", "pattern": _REQUEST_PREFIX + (
            r"(?:\r\n|\n)" if separator is None else _literal_pattern(separator))})
    proposal = RuleProposalV3.model_validate({"schema_version": "parser-rule-proposal-v3",
        "name": "HTTP 요청 코드 초안", "content_scope": group["content_scope"], "framing": framing,
        "match": {"all": [match]},
        "extract": {"kind": "json_string", "json_pointer": pointer} if pointer is not None else {"kind": "raw_payload"},
        "capture": dict(DEFAULT_OPTIONS), "reason_ko": "요청 시작 줄과 헤더 경계를 코드로 확인했습니다.",
        "limitations_ko": "수집 완전성과 공격 여부는 판단하지 않습니다. 구분 표기의 역할은 사람이 확인해야 합니다.",
    }).model_dump(mode="json")
    rule = validate_bundle({"schema_version": "vendor-parser-bundle-v3",
        "selection_policy_version": "vendor-rule-selection-v3", "rules": [{"rule_id": "code-draft",
            "rule_version": 1, "waf_vendor": vendor, "definition": proposal,
            "format_confirmation": {"scope": False, "framing": False}}]})["rules"][0]
    for sample in samples:
        diagnostic = inspect_rule(sample["raw_payload"], rule, waf_vendor=sample["waf_vendor"])
        parsed = diagnostic.get("parsed") or {}
        if (diagnostic["match"]["status"] != "matched" or diagnostic["extraction"]["status"] != "success"
                or diagnostic["recognition"]["status"] != "qualified" or diagnostic["source"]["valid"] is not True
                or not parsed.get("protocol") or not parsed.get("raw_source_spans", {}).get("protocol")
                or any(code in _UNRECOGNIZED for code in parsed.get("warnings", []))):
            return None
    return {"proposal": proposal, "summary": {"schema_version": VERSION, "source": "code",
        "checked_sample_count": len(samples), "candidate_count": 1}}
