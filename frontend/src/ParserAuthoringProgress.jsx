import { useState } from "react";
import { useConsolePreferences } from "./consolePreferences.jsx";
import Dialog from "./Dialog.jsx";
import DataTable from "./DataTable.jsx";
import Pagination from "./Pagination.jsx";
import { currentParserAuthoringProgress, parserAuthoringPhaseLabel } from "./parserAuthoringProgress.js";
import "./parserAuthoringProgress.css";

export default function ParserAuthoringProgress({ session, onSelectCase, open: controlledOpen, onOpenChange }) {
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
  const waiting = progress.running && ["pending", "generating", "correcting", "regrouping", "regenerating"].includes(progress.phase);
  const finished = ["completed", "partial", "failed"].includes(progress.phase);
  const regrouping = session.automatic_regrouping?.job_id === progress.job_id ? session.automatic_regrouping : null;
  const lineage = Array.isArray(regrouping?.lineage) ? regrouping.lineage : [];
  const newGroupCount = new Set(lineage.flatMap(item => Array.isArray(item.child_group_ids) ? item.child_group_ids : [])).size;
  const stopWords = {
    replacement_requires_review: ["기존 규칙을 교체할 후계 그룹 확인이 필요해 자동 분리를 멈췄습니다.", "Automatic regrouping stopped because the successor to an existing rule needs review."],
    no_structural_change: ["새 그룹으로 나눌 구조 차이를 찾지 못했습니다.", "No structural difference was found for a new group."],
    group_limit: ["그룹 수 한도에 도달했습니다.", "The group limit was reached."],
    invalid_regroup_proposal: ["재분류 결과가 로그 배정 조건을 충족하지 못했습니다.", "The regrouping proposal did not satisfy the log partition requirements."],
    regroup_request_failed: ["자동 분리 요청을 완료하지 못했습니다.", "The automatic regrouping request did not complete."],
    input_budget: ["모델 입력 한도를 넘어 자동 분리를 진행하지 못했습니다.", "The model input limit prevented automatic regrouping."],
  };
  const status = value => finished && ["pending", "checking"].includes(value) ? w("검사 안 됨", "Not checked")
    : ({ passed: w("적용 성공", "Applied"), failed: w("적용 실패", "Failed"), checking: w("검사 중", "Checking"), pending: w("대기", "Pending") })[value];
  const stage = (item, key, good) => ["pending", "checking"].includes(item.status) && item[key] === "unknown" ? "—"
    : good.includes(item[key]) ? w("성공", "Passed") : ["unknown", undefined].includes(item[key]) ? w("기록 없음", "Not recorded") : w("실패", "Failed");
  const label = item => session.cases?.find(row => row.case_id === item.case_id)?.case_name
    || w(`로그 ${progress.cases.indexOf(item) + 1}`, `Log ${progress.cases.indexOf(item) + 1}`);
  return <>
    <section className="pw-live-progress" aria-label={w("규칙 생성과 적용 진행", "Rule authoring and inspection progress")} data-phase={progress.phase}>
      <div className="pw-live-phase"><span className={progress.running ? "pw-live-dot is-running" : "pw-live-dot"} aria-hidden="true" />
        <strong>{parserAuthoringPhaseLabel(progress.phase, english)}</strong>
        {progress.attempt > 0 && <span>{w(`시도 ${progress.attempt}`, `Attempt ${progress.attempt}`)}</span>}
        {progress.group_id && <span className="pw-live-group">{group?.name || w("자동 분리한 그룹", "Automatically split group")}</span>}
      </div>
      <div className="pw-live-stats">{waiting ? <span>{progress.phase === "pending" ? w("작업 시작 대기 중", "Waiting for the job to start") : w("모델 응답 대기 중", "Waiting for the model")}</span>
        : <span>{w(`${progress.checked}/${progress.total}건 검사`, `${progress.checked}/${progress.total} checked`)}</span>}
        {!waiting && progress.checked > 0 && <><span data-result="passed">{w(`성공 ${progress.passed}`, `${progress.passed} passed`)}</span><span data-result="failed">{w(`실패 ${progress.failed}`, `${progress.failed} failed`)}</span></>}
        {finished && progress.checked < progress.total && <span>{w(`미검사 ${progress.total - progress.checked}`, `${progress.total - progress.checked} not checked`)}</span>}
        {progress.regrouped_group_count > 0 && <span>{w(`자동 분리 ${progress.regrouped_group_count}개 그룹`, `${progress.regrouped_group_count} groups created automatically`)}</span>}
        <button type="button" className="text-button" onClick={() => setOpen(true)}>{w("문항별 진행 보기", "View per-log progress")}</button>
      </div>
      <div className="pw-live-meter">{checking && progress.total > 0 && <progress max={progress.total} value={progress.checked} aria-label={w("현재 시도의 규칙 검사 진행", "Rule inspection in this attempt")} />}</div>
      <span className="sr-only" role="status">{parserAuthoringPhaseLabel(progress.phase, english)}</span>
    </section>
    <Dialog open={open} title={w("문항별 규칙 검사", "Rule checks by log")} onClose={() => setOpen(false)} className="parser-dialog pw-live-dialog">
      <div className="pw-live-dialog-heading"><strong>{parserAuthoringPhaseLabel(progress.phase, english)}</strong><span>{w(`시도 ${progress.attempt || 0} / 검사 ${progress.checked}/${progress.total}`, `Attempt ${progress.attempt || 0} / checked ${progress.checked}/${progress.total}`)}</span>
        <label className="checkbox-row"><input type="checkbox" checked={failedOnly} onChange={event => { setFailedOnly(event.target.checked); setOffset(0); }} />{w("실패한 로그만", "Failed logs only")}</label></div>
      <DataTable label={w("규칙 적용 결과", "Rule application results")} data={rows.slice(page, page + 10)} getRowId={item => item.case_id} columns={[
        { id: "log", header: w("로그", "Log"), width: 300, render: item => <button type="button" className="text-button" disabled={!onSelectCase} onClick={() => { setOpen(false); onSelectCase?.(item.case_id); }}>{label(item)}</button> },
        { id: "status", header: w("결과", "Result"), render: item => <span className="pw-live-result" data-result={item.status}>{status(item.status)}</span> },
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
          <strong>{session.groups?.find(group => group.group_id === item.parent_group_id)?.name || w("기존 그룹", "Original group")}</strong>
          <span>{w(`로그 ${item.moved_count}건 이동 / 새 그룹 ${item.child_group_ids?.length || 0}개`, `${item.moved_count} logs moved / ${item.child_group_ids?.length || 0} new groups`)}</span>
        </li>)}{(Array.isArray(regrouping.stops) ? regrouping.stops : []).filter(item => Object.hasOwn(stopWords, item.code)).map((item, index) => <li key={`${item.code}:${index}`}>
          <strong>{item.group_id ? session.groups?.find(group => group.group_id === item.group_id)?.name || w("기존 그룹", "Original group") : w("전체 작업", "Overall work")}</strong>
          <span>{w(...stopWords[item.code])}</span>
        </li>)}</ul>
        {lineage.length > 0 && <p>{w("변경한 그룹의 수집 범위와 장비 표시는 다시 확인해야 합니다.", "Review collection scope and device notation for changed groups.")}</p>}
      </section>}
      <p className="pw-inline-note">{w("현재 시도의 생성용 로그 검사입니다. 새 시도를 시작하면 건수는 다시 집계됩니다. 추출값의 사람 확인과 운영 반영은 별도입니다.", "These checks cover authoring inputs in the current attempt. Counts restart for each attempt. Human extraction review and Production approval remain separate.")}</p>
    </Dialog>
  </>;
}
