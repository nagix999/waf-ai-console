import { useEffect, useMemo, useState } from "react";
import { useConsolePreferences } from "./consolePreferences.jsx";
import Dialog from "./Dialog.jsx";
import TextInspector from "./TextInspector.jsx";
import DataTable from "./DataTable.jsx";
import Pagination from "./Pagination.jsx";
import ParserPairEditor from "./ParserPairEditor.jsx";
import { WORKBENCH_FIELDS, expectationDraft, expectationPayload, parserFieldValue, parserValueText } from "./parserWorkbench.js";
import { NORMALIZATION_FIELDS, FIELD_STATE_WORDS, SCOPE_WORDS, workbenchV2Cases, parserLogPage, groupForCase, ruleName, caseSelection, normalizationState, proposedFieldSpans, actualFieldSpans, explicitUncollected, confirmedExcludedSpans, sourceSegments, fixedRuleFailure, latestGroupProposal } from "./parserWorkbenchV2.js";

function ExpectedValuesEditor({ item, group, expectation, busy, onSave, onClose }) {
  const { locale } = useConsolePreferences(), w = (ko, en) => locale === "en" ? en : ko;
  const [draft, setDraft] = useState(() => expectationDraft(expectation?.fields, { allowUncollected: true })), [error, setError] = useState("");
  const parsed = item.candidate?.parsed_request || item.candidate || {};
  const canUncollected = key => explicitUncollected(group, key) || key !== "body" && item.role === "holdout" && item.field_states?.[key] === "uncollected";
  const actual = key => item.comparisons?.find(row => row.field === key)?.actual ?? parserFieldValue(parsed, key);
  const change = (key, changes) => setDraft(current => ({ ...current, [key]: { ...current[key], ...changes } }));
  async function submit(event) {
    event.preventDefault(); setError("");
    let fields;
    try { fields = expectationPayload(draft, { allowUncollected: true }); }
    catch { setError(w("헤더와 쿼리는 name/value 배열로 입력하세요. 본문에는 ‘수집 대상 아님’을 사용할 수 없습니다.", "Use name/value arrays for headers and query. Body cannot be marked outside collection scope.")); return; }
    if (await onSave([{ case_id: item.case_id, fields }])) onClose();
  }
  return <form className="parser-form" onSubmit={submit}><p>{w("원문과 대조한 필드만 확인하세요. 복사한 값은 초안이며 자동으로 정답이 되지 않습니다. 정오탐 참고 판정과는 별개입니다.", "Confirm only fields compared with the source. Copied values are drafts, not automatically correct. This is separate from verdict Ground Truth.")}</p>{WORKBENCH_FIELDS.map(key => <fieldset className="pw-expectation-field" key={key} disabled={busy}><div className="pw-expectation-heading"><label>{w(...NORMALIZATION_FIELDS[key])}<select value={draft[key].state} onChange={event => change(key, { state: event.target.value })}><option value="unknown">{w("미확인", "Not confirmed")}</option><option value="present">{w("값을 확인함", "Value confirmed")}</option><option value="absent">{w("수집된 구간에 없음 확인", "Confirmed absent in collected content")}</option>{(canUncollected(key) || draft[key].state === "uncollected") && <option value="uncollected" disabled={!canUncollected(key)}>{w("수집 대상 아님 확인", "Confirmed outside collection scope")}</option>}</select></label><button type="button" className="text-button" disabled={actual(key) === null || actual(key) === undefined} onClick={() => change(key, { state: "unknown", text: typeof actual(key) === "string" ? actual(key) : JSON.stringify(actual(key), null, 2), copied: true })}>{w("추출값으로 초안 채우기", "Draft from extracted value")}</button></div>{draft[key].copied && <p className="pw-inline-note">{w("복사한 초안입니다. 대조한 뒤 확인 상태를 선택하세요.", "Copied draft. Compare it and then choose a confirmation state.")}</p>}{(draft[key].state === "present" || draft[key].copied) && (["headers", "query"].includes(key) ? <ParserPairEditor text={draft[key].text} onChange={text => change(key, { text })} disabled={busy} /> : <label>{w("기대값", "Expected value")}<textarea value={draft[key].text} rows={key === "body" ? 4 : 2} spellCheck={false} onChange={event => change(key, { text: event.target.value })} /></label>)}</fieldset>)}{error && <p className="error" role="alert">{error}</p>}<div className="parser-actions"><button type="submit" className="primary" disabled={busy}>{w("확인한 기대값 저장", "Save confirmed expectations")}</button><button type="button" className="secondary" disabled={busy} onClick={onClose}>{w("취소", "Cancel")}</button></div></form>;
}

