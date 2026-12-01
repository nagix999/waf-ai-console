import { useEffect, useMemo, useRef, useState } from "react";
import { useConsolePreferences } from "./consolePreferences.jsx";
import Dialog from "./Dialog.jsx";
import ParserSourceViewer from "./ParserSourceViewer.jsx";
import ParserJsonInspector from "./ParserJsonInspector.jsx";
import ParserGenerationRecords from "./ParserGenerationRecords.jsx";
import { ParserFramingSummary } from "./ParserRuleEditor.jsx";
import { WORKBENCH_FIELDS, parserFieldValue, parserValueText } from "./parserWorkbench.js";
import {
  NORMALIZATION_FIELDS, FIELD_STATE_WORDS, SCOPE_WORDS, workbenchV2Cases,
  groupForCase, ruleName, caseSelection, normalizationState, proposedFieldSpans,
  actualFieldSpans, confirmedExcludedSpans, latestGroupProposal,
} from "./parserWorkbenchV2.js";
import { preparedReviewSelection, reviewableExpectationFields, parserAutomaticCaseResult, parserCaseMatchesResult,
  parserGroupAfterRegroup } from "./ParserReadReviewState.js";
import ParserTaskSummary from "./ParserTaskSummary.jsx";
import ParserAuthoringProgress from "./ParserAuthoringProgress.jsx";
import { currentParserAuthoringProgress, parserAuthoringCaseReasons } from "./parserAuthoringProgress.js";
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
  inlineSetup, quickEditPanel, onEditingChange, selectionStore,
}) {
  const { locale } = useConsolePreferences(), w = (ko, en) => locale === "en" ? en : ko;
  const locked = session.rules_locked === true, groups = session.groups || [];
  const progress = currentParserAuthoringProgress(session);
  const prepared = groups.filter(group => group.rule && group.generation_status !== "failed");
  const selectionKey = JSON.stringify([session.id, session.selected_group_ids,
    groups.map(group => [group.group_id, Boolean(group.rule), group.generation_status]), locked]);
  const [selectedIds, setSelectedIds] = useState(() => preparedReviewSelection(session).ids);
  const [selected, setSelected] = useState(() => selectionStore?.get(session.id) || ""), [field, setField] = useState("body");
  const [groupFilter, setGroupFilter] = useState(""), [subset, setSubset] = useState(locked ? "holdout" : "all");
  const [resultFilter, setResultFilter] = useState("all");
  const [displayMode, setDisplayMode] = useState(locked ? "actual" : "proposed");
  const [technical, setTechnical] = useState(false), [expanded, setExpanded] = useState(false);
  const [lockOpen, setLockOpen] = useState(false), [saveOpen, setSaveOpen] = useState(false);
  const [candidateName, setCandidateName] = useState(""), [split, setSplit] = useState(50);
  const [editField, setEditField] = useState(false), [sourceJump, setSourceJump] = useState(0);
  const [fieldDetailOpen, setFieldDetailOpen] = useState(false);
  const [confirmationNotice, setConfirmationNotice] = useState("");
  const [issuesOpen, setIssuesOpen] = useState(false), [generationGroup, setGenerationGroup] = useState(null);
  const [contextPanel, setContextPanel] = useState(null);
  const editingContext = editField || Boolean(quickEditPanel);
  useEffect(() => { onEditingChange?.(editingContext); return () => onEditingChange?.(false); }, [editingContext, onEditingChange]);
  const selectionOpen = contextPanel === "selection", menuOpen = contextPanel === "tools";
  const setSelectionOpen = value => setContextPanel(previous => value ? "selection" : previous === "selection" ? null : previous);
  const setMenuOpen = value => setContextPanel(previous => value ? "tools" : previous === "tools" ? null : previous);
  const reviewTarget = useRef(""), mounted = useRef(true), selectedMembership = useRef(null);
  const fieldTable = useRef(null), fieldTitle = useRef(null), resultPaneElement = useRef(null), previousDetail = useRef(false), previousEditing = useRef(false);
  useEffect(() => {
    if (fieldDetailOpen) fieldTitle.current?.focus({ preventScroll: true });
    else if (previousDetail.current) fieldTable.current?.querySelector(`[data-field="${field}"] button`)?.focus({ preventScroll: true });
    if (fieldDetailOpen || previousDetail.current) resultPaneElement.current?.scrollTo({ top: 0 });
    previousDetail.current = fieldDetailOpen;
  }, [fieldDetailOpen, field]);
  useEffect(() => {
    if (previousEditing.current && !editingContext) {
      const target = fieldDetailOpen ? fieldTitle.current : resultPaneElement.current?.querySelector(".pw-pane-heading h3");
      target?.focus({ preventScroll: true });
    }
    previousEditing.current = editingContext;
  }, [editingContext, fieldDetailOpen]);
  const effectiveGroupFilter = parserGroupAfterRegroup(groups, selected, groupFilter, selectedMembership.current);
  useEffect(() => { mounted.current = true; return () => { mounted.current = false; }; }, []);
  useEffect(() => { setSelectedIds(preparedReviewSelection(session).ids); }, [selectionKey]);
  useEffect(() => {
    setSubset(locked ? "holdout" : "all"); setDisplayMode(locked ? "actual" : "proposed");
    setSelected(locked ? "" : selectionStore?.get(session.id) || ""); setGroupFilter(""); setResultFilter("all"); setGenerationGroup(null);
  }, [session.id, locked]);
  useEffect(() => {
    // A completed automatic split may replace the filtered parent group.
    // Preserve the selected source case whenever it still exists.
    if (effectiveGroupFilter !== groupFilter) setGroupFilter(effectiveGroupFilter);
    if (selected && !(session.cases || []).some(item => item.case_id === selected)) setSelected("");
    selectedMembership.current = { caseId: selected, groupId: groups.find(item => item.case_ids?.includes(selected))?.group_id };
  }, [session.groups, session.cases, groupFilter, effectiveGroupFilter, selected]);
  const sourceCases = useMemo(() => workbenchV2Cases(session, locked).filter(item => {
    const group = groupForCase(session, item);
    return (!effectiveGroupFilter || group?.group_id === effectiveGroupFilter) && (subset === "all" || item.role === subset);
  }), [session, locked, effectiveGroupFilter, subset]);
  const filteredCases = sourceCases.filter(item => parserCaseMatchesResult(progress, item.case_id, resultFilter));
  const pinned = sourceCases.find(item => item.case_id === selected && !filteredCases.some(row => row.case_id === selected));
  const cases = pinned ? [pinned, ...filteredCases] : filteredCases;
  const current = cases.find(item => item.case_id === selected) || cases[0];
  useEffect(() => { if (current?.role === "authoring") selectionStore?.set(session.id, current.case_id); }, [session.id, current?.case_id, selectionStore]);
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
  const automaticResult = parserAutomaticCaseResult(progress, current?.case_id);
  const failedGroup = groups.find(row => row.group_id === generationGroup && row.generation_status === "failed") || (group?.generation_status === "failed" ? group : null);
  const generationIssue = failedGroup ? parserGenerationFailure(session, failedGroup.group_id, locale === "en") : null;
  // New preview spans update highlights without moving a log being read.
  // Only explicit case/field/view navigation requests a source jump.
  const jumpKey = `${current?.case_id}:${field}:${displayMode}:${sourceJump}`;
  useEffect(() => { setEditField(false); setConfirmationNotice(""); }, [current?.case_id, displayMode]);

  function pickGroup(id) {
    if (editingContext) return;
    const first = workbenchV2Cases(session, locked).find(item => (!id || groupForCase(session, item)?.group_id === id)
      && (subset === "all" || item.role === subset) && parserCaseMatchesResult(progress, item.case_id, resultFilter));
    setGenerationGroup(null); setGroupFilter(id); setSelected(first?.case_id || "");
  }
  function pickField(key) {
    if (editingContext) return;
    setField(key); setFieldDetailOpen(true); setEditField(false); setSourceJump(value => value + 1);
  }
  function openTool(event, callback) {
    event.currentTarget.closest("details")?.querySelector("summary")?.focus({ preventScroll: true });
    setMenuOpen(false); callback?.();
  }
  function navigateLog(direction) {
    if (editingContext) return;
    const index = currentIndex + direction;
    if (index >= 0 && index < cases.length) { setGenerationGroup(null); setSelected(cases[index].case_id); }
  }
  function focusTask(action) {
    setResultFilter("all");
    const targetGroup = groups.find(item => item.group_id === action?.group_id);
    const targetCase = session.cases?.find(item => item.case_id === action?.case_id && item.heldout_hidden !== true && (item.role !== "holdout" || locked));
    if (targetCase) { setGroupFilter(""); setSubset(targetCase.role === "holdout" ? "holdout" : "all"); setSelected(targetCase.case_id); }
    else if (targetGroup) { setGroupFilter(targetGroup.group_id); setSubset("all"); setSelected(targetGroup.case_ids?.[0] || ""); }
    if (WORKBENCH_FIELDS.includes(action?.field)) setField(action.field);
    setSourceJump(value => value + 1);
  }
  function runTask(action) {
    if (!action || busy || editingContext) return;
    focusTask(action); setIssuesOpen(false);
    switch (action.kind) {
      case "confirm_groups": return onManageGroups?.();
      case "group_logs": return onModel?.("discover");
      case "generate_rules": return onModel?.("generate", action.group_id ? [action.group_id] : undefined);
      case "review_generation": {
        const target = groups.find(item => item.group_id === action.group_id)
          || groups.find(item => item.generation_status === "failed") || groups[0];
        setGenerationGroup(target?.group_id || null);
        const rows = progress?.global_progress?.cases || [];
        const failed = rows.find(row => row.status === "failed" && target?.case_ids?.includes(row.case_id));
        const unchecked = rows.find(row => ["pending", "checking"].includes(row.status) && target?.case_ids?.includes(row.case_id));
        if (failed || unchecked) { setSelected((failed || unchecked).case_id); setResultFilter(failed ? "failed" : "unchecked"); }
        return;
      }
      case "confirm_scope": case "confirm_framing": {
        const target = targetGroupForAction(action);
        if (target) { pickGroup(target.group_id); setContextPanel(null); }
        return;
      }
      case "start_validation": if (canLock && !locked) { setSelectionOpen(false); setLockOpen(true); } return;
      case "review_expected": {
        if (WORKBENCH_FIELDS.includes(action.field)) setFieldDetailOpen(true);
        setConfirmationNotice(w("선택한 추출값을 원문과 대조해 확인하거나 올바른 값을 지정하세요. 파서 자체를 수정하는 작업은 아닙니다.", "Confirm the selected value against the source or set its correct value. This does not edit the parser itself."));
        return;
      }
      case "review_mismatch": setDisplayMode("actual"); return;
      case "review_rule": return setTechnical(true);
      case "create_improvement": return onImprove?.();
      case "refresh_validation": return locked ? onValidate?.() : onPreview?.();
      case "save_candidate": if (workflow.can_save && summary?.ready) { setSaveOpen(true); setContextPanel(null); } return;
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
        : <button type="button" className="secondary" disabled={busy || editingContext || locked || !onConfirmGroup} onClick={() => confirmDeclaration("scope")}>{w("본문 수집 확인", "Confirm body scope")}</button>}
      {!locked && onManageFormats && <button type="button" className="text-button" disabled={busy || editingContext} onClick={() => onManageFormats(group.group_id, "scope")}>{w("수정", "Edit")}</button>}
    </div>}
    {group.rule.framing?.kind && group.rule.framing.kind !== "none" && <div className="pw-simple-check" role="group" aria-label={w("장비가 붙인 표시 확인", "Confirm device-added notation")} data-confirmed={group.format_confirmation?.framing === true}>
      <div><span>{w("아래 표기는 요청 내용이 아니라 장비가 붙인 표시입니다.", "The following notation was added by the device, not sent in the request.")}</span>
        <ParserFramingSummary framing={group.rule.framing} confirmed={group.format_confirmation?.framing === true} /></div>
      {group.format_confirmation?.framing === true ? <strong>{w("확인됨", "Confirmed")}</strong>
        : <button type="button" className="secondary" disabled={busy || editingContext || locked || !onConfirmGroup} onClick={() => confirmDeclaration("framing")}>{w("장비 표시 확인", "Confirm device notation")}</button>}
      {!locked && onManageFormats && <button type="button" className="text-button" disabled={busy || editingContext} onClick={() => onManageFormats(group.group_id, "framing")}>{w("수정", "Edit")}</button>}
    </div>}
  </div>;

  const issuesPanel = issuesOpen && <section className="pw-inline-issues" aria-label={w("남은 작업과 발견된 문제", "Remaining work and detected issues")}>
      <p className="pw-inline-note">{w("확인이 필요한 값과 실제 추출 오류는 다릅니다. 항목을 선택하면 해당 로그와 필드로 이동합니다.", "Unreviewed values and actual extraction errors are different. Select an item to open its log and field.")}</p>
      <ol className="pw-task-issues pw-task-all-issues">{(workflow.blockers || []).map((item, index) => {
        const detail = parserWorkflowBlocker(item, session, locale === "en");
        return <li key={`${item.code}:${index}`}><div><strong>{detail.title}{detail.count > 0 ? ` (${detail.count})` : ""}</strong>
          <span>{[detail.groupName, detail.caseName, NORMALIZATION_FIELDS[detail.field] ? w(...NORMALIZATION_FIELDS[detail.field]) : null].filter(Boolean).join(" / ") || w("전체 검증 범위", "Full validation scope")}</span></div>
          <button type="button" className="secondary" disabled={busy} onClick={() => runTask(detail.action)}>{detail.actionLabel}</button></li>;
      })}</ol>
      {workflow.blockers_truncated && <p className="pw-inline-note">{w("일부 항목만 표시했습니다. 작업 기록에서 전체 검사 결과를 확인하세요.", "Only some items are shown. Inspect the job record for full checks.")}</p>}
      {!(workflow.blockers || []).length && <p>{w("현재 기록에 미해결 항목이 없습니다. 최신 상태는 상단 작업 안내를 기준으로 확인하세요.", "No blockers are recorded here. Use the current task summary for the latest state.")}</p>}
    </section>;

  const rawPane = <section className="pw-compare-pane pw-v2-raw">
    <div className="pw-pane-heading"><h3>{w("payload 원문", "Raw payload")}</h3><span>{current?.role === "holdout" ? w("검증용 / 생성에 사용하지 않은 로그", "Validation / not used for authoring") : w("생성용 샘플", "Authoring sample")}</span></div>
    <ParserSourceViewer value={current?.raw_payload} label={w("선택한 payload 원문", "Selected raw payload")}
      highlighted={spans} excluded={exclusions} jumpKey={jumpKey} resetKey={current?.case_id} searchable onExpand={() => setExpanded(true)} />
    <div className="pw-source-status"><span className="pw-source-key" aria-hidden="true" />{spans.length
      ? w("서버에서 확인한 원문 위치", "Server-verified source position") : w("이 값의 원문 위치를 확인하지 못했습니다.", "No verified source position for this value.")}</div>
  </section>;
  const resultPane = <section ref={resultPaneElement} className="pw-compare-pane pw-v2-fields">
    <div className="pw-pane-heading"><h3 tabIndex={-1}>{w("추출된 필드", "Extracted fields")}</h3><span>{showingProposal
      ? w("생성한 파서 결과", "Generated parser output") : w("선택된 파서 결과", "Selected parser output")}</span></div>
    {automaticResult && <div className="pw-log-automatic-result" data-result={automaticResult.status}>
      <strong>{automaticResult.status === "passed" ? w("자동 검사 통과", "Automatic check passed")
        : automaticResult.status === "failed" ? w("확인 필요", "Needs attention") : automaticResult.code === "parser_group_not_qualified"
          ? w("그룹 검사 완료 전", "Group checks not complete") : w("아직 자동 검사를 마치지 않았습니다.", "Automatic checks are not complete.")}</strong>
      {automaticResult.status === "failed" && !generationIssue && <span>{parserAuthoringCaseReasons(automaticResult, locale === "en").join(" ")}</span>}
    </div>}
    {quickEditPanel || confirmationChecks}
    {issuesPanel}
    {generationIssue && !inlineSetup && <section className="pw-task-generation-detail" aria-label={w("파서 생성 실패 원인", "Parser generation failure")}>
      <strong title={failedGroup.name}>{failedGroup.name}</strong><p title={generationIssue.reason}>{automaticResult?.status === "failed"
        ? parserAuthoringCaseReasons(automaticResult, locale === "en").join(" ") : generationIssue.reason}</p><small>{generationIssue.next}</small>
      {!locked && onModel && <button type="button" className="secondary" disabled={busy || editingContext} onClick={() => onModel("generate", [failedGroup.group_id])}>{w("이 그룹만 다시 생성", "Regenerate this group")}</button>}
    </section>}
    <table ref={fieldTable} hidden={fieldDetailOpen || editingContext} className="pw-normalized-fields pw-field-summary"><thead><tr>
      <th scope="col">{w("항목", "Field")}</th><th scope="col">{w("추출값", "Extracted value")}</th><th scope="col">{w("상태", "State")}</th>
    </tr></thead><tbody>{WORKBENCH_FIELDS.map(key => {
      const actual = value(key), fieldStatus = state(key);
      const bodyOnlyField = key !== "body" && displayedRule?.content_scope === "body_only";
      const stateTitle = bodyOnlyField ? group?.format_confirmation?.scope === true
        ? w("수집 대상 아님 확인", "Confirmed outside collection scope") : w("수집 범위 확인 전", "Collection scope not confirmed") : undefined;
      const stateText = bodyOnlyField ? group?.format_confirmation?.scope === true
        ? w("미수집", "Uncollected") : w("범위 확인 전", "Scope pending")
        : FIELD_STATE_WORDS[fieldStatus] ? w(...FIELD_STATE_WORDS[fieldStatus]) : w("확인 필요", "Needs review");
      const text = key === "body" && fieldStatus === "absent" && (actual == null || actual === "")
        ? w("수집된 본문 내용 없음", "No body content in this capture") : actual == null ? "—" : parserValueText(actual, key);
      return <tr key={key} data-field={key} className={field === key ? "pw-field-selected" : ""}>
        <th scope="row"><button type="button" className="text-button" disabled={editingContext} title={`${w(...NORMALIZATION_FIELDS[key])}: ${stateText}`} aria-pressed={field === key} onClick={() => pickField(key)}>{w(...NORMALIZATION_FIELDS[key])}</button></th>
        <td title={text.length > 70 ? text : undefined}><span className="pw-field-value-preview">{text}</span></td>
        <td title={stateTitle}>{stateText}</td>
      </tr>;
    })}</tbody></table>
    <div hidden={!fieldDetailOpen && !editingContext} className="pw-selected-field">
      <button type="button" className="text-button pw-all-fields" disabled={editingContext} onClick={() => setFieldDetailOpen(false)}>← {w("전체 필드", "All fields")}</button>
      <div className="pw-selected-field-heading"><h4 ref={fieldTitle} tabIndex={-1}>{w(...NORMALIZATION_FIELDS[field])}</h4>
        <div className="pw-simple-field-actions"><span>{editField ? w("편집 중", "Editing") : confirmedFields[field]?.state && confirmedFields[field].state !== "unknown"
          ? w("확인한 값 있음", "Reviewed value saved") : w("확인 전", "Not reviewed")}</span>
          {!editField && <button type="button" className="text-button" disabled={busy} onClick={() => setEditField(true)}>{w("올바른 추출값 지정", "Set correct extraction value")}</button>}</div>
      </div>
      {editField && current && !rawHidden ? <FieldExpectation key={`${current.case_id}:${field}`} item={current} field={field} group={group} expectation={expectation}
        value={fieldValue} busy={busy} open onClose={() => setEditField(false)} onSave={onSaveExpectation || (() => false)} />
        : fieldValue !== null && typeof fieldValue === "object" ? <ParserJsonInspector value={fieldValue} label={`${w(...NORMALIZATION_FIELDS[field])} ${w("추출값", "extracted value")}`} />
          : <ParserSourceViewer value={valueText} emptyLabel={emptyBodyLabel} resetKey={`${current?.case_id}:${field}:${showingProposal}`}
            label={`${w(...NORMALIZATION_FIELDS[field])} ${w("추출값", "extracted value")}`} />}
      {confirmedFields[field]?.state === "present" && <p className="pw-field-expected-preview" title={parserValueText(confirmedFields[field].value, field)}>
        {w("확인한 값", "Reviewed value")}: {parserValueText(confirmedFields[field].value, field)}</p>}
    </div>
    {saveOpen && <form className="parser-form pw-save-parser-form" aria-label={w("파서 저장", "Save parser")} onSubmit={async event => { event.preventDefault(); if (await onSaveCandidate?.({ name: candidateName.trim() })) setSaveOpen(false); }}>
      <label>{w("파서 이름", "Parser name")}<input required autoComplete="off" maxLength={120} value={candidateName} onChange={event => setCandidateName(event.target.value)} placeholder={w("어떤 로그를 읽는 파서인지 입력", "Describe the logs this parser reads")} /></label>
      <p>{w("테스트용으로 저장합니다. 운영 적용에는 공식 테스트와 운영 반영 검토가 필요합니다.", "Save for testing. Production use still requires an Official Test and Production Review.")}</p>
      <div className="parser-actions"><button type="button" className="text-button" disabled={busy} onClick={() => setSaveOpen(false)}>{w("취소", "Cancel")}</button><button type="submit" className="primary" disabled={busy || !candidateName.trim() || !workflow.can_save || summary?.ready !== true}>{w("파서 저장", "Save parser")}</button></div>
    </form>}
    <div className="pw-simple-log-confirm">
      <span role={confirmationNotice ? "status" : undefined}>{progress?.running
        ? w("검사가 끝나면 추출값을 확인할 수 있습니다.", "Extracted values will be available after inspection.") : confirmationNotice || (reviewable.accepted.length
        ? w(`원문 위치가 확인된 ${reviewable.accepted.length}개 값`, `${reviewable.accepted.length} source-linked values`)
        : hasReviewedValues ? w("확인한 값이 저장되어 있습니다.", "Reviewed values are saved.")
          : w("수정 버튼으로 원문에서 확인한 값을 입력하세요.", "Use Edit to record the correct source values."))}</span>
      {reviewable.accepted.length > 0 && <button type="button" className="secondary" disabled={busy || rawHidden}
        title={w("표시된 값만 확인합니다. 찾지 못한 값이나 기존에 수정한 값은 바꾸지 않습니다.", "Review only displayed source-linked values. Missing or previously corrected values are unchanged.")}
        onClick={confirmLog}>{w("추출값이 맞음", "Extracted values are correct")}</button>}
    </div>
  </section>;

  return <div className="pw-focus-review pw-v2-review pw-simple-review" style={{ "--pw-source-ratio": `${split}%` }}>
    {inlineSetup || !progress?.running && !editingContext && <ParserTaskSummary session={session} compact busy={busy} hideAction={saveOpen}
      nextAction={!locked && workflow.version === "parser-workflow-v1" && workflow.state === "generation_partial" && canLock
        ? { kind: "start_validation", label: w("준비된 그룹으로 별도 검증", "Validate the prepared groups") } : undefined}
      onAction={runTask} onViewIssues={() => { setIssuesOpen(value => !value); setContextPanel(null); onProgressDialogOpenChange?.(false); }} />}
    <ParserAuthoringProgress session={session} hidden={Boolean(inlineSetup)} open={progressDialogOpen} onOpenChange={value => { if (value) { setContextPanel(null); setIssuesOpen(false); } onProgressDialogOpenChange?.(value); }} onSelectCase={editingContext ? undefined : caseId => {
      if (!editingContext && (session.cases || []).some(item => item.case_id === caseId && item.role === "authoring")) {
        setGenerationGroup(null); setGroupFilter(""); setSubset("authoring"); setSelected(caseId); setSourceJump(value => value + 1);
      }
    }} />
    <div className="pw-workspace-tools pw-simple-log-tools"><div className="pw-workspace-selectors">
      <label>{w("로그 그룹", "Log group")}<select value={effectiveGroupFilter} disabled={editingContext} onChange={event => pickGroup(event.target.value)}>
        <option value="">{w("모든 그룹", "All groups")}</option>{groups.map(item => <option key={item.group_id} value={item.group_id}>{item.name}</option>)}</select></label>
      {!locked && (progress?.global_progress?.cases || resultFilter !== "all") && <label>{w("자동 검사", "Automatic checks")}<select value={resultFilter} disabled={editingContext} onChange={event => { setGenerationGroup(null); setResultFilter(event.target.value); setSelected(sourceCases.find(item => parserCaseMatchesResult(progress, item.case_id, event.target.value))?.case_id || ""); }}>
        <option value="all">{w("전체", "All")}</option><option value="failed">{w("확인 필요", "Needs attention")}</option>
        <option value="passed">{w("통과", "Passed")}</option><option value="unchecked">{w("검사 미완료", "Checks incomplete")}</option>
      </select></label>}
      <label className="pw-log-select-label">{w("로그", "Log")}<select aria-label={w("로그 목록 페이지", "Log list pages")} value={current?.case_id || ""} disabled={editingContext}
        onChange={event => { setGenerationGroup(null); setSelected(event.target.value); }}>{!cases.length && <option value="">{w("표시할 로그 없음", "No logs to show")}</option>}
        {cases.map((item, index) => <option key={item.case_id} value={item.case_id}>{index + 1}. {item.case_name || w("이름 없는 로그", "Unnamed log")}{pinned?.case_id === item.case_id ? w(" (선택 유지)", " (selection retained)") : ""}</option>)}</select></label>
      <div className="pw-log-navigation" role="group" aria-label={w("선택한 로그 이동", "Selected log navigation")}>
        <button type="button" className="secondary" disabled={editingContext || currentIndex <= 0} onClick={() => navigateLog(-1)} aria-label={w("이전 로그", "Previous log")}>←</button>
        <span>{currentIndex < 0 ? 0 : currentIndex + 1} / {cases.length}</span>
        <button type="button" className="secondary" disabled={editingContext || currentIndex < 0 || currentIndex >= cases.length - 1} onClick={() => navigateLog(1)} aria-label={w("다음 로그", "Next log")}>→</button>
      </div>
      {locked && <label>{w("로그 구분", "Log subset")}<select value={subset} disabled={editingContext} onChange={event => { setSubset(event.target.value); setSelected(""); }}>
        <option value="holdout">{w("검증용 로그", "Validation logs")}</option><option value="authoring">{w("생성용 로그", "Authoring logs")}</option><option value="all">{w("전체", "All")}</option>
      </select></label>}
    </div><details hidden={editingContext || progress?.running} className="pw-inline-details pw-selection-details" open={selectionOpen} onToggle={event => { if (event.currentTarget.open !== selectionOpen) { setSelectionOpen(event.currentTarget.open); if (event.currentTarget.open) { setIssuesOpen(false); onProgressDialogOpenChange?.(false); } } }}>
      <summary>{w(`검증 대상 ${chosen.length}개 그룹`, `${chosen.length} validation groups`)}</summary>
      <section className="pw-simple-groups" aria-label={w("검증 대상 그룹", "Validation groups")}>
        <div className="pw-simple-group-list">{groups.map(item => {
          const ready = item.rule && item.generation_status !== "failed";
          const failed = item.generation_status === "failed" || !item.rule && session.group_attempts?.find(attempt => attempt.group_id === item.group_id)?.status === "failed";
          return <label className="pw-simple-group" key={item.group_id} data-selected={selectedIds.includes(item.group_id)}>
            <input type="checkbox" checked={selectedIds.includes(item.group_id)} disabled={busy || editingContext || locked || !ready && !selectedIds.includes(item.group_id)}
              onChange={event => setSelectedIds(ids => event.target.checked ? [...ids, item.group_id] : ids.filter(id => id !== item.group_id))} />
            <span>{item.name}</span><small>{!ready ? failed ? w("생성 실패", "Failed") : w("생성 전", "Not created")
              : needsScope(item) || needsFraming(item) ? w("수집 확인 필요", "Collection review needed") : w("생성됨", "Generated")}</small>
          </label>;
        })}</div>
      </section>
      <p className="pw-inline-note">{locked ? w("검증을 시작한 그룹 선택은 고정됩니다.", "Group selection is locked after validation starts.") : w("선택한 그룹만 검증합니다. 미포함 그룹과 실패 기록은 보존합니다.", "Only selected groups will be validated. Excluded groups and failure history are preserved.")}</p>
    </details>{editingContext && <small className="pw-editing-context-note" role="status">{w("저장하거나 취소하면 다른 로그로 이동할 수 있습니다.", "Save or cancel before changing logs.")}</small>}<details hidden={editingContext} className="pw-inline-tools pw-work-menu" open={menuOpen} onToggle={event => { if (event.currentTarget.open !== menuOpen) setMenuOpen(event.currentTarget.open); }}
      onKeyDown={event => { if (event.key === "Escape") { event.preventDefault(); event.currentTarget.querySelector("summary")?.focus(); setMenuOpen(false); } }}><summary>{w("도구", "Tools")}</summary>
      <div className="pw-inline-tool-list">{!locked && onManageGroups && <button type="button" disabled={busy} onClick={event => openTool(event, onManageGroups)}>{w("로그 그룹 수정", "Edit log groups")}</button>}
        {onManageFormats && <button type="button" disabled={busy} onClick={event => openTool(event, () => onManageFormats(group?.group_id))}>{w("파서 고급 편집", "Advanced parser editor")}</button>}
        <button type="button" disabled={!current || rawHidden} onClick={event => openTool(event, () => setTechnical(true))}>{w("현재 로그 기술 기록", "Technical record for this log")}</button>
        {onJobs && <button type="button" onClick={event => openTool(event, onJobs)}>{w("작업 이력", "Job history")}</button>}
        {onSources && <button type="button" onClick={event => openTool(event, onSources)}>{w("선택한 로그 정보", "Selected log information")}</button>}
        {locked && onImprove && <button type="button" onClick={event => openTool(event, onImprove)}>{w("새 초안으로 개선", "Improve in a new draft")}</button>}
        {!locked && onPreview && <button type="button" disabled={busy} onClick={event => openTool(event, onPreview)}>{w("추출 결과 갱신", "Refresh extraction")}</button>}
      </div></details></div>
    {!rawHidden ? <div className="pw-focus-compare pw-v2-compare">{rawPane}{resultPane}</div>
      : <section className="pw-workspace-empty"><h3>{locked ? w("이 그룹에는 검증용 로그가 없습니다.", "This group has no validation logs.")
        : w("아직 추출 결과가 없습니다.", "No extracted fields yet.")}</h3>
        <p>{locked ? w("다른 그룹을 선택하거나 로그 구분을 전체로 바꾸세요.", "Select another group or show all logs.")
          : w("파서가 생성된 그룹을 선택해 추출 결과를 확인하세요.", "Select a generated group to inspect its extraction.")}</p></section>}
    <footer hidden={editingContext} className="pw-workspace-footer">
      <div className="pw-footer-guidance">{locked && summary ? <>
        <span>{Number.isSafeInteger(summary.selected_holdout?.field_matches) && Number.isSafeInteger(summary.selected_holdout?.field_total) ? w(`별도 검증: ${summary.selected_holdout.field_matches}/${summary.selected_holdout.field_total}개 값 일치`, `Held-out validation: ${summary.selected_holdout.field_matches}/${summary.selected_holdout.field_total} values match`)
          : `${w("사람이 확인한 값 기준", "Human-reviewed values only")}: ${w("일치", "Matching")} ${summary.selected_field_matches ?? summary.field_matches ?? 0}/${summary.selected_field_total ?? summary.field_total ?? 0}`}
          {Number.isSafeInteger(summary.selected_authoring?.field_matches) && Number.isSafeInteger(summary.selected_authoring?.field_total) && ` / ${w("생성용", "Authoring")} ${summary.selected_authoring.field_matches}/${summary.selected_authoring.field_total}`}
          {` / ${w("불일치", "Mismatches")} ${summary.selected_field_mismatches ?? summary.field_mismatches ?? 0}`}
          {` / ${w("기존 처리 오류", "Regressions")} ${summary.regression_count ?? 0}`}
          {` / ${w("원문 위치 오류", "Source errors")} ${summary.source_error_count ?? 0}`}</span>
      </> : <span>{progress?.running ? w("파서 생성과 자동 검사를 진행하고 있습니다. 원문은 계속 확인할 수 있습니다.", "Generation and automatic checks are running. You can keep reading the source.")
        : !chosen.length ? w("저장할 그룹을 하나 이상 선택하세요.", "Select at least one group to save.")
        : unresolved ? w(`${unresolved.name}: ${needsScope(unresolved) ? "본문만 수집했는지" : "장비가 붙인 표시인지"} 확인하세요.`,
          `${unresolved.name}: confirm ${needsScope(unresolved) ? "the body-only collection scope" : "device-added notation"}.`)
          : w(`선택한 ${chosen.length}개 그룹을 검증합니다. 나머지 그룹과 이전 기록은 보존합니다.`,
            `Validate ${chosen.length} selected groups. Other groups and previous records are preserved.`)}</span>}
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
    <Dialog open={technical} title={w("기술 기록", "Technical record")} onClose={() => setTechnical(false)} className="parser-dialog pw-paged-dialog">
      {!rawHidden && <><div className="pw-simple-advanced-tools">
        <label>{w("비교할 결과", "Result to review")}<select value={showingProposal ? "proposed" : "actual"} onChange={event => { setDisplayMode(event.target.value); setTechnical(false); }}>
          <option value="proposed" disabled={!proposedDiagnostic?.parsed || proposedDiagnostic.source?.valid !== true}>{w("생성한 파서 결과", "Generated parser output")}</option>
          <option value="actual">{w("자동 선택 결과", "Automatic selection")}</option></select></label>
        <label className="pw-split-control"><span>{w("원문 너비", "Source width")}</span><input type="range" min={35} max={65} step={1} value={split}
          aria-label={w("원문 패널 너비", "Source pane width")} onChange={event => setSplit(Number(event.target.value))} /></label>
      </div><div className="pw-rule-detail-facts"><strong>{proposal?.name || group?.name || w("제안 없음", "No proposal")}</strong>
        <span>{w("수집 범위", "Collection scope")}: {SCOPE_WORDS[proposal?.content_scope] ? w(...SCOPE_WORDS[proposal.content_scope]) : w("확인 전", "Not confirmed")}</span>
        <span>{w("선택된 파서", "Selected parser")}: {ruleName(session, selectedRuleId) || w("선택 없음", "None")}</span>
      </div><RuleStageChecks diagnostic={diagnostic} />
        <ParserGenerationRecords session={session} groupId={group?.group_id} proposal={proposal}
          details={{ selected_rule_id: selectedRuleId || null, selection, diagnostics, validation_summary: summary }}
          label={w("규칙 기술 기록", "Rule technical record")} />
      </>}
    </Dialog>
    <Dialog open={expanded} title={w("원문과 추출값 확대", "Expanded source and extraction")} onClose={() => setExpanded(false)} className="parser-dialog pw-expanded-dialog">
      {!rawHidden && <div className="pw-focus-compare"><section className="pw-compare-pane"><h3>{w("payload 원문", "Raw payload")}</h3>
        <ParserFramingSummary framing={displayedFraming} confirmed={framingConfirmed} />
        <ParserSourceViewer value={current?.raw_payload} label={w("확대한 payload 원문", "Expanded raw payload")} highlighted={spans}
          excluded={exclusions} jumpKey={jumpKey} resetKey={current?.case_id} searchable /></section>
        <section className="pw-compare-pane"><h3>{w(...NORMALIZATION_FIELDS[field])}</h3>
          {fieldValue !== null && typeof fieldValue === "object" ? <ParserJsonInspector value={fieldValue} label={w("확대한 추출값", "Expanded extracted value")} />
            : <ParserSourceViewer value={valueText} emptyLabel={emptyBodyLabel} resetKey={`${current?.case_id}:${field}:${showingProposal}`}
              label={w("확대한 추출값", "Expanded extracted value")} />}</section></div>}
    </Dialog>

  </div>;
}
