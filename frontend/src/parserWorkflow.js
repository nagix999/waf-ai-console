import { parserHttpGenerationIssues, parserSessionBusy } from "./parserWorkbench.js";

const STATES = {
  groups_unconfirmed: ["로그 그룹 확인 필요", "Confirm log groups", "비슷한 로그끼리 묶였는지 확인한 뒤 파서를 생성하세요.", "Review the groups of similar logs, then generate parsers."],
  grouping_failed: ["로그 그룹을 분류하지 못했습니다", "Log grouping failed", "모델의 그룹 분류 결과를 확인하거나 직접 로그 그룹을 구성하세요.", "Review the grouping failure or organize the logs manually."],
  generation_pending: ["파서 생성이 필요합니다", "Generate the parsers", "아직 생성하지 않은 그룹이 있습니다. 이미 생성된 파서는 보존합니다.", "Some groups do not have a parser yet. Existing parsers are preserved."],
  generation_running: ["파서를 생성하고 있습니다", "Generating parsers", "규칙을 만들고 로그에 적용해 확인하고 있습니다. 완료하면 결과와 다음 작업을 표시합니다.", "Rules are being prepared and checked against the logs. Results and the next action will appear when the job finishes."],
  generation_partial: ["생성된 파서와 확인할 로그가 있습니다", "Some parsers are ready; some logs need attention", "준비된 파서는 보존했습니다. 확인이 필요한 로그를 살펴보거나 준비된 그룹부터 별도로 검증하세요.", "Prepared parsers are preserved. Review logs needing attention, or validate the prepared groups separately."],
  generation_failed: ["파서를 생성하지 못했습니다", "Parser generation failed", "규칙 적용 실패와 모델 실행 오류를 구분해 확인하세요. 원인 확인 없이 재생성하지 마세요.", "Check whether rules failed or the model request failed before generating again."],
  scope_confirmation_required: ["수집 범위를 확인하세요", "Confirm the collection scope", "본문만 수집한 로그인지 원문과 실제 수집 방식을 대조해야 합니다.", "Compare the source and collection process before confirming a body-only capture."],
  framing_confirmation_required: ["장비가 붙인 표시를 확인하세요", "Confirm device notation", "구분 표기와 끝 표시가 요청 내용이 아닌지 원문과 비교해야 합니다.", "Compare the source to confirm separator notation and end markers are device-added."],
  authoring_failed: ["생성용 로그를 처리하지 못했습니다", "Authoring inputs could not be parsed", "이 파서가 생성에 사용한 로그 일부를 처리하지 못합니다. 실패 항목과 적용 조건을 확인하세요.", "The parser does not handle some authoring inputs. Review failed inputs and matching conditions."],
  validation_not_started: ["파서 생성 완료", "Parsers generated", "생성에 사용한 로그에서 추출값을 확인하세요. 별도 로그 검증은 운영 반영을 준비할 때 진행할 수 있습니다.", "Review extracted fields in the authoring logs. Validate on separate logs when preparing for Production."],
  holdout_match_missing: ["이 규칙에 맞는 별도 검증 로그가 없습니다", "No matching log in separate validation", "선택한 규칙과 같은 형식의 로그가 별도 표본에 있어야 운영 반영을 검토할 수 있습니다.", "A separate log matching this format is required for Production Review."],
  expected_values_required: ["검증에 필요한 추출값을 확인하세요", "Review required extraction values", "원문에서 확인한 올바른 값이 아직 없습니다. 파서 오류로 판정된 상태는 아닙니다.", "Required values have not been checked against the source. This is not a parser failure."],
  extraction_mismatch: ["원문과 다른 추출값이 있습니다", "Extracted values do not match", "원문, 확인한 기준값과 파서 결과를 비교하세요. 파서가 틀렸다면 새 초안에서 수정합니다.", "Compare source, reviewed values and extraction. A faulty locked parser needs a new improvement draft."],
  independent_field_mismatch: ["자동 비교에서 다른 값이 나왔습니다", "An automatic check found a difference", "원문에서 올바른 값을 확인해 기준값으로 저장하세요.", "Check the source and record the correct value before continuing."],
  regression_detected: ["기존에 처리되던 로그에 영향이 있습니다", "Existing parsing is affected", "이전 파서에서 확인한 값이 달라졌습니다. 영향받은 로그를 확인하세요.", "Previously verified values changed. Inspect affected inputs."],
  source_invalid: ["추출값의 원문 위치를 확인하지 못했습니다", "Extraction source positions are invalid", "원문과 추출값의 연결을 확인할 수 없어 저장할 수 없습니다.", "The source linkage cannot be verified, so this parser cannot be saved."],
  boundary_check_failed: ["경계 사례 검사에서 문제가 발생했습니다", "Boundary checks failed", "빈 입력이나 잘못된 포장 등 공통 사례에서 원문 보존을 확인하지 못했습니다.", "Source preservation failed on shared boundary cases such as empty or malformed inputs."],
  wrong_group_match: ["다른 그룹의 로그까지 잘못 선택합니다", "A rule selects other groups", "선택한 파서의 적용 조건이 다른 로그 그룹에도 맞습니다. 조건을 더 구체화해야 합니다.", "A selected parser also matches another group. Its conditions need refinement."],
  validation_stale: ["변경한 값으로 검증 결과를 갱신하세요", "Update validation after changes", "현재 추출값 확인 내용과 이전 검증 기록이 다릅니다. 모델 호출 없이 다시 비교합니다.", "Reviewed values changed after validation. Recompute the comparison without a model call."],
  validation_failed: ["검증 결과를 확인해야 합니다", "Validation needs attention", "아래 미해결 항목을 확인하세요. 재실행만으로 해결되는 상태는 아닐 수 있습니다.", "Review the blockers below. Repeating validation alone may not resolve them."],
  ready_to_save: ["파싱 검증을 통과했습니다", "Parsing validation passed", "선택한 그룹의 저장 조건을 모두 충족했습니다. 테스트용 파서로 저장할 수 있습니다.", "The selected groups meet the current save requirements. Save them as a test candidate."],
  saved_for_test: ["테스트용 파서 저장 완료", "Test parser saved", "별도 검증은 미완료 상태입니다. 저장한 파서로 테스트할 수 있습니다.", "Separate validation is pending. The saved parser is available for testing."],
  saved: ["테스트용 파서 저장 완료", "Test parser saved", "파서 생성과 파싱 검증 작업이 끝났습니다. 운영 사용 여부는 별도로 표시합니다.", "Authoring and parsing validation are complete. Production use is shown separately."],
  selection_invalid: ["검증할 그룹을 다시 선택하세요", "Review the validation selection", "그룹 구성이나 생성 상태가 바뀌었습니다. 사용할 그룹을 확인해야 합니다.", "Grouping or generation changed. Confirm which groups to validate."],
  unrecorded: ["현재 작업 상태를 확인하세요", "Check the current work status", "이 기록에는 상세 진행 상태가 없습니다. 최신 작업을 불러와 확인하세요.", "This record lacks workflow details. Load the current work to inspect it."],
};

