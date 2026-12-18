import { formatKst } from "./timeDisplay.js";
import { useEffect, useId, useRef, useState } from "react";
import { api } from "./api.js";
import { dateValue } from "./analysisView.js";
import DataTable from "./DataTable.jsx";
import NavigationAction from "./NavigationAction.jsx";
import { useR5Words } from "./R5Evaluation.jsx";
import "./evidenceSimilarity.css";

const score = value => Number.isFinite(value) ? value.toFixed(4) : "—";

function comparisonError(error, w) {
  switch (error.message) {
    case "embedding_not_configured":
    case "embedding_target_not_allowed":
      return w("허용된 내부 임베딩 모델 연결을 확인하세요.", "Check the approved internal embedding connection.");
    case "embedding_comparison_busy":
      return w("다른 비교가 진행 중입니다. 잠시 후 다시 시도하세요.", "Another comparison is in progress. Try again shortly.");
    case "embedding_connection_timeout":
      return w("임베딩 모델 응답 시간이 초과되었습니다.", "The embedding model timed out.");
    case "embedding_provider_rejected":
    case "embedding_response_invalid":
      return w("임베딩 모델에서 유사도 점수를 계산할 응답을 받지 못했습니다.", "The embedding model did not return a usable response.");
    case "embedding_result_not_available":
    case "embedding_comparison_unavailable":
      return w("이 테스트에서 비교할 근거 기록을 확인할 수 없습니다.", "The evidence record for this test is unavailable.");
    case "embedding_result_changed":
      return w("분석 결과가 바뀌었습니다. 상세 화면을 다시 연 뒤 비교하세요.", "The analysis result changed. Reopen this detail before comparing.");
    case "embedding_profile_changed":
      return w("임베딩 프로필이 바뀌었습니다. 상세 화면을 다시 연 뒤 비교하세요.", "The embedding profile changed. Reopen this detail before comparing.");
    default:
      return w("근거 비교를 완료하지 못했습니다.", "Could not complete the evidence comparison.");
  }
}

function interpretation(row, role, w) {
  const text = row[`${role}_interpretation_ko`];
  if (typeof text === "string" && text.trim()) return <span className="evidence-similarity-text" lang="ko">{text}</span>;
  const id = row[`${role}_evidence_id`];
  return <span className="muted">{id ? w(`근거 ${id}`, `Evidence ${id}`) : w("설명 미기록", "Explanation unavailable")}</span>;
}

function automaticGroupingLabel(row, w) {
  if (row.editor_grouped) return w("자동으로 묶음", "Grouped automatically");
  if (row.possible_duplicate === true) return w("다른 쌍을 먼저 묶음", "Another pair was grouped first");
  if (row.possible_duplicate === false) return w("기준 미달", "Below threshold");
  return w("별도 근거로 유지", "Kept separate");
}

function ComparisonTable({ label, data, columns, getRowId }) {
  const container = useRef(null);
  const [compact, setCompact] = useState(false);
  useEffect(() => {
    if (typeof ResizeObserver === "undefined") return;
    // The decision pane can be narrow even on a desktop with a split view.
    const observer = new ResizeObserver(([entry]) => setCompact(entry.contentRect.width < 480));
    observer.observe(container.current);
    return () => observer.disconnect();
  }, []);
  return <div ref={container} className="evidence-similarity-pairs">
    {compact ? <ol aria-label={label}>
      {data.map(row => <li key={getRowId(row)}><dl>
        {columns.map(column => <div key={column.id}>
          <dt>{column.header}</dt><dd>{column.render(row)}</dd>
        </div>)}
      </dl></li>)}
    </ol> : <DataTable className="evidence-similarity-table" {...{ label, data, columns, getRowId }} />}
  </div>;
}

