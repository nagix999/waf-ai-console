import { useEffect, useMemo, useRef, useState } from "react";
import { useConsolePreferences } from "./consolePreferences.jsx";
import ParserSourceViewer from "./ParserSourceViewer.jsx";
import ParserGenerationRecords from "./ParserGenerationRecords.jsx";
import ParserAuthoringProgress from "./ParserAuthoringProgress.jsx";
import NavigationAction from "./NavigationAction.jsx";
import { useParserCase } from "./useParserCase.js";
import { ParserFramingSummary } from "./ParserRuleEditor.jsx";
import { WORKBENCH_FIELDS, parserFieldValue, parserValueText } from "./parserWorkbench.js";
import {
  NORMALIZATION_FIELDS, FIELD_STATE_WORDS, workbenchV2Cases, groupForCase,
  ruleName, caseSelection, normalizationState, proposedFieldSpans, actualFieldSpans,
  confirmedExcludedSpans, latestGroupProposal,
} from "./parserWorkbenchV2.js";
import {
  preparedReviewSelection, reviewableExpectationFields, parserAutomaticCaseResult,
  parserCaseMatchesResult, parserCaseMatchesValidation, parserReviewIssues, parserGroupAfterRegroup,
} from "./ParserReadReviewState.js";
import {
  currentParserAuthoringProgress, parserAuthoringCaseReasons, parserAutomaticStopLabel,
} from "./parserAuthoringProgress.js";
import { parserWorkflowSummary, parserWorkflowText, parserWorkflowBlocker, parserGenerationFailure } from "./parserWorkflow.js";
import "./parserReviewWorkspace.css";

const orderedFields = ["method", "uri", "query", "protocol", "headers", "body"];
const prepared = group => Boolean(group?.rule && group.generation_status !== "failed");
const needsScope = group => group?.rule?.content_scope === "body_only" && group.format_confirmation?.scope !== true;
const needsFraming = group => Boolean(group?.rule?.framing?.kind && group.rule.framing.kind !== "none"
  && group.format_confirmation?.framing !== true);
const hasValue = value => value != null && value !== "" && (!Array.isArray(value) || value.length > 0);

function fieldStatus(state, comparison, confirmed, independent, validation, passed, w) {
  if (comparison?.status === "mismatch") return { label: w("불일치", "Mismatch"), tone: "bad" };
  if (comparison?.status === "match") return {
    label: confirmed?.state === "absent" ? w("없음 확인", "Confirmed absent")
      : confirmed?.state === "uncollected" ? w("수집 대상 아님", "Outside collection scope") : w("일치", "Match"), tone: "good",
  };
  if (independent?.status === "mismatch" && independent.reviewed === false) {
    return { label: w("자동 비교 불일치", "Automatic check differs"), tone: "review" };
  }
  if (independent?.status === "match") return { label: w("자동 비교 일치", "Automatic check agrees"), tone: "info" };
  if (passed && ["extracted", "unknown"].includes(state)) return { label: w("비교 기록 없음", "No comparison recorded"), tone: "neutral" };
  if (validation && state === "extracted") return { label: w("아직 비교 안 함", "Not yet compared"), tone: "review" };
  if (state === "scope_pending") return { label: w("수집 범위 미확인", "Confirm collection scope"), tone: "review" };
  return { label: w(...(FIELD_STATE_WORDS[state] || FIELD_STATE_WORDS.unknown)),
    tone: state === "failed" ? "bad" : state === "unknown" ? "review" : state === "extracted" ? "info" : "neutral" };
}

function CollectionReview({ group, busy, onConfirm, onEdit, w }) {
  if (!needsScope(group) && !needsFraming(group)) return null;
  return <div className="pws-review-collection">
    {needsScope(group) && <div data-review="scope">
      <p>{w("이 그룹의 로그에 HTTP 본문만 수집됐는지 확인하세요.", "Check whether this group captures HTTP bodies only.")}</p>
      <button type="button" className="secondary" disabled={busy || !onConfirm} onClick={() => onConfirm("scope")}>{w("본문만 수집됨 확인", "Confirm body-only capture")}</button>
      {onEdit && <button type="button" className="text-button" disabled={busy} onClick={() => onEdit(group.group_id, "scope")}>{w("수집 범위 수정", "Edit collection scope")}</button>}
    </div>}
    {needsFraming(group) && <div data-review="framing">
      <p>{w("아래 표기를 장비가 붙였는지 원문과 대조하세요.", "Check whether the device added this notation.")}</p>
      <ParserFramingSummary framing={group.rule.framing} confirmed={false} />
      <button type="button" className="secondary" disabled={busy || !onConfirm} onClick={() => onConfirm("framing")}>{w("장비 표시 확인", "Confirm device notation")}</button>
      {onEdit && <button type="button" className="text-button" disabled={busy} onClick={() => onEdit(group.group_id, "framing")}>{w("장비 표시 수정", "Edit device notation")}</button>}
    </div>}
  </div>;
}

