import { useId, useLayoutEffect, useMemo, useRef } from "react";

export const PARSER_CODE_STATES = {
  success: ["인식", "Recognized"],
  partial: ["일부 인식", "Partial"],
  failed: ["미인식", "Unread"],
  unavailable: ["비교 불가", "Unavailable"],
};

export const codeParserLabel = engine => engine?.replace(/^generic-http-v/, "HTTP v") || "—";

export function filterParserLogs(items, search = "") {
  const query = search.trim().toLocaleLowerCase();
  return query ? items.filter(row => row.case_name?.toLocaleLowerCase().includes(query)) : items;
}

export function parserDatasetLogs(batch, filter, search) {
  const items = filterParserLogs(batch?.items ?? [], search);
  return filter ? items.filter(row => row.statuses[filter.engine] === filter.status) : items;
}

export const preferredParserLog = (rows, caseId) => rows.find(row => row.case_id === caseId) ?? rows[0] ?? null;

export default function ParserDatasetBatch({ batch, filter, searching, onFilter, disabled, w }) {
  const filterId = useId();
  const statuses = Object.keys(PARSER_CODE_STATES).filter(status => status !== "unavailable"
    || batch.engine_versions.some(engine => batch.counts[engine].unavailable > 0));
  const countText = count => count.toLocaleString();

  return <section className="parser-dataset-results" aria-label={w("데이터셋 비교 결과", "Dataset comparison results")}>
    <header className="parser-dataset-heading">
      <h2>{w("데이터셋 비교 결과", "Dataset comparison results")} <small>{w(`${countText(batch.total)}건`, `${countText(batch.total)} logs`)}</small></h2>
      <button type="button" className="secondary" aria-pressed={!filter && !searching} onClick={() => onFilter(null)} disabled={disabled}>{w("전체 보기", "View all")}</button>
    </header>
    <div className="parser-dataset-counts">
      {batch.engine_versions.map(engine => <div className="parser-dataset-engine" key={engine} role="group" aria-label={codeParserLabel(engine)}>
        <strong>{codeParserLabel(engine)}</strong>
        {statuses.map(status => {
          const label = w(...PARSER_CODE_STATES[status]);
          const countId = `${filterId}-${engine}-${status}`;
          return <button key={status} type="button" className="parser-dataset-filter" data-status={status}
            aria-label={`${codeParserLabel(engine)} ${label}`} aria-describedby={countId} aria-pressed={filter?.engine === engine && filter.status === status}
            onClick={() => onFilter({ engine, status })} disabled={disabled}>
            <span>{label}</span><b id={countId}>{countText(batch.counts[engine][status])}</b>
          </button>;
        })}
      </div>)}
    </div>
  </section>;
}

export function ParserLogList({ rows, caseId, search, onSearch, onSelect, statusEngine, filter, disabled, w }) {
  const id = useId();
  const listRef = useRef(null);
  const dataset = Boolean(statusEngine);
  const index = rows.findIndex(row => row.case_id === caseId);
  const scope = filter ? `${codeParserLabel(filter.engine)} / ${w(...PARSER_CODE_STATES[filter.status])}` : w("전체 로그", "All logs");
  const count = rows.length.toLocaleString();
  const options = useMemo(() => rows.map((row, position) => {
    const label = PARSER_CODE_STATES[row.statuses?.[statusEngine]];
    const name = row.case_name || w("이름 없는 로그", "Unnamed log");
    return <option key={row.case_id} value={row.case_id} title={name}>
      {position + 1}. {name}{label ? ` (${w(...label)})` : ""}
    </option>;
  }), [rows, statusEngine, w]);
  useLayoutEffect(() => {
    const list = listRef.current;
    const option = list?.selectedOptions[0];
    if (!caseId || !option) return;
    const row = option.getBoundingClientRect();
    const top = list.getBoundingClientRect().top + list.clientTop;
    const bottom = top + list.clientHeight;
    if (row.top < top) list.scrollTop -= top - row.top;
    else if (row.bottom > bottom) list.scrollTop += row.bottom - bottom;
  }, [caseId, rows]);
  return <section className="parser-code-pane parser-log-list" aria-label={w("로그 목록", "Log list")}>
    <header className="parser-code-pane-head"><h2>{w("로그 목록", "Log list")}</h2><small role="status">{w(`${count}건`, `${count} logs`)}</small></header>
    <div className="parser-log-content">
      <input type="search" value={search} maxLength={240} onChange={event => onSearch(event.target.value)} disabled={disabled}
        onKeyDown={event => { if (event.key === "Enter") event.preventDefault(); }}
        aria-controls={rows.length ? id : undefined} aria-label={w("로그 이름 검색", "Search log names")}
        placeholder={w("로그 이름 검색", "Search log names")} />
      {dataset && filter && <p className="parser-dataset-scope">{scope}</p>}
      {rows.length ? <select id={id} ref={listRef} size={Math.max(3, Math.min(8, rows.length))} className="parser-log-select" value={caseId}
        aria-label={dataset ? w("비교한 로그", "Compared log") : w("비교할 로그", "Log to compare")}
        onChange={event => onSelect(event.target.value)} disabled={disabled}>
        {!dataset && <option value="" disabled>{w("비교할 로그를 선택하세요", "Choose a log")}</option>}
        {options}
      </select> : <p className="parser-code-empty">{search.trim() ? w("검색에 맞는 로그가 없습니다.", "No logs match your search.")
        : filter ? w("이 상태에 해당하는 로그가 없습니다.", "No logs match this status.")
          : w("표시할 로그가 없습니다.", "No logs to show.")}</p>}
      {dataset && index >= 0 && <div className="parser-dataset-arrows" role="group" aria-label={w("비교 결과 이동", "Browse comparison results")}>
        <button type="button" className="secondary" onClick={() => onSelect(rows[index - 1].case_id)} disabled={disabled || index === 0}>{w("이전 로그", "Previous log")}</button>
        <span aria-live="polite">{(index + 1).toLocaleString()} / {count}</span>
        <button type="button" className="secondary" onClick={() => onSelect(rows[index + 1].case_id)} disabled={disabled || index === rows.length - 1}>{w("다음 로그", "Next log")}</button>
      </div>}
    </div>
  </section>;
}
