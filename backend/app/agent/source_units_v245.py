"""Recognize original field bounds without normalizing captured values."""

import re

from .body_context_v242 import text_regions
from .body_fields_v241 import MAX_BODY_CHARS, MAX_FIELDS, Span, _JSON_TYPE, body_layout
from .multipart_fields_v242 import multipart_layout
from .source_blocks_v240 import MAX_HEAD_CHARS, _single_span, _verified_headers


_SYSLOG_PREFIX = re.compile(
    r"<(?P<priority>[0-9]{1,3})>(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)"
    r" +(?:[1-9]|[0-2][0-9]|3[01]) +(?:[01][0-9]|2[0-3]):[0-5][0-9]:[0-5][0-9]"
    r" +[A-Za-z0-9][A-Za-z0-9_.:-]{0,253} +"
)
_CONTROL = re.compile(r"[\x00-\x08\x0a-\x1f\x7f]")
_CSV_CELL = re.compile(r'"(?:[^"]|"")*"')
_QUOTED = r'''(?:"(?:[^"\\\r\n]|\\[^\r\n])*"|'(?:[^'\\\r\n]|\\[^\r\n])*')'''
_ATOM = r'''[^\s,;<>"']'''
_PATH = r"(?:\.{0,2}/|[a-zA-Z]:[\\/])[\w.~%-]" + _ATOM + "*"
_FILE = re.compile(r"[\w .()+~-]+\.[a-zA-Z][a-zA-Z0-9]{0,11}")
_BARE_FILE = r"[\w()+~%-][\w.()+~%-]*\.[a-zA-Z][a-zA-Z0-9]{0,11}"
_KEY = r"[a-zA-Z_][a-zA-Z0-9_.\[\]-]{0,63}"
_TOKEN = re.compile(
    rf"(?:^|(?<=[\s,;]))"
    rf"(?:(?:{_KEY}=(?:{_QUOTED}|{_ATOM}+)|{_PATH}|{_BARE_FILE}|(?P<quoted>{_QUOTED}))(?=$|[\s,;])"
    rf"|(?P<open_quote>(?:{_KEY}=)?[\"']))"
)
_PATH_VALUE = re.compile(_PATH)
_LINE_END = re.compile(r"\r\n|\r|\n")
_WHITESPACE = re.compile(r"\s")
_QUERY_FIELD = re.compile(r"[^&]+")
_STRUCTURED_MEDIA_TYPES = {"application/x-www-form-urlencoded", "multipart/form-data"}


def _target_units(raw: str, ranges: dict, line: Span, max_chars: int) -> tuple[Span, ...]:
    target = _single_span(ranges, "request_target", *line)
    if target is None or target != _single_span(ranges, "uri", *line) or _WHITESPACE.search(raw, *target):
        return ()
    start, end = target
    if end - start <= max_chars:
        return ((start, end),)

    units = []
    path = _single_span(ranges, "path", *target)
    if path and path[1] - path[0] <= max_chars:
        units.append(tuple(path))
    query = _single_span(ranges, "query", *target)
    if query and raw.find("?", start, end) == query[0] - 1 and query[1] == end:
        for field in _QUERY_FIELD.finditer(raw, *query):
            if field.end() - field.start() <= max_chars:
                units.append(field.span())
            if len(units) == MAX_FIELDS:
                break
    return tuple(units)


def _request_units(raw: str, parsed: dict, max_chars: int) -> tuple[Span, ...]:
    ranges = parsed.get("raw_source_spans", {})
    if not isinstance(ranges, dict) or parsed.get("parse_status") == "failed":
        return ()
    line = _single_span(ranges, "request_line", 0, len(raw))
    units = []
    line_end = 0
    head_limit = min(MAX_HEAD_CHARS, len(raw))
    if line and line[1] - line[0] <= MAX_HEAD_CHARS and raw[line[0]:line[1]] == parsed.get("request_line"):
        line_end = line[1]
        head_limit = min(line[0] + MAX_HEAD_CHARS, len(raw))
        units.extend(_target_units(raw, ranges, line, max_chars))

    for start, end, _, value_start in _verified_headers(raw, parsed, ranges, line_end, head_limit):
        if end - start <= max_chars:
            units.append((start, end))
        else:
            units.extend(_lexical_units(raw, value_start, end, max_chars))
    return tuple(units)


