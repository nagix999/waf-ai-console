"""Split the submitted original around verified, complete fields."""

from bisect import bisect_right

from .source_blocks import MAX_SOURCE_ITEMS
from .source_blocks_v240 import _valid_span, request_boundaries
from .evidence_source_policy_v239 import RULES_VERSION, catalog_for_source_policy


MAX_EXCERPT_CHARS = 500


def _payload_blocks(raw, spans, units, boundaries, limit):
    starts = tuple(start for start, _ in units)

    def containing_unit(cut, left, right):
        index = bisect_right(starts, cut) - 1
        if index >= 0:
            start, end = units[index]
            if left <= start < cut < end <= right:
                return start
        return None

    count = 0
    for left, right in spans:
        cursor = left
        fences = tuple(cut for cut in boundaries if left < cut < right
                       and containing_unit(cut, left, right) is None)
        while cursor < right:
            if count >= limit:
                raise ValueError("source_blocks_limit_exceeded")
            index = bisect_right(fences, cursor)
            region_end = fences[index] if index < len(fences) else right
            stop = min(cursor + MAX_EXCERPT_CHARS, region_end)
            if stop < region_end:
                midpoint = cursor + MAX_EXCERPT_CHARS // 2
                newline = max(raw.rfind("\n", midpoint, stop), raw.rfind("\r", midpoint, stop))
                if newline >= midpoint and containing_unit(newline + 1, cursor, region_end) is None:
                    stop = newline + 1
                unit_start = containing_unit(stop, cursor, region_end)
                if unit_start is not None:
                    stop = unit_start
                if stop > cursor + 1 and raw[stop - 1:stop + 1] == "\r\n":
                    stop -= 1
            yield {"source_id": f"c{count + 1}", "field": "payload",
                   "excerpt": raw[cursor:stop], "start": cursor, "end": stop}
            cursor = stop
            count += 1


def build_source_catalog(raw, spans, baseline, parsed, units, extra_boundaries, *, decoding, capture_segments):
    metadata = [item for item in baseline["items"] if item["field"] != "payload"]
    boundaries = tuple(sorted({*request_boundaries(raw, parsed), *extra_boundaries}))
    items = list(_payload_blocks(raw, spans, units, boundaries, MAX_SOURCE_ITEMS - len(metadata)))
    valid_hints = []
    for index, hint in enumerate((decoding or {}).get("items", ())):
        start, end = hint.get("start"), hint.get("end")
        if (_valid_span((start, end), 0, len(raw)) and raw[start:end] == hint.get("original")
                and any(left <= start < end <= right for left, right in spans)):
            valid_hints.append((index, start, end))
    segment_starts = tuple(start for start, _ in capture_segments)
    for item in items:
        start, end = item["start"], item["end"]
        if segment_starts:
            index = bisect_right(segment_starts, start) - 1
            if index < 0 or end > capture_segments[index][1]:
                raise ValueError("source_blocks_invalid")
            item["capture_segment"] = index + 1
        indexes = [index for index, left, right in valid_hints if left < end and start < right]
        if indexes:
            item["decoded_hint_indexes"] = indexes
    for item in metadata:
        items.append({**item, "source_id": f"c{len(items) + 1}"})
    return catalog_for_source_policy({**baseline, "items": items}, fixed_rules_version=RULES_VERSION)
