import { useEffect, useMemo, useRef, useState } from "react";
import { useConsolePreferences } from "./consolePreferences.jsx";
import { BASELINE_PARSER_ID, PROTOCOL_PARSER_ENGINE, parserVersionLabel, parserWorkbenchBaseline } from "./parserManagement.js";
import { ParserRetentionNotice } from "./LegacyParserManagement.jsx";
import ParserSourcePreview from "./ParserSourcePreview.jsx";
import "./parserWorkbenchInput.css";

export default function ParserWorkbenchInput({ catalog, busy, onSubmit, improvement, onRegisterProtocolBaseline }) {
  const { locale } = useConsolePreferences();
  const w = (ko, en) => locale === "en" ? en : ko;
  const [sourceType, setSourceType] = useState("dataset");
  const [sourceId, setSourceId] = useState("");
  const [query, setQuery] = useState("");
  const [name, setName] = useState("");
  const [preferredBaseline, setPreferredBaseline] = useState(null);
  const [limit, setLimit] = useState(50);
  const [selection, setSelection] = useState([]);
  const [previewReady, setPreviewReady] = useState(false);
  const initialized = useRef(false);
  const baselineControl = useRef(null);
  const focusBaselineAfterSave = useRef(false);
  useEffect(() => {
    if (catalog && !initialized.current) {
      initialized.current = true;
      if (!catalog.dataset_versions?.length && catalog.test_runs?.length) setSourceType("test");
      setLimit(Math.min(50, catalog.limits?.max_cases || 100));
    }
  }, [catalog]);

  const datasets = useMemo(() => {
    const groups = new Map();
    for (const version of catalog?.dataset_versions || []) {
      if (!groups.has(version.dataset_id)) {
        groups.set(version.dataset_id, { id: version.dataset_id, name: version.dataset_name || version.name, versions: [] });
      }
      groups.get(version.dataset_id).versions.push(version);
    }
    return [...groups.values()];
  }, [catalog]);
  const versions = catalog?.dataset_versions || [];
  const tests = catalog?.test_runs || [];
  const fromDataset = sourceType === "dataset";
  const sources = fromDataset ? versions : tests;
  const selectedSource = sources.find(row => row.id === sourceId);
  const previewSource = useMemo(() => selectedSource
    ? fromDataset ? { dataset_version_id: sourceId } : { test_run_id: sourceId }
    : null, [selectedSource, fromDataset, sourceId]);

  const maximum = catalog?.limits?.max_cases || 100;
  const countLimit = Number(limit);
  const sourceReady = Boolean(previewSource && Number.isInteger(countLimit) && countLimit >= 2 && countLimit <= maximum);
  const ready = sourceReady && previewReady && selection.length >= 2 && selection.length <= countLimit;
  const filterText = query.trim().toLocaleLowerCase();
  const matches = (value = "") => value.toLocaleLowerCase().includes(filterText);
  const shownDatasets = datasets.map(dataset => ({
    ...dataset,
    versions: dataset.versions.filter(version => version.id === sourceId || matches(dataset.name) || matches(version.name)),
  })).filter(dataset => dataset.versions.length);
  const shownTests = tests.filter(test => test.id === sourceId || matches(test.name));
  const { versions: baselineVersions, selectedId: baseline, activeUnavailable } = parserWorkbenchBaseline(catalog, preferredBaseline);
  const hasProtocolBaseline = baselineVersions.some(row => row.engine_version === PROTOCOL_PARSER_ENGINE);
  const usesProtocolBaseline = baselineVersions.some(row => row.id === baseline && row.engine_version === PROTOCOL_PARSER_ENGINE);
  useEffect(() => {
    if (busy || !focusBaselineAfterSave.current) return;
    focusBaselineAfterSave.current = false;
    baselineControl.current?.focus({ preventScroll: true });
  }, [baseline, busy]);

  function resetSelection() {
    setSelection([]);
    setPreviewReady(false);
  }

  function submit(event) {
    event.preventDefault();
    if (!ready || busy) return;
    onSubmit({
      workbench_version: 2,
      ...(!improvement ? { allow_authoring_only: true } : {}),
      ...(name.trim() ? { name: name.trim() } : {}),
      source: { ...previewSource, case_ids: selection },
      max_cases: countLimit,
      ...(improvement
        ? { improvement_from_session_id: improvement.id, improvement_parent_revision: improvement.revision }
        : { baseline_version_id: baseline }),
    });
  }

  async function registerProtocolBaseline() {
    if (busy || !catalog || hasProtocolBaseline) return;
    const id = await onRegisterProtocolBaseline();
    if (id) {
      focusBaselineAfterSave.current = true;
      setPreferredBaseline(id);
    }
  }

  return <form className="pws-intake pws-panel" aria-label={w("파서 생성 로그 선택", "Choose logs for the parser")}
    onSubmit={submit} aria-busy={busy}>
    <div className="pws-intake-workspace">
      <fieldset className="pws-intake-source" disabled={busy || !catalog} aria-label={w("로그 출처", "Log source")}>
        <div className="pws-intake-controls">
        <label>{w("출처 종류", "Source type")}
          <select value={sourceType} onChange={event => {
            setSourceType(event.target.value);
            setSourceId("");
            setQuery("");
            resetSelection();
          }}>
            <option value="dataset">{w("평가 데이터셋", "Evaluation dataset")}</option>
            <option value="test">{w("테스트 실행", "Test run")}</option>
          </select>
        </label>
        <label>{fromDataset ? w("데이터셋 버전", "Dataset version") : w("테스트", "Test")}
          <select value={sourceId} disabled={!sources.length} onChange={event => {
            setSourceId(event.target.value);
            resetSelection();
          }}>
            <option value="">{fromDataset ? w("버전 선택", "Choose a version") : w("테스트 선택", "Choose a test")}</option>
            {fromDataset ? shownDatasets.map(dataset => <optgroup key={dataset.id} label={dataset.name}>
              {dataset.versions.map(version => <option key={version.id} value={version.id}>
                {dataset.name} / r{version.revision} / {version.item_count}{w("건", " logs")} / {version.published ? w("공식 버전", "Published") : w("저장본", "Saved")}
              </option>)}
            </optgroup>) : shownTests.map(test => <option key={test.id} value={test.id}>{test.name} / {test.item_count}{w("건", " logs")}</option>)}
          </select>
        </label>
        <label>{w("최대 선택 수", "Selection limit")}
          <input type="number" min={2} max={maximum} step={1} value={limit} onChange={event => {
            setLimit(event.target.value);
            if (Number(event.target.value) !== countLimit) resetSelection();
          }} />
        </label>
        {sources.length > 12 && <label>{w("출처 이름 검색", "Find a source by name")}
          <input type="search" maxLength={120} value={query} onChange={event => setQuery(event.target.value)} />
        </label>}
        </div>
        {catalog && !sources.length && <p className="pws-intake-hint">{fromDataset
          ? w("선택할 데이터셋 버전이 없습니다. 평가 데이터셋에서 먼저 버전을 저장하세요.", "Save a version of an evaluation dataset first.")
          : w("선택할 테스트가 없습니다. 평가에서 테스트를 실행하세요.", "Run a test in Evaluation first.")}</p>}
        {filterText && !(fromDataset ? shownDatasets.length : shownTests.length) && <p className="pws-intake-hint">{w("일치하는 출처가 없습니다.", "No matching sources.")}</p>}
        <details className="pws-intake-options">
          <summary>{w("작업 설정", "Work settings")}</summary>
          <div className="pws-intake-controls pws-intake-advanced">
          <label>{w("작업 이름", "Work name")}
            <input value={name} maxLength={120} onChange={event => setName(event.target.value)}
              placeholder={w("비워두면 자동으로 지정", "Automatically named if left blank")} />
          </label>
          {!improvement && <label>{w("비교할 기존 파서", "Baseline parser")}
            <select ref={baselineControl} value={baseline} onChange={event => setPreferredBaseline(event.target.value)}>
              {!baselineVersions.some(row => row.id === BASELINE_PARSER_ID) && <option value={BASELINE_PARSER_ID}>
                {w("기본 HTTP 파서", "Default HTTP parser")}
              </option>}
              {baselineVersions.map(row => <option key={row.id} value={row.id}>
                {parserVersionLabel(row)}{row.engine_version === PROTOCOL_PARSER_ENGINE && row.name && ![PROTOCOL_PARSER_ENGINE, "Generic HTTP v4"].includes(row.name)
                  ? ` (${PROTOCOL_PARSER_ENGINE})` : ""}
              </option>)}
            </select>
          </label>}
          {!improvement && catalog && !hasProtocolBaseline && onRegisterProtocolBaseline && <button type="button" className="text-button" onClick={registerProtocolBaseline}>
            {w("HTTP 버전 보완 추가", "Add HTTP version recovery")}
          </button>}
          {!improvement && usesProtocolBaseline && <p className="pws-intake-hint">{w(
            "새 벤더 규칙에 공통 파서 v4가 적용됩니다. 기존 규칙을 유지하려면 저장된 벤더 파서를 선택하세요.",
            "New vendor rules will use common parser v4. Choose a saved vendor parser to carry its rules forward."
          )}</p>}
          </div>
        </details>
        {!improvement && activeUnavailable && <p className="pws-intake-hint">{w(
          "현재 운영 파서는 이 작업의 비교 기준으로 지원되지 않습니다. 작업 설정에서 기준 파서를 확인하세요.",
          "The current Production parser cannot serve as the baseline for this workbench. Review the baseline under Work settings."
        )}</p>}
        {improvement && <p className="pws-intake-hint">{w(
          "이전 작업을 개선합니다. 별도 검증에는 이전 작업에서 쓰지 않은 로그가 필요합니다.",
          "Improve a previous parser. Separate validation needs logs unused in earlier work."
        )}</p>}
      </fieldset>
      {sourceReady
        ? <ParserSourcePreview key={JSON.stringify([sourceType, sourceId, countLimit])} source={previewSource}
          maximum={countLimit} selected={selection} onSelection={setSelection} onReady={setPreviewReady} disabled={busy} />
        : <div className="pws-intake-empty">
          <h3>{w("사용할 로그", "Logs to use")}</h3>
          <p>{!catalog ? w("출처 목록을 불러오는 중입니다.", "Loading sources.")
            : previewSource ? w(`최대 선택 수는 2~${maximum}건으로 입력하세요.`, `Enter a selection limit between 2 and ${maximum}.`)
              : w("출처를 선택하면 추천 로그가 표시됩니다.", "Choose a source to see recommended logs.")}</p>
          <small>{w("payload는 JSON이 아니어도 됩니다. 일반 텍스트와 multipart 본문도 사용할 수 있습니다.", "The payload can be JSON, plain text, or a multipart body.")}</small>
        </div>}
    </div>
    <footer className="pws-intake-footer">
      <div>
        <strong role="status">{selection.length >= 2 ? w(selection.length + "건 선택", selection.length + " selected")
          : w("로그를 2건 이상 선택하세요.", "Select at least 2 logs.")}</strong>
        <p>{w("선택한 로그를 생성용과 별도 검증용으로 나눕니다.", "Selected logs are split into authoring and separate validation sets.")}</p>
        <details className="pws-intake-retention">
          <summary>{w("로그 사용과 보관", "Log use and retention")}</summary>
          <p>{fromDataset ? w("데이터셋 버전에서 선택한 원문을 참조합니다.", "Source logs are read from the selected dataset version.") : w("선택한 테스트 로그는 작업 중 암호화해 보관합니다.", "Selected test logs are encrypted during the work.")}</p>
          <p>{w("다음 화면에서 생성용 로그를 묶고 결과를 확인합니다.", "Next, group authoring logs and review their grouping.")}</p>
          <ParserRetentionNotice />
        </details>
      </div>
      <button type="submit" className="primary" disabled={busy || !ready}>
        {busy ? w("작업 준비 중…", "Preparing work…") : w("선택한 로그로 시작", "Start with selected logs")}
      </button>
    </footer>
  </form>;
}
