"""Bounded code-derived HTTP candidates for authoring, never approved rules.

Values can contain unmasked request data. Keep this object inside the existing
encrypted model request only, never logs or plaintext job metadata. Original
payloads remain authoritative and are not replaced by these optional hints.
"""
import json

from pydantic import ValidationError

from ..parser_rule_schemas_v3 import CaptureLayout
from . import parser_rule_engine as reader
from .parser_authoring_guidance import (
    MAX_SAMPLES, MAX_STRING_CHECKS, _pointer, _request_mode, authoring_header_layout_hints,
)
from .parser_engine_v1 import DEFAULT_OPTIONS, _REQUEST, valid_source_spans
from .parser_rule_engine_v4 import _framed

MAX_CANDIDATES = 16
MAX_HEADERS = 12
MAX_VALUE_CHARS = 512
MAX_ANALYSIS_BYTES = 12_288
_STORED_CRLF = "#015#012"
_PARTIAL_METHODS = frozenset({"GET", "HEAD", "POST", "PUT", "DELETE", "CONNECT", "OPTIONS", "TRACE", "PATCH"})


def _field(value, spans):
    if not isinstance(value, str) or not spans:
        return None
    result = {"source_spans": spans}
    if len(value) <= MAX_VALUE_CHARS:
        result["value"] = value
    else:
        # Never silently cut a value and present the prefix as the full field.
        result["value_omitted"] = True
    return result


def _candidate(raw, extracted, separator, pointer, budget):
    """Reuse the pinned scanner and fixed HTTP regexes without approving them."""
    framing = {"kind": "none"}
    if separator is not None:
        framing = CaptureLayout(kind="capture_layout", line_separator=separator).model_dump()
    proposal = {"schema_version": "parser-rule-proposal-v3", "content_scope": "http_partial", "framing": framing}
    framed, excluded = _framed(extracted, proposal, budget)
    if separator is not None and not excluded:
        return None
    first_line = framed.text.split("\n", 1)[0].removesuffix("\r")
    request = _REQUEST.fullmatch(first_line)
    if request is None:
        return None
    parsed = reader._parse_extracted(raw, framed, DEFAULT_OPTIONS)
    if (not parsed.get("method") or not parsed.get("uri")
            or "request_target_not_recognized" in parsed["warnings"] or not valid_source_spans(raw, parsed)):
        return None
    if parsed.get("protocol") is None and (parsed["method"] not in _PARTIAL_METHODS or "\n" not in framed.text):
        # Two arbitrary words or a multipart part header do not establish an
        # HTTP request. Unrecognized partial forms still reach the model raw.
        return None
    spans = parsed["raw_source_spans"]
    fields = {
        "method": _field(parsed["method"], spans.get("method")),
        "request_target": _field(request.group(3), spans.get("request_target")),
        "http_version": _field(parsed.get("protocol"), spans.get("protocol")),
    }
    # Do not invent '/' when an absolute target has no observed path.
    if parsed["uri"].startswith("/") and any(end > start for start, end in spans.get("path", [])):
        fields["path"] = _field(parsed["uri"], spans["path"])
    headers = []
    for name, values in parsed["headers"].items():
        budget.check()
        for value, source_span in zip(values, spans.get("headers." + name, [])):
            entry = {"name": name, **_field(value, [source_span])}
            headers.append(entry)
    headers.sort(key=lambda item: item["source_spans"][0][0])
    return {
        "json_pointer": pointer,
        "value_representation": "decoded_json_string" if extracted.kind == "json_string" else "original_capture",
        "line_separator": separator, "fields": {key: value for key, value in fields.items() if value is not None},
        "headers": headers[:MAX_HEADERS], "headers_omitted": max(0, len(headers) - MAX_HEADERS),
        "header_boundary_observed": "headers_terminator_missing" not in parsed["warnings"],
        "parse_status": parsed["parse_status"], "warning_codes": parsed["warnings"],
        "source_spans_verified": True, "requires_confirmation": True,
    }