export function RuleStageChecks({ diagnostic }) {
  const { locale } = useConsolePreferences(), w = (ko, en) => locale === "en" ? en : ko;
  if (!diagnostic) return <p className="pw-inline-note">{w("아직 입력별 규칙 검사 기록이 없습니다.", "No per-input rule checks are available yet.")}</p>;
  const stages = [["match", w("형식 식별", "Identification"), ["matched"]], ["extraction", w("구간 추출", "Extraction"), ["success"]], ["recognition", w("내용 인식", "Recognition"), ["qualified"]]];
  return <div className="pw-stage-checks" aria-label={w("입력별 검사 단계", "Per-input check stages")}>{stages.map(([key, label, passed]) => {
    const record = diagnostic[key], okay = passed.includes(record?.status), failed = record && ["failed", "error", "not_matched"].includes(record.status);
    return <div key={key} data-result={okay ? "passed" : failed ? "failed" : "unknown"}><span className="pw-stage-dot" aria-hidden="true" /><strong>{label}</strong><span>{okay ? w("통과", "Passed") : failed ? fixedRuleFailure(record.code, locale === "en") : w("미실행 / 미기록", "Not run / not recorded")}</span></div>;
  })}<div data-result={diagnostic.source?.valid === true ? "passed" : "unknown"}><span className="pw-stage-dot" aria-hidden="true" /><strong>{w("원문 위치", "Source positions")}</strong><span>{diagnostic.source?.valid === true ? w("검사 통과", "Check passed") : w("확인 필요", "Needs confirmation")}</span></div></div>;
}

