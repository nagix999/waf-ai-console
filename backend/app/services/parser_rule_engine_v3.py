"""Bounded payload normalization; historical vendor-http-v2 is immutable.

Only an explicitly confirmed format can treat text as capture framing. In
particular, '/@/' has no special meaning by default, irrespective of position.
Draft inspection is independent of runtime eligibility and never grants it.
"""
from copy import deepcopy
import json

from pydantic import ValidationError

from ..agent.capture_separator_v1 import scan_capture_boundaries
from ..parser_rule_schemas_v2 import (
    NORMALIZATION_VERSION, RULE_SELECTION_VERSION, VendorRuleBundleV2, VendorRuleV2,
)
from . import parser_rule_engine as legacy
from .http_parser import parse_http_payload
from .parser_engine_v1 import DEFAULT_OPTIONS, valid_source_spans

RULE_ENGINE_VERSION = "vendor-payload-v3"
MAX_SOURCE_BYTES = legacy.MAX_SOURCE_BYTES
MAX_SECONDS = legacy.MAX_SECONDS
ParserRuleError = legacy.ParserRuleError
_FIELDS = ("method", "request_target", "protocol", "headers", "query", "body")


def _check_patterns(proposal):
    for predicate in next(iter(proposal["match"].values())):
        if predicate["kind"] == "regex_match":
            legacy._compile(predicate["pattern"], False)
    if proposal["extract"]["kind"] == "regex_capture":
        legacy._compile(proposal["extract"]["pattern"], True)


def _validate_rule(value):
    try:
        rule = VendorRuleV2.model_validate(value).model_dump(mode="json")
    except (ValidationError, TypeError, ValueError):
        raise ParserRuleError("parser_rule_bundle_invalid") from None
    if rule["name"] is None:
        rule.pop("name")
    proposal = rule["definition"]
    _check_patterns(proposal)
    if proposal["schema_version"] == "parser-rule-proposal-v2":
        framing = proposal["framing"]["kind"]
        if (proposal["content_scope"] == "body_only" and proposal["capture"] != DEFAULT_OPTIONS
                or framing == "reserved_separator" and (
                    proposal["content_scope"] == "body_only" or proposal["capture"] != DEFAULT_OPTIONS)):
            raise ParserRuleError("parser_framing_capture_unsupported")
    return rule


def validate_bundle(definition):
    """Strict closed schema, bounded native RE2 only; no implied confirmation."""
    try:
        bundle = VendorRuleBundleV2.model_validate(definition).model_dump(mode="json")
    except (ValidationError, TypeError, ValueError):
        raise ParserRuleError("parser_rule_bundle_invalid") from None
    bundle["rules"] = [_validate_rule(rule) for rule in bundle["rules"]]
    return bundle


def _source_code(raw):
    if not isinstance(raw, str):
        return "parser_source_invalid"
    try:
        if len(raw) > MAX_SOURCE_BYTES or len(raw.encode("utf-8")) > MAX_SOURCE_BYTES:
            return "parser_rule_source_limit"
    except UnicodeError:
        return "parser_source_encoding_invalid"
    return None


def _range(units, start, end):
    if not (0 <= start < end <= len(units)):
        raise ParserRuleError("parser_source_mapping_invalid")
    if any(units[index][1] != units[index + 1][0] for index in range(start, end - 1)):
        raise ParserRuleError("parser_source_mapping_invalid")
    return [units[start][0], units[end - 1][1]]


def _framed(extracted, proposal, budget):
    """Derive a position-preserving view, never edit raw or guess delimiters."""
    framing = proposal.get("framing", {"kind": "none"})
    if framing["kind"] == "none":
        return extracted, []
    text, units = extracted.text, extracted.units
    if framing["kind"] == "terminal_marker":
        marker = framing["value"]
        if not text.endswith(marker):
            raise ParserRuleError("parser_terminal_marker_missing")
        end = len(text) - len(marker)
        if end <= 0:
            raise ParserRuleError("parser_extraction_empty")
        excluded = [_range(units, end, len(text))]
        return legacy._Extracted(text[:end], units[:end], extracted.kind), excluded
    layout = scan_capture_boundaries(text)
    if layout is None:
        raise ParserRuleError("parser_separator_structure_unconfirmed")
    derived, positions, excluded, cursor = [], [], [], 0
    for start, end in layout.boundaries:
        budget.check()
        derived.extend(text[cursor:start])
        positions.extend(units[cursor:start])
        derived.append("\n")
        span = _range(units, start, end)
        positions.append(tuple(span))
        excluded.append(span)
        cursor = end
    derived.extend(text[cursor:])
    positions.extend(units[cursor:])
    return legacy._Extracted("".join(derived), positions, extracted.kind), excluded


