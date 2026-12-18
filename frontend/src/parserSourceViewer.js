// Only a verified parser partition can hide part of the log in a scoped view.
// Offsets are Python code points, including for non-BMP characters.
export function requestSections(data) {
  const row = data?.results?.find(item => item.engine_version === "generic-http-v7");
  const split = row?.parsed?.request_partition;
  if (!row?.valid_source_spans || !split || typeof data.raw_payload !== "string") return null;
  if (["ambiguous", "metadata_only"].includes(split.status)) return { status: split.status };
  if (split.status !== "separated" || !Array.isArray(split.metadata_span) || !Array.isArray(split.request_span)) return null;
  const [zero, start] = split.metadata_span, [left, end] = split.request_span;
  const raw = Array.from(data.raw_payload);
  if (zero !== 0 || !Number.isSafeInteger(start) || start <= 0 || start !== left || start >= end
      || end !== raw.length || row.parsed.raw_source_spans?.request_line?.[0]?.[0] !== start) return null;
  return { start, metadata: { text: raw.slice(0, start).join(""), length: start },
    request: { text: raw.slice(start).join(""), length: end - start } };
}

// Source offsets are Unicode code points, matching server/Python spans.
// Invalid provenance is ignored; it must never move or alter source text.
export function validSourceSpans(spans, length) {
  const seen = new Set();
  return (Array.isArray(spans) ? spans : []).filter(span => {
    if (!Number.isSafeInteger(span?.start) || !Number.isSafeInteger(span?.end) ||
        span.start < 0 || span.end <= span.start || span.end > length) return false;
    const key = `${span.start}:${span.end}`;
    if (seen.has(key)) return false;
    seen.add(key);
    return true;
  });
}

// Calculate a local scroll position, rather than Element.scrollIntoView(),
// which would also move the document or the neighboring comparison pane.
export function sourceTargetScrollTop({ scrollTop = 0, scrollHeight = 0,
  clientHeight = 0, containerTop = 0, clientTop = 0, targetTop = 0 }) {
  const values = [scrollTop, scrollHeight, clientHeight, containerTop, clientTop, targetTop];
  if (values.some(value => !Number.isFinite(value))) return 0;
  const inset = Math.min(24, Math.max(0, clientHeight / 5));
  const position = scrollTop + targetTop - containerTop - clientTop - inset;
  return Math.max(0, Math.min(Math.max(0, scrollHeight - clientHeight), position));
}
