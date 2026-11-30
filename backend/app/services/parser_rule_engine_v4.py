"""Confirmed capture layouts with unchanged original-source provenance.

Only structured HTTP head boundaries become derived line breaks. Body values
are never globally replaced, decoded, joined or treated as capture framing.
Historical proposals delegate to the immutable v3 engine helpers.
"""
from copy import deepcopy
import re

from pydantic import ValidationError

from ..parser_rule_schemas_v3 import RULE_SELECTION_VERSION, VendorRuleBundleV3, VendorRuleV3
from . import parser_rule_engine as legacy
from . import parser_rule_engine_v3 as historical
from .http_parser import parse_http_payload
from .parser_engine_v1 import DEFAULT_OPTIONS

RULE_ENGINE_VERSION = "vendor-payload-v4"
MAX_SOURCE_BYTES = legacy.MAX_SOURCE_BYTES
MAX_SECONDS = legacy.MAX_SECONDS
ParserRuleError = legacy.ParserRuleError
MAX_HEADER_FIELDS = 256
_HEADER = re.compile(r"[!#$%&'*+.^_`|~0-9A-Za-z-]+:[^\r\n\x00-\x08\x0a-\x1f\x7f]*\Z")


def _validate_rule(value):
    try:
        rule = VendorRuleV3.model_validate(value).model_dump(mode="json")
    except (ValidationError, TypeError, ValueError):
        raise ParserRuleError("parser_rule_bundle_invalid") from None
    if rule["name"] is None:
        rule.pop("name")
    proposal = rule["definition"]
    if proposal["schema_version"] != "parser-rule-proposal-v3":
        return historical._validate_rule(rule)
    historical._check_patterns(proposal)
    framing, scope = proposal["framing"], proposal["content_scope"]
    if ((scope == "body_only" or framing["kind"] in {"reserved_separator", "capture_layout"})
            and proposal["capture"] != DEFAULT_OPTIONS
            or scope == "body_only" and (framing["kind"] == "reserved_separator"
                or framing["kind"] == "capture_layout" and framing["line_separator"] is not None)):
        raise ParserRuleError("parser_framing_capture_unsupported")
    return rule


def validate_bundle(definition):
    try:
        bundle = VendorRuleBundleV3.model_validate(definition).model_dump(mode="json")
    except (ValidationError, TypeError, ValueError):
        raise ParserRuleError("parser_rule_bundle_invalid") from None
    bundle["rules"] = [_validate_rule(rule) for rule in bundle["rules"]]
    return bundle


def _request_line(line, *, partial=False):
    parsed = parse_http_payload(line)
    return bool(parsed.get("method") and parsed.get("uri")
        and "request_target_not_recognized" not in parsed["warnings"]
        and (parsed.get("protocol") or partial and len(line.split(" ")) == 2))


def _head_boundaries(text, separator, scope, budget):
    """Read a confirmed serialized HTTP head without touching the body.

    A token inside an observed request target is retained. An unresolved token
    within a header value makes the whole interpretation ambiguous. Actual
    newline/request structure takes precedence over literal text in values.
    """
    first_actual_line = text.split("\n", 1)[0].removesuffix("\r")
    if _request_line(first_actual_line, partial=scope == "http_partial" and "\n" in text) or separator not in text:
        return []
    cursor, request_end, partial_candidates = 0, None, []
    for _ in range(MAX_HEADER_FIELDS + 1):
        budget.check()
        position = text.find(separator, cursor)
        if position < 0:
            break
        line = text[:position]
        if "\r" in line or "\n" in line:
            raise ParserRuleError("parser_capture_layout_ambiguous")
        if _request_line(line):
            request_end = position
            break
        if scope == "http_partial" and _request_line(line, partial=True):
            partial_candidates.append(position)
        cursor = position + len(separator)
    if request_end is None:
        if len(partial_candidates) != 1:
            raise ParserRuleError("parser_capture_layout_unrecognized")
        request_end = partial_candidates[0]
    boundaries = [(request_end, request_end + len(separator))]
    cursor = request_end + len(separator)
    for _ in range(MAX_HEADER_FIELDS + 1):
        budget.check()
        if text.startswith(separator, cursor):
            boundaries.append((cursor, cursor + len(separator)))
            return boundaries
        end = text.find(separator, cursor)
        field = text[cursor:end if end >= 0 else len(text)]
        if not field and cursor == len(text):
            return boundaries
        if _HEADER.fullmatch(field) is None or field.count('"') % 2:
            raise ParserRuleError("parser_capture_layout_ambiguous")
        if end < 0:
            return boundaries
        boundaries.append((end, end + len(separator)))
        cursor = end + len(separator)
    raise ParserRuleError("parser_capture_layout_limit")


def _framed(extracted, proposal, budget):
    framing = proposal.get("framing", {"kind": "none"})
    if proposal["schema_version"] != "parser-rule-proposal-v3" or framing["kind"] != "capture_layout":
        return historical._framed(extracted, proposal, budget)
    text, units, excluded = extracted.text, extracted.units, []
    separator, terminal, boundaries = framing["line_separator"], framing["terminal_marker"], None
    if terminal and text.endswith(terminal):
        # With one token serving both roles, preserve an established HTTP
        # head boundary before considering an optional trailing capture marker.
        # Otherwise an empty body without an extra marker loses its blank line.
        if separator == terminal:
            boundaries = _head_boundaries(text, separator, proposal["content_scope"], budget)
        terminal_is_head_boundary = bool(boundaries and boundaries[-1][1] == len(text))
        if not terminal_is_head_boundary:
            end = len(text) - len(terminal)
            excluded.append(historical._range(units, end, len(text)))
            text, units = text[:end], units[:end]
    if not units:
        raise ParserRuleError("parser_extraction_empty")
    if separator is None:
        return legacy._Extracted(text, units, extracted.kind), excluded
    if boundaries is None:
        boundaries = _head_boundaries(text, separator, proposal["content_scope"], budget)
    derived, positions, cursor = [], [], 0
    for start, end in boundaries:
        budget.check()
        derived.extend(text[cursor:start])
        positions.extend(units[cursor:start])
        span = historical._range(units, start, end)
        derived.append("\n")
        positions.append(tuple(span))
        excluded.append(span)
        cursor = end
    derived.extend(text[cursor:])
    positions.extend(units[cursor:])
    return legacy._Extracted("".join(derived), positions, extracted.kind), sorted(excluded)


