"""Connect submitted quotes using verified multipart and plain-text positions."""

from bisect import bisect_right
from collections.abc import Sequence
from dataclasses import dataclass
import re
from typing import Any, TypedDict, TypeVar

from .body_context_v242 import MAX_CONTEXT_WINDOWS
from .body_fields_v241 import Span
from .multipart_fields_v242 import MultipartLayout, MultipartPart, _BREAK
from .source_blocks import MAX_SOURCE_ITEMS
from .source_catalog_v245 import MAX_EXCERPT_CHARS as MAX_BLOCK_CHARS


_SOURCE_ID = re.compile(r"c[1-9][0-9]{0,2}")
_TOKEN_CHARACTERS = frozenset("_-.%+@/:")
_MAX_VALUES_PER_PART = 8
_Item = TypeVar("_Item")


class MultipartContextAnchor(TypedDict):
    header_source_id: str
    value_source_ids: list[str]
    complete: bool


@dataclass(frozen=True, slots=True)
class _PayloadSource:
    source_id: str
    start: int
    end: int
    capture_segment: int | None


def _payload_sources(raw: str, items: Sequence[dict[str, Any]]) -> list[_PayloadSource]:
    if len(items) > MAX_SOURCE_ITEMS:
        return []
    payload = []
    seen = set()
    previous_end = 0
    for item in items:
        if item.get("field") != "payload":
            continue
        source_id = item.get("source_id")
        start, end = item.get("start"), item.get("end")
        capture_segment = item.get("capture_segment")
        excerpt = item.get("excerpt")
        if (not isinstance(source_id, str) or _SOURCE_ID.fullmatch(source_id) is None or source_id in seen
                or type(start) is not int or type(end) is not int or not previous_end <= start < end <= len(raw)
                or (capture_segment is not None and (type(capture_segment) is not int or capture_segment < 1))
                or not isinstance(excerpt, str) or len(excerpt) != end - start or len(excerpt) > MAX_BLOCK_CHARS
                or not raw.startswith(excerpt, start, end)):
            return []
        payload.append(_PayloadSource(source_id, start, end, capture_segment))
        seen.add(source_id)
        previous_end = end
    return payload


def _disposition_line(raw: str, part: MultipartPart, separator: str) -> Span | None:
    cursor = part.start
    while (end := raw.find(separator, cursor, part.content_start)) >= 0:
        name, colon, _ = raw[cursor:end].partition(":")
        if colon and name.lower() == "content-disposition":
            return cursor, end
        cursor = end + len(separator)
    return None


def _part_value_sources(raw: str, part: MultipartPart, sources: Sequence[_PayloadSource],
                        header_index: int, retained_end: int) -> list[str]:
    header = sources[header_index]
    end = header.end
    limit = min(part.content_end, retained_end)
    value_source_ids = []
    for index in range(header_index + 1, len(sources)):
        source = sources[index]
        if (source.start != end or source.end > limit
                or source.capture_segment != header.capture_segment):
            break
        end = source.end
        if source.start >= part.content_start and raw[source.start:source.end].strip():
            value_source_ids.append(source.source_id)
    return value_source_ids


def _spread(items: Sequence[_Item], count: int) -> list[_Item]:
    if len(items) <= count:
        return list(items)
    return [items[index * (len(items) - 1) // max(1, count - 1)] for index in range(count)]


def _limit_values(anchors: list[MultipartContextAnchor]) -> list[MultipartContextAnchor]:
    """Bound the per-request links and keep distant values visible when sampled."""
    slots = MAX_CONTEXT_WINDOWS
    for index, anchor in enumerate(anchors):
        values = anchor["value_source_ids"]
        remaining_anchors = len(anchors) - index
        available = min(len(values), _MAX_VALUES_PER_PART, slots // remaining_anchors)
        anchor["value_source_ids"] = values[-1:] if available == 1 else _spread(values, available)
        slots -= available
    return anchors


def multipart_context_anchors(raw: str, items: Sequence[dict[str, Any]], spans: Sequence[Span],
                              layout: MultipartLayout | None) -> list[MultipartContextAnchor]:
    """Identify a part by its exact submitted Content-Disposition line."""
    if not isinstance(layout, MultipartLayout) or not layout.parts or not spans:
        return []
    first = layout.parts[0]
    opening = _BREAK.search(raw, first.start, first.content_start)
    if opening is None:
        return []
    sources = _payload_sources(raw, items)
    if not sources:
        return []
    source_starts = tuple(source.start for source in sources)
    span_starts = tuple(start for start, _ in spans)
    anchors = []
    for part in layout.parts:
        disposition = _disposition_line(raw, part, opening[0])
        if disposition is None:
            continue
        start, end = disposition
        source_index = bisect_right(source_starts, start) - 1
        span_index = bisect_right(span_starts, start) - 1
        if source_index < 0 or span_index < 0:
            continue
        header = sources[source_index]
        span_start, span_end = spans[span_index]
        if not max(span_start, part.start) <= header.start <= start < end <= header.end <= span_end:
            continue
        value_ids = _part_value_sources(raw, part, sources, source_index, span_end)
        if value_ids:
            anchors.append({"header_source_id": header.source_id, "value_source_ids": value_ids,
                            "complete": part.complete})
            if len(anchors) == MAX_CONTEXT_WINDOWS:
                break
    return _limit_values(anchors)


def _token_character(char: str) -> bool:
    return char.isalnum() or char in _TOKEN_CHARACTERS


def prioritize_text_windows(raw: str, items: Sequence[dict[str, Any]], windows: Sequence[dict[str, Any]],
                            count: int) -> list[dict[str, Any]]:
    """Select evenly from hard-cut windows first and retain position order."""
    if count <= 0:
        return []
    if len(windows) <= count:
        return list(windows)
    sources = {source.source_id: source for source in _payload_sources(raw, items)}

    def crosses_token(window: dict[str, Any]) -> bool:
        ids = window.get("source_ids")
        if not isinstance(ids, list) or len(ids) != 2 or any(not isinstance(item, str) for item in ids):
            return False
        first, second = (sources.get(source_id) for source_id in ids)
        if (first is None or second is None or first.end != second.start
                or first.capture_segment != second.capture_segment or first.end - first.start != MAX_BLOCK_CHARS):
            return False
        left, right = raw[first.end - 1], raw[second.start]
        return (left == "=" and _token_character(right)
                or _token_character(left) and (right == "=" or _token_character(right)))

    priority, ordinary = [], []
    for index, window in enumerate(windows):
        tier = priority if crosses_token(window) else ordinary
        tier.append(index)
    preferred = _spread(priority, count)
    selected = sorted(preferred + _spread(ordinary, count - len(preferred)))
    return [windows[index] for index in selected]


def context_windows(baseline_items, submitted_spans, regions):
    """Link only original neighbors within one part or one observed long line."""
    payload = [item for item in baseline_items if item["field"] == "payload"]
    region_starts = tuple(start for start, _ in regions.context_spans)
    windows = []
    for first, second in zip(payload, payload[1:]):
        start, end = first["start"], second["end"]
        if (first["end"] != second["start"] or end - start > (2 * MAX_BLOCK_CHARS)
                or not first["excerpt"].strip() or not second["excerpt"].strip()):
            continue
        index = bisect_right(region_starts, start) - 1
        if (index >= 0 and end <= regions.context_spans[index][1]
                and first.get("capture_segment") == second.get("capture_segment")
                and any(left <= start < end <= right for left, right in submitted_spans)):
            windows.append({"source_ids": [first["source_id"], second["source_id"]]})
    return windows
