"""Recognize multipart form parts without rewriting captured body text."""

from dataclasses import dataclass
import re

from .body_fields_v241 import MAX_BODY_CHARS, Span, _AMBIGUOUS_HEAD, _Invalid, _header, _single_span


MAX_BOUNDARY_CHARS = 70
MAX_PARTS = 128
MAX_PART_HEADER_CHARS = 4096
MAX_PART_HEADERS = 16
MAX_PARAMETERS = 16

_TOKEN = r"[!#$%&'*+.^_`|~0-9A-Za-z-]+"
_PARAMETER_TOKEN = re.compile(_TOKEN)
_PART_HEADER = re.compile(rf"({_TOKEN}):([^\x00-\x08\x0a-\x1f\x7f]*)")
_BOUNDARY = re.compile(r"[0-9A-Za-z'()+_,./:=? -]{0,69}[0-9A-Za-z'()+_,./:=?-]")
_BREAK = re.compile(r"\r\n|\n|\\r\\n|#015#0?12")
_PADDING = re.compile(r"[ \t]*")


@dataclass(frozen=True, slots=True)
class MultipartPart:
    start: int
    end: int
    content_start: int
    content_end: int
    complete: bool


@dataclass(frozen=True, slots=True)
class MultipartLayout:
    body_span: Span
    parts: tuple[MultipartPart, ...]
    # Describes the observed closing delimiter, independent of WAF capture completeness.
    complete: bool


def _parameter_value(value: str, start: int) -> tuple[str, int]:
    if not value.startswith('"', start):
        token = _PARAMETER_TOKEN.match(value, start)
        if token is None:
            raise _Invalid
        return token[0], token.end()
    position = start + 1
    decoded = []
    while position < len(value):
        char = value[position]
        position += 1
        if char == '"':
            return "".join(decoded), position
        if char == "\\":
            if position == len(value):
                break
            char = value[position]
            position += 1
        if (ord(char) < 32 and char != "\t") or char == "\x7f":
            raise _Invalid
        decoded.append(char)
    raise _Invalid


def _parameters(value: str, kind: str) -> dict[str, str]:
    media, separator, _ = value.partition(";")
    if media.strip(" \t").lower() != kind:
        raise _Invalid
    if not separator:
        return {}
    parameters = {}
    position = len(media)
    while position < len(value):
        if value[position] != ";" or len(parameters) == MAX_PARAMETERS:
            raise _Invalid
        name = _PARAMETER_TOKEN.match(value, _PADDING.match(value, position + 1).end())
        if name is None or name[0].lower() in parameters:
            raise _Invalid
        equals = _PADDING.match(value, name.end()).end()
        if not value.startswith("=", equals):
            raise _Invalid
        item, position = _parameter_value(value, _PADDING.match(value, equals + 1).end())
        parameters[name[0].lower()] = item
        position = _PADDING.match(value, position).end()
    return parameters


def _part_contents(text: str, start: int, separator: str) -> int | None:
    limit = min(start + MAX_PART_HEADER_CHARS, len(text))
    disposition_seen = False
    for _ in range(MAX_PART_HEADERS + 1):
        end = text.find(separator, start, limit)
        if end < 0:
            return None
        if end == start:
            return end + len(separator) if disposition_seen else None
        field = _PART_HEADER.fullmatch(text, start, end)
        if field is None:
            return None
        if field[1].lower() == "content-disposition":
            if disposition_seen:
                return None
            try:
                name = _parameters(field[2], "form-data").get("name")
            except _Invalid:
                return None
            if not name:
                return None
            disposition_seen = True
        start = end + len(separator)
    return None


def _first_opening(text: str, boundary: str | None) -> tuple[str, str, int, int] | None:
    if boundary is None:
        end = _BREAK.search(text, 0, MAX_BOUNDARY_CHARS + 16)
        if end is None or not text.startswith("--"):
            return None
        boundary = text[2:end.start()].rstrip(" \t")
        if not _BOUNDARY.fullmatch(boundary):
            return None
        return "--" + boundary, end[0], 0, end.end()
    marker = "--" + boundary
    for match in re.finditer(re.escape(marker), text):
        end = _BREAK.match(text, _PADDING.match(text, match.end()).end())
        if end is None:
            continue
        line_start = match.start()
        separator = end[0]
        if line_start:
            before = line_start - len(separator)
            if before < 0 or text[before:line_start] != separator:
                continue
            if separator == "\n" and text[before - 1:before] == "\r":
                continue
        return marker, separator, line_start, end.end()
    return None


