"""Keep verified, short body fields intact in the existing quote catalog."""

from bisect import bisect_right

from .source_blocks import MAX_BLOCK_CHARS


def body_boundaries(raw, submitted_spans, layout, baseline_items):
    """Preserve existing cuts until one would split a complete, submitted field."""
    fields = [(start, end) for start, end in layout.fields if end - start <= MAX_BLOCK_CHARS]
    if not fields:
        return ()
    baseline_cuts = [item["end"] for item in baseline_items if item["field"] == "payload"]
    field_starts = [start for start, _ in fields]
    body_start, body_end = layout.body_span
    replaced_ranges = []
    cuts = set()

    def field_at_cut(cut, left, right):
        index = bisect_right(field_starts, cut) - 1
        if index >= 0:
            start, end = fields[index]
            if left <= start < cut < end <= right:
                return start
        return None

    for start, end in submitted_spans:
        left, right = max(start, body_start), min(end, body_end)
        first_cut = bisect_right(baseline_cuts, left)
        last_cut = bisect_right(baseline_cuts, right)
        if left >= right or not any(
            field_at_cut(cut, left, right) is not None for cut in baseline_cuts[first_cut:last_cut]
        ):
            continue
        replaced_ranges.append((left, right))
        cuts.add(left)
        cursor = left
        while cursor < right:
            stop = min(cursor + MAX_BLOCK_CHARS, right)
            if stop < right:
                field_start = field_at_cut(stop, cursor, right)
                if field_start is not None and field_start > cursor:
                    stop = field_start
                elif raw[stop - 1:stop + 1] == "\r\n":
                    stop -= 1
            cuts.add(stop)
            cursor = stop

    if not replaced_ranges:
        return ()
    cuts.update(cut for cut in baseline_cuts if not any(left < cut < right for left, right in replaced_ranges))
    return tuple(sorted(cuts))
