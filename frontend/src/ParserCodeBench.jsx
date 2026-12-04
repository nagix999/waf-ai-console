import { useEffect, useRef, useState } from "react";
import { api as adminApi } from "./api.js";
import { useConsolePreferences } from "./consolePreferences.jsx";
import NavigationAction from "./NavigationAction.jsx";
import Pagination from "./Pagination.jsx";
import ParserJsonInspector from "./ParserJsonInspector.jsx";
import ParserSourceViewer from "./ParserSourceViewer.jsx";
import { parserWorkbenchApi as api } from "./parserWorkbenchApi.js";
import { parserFieldValue } from "./parserWorkbench.js";
import { BASELINE_PARSER_ID } from "./parserManagement.js";
import "./parserManagement.css";
import "./parserCodeBench.css";

const FIELDS = [
  ["method", "메서드", "Method"], ["uri", "요청 경로", "Request path"], ["protocol", "HTTP 버전", "HTTP version"],
  ["query", "쿼리", "Query"], ["headers", "헤더", "Headers"], ["body", "본문", "Body"],
];
const STATUSES = { success: ["인식", "Recognized"], partial: ["일부 인식", "Partial"], failed: ["미인식", "Unread"] };
const MESSAGES = {
  parser_source_size_limit: ["원문이 입력 한도를 넘었습니다.", "The source exceeds the input limit."],
  parser_source_membership_changed: ["선택한 로그를 다시 골라 주세요.", "Select the log again."],
  parser_source_unreadable: ["선택한 로그를 읽지 못했습니다.", "The selected log could not be read."],
  parser_source_invalid: ["원문을 텍스트로 읽지 못했습니다.", "The source could not be read as text."],
  parser_code_input_invalid: ["원문과 비교할 파서를 확인하세요.", "Check the source and selected parsers."],
};
const WARNINGS = {
  request_line_not_recognized: ["요청 시작 줄을 읽지 못했습니다.", "The request line could not be read."],
  request_protocol_not_recognized: ["HTTP 버전을 읽지 못했습니다.", "The HTTP version could not be read."],
  request_target_not_recognized: ["요청 대상을 읽지 못했습니다.", "The request target could not be read."],
  headers_terminator_missing: ["헤더와 본문의 경계가 확인되지 않았습니다.", "The header and body boundary could not be confirmed."],
  header_line_not_recognized: ["읽지 못한 헤더 줄이 있습니다.", "Some header lines could not be read."],
  escaped_line_endings_not_decoded: ["문자로 저장된 줄바꿈을 읽지 못했습니다.", "Serialized line breaks could not be read."],
  capture_line_endings_ambiguous: ["구분 표기의 위치를 확정하기 어렵습니다.", "The separator boundaries are ambiguous."],
  capture_inspection_limit: ["헤더 인식 한도에 도달했습니다.", "The header inspection limit was reached."],
};
const LINE_ENDINGS = { escaped_crlf: "\\r\\n", escaped_lf: "\\n", octal_crlf: "#015#12 / #015#012", slash_at_slash: "/@/" };
const pageSize = 12;
const maxLogPageOffset = Math.floor(100000 / pageSize) * pageSize;
const sourceKey = type => type === "dataset" ? "dataset_version_id" : "test_run_id";
const engineLabel = engine => engine?.replace(/^generic-http-v/, "HTTP v") || "—";

function fieldText(parsed, field) {
  const value = parserFieldValue(parsed, field);
  if (Array.isArray(value)) return value.map(({ name, value }) => `${name}: ${value}`).join("\n");
  return typeof value === "string" ? value : "";
}

function fieldSpans(result, field) {
  if (result?.valid_source_spans !== true) return [];
  const spans = result.parsed?.raw_source_spans || {};
  return (field === "uri" ? spans.path || spans.request_target || [] : spans[field] || [])
    .map(([start, end]) => ({ start, end }));
}

