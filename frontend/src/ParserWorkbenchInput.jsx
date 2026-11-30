import { useEffect, useMemo, useRef, useState } from "react";
import { useConsolePreferences } from "./consolePreferences.jsx";
import { BASELINE_PARSER_ID } from "./parserManagement.js";
import { ParserRetentionNotice } from "./LegacyParserManagement.jsx";
import ParserSourcePreview from "./ParserSourcePreview.jsx";
import "./parserWorkbenchInput.css";

export default function ParserWorkbenchInput({ catalog, busy, onSubmit, improvement }) {
  const { locale } = useConsolePreferences(), w = (ko, en) => locale === "en" ? en : ko;
  const [phase, setPhase] = useState(0), [source, setSource] = useState("dataset"), [query, setQuery] = useState("");
  const [datasetId, setDatasetId] = useState(""), [versionId, setVersionId] = useState(""), [testId, setTestId] = useState("");
  const [name, setName] = useState(""), [baseline, setBaseline] = useState(BASELINE_PARSER_ID), [limit, setLimit] = useState(50);
  const [selection, setSelection] = useState([]), [previewReady, setPreviewReady] = useState(false);
  const initialized = useRef(false), heading = useRef(null), priorPhase = useRef(0), selectionSource = useRef("");
  useEffect(() => { if (!initialized.current && catalog) { setBaseline(catalog.active_version_id || BASELINE_PARSER_ID); initialized.current = true; } }, [catalog]);
  useEffect(() => { if (phase !== priorPhase.current) { heading.current?.focus({ preventScroll: true }); priorPhase.current = phase; } }, [phase]);
  const datasets = useMemo(() => {
    const groups = new Map();
    for (const version of catalog?.dataset_versions || []) {
      const key = version.dataset_id;
      if (!groups.has(key)) groups.set(key, { id: key, name: version.dataset_name || version.name, versions: [] });
      groups.get(key).versions.push(version);
    }
    return [...groups.values()];
  }, [catalog]);
  const visibleDatasets = datasets.filter(row => row.name.toLocaleLowerCase().includes(query.toLocaleLowerCase()) || row.id === datasetId);
  const selectedDataset = datasets.find(row => row.id === datasetId), versions = selectedDataset?.versions || [];
  const sourceVersion = versions.find(row => row.id === versionId), tests = catalog?.test_runs || [], selectedTest = tests.find(row => row.id === testId);
  const sourceName = source === "dataset" ? selectedDataset?.name : selectedTest?.name;
  const maximum = catalog?.limits?.max_cases || 100;
  const previewSource = useMemo(() => source === "dataset" ? versionId ? { dataset_version_id: versionId } : null : testId ? { test_run_id: testId } : null, [source, versionId, testId]);
  useEffect(() => { setPreviewReady(false); }, [previewSource, limit]);
  const sourceReady = Boolean(catalog && previewSource && (source === "dataset" ? sourceVersion : selectedTest)) && Number.isInteger(Number(limit)) && limit >= 2 && limit <= maximum;
  const ready = !busy && sourceReady && previewReady && selection.length >= 2 && selection.length <= Number(limit);
  const steps = [w("출처 선택", "Choose source"), w("문항 선택", "Choose cases"), w("확인", "Confirm")];
  function submit(event) {
    event.preventDefault();
    if (phase < 2) { if (phase === 0 ? sourceReady : ready) setPhase(value => value + 1); return; }
    if (!ready) return;
    onSubmit({ workbench_version: 2, ...(name.trim() ? { name: name.trim() } : {}), source: { ...previewSource, case_ids: selection }, max_cases: Number(limit),
      ...(improvement ? { improvement_from_session_id: improvement.id, improvement_parent_revision: improvement.revision } : { baseline_version_id: baseline }) });
  }
  return <form className="panel pw-input-panel pw-input-wizard" onSubmit={submit} aria-busy={busy}>
    <div className="pw-input-title"><div><span className="pw-input-eyebrow">{w("샘플 준비", "Sample setup")} {phase + 1} / 3</span><h2 ref={heading} tabIndex={-1}>{steps[phase]}</h2></div><nav aria-label={w("입력 선택 단계", "Input selection steps")}>{steps.map((label, index) => <button key={index} type="button" className={phase === index ? "active" : ""} disabled={busy || index > phase} aria-current={phase === index ? "step" : undefined} onClick={() => setPhase(index)}>{index + 1}<span>{label}</span></button>)}</nav></div>
    {improvement && <p className="pw-improvement-note">{w("이전 작업에서 미룬 형식을 개선합니다. 별도 검증에는 이전 작업에서 사용한 요청 사례와 겹치지 않는 새 표본이 필요합니다.", "Improve deferred formats. Separate validation needs fresh request cases that do not overlap earlier work.")}</p>}
    {phase === 0 && <fieldset disabled={busy} className="parser-form pw-input-fields">
      <div className="pw-field-pair"><label>{w("작업 이름", "Work name")}<input value={name} maxLength={120} onChange={event => setName(event.target.value)} placeholder={w("비워두면 자동 생성", "Generated automatically when empty")} /></label><label>{w("입력 출처", "Source")}<select value={source} onChange={event => setSource(event.target.value)}><option value="dataset">{w("평가 데이터셋", "Evaluation Dataset")}</option><option value="test">{w("평가에서 실행한 테스트", "A Test from Evaluation")}</option></select></label></div>
      {source === "dataset" ? <><div className="pw-field-pair"><label>{w("평가 데이터셋 검색", "Find Evaluation Dataset")}<input type="search" maxLength={120} value={query} onChange={event => setQuery(event.target.value)} placeholder={w("이름으로 검색", "Search by name")} /></label><label>{w("평가 데이터셋", "Evaluation Dataset")}<select value={datasetId} onChange={event => { setDatasetId(event.target.value); setVersionId(""); }}><option value="">{w("선택하세요", "Choose a dataset")}</option>{visibleDatasets.map(row => <option key={row.id} value={row.id}>{row.name}</option>)}</select></label></div><label>{w("고정 버전", "Fixed version")}<select value={versionId} disabled={!selectedDataset} onChange={event => setVersionId(event.target.value)}><option value="">{w("버전을 선택하세요", "Choose a version")}</option>{versions.map(row => <option key={row.id} value={row.id}>r{row.revision} / {row.item_count} {w("문항", "cases")} / {row.published ? w("공식 버전", "Published Version") : w("이전 저장본", "Legacy saved version")}</option>)}</select></label>{catalog && !visibleDatasets.length && <p className="pw-empty">{query ? w("일치하는 데이터셋이 없습니다.", "No matching datasets.") : w("평가 데이터셋에서 고정 버전을 먼저 저장하세요.", "Save a fixed dataset version first.")}</p>}</> : <label>{w("테스트", "Test")}<select value={testId} onChange={event => setTestId(event.target.value)}><option value="">{w("테스트 선택", "Choose Test")}</option>{tests.map(row => <option key={row.id} value={row.id}>{row.name} / {row.item_count} {w("문항", "cases")}</option>)}</select></label>}
      <div className="pw-field-pair">{improvement ? <div className="pw-input-baseline"><span>{w("비교 기준 파서", "Baseline parser")}</span><strong>{w("이전 작업의 저장 후보 또는 기존 기준", "Prior saved candidate or baseline")}</strong></div> : <label>{w("비교 기준 파서", "Baseline parser")}<select value={baseline} onChange={event => setBaseline(event.target.value)}>{(catalog?.parser_versions || []).map(row => <option key={row.id} value={row.id}>{row.name}</option>)}</select></label>}<label>{w("가져올 최대 문항 수", "Maximum cases")}<input type="number" min={2} max={maximum} step={1} value={limit} onChange={event => setLimit(event.target.value)} /></label></div>
    </fieldset>}
    {phase === 1 && <ParserSourcePreview source={previewSource} maximum={Number(limit)} selected={selection} onSelection={setSelection} onInitialSelection={ids => { const key = JSON.stringify([previewSource, limit]); if (selectionSource.current !== key) { setSelection(ids); selectionSource.current = key; } }} onReady={setPreviewReady} disabled={busy} />}
    {phase === 2 && <section className="pw-input-confirm" aria-label={w("고정할 입력 확인", "Confirm frozen inputs")}><dl><div><dt>{w("출처", "Source")}</dt><dd>{sourceName}</dd></div><div><dt>{w("선택 문항", "Selected cases")}</dt><dd>{selection.length} {w("문항", "cases")}</dd></div><div><dt>{w("입력 처리", "Handling")}</dt><dd>{w("제안용 / 별도 검증용으로 나누어 고정", "Frozen authoring / separate validation sets")}</dd></div></dl><p>{w("기대 판정과 분석 결과는 LLM에 전달하지 않습니다. 원래 분석과 데이터셋은 바뀌지 않습니다.", "Expected verdicts and analysis results are not sent to the model. Original analyses and datasets stay unchanged.")}</p><ParserRetentionNotice /></section>}
    <footer className="pw-input-footer"><p>{phase === 0 ? w("payload는 JSON이 아니어도 됩니다. 일반 텍스트와 multipart 본문도 사용할 수 있습니다.", "The payload need not be JSON. Plain text and multipart bodies are supported.") : phase === 1 ? w("추천 문항도 선택을 바꿀 수 있습니다.", "You can change the recommended selection.") : w("다음 화면에서 사용할 모델과 원문 전송을 확인한 뒤 AI가 로그를 묶습니다.", "Next, choose a model and confirm raw-data transfer before AI groups the logs.")}</p><div className="parser-actions">{phase > 0 && <button type="button" className="secondary" disabled={busy} onClick={() => setPhase(value => value - 1)}>{w("이전", "Back")}</button>}<button type="submit" className="primary" disabled={busy || (phase === 0 ? !sourceReady : !ready)}>{busy ? w("준비 중…", "Preparing…") : phase < 2 ? w("다음", "Next") : w("로그 선택하고 그룹 나누기", "Choose logs and group them")}</button></div></footer>
  </form>;
}
