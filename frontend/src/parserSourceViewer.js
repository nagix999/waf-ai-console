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