function FieldTable({ field, onSelect, values, states, comparisons, confirmed, independent, editing, editor, validation, passed, w }) {
  return <>
    <table className="pws-review-field-table">
      <thead><tr><th scope="col">{w("항목", "Field")}</th><th scope="col">{w("추출값", "Extracted value")}</th><th scope="col">{w("상태", "Status")}</th></tr></thead>
      <tbody>{orderedFields.map(key => {
        const value = values[key], comparison = comparisons.find(row => row.field === key);
        const present = hasValue(value);
        const state = states[key] === "extracted" && !present ? "unknown" : states[key];
        const fieldText = present ? parserValueText(value, key) : "—";
        const text = fieldText.length > 240 ? fieldText.slice(0, 240) + "…" : fieldText;
        const status = fieldStatus(state, comparison, confirmed[key], independent.get(key), validation, passed, w);
        return <tr key={key} data-active={field === key} data-field={key}>
          <th scope="row"><button type="button" className="text-button" aria-pressed={field === key} disabled={editing} onClick={() => onSelect(key)}>{w(...NORMALIZATION_FIELDS[key])}</button></th>
          <td><span className="pws-review-value">{text}</span></td>
          <td><span className="pws-review-field-state" data-tone={status.tone}>{status.label}</span></td>
        </tr>;
      })}</tbody>
    </table>
    {field && <section className="pws-review-field-detail" aria-label={w(...NORMALIZATION_FIELDS[field])}>
      <h4>{w(...NORMALIZATION_FIELDS[field])}</h4>
      {editor || <>
        {independent.get(field)?.status === "mismatch" && independent.get(field)?.reviewed === false && <p className="pws-review-field-note">
          {w("자동 비교에서 값이 달랐습니다. 원문에서 확인한 값을 기준값으로 저장하세요.", "The automatic comparison found a difference. Record the value you verify in the source.")}
        </p>}
        {Array.isArray(values[field]) && values[field].length
          ? <dl className="pws-review-pairs">{values[field].map((pair, index) => <div key={index}><dt>{pair.name}</dt><dd>{pair.value}</dd></div>)}</dl>
          : <pre className="pws-review-field-full" tabIndex={0}>{hasValue(values[field]) ? parserValueText(values[field], field) : w("표시할 추출값 없음", "No extracted value")}</pre>}
        {confirmed[field]?.state && confirmed[field].state !== "unknown" && <div className="pws-review-expected">
          <strong>{w("확인한 기준값", "Reviewed source value")}</strong>
          <pre className="pws-review-field-full" tabIndex={0}>{confirmed[field].state === "present" ? parserValueText(confirmed[field].value, field)
            : confirmed[field].state === "absent" ? w("없음 확인", "Confirmed absent") : w("수집 대상 아님", "Outside collection scope")}</pre>
        </div>}
      </>}
    </section>}
  </>;
}

