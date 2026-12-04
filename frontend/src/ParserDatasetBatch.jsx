import { useId } from "react";
import Pagination from "./Pagination.jsx";

export const PARSER_CODE_STATES = {
  success: ["인식", "Recognized"],
  partial: ["일부 인식", "Partial"],
  failed: ["미인식", "Unread"],
  unavailable: ["비교 불가", "Unavailable"],
};

export const codeParserLabel = engine => engine?.replace(/^generic-http-v/, "HTTP v") || "—";

const pageSize = 12;

export function parserDatasetSelection(batch, filter, caseId) {
  const items = batch?.items ?? [];
  const rows = filter ? items.filter(row => row.statuses[filter.engine] === filter.status) : items;
  const index = rows.length ? Math.max(0, rows.findIndex(row => row.case_id === caseId)) : -1;
  return { rows, index, current: rows[index] || null };
}

export default function ParserDatasetBatch({ batch, filter, selection, onFilter, onSelect, disabled, w }) {
  const filterId = useId();
  const { rows, index, current } = selection;
  const offset = index < 0 ? 0 : Math.floor(index / pageSize) * pageSize;
  const statuses = Object.keys(PARSER_CODE_STATES).filter(status => status !== "unavailable"
    || batch.engine_versions.some(engine => batch.counts[engine].unavailable > 0));
  const statusEngine = filter?.engine || batch.engine_versions.at(-1);
  const countText = count => count.toLocaleString();

  return <section className="parser-dataset-results" aria-label={w("데이터셋 비교 결과", "Dataset comparison results")}>
    <header className="parser-dataset-heading">
      <h2>{w("데이터셋 비교 결과", "Dataset comparison results")} <small>{w(`${countText(batch.total)}건`, `${countText(batch.total)} logs`)}</small></h2>
      <button type="button" className="secondary" aria-pressed={!filter} onClick={() => onFilter(null)} disabled={disabled}>{w("전체 보기", "View all")}</button>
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
    <p className="parser-dataset-scope" role="status">
      {filter ? `${codeParserLabel(filter.engine)} / ${w(...PARSER_CODE_STATES[filter.status])}` : w("전체 로그", "All logs")}
      {" "}{w(`${countText(rows.length)}건`, `${countText(rows.length)} logs`)}
    </p>
    {current ? <><div className="parser-dataset-navigation">
      <label>{w("비교한 로그", "Compared log")}<select value={current.case_id} onChange={event => onSelect(event.target.value)} disabled={disabled}>
        {rows.slice(offset, offset + pageSize).map((row, position) => {
          const label = PARSER_CODE_STATES[row.statuses[statusEngine]];
          return <option key={row.case_id} value={row.case_id}>{offset + position + 1}. {row.case_name}{label ? ` (${w(...label)})` : ""}</option>;
        })}
      </select></label>
      <div className="parser-dataset-arrows" role="group" aria-label={w("비교 결과 이동", "Browse comparison results")}>
        <button type="button" className="secondary" onClick={() => onSelect(rows[index - 1].case_id)} disabled={disabled || index === 0}>{w("이전 로그", "Previous log")}</button>
        <span aria-live="polite">{countText(index + 1)} / {countText(rows.length)}</span>
        <button type="button" className="secondary" onClick={() => onSelect(rows[index + 1].case_id)} disabled={disabled || index === rows.length - 1}>{w("다음 로그", "Next log")}</button>
      </div>
    </div>
    {rows.length > pageSize && <Pagination total={rows.length} limit={pageSize} offset={offset}
      onOffsetChange={value => onSelect(rows[value].case_id)} label={w("비교 결과 페이지", "Comparison pages")} disabled={disabled} />}</>
      : <p className="parser-code-empty">{w("이 상태에 해당하는 로그가 없습니다.", "No logs match this status.")}</p>}
  </section>;
}