def _confirmation(rule):
    proposal, flags = rule["definition"], rule["format_confirmation"]
    if proposal["schema_version"] == "parser-rule-proposal-v1":
        return []
    required = []
    if proposal["content_scope"] == "body_only" and not flags["scope"]:
        required.append("scope")
    if proposal["framing"]["kind"] != "none" and not flags["framing"]:
        required.append("framing")
    return required


def _normalization(parsed, rule, excluded):
    proposal, flags = rule["definition"], rule["format_confirmation"]
    scope = proposal.get("content_scope", "http_request")
    framing = proposal.get("framing", {"kind": "none"})
    spans, warnings = parsed["raw_source_spans"], parsed["warnings"]
    states = {}
    for field in _FIELDS:
        if field in spans:
            ranges = spans[field]
            nonempty = any(end > start for start, end in ranges)
            states[field] = "extracted" if nonempty else "absent"
        elif scope == "body_only":
            states[field] = "not_collected" if flags["scope"] else "needs_confirmation"
        elif field == "query" and spans.get("request_target"):
            states[field] = "absent"
        elif field == "body" and "headers_terminator_missing" not in warnings and parsed.get("method"):
            states[field] = "absent"
        else:
            # An unobserved field is not proof of capture absence or parser
            # failure. Missing boundaries can mean a partial capture instead.
            states[field] = "needs_confirmation"
    if "headers_terminator_missing" in warnings:
        states["headers"] = "needs_confirmation"
    if "header_line_not_recognized" in warnings:
        states["headers"] = "extraction_failed"
    parsed["normalization"] = {
        "schema_version": NORMALIZATION_VERSION,
        "content_scope": scope,
        "scope_confirmed": flags["scope"],
        "framing": {"kind": framing["kind"], "confirmed": flags["framing"],
                    "excluded_spans": excluded},
        "field_states": states,
    }
    return parsed


def _recognize(raw, extracted, rule, excluded):
    proposal = rule["definition"]
    scope = proposal.get("content_scope", "http_request")
    if scope == "body_only":
        # Do not run an HTTP heuristic on arbitrary body text, even when it
        # happens to contain an HTTP-looking line. Scope is an explicit fact.
        span = _range(extracted.units, 0, len(extracted.units))
        parsed = {
            "parse_status": "partial", "request_line": "", "method": None,
            "uri": None, "query": [], "protocol": None, "headers": {},
            "body": raw[span[0]:span[1]], "warnings": ["capture_body_only"],
            "raw_source_spans": {"body": [span]}, "raw_query_parameter_names": [],
            "capture_extraction": {"source_kind": extracted.kind,
                "transformed": extracted.kind == "json_string" or len(extracted.units) != len(raw),
                "mapping_mode": "original_character_tokens-v1"},
        }
        quality = ["body_recognized", "source_spans_mapped"]
    else:
        parsed = legacy._parse_extracted(raw, extracted, proposal["capture"])
        if scope == "http_partial":
            spans = parsed["raw_source_spans"]
            quality = (["partial_request_recognized", "source_spans_mapped"]
                if parsed.get("method") and parsed.get("uri") and spans.get("method")
                and spans.get("request_target") and "request_target_not_recognized" not in parsed["warnings"]
                else None)
            if parsed["parse_status"] == "success":
                parsed["parse_status"] = "partial"
            parsed["warnings"] = list(dict.fromkeys([*parsed["warnings"], "capture_http_partial"]))
        else:
            quality = legacy._quality(parsed)
    if not valid_source_spans(raw, parsed):
        raise ParserRuleError("parser_source_mapping_invalid")
    return _normalization(parsed, rule, excluded), quality


