"""Read HTTP request heads stored with a recognized line separator."""

import re

from .http_parser import parse_http_payload as parse_v3
from .http_parser_v4 import parse_http_payload as parse_v4


HTTP_PARSER_VERSION = "generic-http-v5"
MAX_HEAD_CHARS = 32_768
MAX_HEADER_FIELDS = 256
_TOKEN = r"[!#$%&'*+.^_`|~0-9A-Za-z-]+"
_REQUEST = re.compile(rf"{_TOKEN} [^\x00-\x20\x7f]+ HTTP/[0-9](?:\.[0-9])?")
_HEADER_START = re.compile(rf"{_TOKEN}:")
_HEADER = re.compile(rf"({_TOKEN}):([^\x00-\x08\x0a-\x1f\x7f]*)\Z")
_STORED = r"(?P<escaped>\\r\\n|\\n)|(?P<octal>#015#0?12)|(?P<slash>/@/)"
_FIRST_BREAK = re.compile(r"(?P<left>[ \t]*)(?:" + _STORED + r")(?P<right>[ \t]*)")
_BREAK = re.compile(_STORED + r"|(?P<actual>\r?\n)")
_SPACE = re.compile(r"[ \t]*")


def _boundary(match, raw, cursor, limit, padding):
    start, end = match.span()
    if match.lastgroup == "slash":
        left, right = padding
        if left and start - len(left) >= cursor and raw.startswith(left, start - len(left)):
            start -= len(left)
        if right and raw.startswith(right, end, limit):
            end += len(right)
    return start, end


def _record_header(parsed, raw, start, end):
    field = raw[start:end]
    match = _HEADER.fullmatch(field)
    if match is None or field.count('"') % 2:
        return False
    name, value = match.group(1).lower(), match.group(2).strip(" \t")
    parsed["headers"].setdefault(name, []).append(value)
    parsed["raw_source_spans"].setdefault("headers." + name, []).append([start, end])
    return True


def _supports_next_field(raw, start, limit, family):
    if start >= limit:
        return start == len(raw)
    if _HEADER_START.match(raw, start, limit):
        return True
    token_start = _SPACE.match(raw, start, limit).end() if family == "slash" else start
    adjacent = _BREAK.match(raw, token_start, limit)
    return adjacent is not None and adjacent.lastgroup == family


def _read_headers(raw, parsed, cursor, limit, family, padding, boundaries):
    """Return the recognized header extent, body start, and any scan warning."""
    count, header_end = 0, cursor
    for marker in _BREAK.finditer(raw, cursor, limit):
        start, end = _boundary(marker, raw, cursor, limit, padding)
        if marker.lastgroup != family:
            # A different notation can be literal field content. A different
            # notation introducing a field or blank line makes framing unclear.
            next_start = _SPACE.match(raw, end, limit).end()
            if marker.lastgroup == "actual" or _supports_next_field(raw, next_start, limit, marker.lastgroup):
                return header_end, None, "capture_line_endings_ambiguous"
            continue
        if start == cursor:
            boundaries.append([start, end])
            return header_end, end, None
        if count == MAX_HEADER_FIELDS:
            return header_end, None, "capture_inspection_limit"
        if not _supports_next_field(raw, end, limit, family) or not _record_header(parsed, raw, cursor, start):
            return header_end, None, "capture_line_endings_ambiguous"
        boundaries.append([start, end])
        cursor, header_end = end, start
        count += 1
    if cursor == len(raw):
        return header_end, None, None
    if limit < len(raw) or count == MAX_HEADER_FIELDS:
        return header_end, None, "capture_inspection_limit"
    if _record_header(parsed, raw, cursor, len(raw)):
        return len(raw), None, None
    return header_end, None, "header_line_not_recognized"


def parse_http_payload(payload: str) -> dict:
    """Parse the captured structure and keep every span in original coordinates."""
    limit = min(len(payload), MAX_HEAD_CHARS)
    request = _REQUEST.match(payload, 0, limit)
    if request is None or (first := _FIRST_BREAK.match(payload, request.end(), limit)) is None:
        return parse_v4(payload)
    family = next(name for name in ("escaped", "octal", "slash") if first[name] is not None)
    padding = (first["left"], first["right"])
    if family != "slash" and any(padding):
        return parse_v4(payload)
    if family == "slash" and not _supports_next_field(payload, first.end(), limit, family):
        return parse_v4(payload)
    parsed = parse_v3(payload[:request.end()])
    spans = parsed["raw_source_spans"]
    if not spans.get("request_target"):
        return parse_v4(payload)

    boundaries = [[first.start(), first.end()]]
    header_end, body_start, warning = _read_headers(payload, parsed, first.end(), limit, family, padding, boundaries)
    spans["headers"] = [[first.end(), header_end]]
    if body_start is not None:
        parsed["body"] = payload[body_start:]
        spans["body"] = [[body_start, len(payload)]]
        parsed["warnings"].remove("headers_terminator_missing")
        parsed["parse_status"] = "success"
    if warning:
        parsed["warnings"].append(warning)

    line_endings = {"slash": "slash_at_slash", "octal": "octal_crlf",
                    "escaped": "escaped_crlf" if first["escaped"] == r"\r\n" else "escaped_lf"}[family]
    parsed["capture_format"] = {"line_endings": line_endings}
    parsed["capture_boundaries"] = {"version": "http-v5-stored-head-v1", "engine_version": HTTP_PARSER_VERSION,
                                     "status": "observed", "spans": boundaries}
    parsed["warnings"].append("capture_serialization_unverified")
    return parsed