def _next_delimiter(text: str, content_start: int, separator: str, marker: str) -> tuple[int, int | None, bool] | None:
    prefix = separator + marker
    position = content_start - len(separator)
    while (found := text.find(prefix, position)) >= 0:
        position = found + len(separator)
        if separator == "\n" and text[found - 1:found] == "\r":
            continue
        suffix = position + len(marker)
        closing = text.startswith("--", suffix)
        if closing:
            suffix += 2
        after = _PADDING.match(text, suffix).end()
        if text.startswith(separator, after):
            return found, after + len(separator), closing
        if after == len(text):
            return found, after if closing else None, closing
    return None


def _body_region(raw: str, parsed: dict) -> tuple[int, int, str | None] | None:
    spans = parsed.get("raw_source_spans", {})
    headers = parsed.get("headers", {})
    body = _single_span(spans.get("body"), len(raw))
    extraction = parsed.get("capture_extraction") or {}
    request_seen = bool(parsed.get("method") or parsed.get("protocol") or spans.get("request_line"))
    if not request_seen:
        if headers or extraction.get("transformed") or ("body" in spans and body != (0, len(raw))):
            return None
        if 0 < len(raw) <= MAX_BODY_CHARS:
            return 0, len(raw), None
        return None
    if (body is None or parsed.get("parse_status") == "failed"
            or _AMBIGUOUS_HEAD.intersection(parsed.get("warnings", ()))):
        return None
    start, end = body
    if end - start > MAX_BODY_CHARS or raw[start:end] != parsed.get("body"):
        return None
    envelope = _single_span(spans.get("headers"), start)
    content_type = _header(raw, headers, spans, "content-type", envelope)
    if _header(raw, headers, spans, "transfer-encoding", envelope) is not None:
        return None
    encoding = _header(raw, headers, spans, "content-encoding", envelope)
    if encoding is not None and encoding.lower() != "identity":
        return None
    if content_type is None:
        return None if extraction.get("transformed") else (start, end, None)
    boundary = _parameters(content_type, "multipart/form-data").get("boundary")
    if boundary is None or not _BOUNDARY.fullmatch(boundary):
        return None
    return start, end, boundary


def multipart_layout(raw: str, parsed: dict | None) -> MultipartLayout | None:
    """Return defensible part ranges while retaining an observed partial tail."""
    try:
        region = _body_region(raw, parsed or {})
    except _Invalid:
        return None
    if region is None:
        return None
    body_start, body_end, boundary = region
    text = raw[body_start:body_end]
    first = _first_opening(text, boundary)
    if first is None:
        return None
    marker, separator, part_start, header_start = first
    content_start = _part_contents(text, header_start, separator)
    if content_start is None:
        return None

    def part(end: int, complete: bool) -> MultipartPart:
        return MultipartPart(body_start + part_start, body_start + end,
                             body_start + content_start, body_start + end, complete)

    parts = []
    for _ in range(MAX_PARTS):
        following = _next_delimiter(text, content_start, separator, marker)
        if following is None:
            parts.append(part(len(text), False))
            return MultipartLayout((body_start, body_end), tuple(parts), False)
        boundary_start, after, closing = following
        content_end = max(content_start, boundary_start)
        if closing:
            parts.append(part(content_end, True))
            return MultipartLayout((body_start, body_end), tuple(parts), True)
        next_content = _part_contents(text, after, separator) if after is not None else None
        parts.append(part(content_end, next_content is not None))
        if next_content is None:
            return MultipartLayout((body_start, body_end), tuple(parts), False)
        part_start = boundary_start + len(separator)
        content_start = next_content
    return None