function Comparison({ data, selected, onSelect, w }) {
  return <>
    <div className="parser-code-table">
      <table><thead><tr><th scope="col">{w("항목", "Field")}</th>{data.results.map(result => <th scope="col" key={result.engine_version}>
        {engineLabel(result.engine_version)} <span className="parser-code-state" data-status={result.parsed.parse_status}>
          {w(...(STATUSES[result.parsed.parse_status] || STATUSES.failed))}</span>
        {LINE_ENDINGS[result.parsed.capture_format?.line_endings] && <small>{w("줄바꿈", "Line breaks")} {LINE_ENDINGS[result.parsed.capture_format.line_endings]}</small>}
      </th>)}</tr></thead><tbody>{FIELDS.map(([field, ko, en]) => <tr key={field} data-changed={data.changed_fields?.includes(field)}>
        <th scope="row">{w(ko, en)}{data.changed_fields?.includes(field) && <small>{w("차이", "Differs")}</small>}</th>
        {data.results.map(result => {
          const value = fieldText(result.parsed, field);
          const active = selected?.field === field && selected?.engine === result.engine_version;
          const empty = field === "body" ? fieldSpans(result, field).length > 0 ? w("빈 본문", "Empty body") : w("미인식", "Unread") : "—";
          return <td key={result.engine_version} data-active={active}>{value ? <button className="parser-code-value" type="button"
            aria-pressed={active} aria-label={`${engineLabel(result.engine_version)} ${w(ko, en)}`}
            onClick={() => onSelect(field, result.engine_version)}>{value}</button> : empty}</td>;
        })}
      </tr>)}</tbody></table>
    </div>
    {selected && <div className="parser-code-field-detail">
      <h4>{engineLabel(selected.engine)} / {w(...FIELDS.find(row => row[0] === selected.field).slice(1))}</h4>
      <pre tabIndex={0}>{fieldText(data.results.find(row => row.engine_version === selected.engine).parsed, selected.field)}</pre>
    </div>}
    {data.results.map(result => {
      const warnings = [...new Set(result.parsed.warnings || [])].filter(code => WARNINGS[code]);
      return warnings.length > 0 && <details className="parser-code-warnings" key={result.engine_version}>
        <summary>{engineLabel(result.engine_version)} {w("읽기 제한", "Reading notes")} {warnings.length}</summary>
        <ul>{warnings.map(code => <li key={code}>{w(...WARNINGS[code])}</li>)}</ul>
      </details>;
    })}
    <details className="parser-code-warnings"><summary>{w("기술 기록", "Technical details")}</summary>
      <ParserJsonInspector value={data.results} label={w("파싱 결과 JSON", "Parsing result JSON")} />
    </details>
  </>;
}

