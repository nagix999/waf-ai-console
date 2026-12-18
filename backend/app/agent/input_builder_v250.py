"""Index only the HTTP fields present in the final, already budgeted source catalog."""

import json
from bisect import bisect_right
from dataclasses import replace

from . import input_builder_v249 as previous
from .input_builder import ESTIMATED_CHARS_PER_TOKEN, PROMPT_SCHEMA_RESERVED_TOKENS, _serialize
from .legacy_prompts_v250 import FIXED_RULES_VERSION
from .source_blocks_v240 import MAX_HEAD_CHARS, _single_span, _verified_headers


INPUT_POLICY_VERSION = "agent-input-v13"
MAX_MAP_CHARS = 2048
MAX_FIELD_REFS = 24
MAX_HEADER_LINES = 40


class _Sources:
    """Candidates and parser spans both use positions in the original capture."""

    def __init__(self, document, spans):
        self.items = [item for item in document["evidence_candidates"]["items"] if item["field"] == "payload"]
        self.ends = [item["end"] for item in self.items]
        self.spans = spans
        self.limited = False

    def visible(self, start, end):
        return any(left <= start < end <= right for left, right in self.spans)

    def ids(self, start, end):
        first = bisect_right(self.ends, start)
        refs = []
        for index in range(first, len(self.items)):
            item = self.items[index]
            if item["start"] >= end:
                break
            refs.append(item["source_id"])
        if not self.visible(start, end) or len(refs) > MAX_FIELD_REFS:
            self.limited = True
        # Keep both ends of long values and never imply that a gap was submitted.
        half = MAX_FIELD_REFS // 2
        return refs[:half] + refs[-half:] if len(refs) > MAX_FIELD_REFS else refs


def _headers(raw, parsed, spans, line, sources):
    linked = {}
    count = 0
    for start, end, name, value_start in _verified_headers(raw, parsed, spans, line[1], line[0] + MAX_HEAD_CHARS):
        count += 1
        if count > MAX_HEADER_LINES:
            sources.limited = True
            break
        if len(name) > 64 or not sources.visible(start, value_start):
            sources.limited = True
            continue
        refs = sources.ids(start, end)
        if refs:
            linked[name] = list(dict.fromkeys([*linked.get(name, []), *refs]))
    if count < sum(len(values) for values in parsed.get("headers", {}).values()):
        sources.limited = True
    return linked


def _request_map(raw, parsed, document, fitted):
    partition = parsed.get("request_partition", {})
    if parsed.get("parse_status") not in {"success", "partial"} or partition.get("status") in {
        "metadata_only", "ambiguous",
    }:
        return None
    spans = parsed.get("raw_source_spans", {})
    offset = partition.get("metadata_span", [0, 0])[1]
    line = _single_span(spans, "request_line", offset, len(raw))
    if not line or line[0] != offset or raw[slice(*line)] != parsed.get("request_line"):
        return None
    sources = _Sources(document, fitted.retained_payload_spans)
    method = _single_span(spans, "method", *line)
    if (not method or method[0] != offset or not sources.visible(*method)
            or raw[slice(*method)] != parsed.get("method") or method[1] - offset > 32):
        return None

    result = {"parse_status": parsed["parse_status"], "method": parsed["method"]}
    target = _single_span(spans, "request_target", method[1], line[1])
    if target:
        path = _single_span(spans, "path", *target)
        if path and sources.visible(*path) and path[1] - path[0] <= 128 and raw[slice(*path)] == parsed.get("uri"):
            result["path"] = parsed["uri"]
        else:
            result["target_source_ids"] = sources.ids(*target)
        query = _single_span(spans, "query", *target)
        if query and raw.find("?", *target) == query[0] - 1 and query[1] == target[1]:
            result["query_source_ids"] = sources.ids(*query)
    protocol = _single_span(spans, "protocol", method[1], line[1])
    if (protocol and sources.visible(*protocol) and protocol[1] == line[1]
            and raw[slice(*protocol)] == parsed.get("protocol")):
        result["protocol"] = parsed["protocol"]
    result["request_line_source_ids"] = sources.ids(*line)
    headers = _headers(raw, parsed, spans, line, sources)
    if headers:
        result["header_source_ids"] = headers

    body = _single_span(spans, "body", line[1], len(raw))
    if body and raw[slice(*body)] == parsed.get("body"):
        layout = fitted.body_evidence_layout or {}
        end = body[1]
        if layout.get("terminal_marker") == "excluded" and not document["input_truncation"]["payload"]:
            # An intentionally removed collector suffix is not a missing body fragment.
            end = min(end, fitted.retained_payload_spans[-1][1])
        refs = sources.ids(body[0], end) if end > body[0] else []
        if refs:
            result["body"] = {"status": "present", "source_ids": refs}
            if layout.get("format") in {"json", "form", "multipart"}:
                result["body"]["format"] = layout["format"]
    if "body" not in result:
        status = "absent" if parsed.get("body_status") == "absent" and not body else "unrecognized"
        result["body"] = {"status": status}
    warnings = document.get("generic_http_parser_hints", {}).get("warnings")
    if warnings:
        result["warnings"] = warnings
    if sources.limited:
        result["map_limited"] = True
    return result


