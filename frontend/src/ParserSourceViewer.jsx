import { useId, useLayoutEffect, useMemo, useRef, useState } from "react";
import { useConsolePreferences } from "./consolePreferences.jsx";
import { findSourceMatches, sourcePageSegments } from "./parserSourcePaging.js";
import { sourceTargetScrollTop, validSourceSpans } from "./parserSourceViewer.js";

// Display-only full text. Each viewer owns its native scroll container;
// rendering, search, and verified highlights never modify the source value.
export default function ParserSourceViewer({ value = "", label, highlighted = [], excluded = [],
  jumpKey, resetKey, searchable = false, className = "", onExpand, emptyLabel }) {
  const { locale } = useConsolePreferences(), w = (ko, en) => locale === "en" ? en : ko;
  const sourceId = useId(), box = useRef(null), anchors = useRef(new Map()), pendingReveal = useRef(null);
  const [query, setQuery] = useState(""), [match, setMatch] = useState(0), [excerpt, setExcerpt] = useState(0);
  const [navigation, setNavigation] = useState(null);
  const raw = typeof value === "string" ? value : "";
  const length = useMemo(() => Array.from(raw).length, [raw]);
  const positions = validSourceSpans(highlighted, length), omissions = validSourceSpans(excluded, length);
  const positionKey = positions.map(span => `${span.start}:${span.end}`).join(",");
  const omissionKey = omissions.map(span => `${span.start}:${span.end}`).join(",");
  const found = useMemo(() => query ? findSourceMatches(raw, query, { limit: 501 }) : [], [raw, query]);
  const matches = found.slice(0, 500), hasMoreMatches = found.length > 500;
  const matchIndex = Math.min(match, Math.max(0, matches.length - 1));
  const activeMatch = matches[matchIndex];
  const segments = useMemo(() => sourcePageSegments(raw, { start: 0, end: length },
    [...positions, ...(activeMatch ? [activeMatch] : [])], omissions),
  [raw, length, positionKey, omissionKey, activeMatch?.start, activeMatch?.end]);

  function reveal(start) {
    const container = box.current, target = anchors.current.get(start);
    if (!container || !target) return;
    if (!container.clientHeight) { pendingReveal.current = start; return; }
    pendingReveal.current = null;
    container.scrollTop = sourceTargetScrollTop({ scrollTop: container.scrollTop,
      scrollHeight: container.scrollHeight, clientHeight: container.clientHeight,
      containerTop: container.getBoundingClientRect().top, clientTop: container.clientTop,
      targetTop: target.getBoundingClientRect().top });
  }

  // Only a deliberate case/field/source change resets the position. Identical
  // refreshes and newly allocated span arrays leave both pane scrolls intact.
  useLayoutEffect(() => {
    setExcerpt(0); setMatch(0);
    pendingReveal.current = null;
    if (positions.length) reveal(positions[0].start);
    else if (box.current) box.current.scrollTop = 0;
  }, [raw, resetKey, jumpKey]);
  // Native dialogs retain their children while closed. Fulfill only a deferred
  // source jump when the pane becomes visible, never reset on ordinary resize.
  useLayoutEffect(() => {
    const container = box.current;
    if (!container || typeof ResizeObserver === "undefined") return;
    const observer = new ResizeObserver(() => {
      if (pendingReveal.current != null && container.clientHeight) reveal(pendingReveal.current);
    });
    observer.observe(container);
    return () => observer.disconnect();
  }, []);
  useLayoutEffect(() => {
    if (navigation?.raw !== raw) return;
    const start = Number.isSafeInteger(navigation?.start) ? navigation.start
      : navigation?.query === query ? matches[0]?.start : undefined;
    if (Number.isSafeInteger(start)) reveal(start);
  }, [navigation]);

  function navigate(start) { setNavigation(previous => ({ start, raw, sequence: (previous?.sequence || 0) + 1 })); }
  function changeQuery(next) {
    setQuery(next); setMatch(0);
    // Use the memoized search after rendering; do not build a second full
    // code-point index on every keystroke in a long payload.
    setNavigation(previous => ({ query: next, raw, sequence: (previous?.sequence || 0) + 1 }));
  }
  function jumpMatch(next) {
    if (!matches.length) return;
    const index = (next + matches.length) % matches.length;
    setMatch(index); navigate(matches[index].start);
  }
  function jumpExcerpt(next) {
    if (!positions.length) return;
    const index = (next + positions.length) % positions.length;
    setExcerpt(index); navigate(positions[index].start);
  }

  return <div className={`pw-source-viewer${searchable || onExpand ? " pw-source-viewer-tools" : ""} ${className}`}>
    {(searchable || onExpand) && <div className="pw-source-search">
      {searchable && <label><span className="sr-only">{w("원문 검색", "Find in source")}</span>
        <input type="search" value={query} maxLength={256} aria-controls={sourceId}
          placeholder={w("원문에서 찾기", "Find in source")} onChange={event => changeQuery(event.target.value)}
          onKeyDown={event => { if (event.key === "Enter") { event.preventDefault(); jumpMatch(matchIndex + (event.shiftKey ? -1 : 1)); } }} />
      </label>}
      {searchable && query && <><span role="status" aria-live="polite">{matches.length
        ? `${matchIndex + 1} / ${matches.length}${hasMoreMatches ? "+" : ""}` : w("일치 없음", "No matches")}</span>
        <button type="button" className="secondary" disabled={!matches.length} aria-label={w("이전 검색 결과", "Previous search match")} onClick={() => jumpMatch(matchIndex - 1)}>↑</button>
        <button type="button" className="secondary" disabled={!matches.length} aria-label={w("다음 검색 결과", "Next search match")} onClick={() => jumpMatch(matchIndex + 1)}>↓</button></>}
      {onExpand && <button type="button" className="text-button" onClick={onExpand}>{w("확대", "Expand")}</button>}
    </div>}
    <pre id={sourceId} ref={box} className="pw-raw-source" aria-label={label} tabIndex={0}>{raw ? segments.map(part => {
      const searchHit = activeMatch && part.start >= activeMatch.start && part.end <= activeMatch.end;
      const props = { "data-source-start": part.start,
        ref: element => { if (element) anchors.current.set(part.start, element); else anchors.current.delete(part.start); } };
      return part.highlighted || part.excluded ? <mark key={part.start} {...props}
        className={[part.excluded && "pw-excluded-source", searchHit && "pw-source-search-match"].filter(Boolean).join(" ") || undefined}>{part.text}</mark>
        : <span key={part.start} {...props}>{part.text}</span>;
    }) : <span className="pw-source-empty">{emptyLabel || w("표시할 값이 없습니다.", "No value available.")}</span>}</pre>
    {positions.length > 0 && <div className="pw-source-navigation"><div>
      <span>{w("원문 연결", "Source link")} {Math.min(excerpt + 1, positions.length)} / {positions.length}</span>
      {positions.length > 1 && <><button type="button" className="text-button" onClick={() => jumpExcerpt(excerpt - 1)} aria-label={w("이전 발췌", "Previous excerpt")}>‹</button>
        <button type="button" className="text-button" onClick={() => jumpExcerpt(excerpt + 1)} aria-label={w("다음 발췌", "Next excerpt")}>›</button></>}
    </div></div>}
  </div>;
}