const ACTIONS = {
  confirm_groups: ["그룹 확정 후 파서 생성", "Confirm groups and generate parsers"], group_logs: ["로그 그룹 분류", "Group logs"], generate_rules: ["파서 생성", "Generate parsers"], wait: ["작업 진행 중", "Job running"],
  review_generation: ["확인 필요한 항목 보기", "Review items needing attention"], confirm_scope: ["수집 범위 확인", "Confirm collection scope"],
  confirm_framing: ["장비 표시 확인", "Confirm device notation"], start_validation: ["파싱 검증 시작", "Start parsing validation"],
  review_expected: ["미확인 추출값 보기", "Review unconfirmed values"], review_mismatch: ["불일치 결과 보기", "Review mismatches"],
  review_rule: ["문제 항목 보기", "Review the affected inputs"], create_improvement: ["새 초안으로 파서 수정", "Improve in a new draft"],
  refresh_validation: ["검증 결과 갱신", "Update validation"], save_candidate: ["테스트용 파서 저장", "Save test parser"],
  save_authoring_candidate: ["테스트용 파서 저장", "Save test parser"],
  create_official_test: ["공식 테스트 시작", "Start Official Test"], refresh: ["최신 상태 불러오기", "Load current state"],
};

const BLOCKERS = {
  generation_failed: ["파서 생성 실패", "Parser generation failed"], generation_pending: ["파서 생성 전", "Parser not generated"],
  grouping_failed: ["로그 그룹 분류 실패", "Log grouping failed"],
  scope_unconfirmed: ["본문 수집 범위 미확인", "Body collection scope not confirmed"], framing_unconfirmed: ["장비 표시 미확인", "Device notation not confirmed"],
  authoring_unqualified: ["생성용 로그 처리 실패", "Authoring input not qualified"], holdout_match_missing: ["적용 가능한 검증 표본 없음", "No qualifying validation case"],
  authoring_fields_unconfirmed: ["생성용 로그의 추출값 미확인", "Authoring values need review"],
  expected_values_unconfirmed: ["올바른 추출값 미확인", "Correct extraction value not reviewed"], extraction_mismatch: ["추출값 불일치", "Extraction mismatch"],
  independent_field_mismatch: ["자동 비교 불일치", "Automatic check differs"],
  baseline_regression: ["기존 처리 결과 변경", "Previous parsing changed"], source_invalid: ["원문 연결 오류", "Invalid source linkage"],
  edge_case_failed: ["경계 사례 처리 오류", "Boundary-case error"], unexpected_group_match: ["다른 그룹 오적용", "Unexpected match in another group"],
  validation_stale: ["변경 후 검증 미갱신", "Validation outdated after changes"], validation_record_missing: ["현재 검증 기록 없음", "Current validation record missing"],
  selection_invalid: ["검증 대상 선택 필요", "Validation selection needed"], unclassified_cases: ["미분류 로그", "Unclassified logs"],
};

