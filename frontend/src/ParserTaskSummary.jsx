import { useConsolePreferences } from "./consolePreferences.jsx";
import { parserWorkflowSummary, parserWorkflowText, parserWorkflowBlocker } from "./parserWorkflow.js";
import "./parserTask.css";

export default function ParserTaskSummary({ session, busy = false, onAction, compact = false, onViewIssues, actionDisabled = false, groupChangesPending = false, hideAction = false, nextAction }) {
  const { locale } = useConsolePreferences(), english = locale === "en", w = (ko, en) => english ? en : ko;
  const summary = parserWorkflowSummary(session), canonical = parserWorkflowText(summary, english);
  const text = groupChangesPending ? { ...canonical, title: w("그룹 변경이 아직 저장되지 않았습니다", "Group changes are not saved"), reason: w("먼저 그룹 변경을 저장하세요. 파서 생성과 이전 검증 기록은 저장 후 상태에 맞춰 안내합니다.", "Save the group changes first. Parser authoring and previous checks will be assessed against the saved work."), action: { kind: "save_groups" }, actionLabel: w("그룹 변경 저장", "Save group changes"), tone: "review" } : canonical;
  const blockers = groupChangesPending ? [] : summary.blockers || [], action = nextAction || text.action;
  return <section className={`pw-task-summary${compact ? " is-compact" : ""}`} aria-label={w("현재 상태와 다음 작업", "Current status and next action")} data-tone={text.tone}>
    <div className="pw-task-current"><div><span className="pw-task-eyebrow">{w("현재 상태", "Current status")}</span><h3>{text.title}</h3><p>{text.reason}</p></div>
      {!hideAction && action.kind !== "wait" && <div className="pw-task-next"><span>{w("다음 작업", "Next action")}</span><button type="button" className="primary" disabled={busy || actionDisabled || !onAction} onClick={() => onAction(action)}>{nextAction?.label || text.actionLabel}</button></div>}
    </div>
    <div className="pw-task-context"><span>{w("운영 사용", "Production")}: {summary.production_applied === true ? summary.stage === "saved" ? w("저장본 사용 중", "Saved version active") : w("이전 저장본 사용 중", "Earlier saved version active") : summary.production_applied === false ? w("저장본 미적용", "Saved version not applied") : w("저장본 기준 별도 확인", "Check saved version separately")}</span>
      {summary.selection?.excluded_count > 0 && <span>{w(`이번 검증에서 ${summary.selection.excluded_count}개 그룹 미포함`, `${summary.selection.excluded_count} groups not included in this validation`)}</span>}
      {blockers.length > 0 && onViewIssues && <button type="button" className="text-button" onClick={onViewIssues}>{summary.blockers_truncated ? w(`남은 작업 ${blockers.length}개 이상`, `At least ${blockers.length} remaining tasks`) : w(`남은 작업 ${blockers.length}개`, `${blockers.length} remaining tasks`)}</button>}
    </div>
    {!compact && blockers.length > 0 && <ol className="pw-task-issues" aria-label={w("해결할 항목", "Items to resolve")}>{blockers.slice(0, 4).map((item, index) => {
      const detail = parserWorkflowBlocker(item, session, english);
      return <li key={`${item.code}:${item.group_id || ""}:${item.case_id || ""}:${item.field || ""}:${index}`}>
        <div><strong>{detail.title}{detail.count > 0 ? ` (${detail.count})` : ""}</strong><span>{[detail.groupName, detail.caseName].filter(Boolean).join(" / ") || w("선택한 검증 범위", "Selected validation scope")}</span></div>
        <button type="button" className="text-button" disabled={busy || !onAction} onClick={() => onAction(detail.action)}>{detail.actionLabel}</button>
      </li>;
    })}{!compact && blockers.length > 4 && <li><button type="button" className="text-button" onClick={onViewIssues}>{w(`나머지 ${blockers.length - 4}개 보기`, `View ${blockers.length - 4} more`)}</button></li>}</ol>}
  </section>;
}
