// Display-only paging. Positions use Unicode code points, like Python/source
// spans, not UTF-16 units. Every original character remains reachable.
const bounded = (value, fallback, maximum) => Number.isSafeInteger(value) && value > 0 ? Math.min(value, maximum) : fallback;
const wide = point => {
  const value = point.codePointAt(0);
  return value >= 0x1100 && (value <= 0x115f || value === 0x2329 || value === 0x232a ||
    value >= 0x2e80 && value <= 0xa4cf || value >= 0xac00 && value <= 0xd7a3 ||
    value >= 0xf900 && value <= 0xfaff || value >= 0xfe10 && value <= 0xfe6f ||
    value >= 0xff01 && value <= 0xff60 || value >= 0xffe0 && value <= 0xffe6 ||
    value >= 0x1f000 && value <= 0x1faff || value >= 0x20000 && value <= 0x3ffff);
};
const width = (point, column) => point === '\t' ? 4 - column % 4 : /\p{Mark}|[\u200b-\u200f\ufe0e\ufe0f]/u.test(point) ? 0 : wide(point) ? 2 : 1;

export function sourcePages(raw, { columns = 80, linesPerPage = 16 } = {}) {
  const points = Array.from(typeof raw === 'string' ? raw : '');
  const cols = bounded(columns, 80, 1000), lines = bounded(linesPerPage, 16, 200);
  if (!points.length) return [{ start: 0, end: 0, text: '' }];
  const pages = [];
  let start = 0, line = 0, column = 0;
  const finish = end => { if (end > start) pages.push({ start, end, text: points.slice(start, end).join('') }); start = end; line = 0; column = 0; };
  for (let index = 0; index < points.length; index++) {
    const point = points[index];
    if (point === '\r' || point === '\n' || point === '\u2028' || point === '\u2029') {
      if (point === '\r' && points[index + 1] === '\n') index++;
      line++; column = 0;
      if (line >= lines) finish(index + 1);
      continue;
    }
    const cells = width(point, column);
    if (column && column + cells > cols) { line++; column = 0; }
    if (line >= lines) finish(index);
    column += width(point, column);
  }
  finish(points.length);
  return pages;
}

export function sourcePageForOffset(pages, offset) {
  if (!pages?.length || !Number.isSafeInteger(offset) || offset < 0) return 0;
  let low = 0, high = pages.length - 1;
  while (low < high) {
    const middle = Math.floor((low + high) / 2);
    if (pages[middle].end <= offset) low = middle + 1;
    else high = middle;
  }
  return low;
}

export function replaceSourceSegment(raw, segment, replacement) {
  if (typeof raw !== 'string' || typeof replacement !== 'string') throw new TypeError('invalid_source_segment');
  const points = Array.from(raw);
  if (!Number.isSafeInteger(segment?.start) || !Number.isSafeInteger(segment?.end) || segment.start < 0 ||
      segment.end < segment.start || segment.end > points.length ||
      points.slice(segment.start, segment.end).join('') !== segment.text) throw new RangeError('invalid_source_segment');
  return points.slice(0, segment.start).join('') + replacement + points.slice(segment.end).join('');
}

export function findSourceMatches(raw, query, { limit = 500 } = {}) {
  if (typeof raw !== 'string' || typeof query !== 'string' || !query || query.length > raw.length) return [];
  const boundaries = new Map([[0, 0]]);
  let units = 0, pointIndex = 0;
  for (const point of raw) { units += point.length; boundaries.set(units, ++pointIndex); }
  const matches = [], maximum = bounded(limit, 500, 2000);
  for (let from = 0; from <= raw.length && matches.length < maximum;) {
    const index = raw.indexOf(query, from);
    if (index < 0) break;
    const end = index + query.length;
    if (boundaries.has(index) && boundaries.has(end)) matches.push({ start: boundaries.get(index), end: boundaries.get(end) });
    from = index + Math.max(1, query.length);
  }
  return matches;
}

export function sourcePageSegments(raw, page, highlighted = [], excluded = []) {
  const all = Array.from(typeof raw === 'string' ? raw : '');
  const start = Number.isInteger(page?.start) ? Math.max(0, Math.min(page.start, all.length)) : 0;
  const end = Number.isInteger(page?.end) ? Math.max(start, Math.min(page.end, all.length)) : all.length;
  const valid = spans => (Array.isArray(spans) ? spans : []).filter(span => Number.isInteger(span?.start) && Number.isInteger(span?.end) &&
    span.start >= 0 && span.end > span.start && span.end <= all.length && span.end > start && span.start < end);
  const marks = valid(highlighted), omissions = valid(excluded);
  const edges = [...new Set([start, end, ...[...marks, ...omissions].flatMap(span => [Math.max(start, span.start), Math.min(end, span.end)])])].sort((a, b) => a - b);
  return edges.slice(0, -1).map((left, index) => {
    const right = edges[index + 1];
    return { start: left, end: right, text: all.slice(left, right).join(''),
      highlighted: marks.some(span => left >= span.start && right <= span.end),
      excluded: omissions.some(span => left >= span.start && right <= span.end) };
  });
}