const safeCount = value => Number.isSafeInteger(value) && value >= 0 ? value : null;
export function parserWorkflowSummary(session) {
  const stored = session?.workflow_summary;
  if (stored?.version === "parser-workflow-v1" && Object.hasOwn(STATES, stored.state) && Number.isSafeInteger(stored.revision) && stored.revision === session?.revision) {
    return { ...stored, can_save: stored.can_save === true && stored.state === "ready_to_save",
      blockers: Array.isArray(stored.blockers) ? stored.blockers : [],
      authoring_blockers: Array.isArray(stored.authoring_blockers) ? stored.authoring_blockers : [] };
  }
  if (stored?.version === "parser-workflow-v1") return { version: "stale-display", state: "unrecorded", stage: "review", can_save: false, rules_locked: session?.rules_locked === true, production_applied: null, blockers: [], next_action: { kind: "refresh" } };
  // Older records can show known progress, but only the server may declare a
  // current candidate saveable. Never promote summary.ready or row.status here.
  const active = parserSessionBusy(session), groups = session?.groups || [];
  const failed = groups.filter(group => group.generation_status === "failed").length;
  const prepared = groups.filter(group => group.rule && group.generation_status !== "failed").length;
  const state = active ? "generation_running" : session?.status === "saved" && session?.candidate_version_id ? "saved"
    : session?.groups_confirmed === false ? "groups_unconfirmed" : failed ? prepared ? "generation_partial" : "generation_failed" : "unrecorded";
  return { version: "legacy-display", state, stage: active ? "generation" : "review", can_save: false, rules_locked: session?.rules_locked === true,
    production_applied: null, selection: { prepared_count: prepared, failed_count: failed }, blockers: [],
    next_action: { kind: active ? "wait" : state === "groups_unconfirmed" ? "confirm_groups" : failed ? "review_generation" : state === "saved" ? "create_official_test" : "refresh" } };
}

export function parserWorkflowText(summary, english = false) {
  const labels = STATES[summary?.state] || STATES.unrecorded;
  const canSave = summary?.can_save === true && summary?.state === "ready_to_save";
  const action = summary?.next_action && Object.hasOwn(ACTIONS, summary.next_action.kind) ? summary.next_action : { kind: "refresh" };
  const kind = action.kind === "save_candidate" && !canSave ? "refresh" : action.kind;
  const count = (summary?.blockers || []).filter(item => item.code === "expected_values_unconfirmed").reduce((total, item) => total + (safeCount(item.count) ?? 0), 0);
  const grouping = summary?.state === "generation_running" && summary.active_job_kind === "format_discovery";
  return { title: grouping ? english ? "Grouping similar logs" : "비슷한 로그를 분류하고 있습니다" : summary?.state === "expected_values_required" && count > 0
    ? english ? `Review ${summary.blockers_truncated ? "at least " : ""}${count} required extraction values` : `검증에 필요한 추출값 ${count}개${summary.blockers_truncated ? " 이상" : ""}를 확인하세요` : labels[english ? 1 : 0],
    reason: grouping ? english ? "Review and adjust the proposed groups when this model job finishes." : "모델 작업이 끝나면 제안된 그룹을 확인하고 조정할 수 있습니다." : labels[english ? 3 : 2], action: { ...action, kind }, actionLabel: grouping ? english ? "Grouping logs" : "로그 분류 중" : ACTIONS[kind][english ? 1 : 0],
    tone: ["saved", "saved_for_test", "ready_to_save"].includes(summary?.state) ? "success" : ["generation_running", "generation_pending", "validation_not_started"].includes(summary?.state) ? "info"
      : ["generation_partial", "expected_values_required", "independent_field_mismatch", "scope_confirmation_required", "framing_confirmation_required", "groups_unconfirmed", "selection_invalid", "validation_stale"].includes(summary?.state) ? "review" : "error" };
}

