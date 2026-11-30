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
  FieldExpectation, RuleStageChecks,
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
  const reviewTarget = useRef(""), mounted = useRef(true);
  useEffect(() => { mounted.current = true; return () => { mounted.current = false; }; }, []);
  useEffect(() => { setSelectedIds(preparedReviewSelection(session).ids); }, [selectionKey]);
  useEffect(() => {
    setSubset(locked ? "holdout" : "all"); setDisplayMode(locked ? "actual" : "proposed");
    setSelected(""); setGroupFilter("");
  }, [session.id, locked]);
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
  const jumpKey = `${current?.case_id}:${field}:${showingProposal}:${spans.map(row => `${row.start}-${row.end}`).join(",")}:${sourceJump}`;
  useEffect(() => { setEditField(false); setConfirmationNotice(""); }, [current?.case_id, displayMode]);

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
    <div className="pw-pane-heading"><h3>{w("payload 원문", "Raw payload")}</h3><span>{w("값을 누르면 원문 위치가 표시됩니다.", "Select a field to highlight its source.")}</span></div>
    <ParserSourceViewer value={current?.raw_payload} label={w("선택한 payload 원문", "Selected raw payload")}
      highlighted={spans} excluded={exclusions} jumpKey={jumpKey} resetKey={current?.case_id} searchable onExpand={() => setExpanded(true)} />
    <div className="pw-source-status"><span className="pw-source-key" aria-hidden="true" />{spans.length
      ? w("서버에서 확인한 원문 위치", "Server-verified source position") : w("이 값의 원문 위치를 확인하지 못했습니다.", "No verified source position for this value.")}</div>
  </section>;
  const resultPane = <section className="pw-compare-pane pw-v2-fields">
    <div className="pw-pane-heading"><h3>{w("읽은 내용", "Extracted content")}</h3><span>{showingProposal
      ? w("만든 파서로 읽음", "Read with the draft parser") : w("자동 선택 결과", "Automatically selected result")}</span></div>
    <table className="pw-normalized-fields pw-field-summary"><thead><tr>
      <th scope="col">{w("항목", "Field")}</th><th scope="col">{w("읽은 값", "Extracted value")}</th><th scope="col">{w("상태", "State")}</th>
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
          <button type="button" className="text-button" disabled={busy} onClick={() => setEditField(value => !value)}>{w("수정", "Edit")}</button></div>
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
        onClick={confirmLog}>{w("이 로그는 맞게 읽음", "This log was read correctly")}</button>}
    </div>
  </section>;

  return <div className="pw-focus-review pw-v2-review pw-simple-review" style={{ "--pw-source-ratio": `${split}%` }}>
    <div className="pw-simple-topline"><p>{locked
      ? w("새 로그와 읽은 내용을 비교해 올바른 값을 기록하세요. 파서가 잘못 읽었다면 새 로그로 개선 작업을 만드세요.", "Review fresh logs and record correct values. If the parser reads them incorrectly, improve it with fresh logs.")
      : w("원문과 읽은 내용을 비교하세요. 맞으면 확인하고, 다르면 원문에서 확인한 값을 입력하세요.", "Compare the source and extracted content. Confirm correct values, or record the correct source values.")}</p>
      <div className="parser-actions">{!locked && onManageGroups && <button type="button" className="text-button" disabled={busy} onClick={onManageGroups}>{w("그룹 수정", "Edit groups")}</button>}
        {onManageFormats && <button type="button" className="text-button" disabled={busy} onClick={() => onManageFormats(group?.group_id)}>{w("고급 편집", "Advanced editing")}</button>}
        <button type="button" className="text-button" disabled={!current || rawHidden} onClick={() => setTechnical(true)}>{w("기술 기록", "Technical record")}</button>
      </div>
    </div>
    <section className="pw-simple-groups" aria-label={w("이번에 저장할 그룹", "Groups to save")}>
      <div className="pw-simple-group-heading"><strong>{w("이번에 저장할 그룹", "Groups to save")}</strong>
        <span>{w(`${groups.length}개 그룹 중 ${prepared.length}개 생성됨`, `${prepared.length} of ${groups.length} groups created`)}</span></div>
      <div className="pw-simple-group-list">{groups.map(item => {
        const ready = item.rule && item.generation_status !== "failed";
        const failed = item.generation_status === "failed" || !item.rule && session.group_attempts?.find(attempt => attempt.group_id === item.group_id)?.status === "failed";
        const reviewNeeded = ready && (needsScope(item) || needsFraming(item));
        return <div className="pw-simple-group" key={item.group_id} data-selected={selectedIds.includes(item.group_id)}>
          <label><input type="checkbox" checked={selectedIds.includes(item.group_id)} disabled={busy || locked || !ready && !selectedIds.includes(item.group_id)}
            onChange={event => setSelectedIds(ids => event.target.checked ? [...ids, item.group_id] : ids.filter(id => id !== item.group_id))} />
            <span>{item.name}</span></label>
          <span className={ready && !reviewNeeded ? "pw-result-ready" : "pw-result-needs-review"}>{!ready ? failed ? w("생성 실패", "Generation failed") : w("생성 전", "Not created")
            : reviewNeeded ? w("원문 확인 필요", "Source confirmation needed") : w("준비됨", "Ready")}</span>
          {!ready && !locked && onModel && <button type="button" className="text-button" disabled={busy}
            aria-label={`${item.name} ${w("파서 다시 만들기", "retry parser generation")}`} onClick={() => onModel("generate", [item.group_id])}>{failed ? w("다시 시도", "Retry") : w("파서 만들기", "Create parser")}</button>}
          {ready && <button type="button" className="text-button" onClick={() => pickGroup(item.group_id)}>{w("로그 보기", "View logs")}</button>}
        </div>;
      })}</div>
    </section>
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
        <option value="holdout">{w("새로 검사한 로그", "Fresh check logs")}</option><option value="authoring">{w("파서를 만든 로그", "Authoring logs")}</option><option value="all">{w("전체", "All")}</option>
      </select></label>}
    </div></div>
    {confirmationChecks}
    {!rawHidden ? <div className="pw-focus-compare pw-v2-compare">{rawPane}{resultPane}</div>
      : <section className="pw-workspace-empty"><h3>{locked ? w("이 그룹에는 새로 검사한 로그가 없습니다.", "This group has no fresh check logs.")
        : w("아직 읽은 내용이 없습니다.", "There is no extracted content yet.")}</h3>
        <p>{locked ? w("다른 그룹을 선택하거나 로그 구분을 전체로 바꾸세요.", "Select another group or show all logs.")
          : w("파서 생성이 끝난 그룹을 선택해 로그를 다시 읽으세요.", "Select a generated group and read its logs again.")}</p></section>}
    <footer className="pw-workspace-footer">
      <div className="pw-footer-guidance">{locked && summary ? <>
        <strong className={summary.ready ? "pw-result-ready" : "pw-result-needs-review"}>{summary.ready ? w("검사 통과", "Check passed") : w("확인할 내용이 있습니다", "Review needed")}</strong>
        <span>{w("값 일치", "Matching values")} {summary.selected_field_matches ?? summary.field_matches ?? 0}/{summary.selected_field_total ?? summary.field_total ?? 0}
          {` / ${w("불일치", "Mismatches")} ${summary.selected_field_mismatches ?? summary.field_mismatches ?? 0}`}
          {` / ${w("기존 처리 오류", "Regressions")} ${summary.regression_count ?? 0}`}
          {` / ${w("원문 위치 오류", "Source errors")} ${summary.source_error_count ?? 0}`}</span>
      </> : <span>{!chosen.length ? w("저장할 그룹을 하나 이상 선택하세요.", "Select at least one group to save.")
        : unresolved ? w(`${unresolved.name}: ${needsScope(unresolved) ? "본문만 수집했는지" : "장비가 붙인 표시인지"} 확인하세요.`,
          `${unresolved.name}: confirm ${needsScope(unresolved) ? "the body-only collection scope" : "device-added notation"}.`)
          : w(`${chosen.length}개 그룹을 다른 로그로 검사합니다. 선택하지 않은 그룹과 이전 기록은 보존합니다.`,
            `Check ${chosen.length} groups with fresh logs. Other groups and previous records are preserved.`)}</span>}
        {!locked && unresolved && <button type="button" className="text-button" onClick={() => pickGroup(unresolved.group_id)}>{w("해당 그룹 확인", "Review this group")}</button>}
      </div>
      <div className="parser-actions">{!locked && <button type="button" className="secondary" disabled={busy || !prepared.length} onClick={onPreview}>{w("로그 다시 읽기", "Read logs again")}</button>}
        {locked ? session.status === "saved" && session.candidate_version_id
          ? <a className="navigation-action" href="#evaluate/tests/new">{w("공식 테스트 만들기", "Create Official Test")} →</a>
          : summary?.ready ? <button type="button" className="primary" disabled={busy} onClick={() => setSaveOpen(true)}>{w("파서 저장", "Save parser")}</button>
            : <button type="button" className="primary" disabled={busy} onClick={() => onValidate?.()}>{w("검사 다시 실행", "Run check again")}</button>
          : <button type="button" className="primary" disabled={busy || !canLock} onClick={() => setLockOpen(true)}>{w("다른 로그로 검사", "Check other logs")}</button>}
      </div>
    </footer>
    <Dialog open={lockOpen} title={w("다른 로그로 검사할까요?", "Check other logs?")} onClose={() => { if (!busy) setLockOpen(false); }}>
      <p>{w(`선택한 ${chosen.length}개 그룹으로 새 로그를 읽습니다. 검사 후 이 작업의 파서와 그룹 선택은 고정됩니다.`,
        `Read fresh logs with ${chosen.length} selected groups. This locks the parser and group selection for this work.`)}</p>
      <p>{w("사람이 확인한 값은 수정할 수 있습니다. 파서를 바꾸려면 새 로그로 작업을 시작해야 합니다. 제외한 그룹도 기존 처리에 문제가 없는지 검사합니다.",
        "Reviewed values remain editable. Parser changes require new work and fresh logs. Excluded groups are still checked for regressions.")}</p>
      <div className="parser-actions"><button type="button" className="secondary" disabled={busy} onClick={() => setLockOpen(false)}>{w("계속 비교", "Keep reviewing")}</button>
        <button type="button" className="primary" disabled={busy || !canLock} onClick={async () => {
          // The parent persists selection and validates with the returned revision
          // inside one busy fence. Do not invoke two stale-closure mutations here.
          if (await onValidate?.(selectedIds)) setLockOpen(false);
        }}>{w("파서 고정하고 검사", "Lock parser and check")}</button></div>
    </Dialog>
    <Dialog open={saveOpen} title={w("파서 저장", "Save parser")} onClose={() => { if (!busy) setSaveOpen(false); }}>
      <form className="parser-form" onSubmit={async event => { event.preventDefault(); if (await onSaveCandidate?.({ name: candidateName.trim() })) setSaveOpen(false); }}>
        <label>{w("파서 이름", "Parser name")}<input required autoComplete="off" maxLength={120} value={candidateName}
          onChange={event => setCandidateName(event.target.value)} placeholder={w("어떤 로그를 읽는 파서인지 입력", "Describe the logs this parser reads")} /></label>
        <p>{w("테스트에 사용할 파서로 저장합니다. 운영은 바뀌지 않으며 공식 테스트와 운영 반영 검토가 필요합니다.",
          "Save a parser for testing. Production is unchanged and still requires an Official Test and Production Review.")}</p>
        <div className="parser-actions"><button type="button" className="secondary" disabled={busy} onClick={() => setSaveOpen(false)}>{w("취소", "Cancel")}</button>
          <button type="submit" className="primary" disabled={busy || !candidateName.trim() || summary?.ready !== true}>{w("파서 저장", "Save parser")}</button></div>
      </form>
    </Dialog>
    <Dialog open={technical} title={w("기술 기록", "Technical record")} onClose={() => setTechnical(false)} className="parser-dialog pw-paged-dialog">
      {!rawHidden && <><div className="pw-simple-advanced-tools">
        <label>{w("비교할 결과", "Result to review")}<select value={showingProposal ? "proposed" : "actual"} onChange={event => { setDisplayMode(event.target.value); setTechnical(false); }}>
          <option value="proposed" disabled={!proposedDiagnostic?.parsed || proposedDiagnostic.source?.valid !== true}>{w("만든 파서로 읽음", "Draft parser")}</option>
          <option value="actual">{w("자동 선택 결과", "Automatic selection")}</option></select></label>
        <label className="pw-split-control"><span>{w("원문 너비", "Source width")}</span><input type="range" min={35} max={65} step={1} value={split}
          aria-label={w("원문 패널 너비", "Source pane width")} onChange={event => setSplit(Number(event.target.value))} /></label>
        {onJobs && <button type="button" className="secondary" onClick={() => { setTechnical(false); onJobs(); }}>{w("작업 이력", "Job history")}</button>}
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
    <Dialog open={editField} title={`${w(...NORMALIZATION_FIELDS[field])} ${w("확인한 값 수정", "edit reviewed value")}`} onClose={() => { if (!busy) setEditField(false); }} className="parser-dialog pw-value-edit-dialog">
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