export default function ParserCodeBench({ onReview }) {
  const { locale } = useConsolePreferences(), w = (ko, en) => locale === "en" ? en : ko;
  const [catalog, setCatalog] = useState(null), [catalogError, setCatalogError] = useState(false), [attempt, setAttempt] = useState(0);
  const [base, setBase] = useState("generic-http-v4"), [candidate, setCandidate] = useState("generic-http-v5");
  const [kind, setKind] = useState("manual"), [raw, setRaw] = useState(""), [sourceId, setSourceId] = useState("");
  const [sources, setSources] = useState(null), [logs, setLogs] = useState(null), [offset, setOffset] = useState(0), [caseId, setCaseId] = useState("");
  const [sourceError, setSourceError] = useState(false), [sourceAttempt, setSourceAttempt] = useState(0);
  const [result, setResult] = useState(null), [selected, setSelected] = useState(null), [jump, setJump] = useState(0);
  const [error, setError] = useState(""), [busy, setBusy] = useState(false), [registering, setRegistering] = useState(false);
  const work = useRef(null), active = useRef(true), rawInput = useRef(null);
  const engineOptions = catalog?.items || [];
  const limit = catalog?.limits?.source_bytes || 65536;
  const bytes = new TextEncoder().encode(raw).length;
  const changing = busy || registering;

  useEffect(() => {
    active.current = true;
    return () => { active.current = false; work.current?.abort(); };
  }, []);
  useEffect(() => {
    const controller = new AbortController();
    setCatalogError(false);
    api.codeParsers({ signal: controller.signal }).then(value => { if (!controller.signal.aborted) setCatalog(value); })
      .catch(() => { if (!controller.signal.aborted) setCatalogError(true); });
    return () => controller.abort();
  }, [attempt]);
  useEffect(() => {
    if (kind === "manual" || sources) return;
    const controller = new AbortController();
    setSourceError(false);
    api.catalog({ signal: controller.signal }).then(value => { if (!controller.signal.aborted) setSources(value); })
      .catch(() => { if (!controller.signal.aborted) setSourceError(true); });
    return () => controller.abort();
  }, [kind, sources, sourceAttempt]);
  useEffect(() => {
    if (kind === "manual" || !sourceId) return;
    const controller = new AbortController();
    setLogs(null); setSourceError(false);
    api.sourcePreview({ source: { [sourceKey(kind)]: sourceId }, max_cases: 2, limit: pageSize, offset }, { signal: controller.signal })
      .then(value => { if (!controller.signal.aborted) setLogs(value); })
      .catch(() => { if (!controller.signal.aborted) setSourceError(true); });
    return () => controller.abort();
  }, [kind, sourceId, offset, sourceAttempt]);

  function clearResult() { setResult(null); setSelected(null); setError(""); }
  function changeSource(id) { clearResult(); setSourceId(id); setCaseId(""); setOffset(0); setLogs(null); setSourceError(false); }
  async function compare(event) {
    event.preventDefault();
    if (changing || !ready) return;
    const controller = new AbortController(); work.current = controller;
    clearResult(); setBusy(true);
    const source = kind === "manual" ? { raw_payload: raw } : { source: { [sourceKey(kind)]: sourceId, case_id: caseId } };
    try {
      const response = await api.compareCode({ engine_versions: [base, candidate], ...source }, { signal: controller.signal });
      if (!controller.signal.aborted) setResult(response);
    } catch (requestError) {
      if (!controller.signal.aborted) setError(w(...(MESSAGES[requestError.message] || ["파싱 결과를 가져오지 못했습니다. 다시 시도하세요.", "Could not load the comparison. Try again."])));
    } finally {
      if (!controller.signal.aborted) setBusy(false);
    }
  }
  async function openTest() {
    if (changing || !result) return;
    setRegistering(true); setError("");
    try {
      const chosen = engineOptions.find(row => row.engine_version === candidate);
      const versionId = chosen.version_id || (candidate === BASELINE_PARSER_ID ? BASELINE_PARSER_ID : (await adminApi.createParser({
        name: chosen.name || `Generic ${engineLabel(candidate)}`, engine_version: candidate, parent_id: BASELINE_PARSER_ID,
      })).id);
      if (active.current) window.location.hash = `#evaluate/tests/new?candidate_parser_version_id=${encodeURIComponent(versionId)}`;
    } catch (requestError) {
      if (active.current) {
        setError(w("테스트용 버전을 불러오지 못했습니다. 다시 시도하세요.", "Could not prepare the version for testing. Try again."));
        setAttempt(previous => previous + 1);
      }
    } finally {
      if (active.current) setRegistering(false);
    }
  }
  const available = kind === "dataset" ? sources?.dataset_versions : sources?.test_runs;
  const ready = engineOptions.some(row => row.engine_version === base)
    && engineOptions.some(row => row.engine_version === candidate) && base !== candidate
    && (kind === "manual" ? bytes > 0 && bytes <= limit : sourceId && caseId);
  const highlights = selected ? fieldSpans(result?.results.find(row => row.engine_version === selected.engine), selected.field) : [];
  const shownRaw = result?.raw_payload;

  return <div className="parser-code-bench page-stack">
    <form className="panel parser-code-controls" onSubmit={compare} aria-busy={busy}>
      <div className="parser-code-version-row">
        <label>{w("기준 파서", "Baseline parser")}<select value={base} disabled={!catalog || changing} onChange={event => { clearResult(); setBase(event.target.value); }}>
          {engineOptions.map(row => <option key={row.engine_version} value={row.engine_version} disabled={row.engine_version === candidate}>{engineLabel(row.engine_version)}{row.active ? w(" (운영)", " (Production)") : ""}</option>)}
        </select></label>
        <label>{w("비교 파서", "Comparison parser")}<select value={candidate} disabled={!catalog || changing} onChange={event => { clearResult(); setCandidate(event.target.value); }}>
          {engineOptions.map(row => <option key={row.engine_version} value={row.engine_version} disabled={row.engine_version === base}>{engineLabel(row.engine_version)}{row.active ? w(" (운영)", " (Production)") : ""}</option>)}
        </select></label>
        <div className="parser-code-actions"><button type="submit" className="primary" disabled={!ready || changing}>{busy ? w("비교 중…", "Comparing…") : w("파싱 비교", "Compare parsing")}</button>
          {onReview ? <NavigationAction onClick={onReview}>{w("운영 검토용 비교", "Production review comparison")}</NavigationAction>
            : <NavigationAction href="#configure/parsers/legacy">{w("운영 검토용 비교", "Production review comparison")}</NavigationAction>}</div>
      </div>
      {catalogError && <p role="alert" className="error">{w("파서 목록을 불러오지 못했습니다.", "Could not load the parser list.")} <button type="button" className="text-button" onClick={() => setAttempt(value => value + 1)}>{w("다시 조회", "Retry")}</button></p>}
      {!catalog && !catalogError && <p role="status">{w("파서 목록을 불러오는 중…", "Loading parsers…")}</p>}
      {error && <p role="alert" className="error">{error}</p>}
      <div className="parser-code-grid">
        <section className="parser-code-pane" aria-label={w("원문 입력", "Log input")}>
          <div className="parser-code-pane-head"><h2>{w("로그 원문", "Raw log")}</h2>
            {result && kind === "manual" && <button type="button" className="text-button" disabled={changing} onClick={() => { clearResult(); requestAnimationFrame(() => rawInput.current?.focus()); }}>{w("입력 수정", "Edit input")}</button>}</div>
          <div className="parser-code-pane-content">
            <div className="parser-code-source-settings"><label>{w("로그 출처", "Log source")}<select value={kind} disabled={changing} onChange={event => { setKind(event.target.value); changeSource(""); }}>
              <option value="manual">{w("직접 입력", "Paste input")}</option><option value="dataset">{w("평가 데이터셋", "Evaluation Dataset")}</option><option value="test">{w("테스트 실행", "Test run")}</option>
            </select></label>
            {kind !== "manual" && <label>{kind === "dataset" ? w("데이터셋 버전", "Dataset version") : w("테스트", "Test")}<select disabled={!available || changing} value={sourceId} onChange={event => changeSource(event.target.value)}>
              <option value="">{available ? w("선택하세요", "Choose a source") : w("불러오는 중…", "Loading…")}</option>
              {(available || []).map(item => <option key={item.id} value={item.id}>{kind === "dataset" && item.dataset_name ? `${item.dataset_name} / ` : ""}{item.name}</option>)}
            </select></label>}</div>
            {sourceError && <p role="alert" className="error">{w("로그 목록을 읽지 못했습니다.", "Could not load the logs.")} <button type="button" className="text-button" onClick={() => setSourceAttempt(value => value + 1)}>{w("다시 조회", "Retry")}</button></p>}
            {kind !== "manual" && sourceId && !logs && !sourceError && <p role="status">{w("로그 목록을 불러오는 중…", "Loading logs…")}</p>}
            {kind !== "manual" && logs && <><label>{w("비교할 로그", "Log to compare")}<select value={caseId} disabled={changing} onChange={event => { clearResult(); setCaseId(event.target.value); }}>
              <option value="">{w("로그를 선택하세요", "Choose a log")}</option>
              {logs.items.map(item => <option key={item.case_id} value={item.case_id}>{item.case_name}</option>)}
            </select></label>{logs.total > pageSize && <Pagination total={Math.min(logs.total, maxLogPageOffset + pageSize)} limit={pageSize} offset={offset}
              onOffsetChange={value => { clearResult(); setCaseId(""); setOffset(value); }} disabled={changing} label={w("로그 목록 페이지", "Log list pages")} />}</>}
            {typeof shownRaw === "string" ? <ParserSourceViewer value={shownRaw} label={w("비교한 로그 원문", "Original log")}
              highlighted={highlights} jumpKey={jump} searchable /> : kind === "manual" ? <><textarea ref={rawInput} rows={10} value={raw} disabled={changing} spellCheck={false}
              aria-label={w("로그 원문", "Raw log")} aria-describedby="parser-code-size" placeholder={w("HTTP 요청이나 WAF 수집 문자열을 붙여 넣으세요.", "Paste an HTTP request or WAF capture.")}
              onChange={event => { clearResult(); setRaw(event.target.value); }} />
              <small id="parser-code-size" className={bytes > limit ? "error" : "ux-muted"}>{bytes.toLocaleString()} / {limit.toLocaleString()} B</small></> : <p className="parser-code-empty">{w("로그를 고르고 파싱 비교를 실행하면 원문이 표시됩니다.", "Choose a log and run the comparison to see its source.")}</p>}
          </div>
        </section>
        <section className="parser-code-pane" aria-label={w("파싱 비교 결과", "Parsing comparison results")}>
          <div className="parser-code-pane-head"><h2>{w("추출 결과", "Extracted fields")}</h2>
            {result && <button type="button" className="secondary" disabled={changing} onClick={openTest}>{registering ? w("버전 준비 중…", "Preparing version…") : w(`${engineLabel(candidate)}로 테스트`, `Test with ${engineLabel(candidate)}`)}</button>}</div>
          {result ? <Comparison data={result} selected={selected} onSelect={(field, engine) => { setSelected({ field, engine }); setJump(value => value + 1); }} w={w} />
            : <p className="parser-code-empty" role={busy ? "status" : undefined}>{busy ? w("선택한 두 파서로 입력을 읽고 있습니다.", "Reading the input with both parsers.") : w("파싱 비교를 실행하면 버전별로 읽은 항목을 볼 수 있습니다.", "Run a comparison to see what each version reads.")}</p>}
        </section>
      </div>
    </form>
  </div>;
}
