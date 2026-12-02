"""Recover a request-line version before a stored separator."""

import re

from .http_parser import parse_http_payload as parse_v3

HTTP_PARSER_VERSION = "generic-http-v4"
_VERSION_AFTER_TARGET = re.compile(r" (HTTP/[0-9](?:\.[0-9])?)")
_SERIALIZED_NEWLINES = (r"\r\n", r"\n", "#015#012")
# A slash-at-slash after the version can also be literal data. Check for
# an HTTP header name followed by a colon, or the end of the capture.
_SLASH_AT_SLASH_BOUNDARY = re.compile(r"[ \t]*/@/[ \t]*(?:\Z|[!#$%&'*+.^_`|~0-9A-Za-z-]+:)")


def parse_http_payload(payload: str) -> dict:
    parsed = parse_v3(payload)
    spans = parsed["raw_source_spans"]
    target_spans = spans.get("request_target")
    if parsed["protocol"] is not None or not target_spans:
        return parsed

    version = _VERSION_AFTER_TARGET.match(payload, target_spans[0][1])
    if version is None:
        return parsed
    start, end = version.span(1)
    if not (payload.startswith(_SERIALIZED_NEWLINES, end)
            or _SLASH_AT_SLASH_BOUNDARY.match(payload, end)):
        return parsed

    parsed["protocol"] = version[1]
    parsed["request_line"] = payload[:end]
    spans["protocol"] = [[start, end]]
    spans["request_line"] = [[0, end]]
    parsed["warnings"].remove("request_protocol_not_recognized")
    return parsed