def _match_report(proposal, context):
    mode, predicates = next(iter(proposal["match"].items()))
    checks = []
    for index, predicate in enumerate(predicates):
        context.budget.check()
        try:
            matched = legacy._matches(predicate, context)
            code = "ok" if matched else "parser_rule_not_matched"
        except ParserRuleError as exc:
            if exc.code == "parser_rule_time_limit":
                raise
            matched, code = False, exc.code
        checks.append({"index": index, "kind": predicate["kind"], "matched": matched, "code": code})
    matched = all(check["matched"] for check in checks) if mode == "all" else any(check["matched"] for check in checks)
    return {"status": "matched" if matched else "not_matched",
            "code": "ok" if matched else "parser_rule_not_matched", "mode": mode, "checks": checks}


def _inspect(raw, rule, context, *, vendor_matches):
    proposal = rule["definition"]
    required = _confirmation(rule)
    result = {
        "rule_id": rule["rule_id"], "rule_version": rule["rule_version"],
        "content_scope": proposal.get("content_scope", "http_request"),
        "format_confirmation": dict(rule["format_confirmation"]), "confirmation_required": required,
        "match": {"status": "error", "code": "parser_rule_not_evaluated", "checks": []},
        "extraction": {"status": "failed", "code": "parser_extraction_not_evaluated",
                       "source_spans": [], "excluded_spans": []},
        "recognition": {"status": "failed", "code": "parser_request_not_qualified", "quality_codes": []},
        "source": {"valid": False}, "preview_only": True, "runtime_eligible": False, "parsed": None,
    }
    try:
        result["match"] = _match_report(proposal, context)
    except ParserRuleError as exc:
        result["match"] = {"status": "error", "code": exc.code, "checks": []}
    # Authoring diagnostics deliberately attempt extraction independently. The
    # runtime selector below never approves a candidate based on this alone.
    try:
        context.budget.check()
        extracted = legacy._extract(proposal["extract"], context)
        original_spans = [_range(extracted.units, 0, len(extracted.units))]
        extracted, excluded = _framed(extracted, proposal, context.budget)
        result["extraction"] = {"status": "success", "code": "ok", "source_kind": extracted.kind,
                                 "source_spans": original_spans, "excluded_spans": excluded}
        parsed, quality = _recognize(raw, extracted, rule, excluded)
        result["parsed"] = parsed
        result["source"] = {"valid": True}
        result["recognition"] = {"status": "qualified" if quality else "failed",
            "code": "parser_rule_qualified" if quality else "parser_request_not_qualified",
            "quality_codes": quality or []}
        result["runtime_eligible"] = bool(quality and not required and vendor_matches
            and result["match"]["status"] == "matched")
    except ParserRuleError as exc:
        if result["extraction"]["status"] != "success":
            result["extraction"]["code"] = exc.code
        result["recognition"]["code"] = exc.code
    return result


def inspect_rule(raw, rule, *, waf_vendor=None):
    """Admin-only caller owns encryption/audit; this function does no storage.

    Returns a draft preview, never an approved parser result. Source and parsed
    fields are sensitive and MUST NOT enter ordinary logs or public metadata.
    """
    code = _source_code(raw)
    if code:
        raise ParserRuleError(code)
    bare_proposal = isinstance(rule, dict) and "definition" not in rule
    if bare_proposal:
        rule = {"rule_id": "preview", "rule_version": 1, "waf_vendor": waf_vendor or "preview",
                "definition": rule}
    rule = _validate_rule(rule)
    vendor_matches = waf_vendor is None or isinstance(waf_vendor, str) and (
        rule["waf_vendor"].casefold() == waf_vendor.strip().casefold())
    result = _inspect(raw, rule, legacy._Context(raw, legacy._Budget()), vendor_matches=vendor_matches)
    if bare_proposal:
        result["runtime_eligible"] = False
    return result


