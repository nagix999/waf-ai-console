import { useEffect, useRef, useState } from "react";
import { useConsolePreferences } from "./consolePreferences.jsx";
import { parserWorkbenchApi } from "./parserWorkbenchApi.js";
import { parserWorkbenchError } from "./parserWorkbench.js";

const PAGE_SIZE = 12;
const MAX_OFFSET = 100000;

export default function ParserSourcePreview({ source, maximum, selected, onSelection, onReady, disabled }) {
  const { locale } = useConsolePreferences();
  const w = (ko, en) => locale === "en" ? en : ko;
  const [offset, setOffset] = useState(0);
  const [retry, setRetry] = useState(0);
  const [read, setRead] = useState(null);
  const [failed, setFailed] = useState(null);
  const initialized = useRef(false);
  const tableScroll = useRef(null);
  const key = offset + ":" + retry;
  const loading = read?.key !== key && failed?.key !== key;
  const error = failed?.key === key ? failed.error : null;

  useEffect(() => {
    const controller = new AbortController();
    parserWorkbenchApi.sourcePreview({ source, max_cases: maximum, limit: PAGE_SIZE, offset }, { signal: controller.signal }).then(data => {
      if (controller.signal.aborted) return;
      if (!initialized.current) {
        initialized.current = true;
        onSelection(data.recommended_case_ids);
        onReady(true);
      }
      setRead({ key, data });
    }).catch(requestError => {
      if (!controller.signal.aborted) setFailed({ key, error: requestError });
    });
    return () => controller.abort();
  }, [source, maximum, offset, key, onSelection, onReady]);
  useEffect(() => {
    tableScroll.current?.scrollTo({ top: 0 });
  }, [offset]);

  const data = read?.data;
  const rows = read?.key === key ? data.items : [];
  const pageIds = rows.map(row => row.case_id);
  const hasAll = pageIds.length > 0 && pageIds.every(id => selected.includes(id));
  const unavailable = disabled || loading || Boolean(error);
  const stateNames = {
    success: w("인식", "Recognized"), partial: w("일부 미인식", "Partial"),
    failed: w("미인식", "Unread"), unrecorded: w("미기록", "Not recorded"),
  };
  const selectedIds = new Set(selected);

  return <section className="pws-intake-preview" aria-busy={loading}>
    <header className="pws-intake-preview-head">
      <div>
        <h3>{w("사용할 로그", "Logs to use")}</h3>
        <p>{w("추천 로그에서 필요한 항목을 추가하거나 빼세요.", "Add or remove logs from the recommended selection.")}</p>
      </div>
      {data && <button type="button" className="text-button" disabled={disabled}
        onClick={() => onSelection(data.recommended_case_ids)}>
        {w("추천 로그 다시 선택", "Reselect recommended logs")}
      </button>}
    </header>
    {error && <p className="error pws-intake-preview-message" role="alert">
      {parserWorkbenchError(error, locale === "en")}{" "}
      <button type="button" className="text-button" disabled={disabled} onClick={() => setRetry(value => value + 1)}>{w("다시 조회", "Retry")}</button>
    </p>}
    {loading && <p className="pws-intake-preview-message" role="status">{w("로그 목록을 불러오는 중…", "Loading logs…")}</p>}
    {!unavailable && !rows.length && <p className="pws-intake-preview-message">{w("선택할 로그가 없습니다.", "No logs available.")}</p>}
    <div ref={tableScroll} className="pws-intake-case-scroll" hidden={!rows.length} role="region" tabIndex={0}
      aria-label={w("로그 선택 목록", "Selectable logs")}>
      <table className="pws-intake-cases">
        <caption className="sr-only">{w("사용할 로그", "Logs to use")}</caption>
        <thead><tr>
          <th scope="col"><input type="checkbox" aria-label={w("현재 페이지 로그 선택", "Select current page")}
            checked={hasAll} disabled={unavailable || (!hasAll && selected.length >= maximum)}
            onChange={event => onSelection(event.target.checked
              ? [...new Set([...selected, ...pageIds])].slice(0, maximum)
              : selected.filter(id => !pageIds.includes(id)))} /></th>
          <th scope="col">{w("로그", "Log")}</th>
          <th scope="col">{w("벤더", "Vendor")}</th>
          <th scope="col">{w("기존 파싱", "Prior status")}</th>
        </tr></thead>
        <tbody>{rows.map(row => {
          const checked = selectedIds.has(row.case_id);
          return <tr key={row.case_id} data-selected={checked}>
            <td><input type="checkbox" aria-label={row.case_name}
              checked={checked} disabled={unavailable || (!checked && selected.length >= maximum)}
              onChange={event => onSelection(event.target.checked
                ? [...selected, row.case_id]
                : selected.filter(id => id !== row.case_id))} /></td>
            <th scope="row" title={row.case_name}>
              <strong>{row.case_name}</strong>
              {row.recommended && <small>{w("추천", "Suggested")}</small>}
            </th>
            <td title={row.waf_vendor || undefined}>{row.waf_vendor || "—"}</td>
            <td><span className="pws-intake-status" data-status={row.parser_status}>
              {stateNames[row.parser_status] || stateNames.unrecorded}
            </span></td>
          </tr>;
        })}</tbody>
      </table>
    </div>
    {data && <footer className="pws-intake-preview-foot">
      <small>{data.scan_limited
        ? w(data.total.toLocaleString() + "건 중 " + data.scanned_count.toLocaleString() + "건에서 추천", "Recommendations from " + data.scanned_count.toLocaleString() + " of " + data.total.toLocaleString() + " logs")
        : w("최대 " + maximum + "건 선택", "Select up to " + maximum + " logs")}</small>
      {data.total > PAGE_SIZE && <nav aria-label={w("로그 목록 페이지", "Log list pages")}>
        <button type="button" className="secondary" disabled={disabled || loading || offset === 0}
          onClick={() => setOffset(value => Math.max(0, value - PAGE_SIZE))} aria-label={w("이전 페이지", "Previous page")}>←</button>
        <span>{Math.floor(offset / PAGE_SIZE) + 1} / {Math.ceil(data.total / PAGE_SIZE)}</span>
        <button type="button" className="secondary"
          disabled={disabled || loading || offset + PAGE_SIZE >= data.total || offset + PAGE_SIZE > MAX_OFFSET}
          onClick={() => setOffset(value => value + PAGE_SIZE)} aria-label={w("다음 페이지", "Next page")}>→</button>
      </nav>}
    </footer>}
  </section>;
}
