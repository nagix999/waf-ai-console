"""Authoring-only HTTP structure drafts; earlier compiler behavior stays fixed."""
from ..parser_rule_schemas_v3 import RuleProposalV3
from .parser_authoring_preanalysis import authoring_preanalysis
from .parser_engine_v1 import DEFAULT_OPTIONS
from . import parser_http_drafts as previous
from .parser_rule_engine_v4 import inspect_rule, validate_bundle

VERSION = "parser-http-draft-v2"
CODE_FIRST_POLICY = {"version": "parser-http-code-first-v2"}
# A partial declaration may omit the final header boundary or contain a header
# fragment. It still must establish a real, source-mapped HTTP/version line.
_PARTIAL_REJECT = previous._UNRECOGNIZED - {
    "headers_terminator_missing", "header_line_not_recognized"}


def _observed_structure(sample):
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
    if (candidate.get("case_id") != sample["case_id"] or candidate.get("source_spans_verified") is not True
            or any(code in _PARTIAL_REJECT for code in candidate.get("warning_codes", []))):
        return None
    fields = candidate.get("fields") or {}
    for name in ("method", "http_version"):
        field = fields.get(name) or {}
        if not isinstance(field.get("value"), str) or not field["value"] or not field.get("source_spans"):
            return None
    target = fields.get("request_target") or {}
    if not target.get("source_spans") or not (target.get("value_omitted") is True
            or isinstance(target.get("value"), str) and target["value"]):
        return None
    if "json_pointer" not in candidate or "line_separator" not in candidate:
        return None
    pointer, separator = candidate["json_pointer"], candidate["line_separator"]
    if (pointer is not None and not isinstance(pointer, str)
            or separator is not None and (not isinstance(separator, str) or not separator)):
        return None
    return pointer, separator


def _common_structure(samples, group):
    if (not isinstance(group, dict) or group.get("content_scope") not in {"http_request", "http_partial"}
            or not isinstance(samples, list) or not 1 <= len(samples) <= previous.MAX_SAMPLES
            or len(group.get("case_ids", [])) != len(samples)):
        return None
    vendor = group.get("waf_vendor")
    if not isinstance(vendor, str) or not vendor.strip():
        return None
    identifiers, observed = set(), None
    for sample in samples:
        if (not isinstance(sample, dict) or sample.get("role", "authoring") != "authoring"
                or sample.get("heldout_hidden") is True or previous._VERDICT_FIELDS.intersection(sample)
                or not isinstance(sample.get("case_id"), str) or not 1 <= len(sample["case_id"]) <= 64
                or sample["case_id"] in identifiers or not isinstance(sample.get("raw_payload"), str)
                or not isinstance(sample.get("waf_vendor"), str)
                or sample["waf_vendor"].strip().casefold() != vendor.strip().casefold()):
            return None
        identifiers.add(sample["case_id"])
        found = _observed_structure(sample)
        if found is None or observed is not None and observed != found:
            return None
        observed = found
    return observed


def _match(pointer, separator):
    return {"all": [{"kind": "json_string_exists", "json_pointer": pointer} if pointer is not None else
        {"kind": "regex_match", "pattern": previous._REQUEST_PREFIX + (
            r"(?:\r\n|\n|$)" if separator is None else previous._literal_pattern(separator))}]}


def common_http_match_hint(samples, group):
    """Only a source-observed matching hint, never whole-rule qualification."""
    try:
        observed = _common_structure(samples, group)
        if observed is None:
            return None
        match = _match(*observed)
        # Source observations establish the request at this pointer/location;
        # execute the proposed matcher on every original, without rewriting it.
        from .parser_rule_engine import _Budget, _Context, _matches
        for sample in samples:
            if not _matches(match["all"][0], _Context(sample["raw_payload"], _Budget())):
                return None
        return {"match": match, "validation_scope": "matching_only",
            "checked_sample_count": len(samples), "source_spans_verified": True}
    except Exception:
        return None


def compile_http_draft_v2(samples, group):
    """Full requests retain v1; explicit partial groups use existing v4 gates."""
    if not isinstance(group, dict) or group.get("content_scope") != "http_partial":
        return previous.compile_http_draft(samples, group)
    try:
        observed = _common_structure(samples, group)
        if observed is None:
            return None
        pointer, separator = observed
        framing = previous._framing(group, separator)
        if framing is None:
            return None
        proposal = RuleProposalV3.model_validate({"schema_version": "parser-rule-proposal-v3",
            "name": "HTTP 일부 코드 초안", "content_scope": "http_partial", "framing": framing,
            "match": _match(pointer, separator),
            "extract": {"kind": "json_string", "json_pointer": pointer} if pointer is not None else {"kind": "raw_payload"},
            "capture": dict(DEFAULT_OPTIONS), "reason_ko": "관측된 요청 시작 줄과 원문 위치를 코드로 확인했습니다.",
            "limitations_ko": "헤더 종료나 본문 전체가 수집되었다는 뜻은 아닙니다. 보이지 않는 필드는 확인이 필요합니다.",
        }).model_dump(mode="json")
        rule = validate_bundle({"schema_version": "vendor-parser-bundle-v3",
            "selection_policy_version": "vendor-rule-selection-v3", "rules": [{"rule_id": "code-draft",
                "rule_version": 1, "waf_vendor": group["waf_vendor"], "definition": proposal,
                "format_confirmation": {"scope": False, "framing": False}}]})["rules"][0]
        for sample in samples:
            diagnostic = inspect_rule(sample["raw_payload"], rule, waf_vendor=sample["waf_vendor"])
            parsed = diagnostic.get("parsed") or {}
            spans = parsed.get("raw_source_spans") or {}
            if (diagnostic["match"]["status"] != "matched" or diagnostic["extraction"]["status"] != "success"
                    or diagnostic["recognition"]["status"] != "qualified" or diagnostic["source"]["valid"] is not True
                    or not all(parsed.get(key) and spans.get(span) for key, span in (
                        ("method", "method"), ("uri", "request_target"), ("protocol", "protocol")))
                    or any(code in _PARTIAL_REJECT for code in parsed.get("warnings", []))):
                return None
        return {"proposal": proposal, "summary": {"schema_version": VERSION, "source": "code",
            "checked_sample_count": len(samples), "candidate_count": 1}}
    except Exception:
        return None