def authoring_preanalysis(samples):
    """Read admitted authoring inputs only; keep coverage and omissions explicit.

    The same fixed regexes and source-mapping code used after generation are
    applied before generation. Header names are not allowlisted: repeated and
    custom headers survive, and body/part headers are never promoted to HTTP.
    """
    if (not isinstance(samples, list) or not 1 <= len(samples) <= MAX_SAMPLES
            or any(not isinstance(item, dict) or item.get("role", "authoring") != "authoring"
                   or item.get("heldout_hidden") is True for item in samples)):
        return None
    observations = authoring_header_layout_hints(samples)
    if observations is None:
        return None
    result = {**observations, "request_candidates_version": "parser-authoring-code-v1",
              "request_candidates": [], "code_inspected_sample_count": 0, "code_truncated": False}
    budget = reader._Budget()
    layouts = observations["collection_layouts"]
    try:
        for sample in samples:
            budget.check()
            if len(result["request_candidates"]) >= MAX_CANDIDATES:
                result["code_truncated"] = True
                break
            raw = sample["raw_payload"]
            case_id = sample.get("case_id")
            if not isinstance(case_id, str) or not 1 <= len(case_id) <= 64:
                return None
            # The bounded, strict reader preserves original JSON token offsets
            # and rejects duplicate keys. It does not eval/unescape arbitrary text.
            context = reader._Context(raw, budget)
            sources = [(None, reader._extract({"kind": "raw_payload"}, context))]
            try:
                document = context.json()
            except reader.ParserRuleError as error:
                if error.code == "parser_rule_time_limit":
                    raise
            else:
                for index, (path, extracted) in enumerate(document.strings.items()):
                    if index >= MAX_STRING_CHECKS:
                        result["code_truncated"] = True
                        break
                    pointer = _pointer(path)
                    if pointer is not None:
                        sources.append((pointer, extracted))
            for pointer, extracted in sources:
                budget.check()
                separators = [row["line_separator"] for row in layouts if row["json_pointer"] == pointer]
                mode = _request_mode(extracted.text)
                sparse_stored_head = mode is None and not any(separators) and _STORED_CRLF in extracted.text
                if mode is not None:
                    # The first observed HTTP line already establishes this
                    # representation. Do not borrow another sample's separator
                    # merely because the immutable reader safely ignores it.
                    separators = [{"actual": None, "escaped_crlf": r"\r\n", "escaped_lf": r"\n"}[mode]]
                elif sparse_stored_head:
                    # This format may stop within the header block. Let the
                    # existing scanner verify the boundary and source ranges.
                    separators = [_STORED_CRLF]
                # Multiple layout observations remain separate candidates;
                # local success is not an automatically selected runtime rule.
                for separator in dict.fromkeys(separators):
                    if len(result["request_candidates"]) >= MAX_CANDIDATES:
                        result["code_truncated"] = True
                        break
                    try:
                        candidate = _candidate(raw, extracted, separator, pointer, budget)
                    except reader.ParserRuleError as error:
                        if error.code == "parser_rule_time_limit":
                            raise
                        continue
                    except ValidationError:
                        continue
                    if candidate is not None and (not sparse_stored_head
                            or "http_version" in candidate["fields"] and candidate["headers"]):
                        result["request_candidates"].append({"case_id": case_id, **candidate})
            result["code_inspected_sample_count"] += 1
    except reader.ParserRuleError:
        result["code_truncated"] = True
    except (KeyError, TypeError, ValueError, UnicodeError):
        return None
    while len(json.dumps(result, ensure_ascii=False, separators=(",", ":")).encode("utf-8")) > MAX_ANALYSIS_BYTES:
        if not result["request_candidates"]:
            return None
        result["request_candidates"].pop()
        result["code_truncated"] = True
    return result
