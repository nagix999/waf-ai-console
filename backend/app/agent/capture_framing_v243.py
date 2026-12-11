"""Select verified capture framing by original position for inference only."""

from ..services.http_parser_v5 import MAX_HEAD_CHARS
from ..services.http_parser_v6 import parse_http_payload
from ..services.parser_engine_v1 import valid_source_spans
from .capture_separator_v1 import (
    MAX_CAPTURE_CHARS, MAX_HEADER_FIELDS, CaptureLayout, confirmed_capture_boundaries, subtract_boundaries,
)


_HEAD_WARNINGS = {"capture_serialization_unverified", "headers_terminator_missing"}
_RULE_SELECTION_VERSIONS = ("vendor-rule-selection-v2", "vendor-rule-selection-v3")
_CONFIRMED_RULE_FRAMING = ("reserved_separator", "terminal_marker", "capture_layout")


def _bounded_ranges(raw, pairs):
    if not isinstance(pairs, list) or not 0 < len(pairs) <= MAX_HEADER_FIELDS + 3:
        return ()
    spans = []
    previous_end = 0
    for pair in pairs:
        if not isinstance(pair, list) or len(pair) != 2 or any(type(point) is not int for point in pair):
            return ()
        start, end = pair
        if not previous_end <= start < end <= len(raw):
            return ()
        spans.append((start, end))
        previous_end = end
    return tuple(spans)


def _approved_rule_ranges(raw, parsed):
    """Read ranges produced by an approved rule's original-character mapping."""
    selection = parsed.get("capture_selection")
    normalization = parsed.get("normalization")
    extraction = parsed.get("capture_extraction")
    if not all(isinstance(item, dict) for item in (selection, normalization, extraction)):
        return ()
    framing = normalization.get("framing")
    if (selection.get("status") not in ("matched", "equivalent")
            or selection.get("selection_policy_version") not in _RULE_SELECTION_VERSIONS
            or not isinstance(selection.get("rule_id"), str) or not selection["rule_id"]
            or type(selection.get("rule_version")) is not int or selection["rule_version"] < 1
            or normalization.get("schema_version") != "payload-normalization-v1"
            or extraction.get("mapping_mode") != "original_character_tokens-v1"
            or not isinstance(framing, dict) or framing.get("confirmed") is not True
            or framing.get("kind") not in _CONFIRMED_RULE_FRAMING
            or not valid_source_spans(raw, parsed)):
        return ()
    ranges = _bounded_ranges(raw, framing.get("excluded_spans"))
    if not ranges:
        return ()
    # The aggregate headers range can include serialized separators. Named
    # header ranges, the request line, and body must never include one.
    fields = sorted((start, end) for name, spans in parsed["raw_source_spans"].items()
                    if name != "headers" for start, end in spans if start < end)
    boundary_index = 0
    for start, end in fields:
        while boundary_index < len(ranges) and ranges[boundary_index][1] <= start:
            boundary_index += 1
        if boundary_index < len(ranges) and ranges[boundary_index][0] < end:
            return ()
    return ranges if fields else ()


def _generic_ranges(raw, parsed):
    observed = parsed.get("capture_boundaries")
    terminal = parsed.get("excluded_body_marker_span")
    if observed is None and terminal is None:
        return ()

    # Read the unchanged source again. An observed span from a partial or
    # ambiguous header alone cannot establish exporter framing.
    if len(raw) > MAX_CAPTURE_CHARS:
        if terminal is not None:
            return ()  # Terminal framing requires verifying the actual end.
        # v5 inspects at most MAX_HEAD_CHARS. The extra character distinguishes
        # the original scan limit from the end of the inspected string.
        verified = parse_http_payload(raw[:MAX_HEAD_CHARS + 1])
    else:
        verified = parse_http_payload(raw)
    if (not verified["method"] or not verified["protocol"]
            or not verified["raw_source_spans"].get("request_target")
            or set(verified["warnings"]) - _HEAD_WARNINGS
            or (verified["parse_status"] != "success" and verified["body_status"] != "absent")):
        return ()
    ranges = ()
    if observed is not None:
        if not isinstance(observed, dict) or observed != verified.get("capture_boundaries"):
            return ()
        ranges = _bounded_ranges(raw, observed.get("spans"))
        if not ranges:
            return ()
    if terminal is not None:
        if terminal != verified.get("excluded_body_marker_span"):
            return ()
        terminal_range = _bounded_ranges(raw, [terminal])
        if not terminal_range or (ranges and ranges[-1][1] > terminal_range[0][0]):
            return ()
        ranges += terminal_range
    return ranges


def confirmed_capture_framing(raw, parsed) -> CaptureLayout | None:
    """Return exact excluded spans and disjoint retained spans of the source."""
    if not isinstance(raw, str) or not isinstance(parsed, dict):
        return None
    vendor = confirmed_capture_boundaries(raw, parsed)
    if vendor is not None:
        return vendor
    # A vendor rule may extract an envelope or map a decoded value. In this
    # case only its explicit, verified original offsets may be used.
    if "capture_extraction" in parsed:
        ranges = _approved_rule_ranges(raw, parsed) if len(raw) <= MAX_CAPTURE_CHARS else ()
    else:
        ranges = _generic_ranges(raw, parsed)
    if not ranges:
        return None
    return CaptureLayout(ranges, tuple(subtract_boundaries(((0, len(raw)),), ranges)))