def _syslog_csv_units(raw: str, left: int, right: int, max_chars: int) -> tuple[Span, ...] | None:
    """Read comma-separated cells only inside a recognizable log envelope."""
    prefix = _SYSLOG_PREFIX.match(raw, left, right)
    if prefix is None or int(prefix["priority"]) > 191:
        return None
    if raw.endswith("\r\n", left, right):
        right -= 2
    elif raw.endswith(("\r", "\n"), left, right):
        right -= 1
    # A malformed syslog record stays unstructured. Do not interpret its
    # envelope or the contents of a broken CSV field as plain-text fields.
    if _CONTROL.search(raw, prefix.end(), right):
        return ()
    cursor = prefix.end()
    units = []
    cell_count = nonempty = 0
    while cursor < right:
        if cell_count == MAX_FIELDS:
            return ()
        cell_count += 1
        start = cursor
        while start < right and raw[start] in " \t":
            start += 1
        if start < right and raw[start] == '"':
            cell = _CSV_CELL.match(raw, start, right)
            if cell is None:
                return ()
            end = cell.end()
            cursor = end
            while cursor < right and raw[cursor] in " \t":
                cursor += 1
            if cursor < right and raw[cursor] != ",":
                return ()
        else:
            comma = raw.find(",", start, right)
            cursor = right if comma < 0 else comma
            if raw.find('"', start, cursor) >= 0:
                return ()
            end = cursor
            while end > start and raw[end - 1] in " \t":
                end -= 1
        if start < end:
            nonempty += 1
            if end - start <= max_chars:
                units.append((start, end))
        cursor += 1
    return tuple(units) if nonempty >= 3 else ()


def _lexical_units(raw: str, left: int, right: int, max_chars: int) -> tuple[Span, ...]:
    # The bounded region is a single verified capture segment. Delimiters used
    # here are lexical edges only, and every character remains in the catalog.
    units = []
    region = raw[left:right]
    cursor = 0
    while (token := _TOKEN.search(region, cursor)) is not None:
        cursor = token.end()
        if token["open_quote"]:
            line_end = _LINE_END.search(region, cursor)
            if line_end is None:
                break
            cursor = line_end.end()
            continue
        if token.end() - token.start() > max_chars:
            continue
        if quoted := token["quoted"]:
            contents = quoted[1:-1]
            if _FILE.fullmatch(contents) is None and _PATH_VALUE.fullmatch(contents) is None:
                continue
        units.append((left + token.start(), left + token.end()))
        if len(units) == MAX_FIELDS:
            break
    return tuple(units)


def _body_units(raw: str, parsed: dict, max_chars: int, capture_segments: tuple[Span, ...]) -> tuple[Span, ...]:
    structured = body_layout(raw, parsed)
    if structured is not None:
        return tuple((start, end) for start, end in structured.fields if end - start <= max_chars)

    multipart = multipart_layout(raw, parsed)
    if multipart is not None:
        units = []
        for part in multipart.parts:
            if part.complete and part.end - part.start <= max_chars:
                units.append((part.start, part.end))
            elif part.content_start - part.start <= max_chars:
                units.append((part.start, part.content_start))
        return tuple(units)

    # A declared structured body that did not verify is unsuitable for the
    # plain-text lexer: apparent assignments could be inside a damaged field.
    content_types = parsed.get("headers", {}).get("content-type", ())
    for content_type in content_types:
        media_type = content_type.partition(";")[0].strip().lower()
        if media_type in _STRUCTURED_MEDIA_TYPES or _JSON_TYPE.fullmatch(media_type):
            return ()
    text = text_regions(raw, parsed)
    if text is None:
        return ()
    start, end = text.body_span
    units = []
    for left, right in capture_segments or ((start, end),):
        left, right = max(start, left), min(end, right)
        if not 0 < right - left <= MAX_BODY_CHARS:
            continue
        record = _syslog_csv_units(raw, left, right, max_chars)
        units.extend(record if record is not None else _lexical_units(raw, left, right, max_chars))
        if len(units) >= MAX_FIELDS:
            break
    return tuple(units[:MAX_FIELDS])


def source_units(raw: str, parsed: dict | None, *, max_chars: int = 500,
                 capture_segments: tuple[Span, ...] = ()) -> tuple[Span, ...]:
    """Return disjoint original spans suitable for keeping in a single excerpt."""
    parsed = parsed or {}
    candidates = sorted((*_request_units(raw, parsed, max_chars),
                         *_body_units(raw, parsed, max_chars, capture_segments)))
    units = []
    previous_end = 0
    for start, end in candidates:
        if previous_end <= start < end <= len(raw):
            units.append((start, end))
            previous_end = end
    return tuple(units)