export function EvidenceSimilarityResult({ comparison, automatic = false }) {
  const w = useR5Words();
  if (!comparison) return null;
  const items = Array.isArray(comparison.comparisons) ? [...comparison.comparisons] : [];
  items.sort((a, b) => (b.cosine_similarity ?? -Infinity) - (a.cosine_similarity ?? -Infinity));
  const mergedLinks = automatic && items.some(row => row.linked_context_differs && row.editor_grouped);
  const showThreshold = Number.isFinite(comparison.threshold) && (automatic || items.some(row =>
    typeof row.possible_duplicate === "boolean"));
  const completed = dateValue(comparison.completed_at);
  const duration = Number.isFinite(comparison.duration_ms) ? (comparison.duration_ms / 1000).toFixed(2) : null;
  const supportNames = {
    attack_request: w("공격 요청 근거", "Attack evidence"),
    normal_request: w("정상 요청 근거", "Normal request evidence"),
    context: w("참고 내용", "Context"),
  };
  return <div className="evidence-similarity-result">
    <p className="evidence-similarity-metadata muted">
      {comparison.model && <span><b>{w("비교 모델", "Comparison model")}</b> {comparison.profile_name ? `${comparison.profile_name} (${comparison.model})` : comparison.model}</span>}
      {showThreshold && <span><b>{automatic ? w("묶기 기준", "Grouping threshold") : w("중복 후보 기준", "Duplicate candidate threshold")}</b> {score(comparison.threshold)}</span>}
      {comparison.status === "completed" && duration && <span><b>{w("비교 소요", "Comparison time")}</b> {w(`${duration}초`, `${duration} s`)}</span>}
      {completed && <time dateTime={completed.toISOString()}>{formatKst(completed)}</time>}
    </p>
    {comparison.status === "skipped" ? <p role="status" className="muted">{w("비교 조건을 충족한 근거 쌍이 없습니다. 두 역할의 근거가 각각 있고 발췌 위치와 분류가 같으며 설명이 다를 때 비교합니다.", "No evidence pairs met the comparison criteria. The two roles must provide different explanations for the same source location and classification.")}</p> : <>
      <p className="evidence-similarity-count" role="status">{w(`${items.length}쌍 비교 완료`, `${items.length} evidence pairs compared`)}</p>
      {mergedLinks && <p className="muted">{w("묶은 설명에서 양쪽이 참조한 근거를 모두 유지했습니다. 공통 근거는 한 번만 표시합니다.", "Grouped explanations retain evidence cited by either side. Shared evidence appears once.")}</p>}
      {items.length > 0 && <ComparisonTable label={w("근거 유사도 비교 결과", "Evidence similarity results")} data={items}
        getRowId={row => `${row.primary_evidence_id}:${row.verifier_evidence_id}`}
        columns={[
          { id: "primary", minWidth: 130, header: w("1차 분석", "Primary analysis"), render: row => interpretation(row, "primary", w) },
          { id: "verifier", minWidth: 130, header: w("추가 검증", "Additional verification"), render: row => interpretation(row, "verifier", w) },
          { id: "score", width: 94, minWidth: 84, className: "numeric", header: w("유사도", "Similarity"), render: row => <strong>{score(row.cosine_similarity)}</strong> },
          { id: "comparison", minWidth: 110, header: w("검토", "Review"), render: row => <div className="evidence-similarity-flags">
            {supportNames[row.supports] && <span className="muted">{supportNames[row.supports]}</span>}
            {row.linked_context_differs && !row.editor_grouped && typeof row.possible_duplicate !== "boolean"
              ? <span className="status">{w("연결 근거 다름", "Different linked evidence")}</span>
              : automatic ? <span className={`status${row.editor_grouped ? " evidence-similarity-duplicate" : ""}`}>{automaticGroupingLabel(row, w)}</span>
              : typeof row.possible_duplicate === "boolean" && <span className={`status${row.possible_duplicate ? " evidence-similarity-duplicate" : ""}`}>{row.possible_duplicate ? w("중복 후보", "Possible duplicate") : w("기준 미달", "Below threshold")}</span>}
            {automatic && row.linked_context_differs && row.editor_grouped && <span className="muted">{w("양쪽 연결 근거 유지", "Both sets of links kept")}</span>}
            {!automatic && typeof row.editor_grouped === "boolean" && <span>{row.editor_grouped ? w("근거 정리에서 묶음", "Grouped by the Evidence Editor") : w("근거 정리에서 별도 표시", "Kept separate by the Evidence Editor")}</span>}
          </div> },
        ]} />}
    </>}
  </div>;
}