export default function ParserReadReview({
  session, busy, validation = false, onPreview, onSaveExpectation, onValidate, onSaveCandidate, onSelectGroups,
  onConfirmGroup, onModel, onImprove, onManageFormats, onManageGroups, onJobs,
  FieldExpectation, RuleStageChecks, onRefresh, onSources, inlineSetup, quickEditPanel,
  onEditingChange, selectionStore, onCaseRead, officialTestHref,
}) {
  const { locale } = useConsolePreferences(), english = locale === "en", w = (ko, en) => english ? en : ko;
  const locked = session.rules_locked === true;
  const groups = session.groups || [], summary = session.validation_summary;
  const workflow = parserWorkflowSummary(session), status = parserWorkflowText(workflow, english);
  const authoringSaved = workflow.saved_authoring === true && Boolean(officialTestHref);
  const issues = parserReviewIssues(workflow, groups, session.cases);
  const progress = currentParserAuthoringProgress(session), automatic = progress?.global_progress;
  const selectionStoreKey = locked ? session.id + ":holdout" : session.id;
  const [selected, setSelected] = useState(() => selectionStore?.get(selectionStoreKey) || "");
  const [subset, setSubset] = useState(locked ? "holdout" : "authoring");
  const [groupFilter, setGroupFilter] = useState(""), [resultFilter, setResultFilter] = useState("all");
  const [requestedView, setRequestedView] = useState(null), [field, setField] = useState("");
  const [editField, setEditField] = useState(false), [sourceJump, setSourceJump] = useState(0);
  const [detailMode, setDetailMode] = useState(null), [actionMode, setActionMode] = useState(null);
  const [candidateName, setCandidateName] = useState(""), [notice, setNotice] = useState("");
  const [collectionFocus, setCollectionFocus] = useState(null);
  const [selectedIds, setSelectedIds] = useState(() => preparedReviewSelection(session).ids);
  const editing = editField || Boolean(quickEditPanel);
  const selectionKey = JSON.stringify([session.id, session.selected_group_ids, locked, groups.map(group => [group.group_id, prepared(group)])]);
  const membership = useRef(null), tools = useRef(null), actionPanel = useRef(null), viewPanel = useRef(null);
  const reviewTarget = useRef(null), fieldFocus = useRef(null);
  const scopeFilter = parserGroupAfterRegroup(groups, selected, groupFilter, membership.current);
  const eligible = useMemo(() => workbenchV2Cases(session, locked)
    .filter(item => item.heldout_hidden !== true && (locked || item.role !== "holdout")), [session, locked]);
  const visible = eligible.filter(item => (subset === "all" || item.role === subset)
    && (!scopeFilter || groupForCase(session, item)?.group_id === scopeFilter));
  const cases = visible.filter(item => locked ? parserCaseMatchesValidation(item, resultFilter, issues.blockedCases)
    : parserCaseMatchesResult(progress, item.case_id, resultFilter));
  const firstValidationLog = locked && subset === "holdout" ? cases.find(item => item.validation_scope === "selected") : null;
  const currentCase = cases.find(item => item.case_id === selected) || firstValidationLog || cases[0];
  const { item: current, expectation, loading: caseLoading, error: caseError, retry: retryCase } = useParserCase(session, currentCase, onCaseRead);
  const caseId = currentCase?.case_id;
  const currentIndex = cases.findIndex(item => item.case_id === caseId);
  const previousLog = currentIndex > 0 ? cases[currentIndex - 1] : null;
  const nextLog = currentIndex >= 0 ? cases[currentIndex + 1] : null;
  const group = groupForCase(session, currentCase), raw = typeof current?.raw_payload === "string" ? current.raw_payload : null;
  const view = requestedView || (locked || authoringSaved ? "actual" : "proposed");
  const currentTarget = [session.id, caseId, view].join(":");
  reviewTarget.current = currentTarget;
  const selection = caseSelection(current), selectedRuleId = current?.selected_rule_id || selection.selected_rule_id || selection.rule_id;
  const diagnostics = current?.rule_diagnostics || [];
  const proposed = group && (diagnostics.find(row => current?.proposed_rule_ids?.includes(row.rule_id))
    || diagnostics.find(row => row.rule_id === group.rule_id));
  const actual = diagnostics.find(row => row.rule_id === selectedRuleId);
  const hasProposal = Boolean(proposed?.parsed && proposed.source?.valid === true);
  const showingProposal = !locked && view === "proposed" && hasProposal;
  const parsed = showingProposal ? proposed.parsed : current?.candidate?.parsed_request || current?.candidate;
  const comparisons = showingProposal || workflow.state === "validation_stale" ? [] : current?.comparisons || [];
  const recordedChecks = locked ? current?.independent_checks || [] : [];
  const independent = new Map(workflow.state === "validation_stale" ? [] : recordedChecks.map(check => [check.field, check]));
  const confirmed = (expectation || session.expectations?.find(item => item.case_id === caseId))?.fields || {};
  const values = {}, states = {}, spansByField = {};
  for (const key of WORKBENCH_FIELDS) {
    const compared = comparisons.find(row => row.field === key);
    values[key] = compared ? compared.actual : parserFieldValue(parsed, key);
    states[key] = (showingProposal ? null : current?.field_states?.[key]) || normalizationState(parsed, key);
    spansByField[key] = raw === null ? [] : showingProposal ? proposedFieldSpans(proposed, key) : actualFieldSpans(current, key);
  }
  const isBodyOnly = showingProposal && group?.rule?.content_scope === "body_only";
  if (isBodyOnly && needsScope(group)) {
    for (const key of WORKBENCH_FIELDS) {
      if (key !== "body") states[key] = "scope_pending";
    }
  }
  const spans = spansByField[field] || [];
  const exclusions = showingProposal ? proposed.runtime_eligible === true
    ? (proposed.extraction?.excluded_spans || []).map(([start, end]) => ({ start, end })) : [] : confirmedExcludedSpans(current);
  const confirmableSpans = { ...spansByField };
  for (const check of recordedChecks) {
    if (check.status === "mismatch" && check.reviewed === false) delete confirmableSpans[check.field];
  }
  const review = reviewableExpectationFields({ values, states, spans: confirmableSpans, existing: confirmed,
    rawLength: raw === null ? 0 : Array.from(raw).length });
  const caseResult = parserAutomaticCaseResult(progress, caseId);
  const generationIssue = group?.generation_status === "failed" ? parserGenerationFailure(session, group.group_id, english) : null;
  const chosen = groups.filter(item => selectedIds.includes(item.group_id));
  const unresolved = chosen.find(item => needsScope(item) || needsFraming(item));
  const canValidate = chosen.length > 0 && chosen.every(prepared) && !unresolved;
  const canSave = locked && workflow.can_save && summary?.ready === true;
  const canSaveAuthoring = workflow.can_save_authoring === true && !canSave && !authoringSaved;
  const authoringBlocker = (workflow.authoring_blockers || []).find(item => item.code === "authoring_fields_unconfirmed");

  useEffect(() => { onEditingChange?.(editing); return () => onEditingChange?.(false); }, [editing, onEditingChange]);
  useEffect(() => () => { reviewTarget.current = null; }, []);
  useEffect(() => { setSelectedIds(preparedReviewSelection(session).ids); }, [selectionKey]);
  useEffect(() => {
    setSubset(locked ? "holdout" : "authoring"); setSelected(selectionStore?.get(selectionStoreKey) || "");
    setGroupFilter(""); setResultFilter("all"); setRequestedView(null); setField(""); setEditField(false);
    setActionMode(null); setDetailMode(null); setCandidateName(""); setCollectionFocus(null);
  }, [selectionStoreKey, locked, selectionStore]);
  useEffect(() => {
    if (scopeFilter !== groupFilter) setGroupFilter(scopeFilter);
    if (selected && !eligible.some(item => item.case_id === selected)) setSelected("");
    if (caseId && selected !== caseId) setSelected(caseId);
    membership.current = { caseId: selected, groupId: group?.group_id };
    if (caseId && (locked ? currentCase?.role === "holdout" : currentCase?.role === "authoring")) selectionStore?.set(selectionStoreKey, caseId);
  }, [scopeFilter, groupFilter, selected, group?.group_id, eligible, caseId, currentCase?.role, locked, selectionStoreKey, selectionStore]);
  useEffect(() => { setNotice(""); }, [caseId, view]);
  useEffect(() => { if (actionMode) actionPanel.current?.focus({ preventScroll: true }); }, [actionMode]);
  useEffect(() => {
    viewPanel.current?.scrollTo({ top: 0 });
    if (detailMode) viewPanel.current?.focus({ preventScroll: true });
  }, [caseId, detailMode]);
  useEffect(() => {
    if (collectionFocus) viewPanel.current?.querySelector('[data-review="' + collectionFocus.kind + '"] button')?.focus();
  }, [caseLoading, collectionFocus]);
  useEffect(() => {
    if (!caseLoading && raw !== null && fieldFocus.current?.caseId === caseId && fieldFocus.current.key === field) {
      viewPanel.current?.querySelector('[data-field="' + field + '"] button')?.focus();
      fieldFocus.current = null;
    }
  }, [caseId, caseLoading, field, raw, sourceJump]);

  function chooseLog(id) { setSelected(id); setField(""); setDetailMode(null); }
  function selectField(key) { setField(key); setSourceJump(value => value + 1); }
  function focusAction(action) {
    const target = eligible.find(item => item.case_id === action.case_id);
    let targetGroup = groups.find(item => item.group_id === action.group_id);
    if (!targetGroup && action.kind === "confirm_scope") targetGroup = chosen.find(needsScope);
    if (!targetGroup && action.kind === "confirm_framing") targetGroup = chosen.find(needsFraming);
    setDetailMode(null); setResultFilter("all");
    if (target) { setGroupFilter(""); setSubset(target.role); chooseLog(target.case_id); }
    else if (targetGroup) { setGroupFilter(targetGroup.group_id); setSubset(locked ? "holdout" : "authoring"); chooseLog(""); }
    if (WORKBENCH_FIELDS.includes(action.field)) {
      fieldFocus.current = { caseId: target?.case_id || caseId, key: action.field };
      selectField(action.field);
    }
  }
  function runAction(action) {
    if (busy || editing || !action) return;
    focusAction(action);
    switch (action.kind) {
      case "confirm_groups": return onManageGroups?.();
      case "group_logs": return onModel?.("discover");
      case "generate_rules": return onModel?.("generate", action.group_id ? [action.group_id] : undefined);
      case "confirm_scope": return setCollectionFocus({ kind: "scope" });
      case "confirm_framing": return setCollectionFocus({ kind: "framing" });
      case "review_generation": {
        const failure = automatic?.cases?.find(item => item.status === "failed"
          && (!action.group_id || groups.find(row => row.group_id === action.group_id)?.case_ids?.includes(item.case_id)));
        if (!failure) return setDetailMode("technical");
        setGroupFilter(""); setSelected(failure.case_id); setResultFilter("failed");
        return undefined;
      }
      case "review_expected": return setRequestedView("actual");
      case "review_mismatch": return setRequestedView("actual");
      case "review_rule":
        if (!action.case_id && workflow.state === "holdout_match_missing" && onImprove) return onImprove();
        return setDetailMode(action.case_id ? "technical" : "issues");
      case "refresh_validation": return locked ? onValidate?.() : onPreview?.();
      case "save_authoring_candidate": return canSaveAuthoring ? setActionMode("save_authoring") : undefined;
      case "save_candidate":
        if (canSave) {
          setCandidateName(session.candidate_name || "");
          setActionMode("save");
        }
        return undefined;
      case "create_improvement": return onImprove?.();
      case "refresh": return onRefresh?.();
      default: return undefined;
    }
  }
  async function confirmLog() {
    if (raw === null || busy || !review.accepted.length) return;
    if (await onSaveExpectation?.([{ case_id: caseId, fields: review.fields }]) && reviewTarget.current === currentTarget) {
      setNotice(w("기준값 " + review.accepted.length + "개를 저장했습니다.", "Saved " + review.accepted.length + " source values."));
    }
  }
  function confirmDeclaration(kind) {
    return onConfirmGroup?.(group.group_id, {
      scope: kind === "scope" || group.format_confirmation?.scope === true,
      framing: kind === "framing" || group.format_confirmation?.framing === true,
    });
  }
  function openTool(callback) {
    tools.current.open = false;
    tools.current.querySelector("summary")?.focus({ preventScroll: true });
    callback?.();
  }

  const checking = progress?.running || workflow.state === "generation_running";
  const issueText = caseResult?.status === "failed" ? parserAuthoringCaseReasons(caseResult, english).join(" ") : "";
  const canChooseGroups = !locked && groups.some(prepared) && !checking && workflow.version === "parser-workflow-v1";
  const hasSeparateLogs = session.split_summary?.holdout_count !== 0;
  const promptAuthoringReview = !authoringSaved && !canSaveAuthoring && authoringBlocker && ["generation_partial", "validation_not_started", "holdout_match_missing"].includes(workflow.state);
  const useValidationAction = hasSeparateLogs && canChooseGroups && !canSaveAuthoring && !promptAuthoringReview && ["generation_partial", "validation_not_started"].includes(workflow.state);
  const nextAction = promptAuthoringReview ? authoringBlocker.action : status.action;
  const needsBetterCoverage = workflow.state === "holdout_match_missing" && onImprove;
  const actionLabel = needsBetterCoverage ? w("새 초안에서 적용 조건 검토", "Review matching in a new draft") :
    useValidationAction ? canValidate ? w("별도 로그로 검증", "Validate on separate logs")
    : w("검증할 그룹 선택", "Choose groups to validate") : status.actionLabel;
  const saveFromAuthoring = actionMode === "save_authoring";
  const chooseSaveGroups = actionMode === "select_authoring";
  const actionable = !checking && !actionMode && (useValidationAction || !["wait", "start_validation"].includes(nextAction.kind))
    && (onModel || !["generate_rules", "group_logs"].includes(nextAction.kind))
    && (nextAction.kind !== "save_candidate" || canSave)
    && (nextAction.kind !== "create_official_test" || Boolean(officialTestHref));
  const visibleBlockers = workflow.blockers;
  const heldOut = eligible.filter(item => item.role === "holdout");
  const compared = workflow.state !== "validation_stale" ? summary?.selected_holdout : null;
  const blockedMetrics = [
    { count: issues.blockedGroups.size, label: w("영향받은 그룹", "Affected groups"), partial: issues.isPartial },
    { count: issues.blockedCases.size, label: w("확인할 로그", "Logs to review"), partial: issues.isPartial },
    { count: issues.unconfirmedFields, label: w("미확인 값", "Unconfirmed values") },
    { count: issues.mismatchedFields, label: w("불일치 값", "Mismatched values") },
    { count: issues.automaticDifferences, label: w("자동 비교 불일치", "Automatic differences to review") },
  ].filter(metric => metric.count > 0);
  const primaryIssue = promptAuthoringReview ? authoringBlocker : visibleBlockers.find(item => item.action?.kind === nextAction.kind
    && item.case_id === nextAction.case_id && item.group_id === nextAction.group_id && item.field === nextAction.field);
  const issueTarget = item => {
    const blocker = parserWorkflowBlocker(item, session, english);
    return [blocker.groupName || groupForCase(session, eligible.find(row => row.case_id === item.case_id))?.name,
      blocker.caseName, NORMALIZATION_FIELDS[blocker.field] && w(...NORMALIZATION_FIELDS[blocker.field])].filter(Boolean).join(" / ");
  };
  const primaryTarget = primaryIssue ? issueTarget(primaryIssue) : "";
  const caseLoadMessage = caseLoading ? w("선택한 로그를 불러오고 있습니다.", "Loading the selected log.")
    : caseError ? w("선택한 로그를 불러오지 못했습니다.", "Could not load the selected log.") : null;
  return <div className="pws-review" data-stage={locked || validation ? "validation" : "result"}>
    {inlineSetup || <section className="pws-review-next" data-tone={workflow.state === "holdout_match_missing" && (canSaveAuthoring || authoringSaved) ? "review" : status.tone} aria-label={w("현재 상태와 다음 작업", "Current status and next action")}>
      <div aria-live="polite" aria-atomic="true">
        <span className="pws-review-stage-label">{locked ? w("별도 로그 검증", "Validation on separate logs") : authoringSaved ? w("저장 결과", "Save result") : w("생성용 로그 확인", "Review authoring logs")}</span>
        <strong>{status.title}</strong>
        <span>{status.reason}</span>
        {canSaveAuthoring && <span>{w("확인한 로그를 바탕으로 테스트용 파서를 저장할 수 있습니다.", "Save the parser for testing using the logs you reviewed.")}</span>}
        {automatic && !locked && <span>{w("통과 " + automatic.passed + " / 확인 필요 " + automatic.failed + " / 미완료 " + automatic.unchecked,
          automatic.passed + " passed / " + automatic.failed + " need attention / " + automatic.unchecked + " incomplete")}
          {automatic.remaining > 0 && automatic.stop_reason && automatic.stop_reason !== "completed" && " / " + parserAutomaticStopLabel(automatic.stop_reason, english)}</span>}
        {(locked || blockedMetrics.length > 0) && <div className="pws-review-counts">
          {locked && workflow.selection?.selected_count > 0 && <span>{w("선택 그룹", "Selected groups")} <b>{workflow.selection.selected_count}</b></span>}
          {locked && heldOut.length > 0 && <span>{w("별도 로그", "Held-out logs")} <b>{heldOut.length}</b></span>}
          {compared && summary?.independent_checked_count > 0 && <span>{w("자동 비교", "Automatically compared fields")} <b>{summary.independent_checked_count}</b></span>}
          {compared?.field_total > 0 && <span>{w("검증값 일치", "Matched validation values")} <b>{compared.field_matches}/{compared.field_total}</b></span>}
          {blockedMetrics.map(({ count, label, partial }) => <span key={label}>{label} <b>{partial ? w(count + " 이상", count + "+") : count}</b></span>)}
        </div>}
        {primaryTarget && <span className="pws-review-issue-target">{w("먼저 확인할 항목", "First item to review")} <b>{primaryTarget}</b></span>}
      </div>
      {!actionMode && !checking && <div className="pws-review-next-actions">
        {canSaveAuthoring ? <button type="button" className="primary" disabled={busy || editing} onClick={() => setActionMode("save_authoring")}>
          {w("테스트용 파서 저장", "Save test parser")}</button>
          : promptAuthoringReview ? <button type="button" className="primary" disabled={busy || editing} onClick={() => runAction(nextAction)}>
            {w("추출값 확인", "Review extracted values")}</button>
            : actionable && (nextAction.kind === "create_official_test"
              ? !editing && !busy && <NavigationAction href={officialTestHref}>{authoringSaved ? w("테스트 만들기", "Create Test") : w("공식 테스트 만들기", "Create Official Test")}</NavigationAction>
              : <button type="button" className="primary" disabled={busy || editing}
                onClick={() => useValidationAction ? setActionMode("validate") : runAction(nextAction)}>{actionLabel}</button>)}
        {authoringSaved && nextAction.kind !== "create_official_test" && !editing && !busy && <NavigationAction href={officialTestHref}>{w("테스트 만들기", "Create Test")}</NavigationAction>}
        {hasSeparateLogs && workflow.independent_validation_available && canChooseGroups && !useValidationAction && <button type="button" className="secondary"
          disabled={busy || editing} onClick={() => setActionMode("validate")}>{w("별도 로그 검증", "Validate on separate logs")}</button>}
      </div>}
    </section>}
    {(actionMode === "validate" || chooseSaveGroups) && !locked && <section ref={actionPanel} tabIndex={-1} className="pws-review-action"
      aria-label={chooseSaveGroups ? w("저장할 그룹 선택", "Choose groups to save") : w("검증 대상 선택", "Select groups to validate")}>
      <div className="pws-review-action-head">
        <div>{chooseSaveGroups ? <><h3>{w("저장할 그룹", "Groups to save")}</h3><p>{w("테스트에서 사용할 그룹을 선택하세요.", "Choose the groups to use in testing.")}</p></>
          : <><h3>{w("검증할 그룹", "Groups to validate")}</h3><p>{w("검증을 시작하면 생성에 쓰지 않은 로그가 열리고, 파서와 선택한 그룹이 고정됩니다.", "Starting validation reveals unused logs and locks the parsers and group selection.")}</p></>}</div>
        <div className="pws-review-controls"><button type="button" className="secondary" disabled={busy} onClick={() => setActionMode(null)}>{w("취소", "Cancel")}</button>
          <button type="button" className="primary" disabled={busy || editing || !canValidate} onClick={async () => {
            const apply = chooseSaveGroups ? onSelectGroups : onValidate;
            if (await apply?.(selectedIds)) setActionMode(null);
          }}>{chooseSaveGroups ? w("선택한 그룹 사용", "Use chosen groups") : w(chosen.length + "개 그룹 검증 시작", "Validate " + chosen.length + " groups")}</button></div>
      </div>
      <div className="pws-review-group-choices">{groups.map(item => <label key={item.group_id}>
        <input type="checkbox" checked={selectedIds.includes(item.group_id)} disabled={busy || editing || !prepared(item) && !selectedIds.includes(item.group_id)}
          onChange={event => setSelectedIds(ids => event.target.checked ? [...ids, item.group_id] : ids.filter(id => id !== item.group_id))} />
        <span><strong>{item.name}</strong><small>{!prepared(item) ? w("검증 대상 아님", "Unavailable") : needsScope(item) || needsFraming(item)
          ? w("수집 방식 확인 필요", "Collection review needed") : w("로그 " + (item.case_ids?.length ?? 0) + "건", (item.case_ids?.length ?? 0) + " logs")}</small></span>
      </label>)}</div>
      {unresolved && <div className="pws-review-action-head">
        <p>{w("선택한 그룹의 수집 방식을 확인하거나 검증 대상에서 제외하세요.", "Review the selected group’s collection format or leave that group out.")}</p>
        <button type="button" className="text-button" disabled={busy || editing} onClick={() => {
          setActionMode(null);
          runAction({ group_id: unresolved.group_id, kind: needsScope(unresolved) ? "confirm_scope" : "confirm_framing" });
        }}>{w("확인할 그룹 보기", "Review group")}</button>
      </div>}
    </section>}
    {(actionMode === "save" && canSave || saveFromAuthoring && canSaveAuthoring) && <form ref={actionPanel} tabIndex={-1} className="pws-review-action pws-review-save" onSubmit={async event => {
      event.preventDefault();
      const name = candidateName.trim();
      if (!busy && !editing && name) {
        await onSaveCandidate?.({ name, ...(saveFromAuthoring ? { review_scope: "authoring" } : {}) },
          saveFromAuthoring && workflow.authoring_selection_required ? selectedIds : undefined);
        setActionMode(null);
      }
    }}>
      <label>{w("테스트용 파서 이름", "Test parser name")}<input required maxLength={120} autoComplete="off" value={candidateName} onChange={event => setCandidateName(event.target.value)} /></label>
      <div className="pws-review-controls"><button type="button" className="secondary" disabled={busy} onClick={() => setActionMode(null)}>{w("취소", "Cancel")}</button>
        <button type="submit" className="primary" disabled={busy || editing || !candidateName.trim()}>{w("테스트용으로 저장", "Save for testing")}</button></div>
    </form>}
    <div className="pws-review-toolbar">
      {groups.length > 1 && <label>{w("그룹", "Group")}<select value={scopeFilter} disabled={editing} onChange={event => { setGroupFilter(event.target.value); chooseLog(""); }}>
        <option value="">{w("모든 그룹", "All groups")}</option>{groups.map(item => <option key={item.group_id} value={item.group_id}>{item.name}</option>)}
      </select></label>}
      {locked ? <label>{w("로그 용도", "Log set")}<select value={subset} disabled={editing} onChange={event => {
        setSubset(event.target.value); setResultFilter("all"); chooseLog("");
      }}>
        <option value="holdout">{w("검증용", "Validation")}</option><option value="authoring">{w("생성용", "Authoring")}</option><option value="all">{w("전체", "All")}</option></select></label>
        : automatic?.cases && <label>{w("자동 검사", "Automatic check")}<select value={resultFilter} disabled={editing} onChange={event => {
        setResultFilter(event.target.value); chooseLog("");
      }}><option value="all">{w("전체", "All")}</option><option value="failed">{w("확인 필요", "Needs attention")}</option><option value="passed">{w("통과", "Passed")}</option><option value="unchecked">{w("미완료", "Incomplete")}</option></select></label>}
      {locked && <label>{w("검증 범위", "Validation scope")}<select value={resultFilter} disabled={editing} onChange={event => {
        setResultFilter(event.target.value); chooseLog("");
      }}>
        <option value="all">{w("전체", "All")}</option>
        <option value="attention">{w("확인할 로그", "Logs to review")}</option>
        <option value="selected">{w("비교 결과에 포함", "Included in comparison")}</option>
        <option value="baseline">{w("기존 파서 유지", "Baseline parser retained")}</option>
      </select></label>}
      <label className="pws-review-log-select">{w("로그", "Log")}{currentIndex >= 0 && <small aria-hidden="true">{currentIndex + 1} / {cases.length}</small>}<select value={caseId || ""} disabled={editing} onChange={event => chooseLog(event.target.value)}>
        {!cases.length && <option value="">{w("표시할 로그 없음", "No matching logs")}</option>}
        {cases.map((item, index) => <option key={item.case_id} value={item.case_id}>{index + 1}. {item.case_name || w("이름 없는 로그", "Unnamed log")}{item.validation_scope === "baseline_preserved" ? w(" (기존 파서)", " (baseline parser)") : ""}</option>)}
      </select></label>
      <div className="pws-review-log-nav" role="group" aria-label={w("로그 이동", "Browse logs")}>
        <button type="button" className="secondary" disabled={editing || !previousLog} onClick={() => chooseLog(previousLog.case_id)}>
          <span aria-hidden="true">←</span> {w("이전 로그", "Previous log")}
        </button>
        <button type="button" className="secondary" disabled={editing || !nextLog} onClick={() => chooseLog(nextLog.case_id)}>
          {w("다음 로그", "Next log")} <span aria-hidden="true">→</span>
        </button>
      </div>
      {editing && <small className="pws-review-editing-note" role="status">{w("저장하거나 취소한 뒤 로그를 바꿀 수 있습니다.", "Save or cancel before changing logs.")}</small>}
      <details ref={tools} className="pws-review-tools" onBlur={event => {
        if (event.relatedTarget && !event.currentTarget.contains(event.relatedTarget)) event.currentTarget.open = false;
      }} onKeyDown={event => {
        if (event.key === "Escape" && tools.current.open) { event.stopPropagation(); openTool(); }
      }}>
        <summary>{w("작업 도구", "Work tools")}</summary>
        <div className="pws-review-tool-list">
          {!locked && onManageGroups && <button type="button" disabled={busy || editing} onClick={() => openTool(onManageGroups)}>{w("로그 그룹 수정", "Edit groups")}</button>}
          {onManageFormats && <button type="button" disabled={busy || editing} onClick={() => openTool(() => onManageFormats(group?.group_id))}>{locked ? w("저장 규칙 보기", "View saved rules") : w("파서 설정 편집", "Edit parser settings")}</button>}
          <button type="button" disabled={raw === null || editing} onClick={() => openTool(() => setDetailMode("technical"))}>{w("현재 로그 기술 기록", "Technical record for this log")}</button>
          {progress && <button type="button" disabled={editing} onClick={() => openTool(() => setDetailMode("progress"))}>{w("로그별 자동 검사", "Automatic checks by log")}</button>}
          {visibleBlockers.length > 0 && <button type="button" disabled={editing} onClick={() => openTool(() => setDetailMode("issues"))}>{w("확인할 항목", "Items to review")}</button>}
          {onJobs && <button type="button" disabled={editing} onClick={() => openTool(onJobs)}>{w("작업 이력", "Job history")}</button>}
          {onSources && <button type="button" disabled={editing} onClick={() => openTool(onSources)}>{w("선택한 로그 정보", "Input selection")}</button>}
          {!locked && onPreview && <button type="button" disabled={busy || editing} onClick={() => openTool(onPreview)}>{w("추출 결과 갱신", "Refresh extraction results")}</button>}
          {canChooseGroups && onSelectGroups && groups.length > 1 && <button type="button" disabled={busy || editing} onClick={() => openTool(() => setActionMode("select_authoring"))}>{w("저장할 그룹 선택", "Choose groups to save")}</button>}
          {hasSeparateLogs && canChooseGroups && !useValidationAction && !workflow.independent_validation_available && <button type="button" disabled={busy || editing} onClick={() => openTool(() => setActionMode("validate"))}>{w("검증할 그룹 선택", "Choose validation groups")}</button>}
          {locked && onValidate && workflow.state !== "saved" && <button type="button" disabled={busy || editing} onClick={() => openTool(() => onValidate())}>{w("파싱 검증 다시 실행", "Rerun parsing validation")}</button>}
          {locked && onImprove && <button type="button" disabled={busy || editing} onClick={() => openTool(onImprove)}>{w("새 작업에서 파서 개선", "Improve parser in new work")}</button>}
          {onRefresh && <button type="button" disabled={busy || editing} onClick={() => openTool(onRefresh)}>{w("최신 상태 조회", "Refresh work")}</button>}
        </div>
      </details>
    </div>
    <div className="pws-review-compare">
      <section className="pws-review-results">
        <div className="pws-review-pane-head">
          <h3>{detailMode === "technical" ? w("기술 기록", "Technical record") : detailMode === "issues" ? w("확인할 항목", "Items to review")
            : detailMode === "progress" ? w("자동 검사 내역", "Automatic inspection") : w("추출 결과", "Extracted fields")}</h3>
          {detailMode ? <button type="button" className="text-button" onClick={() => setDetailMode(null)}>{w("추출 결과 보기", "Back to extracted fields")}</button>
            : !locked && hasProposal && selectedRuleId !== proposed?.rule_id ? <select aria-label={w("비교할 파서", "Parser to compare")}
              value={showingProposal ? "proposed" : "actual"} disabled={editing} onChange={event => setRequestedView(event.target.value)}>
              <option value="proposed">{w("생성한 파서", "Generated parser")}</option><option value="actual">{w("실제 선택된 파서", "Selected parser")}</option>
            </select> : <span>{parsed ? showingProposal ? w("생성한 파서", "Generated parser") : currentCase?.validation_scope === "baseline_preserved"
              ? w("기존 파서", "Baseline parser") : ruleName(session, selectedRuleId) || w("실제 선택된 파서", "Selected parser") : ""}</span>}
          {!detailMode && field && raw !== null && onSaveExpectation && !editing && <button type="button" className="text-button"
            disabled={busy} onClick={() => setEditField(true)}>
            {confirmed[field]?.state && confirmed[field].state !== "unknown" ? w("기준값 수정", "Edit source value") : w("원문 기준값 입력", "Set source value")}
          </button>}
        </div>
        <div className="pws-review-result-scroll" ref={viewPanel} tabIndex={0} aria-label={w("추출 결과 및 기록", "Extraction results and records")}>
          {detailMode === "progress" ? <ParserAuthoringProgress session={session} onSelectCase={id => {
            setSubset("authoring"); setGroupFilter(""); setResultFilter("all"); chooseLog(id);
          }} /> : detailMode === "issues" ? <ul className="pws-review-issues">{visibleBlockers.map((item, index) => {
            const blocker = parserWorkflowBlocker(item, session, english);
            return <li key={index}><div><strong>{blocker.title}{blocker.count > 1 ? " (" + blocker.count + ")" : ""}</strong><span>{issueTarget(item)}</span></div>
              {blocker.action.kind !== "review_rule" || blocker.action.case_id || needsBetterCoverage
                ? <button type="button" className="text-button" disabled={busy || editing} onClick={() => runAction(blocker.action)}>
                  {blocker.action.kind === "review_rule" && !blocker.action.case_id ? actionLabel : blocker.actionLabel}
                </button> : null}</li>;
          })}{workflow.blockers_truncated && <li>{w("일부 항목을 표시했습니다. 전체 기록은 작업 이력에서 확인하세요.", "Some items are shown. See job history for the full record.")}</li>}</ul>
            : caseLoadMessage ? <div className="pws-review-empty" role={caseError ? "alert" : "status"}>
              {caseLoadMessage}{caseError && <button type="button" className="text-button" onClick={retryCase}>{w("다시 불러오기", "Try again")}</button>}
            </div> : detailMode === "technical" ? raw !== null && <div className="pws-review-tech-facts">
              {!locked && <label>{w("비교할 결과", "Result to compare")}<select value={showingProposal ? "proposed" : "actual"} onChange={event => setRequestedView(event.target.value)}>
                <option value="proposed" disabled={!hasProposal}>{w("생성한 파서", "Generated parser")}</option><option value="actual">{w("실제 선택된 파서", "Selected parser")}</option>
              </select></label>}
              <p>{w("선택된 파서", "Selected parser")} {ruleName(session, selectedRuleId) || w("기록 없음", "Not recorded")}</p>
              <RuleStageChecks diagnostic={showingProposal ? proposed : actual || proposed} />
              <ParserGenerationRecords session={session} groupId={group?.group_id} proposal={group?.rule || latestGroupProposal(session, group?.group_id)}
                details={{ selected_rule_id: selectedRuleId || null, selection, diagnostics, validation_summary: summary }}
                label={w("규칙 기술 기록", "Rule technical record")} />
            </div> : raw === null ? <p className="pws-review-empty">{w("비교할 로그를 선택하세요.", "Choose a log to compare.")}</p> : <>
              {generationIssue && <aside className="pws-review-log-alert"><strong>{w("이 그룹의 파서 생성 실패", "Parser generation failed for this group")}</strong>
                <p>{issueText || generationIssue.reason}</p><p>{generationIssue.next}</p>
                {!locked && onModel && <button type="button" className="secondary" disabled={busy || editing} onClick={() => onModel("generate", [group.group_id])}>{w("이 그룹만 다시 생성", "Regenerate this group")}</button>}</aside>}
              {!generationIssue && issueText && <p className="pws-review-log-alert">{issueText}</p>}
              {quickEditPanel || (!locked && <CollectionReview group={group} busy={busy || editing} onConfirm={onConfirmGroup && confirmDeclaration} onEdit={onManageFormats} w={w} />)}
              {!parsed && <p className="pws-review-empty">{checking ? w("검사가 끝나면 이 로그의 추출값을 표시합니다.", "Extracted values appear when checks finish.")
                : w("이 로그의 추출 기록이 없습니다.", "There is no extraction record for this log.")}</p>}
              {(parsed || onSaveExpectation) && <FieldTable {...{ field, values, states, comparisons, confirmed, independent, editing, w }}
                validation={locked && !showingProposal} passed={workflow.state === "saved" || workflow.state === "ready_to_save" || authoringSaved && !locked} onSelect={selectField}
                editor={editField && field && <FieldExpectation key={caseId + ":" + field} item={current} field={field} group={group}
                  expectation={{ fields: confirmed }} value={values[field]} busy={busy} open onClose={() => setEditField(false)} onSave={onSaveExpectation} />} />}
              {notice && <p role="status" className="pws-review-note">{notice}</p>}
            </>}
        </div>
        {!detailMode && !editing && raw !== null && review.accepted.length > 0 && onSaveExpectation && <div className="pws-review-confirm-log">
          <span>{w("원문과 비교해 맞는지 확인하세요.", "Compare the values with the source.")}</span>
          <button type="button" className="secondary" disabled={busy} onClick={confirmLog}>
            {w("추출값 " + review.accepted.length + "개 확인", "Confirm " + review.accepted.length + " values")}
          </button>
        </div>}
      </section>
      <section className="pws-review-source">
        <div className="pws-review-pane-head"><h3>{w("로그 원문", "Raw log")}</h3><span>{currentCase?.role === "holdout" ? w("별도 검증용", "Held-out validation") : currentCase ? w("생성용", "Authoring sample") : ""}</span></div>
        <ParserSourceViewer value={raw || ""} label={w("선택한 로그 원문", "Selected raw log")}
          highlighted={spans} excluded={exclusions} jumpKey={[caseId, field, view, sourceJump].join(":")} resetKey={caseId}
          searchable={raw !== null} emptyLabel={caseLoadMessage || (raw === null ? w("선택한 조건에 표시할 로그가 없습니다.", "No log is available for this selection.")
            : w("수집된 원문이 없습니다.", "No source text was captured."))} />
      </section>
    </div>
  </div>;
}
