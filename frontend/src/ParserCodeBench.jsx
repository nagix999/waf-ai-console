import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { api as adminApi } from "./api.js";
import { useConsolePreferences } from "./consolePreferences.jsx";
import NavigationAction from "./NavigationAction.jsx";
import ParserJsonInspector from "./ParserJsonInspector.jsx";
import ParserDatasetBatch, { ParserLogList, codeParserLabel as engineLabel, PARSER_CODE_STATES as STATUSES,
  filterParserLogs, parserDatasetLogs, preferredParserLog } from "./ParserDatasetBatch.jsx";
import ParserSourceViewer from "./ParserSourceViewer.jsx";
import { parserWorkbenchApi as api } from "./parserWorkbenchApi.js";
import { parserFieldValue } from "./parserWorkbench.js";
import "./parserManagement.css";
import "./parserCodeBench.css";

const FIELDS = [
  ["method", "메서드", "Method"], ["uri", "요청 경로", "Request path"], ["protocol", "HTTP 버전", "HTTP version"],
  ["query", "쿼리", "Query"], ["headers", "헤더", "Headers"], ["body", "본문", "Body"],
];
const MESSAGES = {
  parser_source_size_limit: ["원문이 입력 한도를 넘었습니다.", "The source exceeds the input limit."],
  parser_source_membership_changed: ["선택한 로그를 다시 골라 주세요.", "Select the log again."],
  parser_source_unreadable: ["선택한 로그를 읽지 못했습니다.", "The selected log could not be read."],
  parser_workbench_data_unreadable: ["저장된 원문을 읽지 못했습니다.", "The stored source could not be read."],
  parser_dataset_version_unavailable: ["데이터셋 버전을 다시 선택하세요.", "Choose the dataset version again."],
  parser_dataset_version_not_found: ["선택한 데이터셋 버전을 찾을 수 없습니다.", "The selected dataset version could not be found."],
  parser_test_run_not_found: ["선택한 테스트를 찾을 수 없습니다.", "The selected test run could not be found."],
  parser_test_run_too_large: ["이 테스트의 로그 수가 비교 목록 한도를 넘었습니다.", "This test run exceeds the log list limit."],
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

function hasQuerylessTarget(result, raw) {
  if (typeof raw !== "string") return false;
  const [range, other] = fieldSpans(result, "request_target");
  if (!range || other || !Number.isInteger(range.start) || !Number.isInteger(range.end)
      || range.start < 0 || range.end <= range.start) return false;
  const characters = Array.from(raw);
  return range.end <= characters.length && !characters.slice(range.start, range.end).includes("?");
}

function Comparison({ data, selected, onSelect, w }) {
  return <>
    <div className="parser-code-table">
      <table><thead><tr><th scope="col">{w("항목", "Field")}</th>{data.results.map(result => {
        const status = result.comparison_status || result.parsed.parse_status;
        const lineEnding = LINE_ENDINGS[result.parsed.capture_format?.line_endings];
        return <th scope="col" key={result.engine_version}>
          {engineLabel(result.engine_version)} <span className="parser-code-state" data-status={status}>
            {w(...(STATUSES[status] || STATUSES.failed))}</span>
          {lineEnding && <small>{w("줄바꿈", "Line breaks")} {lineEnding}</small>}
        </th>;
      })}</tr></thead><tbody>{FIELDS.map(([field, ko, en]) => <tr key={field} data-changed={data.changed_fields?.includes(field)}>
        <th scope="row">{w(ko, en)}{data.changed_fields?.includes(field) && <small>{w("차이", "Differs")}</small>}</th>
        {data.results.map(result => {
          const status = field === "body" || field === "query" ? result.parsed[`${field}_status`] : null;
          const value = status === "absent" || status === "unrecognized" ? "" : fieldText(result.parsed, field);
          const active = selected?.field === field && selected?.engine === result.engine_version;
          let empty = "—";
          if (field === "body" && !value) {
            const absent = status === "absent" || (status == null && fieldSpans(result, field).length > 0);
            empty = absent ? w("본문 없음", "No body") : w("미인식", "Unread");
          } else if (field === "query" && !value) {
            const absent = status === "absent" || (status == null && hasQuerylessTarget(result, data.raw_payload));
            empty = absent ? w("쿼리 없음", "No query") : w("미인식", "Unread");
          }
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
  const { locale } = useConsolePreferences();
  const w = useCallback((ko, en) => locale === "en" ? en : ko, [locale]);
  const [catalog, setCatalog] = useState(null), [catalogError, setCatalogError] = useState(false), [attempt, setAttempt] = useState(0);
  const [base, setBase] = useState("generic-http-v5"), [candidate, setCandidate] = useState("generic-http-v6");
  const [kind, setKind] = useState("manual"), [raw, setRaw] = useState(""), [sourceId, setSourceId] = useState("");
  const [sources, setSources] = useState(null), [logs, setLogs] = useState(null), [caseId, setCaseId] = useState("");
  const [logSearch, setLogSearch] = useState("");
  const [sourceError, setSourceError] = useState(""), [sourceAttempt, setSourceAttempt] = useState(0);
  const [result, setResult] = useState(null), [selected, setSelected] = useState(null), [jump, setJump] = useState(0);
  const [batch, setBatch] = useState(null), [batchFilter, setBatchFilter] = useState(null), [batchCaseId, setBatchCaseId] = useState("");
  const [detail, setDetail] = useState(null), [detailAttempt, setDetailAttempt] = useState(0);
  const [error, setError] = useState(""), [busy, setBusy] = useState(false), [registering, setRegistering] = useState(false);
  const work = useRef(null), active = useRef(true), rawInput = useRef(null);
  const engineOptions = catalog?.items || [];
  const limit = catalog?.limits?.source_bytes || 65536;
  const bytes = new TextEncoder().encode(raw).length;
  const changing = busy || registering;
  const datasetMode = kind === "dataset";
  const batchLogs = useMemo(() => parserDatasetLogs(batch, batchFilter, logSearch), [batch, batchFilter, logSearch]);
  const testLogs = useMemo(() => filterParserLogs(logs?.items ?? [], logSearch), [logs, logSearch]);
  const batchCase = preferredParserLog(batchLogs, batchCaseId);
  const batchCaseError = batchCase?.error_code;
  const detailCaseId = batchCaseError ? null : batchCase?.case_id;
  const detailKey = batch && detailCaseId ? `${detailCaseId}:${detailAttempt}` : null;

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
    setSourceError("");
    api.catalog({ signal: controller.signal }).then(value => { if (!controller.signal.aborted) setSources(value); })
      .catch(() => { if (!controller.signal.aborted) setSourceError("catalog_unavailable"); });
    return () => controller.abort();
  }, [kind, sources, sourceAttempt]);
  useEffect(() => {
    if (kind !== "test" || !sourceId) return;
    const controller = new AbortController();
    setLogs(null); setSourceError("");
    api.codeTestLogs(sourceId, { signal: controller.signal }).then(value => {
      if (!controller.signal.aborted) setLogs(value);
    }).catch(requestError => {
      if (!controller.signal.aborted) setSourceError(requestError.message || "catalog_unavailable");
    });
    return () => controller.abort();
  }, [kind, sourceId, sourceAttempt]);
  useEffect(() => {
    if (!detailKey) return;
    const controller = new AbortController();
    api.compareCode({ engine_versions: batch.engine_versions,
      source: { dataset_version_id: batch.dataset_version_id, case_id: detailCaseId } }, { signal: controller.signal }).then(value => {
      if (controller.signal.aborted) return;
      if (value.source?.case_id !== detailCaseId) throw new Error("parser_source_membership_changed");
      setDetail({ key: detailKey, value });
    }).catch(requestError => {
      if (!controller.signal.aborted) setDetail({ key: detailKey, error: requestError.message });
    });
    return () => controller.abort();
  }, [batch, detailCaseId, detailKey]);

  function clearResult() {
    setResult(null); setBatch(null); setBatchFilter(null); setBatchCaseId(""); setDetail(null); setSelected(null); setError("");
  }
  function changeSource(id) { clearResult(); setSourceId(id); setCaseId(""); setLogSearch(""); setLogs(null); setSourceError(""); }
  function selectBatchCase(id) {
    if (id !== batchCase?.case_id) setSelected(null);
    setBatchCaseId(id);
  }
  function updateBatchSelection(filter, search) {
    const current = preferredParserLog(parserDatasetLogs(batch, filter, search), batchCase?.case_id || batchCaseId);
    if (current) selectBatchCase(current.case_id);
    else setSelected(null);
  }
  function filterBatch(filter) {
    const search = filter ? logSearch : "";
    updateBatchSelection(filter, search);
    setLogSearch(search);
    setBatchFilter(filter);
  }
  function selectTestCase(id) { clearResult(); setCaseId(id); }
  function searchLogs(search) {
    if (batch) updateBatchSelection(batchFilter, search);
    else if (caseId && !filterParserLogs(logs?.items ?? [], search).some(row => row.case_id === caseId)) selectTestCase("");
    setLogSearch(search);
  }
  async function compare(event) {
    event.preventDefault();
    if (changing || !ready) return;
    const controller = new AbortController(); work.current = controller;
    clearResult(); setBusy(true);
    try {
      const engine_versions = [base, candidate];
      if (datasetMode) {
        setLogSearch("");
        const response = await api.compareCodeDataset({ dataset_version_id: sourceId, engine_versions }, { signal: controller.signal });
        if (!controller.signal.aborted) setBatch(response);
      } else {
        const source = kind === "manual" ? { raw_payload: raw } : { source: { test_run_id: sourceId, case_id: caseId } };
        const response = await api.compareCode({ engine_versions, ...source }, { signal: controller.signal });
        if (!controller.signal.aborted) setResult(response);
      }
    } catch (requestError) {
      if (!controller.signal.aborted) setError(w(...(MESSAGES[requestError.message] || ["파싱 결과를 가져오지 못했습니다. 다시 시도하세요.", "Could not load the comparison. Try again."])));
    } finally {
      if (!controller.signal.aborted) setBusy(false);
    }
  }
  async function openTest() {
    if (changing || !hasComparison) return;
    setRegistering(true); setError("");
    try {
      const chosen = engineOptions.find(row => row.engine_version === candidate);
      const versionId = chosen.version_id ?? (await adminApi.bundledParserCandidates()).bundled_versions
        .find(row => row.engine_version === candidate)?.id;
      if (!versionId) throw new Error("parser_version_unavailable");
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
    && (kind === "manual" ? bytes > 0 && bytes <= limit : sourceId && (datasetMode || caseId));
  const currentDetail = detailKey && detail?.key === detailKey ? detail : null;
  const comparison = datasetMode ? currentDetail?.value : result;
  const hasComparison = Boolean(comparison || batch && batch.total > batch.counts[candidate].unavailable);
  const detailLoading = Boolean(detailKey && !currentDetail);
  const detailError = batchCaseError || currentDetail?.error;
  const highlights = selected ? fieldSpans(comparison?.results.find(row => row.engine_version === selected.engine), selected.field) : [];
  const shownRaw = comparison?.raw_payload;
  const hasLogs = Boolean(batch || (kind === "test" && sourceId));
  let sourcePlaceholder = w("로그를 고르고 파싱 비교를 실행하면 원문이 표시됩니다.", "Choose a log and run the comparison to see its source.");
  if (datasetMode) {
    sourcePlaceholder = w("버전을 선택하면 데이터셋의 모든 로그를 비교할 수 있습니다.", "Select a version to compare every log in the dataset.");
    if (batch && detailLoading) sourcePlaceholder = w("선택한 로그의 원문을 불러오는 중입니다.", "Loading the selected log’s source.");
    else if (batch) sourcePlaceholder = w("표시할 원문이 없습니다.", "No source to show.");
    else if (busy) sourcePlaceholder = w("데이터셋 비교가 끝나면 로그를 선택할 수 있습니다.", "You can select a log once the comparison finishes.");
  }
  let comparisonPlaceholder = w("파싱 비교를 실행하면 버전별로 읽은 항목을 볼 수 있습니다.", "Run a comparison to see what each version reads.");
  if (detailLoading) comparisonPlaceholder = w("선택한 로그를 읽고 있습니다.", "Reading the selected log.");
  else if (batch) comparisonPlaceholder = w("표시할 추출 결과가 없습니다.", "No extracted fields to show.");
  else if (busy) comparisonPlaceholder = datasetMode ? w("데이터셋의 모든 로그를 비교하고 있습니다.", "Comparing all logs in the dataset.")
    : w("선택한 두 파서로 입력을 읽고 있습니다.", "Reading the input with both parsers.");

  return <div className="parser-code-bench page-stack">
    <form className="panel parser-code-controls" onSubmit={compare} aria-busy={busy}>
      <div className="parser-code-version-row" data-saved={kind !== "manual"}>
        <label>{w("로그 출처", "Log source")}<select value={kind} disabled={changing} onChange={event => { setKind(event.target.value); changeSource(""); }}>
          <option value="manual">{w("직접 입력", "Paste input")}</option><option value="dataset">{w("평가 데이터셋", "Evaluation Dataset")}</option><option value="test">{w("테스트 실행", "Test run")}</option>
        </select></label>
        {kind !== "manual" && <label>{datasetMode ? w("데이터셋 버전", "Dataset version") : w("테스트", "Test")}<select disabled={!available || changing} value={sourceId} onChange={event => changeSource(event.target.value)}>
          <option value="">{available ? w("선택하세요", "Choose a source") : w("불러오는 중…", "Loading…")}</option>
          {(available || []).map(item => <option key={item.id} value={item.id}>{datasetMode && item.dataset_name ? `${item.dataset_name} / ` : ""}{item.name}</option>)}
        </select></label>}
        <label>{w("기준 파서", "Baseline parser")}<select value={base} disabled={!catalog || changing} onChange={event => { clearResult(); setBase(event.target.value); }}>
          {engineOptions.map(row => <option key={row.engine_version} value={row.engine_version} disabled={row.engine_version === candidate}>{engineLabel(row.engine_version)}{row.active ? w(" (운영)", " (Production)") : ""}</option>)}
        </select></label>
        <label>{w("비교 파서", "Comparison parser")}<select value={candidate} disabled={!catalog || changing} onChange={event => { clearResult(); setCandidate(event.target.value); }}>
          {engineOptions.map(row => <option key={row.engine_version} value={row.engine_version} disabled={row.engine_version === base}>{engineLabel(row.engine_version)}{row.active ? w(" (운영)", " (Production)") : ""}</option>)}
        </select></label>
        <div className="parser-code-actions"><button type="submit" className="primary" disabled={!ready || changing}>{busy ? w("비교 중…", "Comparing…") : datasetMode ? w("데이터셋 전체 비교", "Compare full dataset") : w("파싱 비교", "Compare parsing")}</button>
          {onReview ? <NavigationAction onClick={onReview}>{w("운영 검토용 비교", "Production review comparison")}</NavigationAction>
            : <NavigationAction href="#configure/parsers/legacy">{w("운영 검토용 비교", "Production review comparison")}</NavigationAction>}</div>
      </div>
      {catalogError && <p role="alert" className="error">{w("파서 목록을 불러오지 못했습니다.", "Could not load the parser list.")} <button type="button" className="text-button" onClick={() => setAttempt(value => value + 1)}>{w("다시 조회", "Retry")}</button></p>}
      {!catalog && !catalogError && <p role="status">{w("파서 목록을 불러오는 중…", "Loading parsers…")}</p>}
      {sourceError && <p role="alert" className="error">{w(...(MESSAGES[sourceError] || ["로그 목록을 읽지 못했습니다.", "Could not load the logs."]))} <button type="button" className="text-button" onClick={() => setSourceAttempt(value => value + 1)}>{w("다시 조회", "Retry")}</button></p>}
      {error && <p role="alert" className="error">{error}</p>}
      {batch && <ParserDatasetBatch batch={batch} filter={batchFilter} searching={Boolean(logSearch.trim())}
        disabled={registering} w={w} onFilter={filterBatch} />}
      <div className="parser-code-grid" data-has-logs={hasLogs}>
        {batch && <ParserLogList rows={batchLogs} caseId={batchCase?.case_id || ""} search={logSearch} onSearch={searchLogs}
          onSelect={selectBatchCase} filter={batchFilter} statusEngine={batchFilter?.engine || batch.engine_versions.at(-1)} disabled={registering} w={w} />}
        {kind === "test" && sourceId && (logs ? <ParserLogList rows={testLogs} caseId={caseId} search={logSearch}
          onSearch={searchLogs} onSelect={selectTestCase} disabled={changing} w={w} /> : <section className="parser-code-pane parser-log-list" aria-label={w("로그 목록", "Log list")}>
          <header className="parser-code-pane-head"><h2>{w("로그 목록", "Log list")}</h2></header>
          <p className="parser-code-empty" role={sourceError ? undefined : "status"}>
            {sourceError ? w("표시할 로그가 없습니다.", "No logs to show.") : w("로그 목록을 불러오는 중…", "Loading logs…")}</p>
        </section>)}
        <section className="parser-code-pane" aria-label={w("원문 입력", "Log input")}>
          <div className="parser-code-pane-head"><h2>{w("로그 원문", "Raw log")}</h2>
            {result && kind === "manual" && <button type="button" className="text-button" disabled={changing} onClick={() => { clearResult(); requestAnimationFrame(() => rawInput.current?.focus()); }}>{w("입력 수정", "Edit input")}</button>}</div>
          <div className="parser-code-pane-content">
            {typeof shownRaw === "string" ? <ParserSourceViewer value={shownRaw} label={w("비교한 로그 원문", "Original log")}
              highlighted={highlights} jumpKey={jump} resetKey={batchCase?.case_id || caseId} searchable /> : kind === "manual" ? <><textarea ref={rawInput} rows={10} value={raw} disabled={changing} spellCheck={false}
              aria-label={w("로그 원문", "Raw log")} aria-describedby="parser-code-size" placeholder={w("HTTP 요청이나 WAF 수집 문자열을 붙여 넣으세요.", "Paste an HTTP request or WAF capture.")}
              onChange={event => { clearResult(); setRaw(event.target.value); }} />
              <small id="parser-code-size" className={bytes > limit ? "error" : "ux-muted"}>{bytes.toLocaleString()} / {limit.toLocaleString()} B</small></>
              : <p className="parser-code-empty">{sourcePlaceholder}</p>}
          </div>
        </section>
        <section className="parser-code-pane" aria-label={w("파싱 비교 결과", "Parsing comparison results")}>
          <div className="parser-code-pane-head"><h2>{w("추출 결과", "Extracted fields")}</h2>
            {hasComparison && <button type="button" className="secondary" disabled={changing} onClick={openTest}>{registering ? w("버전 준비 중…", "Preparing version…") : w(`${engineLabel(candidate)}로 테스트`, `Test with ${engineLabel(candidate)}`)}</button>}</div>
          {comparison ? <div className="parser-code-results-content"><Comparison data={comparison} selected={selected}
            onSelect={(field, engine) => { setSelected({ field, engine }); setJump(value => value + 1); }} w={w} /></div>
            : detailError ? <div role="alert" className="parser-code-empty"><span>{w(...(MESSAGES[detailError] || ["선택한 로그의 비교 결과를 읽지 못했습니다.", "Could not read the comparison for this log."]))}</span>
              {!batchCaseError && <button type="button" className="text-button" onClick={() => setDetailAttempt(value => value + 1)}>{w("다시 조회", "Retry")}</button>}</div>
              : <p className="parser-code-empty" role={busy || detailLoading ? "status" : undefined}>{comparisonPlaceholder}</p>}
        </section>
      </div>
    </form>
  </div>;
}
