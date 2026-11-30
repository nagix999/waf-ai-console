import { useEffect, useMemo, useRef, useState } from "react";
import { useConsolePreferences } from "./consolePreferences.jsx";
import { sourcePages, sourcePageForOffset, sourcePageSegments, findSourceMatches } from "./parserSourcePaging.js";

// Display-only pagination. Source positions remain Unicode code-point positions;
// neither the original payload nor server extraction results are transformed.
export default function ParserSourcePager({ value = "", label, highlighted = [], excluded = [], jumpKey, searchable = false, className = "", onExpand }) {
  const { locale } = useConsolePreferences(), w = (ko, en) => locale === "en" ? en : ko;
  const box = useRef(null), [budget, setBudget] = useState({ columns: 64, linesPerPage: 12 });
  const [page, setPage] = useState(0), [query, setQuery] = useState(""), [match, setMatch] = useState(0), [excerpt, setExcerpt] = useState(0);
  const raw = typeof value === "string" ? value : "", pages = useMemo(() => sourcePages(raw, budget), [raw, budget]);
  const pageIndex = Math.min(page, Math.max(0, pages.length - 1)), current = pages[pageIndex];
  const matches = useMemo(() => query ? findSourceMatches(raw, query) : [], [raw, query]);
  const matchIndex = Math.min(match, Math.max(0, matches.length - 1));
  useEffect(() => {
    const element = box.current;
    if (!element || typeof ResizeObserver === "undefined") return;
    const measure = () => {
      const style = getComputedStyle(element), fontSize = parseFloat(style.fontSize) || 12, lineHeight = parseFloat(style.lineHeight) || 20;
      const width = element.clientWidth - (parseFloat(style.paddingLeft) || 0) - (parseFloat(style.paddingRight) || 0) - 3;
      const height = element.clientHeight - (parseFloat(style.paddingTop) || 0) - (parseFloat(style.paddingBottom) || 0) - 3;
      // A final preserved newline can create an extra visual line in <pre>.
      const next = { columns: Math.max(10, Math.floor(width / (fontSize * .64))), linesPerPage: Math.max(1, Math.floor(height / lineHeight) - 1) };
      setBudget(old => old.columns === next.columns && old.linesPerPage === next.linesPerPage ? old : next);
    };
    const observer = new ResizeObserver(measure); observer.observe(element); measure();
    return () => observer.disconnect();
  }, []);
  const positions = useMemo(() => { const size = Array.from(raw).length; return highlighted.filter(span => Number.isInteger(span?.start) && Number.isInteger(span?.end) && span.start >= 0 && span.end > span.start && span.end <= size); }, [highlighted, raw]);
  useEffect(() => { setExcerpt(0); if (positions.length) setPage(sourcePageForOffset(pages, positions[0].start)); }, [jumpKey]);
  useEffect(() => { if (positions.length && jumpKey) setPage(sourcePageForOffset(pages, positions[Math.min(excerpt, positions.length - 1)].start)); }, [budget.columns, budget.linesPerPage]);
  function jumpMatch(next) { if (!matches.length) return; const index = (next + matches.length) % matches.length; setMatch(index); setPage(sourcePageForOffset(pages, matches[index].start)); }
  function jumpExcerpt(next) { if (!positions.length) return; const index = (next + positions.length) % positions.length; setExcerpt(index); setPage(sourcePageForOffset(pages, positions[index].start)); }
  const marks = [...positions, ...(query && matches[matchIndex] ? [matches[matchIndex]] : [])];
  const segments = current ? sourcePageSegments(raw, current, marks, excluded) : [];
  return <div className={`pw-source-pager ${className}`}>
    {searchable && <div className="pw-source-search"><label><span className="sr-only">{w("원문 검색", "Find in source")}</span><input type="search" value={query} maxLength={256} placeholder={w("원문에서 찾기", "Find in source")} onChange={event => { const next = event.target.value; setQuery(next); setMatch(0); const first = next ? findSourceMatches(raw, next)[0] : null; if (first) setPage(sourcePageForOffset(pages, first.start)); }} onKeyDown={event => { if (event.key === "Enter") { event.preventDefault(); jumpMatch(matchIndex + (event.shiftKey ? -1 : 1)); } }} /></label>{query && <><span role="status">{matches.length ? `${matchIndex + 1} / ${matches.length}` : w("일치 없음", "No matches")}</span><button type="button" className="secondary" disabled={!matches.length} aria-label={w("이전 검색 결과", "Previous search match")} onClick={() => jumpMatch(matchIndex - 1)}>↑</button><button type="button" className="secondary" disabled={!matches.length} aria-label={w("다음 검색 결과", "Next search match")} onClick={() => jumpMatch(matchIndex + 1)}>↓</button></>}{onExpand && <button type="button" className="text-button" onClick={onExpand}>{w("확대", "Expand")}</button>}</div>}
    <pre ref={box} className="pw-raw-source" aria-label={label} tabIndex={0}>{raw ? segments.map((part, index) => {
      const searchHit = query && matches[matchIndex] && part.start >= matches[matchIndex].start && part.end <= matches[matchIndex].end;
      return part.highlighted || part.excluded ? <mark key={index} className={part.excluded ? "pw-excluded-source" : searchHit ? "pw-source-search-match" : undefined}>{part.text}</mark> : part.text;
    }) : w("표시할 값이 없습니다.", "No value available.")}</pre>
    <div className="pw-source-navigation"><div>{positions.length > 0 ? <><span>{w("원문 연결", "Source link")} {Math.min(excerpt + 1, positions.length)} / {positions.length}</span><button type="button" className="text-button" disabled={positions.length < 2} onClick={() => jumpExcerpt(excerpt - 1)} aria-label={w("이전 발췌", "Previous excerpt")}>‹</button><button type="button" className="text-button" disabled={positions.length < 2} onClick={() => jumpExcerpt(excerpt + 1)} aria-label={w("다음 발췌", "Next excerpt")}>›</button></> : <span>{w("원문 그대로", "Unchanged source")}</span>}</div><div role="group" aria-label={`${label} ${w("구간 이동", "segments")}`}><button type="button" className="secondary" disabled={pageIndex <= 0} onClick={() => setPage(pageIndex - 1)} aria-label={`${label} ${w("이전 구간", "previous segment")}`}>←</button><label><span className="sr-only">{w("구간 번호", "Segment number")}</span><select value={pageIndex} onChange={event => setPage(Number(event.target.value))}>{pages.map((item, index) => <option key={index} value={index}>{index + 1} / {pages.length}</option>)}</select></label><button type="button" className="secondary" disabled={pageIndex >= pages.length - 1} onClick={() => setPage(pageIndex + 1)} aria-label={`${label} ${w("다음 구간", "next segment")}`}>→</button></div></div>
  </div>;
}
