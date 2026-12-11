"""Plan quote boundaries and neighboring quotes within observed body regions."""

from bisect import bisect_right
from dataclasses import dataclass
import re

from .body_fields_v241 import MAX_BODY_CHARS, MAX_FIELDS, Span, _single_span
from .source_blocks import MAX_BLOCK_CHARS
from .source_blocks_v241 import body_boundaries


MAX_CONTEXT_CHARS = 600
MAX_CONTEXT_WINDOWS = 48
_LINE_BREAK = re.compile(r"\r\n|\r|\n")
_BINARY_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


@dataclass(frozen=True, slots=True)
class BodyRegions:
    body_span: Span
    fields: tuple[Span, ...]
    context_spans: tuple[Span, ...]


def text_regions(raw, parsed):
    """Use actual line endings in an exact body or a body-only observation."""
    parsed = parsed or {}
    spans = parsed.get("raw_source_spans", {})
    body = _single_span(spans.get("body"), len(raw))
    headers = parsed.get("headers", {})
    extraction = parsed.get("capture_extraction") or {}
    if body is None:
        if ("body" in spans or spans.get("request_line") or parsed.get("method")
                or parsed.get("protocol") or headers or extraction):
            return None
        body = (0, len(raw))
    start, end = body
    if not 0 < end - start <= MAX_BODY_CHARS:
        return None
    if ("body" in spans and raw[start:end] != parsed.get("body")) or extraction.get("transformed"):
        return None
    if (headers.get("transfer-encoding")
            or any(value.strip().lower() != "identity" for value in headers.get("content-encoding", ()))
            or _BINARY_CONTROL.search(raw, start, end)):
        return None

    lines = []
    cursor = start
    for separator in _LINE_BREAK.finditer(raw, start, end):
        if len(lines) >= MAX_FIELDS:
            return None
        lines.append((cursor, separator.end()))
        cursor = separator.end()
    if cursor < end:
        lines.append((cursor, end))
    short = tuple((left, right) for left, right in lines if right - left <= MAX_BLOCK_CHARS)
    long = tuple((left, right) for left, right in lines if right - left > MAX_BLOCK_CHARS)
    return BodyRegions(body, short, long)


def multipart_regions(layout):
    fields = []
    for part in layout.parts:
        end = part.end if part.end - part.start <= MAX_BLOCK_CHARS else part.content_start
        if part.start < end <= part.start + MAX_BLOCK_CHARS:
            fields.append((part.start, end))
    return BodyRegions(layout.body_span, tuple(fields), tuple((part.start, part.end) for part in layout.parts))


def quote_boundaries(raw, submitted_spans, regions, baseline_items):
    aligned = body_boundaries(raw, submitted_spans, regions, baseline_items)
    cut_points = set(aligned or (item["end"] for item in baseline_items if item["field"] == "payload"))
    old_count = len(cut_points)
    for start, end in regions.context_spans:
        for edge in (start, end):
            if any(left < edge < right for left, right in submitted_spans):
                cut_points.add(edge)
    return tuple(sorted(cut_points)) if aligned or len(cut_points) != old_count else ()


def context_windows(baseline_items, submitted_spans, regions):
    """Link only original neighbors within one part or one observed long line."""
    payload = [item for item in baseline_items if item["field"] == "payload"]
    region_starts = tuple(start for start, _ in regions.context_spans)
    windows = []
    for first, second in zip(payload, payload[1:]):
        start, end = first["start"], second["end"]
        if (first["end"] != second["start"] or end - start > MAX_CONTEXT_CHARS
                or not first["excerpt"].strip() or not second["excerpt"].strip()):
            continue
        index = bisect_right(region_starts, start) - 1
        if (index >= 0 and end <= regions.context_spans[index][1]
                and first.get("capture_segment") == second.get("capture_segment")
                and any(left <= start < end <= right for left, right in submitted_spans)):
            windows.append({"source_ids": [first["source_id"], second["source_id"]]})
    return windows