export function parserWorkflowPhases(session, english = false) {
  const summary = parserWorkflowSummary(session);
  const labels = english ? ["Choose logs", "Generate parsers", "Review results"] : ["로그 선택", "파서 생성", "결과 확인"];
  const statuses = english ? ["Not started", "In progress", "Complete"] : ["시작 전", "진행 중", "완료"];
  const stage = summary.stage;
  const selected = (session?.groups || []).filter(group => !session.selected_group_ids || session.selected_group_ids.includes(group.group_id));
  const generationDone = session?.groups_confirmed === true && selected.length > 0
    && selected.every(group => Boolean(group.rule) && group.generation_status !== "failed");
  const saved = ["saved", "saved_for_test"].includes(summary.state);
  const hasResults = generationDone || (session?.groups || []).some(group => Boolean(group.rule))
    || ["generation_partial", "generation_failed"].includes(summary.state);
  const running = summary.state === "generation_running";
  const states = !session ? [1, 0, 0] : running ? [2, 1, 0] : [2, hasResults ? 2 : 1,
    saved ? 2 : hasResults || session.rules_locked || stage === "validation" ? 1 : 0];
  return labels.map((label, index) => ({ label, status: index === 1 && ["generation_partial", "generation_failed"].includes(summary.state)
    ? english ? "Finished; review needed" : "종료 / 확인 필요" : statuses[states[index]], state: states[index], current: states[index] === 1 }));
}

export function parserWorkflowBlocker(item, session, english = false) {
  const title = BLOCKERS[item?.code] || ["확인이 필요한 항목", "Item needs review"];
  const action = item?.action && Object.hasOwn(ACTIONS, item.action.kind) ? item.action : { kind: "refresh" };
  const groupId = item?.group_id || action.group_id, caseId = item?.case_id || action.case_id;
  const group = session?.groups?.find(row => row.group_id === groupId), sample = session?.cases?.find(row => row.case_id === caseId && row.heldout_hidden !== true);
  return { title: title[english ? 1 : 0], action, actionLabel: ACTIONS[action.kind][english ? 1 : 0], count: safeCount(item?.count),
    groupName: group?.name || null, caseName: sample?.case_name || null, field: typeof item?.field === "string" ? item.field : null };
}

const FAILURES = {
  parser_bundle_regression_failed: ["새 파서가 다른 로그의 추출 결과와 충돌해 이 초안을 채택하지 않았습니다.", "The new parser conflicted with extraction for other logs, so this draft was not accepted."],
  parser_group_not_qualified: ["이 그룹의 자동 검사가 아직 완료되지 않았습니다.", "Automatic checks for this group are not complete."],
  parser_match_conditions_contradictory: ["한 로그에서 동시에 만족할 수 없는 시작 조건입니다.", "These starting conditions cannot all match the same log."],
  parser_prefix_mismatch: ["시작 문자열이 일부 로그와 일치하지 않습니다.", "The starting text does not match some logs."],
  parser_marker_missing: ["추출에 필요한 시작 또는 종료 표식이 없습니다.", "Required extraction markers were not found."],
  parser_rule_not_matched: ["규칙의 적용 조건이 일부 로그와 맞지 않습니다.", "The rule conditions do not match some logs."],
  parser_authoring_not_qualified: ["추출한 내용을 지정한 HTTP 형식으로 인식하지 못했습니다.", "The extracted content does not qualify for the declared HTTP format."],
  parser_request_not_qualified: ["찾은 요청 구간에서 HTTP 구조나 본문을 인식하지 못했습니다.", "The selected request segment was not recognized as HTTP or body content."],
};

