"""Separate a verifiable device preamble from one captured HTTP request.

All ranges are character offsets in the received string, end exclusive.
A normal request uses the same reader and field semantics as HTTP v6.
"""
import re

from .http_parser_v5 import MAX_HEAD_CHARS
from .http_parser_v6 import parse_http_payload as read_request
from .parser_engine_v1 import MAX_CAPTURE_CHARS


HTTP_PARSER_VERSION = "generic-http-v7"
# Search raw text only. Never decode a value or split on a method name alone.
_BREAK = r"(?:\r?\n|\\r\\n|\\n|#015#0?12|/@/)"
_REQUEST = re.compile(
    r"(?:GET|HEAD|POST|PUT|DELETE|CONNECT|OPTIONS|TRACE|PATCH) "
    r"[^\x00-\x20\x7f]+ HTTP/[0-9](?:\.[0-9])?(?=" + _BREAK + r"|[ \t]+/@/|\Z)"
)
_REQUEST_KEY = re.compile(r"(?:^|[\s,;|])(?:request|http_request|raw_request|payload)[ \t]*[:=][ \t]*\Z", re.I)
_DEVICE = re.compile(
    r"(?:<\d{1,3}>|\[(?:waf|fw|device|security)[^\]\r\n]{0,80}\]|(?:waf|syslog|metadata|meta)\b"
    r"|(?:device(?:_?(?:id|name))?|devid|devname|waf(?:_?(?:id|name))?|timestamp|log_?id|"
    r"severity|signature|action|src_?ip|date|time|event_?id|vendor|rule_?id)[ \t]*[:=])", re.I)
_LINE_END = re.compile(_BREAK + r"\Z")
_BLANK_LINE = re.compile(_BREAK + r"[ \t]*" + _BREAK)
_BODY_START = re.compile(
    r'(?:[\{"\x27]|<(?!(?:\d{1,3}>))|\[\s*(?:[\{"]|\d+(?:\s*,|\s*\])|true|false|null)|--|HTTP/|'
    r'(?:content-[\w-]+|host|user-agent|cookie|authorization|referer|x-[\w-]+):|'
    r'(?:message|note|example|description|body|text|comment|data)\s*[:=])', re.I)
_FIELD = re.compile(r"(?:^|[\s,;|])[\w.-]{1,48}[ \t]*=")
_RECORD_HINT = re.compile(r"(?:\b\d{4}[-/]\d\d[-/]\d\d\b|\b(?:\d{1,3}\.){3}\d{1,3}\b)")
_PARTIAL_REQUEST = re.compile(r"(?:^|[\s|,;])(?:GET|POST|PUT|DELETE|HEAD|PATCH|TRACE|CONNECT|OPTIONS) +[/*]")
# Recognize only unambiguous, flat device records with no payload field.
_METADATA_FIELD = re.compile(
    r"(device|device_id|devname|devid|waf|vendor|timestamp|severity|signature|action|category|rule_id)"
    r"=[a-z0-9_.:-]+(?:[\s,;|]+|\Z)", re.I)


def _metadata_only(raw):
    cursor, keys = 0, set()
    while cursor < len(raw):
        field = _METADATA_FIELD.match(raw, cursor)
        if field is None:
            return False
        keys.add(field[1].lower())
        cursor = field.end()
    return len(keys) >= 2 and bool(keys & {"device", "device_id", "devname", "devid", "waf"})


def _trusted_boundary(prefix, request):
    """Use the request itself as the primary signal, not a vendor-specific layout."""
    if not prefix.strip(" \t\r\n"):
        return True
    prefix = prefix.lstrip(" \t\r\n")
    if (_BODY_START.match(prefix) or _BLANK_LINE.search(prefix)
            or _PARTIAL_REQUEST.search(prefix) or prefix.count('"') % 2):
        return False
    left = prefix.rstrip(" \t")
    # Unknown device formats are allowed at a field/line boundary with
    # independent HTTP structure. Do not treat arbitrary prose as a prefix.
    boundary = (_LINE_END.search(left) or left.endswith(("|", ",", ";", "]"))
                or "\t" in prefix[len(left):])
    labeled = _REQUEST_KEY.search(prefix)
    record = (_DEVICE.match(prefix) or _RECORD_HINT.search(prefix)
              or len(_FIELD.findall(prefix)) >= 2 or prefix.count("|") >= 2)
    if labeled:
        return True
    if boundary:
        return bool(record or request["headers"] or request["parse_status"] == "success")
    # Other exporters may have their own field delimiter. Require a separate
    # HTTP header as corroboration, never a method embedded in a word or URI.
    if not request["headers"]:
        return False
    if len(left) < len(prefix) and record and not left.endswith(("=", ":")):
        return True
    return (left.endswith(("::", "^", "~")) or
            (record and left.endswith(("=", ":"))))


def _native_request(parsed):
    method = parsed["method"]
    if not method:
        return False
    # Some serialized field delimiters are legal token characters and v6 can
    # read a whole record ending in '|POST' as an extension method.
    if any(token in method for token in ("|", "^", "~", "#015#12", "#015#012")):
        return False
    if parsed["uri"] == "/@/" and not parsed["protocol"] and _DEVICE.match(method):
        return False
    return True


def _relocate(parsed, offset):
    def shift(pair):
        return [pair[0] + offset, pair[1] + offset]

    parsed["raw_source_spans"] = {name: [shift(pair) for pair in ranges]
                                  for name, ranges in parsed["raw_source_spans"].items()}
    if "capture_boundaries" in parsed:
        boundaries = parsed["capture_boundaries"]
        boundaries["spans"] = [shift(pair) for pair in boundaries["spans"]]
    if "excluded_body_marker_span" in parsed:
        parsed["excluded_body_marker_span"] = shift(parsed["excluded_body_marker_span"])


def parse_http_payload(payload: str) -> dict:
    original = read_request(payload)
    # Never redirect a native request to a second request in its headers/body.
    if _native_request(original) or len(payload) > MAX_CAPTURE_CHARS:
        return original
    matches = _REQUEST.finditer(payload)
    first = next(matches, None)
    if first is None:
        if len(payload) <= MAX_HEAD_CHARS and _metadata_only(payload):
            original["request_partition"] = {"status": "metadata_only", "metadata_span": [0, len(payload)]}
        return original
    start = first.start()
    if not 0 < start <= MAX_HEAD_CHARS:
        return original
    if next(matches, None) is not None:
        original["request_partition"] = {"status": "ambiguous"}
        return original

    request = read_request(payload[start:])
    if (not request["raw_source_spans"].get("request_target") or not request["protocol"]
            or request["request_line"] != first[0] or not _trusted_boundary(payload[:start], request)
            or set(request["warnings"]) - {"capture_serialization_unverified", "headers_terminator_missing"}):
        return original
    _relocate(request, start)
    request["request_partition"] = {"status": "separated", "metadata_span": [0, start],
                                     "request_span": [start, len(payload)]}
    return request
