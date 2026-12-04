"""Distinguish an absent body from a body the capture does not let us read."""

import re

from .http_parser_v5 import parse_http_payload as parse_v5


HTTP_PARSER_VERSION = "generic-http-v6"
_HEAD_ONLY_WARNINGS = {"headers_terminator_missing", "capture_serialization_unverified"}
_ZERO_LENGTH = re.compile(r"0+")
_EMPTY_BODY_MARKER = re.compile(r'(?:"[ \t]*)?/@/')


def _declares_body(headers):
    if "transfer-encoding" in headers:
        return True
    return any(not _ZERO_LENGTH.fullmatch(value.strip(" \t"))
               for line in headers.get("content-length", ()) for value in line.split(","))


def observed_body_status(parsed):
    """Describe an older parser's output without adding inferred boundaries."""
    if parsed["body"]:
        return "present"
    if parsed["raw_source_spans"].get("body") and not _declares_body(parsed["headers"]):
        return "absent"
    return "unrecognized"


def _head_only(parsed):
    return (parsed["protocol"] is not None and bool(parsed["raw_source_spans"].get("request_target"))
            and bool(parsed["headers"]) and not (set(parsed["warnings"]) - _HEAD_ONLY_WARNINGS))


def _exclude_body_marker(parsed, raw_length):
    start = parsed["raw_source_spans"]["body"][0][0]
    parsed["body"] = ""
    parsed["raw_source_spans"]["body"] = [[start, start]]
    # The unaltered source remains available. Do not compare its exported
    # suffix to a wire Content-Length in the integrity checker.
    capture_format = parsed.setdefault("capture_format", {"line_endings": "actual_with_terminal_marker"})
    capture_format["terminal_marker"] = "slash_at_slash"
    parsed["excluded_body_marker_span"] = [start, raw_length]
    if "capture_serialization_unverified" not in parsed["warnings"]:
        parsed["warnings"].append("capture_serialization_unverified")


def parse_http_payload(payload: str) -> dict:
    parsed = parse_v5(payload)
    body_spans = parsed["raw_source_spans"].get("body")
    if body_spans:
        if (parsed["method"] and parsed["protocol"] and parsed["parse_status"] == "success"
                and not _declares_body(parsed["headers"])
                and _EMPTY_BODY_MARKER.fullmatch(parsed["body"].strip(" \t\r\n"))):
            _exclude_body_marker(parsed, len(payload))
        parsed["body_status"] = observed_body_status(parsed)
        return parsed

    if (payload.endswith("\n") and "header_line_not_recognized" in parsed["warnings"]
            and "headers_terminator_missing" in parsed["warnings"]):
        # A final, single actual line break ends the last header. The legacy
        # parser treats it as a separate empty header when the blank line is missing.
        head = parse_v5(payload.removesuffix("\n").removesuffix("\r"))
        if _head_only(head) and not head["raw_source_spans"].get("body"):
            parsed = head
    parsed["body_status"] = ("absent" if _head_only(parsed) and not _declares_body(parsed["headers"])
                             else observed_body_status(parsed))
    return parsed