export default function ParserWorkbenchV2Review({ session, busy, validation = false, onPreview, onSaveExpectation, onValidate, onSaveCandidate }) {
  const { locale } = useConsolePreferences(), english = locale === "en", w = (ko, en) => english ? en : ko;
  const [selected, setSelected] = useState(""), [field, setField] = useState("body"), [filter, setFilter] = useState("all"), [search, setSearch] = useState(""), [displayMode, setDisplayMode] = useState("proposed");
  const [expectationOpen, setExpectationOpen] = useState(false), [technical, setTechnical] = useState(false), [lockOpen, setLockOpen] = useState(false), [candidateName, setCandidateName] = useState("");
  const [listOffset, setListOffset] = useState(0), [listLimit, setListLimit] = useState(5), [format, setFormat] = useState("");
  const cases = useMemo(() => workbenchV2Cases(session, validation).filter(row => {
    const rowGroup = groupForCase(session, row);
    return (filter === "all" || filter === row.role || filter === "unclassified" && !rowGroup)
      && (!format || rowGroup?.group_id === format)
      && `${row.case_name || ""} ${rowGroup?.name || ""} ${row.waf_vendor || ""}`.toLocaleLowerCase().includes(search.toLocaleLowerCase());
  }), [session, validation, filter, search, format]);
  const logPage = parserLogPage(cases, selected, listOffset, listLimit), current = logPage.current, group = groupForCase(session, current);
  const showVendor = new Set(cases.map(row => row.waf_vendor).filter(Boolean)).size > 1;
  const chooseLog = caseId => setSelected(caseId);
  function navigateLog(direction) {
    const index = logPage.index + direction;
    if (index < 0 || index >= cases.length) return;
    setSelected(cases[index].case_id); setListOffset(Math.floor(index / listLimit) * listLimit);
  }
  const expectation = session.expectations?.find(row => row.case_id === current?.case_id), candidate = current?.candidate || {}, parsed = candidate.parsed_request || candidate;
  const proposal = group?.rule || latestGroupProposal(session, group?.group_id), selection = caseSelection(current);
  const selectedRuleId = current?.selected_rule_id || selection.selected_rule_id || selection.rule_id;
  const diagnostics = current?.rule_diagnostics || [];
  const proposedDiagnostic = group ? diagnostics.find(row => current?.proposed_rule_ids?.includes(row.rule_id)) || diagnostics.find(row => row.rule_id === group.rule_id) : null;
  const actualDiagnostic = selectedRuleId ? diagnostics.find(row => row.rule_id === selectedRuleId) : null;
  const showingProposal = displayMode === "proposed" && proposedDiagnostic?.parsed && proposedDiagnostic.source?.valid === true;
  const diagnostic = showingProposal ? proposedDiagnostic : actualDiagnostic;
  const draftPreview = showingProposal;
  const displayedParsed = draftPreview ? diagnostic.parsed : parsed;
  const value = key => { const compared = !draftPreview && current?.comparisons?.find(row => row.field === key); return compared ? compared.actual : parserFieldValue(displayedParsed, key); };
  const spans = draftPreview ? proposedFieldSpans(diagnostic, field) : actualFieldSpans(current, field), exclusions = draftPreview ? diagnostic.runtime_eligible === true ? (diagnostic.extraction?.excluded_spans || []).map(([start, end]) => ({ start, end })) : [] : confirmedExcludedSpans(current);
  const segments = sourceSegments(current?.raw_payload, spans, exclusions), summary = session.validation_summary;
  const hasRules = session.groups?.some(row => row.rule), pendingGroups = (session.groups || []).filter(row => !row.rule || row.generation_status === "failed").length;
  const canLock = hasRules && !pendingGroups && !(session.unclassified_case_ids || []).length && session.groups.every(row => (row.rule.content_scope !== "body_only" || row.format_confirmation?.scope === true) && (row.rule.framing?.kind === "none" || row.format_confirmation?.framing === true));
  const rawHidden = current?.heldout_hidden === true || current?.role === "holdout" && session.rules_locked !== true;
  useEffect(() => { setField("body"); setExpectationOpen(false); setTechnical(false); setDisplayMode("proposed"); }, [current?.case_id]);
  const expectedLabel = record => record?.state === "uncollected" ? w("수집 대상 아님 확인", "Confirmed outside collection scope") : record?.state === "absent" ? w("수집된 구간에 없음 확인", "Confirmed absent in collected content") : w("미확인", "Not confirmed");
  return <div className="page-stack pw-v2-review">
    <section className="panel pw-preview-heading"><div><h2>{validation ? w("별도 입력으로 검증", "Validate with separate inputs") : w("형식과 추출 결과 확인", "Review formats and extraction")}</h2><p>{validation ? w("규칙을 고정한 뒤 제안에 쓰지 않은 입력을 대조합니다. 기대값은 사람이 확인한 필드만 비교합니다.", "Lock rules, then compare inputs not used for authoring. Compare only expectations confirmed by a person.") : w("규칙보다 먼저 각 입력에서 읽힌 내용을 확인하세요. 미리보기는 모델을 호출하지 않으며 별도 검증용 원문을 열지 않습니다.", "Review extracted content before rules. Preview makes no model call and does not reveal validation inputs.")}</p></div><button type="button" className={validation ? "primary" : "secondary"} disabled={busy || !hasRules || !validation && session.rules_locked || validation && !session.rules_locked && !canLock} onClick={() => validation ? session.rules_locked ? onValidate() : setLockOpen(true) : onPreview()}>{validation ? session.rules_locked ? w("현재 규칙 다시 검증", "Revalidate current rules") : w("규칙 고정 후 별도 입력 열기", "Lock rules and open validation inputs") : session.rules_locked ? w("규칙 고정됨 / 별도 검증에서 확인", "Rules locked / see validation") : w("추출 미리보기", "Preview extraction")}</button></section>
    {!validation && pendingGroups > 0 && <p className="pw-warning">{w(`규칙 생성이나 검사가 끝나지 않은 형식 ${pendingGroups}개는 미해결로 표시합니다. 성공한 초안은 보존하며 실패한 형식만 다시 요청할 수 있습니다.`, `${pendingGroups} formats have unfinished generation or checks. Successful drafts are retained; retry only failed formats.`)}</p>}
    {validation && !session.rules_locked && !canLock && <p className="pw-warning">{w("미완료 형식과 미분류 입력을 정리하고 필요한 수집 범위와 경계 확인을 저장한 뒤 별도 검증을 여세요. 확인되지 않은 초안 때문에 검증용 입력을 먼저 공개하지 않습니다.", "Resolve unfinished formats and unclassified inputs, then save the required scope and boundary confirmations before validation. Do not expose validation inputs for an unconfirmed draft.")}</p>}
    <div className="pw-v2-workspace">
      <section className="panel pw-log-list" aria-label={w("로그 목록", "Log list")}>
        <div className="pw-log-list-heading"><h3>{w("로그 목록", "Log list")}</h3><span>{w("전체", "Total")} {cases.length}</span></div>
        <div className="pw-log-filters">
          <label>{w("로그 검색", "Find log")}<input type="search" maxLength={120} placeholder={w("이름, 형식 또는 벤더", "Name, format or vendor")} value={search} onChange={event => { setSearch(event.target.value); setListOffset(0); setSelected(""); }} /></label>
          <label>{w("로그 형식", "Log format")}<select value={format} onChange={event => { setFormat(event.target.value); setListOffset(0); setSelected(""); }}><option value="">{w("모든 형식", "All formats")}</option>{(session.groups || []).map(row => <option key={row.group_id} value={row.group_id}>{row.name}</option>)}</select></label>
          <label>{w("로그 구분", "Log subset")}<select value={filter} onChange={event => { setFilter(event.target.value); setListOffset(0); setSelected(""); }}><option value="all">{w("전체", "All")}</option>{validation && <><option value="holdout">{w("별도 검증용", "Validation only")}</option><option value="authoring">{w("규칙 작성용", "Rule authoring")}</option></>}<option value="unclassified">{w("미분류", "Unclassified")}</option></select></label>
        </div>
        <DataTable label={w("파싱 확인 로그", "Logs for parsing review")} className="pw-log-table" data={logPage.rows} getRowId={row => row.case_id}
          rowClassName={row => row.case_id === current?.case_id ? "pw-log-row-selected" : ""}
          columns={[
            { id: "name", header: w("로그", "Log"), width: showVendor ? "35%" : "42%", render: (row, index) => <button type="button" className="text-button pw-log-name" aria-pressed={row.case_id === current?.case_id} aria-controls={`pw-log-detail-${session.id}`} onClick={() => chooseLog(row.case_id)}>{row.case_name || w(`로그 ${logPage.offset + index + 1}`, `Log ${logPage.offset + index + 1}`)}</button> },
            { id: "format", header: w("로그 형식", "Log format"), width: showVendor ? "25%" : "32%", render: row => groupForCase(session, row)?.name || w("미분류", "Unclassified") },
            ...(showVendor ? [{ id: "vendor", header: w("벤더", "Vendor"), width: "15%", render: row => row.waf_vendor || w("미기록", "Not recorded") }] : []),
            { id: "status", header: w("확인 상태", "Review status"), render: row => <span className="pw-log-status">{row.case_id === current?.case_id && <strong>{w("선택됨", "Selected")}</strong>}<span>{row.heldout_hidden ? w("규칙 고정 전 비공개", "Hidden until rules lock") : !groupForCase(session, row) ? w("미분류", "Unclassified") : row.candidate ? row.field_states?.body === "failed" ? w("검사 필요", "Needs review") : w("추출 결과 있음", "Extraction available") : w("미리보기 전", "Not previewed")}</span></span> },
          ]} empty={w("조건에 맞는 로그가 없습니다.", "No matching logs.")} />
        <Pagination total={cases.length} limit={listLimit} offset={logPage.offset} onOffsetChange={setListOffset} onLimitChange={value => { setListLimit(value); setListOffset(0); }} pageSizes={[5, 10, 20]} label={w("로그 목록 페이지", "Log list pages")} />
      </section>
      <div className="pw-v2-case-detail" id={`pw-log-detail-${session.id}`}>{current ? <>
        <div className="pw-v2-case-heading"><div><h3>{current.case_name || w("선택한 로그", "Selected log")}</h3><p>{current.waf_vendor || w("벤더 미기록", "Vendor not recorded")} / {group?.name || w("미분류", "Unclassified")}</p></div><div className="pw-log-navigation" role="group" aria-label={w("선택한 로그 이동", "Selected log navigation")}><button type="button" className="secondary" disabled={logPage.index <= 0} onClick={() => navigateLog(-1)}>← {w("이전 로그", "Previous log")}</button><span>{logPage.index + 1} / {cases.length}</span><button type="button" className="secondary" disabled={logPage.index < 0 || logPage.index >= cases.length - 1} onClick={() => navigateLog(1)}>{w("다음 로그", "Next log")} →</button></div></div>
        <section className="pw-rule-summary" aria-label={w("이 입력의 규칙", "Rules for this input")}><div className="pw-rule-summary-heading"><strong><span className="pw-summary-label">{w("제안 규칙 정보", "Proposed rule information")}</span>{proposal?.name || group?.name || w("제안 규칙 없음", "No proposed rule")}</strong><button type="button" className="text-button" disabled={rawHidden} onClick={() => setTechnical(true)}>{w("규칙과 검사 상세", "Rules and check details")}</button></div><dl className="pw-rule-explanation"><div><dt>{w("수집 범위", "Collection scope")}</dt><dd>{SCOPE_WORDS[proposal?.content_scope] ? w(...SCOPE_WORDS[proposal.content_scope]) : w("확인 전", "Not confirmed")}{proposal && group?.format_confirmation?.scope !== true && <small>{w("사람 확인 전", "Not human-confirmed")}</small>}</dd></div><div><dt>{w("실제 선택 규칙", "Actually selected rule")}</dt><dd>{selectedRuleId ? ruleName(session, selectedRuleId) || w("선택됨 / 기술 상세에서 확인", "Selected / see technical details") : current.candidate ? w("선택 없음 / 보완 처리 확인", "None / check fallback") : w("미리보기 전", "Not previewed")}</dd></div><div><dt>{w("수집 경계", "Collection boundary")}</dt><dd>{proposal?.framing?.kind === "none" || !proposal?.framing ? w("처리하지 않음", "No boundary handling") : proposal.framing.kind === "terminal_marker" ? w("끝 표시 / 확인한 경우만", "Terminal marker / only if confirmed") : w("예약 구분자 / 확인한 경우만", "Reserved separator / only if confirmed")}</dd></div></dl>{proposal?.reason_ko && <p>{english ? proposal.reason_en || w("", "Review the extraction and source below; rationale is available in technical details.") : proposal.reason_ko}</p>}{!group && <p className="pw-inline-note">{w("미분류 입력입니다. 원문을 보존하며 본문 전용으로 임의 처리하지 않습니다.", "Unclassified input. Preserve its source; do not assume it is body-only.")}</p>}<p className="pw-inline-note">{showingProposal ? w("제안 규칙 검사", "Proposed rule checks") : w("실제 선택 규칙 검사", "Actually selected rule checks")}</p><RuleStageChecks diagnostic={diagnostic} /></section>
        {rawHidden ? <p className="pw-warning">{w("규칙을 고정하기 전에는 별도 검증용 원문과 추출 결과를 열지 않습니다.", "Validation source and extraction stay hidden until rules lock.")}</p> : <div className="pw-v2-compare">
          <section className="panel pw-v2-raw">
            <div className="pw-section-heading"><h4>{w("payload 원문", "Raw payload")}</h4><span className="pw-inline-note">{w("변경 없이 보존", "Preserved unchanged")}</span></div>
            <pre className="pw-raw-source" tabIndex={0} aria-label={w("선택한 payload 원문", "Selected raw payload")}>{typeof current.raw_payload === "string" ? segments.map((part, index) => part.excluded || part.highlighted ? <mark key={index} className={part.excluded ? "pw-excluded-source" : undefined}>{part.text}</mark> : part.text) : w("원문을 불러오지 못했습니다.", "Source unavailable.")}</pre>
            <div className="pw-source-legend"><span><i aria-hidden="true" />{w("선택한 추출값", "Selected extracted value")}</span><span><i className="pw-excluded-key" aria-hidden="true" />{w("확인된 경계 처리", "Confirmed boundary handling")}</span></div>
            <p className="pw-inline-note">{spans.length ? w("서버에서 확인한 원문 위치만 강조합니다.", "Only server-verified source positions are highlighted.") : w("이 필드의 검증된 원문 위치가 없습니다. 문자열 검색으로 임의 연결하지 않습니다.", "No verified position exists for this field. Do not guess its location by text search.")}</p>
          </section>
          <section className="panel pw-v2-fields">
            <div className="pw-section-heading"><h4>{w("정규화 결과", "Normalized result")}</h4><button type="button" className="text-button" disabled={busy} onClick={() => setExpectationOpen(true)}>{w("기대값 확인", "Review expectations")}</button></div>
            {(proposedDiagnostic?.parsed || actualDiagnostic?.parsed) && <div className="pw-result-mode" role="group" aria-label={w("추출 결과 구분", "Extraction result view")}><button type="button" aria-pressed={Boolean(showingProposal)} disabled={!proposedDiagnostic?.parsed || proposedDiagnostic.source?.valid !== true} onClick={() => setDisplayMode("proposed")}>{w("제안 추출", "Proposed extraction")}</button><button type="button" aria-pressed={!showingProposal} onClick={() => setDisplayMode("actual")}>{w("규칙 선택 결과", "Selected result")}</button></div>}
            {draftPreview && <p className="pw-draft-note">{w("제안 규칙의 추출 초안입니다. 형식 확인 전이거나 식별 조건이 맞지 않으면 실제 분석에는 선택되지 않습니다.", "Draft extraction from the proposed rule. It is not selected for analysis before required confirmations or when format conditions do not match.")}</p>}
            <div className="table-wrap"><table className="console-table pw-normalized-fields">
              <colgroup><col className="pw-field-name-col" /><col className="pw-field-value-col" /><col className="pw-field-state-col" /></colgroup>
              <thead><tr><th scope="col">{w("필드", "Field")}</th><th scope="col">{w("추출값", "Value")}</th><th scope="col">{w("상태", "State")}</th></tr></thead>
              <tbody>{WORKBENCH_FIELDS.map(key => {
                const state = draftPreview ? normalizationState(displayedParsed, key) : current.field_states?.[key] || "unknown", expected = expectation?.fields?.[key], actualValue = value(key);
                const empty = actualValue == null || actualValue === "" || Array.isArray(actualValue) && !actualValue.length;
                return <tr key={key} className={field === key ? "pw-field-selected" : ""}>
                  <th scope="row"><button type="button" className="text-button" aria-pressed={field === key} onClick={() => setField(key)}>{w(...NORMALIZATION_FIELDS[key])}</button></th>
                  <td>{empty ? <span className="pw-empty-value">{state === "absent" ? w("빈 값", "Empty") : "—"}</span> : <pre tabIndex={0} aria-label={`${w(...NORMALIZATION_FIELDS[key])} ${w("추출값", "extracted value")}`}>{parserValueText(actualValue, key)}</pre>}
                    {expected && <div className="pw-expected-inline"><span>{w("기대값", "Expected")}</span>{expected.state === "present" ? <pre>{parserValueText(expected.value, key)}</pre> : <small>{expectedLabel(expected)}</small>}</div>}
                  </td>
                  <td className="pw-field-state-cell">{FIELD_STATE_WORDS[state] ? w(...FIELD_STATE_WORDS[state]) : w("확인 필요", "Needs confirmation")}</td>
                </tr>;
              })}</tbody>
            </table></div>
          </section>
        </div>}
        <p className="pw-inline-note">{w("구조 인식은 로그 완전성이나 정오탐 판정 정확도를 뜻하지 않습니다. /@/가 실제 값이거나 역할이 불분명하면 보존합니다.", "Recognition does not prove log completeness or verdict accuracy. Preserve /@/ when literal or ambiguous.")}</p>
      </> : <section className="panel pw-empty">{w("확인할 입력이 없습니다.", "No inputs to review.")}</section>}</div></div>
    {validation && <><section className="panel pw-validation-summary"><div><h3>{w("파싱 검증 결과", "Parsing validation results")}</h3><p>{w("사람이 확인한 필드만 대조합니다. 규칙별로 선언한 수집 범위에 맞는 별도 검증과 회귀 검사를 통과해야 합니다.", "Compare only human-confirmed fields. Each rule must pass held-out checks for its declared scope and regression checks.")}</p></div>{summary ? <><dl className="pw-metric-row">{[[w("비교 필드", "Compared fields"), summary.field_total], [w("일치", "Matches"), summary.field_matches], [w("불일치", "Mismatches"), summary.field_mismatches], [w("기존 형식 퇴행", "Regressions"), summary.regression_count], [w("원문 위치 오류", "Source errors"), summary.source_error_count]].map(([label, count]) => <div key={label}><dt>{label}</dt><dd>{count ?? "—"}</dd></div>)}</dl><p className={summary.ready ? "pw-success" : "pw-warning"}>{summary.ready ? w("후보 저장 조건을 충족했습니다. 운영 적용에는 공식 평가와 관리자 승인이 별도로 필요합니다.", "Ready to save a candidate. Production still requires official evaluation and administrator approval.") : w("아직 후보 저장 조건을 충족하지 못했습니다. 미분류 입력, 확인되지 않은 수집 범위, 기대값 불일치와 규칙별 별도 검증 결과를 확인하세요.", "Not ready to save. Review unclassified inputs, unconfirmed scopes, expectation mismatches and per-rule validation coverage.")}</p></> : <p className="pw-inline-note">{w("현재 규칙의 검증 기록이 없습니다.", "No validation exists for the current rules.")}</p>}</section><section className="panel pw-save"><div><h3>{w("후보 버전 저장", "Save candidate version")}</h3><p>{w("저장만으로 운영은 바뀌지 않습니다. 공식 테스트 → 운영 반영 검토 → 운영에 반영 순서로 진행합니다.", "Saving does not change Production. Official Test → Production Review → Apply to Production.")}</p></div>{session.status === "saved" && session.candidate_version_id ? <div className="pw-success">{w("후보 버전을 저장했습니다.", "Candidate saved.")} <a className="navigation-action" href="#evaluate/tests/new">{w("공식 테스트 만들기", "Create Official Test")} →</a></div> : <div className="pw-save-controls"><label>{w("버전 이름", "Version name")}<input value={candidateName} maxLength={120} placeholder={w("변경 목적을 알 수 있는 이름", "Describe the change")} onChange={event => setCandidateName(event.target.value)} /></label><button type="button" className="primary" disabled={busy || summary?.ready !== true || !candidateName.trim()} onClick={() => onSaveCandidate({ name: candidateName.trim() })}>{w("후보 저장", "Save candidate")}</button></div>}</section></>}
    <Dialog open={lockOpen} title={w("규칙을 고정하고 검증할까요?", "Lock rules and validate?")} onClose={() => { if (!busy) setLockOpen(false); }}><p>{w("별도 검증용 원문을 열면 이 작업의 규칙은 수정할 수 없습니다. 기대값은 수정할 수 있지만 규칙 개선에는 새 작업과 새 검증 입력이 필요합니다.", "Opening validation inputs locks these rules. Expectations remain editable, but rule improvements require new work and fresh validation inputs.")}</p><div className="parser-actions"><button type="button" className="secondary" disabled={busy} onClick={() => setLockOpen(false)}>{w("계속 확인", "Keep reviewing")}</button><button type="button" className="primary" disabled={busy} onClick={async () => { if (await onValidate()) setLockOpen(false); }}>{w("고정하고 검증", "Lock and validate")}</button></div></Dialog>
    <Dialog open={expectationOpen} title={w("기대 추출값 확인", "Review extraction expectations")} onClose={() => { if (!busy) setExpectationOpen(false); }} className="parser-dialog">{current && !rawHidden && <ExpectedValuesEditor key={`${current.case_id}:${session.revision}`} item={draftPreview ? { ...current, candidate: displayedParsed, comparisons: [] } : current} group={group} expectation={expectation} busy={busy} onSave={onSaveExpectation} onClose={() => setExpectationOpen(false)} />}</Dialog>
    <Dialog open={technical} title={w("이 입력의 규칙과 검사", "Rules and checks for this input")} onClose={() => setTechnical(false)} className="parser-dialog">{!rawHidden && <><p>{w("제안 규칙과 실제 선택 결과는 다를 수 있습니다. 규칙은 이 브라우저에서 실행하지 않습니다.", "Proposed and actually selected rules may differ. The browser never executes these rules.")}</p><TextInspector value={{ proposed_rule: proposal, proposed_rule_ids: current?.proposed_rule_ids, selected_rule_id: selectedRuleId || null, selection, diagnostics, failed_proposals: session.group_attempts?.filter(row => row.group_id === group?.group_id) }} label={w("제안, 실제 선택과 검사 기록", "Proposal, actual selection and checks")} /></>}</Dialog>
  </div>;
}