def _inspect(raw, rule, context, *, vendor_matches):
    proposal = rule["definition"]
    if proposal["schema_version"] != "parser-rule-proposal-v3":
        return historical._inspect(raw, rule, context, vendor_matches=vendor_matches)
    required = historical._confirmation(rule)
    result = {"rule_id": rule["rule_id"], "rule_version": rule["rule_version"],
        "content_scope": proposal["content_scope"], "format_confirmation": dict(rule["format_confirmation"]),
        "confirmation_required": required,
        "match": {"status": "error", "code": "parser_rule_not_evaluated", "checks": []},
        "extraction": {"status": "failed", "code": "parser_extraction_not_evaluated", "source_spans": [], "excluded_spans": []},
        "recognition": {"status": "failed", "code": "parser_request_not_qualified", "quality_codes": []},
        "source": {"valid": False}, "preview_only": True, "runtime_eligible": False, "parsed": None}
    try:
        result["match"] = historical._match_report(proposal, context)
    except ParserRuleError as exc:
        result["match"] = {"status": "error", "code": exc.code, "checks": []}
    try:
        context.budget.check()
        extracted = legacy._extract(proposal["extract"], context)
        original_spans = [historical._range(extracted.units, 0, len(extracted.units))]
        extracted, excluded = _framed(extracted, proposal, context.budget)
        result["extraction"] = {"status": "success", "code": "ok", "source_kind": extracted.kind,
            "source_spans": original_spans, "excluded_spans": excluded}
        parsed, quality = historical._recognize(raw, extracted, rule, excluded)
        result["parsed"], result["source"] = parsed, {"valid": True}
        result["recognition"] = {"status": "qualified" if quality else "failed",
            "code": "parser_rule_qualified" if quality else "parser_request_not_qualified", "quality_codes": quality or []}
        result["runtime_eligible"] = bool(quality and not required and vendor_matches and result["match"]["status"] == "matched")
    except ParserRuleError as exc:
        if result["extraction"]["status"] != "success":
            result["extraction"]["code"] = exc.code
        result["recognition"]["code"] = exc.code
    return result


def inspect_rule(raw, rule, *, waf_vendor=None):
    code = historical._source_code(raw)
    if code:
        raise ParserRuleError(code)
    bare_proposal = isinstance(rule, dict) and "definition" not in rule
    if bare_proposal:
        rule = {"rule_id": "preview", "rule_version": 1, "waf_vendor": waf_vendor or "preview", "definition": rule}
    rule = _validate_rule(rule)
    vendor_matches = waf_vendor is None or isinstance(waf_vendor, str) and rule["waf_vendor"].casefold() == waf_vendor.strip().casefold()
    result = _inspect(raw, rule, legacy._Context(raw, legacy._Budget()), vendor_matches=vendor_matches)
    if bare_proposal:
        result["runtime_eligible"] = False
    return result


def _fallback(raw, reason, diagnostics):
    result = parse_http_payload(raw)
    result["capture_selection"] = {"status": "generic_fallback", "reason_code": reason,
        "selection_policy_version": RULE_SELECTION_VERSION, "candidates": diagnostics}
    return result


def parse_rule_bundle(raw, definition, *, waf_vendor=None):
    bundle = validate_bundle(definition)
    code = historical._source_code(raw)
    if code == "parser_source_invalid":
        raise ParserRuleError(code)
    if code:
        return _fallback(raw, code, [])
    vendor = waf_vendor.strip().casefold() if isinstance(waf_vendor, str) else None
    rules = sorted((rule for rule in bundle["rules"] if rule["waf_vendor"].casefold() == vendor), key=lambda rule: rule["rule_id"])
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
                if not legacy._rule_matches(proposal["match"], context):
                    diagnostic["reason_code"] = "parser_rule_not_matched"
                elif historical._confirmation(rule):
                    diagnostic["reason_code"] = "parser_format_confirmation_required"
                else:
                    extracted = legacy._extract(proposal["extract"], context)
                    extracted, excluded = _framed(extracted, proposal, context.budget)
                    parsed, quality = historical._recognize(raw, extracted, rule, excluded)
                    diagnostic["quality_codes"] = quality or []
                    diagnostic["reason_code"] = "parser_rule_qualified" if quality else "parser_request_not_qualified"
                    if quality:
                        qualified.append((historical._interpretation_key(parsed, extracted), rule, parsed, quality))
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
        -int("header_boundary_recognized" in candidate[3]), -int("protocol_recognized" in candidate[3]), candidate[1]["rule_id"]))
    result = deepcopy(parsed)
    result["capture_selection"] = {"status": "equivalent" if len(qualified) > 1 else "matched",
        "reason_code": "parser_equivalent_rules" if len(qualified) > 1 else "parser_unique_rule",
        "selection_policy_version": RULE_SELECTION_VERSION, "rule_id": selected["rule_id"],
        "rule_version": selected["rule_version"], "name": selected.get("name", selected["definition"]["name"]), "candidates": diagnostics}
    return result
