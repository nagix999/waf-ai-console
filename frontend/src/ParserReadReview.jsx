import { useEffect, useMemo, useRef, useState } from "react";
import { useConsolePreferences } from "./consolePreferences.jsx";
import Dialog from "./Dialog.jsx";
import ParserSourcePager from "./ParserSourcePager.jsx";
import ParserSourceViewer from "./ParserSourceViewer.jsx";
import { ParserFramingSummary } from "./ParserRuleEditor.jsx";
import { WORKBENCH_FIELDS, parserFieldValue, parserValueText } from "./parserWorkbench.js";
import {
  NORMALIZATION_FIELDS, FIELD_STATE_WORDS, SCOPE_WORDS, workbenchV2Cases,
  groupForCase, ruleName, caseSelection, normalizationState, proposedFieldSpans,
  actualFieldSpans, confirmedExcludedSpans, latestGroupProposal,
} from "./parserWorkbenchV2.js";
import { preparedReviewSelection, reviewableExpectationFields } from "./ParserReadReviewState.js";
import ParserTaskSummary from "./ParserTaskSummary.jsx";
import ParserAuthoringProgress from "./ParserAuthoringProgress.jsx";
import { parserWorkflowSummary, parserWorkflowBlocker, parserGenerationFailure } from "./parserWorkflow.js";

function needsScope(group) {
  return group?.rule?.content_scope === "body_only" && group.format_confirmation?.scope !== true;
}
function needsFraming(group) {
  return Boolean(group?.rule?.framing?.kind && group.rule.framing.kind !== "none"
    && group.format_confirmation?.framing !== true);
}