export function parserGenerationFailure(session, groupId, english = false) {
  const language = english ? 1 : 0;
  const record = session?.group_attempts?.find(row => row.group_id === groupId), attempt = record?.attempts?.at(-1);
  const inputLimit = attempt?.code === "parser_workbench_context_limit"
    && attempt.stage === "input_budget" && attempt.operation === "model_input_budget";
  const conflictingMatch = attempt?.code === "parser_match_conditions_contradictory"
    || attempt?.issues?.some(row => row.type === "parser_match_conditions_contradictory");
  const bundleConflict = attempt?.code === "parser_bundle_regression_failed"
    || attempt?.issues?.some(row => row.type === "parser_bundle_regression_failed");
  const httpIssues = parserHttpGenerationIssues(attempt?.code, attempt?.issues);
  const issue = attempt?.issues?.find(row => Object.hasOwn(FAILURES, row?.type));
  const blocker = session?.workflow_summary?.blockers?.find(row => row.code === "generation_failed" && (row.group_id === groupId || !row.group_id));
  const failureKinds = blocker?.failure_kinds || (blocker?.failure_kind ? [blocker.failure_kind] : []);
  const kinds = { matching: ["입력과 형식 식별 조건이 맞지 않습니다.", "Matching conditions do not fit the inputs."], extraction: ["선택한 요청 구간을 추출하지 못했습니다.", "The request segment could not be extracted."], recognition: ["추출 구간의 HTTP 구조나 본문을 인식하지 못했습니다.", "HTTP or body content could not be recognized in the extracted segment."], source: ["추출값의 원문 위치를 확인하지 못했습니다.", "Extraction source positions could not be verified."], model_output: ["모델이 사용할 수 있는 형식의 파서를 반환하지 못했습니다.", "The model did not return a usable parser definition."], call_budget: ["이 작업의 모델 호출 한도에 도달했습니다.", "This job reached its model call limit."], execution: ["모델 연결이나 사용 권한 문제로 작업을 끝내지 못했습니다.", "The model job failed because of connection or authorization settings."] };
  const stopReason = record?.stop_reason || blocker?.stop_reason;
  const stopped = stopReason === "shared_repair_budget_exhausted" || stopReason === "call_limit";
  const stoppedAction = stopped ? english
    ? "The shared correction budget was exhausted. A separate retry keeps the successful groups."
    : "이번 작업의 교정 기회를 모두 사용했습니다. 성공한 그룹을 보존하고 이 그룹만 다시 요청할 수 있습니다."
    : null;
  const group = session?.groups?.find(row => row.group_id === groupId);
  const failedCaseIds = [...new Set(attempt?.failed_sample_ids || [])].filter(id => group?.case_ids?.includes(id));
  const classified = [...new Set(failureKinds)].filter(kind => Object.hasOwn(kinds, kind));
  const reason = inputLimit ? english ? "The inputs exceeded the model context limit. No model call was made."
    : "입력이 모델의 처리 한도를 초과했습니다. 모델 호출은 실행하지 않았습니다."
    : conflictingMatch ? FAILURES.parser_match_conditions_contradictory[english ? 1 : 0]
    : bundleConflict ? FAILURES.parser_bundle_regression_failed[english ? 1 : 0]
    : httpIssues.length ? httpIssues.map(issue => issue.message[language]).join(" ")
    : classified.length ? classified.map(kind => kinds[kind][english ? 1 : 0]).join(" ") : issue ? FAILURES[issue.type][english ? 1 : 0]
    : english ? "The model request or rule validation did not complete. Inspect the recorded stage before trying again." : "모델 실행이나 규칙 검사를 완료하지 못했습니다. 기록된 실패 단계를 먼저 확인하세요.";
  return { reason, next: inputLimit
    ? english ? "Split the group into smaller groups or choose a model with a larger input limit. Successful groups are preserved."
      : "그룹을 더 작게 나누거나 입력 한도가 큰 모델을 선택하세요. 성공한 그룹은 보존됩니다."
    : bundleConflict ? english ? "Review the affected logs and refine this group's matching or extraction before checking again."
      : "영향받은 로그를 확인하고 이 그룹의 적용 조건이나 추출 구간을 수정한 뒤 다시 검사하세요."
    : conflictingMatch ? english ? "Correct the matching conditions so that they can select the logs in this group. Successful groups are preserved."
      : "이 그룹의 로그를 선택할 수 있도록 식별 조건을 수정하세요. 성공한 그룹은 보존됩니다."
    : httpIssues.length ? [...httpIssues.map(issue => issue.action[language]), stoppedAction].filter(Boolean).join(" ")
    : stoppedAction ? stoppedAction
    : classified.includes("execution") ? english ? "Review the selected model profile's connection, permissions and validation state before retrying." : "선택한 모델 프로필의 연결, 권한과 검증 상태를 확인한 뒤 다시 요청하세요."
    : classified.includes("model_output") ? english ? "Inspect output-format diagnostics, then regenerate only this group if needed. Successful groups are preserved." : "기술 기록에서 출력 형식 문제를 확인한 뒤 필요하면 이 그룹만 다시 생성하세요. 성공한 그룹은 보존됩니다."
    : english ? "Compare the failed samples. Split different structures or correct the matching/extraction conditions." : "실패 로그를 비교하세요. 모양이 다르면 그룹을 나누고, 같다면 적용 조건이나 추출 방식을 수정하세요.",
    attempt, record, failedCaseIds, sampleCount: group?.case_ids?.length || null };
}
