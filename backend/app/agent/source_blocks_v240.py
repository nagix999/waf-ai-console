"""Build non-overlapping original excerpts using verified request-head spans."""

import re

from .source_blocks import (
    MAX_BLOCK_CHARS, MAX_SOURCE_ITEMS, SOURCE_BLOCKS_VERSION, _parser_boundaries, payload_blocks,
)


MAX_HEAD_CHARS = 32_768
MAX_REQUEST_BOUNDARIES = 256
_TOKEN = r"[!#$%&'*+.^_`|~0-9A-Za-z-]+"
_HEADER = re.compile(rf"({_TOKEN}):([^\x00-\x08\x0a-\x1f\x7f]*)")
_LINE_BREAK = re.compile(r"\r?\n|\\r\\n|\\n|#015#0?12|[ \t]*/@/[ \t]*")
_QUERY_PART = re.compile(r"[^&]+")
_COOKIE_OCTET = r"[\x21\x23-\x2b\x2d-\x3a\x3c-\x5b\x5d-\x7e]"
_COOKIE_PAIR = re.compile(rf'[ \t]*({_TOKEN})=(?:"{_COOKIE_OCTET}*"|{_COOKIE_OCTET}*)[ \t]*')


def _valid_span(pair, left, right):
    return (isinstance(pair, (tuple, list)) and len(pair) == 2
            and all(type(value) is int for value in pair) and left <= pair[0] < pair[1] <= right)


def _single_span(ranges, key, left, right):
    locations = ranges.get(key)
    if isinstance(locations, (tuple, list)) and len(locations) == 1 and _valid_span(locations[0], left, right):
        return locations[0]
    return None


def _query_boundaries(raw, parsed, ranges, line_start, line_end):
    target = _single_span(ranges, "request_target", line_start, line_end)
    query = _single_span(ranges, "query", line_start, line_end)
    if not target or not query:
        return
    start, end = query
    if target[0] < start < end == target[1] and raw.find("?", target[0], end) == start - 1:
        protocol = _single_span(ranges, "protocol", end, line_end)
        if (protocol and end < protocol[0] and protocol[1] == line_end
                and not raw[end:protocol[0]].strip(" \t")
                and raw[protocol[0]:line_end] == parsed.get("protocol")):
            yield end
        for match in _QUERY_PART.finditer(raw, start, end):
            yield match.start()


def _verified_headers(raw, parsed, ranges, line_end, head_limit):
    headers = parsed.get("headers")
    envelope = _single_span(ranges, "headers", line_end, len(raw))
    if not envelope or not isinstance(headers, dict):
        return
    verified = []
    for name, values in headers.items():
        if not isinstance(name, str) or not isinstance(values, list):
            continue
        positions = ranges.get("headers." + name)
        if not isinstance(positions, (tuple, list)) or len(positions) != len(values):
            continue
        for location, value in zip(positions, values):
            if not _valid_span(location, envelope[0], min(envelope[1], head_limit)):
                continue
            start, end = location
            match = _HEADER.fullmatch(raw, start, end)
            if match and match[1].lower() == name and match[2].strip(" \t") == value:
                verified.append((start, end, name, match.start(2)))
    previous_end = line_end
    for item in sorted(verified):
        start, end, _, _ = item
        if start >= previous_end:
            yield item
        previous_end = max(end, previous_end)


def _cookie_starts(raw, start, end):
    """Accept only complete, unambiguous Cookie pairs before adding boundaries."""
    starts = []
    while start < end:
        separator = raw.find(";", start, end)
        stop = end if separator < 0 else separator
        match = _COOKIE_PAIR.fullmatch(raw, start, stop)
        if not match or len(starts) == MAX_REQUEST_BOUNDARIES:
            return ()
        starts.append(match.start(1))
        start = stop + 1
    # The first pair stays with the header name. An empty trailing pair does
    # not establish a complete Cookie field for subfield splitting.
    return starts[1:] if raw[end - 1] != ";" else ()


def request_boundaries(raw, parsed):
    """Inspect the capture once before fitting weighted source ranges."""
    old = _parser_boundaries(raw, parsed)
    if not isinstance(parsed, dict) or parsed.get("parse_status") == "failed":
        return old
    ranges = parsed.get("raw_source_spans")
    if not isinstance(ranges, dict):
        return old
    line = _single_span(ranges, "request_line", 0, len(raw))
    if not line or line[1] - line[0] > MAX_HEAD_CHARS or raw[line[0]:line[1]] != parsed.get("request_line"):
        return old
    line_start, line_end = line
    head_limit = min(line_start + MAX_HEAD_CHARS, len(raw))
    boundaries = set(old)
    for start in _query_boundaries(raw, parsed, ranges, line_start, line_end):
        # Preserve space for headers even when a query contains many fields.
        if len(boundaries) >= MAX_REQUEST_BOUNDARIES // 2:
            break
        boundaries.add(start)
    long_cookies = []
    for start, end, name, value_start in _verified_headers(raw, parsed, ranges, line_end, head_limit):
        if len(boundaries) >= MAX_REQUEST_BOUNDARIES:
            break
        if line_end in boundaries and _LINE_BREAK.fullmatch(raw, line_end, start):
            # Attach the delimiter to the preceding excerpt instead of giving
            # a line separator its own otherwise empty candidate.
            boundaries.discard(line_end)
        boundaries.add(start)
        if name == "cookie" and end - start > MAX_BLOCK_CHARS:
            long_cookies.append((value_start, end))
    for value_start, end in long_cookies:
        if len(boundaries) >= MAX_REQUEST_BOUNDARIES:
            break
        for position in _cookie_starts(raw, value_start, end):
            if len(boundaries) >= MAX_REQUEST_BOUNDARIES:
                break
            boundaries.add(position)
    return tuple(sorted(boundaries))


def build_source_catalog(raw, spans, metadata, metadata_omitted, *, decoding=None, parsed=None,
                         structural_boundaries=None):
    if structural_boundaries is None:
        structural_boundaries = request_boundaries(raw, parsed)
    items = list(payload_blocks(raw, spans, limit=MAX_SOURCE_ITEMS - len(metadata),
                                structural_boundaries=structural_boundaries))
    # A hint can cross excerpt boundaries. It still needs to be fully covered
    # by one contiguous submitted span and match the received original.
    valid_hints = []
    for index, hint in enumerate((decoding or {}).get("items", [])):
        start, end = hint.get("start"), hint.get("end")
        if (_valid_span((start, end), 0, len(raw)) and raw[start:end] == hint.get("original")
                and any(left <= start < end <= right for left, right in spans)):
            valid_hints.append((index, start, end))
    for item in items:
        indexes = [index for index, start, end in valid_hints if start < item["end"] and item["start"] < end]
        if indexes:
            item["decoded_hint_indexes"] = indexes
    for item in metadata:
        items.append({**item, "source_id": f"c{len(items) + 1}"})
    return {"version": SOURCE_BLOCKS_VERSION, "items": items, "omitted": metadata_omitted,
            "omitted_scope": "event_metadata_only"}