export default function ParserReadReview({
  session, busy, onPreview, onSaveExpectation, onValidate, onSaveCandidate,
  onConfirmGroup, onModel, onImprove, onManageFormats, onManageGroups, onJobs,
  FieldExpectation, RuleStageChecks, onRefresh, onSources, progressDialogOpen, onProgressDialogOpenChange,
}) {
  const { locale } = useConsolePreferences(), w = (ko, en) => locale === "en" ? en : ko;
  const locked = session.rules_locked === true, groups = session.groups || [];
  const prepared = groups.filter(group => group.rule && group.generation_status !== "failed");
  const selectionKey = JSON.stringify([session.id, session.selected_group_ids,
    groups.map(group => [group.group_id, Boolean(group.rule), group.generation_status]), locked]);
  const [selectedIds, setSelectedIds] = useState(() => preparedReviewSelection(session).ids);
  const [selected, setSelected] = useState(""), [field, setField] = useState("body");
  const [groupFilter, setGroupFilter] = useState(""), [subset, setSubset] = useState(locked ? "holdout" : "all");
  const [displayMode, setDisplayMode] = useState(locked ? "actual" : "proposed");
  const [technical, setTechnical] = useState(false), [expanded, setExpanded] = useState(false);
  const [lockOpen, setLockOpen] = useState(false), [saveOpen, setSaveOpen] = useState(false);
  const [candidateName, setCandidateName] = useState(""), [split, setSplit] = useState(50);
  const [editField, setEditField] = useState(false), [sourceJump, setSourceJump] = useState(0);
  const [confirmationNotice, setConfirmationNotice] = useState("");
  const [issuesOpen, setIssuesOpen] = useState(false), [generationGroup, setGenerationGroup] = useState(null);
  const [selectionOpen, setSelectionOpen] = useState(false), [declarationOpen, setDeclarationOpen] = useState(false), [menuOpen, setMenuOpen] = useState(false);
  const reviewTarget = useRef(""), mounted = useRef(true);
  useEffect(() => { mounted.current = true; return () => { mounted.current = false; }; }, []);
  useEffect(() => { setSelectedIds(preparedReviewSelection(session).ids); }, [selectionKey]);
  useEffect(() => {
    setSubset(locked ? "holdout" : "all"); setDisplayMode(locked ? "actual" : "proposed");
    setSelected(""); setGroupFilter("");
  }, [session.id, locked]);
  useEffect(() => {
    // A completed automatic split may replace the filtered parent group.
    // Preserve the selected source case whenever it still exists.
    if (groupFilter && !groups.some(item => item.group_id === groupFilter)) setGroupFilter("");
    if (selected && !(session.cases || []).some(item => item.case_id === selected)) setSelected("");
  }, [session.groups, session.cases, groupFilter, selected]);
  const cases = useMemo(() => workbenchV2Cases(session, locked).filter(item => {
    const group = groupForCase(session, item);
    return (!groupFilter || group?.group_id === groupFilter) && (subset === "all" || item.role === subset);
  }), [session, locked, groupFilter, subset]);
  const current = cases.find(item => item.case_id === selected) || cases[0];
  reviewTarget.current = `${session.id}:${current?.case_id}:${displayMode}`;
  const currentIndex = cases.findIndex(item => item.case_id === current?.case_id);
  const group = groupForCase(session, current), proposal = group?.rule || latestGroupProposal(session, group?.group_id);
  const rawHidden = !current || current.heldout_hidden === true || current.role === "holdout" && !locked;
  const selection = caseSelection(current), selectedRuleId = current?.selected_rule_id || selection.selected_rule_id || selection.rule_id;
  const diagnostics = current?.rule_diagnostics || [];
  const proposedDiagnostic = group ? diagnostics.find(row => current?.proposed_rule_ids?.includes(row.rule_id))
    || diagnostics.find(row => row.rule_id === group.rule_id) : null;
  const actualDiagnostic = selectedRuleId ? diagnostics.find(row => row.rule_id === selectedRuleId) : null;
  const showingProposal = displayMode === "proposed" && proposedDiagnostic?.parsed && proposedDiagnostic.source?.valid === true;
  const diagnostic = showingProposal ? proposedDiagnostic : actualDiagnostic;
  const candidate = current?.candidate || {}, parsed = candidate.parsed_request || candidate;
  const displayedParsed = showingProposal ? diagnostic.parsed : parsed;
  const value = key => {
    const compared = !showingProposal && current?.comparisons?.find(row => row.field === key);
    return compared ? compared.actual : parserFieldValue(displayedParsed, key);
  };
  const state = key => showingProposal ? normalizationState(displayedParsed, key)
    : current?.field_states?.[key] || normalizationState(displayedParsed, key);
  const fieldSpans = key => showingProposal ? proposedFieldSpans(diagnostic, key) : actualFieldSpans(current, key);
  const spans = fieldSpans(field);
  const exclusions = showingProposal ? diagnostic.runtime_eligible === true
    ? (diagnostic.extraction?.excluded_spans || []).map(([start, end]) => ({ start, end })) : [] : confirmedExcludedSpans(current);
  const expectation = session.expectations?.find(item => item.case_id === current?.case_id);
  const confirmedFields = expectation?.fields || {};
  const hasReviewedValues = Object.values(confirmedFields).some(item => ["present", "absent", "uncollected"].includes(item?.state));
  const reviewable = reviewableExpectationFields({
    values: Object.fromEntries(WORKBENCH_FIELDS.map(key => [key, value(key)])),
    states: Object.fromEntries(WORKBENCH_FIELDS.map(key => [key, state(key)])),
    spans: Object.fromEntries(WORKBENCH_FIELDS.map(key => [key, fieldSpans(key)])),
    existing: confirmedFields, rawLength: Array.from(current?.raw_payload || "").length,
  });
  const fieldValue = value(field), valueText = fieldValue == null ? "" : parserValueText(fieldValue, field);
  const fieldState = state(field), emptyBodyLabel = field === "body" && fieldState === "absent" && !valueText
    ? w("수집된 본문 내용 없음", "No body content in this capture") : undefined;
  const actualGroup = groups.find(item => item.rule_id === selectedRuleId);
  const baselineRule = (session.baseline_rules || []).find(item => item.rule_id === selectedRuleId);
  const displayedRule = showingProposal ? proposal : actualGroup?.rule || baselineRule?.definition || baselineRule;
  const displayedFraming = diagnostic?.framing || displayedRule?.framing || displayedParsed?.normalization?.framing;
  const framingConfirmed = diagnostic?.format_confirmation?.framing === true
    || displayedParsed?.normalization?.framing?.confirmed === true;
  const chosen = groups.filter(item => selectedIds.includes(item.group_id));
  const selectedReady = chosen.length > 0 && chosen.every(item => item.rule && item.generation_status !== "failed");
  const unresolved = chosen.find(item => needsScope(item) || needsFraming(item));
  const canLock = selectedReady && !unresolved;
  const summary = session.validation_summary;
  const workflow = parserWorkflowSummary(session);
  const generationIssue = generationGroup ? parserGenerationFailure(session, generationGroup, locale === "en") : null;
  const failedGroup = groups.find(row => row.group_id === generationGroup);
  const jumpKey = `${current?.case_id}:${field}:${showingProposal}:${spans.map(row => `${row.start}-${row.end}`).join(",")}:${sourceJump}`;
  useEffect(() => { setEditField(false); setConfirmationNotice(""); }, [current?.case_id, displayMode]);
  useEffect(() => { if (declarationOpen && group && !needsScope(group) && !needsFraming(group)) setDeclarationOpen(false); }, [group?.format_confirmation?.scope, group?.format_confirmation?.framing]);

  function pickGroup(id) {
    setGroupFilter(id); setSelected("");
  }
  function pickField(key) {
    setField(key); setEditField(false); setSourceJump(value => value + 1);
  }
  function navigateLog(direction) {
    const index = currentIndex + direction;
    if (index >= 0 && index < cases.length) setSelected(cases[index].case_id);
  }
  function focusTask(action) {
    const targetGroup = groups.find(item => item.group_id === action?.group_id);
    const targetCase = session.cases?.find(item => item.case_id === action?.case_id && item.heldout_hidden !== true && (item.role !== "holdout" || locked));
    if (targetCase) { setGroupFilter(""); setSubset(targetCase.role === "holdout" ? "holdout" : "all"); setSelected(targetCase.case_id); }
    else if (targetGroup) { setGroupFilter(targetGroup.group_id); setSubset("all"); setSelected(""); }
    if (WORKBENCH_FIELDS.includes(action?.field)) setField(action.field);
    setSourceJump(value => value + 1);
  }
  function runTask(action) {
    if (!action || busy) return;
    focusTask(action); setIssuesOpen(false);
    switch (action.kind) {
      case "confirm_groups": return onManageGroups?.();
      case "group_logs": return onModel?.("discover");
      case "generate_rules": return onModel?.("generate", action.group_id ? [action.group_id] : undefined);
      case "review_generation": return setGenerationGroup(action.group_id || groups.find(item => item.generation_status === "failed")?.group_id || groups[0]?.group_id || null);
      case "confirm_scope": case "confirm_framing": {
        const target = targetGroupForAction(action);
        if (target) { pickGroup(target.group_id); setDeclarationOpen(true); }
        return;
      }
      case "start_validation": if (canLock && !locked) { setSelectionOpen(false); setLockOpen(true); } return;
      case "review_expected": {
        setConfirmationNotice(w("선택한 추출값을 원문과 대조해 확인하거나 올바른 값을 지정하세요. 파서 자체를 수정하는 작업은 아닙니다.", "Confirm the selected value against the source or set its correct value. This does not edit the parser itself."));
        return;
      }
      case "review_mismatch": setDisplayMode("actual"); return;
      case "review_rule": return setTechnical(true);
      case "create_improvement": return onImprove?.();
      case "refresh_validation": return locked ? onValidate?.() : onPreview?.();
      case "save_candidate": if (workflow.can_save && summary?.ready) setSaveOpen(true); return;
      case "create_official_test": if (typeof window !== "undefined") window.location.hash = "#evaluate/tests/new"; return;
      case "refresh": return onRefresh?.();
      default: return;
    }
  }
  function targetGroupForAction(action) {
    return groups.find(item => item.group_id === action.group_id) || chosen.find(item => action.kind === "confirm_scope" ? needsScope(item) : needsFraming(item));
  }
  async function confirmLog() {
    if (busy || rawHidden || !reviewable.accepted.length) return;
    const target = reviewTarget.current;
    setConfirmationNotice("");
    if (await onSaveExpectation?.([{ case_id: current.case_id, fields: reviewable.fields }])) {
      if (mounted.current && reviewTarget.current === target) setConfirmationNotice(w(`${reviewable.accepted.length}개 값을 확인했습니다.`, `${reviewable.accepted.length} values reviewed.`));
    }
  }
  async function confirmDeclaration(kind) {
    if (busy || locked || !group?.rule) return;
    await onConfirmGroup?.(group.group_id, {
      scope: kind === "scope" || group.format_confirmation?.scope === true,
      framing: kind === "framing" || group.format_confirmation?.framing === true,
    });
  }
  const confirmationChecks = group?.rule && !rawHidden && (group.rule.content_scope === "body_only"
    || group.rule.framing?.kind && group.rule.framing.kind !== "none") && <div className="pw-simple-checks" aria-label={w("원문과 비교할 내용", "Confirm against the source")}>
    {group.rule.content_scope === "body_only" && <div className="pw-simple-check" role="group" aria-label={w("본문 수집 범위 확인", "Confirm body collection scope")} data-confirmed={group.format_confirmation?.scope === true}>
      <span>{w("이 그룹에는 HTTP 본문만 담겨 있습니다.", "This group contains HTTP bodies only.")}</span>
      {group.format_confirmation?.scope === true ? <strong>{w("확인됨", "Confirmed")}</strong>
        : <button type="button" className="secondary" disabled={busy || locked || !onConfirmGroup} onClick={() => confirmDeclaration("scope")}>{w("맞음", "Correct")}</button>}
      {!locked && onManageFormats && <button type="button" className="text-button" disabled={busy} onClick={() => onManageFormats(group.group_id, "scope")}>{w("수정", "Edit")}</button>}
    </div>}
    {group.rule.framing?.kind && group.rule.framing.kind !== "none" && <div className="pw-simple-check" role="group" aria-label={w("장비가 붙인 표시 확인", "Confirm device-added notation")} data-confirmed={group.format_confirmation?.framing === true}>
      <div><span>{w("아래 표기는 요청 내용이 아니라 장비가 붙인 표시입니다.", "The following notation was added by the device, not sent in the request.")}</span>
        <ParserFramingSummary framing={group.rule.framing} confirmed={group.format_confirmation?.framing === true} /></div>
      {group.format_confirmation?.framing === true ? <strong>{w("확인됨", "Confirmed")}</strong>
        : <button type="button" className="secondary" disabled={busy || locked || !onConfirmGroup} onClick={() => confirmDeclaration("framing")}>{w("맞음", "Correct")}</button>}
      {!locked && onManageFormats && <button type="button" className="text-button" disabled={busy} onClick={() => onManageFormats(group.group_id, "framing")}>{w("수정", "Edit")}</button>}
    </div>}
  </div>;

  const rawPane = <section className="pw-compare-pane pw-v2-raw">
    <div className="pw-pane-heading"><h3>{w("payload 원문", "Raw payload")}</h3><span>{locked ? w("검증용 / 생성에 사용하지 않은 로그", "Validation / not used for authoring") : w("생성용 샘플", "Authoring sample")}</span></div>
    <ParserSourceViewer value={current?.raw_payload} label={w("선택한 payload 원문", "Selected raw payload")}
      highlighted={spans} excluded={exclusions} jumpKey={jumpKey} resetKey={current?.case_id} searchable onExpand={() => setExpanded(true)} />
    <div className="pw-source-status"><span className="pw-source-key" aria-hidden="true" />{spans.length
      ? w("서버에서 확인한 원문 위치", "Server-verified source position") : w("이 값의 원문 위치를 확인하지 못했습니다.", "No verified source position for this value.")}</div>
  </section>;
  const resultPane = <section className="pw-compare-pane pw-v2-fields">
    <div className="pw-pane-heading"><h3>{w("추출된 필드", "Extracted fields")}</h3><span>{showingProposal
      ? w("생성한 파서 결과", "Generated parser output") : w("실제 적용 결과", "Applied parser output")}</span></div>
    <table className="pw-normalized-fields pw-field-summary"><thead><tr>
      <th scope="col">{w("항목", "Field")}</th><th scope="col">{w("추출값", "Extracted value")}</th><th scope="col">{w("상태", "State")}</th>
    </tr></thead><tbody>{WORKBENCH_FIELDS.map(key => {
      const actual = value(key), fieldStatus = state(key);
      const text = key === "body" && fieldStatus === "absent" && (actual == null || actual === "")
        ? w("수집된 본문 내용 없음", "No body content in this capture") : actual == null ? "—" : parserValueText(actual, key);
      return <tr key={key} className={field === key ? "pw-field-selected" : ""}>
        <th scope="row"><button type="button" className="text-button" title={`${w(...NORMALIZATION_FIELDS[key])}: ${FIELD_STATE_WORDS[fieldStatus] ? w(...FIELD_STATE_WORDS[fieldStatus]) : w("확인 필요", "Needs review")}`} aria-pressed={field === key} onClick={() => pickField(key)}>{w(...NORMALIZATION_FIELDS[key])}</button></th>
        <td><button type="button" className="pw-field-value-button" title={text.length > 70 ? text : undefined}
          onClick={() => pickField(key)} aria-label={`${w(...NORMALIZATION_FIELDS[key])} ${w("상세 보기", "details")}`}>{text}</button></td>
        <td>{FIELD_STATE_WORDS[fieldStatus] ? w(...FIELD_STATE_WORDS[fieldStatus]) : w("확인 필요", "Needs review")}</td>
      </tr>;
    })}</tbody></table>
    <div className="pw-selected-field">
      <div className="pw-selected-field-heading"><h4>{w(...NORMALIZATION_FIELDS[field])}</h4>
        <div className="pw-simple-field-actions"><span>{confirmedFields[field]?.state && confirmedFields[field].state !== "unknown"
          ? w("확인한 값 있음", "Reviewed value saved") : w("확인 전", "Not reviewed")}</span>
          <button type="button" className="text-button" disabled={busy} onClick={() => setEditField(value => !value)}>{w("올바른 추출값 지정", "Set correct extraction value")}</button></div>
      </div>
      <ParserSourceViewer value={valueText} emptyLabel={emptyBodyLabel} resetKey={`${current?.case_id}:${field}:${showingProposal}`}
        label={`${w(...NORMALIZATION_FIELDS[field])} ${w("추출값", "extracted value")}`} />
      {confirmedFields[field]?.state === "present" && <p className="pw-field-expected-preview" title={parserValueText(confirmedFields[field].value, field)}>
        {w("확인한 값", "Reviewed value")}: {parserValueText(confirmedFields[field].value, field)}</p>}
    </div>
    <div className="pw-simple-log-confirm">
      <span role={confirmationNotice ? "status" : undefined}>{confirmationNotice || (reviewable.accepted.length
        ? w(`원문 위치가 확인된 ${reviewable.accepted.length}개 값`, `${reviewable.accepted.length} source-linked values`)
        : hasReviewedValues ? w("확인한 값이 저장되어 있습니다.", "Reviewed values are saved.")
          : w("수정 버튼으로 원문에서 확인한 값을 입력하세요.", "Use Edit to record the correct source values."))}</span>
      {reviewable.accepted.length > 0 && <button type="button" className="secondary" disabled={busy || rawHidden}
        title={w("표시된 값만 확인합니다. 찾지 못한 값이나 기존에 수정한 값은 바꾸지 않습니다.", "Review only displayed source-linked values. Missing or previously corrected values are unchanged.")}
        onClick={confirmLog}>{w("추출값이 맞음", "Extracted values are correct")}</button>}
    </div>
  </section>;

  return <div className="pw-focus-review pw-v2-review pw-simple-review" style={{ "--pw-source-ratio": `${split}%` }}>
    <ParserTaskSummary session={session} compact busy={busy} onAction={runTask} onViewIssues={() => setIssuesOpen(true)} />
    <ParserAuthoringProgress session={session} open={progressDialogOpen} onOpenChange={onProgressDialogOpenChange} onSelectCase={caseId => {
      if ((session.cases || []).some(item => item.case_id === caseId && item.role === "authoring")) {
        setGroupFilter(""); setSubset("authoring"); setSelected(caseId); setSourceJump(value => value + 1);
      }
    }} />
    <Dialog open={selectionOpen} title={w("검증 대상 그룹", "Validation groups")} onClose={() => setSelectionOpen(false)} className="parser-dialog">
    <section className="pw-simple-groups" aria-label={w("검증 대상 그룹", "Validation groups")}>
      <div className="pw-simple-group-heading"><strong>{w("검증 대상 그룹", "Validation groups")}</strong>
        <span>{w(`${groups.length}개 중 ${prepared.length}개 생성 / ${selectedIds.length}개 선택`, `${prepared.length} of ${groups.length} generated / ${selectedIds.length} selected`)}</span>
        {!locked && ["generation_partial", "generation_failed", "selection_invalid"].includes(workflow.state) && <button type="button" className="secondary" disabled={busy || !canLock} onClick={() => { setSelectionOpen(false); setLockOpen(true); }}>{w(`선택한 ${chosen.length}개 그룹으로 검증`, `Validate ${chosen.length} selected groups`)}</button>}
      </div>
      <div className="pw-simple-group-list">{groups.map(item => {
        const ready = item.rule && item.generation_status !== "failed";
        const failed = item.generation_status === "failed" || !item.rule && session.group_attempts?.find(attempt => attempt.group_id === item.group_id)?.status === "failed";
        const reviewNeeded = ready && (needsScope(item) || needsFraming(item));
        return <div className="pw-simple-group" key={item.group_id} data-selected={selectedIds.includes(item.group_id)}>
          <label><input type="checkbox" checked={selectedIds.includes(item.group_id)} disabled={busy || locked || !ready && !selectedIds.includes(item.group_id)}
            onChange={event => setSelectedIds(ids => event.target.checked ? [...ids, item.group_id] : ids.filter(id => id !== item.group_id))} />
            <span>{item.name}</span></label>
          <span className={ready && !reviewNeeded ? "pw-result-ready" : "pw-result-needs-review"}>{!ready ? failed ? w("생성 실패", "Generation failed") : w("생성 전", "Not created")
            : reviewNeeded ? w("수집 방식 미확인", "Collection scope not confirmed") : w("생성 완료 / 검증 별도", "Generated / validation separate")}</span>
          {!ready && !locked && onModel && <button type="button" className="text-button" disabled={busy}
            aria-label={`${item.name} ${w("생성 상태 보기", "generation details")}`} onClick={() => { setSelectionOpen(false); if (failed) setGenerationGroup(item.group_id); else onModel("generate", [item.group_id]); }}>{failed ? w("실패 원인", "Failure reason") : w("파서 생성", "Generate parser")}</button>}
          {ready && reviewNeeded && <button type="button" className="text-button" disabled={busy} onClick={() => { setSelectionOpen(false); runTask({ kind: needsScope(item) ? "confirm_scope" : "confirm_framing", group_id: item.group_id }); }}>{w("수집 방식 확인", "Confirm collection details")}</button>}
          {ready && <button type="button" className="text-button" onClick={() => { pickGroup(item.group_id); setSelectionOpen(false); }}>{w("로그 보기", "View logs")}</button>}
        </div>;
      })}</div>
    </section>
    <p className="pw-inline-note">{locked ? w("검증을 시작한 그룹 선택은 고정됩니다.", "Group selection is locked after validation starts.") : w("선택 내용은 파싱 검증을 시작할 때 저장됩니다. 미포함 그룹과 실패 기록은 보존합니다.", "The selection is saved when validation starts. Excluded groups and failure history are preserved.")}</p>
    <button type="button" className="secondary" onClick={() => setSelectionOpen(false)}>{w("선택 완료", "Done selecting")}</button>
    </Dialog>
    <div className="pw-workspace-tools pw-simple-log-tools"><div className="pw-workspace-selectors">
      <label>{w("로그 그룹", "Log group")}<select value={groupFilter} onChange={event => pickGroup(event.target.value)}>
        <option value="">{w("모든 그룹", "All groups")}</option>{groups.map(item => <option key={item.group_id} value={item.group_id}>{item.name}</option>)}</select></label>
      <label className="pw-log-select-label">{w("로그", "Log")}<select aria-label={w("로그 목록 페이지", "Log list pages")} value={current?.case_id || ""}
        onChange={event => setSelected(event.target.value)}>{!cases.length && <option value="">{w("표시할 로그 없음", "No logs to show")}</option>}
        {cases.map((item, index) => <option key={item.case_id} value={item.case_id}>{index + 1}. {item.case_name || w("이름 없는 로그", "Unnamed log")}</option>)}</select></label>
      <div className="pw-log-navigation" role="group" aria-label={w("선택한 로그 이동", "Selected log navigation")}>
        <button type="button" className="secondary" disabled={currentIndex <= 0} onClick={() => navigateLog(-1)} aria-label={w("이전 로그", "Previous log")}>←</button>
        <span>{currentIndex < 0 ? 0 : currentIndex + 1} / {cases.length}</span>
        <button type="button" className="secondary" disabled={currentIndex < 0 || currentIndex >= cases.length - 1} onClick={() => navigateLog(1)} aria-label={w("다음 로그", "Next log")}>→</button>
      </div>
      {locked && <label>{w("로그 구분", "Log subset")}<select value={subset} onChange={event => { setSubset(event.target.value); setSelected(""); }}>
        <option value="holdout">{w("검증용 로그", "Validation logs")}</option><option value="authoring">{w("생성용 로그", "Authoring logs")}</option><option value="all">{w("전체", "All")}</option>
      </select></label>}
    </div><div className="parser-actions"><button type="button" className="secondary" disabled={busy} onClick={() => setSelectionOpen(true)}>{w(`검증 대상 ${chosen.length}개 그룹`, `${chosen.length} validation groups`)}</button><button type="button" className="text-button" disabled={busy} onClick={() => setMenuOpen(true)}>{w("작업 메뉴", "Work actions")}</button></div></div>
    {!rawHidden ? <div className="pw-focus-compare pw-v2-compare">{rawPane}{resultPane}</div>
      : <section className="pw-workspace-empty"><h3>{locked ? w("이 그룹에는 검증용 로그가 없습니다.", "This group has no validation logs.")
        : w("아직 추출 결과가 없습니다.", "No extracted fields yet.")}</h3>
        <p>{locked ? w("다른 그룹을 선택하거나 로그 구분을 전체로 바꾸세요.", "Select another group or show all logs.")
          : w("파서가 생성된 그룹을 선택해 추출 결과를 확인하세요.", "Select a generated group to inspect its extraction.")}</p></section>}
    <footer className="pw-workspace-footer">
      <div className="pw-footer-guidance">{locked && summary ? <>
        <span>{w("사람이 확인한 값 기준", "Human-reviewed values only")}: {w("일치", "Matching")} {summary.selected_field_matches ?? summary.field_matches ?? 0}/{summary.selected_field_total ?? summary.field_total ?? 0}
          {` / ${w("불일치", "Mismatches")} ${summary.selected_field_mismatches ?? summary.field_mismatches ?? 0}`}
          {` / ${w("기존 처리 오류", "Regressions")} ${summary.regression_count ?? 0}`}
          {` / ${w("원문 위치 오류", "Source errors")} ${summary.source_error_count ?? 0}`}</span>
      </> : <span>{!chosen.length ? w("저장할 그룹을 하나 이상 선택하세요.", "Select at least one group to save.")
        : unresolved ? w(`${unresolved.name}: ${needsScope(unresolved) ? "본문만 수집했는지" : "장비가 붙인 표시인지"} 확인하세요.`,
          `${unresolved.name}: confirm ${needsScope(unresolved) ? "the body-only collection scope" : "device-added notation"}.`)
          : w(`선택한 ${chosen.length}개 그룹을 검증합니다. 나머지 그룹과 이전 기록은 보존합니다.`,
            `Validate ${chosen.length} selected groups. Other groups and previous records are preserved.`)}</span>}
        {!locked && unresolved && <button type="button" className="text-button" onClick={() => runTask({ kind: needsScope(unresolved) ? "confirm_scope" : "confirm_framing", group_id: unresolved.group_id })}>{w("수집 방식 확인", "Confirm collection details")}</button>}
      </div>
      <span className="pw-task-scope-note">{w("정오탐 판정 평가와는 별개입니다.", "Separate from verdict evaluation.")}</span>
    </footer>
    <Dialog open={lockOpen} title={w("파싱 검증 시작", "Start parsing validation")} onClose={() => { if (!busy) setLockOpen(false); }}>
      <p>{w(`선택한 ${chosen.length}개 그룹을 생성에 사용하지 않은 로그로 검증합니다. 시작하면 파서와 그룹 선택이 고정됩니다.`,
        `Validate ${chosen.length} selected groups on logs not used for authoring. Starting locks the parsers and group selection.`)}</p>
      <p>{w("사람이 확인한 값은 수정할 수 있습니다. 파서를 바꾸려면 새 로그로 작업을 시작해야 합니다. 제외한 그룹도 기존 처리에 문제가 없는지 검사합니다.",
        "Reviewed values remain editable. Parser changes require new work and fresh logs. Excluded groups are still checked for regressions.")}</p>
      <div className="parser-actions"><button type="button" className="secondary" disabled={busy} onClick={() => setLockOpen(false)}>{w("계속 비교", "Keep reviewing")}</button>
        <button type="button" className="primary" disabled={busy || !canLock} onClick={async () => {
          // The parent persists selection and validates with the returned revision
          // inside one busy fence. Do not invoke two stale-closure mutations here.
          if (await onValidate?.(selectedIds)) setLockOpen(false);
        }}>{w("고정하고 검증 시작", "Lock and start validation")}</button></div>
    </Dialog>
    <Dialog open={saveOpen} title={w("파서 저장", "Save parser")} onClose={() => { if (!busy) setSaveOpen(false); }}>
      <form className="parser-form" onSubmit={async event => { event.preventDefault(); if (await onSaveCandidate?.({ name: candidateName.trim() })) setSaveOpen(false); }}>
        <label>{w("파서 이름", "Parser name")}<input required autoComplete="off" maxLength={120} value={candidateName}
          onChange={event => setCandidateName(event.target.value)} placeholder={w("어떤 로그를 읽는 파서인지 입력", "Describe the logs this parser reads")} /></label>
        <p>{w("테스트에 사용할 파서로 저장합니다. 운영은 바뀌지 않으며 공식 테스트와 운영 반영 검토가 필요합니다.",
          "Save a parser for testing. Production is unchanged and still requires an Official Test and Production Review.")}</p>
        <div className="parser-actions"><button type="button" className="secondary" disabled={busy} onClick={() => setSaveOpen(false)}>{w("취소", "Cancel")}</button>
          <button type="submit" className="primary" disabled={busy || !candidateName.trim() || !workflow.can_save || summary?.ready !== true}>{w("파서 저장", "Save parser")}</button></div>
      </form>
    </Dialog>
    <Dialog open={menuOpen} title={w("작업 메뉴", "Work actions")} onClose={() => setMenuOpen(false)} className="parser-dialog">
      <div className="parser-actions">{!locked && onManageGroups && <button type="button" className="secondary" disabled={busy} onClick={() => { setMenuOpen(false); onManageGroups(); }}>{w("로그 그룹 수정", "Edit log groups")}</button>}
        {onSources && <button type="button" className="secondary" onClick={() => { setMenuOpen(false); onSources(); }}>{w("선택한 로그 정보", "Selected log information")}</button>}
        {onManageFormats && <button type="button" className="secondary" disabled={busy} onClick={() => { setMenuOpen(false); onManageFormats(group?.group_id); }}>{w("파서 고급 편집", "Advanced parser editor")}</button>}
        <button type="button" className="secondary" disabled={!current || rawHidden} onClick={() => { setMenuOpen(false); setTechnical(true); }}>{w("현재 로그 기술 기록", "Technical record for this log")}</button>
        {onJobs && <button type="button" className="secondary" onClick={() => { setMenuOpen(false); onJobs(); }}>{w("모델 작업 기록", "Model job history")}</button>}
        {locked && onImprove && <button type="button" className="secondary" onClick={() => { setMenuOpen(false); onImprove(); }}>{w("새 초안으로 파서 개선", "Improve in a new draft")}</button>}
      </div>
    </Dialog>
    <Dialog open={declarationOpen} title={w("수집 방식 확인", "Confirm collection method")} onClose={() => { if (!busy) setDeclarationOpen(false); }} className="parser-dialog pw-value-edit-dialog">
      {!rawHidden && <div className="pw-value-edit-layout"><section className="pw-value-edit-source"><h3>{w("이 그룹의 원문", "Source from this group")}</h3><ParserSourceViewer value={current?.raw_payload} label={w("수집 방식 확인용 원문", "Source for collection review")} resetKey={current?.case_id} searchable /></section>
        <section className="pw-value-edit-form"><h3>{group?.name}</h3>{confirmationChecks}<p className="pw-inline-note">{w("모델 제안만으로 확인 처리하지 않습니다. 이 그룹의 로그 수집 방식과 원문을 비교하세요.", "Model suggestions never count as approval. Compare the source and the collection process for this group.")}</p></section></div>}
    </Dialog>
    <Dialog open={issuesOpen} title={w("남은 작업과 발견된 문제", "Remaining work and detected issues")} onClose={() => setIssuesOpen(false)} className="parser-dialog pw-jobs-dialog">
      <p className="pw-inline-note">{w("확인이 필요한 값과 실제 추출 오류는 다릅니다. 항목을 선택하면 해당 로그와 필드로 이동합니다.", "Unreviewed values and actual extraction errors are different. Select an item to open its log and field.")}</p>
      <ol className="pw-task-issues pw-task-all-issues">{(workflow.blockers || []).map((item, index) => {
        const detail = parserWorkflowBlocker(item, session, locale === "en");
        return <li key={`${item.code}:${index}`}><div><strong>{detail.title}{detail.count > 0 ? ` (${detail.count})` : ""}</strong>
          <span>{[detail.groupName, detail.caseName, NORMALIZATION_FIELDS[detail.field] ? w(...NORMALIZATION_FIELDS[detail.field]) : null].filter(Boolean).join(" / ") || w("전체 검증 범위", "Full validation scope")}</span></div>
          <button type="button" className="secondary" disabled={busy} onClick={() => runTask(detail.action)}>{detail.actionLabel}</button></li>;
      })}</ol>
      {workflow.blockers_truncated && <p className="pw-inline-note">{w("일부 항목만 표시했습니다. 작업 기록에서 전체 검사 결과를 확인하세요.", "Only some items are shown. Inspect the job record for full checks.")}</p>}
      {!(workflow.blockers || []).length && <p>{w("현재 기록에 미해결 항목이 없습니다. 최신 상태는 상단 작업 안내를 기준으로 확인하세요.", "No blockers are recorded here. Use the current task summary for the latest state.")}</p>}
    </Dialog>
    <Dialog open={Boolean(generationGroup)} title={w("파서 생성 실패 원인", "Parser generation failure")} onClose={() => setGenerationGroup(null)} className="parser-dialog">
      {generationIssue && <div className="pw-task-generation-detail"><h3>{failedGroup?.name || w("선택한 그룹", "Selected group")}</h3><p>{generationIssue.reason}</p><p>{generationIssue.next}</p>
        {generationIssue.failedCaseIds.length > 0 && <p>{w(`기록된 실패 표본 ${generationIssue.failedCaseIds.length}개 / 그룹 로그 ${generationIssue.sampleCount}개. 실패 표본 목록은 일부만 기록될 수 있습니다.`, `${generationIssue.failedCaseIds.length} recorded failed samples / ${generationIssue.sampleCount} group logs. The recorded failure sample list may be incomplete.`)}</p>}
        {generationIssue.failedCaseIds.length > 0 && <button type="button" className="secondary" disabled={busy} onClick={() => { setGenerationGroup(null); focusTask({ group_id: generationGroup, case_id: generationIssue.failedCaseIds[0] }); }}>{w("실패한 로그 보기", "View a failed log")}</button>}
        <div className="parser-actions"><button type="button" className="secondary" disabled={busy} onClick={() => { setGenerationGroup(null); pickGroup(generationGroup); setSubset("all"); }}>{w("이 그룹의 로그 보기", "View this group's logs")}</button>
          {!locked && <button type="button" className="secondary" disabled={busy} onClick={() => { setGenerationGroup(null); onManageGroups?.(); }}>{w("로그 그룹 수정", "Edit log groups")}</button>}
          {!locked && failedGroup?.rule && <button type="button" className="secondary" disabled={busy} onClick={() => { setGenerationGroup(null); onManageFormats?.(generationGroup); }}>{w("적용 조건 수정", "Edit matching conditions")}</button>}
        </div><div className="parser-actions">{!locked && onModel && <button type="button" className="primary" disabled={busy} onClick={() => { const id = generationGroup; setGenerationGroup(null); onModel("generate", [id]); }}>{w("이 그룹만 다시 생성", "Regenerate this group")}</button>}
          {!locked && canLock && chosen.length < groups.length && <button type="button" className="secondary" disabled={busy} onClick={() => { setGenerationGroup(null); setLockOpen(true); }}>{w(`선택한 ${chosen.length}개 그룹으로 검증`, `Validate ${chosen.length} selected groups`)}</button>}
          <button type="button" className="text-button" onClick={() => { setGenerationGroup(null); onJobs?.(); }}>{w("기술 기록", "Technical record")}</button></div>
      </div>}
    </Dialog>
    <Dialog open={technical} title={w("기술 기록", "Technical record")} onClose={() => setTechnical(false)} className="parser-dialog pw-paged-dialog">
      {!rawHidden && <><div className="pw-simple-advanced-tools">
        <label>{w("비교할 결과", "Result to review")}<select value={showingProposal ? "proposed" : "actual"} onChange={event => { setDisplayMode(event.target.value); setTechnical(false); }}>
          <option value="proposed" disabled={!proposedDiagnostic?.parsed || proposedDiagnostic.source?.valid !== true}>{w("생성한 파서 결과", "Generated parser output")}</option>
          <option value="actual">{w("자동 선택 결과", "Automatic selection")}</option></select></label>
        <label className="pw-split-control"><span>{w("원문 너비", "Source width")}</span><input type="range" min={35} max={65} step={1} value={split}
          aria-label={w("원문 패널 너비", "Source pane width")} onChange={event => setSplit(Number(event.target.value))} /></label>
        {onJobs && <button type="button" className="secondary" onClick={() => { setTechnical(false); onJobs(); }}>{w("작업 이력", "Job history")}</button>}
        {!locked && onPreview && <button type="button" className="secondary" disabled={busy} onClick={onPreview}>{w("추출 결과 갱신", "Refresh extraction")}</button>}
        {locked && onImprove && <button type="button" className="secondary" onClick={onImprove}>{w("새 로그로 파서 개선", "Improve with fresh logs")}</button>}
      </div><div className="pw-rule-detail-facts"><strong>{proposal?.name || group?.name || w("제안 없음", "No proposal")}</strong>
        <span>{w("수집 범위", "Collection scope")}: {SCOPE_WORDS[proposal?.content_scope] ? w(...SCOPE_WORDS[proposal.content_scope]) : w("확인 전", "Not confirmed")}</span>
        <span>{w("선택된 파서", "Selected parser")}: {ruleName(session, selectedRuleId) || w("선택 없음", "None")}</span>
      </div><RuleStageChecks diagnostic={diagnostic} />
        <ParserSourcePager value={JSON.stringify({ proposed_rule: proposal, selected_rule_id: selectedRuleId || null, selection, diagnostics,
          failed_proposals: session.group_attempts?.filter(row => row.group_id === group?.group_id), validation_summary: summary }, null, 2)}
          label={w("규칙 기술 기록", "Rule technical record")} searchable />
      </>}
    </Dialog>
    <Dialog open={expanded} title={w("원문과 추출값 확대", "Expanded source and extraction")} onClose={() => setExpanded(false)} className="parser-dialog pw-expanded-dialog">
      {!rawHidden && <div className="pw-focus-compare"><section className="pw-compare-pane"><h3>{w("payload 원문", "Raw payload")}</h3>
        <ParserFramingSummary framing={displayedFraming} confirmed={framingConfirmed} />
        <ParserSourceViewer value={current?.raw_payload} label={w("확대한 payload 원문", "Expanded raw payload")} highlighted={spans}
          excluded={exclusions} jumpKey={jumpKey} resetKey={current?.case_id} searchable /></section>
        <section className="pw-compare-pane"><h3>{w(...NORMALIZATION_FIELDS[field])}</h3>
          <ParserSourceViewer value={valueText} emptyLabel={emptyBodyLabel} resetKey={`${current?.case_id}:${field}:${showingProposal}`}
            label={w("확대한 추출값", "Expanded extracted value")} /></section></div>}
    </Dialog>
    <Dialog open={editField} title={`${w(...NORMALIZATION_FIELDS[field])} ${w("올바른 추출값 지정", "set correct extraction value")}`} onClose={() => { if (!busy) setEditField(false); }} className="parser-dialog pw-value-edit-dialog">
      {!rawHidden && current && <div className="pw-value-edit-layout">
        <section className="pw-value-edit-source"><h3>{w("payload 원문", "Raw payload")}</h3><ParserSourceViewer value={current.raw_payload}
          label={w("값 수정용 payload 원문", "Source for value correction")} highlighted={spans} excluded={exclusions} resetKey={current.case_id} searchable /></section>
        <section className="pw-value-edit-form"><h3>{w("원문에서 확인한 값", "Value verified in the source")}</h3>
          <FieldExpectation key={`${current.case_id}:${field}`} item={current} field={field} group={group} expectation={expectation}
            value={fieldValue} busy={busy} open onClose={() => setEditField(false)} onSave={onSaveExpectation || (() => false)} />
        </section>
      </div>}
    </Dialog>
  </div>;
}