export default function EvidenceSimilarity({ analysisId, evidenceStatus, allowManual = false }) {
  const w = useR5Words(), titleId = useId();
  const [lookup, setLookup] = useState({ loading: true, info: null, error: false });
  const [refresh, setRefresh] = useState(0);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(null);
  const inFlight = useRef(null);
  const info = lookup.info, comparison = info?.comparison, automatic = info?.mode === "automatic";
  const manual = allowManual && info && !automatic && info.status !== "not_recorded";

  useEffect(() => {
    const controller = new AbortController();
    setLookup(previous => ({ ...previous, loading: true, error: false }));
    api.evidenceEmbeddingComparison(analysisId, { signal: controller.signal }).then(info => {
      if (!controller.signal.aborted) setLookup({ loading: false, info, error: false });
    }).catch(() => {
      if (!controller.signal.aborted) setLookup(previous => ({ ...previous, loading: false, error: true }));
    });
    return () => { controller.abort(); inFlight.current?.abort(); inFlight.current = null; };
  }, [analysisId, evidenceStatus, refresh]);

  async function compare() {
    if (!manual || !info.configured || inFlight.current || lookup.loading || lookup.error) return;
    const controller = new AbortController();
    inFlight.current = controller;
    setBusy(true);
    setError(null);
    try {
      const updated = await api.compareEvidenceEmbeddings(analysisId, { signal: controller.signal });
      if (!controller.signal.aborted) setLookup({ loading: false, info: updated, error: false });
    } catch (failure) {
      if (!controller.signal.aborted) setError(failure);
    } finally {
      if (inFlight.current === controller) { inFlight.current = null; setBusy(false); }
    }
  }

  return <section className="panel evidence-similarity" aria-labelledby={titleId}>
    <header className="evidence-similarity-header">
      <div><h2 id={titleId}>{w("근거 유사도 비교", "Evidence similarity comparison")}</h2>
        {allowManual ? <p className="muted">{w("같은 위치의 원문을 인용한 1차 분석과 추가 검증의 설명을 비교합니다. 점수가 1에 가까울수록 의미가 비슷할 가능성이 큽니다.", "Compare Primary and Additional Verification explanations for the same source location. Similar meanings tend to score closer to 1.")}</p>
          : comparison?.status === "completed" && <p className="muted">{w("분석 당시 같은 원문을 인용한 두 설명의 비교 결과입니다. 1에 가까울수록 의미가 비슷합니다.", "Saved scores for explanations citing the same source. Scores closer to 1 indicate more similar meanings.")}</p>}
      </div>
      {manual && <button type="button" className="secondary" disabled={!info.configured || lookup.loading || lookup.error || busy} onClick={compare}>
        {busy ? w("비교 중…", "Comparing…") : comparison ? w("다시 비교", "Compare again") : w("비교 시작", "Start comparison")}
      </button>}
    </header>
    {lookup.loading && <p role="status" className="muted">{w("비교 기록을 불러오는 중…", "Loading comparison record…")}</p>}
    {busy && <p className="sr-only" role="status">{w("근거 유사도를 비교하고 있습니다.", "Comparing evidence similarity.")}</p>}
    {lookup.error && <div className="evidence-similarity-error"><p role="alert" className="error">{w("비교 기록을 불러오지 못했습니다.", "Could not load the comparison record.")}</p><button type="button" className="text-button" onClick={() => setRefresh(value => value + 1)}>{w("다시 불러오기", "Reload")}</button></div>}
    {manual && !info.configured && <div className="evidence-similarity-settings"><p className="muted" role="status">{w("검증한 내부 임베딩 모델을 테스트용으로 지정하면 비교할 수 있습니다.", "Select a validated internal embedding model for Test to enable comparison.")}</p><NavigationAction href="#configure/llm-profiles/embeddings">{w("임베딩 모델 설정", "Embedding model settings")}</NavigationAction></div>}
    {info?.status === "not_recorded" && <p className="muted" role="status">{w("분석 당시 저장된 유사도 비교 기록이 없습니다.", "No similarity comparison was saved for this analysis.")}</p>}
    {automatic && !comparison && !lookup.loading && !lookup.error && (["pending", "running"].includes(info.status)
      ? <div className="evidence-similarity-pending">
        <p className="muted" role="status">{w("근거를 자동으로 비교하고 있습니다.", "Evidence is being compared automatically.")}</p>
        <button type="button" className="text-button" onClick={() => setRefresh(value => value + 1)}>{w("상태 새로고침", "Refresh status")}</button>
      </div>
      : <p className="muted" role="status">{w("자동 비교를 완료하지 못해 기존 근거를 표시합니다.", "Automatic comparison could not be completed. The original evidence is shown.")}</p>)}
    {manual && info.configured && !comparison && !lookup.loading && <p className="muted">{w("저장된 비교 기록이 없습니다.", "No saved comparison.")}{info.model ? ` (${info.model})` : ""}</p>}
    {error && <p role="alert" className="error">{comparisonError(error, w)}</p>}
    <EvidenceSimilarityResult comparison={comparison} automatic={automatic} />
  </section>;
}