def _fallback(raw, code, diagnostics):
    parsed = parse_http_payload(raw)
    parsed["capture_selection"] = {"status": "generic_fallback", "reason_code": code,
        "selection_policy_version": RULE_SELECTION_VERSION, "candidates": diagnostics}
    return parsed


def _interpretation_key(parsed, extracted):
    # All interpretation, original provenance and framing exclusions matter.
    fields = ("request_line", "method", "uri", "query", "protocol", "headers", "body",
              "warnings", "raw_source_spans", "raw_query_parameter_names")
    interpretation = {field: parsed.get(field) for field in fields}
    normalization = parsed["normalization"]
    interpretation["normalization"] = {
        "content_scope": normalization["content_scope"],
        "field_states": normalization["field_states"],
        "framing_kind": normalization["framing"]["kind"],
        "excluded_spans": normalization["framing"]["excluded_spans"],
    }
    return (extracted.text, tuple(extracted.units), json.dumps(interpretation, sort_keys=True,
                      ensure_ascii=False, separators=(",", ":"), allow_nan=False))


def parse_rule_bundle(raw, definition, *, waf_vendor=None):
    """Runtime selection: qualify all matching confirmed rules, never guess."""
    bundle = validate_bundle(definition)
    code = _source_code(raw)
    if code == "parser_source_invalid":
        raise ParserRuleError(code)
    if code:
        return _fallback(raw, code, [])
    vendor = waf_vendor.strip().casefold() if isinstance(waf_vendor, str) else None
    rules = sorted((rule for rule in bundle["rules"] if rule["waf_vendor"].casefold() == vendor),
                   key=lambda rule: rule["rule_id"])
    if not rules:
        return _fallback(raw, "parser_vendor_unmatched", [])
    context, diagnostics, qualified = legacy._Context(raw, legacy._Budget()), [], []
    try:
        for rule in rules:
            context.budget.check()
            proposal = rule["definition"]
            diagnostic = {"rule_id": rule["rule_id"], "rule_version": rule["rule_version"],
                "name": rule.get("name", proposal["name"]), "quality_codes": []}
            try:
                # Unlike authoring inspection, runtime does not extract a
                # nonmatching or unconfirmed rule as an approved interpretation.
                if not legacy._rule_matches(proposal["match"], context):
                    diagnostic["reason_code"] = "parser_rule_not_matched"
                elif _confirmation(rule):
                    diagnostic["reason_code"] = "parser_format_confirmation_required"
                else:
                    extracted = legacy._extract(proposal["extract"], context)
                    extracted, excluded = _framed(extracted, proposal, context.budget)
                    parsed, quality = _recognize(raw, extracted, rule, excluded)
                    diagnostic["quality_codes"] = quality or []
                    diagnostic["reason_code"] = "parser_rule_qualified" if quality else "parser_request_not_qualified"
                    if quality:
                        qualified.append((_interpretation_key(parsed, extracted), rule, parsed, quality))
            except ParserRuleError as exc:
                if exc.code == "parser_rule_time_limit":
                    raise
                diagnostic["reason_code"] = exc.code
            diagnostics.append(diagnostic)
        context.budget.check()
    except ParserRuleError as exc:
        return _fallback(raw, exc.code, diagnostics)
    if not qualified:
        return _fallback(raw, "parser_no_qualified_rule", diagnostics)
    if len({candidate[0] for candidate in qualified}) != 1:
        return _fallback(raw, "parser_rule_ambiguous", diagnostics)
    _, selected, parsed, _ = min(qualified, key=lambda candidate: (
        -int("header_boundary_recognized" in candidate[3]),
        -int("protocol_recognized" in candidate[3]), candidate[1]["rule_id"]))
    result = deepcopy(parsed)
    result["capture_selection"] = {
        "status": "equivalent" if len(qualified) > 1 else "matched",
        "reason_code": "parser_equivalent_rules" if len(qualified) > 1 else "parser_unique_rule",
        "selection_policy_version": RULE_SELECTION_VERSION,
        "rule_id": selected["rule_id"], "rule_version": selected["rule_version"],
        "name": selected.get("name", selected["definition"]["name"]), "candidates": diagnostics,
    }
    return result
