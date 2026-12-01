import { useState } from "react";
import { useConsolePreferences } from "./consolePreferences.jsx";
import DataTable from "./DataTable.jsx";
import Pagination from "./Pagination.jsx";
import { currentParserAuthoringProgress, parserAuthoringPhaseLabel, parserAuthoringAttemptLabel,
  parserAuthoringCaseReasons, parserAutomaticStopLabel } from "./parserAuthoringProgress.js";
import "./parserAuthoringProgress.css";

export default function ParserAuthoringProgress({ session, onSelectCase, open: controlledOpen, onOpenChange, hidden = false }) {
  const { locale } = useConsolePreferences(), english = locale === "en", w = (ko, en) => english ? en : ko;
  const [localOpen, setLocalOpen] = useState(false), [failedOnly, setFailedOnly] = useState(false), [offset, setOffset] = useState(0);
  const open = typeof controlledOpen === "boolean" ? controlledOpen : localOpen;
  const setOpen = value => { if (typeof controlledOpen !== "boolean") setLocalOpen(value); onOpenChange?.(value); };
  const progress = currentParserAuthoringProgress(session);
  if (!progress) return null;
  const group = session.groups?.find(item => item.group_id === progress.group_id);
  const rows = progress.cases.filter(item => !failedOnly || item.status === "failed");
  const page = Math.min(offset, Math.max(0, Math.ceil(rows.length / 10) - 1) * 10);
  const checking = ["checking", "rechecking"].includes(progress.phase);
  const waiting = progress.proposal_source !== "code" && progress.running
    && ["pending", "generating", "correcting", "regrouping", "regenerating"].includes(progress.phase);
  const finished = ["completed", "partial", "failed"].includes(progress.phase);
  const regrouping = session.iterative_authoring?.job_id === progress.job_id ? session.iterative_authoring
    : session.automatic_regrouping?.job_id === progress.job_id ? session.automatic_regrouping : null;
  const lineage = Array.isArray(regrouping?.lineage) ? regrouping.lineage : [];
  const newGroupCount = new Set(lineage.flatMap(item => Array.isArray(item.child_group_ids) ? item.child_group_ids : [])).size;
  const phaseLabel = parserAuthoringPhaseLabel(progress.phase, english, progress.proposal_source);
  const attemptLabel = parserAuthoringAttemptLabel(progress, english);
  const global = progress.global_progress;
  const status = value => finished && ["pending", "checking"].includes(value) ? w("검사 안 됨", "Not checked")
    : ({ passed: w("자동 검사 통과", "Automatic check passed"), failed: w("확인 필요", "Needs attention"), checking: w("검사 중", "Checking"), pending: w("대기", "Pending") })[value];
  const stage = (item, key, good) => ["pending", "checking"].includes(item.status) && item[key] === "unknown" ? "—"
    : good.includes(item[key]) ? w("성공", "Passed") : ["unknown", undefined].includes(item[key]) ? w("기록 없음", "Not recorded") : w("실패", "Failed");
  const label = item => session.cases?.find(row => row.case_id === item.case_id)?.case_name
    || w(`로그 ${progress.cases.indexOf(item) + 1}`, `Log ${progress.cases.indexOf(item) + 1}`);
  return <div className="pw-authoring-status" hidden={hidden}>
    <section className="pw-live-progress" aria-label={w("규칙 생성과 적용 진행", "Rule authoring and inspection progress")} data-phase={progress.phase}>
      {(progress.running || !global) && <div className="pw-live-phase"><span className={progress.running ? "pw-live-dot is-running" : "pw-live-dot"} aria-hidden="true" />
        <strong>{phaseLabel}</strong>
        {attemptLabel && <span>{attemptLabel}</span>}
        {progress.group_id && <span className="pw-live-group">{group?.name || w("자동 분리한 그룹", "Automatically split group")}</span>}
      </div>}
      <div className="pw-live-stats">{global ? <>
        <span>{w(`생성용 로그 ${global.total}건`, `${global.total} authoring logs`)}</span>
        <span data-result="passed">{w(`자동 검사 통과 ${global.passed}`, `${global.passed} automatic checks passed`)}</span>
        <span data-result="failed">{w(`확인 필요 ${global.failed}`, `${global.failed} need attention`)}</span>
        <span>{w(`검사 미완료 ${global.unchecked}`, `${global.unchecked} checks incomplete`)}</span>
      </> : waiting ? <span>{progress.phase === "pending" ? w("작업 시작 대기 중", "Waiting for the job to start") : w("모델 응답 대기 중", "Waiting for the model")}</span>
        : <span>{w(`${progress.checked}/${progress.total}건 검사`, `${progress.checked}/${progress.total} checked`)}</span>}
        {!global && !waiting && progress.checked > 0 && <><span data-result="passed">{w(`통과 ${progress.passed}`, `${progress.passed} passed`)}</span><span data-result="failed">{w(`확인 필요 ${progress.failed}`, `${progress.failed} need attention`)}</span></>}
        {!global && finished && progress.checked < progress.total && <span>{w(`미검사 ${progress.total - progress.checked}`, `${progress.total - progress.checked} not checked`)}</span>}
      </div>
      {global && <div className="pw-live-overall-note"><span>{Number.isSafeInteger(session.split_summary?.holdout_count)
        ? w(`생성용 고유 로그 기준 / 별도 검증용 ${session.split_summary.holdout_count}건 미포함`, `Unique authoring logs / ${session.split_summary.holdout_count} held-out logs excluded`)
        : w("고유 로그 기준이며 별도 검증용 로그는 제외합니다.", "Counts use unique authoring logs and exclude held-out logs.")}</span>
        <span>{global.round > 0 ? w(`자동 보완 ${global.round}/${global.max_rounds}회`, `Automatic repair round ${global.round}/${global.max_rounds}`) : w("최초 생성", "Initial generation")}
          {` / ${w("호출 예산", "Call budget")} ${global.call_count}/${global.call_limit}`}</span>
        {global.stop_reason && <span>{parserAutomaticStopLabel(global.stop_reason, english)}</span>}
      </div>}
      <div className="pw-live-meter">{global?.total > 0 ? <progress max={global.total} value={global.passed} aria-label={w("전체 생성용 로그의 자동 검사 통과", "Automatic checks passed across all authoring logs")} />
        : checking && progress.total > 0 && <progress max={progress.total} value={progress.checked} aria-label={w("현재 시도의 규칙 검사 진행", "Rule inspection in this attempt")} />}</div>
      <span className="sr-only" role="status">{phaseLabel}</span>
    </section>
    <details className="pw-live-details" open={open} onToggle={event => { if (event.currentTarget.open !== open) setOpen(event.currentTarget.open); }}>
      <summary>{w("현재 검사와 작업 기록", "Current inspection and work record")}{global && <span className="pw-live-current-count">{waiting ? w("모델 응답 대기", "Waiting for model") : w(`현재 검사 ${progress.checked}/${progress.total}건`, `Current inspection ${progress.checked}/${progress.total}`)}</span>}</summary>
      <div className="pw-live-details-body" aria-label={w("문항별 규칙 검사", "Rule checks by log")}>
      <div className="pw-live-dialog-heading"><strong>{phaseLabel}</strong><span>{[attemptLabel,
        w(`검사 ${progress.checked}/${progress.total}`, `Checked ${progress.checked}/${progress.total}`)].filter(Boolean).join(" / ")}</span>
        <label className="checkbox-row"><input type="checkbox" checked={failedOnly} onChange={event => { setFailedOnly(event.target.checked); setOffset(0); }} />{w("실패한 로그만", "Failed logs only")}</label></div>
      <DataTable label={w("규칙 적용 결과", "Rule application results")} data={rows.slice(page, page + 10)} getRowId={item => item.case_id} columns={[
        { id: "log", header: w("로그", "Log"), width: 240, render: item => <button type="button" className="text-button" disabled={!onSelectCase} onClick={() => { setOpen(false); onSelectCase?.(item.case_id); }}>{label(item)}</button> },
        { id: "status", header: w("결과 / 이유", "Result / reason"), width: 320, render: item => <div className="pw-live-result-detail">
          <span className="pw-live-result" data-result={item.status}>{status(item.status)}</span>
          {parserAuthoringCaseReasons(item, english).map(reason => <small key={reason}>{reason}</small>)}
        </div> },
        { id: "match", header: w("식별", "Matching"), render: item => stage(item, "match_status", ["matched"]) },
        { id: "extract", header: w("추출", "Extraction"), render: item => stage(item, "extraction_status", ["success"]) },
        { id: "recognition", header: w("구조 인식", "Recognition"), render: item => stage(item, "recognition_status", ["qualified"]) },
        { id: "source", header: w("원문 연결", "Source link"), render: item => ["pending", "checking"].includes(item.status) ? "—" : item.source_valid ? w("확인", "Verified") : w("실패", "Failed") },
      ]} empty={w("아직 검사 결과가 없습니다.", "No inspection results yet.")} />
      <Pagination total={rows.length} limit={10} offset={page} onOffsetChange={setOffset} label={w("규칙 검사 결과 페이지", "Rule check pages")} />
      {regrouping && (regrouping.round_count > 0 || lineage.length > 0 || regrouping.stops?.length > 0) && <section className="pw-live-regroup-result" aria-label={w("자동 분리 결과", "Automatic regrouping results")}>
        <h4>{w("자동 분리 결과", "Automatic regrouping results")}</h4>
        <p>{w(`새 그룹 ${newGroupCount}개`, `${newGroupCount} new groups`)}</p>
        <ul>{lineage.map((item, index) => <li key={`${item.parent_group_id}:${index}`}>
          <strong>{(item.parent_group_ids || [item.parent_group_id]).map(id => session.groups?.find(group => group.group_id === id)?.name).filter(Boolean).join(", ") || w("기존 그룹", "Original groups")}</strong>
          <span>{w(`로그 ${item.moved_count}건 이동 / 새 그룹 ${item.child_group_ids?.length || 0}개`, `${item.moved_count} logs moved / ${item.child_group_ids?.length || 0} new groups`)}</span>
        </li>)}{(Array.isArray(regrouping.stops) ? regrouping.stops : []).map((item, index) => <li key={`${item.code}:${index}`}>
          <strong>{item.group_id ? session.groups?.find(group => group.group_id === item.group_id)?.name || w("기존 그룹", "Original group") : w("전체 작업", "Overall work")}</strong>
          <span>{parserAutomaticStopLabel(item.code, english)}</span>
        </li>)}</ul>
        {lineage.length > 0 && <p>{w("변경한 그룹의 수집 범위와 장비 표시는 다시 확인해야 합니다.", "Review collection scope and device notation for changed groups.")}</p>}
      </section>}
      <p className="pw-inline-note">{global ? w("아래 기록은 현재 시도에 해당합니다. 상단의 전체 로그 집계와 구분하며 자동 검사 통과는 추출값의 사람 확인이나 운영 승인이 아닙니다.", "The records below belong to the current attempt, separate from the overall counts above. Automatic checks do not replace human extraction review or Production approval.")
        : w("현재 시도의 생성용 로그 검사입니다. 새 시도를 시작하면 건수는 다시 집계됩니다. 추출값의 사람 확인과 운영 반영은 별도입니다.", "These checks cover authoring inputs in the current attempt. Counts restart for each attempt. Human extraction review and Production approval remain separate.")}</p>
      </div>
    </details>
  </div>;
}