def _fit_map(document, request, available):
    # Replace the old hints within their own space plus unused budget. Never
    # shrink a source, drop a warning or consume the repair reserve for a map.
    hints = document.get("generic_http_parser_hints")
    if request is None or not isinstance(hints, dict):
        return "unavailable"
    limit = min(MAX_MAP_CHARS, available + len(_serialize(hints)) +
                len("generic_http_parser_hints") - len("http_request"))
    if len(_serialize(request)) > limit and "header_source_ids" in request:
        request = {key: value for key, value in request.items() if key != "header_source_ids"}
        request["map_limited"] = True
    if len(_serialize(request)) > limit:
        request = {key: value for key, value in request.items() if key in {
            "parse_status", "method", "protocol", "request_line_source_ids", "warnings",
        }}
        request["map_limited"] = True
        if len(_serialize(request)) > limit:
            return "budget_fallback"
    del document["generic_http_parser_hints"]
    document["http_request"] = request
    return "limited" if request.get("map_limited") else "linked"


def build_agent_input(event, raw_payload, parsed, context_window, max_output_tokens, *,
                      decoding=None, prompt_reserved_tokens=PROMPT_SCHEMA_RESERVED_TOKENS,
                      evidence_selection=False, request_integrity=None, fixed_rules_version=None):
    if fixed_rules_version != FIXED_RULES_VERSION or not evidence_selection:
        raise ValueError("unsupported_candidate_input_contract")
    fitted = previous.build_agent_input(event, raw_payload, parsed, context_window, max_output_tokens,
        decoding=decoding, prompt_reserved_tokens=prompt_reserved_tokens, evidence_selection=True,
        request_integrity=request_integrity, fixed_rules_version=previous.FIXED_RULES_VERSION)
    document = json.loads(fitted.text)
    document["input_policy_version"] = INPUT_POLICY_VERSION
    budget = fitted.estimated_input_token_budget * ESTIMATED_CHARS_PER_TOKEN
    request = _request_map(raw_payload, parsed, document, fitted)
    status = _fit_map(document, request, budget - len(fitted.text))
    # Keep request structure and source text ahead of detector metadata.
    ordered = {key: document.pop(key) for key in (
        "task", "input_policy_version", "trust_boundary", "http_request", "generic_http_parser_hints",
        "evidence_candidates",
    ) if key in document}
    diagnostics = {**(fitted.body_evidence_layout or {}), "http_request": status}
    return replace(fitted, text=_serialize({**ordered, **document}), body_evidence_layout=diagnostics)
