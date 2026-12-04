// Pure presentation helpers. Never execute an LLM proposal or a regular expression.
export const WORKBENCH_FIELDS = ["method", "uri", "protocol", "headers", "query", "body"];
export const parserSessionBusy = session => (session?.jobs || []).some(job => ["pending", "running", "processing"].includes(job.status));

export function parserWorkbenchModel(session, profiles, selectedId) {
  if (!session) return null;
  const latest = (session.jobs || []).filter(job => job.profile_id
    && (!job.workbench_id || job.workbench_id === session.id))
    .sort((left, right) => (right.session_revision ?? 0) - (left.session_revision ?? 0)
      || (right.created_at || "").localeCompare(left.created_at || "")
      || (right.id || "").localeCompare(left.id || ""))[0];
  const profileId = selectedId || latest?.profile_id;
  return profiles.find(profile => profile.id === profileId) || null;
}

export const PARSER_HTTP_GENERATION_ISSUES = {
  parser_http_match_too_broad: {
    message: ["식별 조건이 너무 넓어 예상한 HTTP 구조가 없는 로그도 선택했습니다.", "The matching conditions are too broad and selected a log without the expected HTTP structure."],
    action: ["이 그룹에 공통인 요청 구조를 확인하고 식별 조건을 좁히세요.", "Check the request structure shared by this group and narrow the matching conditions."],
  },
  parser_http_observed_fields_mismatch: {
    message: ["원문에 있는 HTTP 필드 일부를 빠뜨렸거나 다르게 읽었습니다.", "The parser missed or misread some HTTP fields present in the source."],
    action: ["원문과 추출값을 비교하고 추출 구간이나 구분 표기를 확인하세요.", "Compare the extracted values with the source and check the capture region or separator notation."],
  },
};

export function parserHttpGenerationIssues(code, issues) {
  const codes = new Set([code, ...(Array.isArray(issues) ? issues.map(issue => issue?.type) : [])]);
  return [...codes].filter(value => typeof value === "string" && Object.hasOwn(PARSER_HTTP_GENERATION_ISSUES, value))
    .map(value => PARSER_HTTP_GENERATION_ISSUES[value]);
}

export function codepointSegments(raw, spans = []) {
  const points = Array.from(typeof raw === "string" ? raw : "");
  const ranges = spans.filter(span => Number.isInteger(span?.start) && Number.isInteger(span?.end)
    && span.start >= 0 && span.end > span.start && span.end <= points.length)
    .map(span => ({ start: span.start, end: span.end })).sort((a, b) => a.start - b.start);
  const merged = [];
  for (const span of ranges) {
    const last = merged.at(-1);
    if (last && span.start <= last.end) last.end = Math.max(last.end, span.end);
    else merged.push({ ...span });
  }
  const result = []; let cursor = 0;
  for (const span of merged) {
    if (cursor < span.start) result.push({ text: points.slice(cursor, span.start).join(""), highlighted: false });
    result.push({ text: points.slice(span.start, span.end).join(""), highlighted: true }); cursor = span.end;
  }
  if (cursor < points.length) result.push({ text: points.slice(cursor).join(""), highlighted: false });
  return result;
}

export function expectationDraft(record = {}, { allowUncollected = false } = {}) {
  return Object.fromEntries(WORKBENCH_FIELDS.map(field => {
    const value = record[field];
    return [field, { state: ["present", "absent", "unknown", ...(allowUncollected ? ["uncollected"] : [])].includes(value?.state) ? value.state : "unknown",
      text: value?.state === "present" ? typeof value.value === "string" ? value.value : JSON.stringify(value.value, null, 2) : "" }];
  }));
}

export function parserFieldValue(parsed, field) {
  const value = parsed?.[field];
  if (!["headers", "query"].includes(field)) return value;
  if (value === undefined || value === null) return value;
  if (Array.isArray(value)) return value.map(pair => Array.isArray(pair) ? { name: String(pair[0]), value: String(pair[1]) } : pair);
  if (typeof value === "object") return Object.entries(value).flatMap(([name, values]) => (Array.isArray(values) ? values : [values]).map(item => ({ name, value: String(item) })));
  return value;
}

export function parserValueText(value, field) {
  if (value === undefined) return "—";
  if (["headers", "query"].includes(field) && Array.isArray(value)) return value.map(pair => `${pair.name}: ${pair.value}`).join("\n");
  return typeof value === "string" ? value : JSON.stringify(value);
}

export function verifiedParserSpans(item, field) {
  const comparison = item?.comparisons?.find(value => value.field === field);
  if (comparison) return comparison.source_spans || [];
  if (item?.valid_source_spans !== true) return [];
  const key = field === "uri" ? "request_target" : field;
  const spans = item?.candidate?.raw_source_spans?.[key];
  if (!Array.isArray(spans)) return [];
  return spans.map(span => Array.isArray(span) ? { start: span[0], end: span[1] } : span);
}

export function expectationPayload(draft, { allowUncollected = false } = {}) {
  return Object.fromEntries(WORKBENCH_FIELDS.map(field => {
    const input = draft[field];
    if (!["present", "absent", "unknown", ...(allowUncollected && field !== "body" ? ["uncollected"] : [])].includes(input?.state)) throw new Error("invalid_parser_expectation");
    if (input.state !== "present") return [field, { state: input.state }];
    let value = input.text;
    if (field === "headers" || field === "query") {
      try { value = JSON.parse(input.text); } catch { throw new Error("invalid_parser_pair_list"); }
      if (!Array.isArray(value) || value.some(pair => !pair || typeof pair !== "object"
        || Array.isArray(pair) || typeof pair.name !== "string" || typeof pair.value !== "string"
        || Object.keys(pair).some(key => !["name", "value"].includes(key)))) throw new Error("invalid_parser_pair_list");
    }
    return [field, { state: "present", value }];
  }));
}

export function casePriority(item) {
  if (item?.selection_status === "ambiguous" || item?.candidate?.selection?.status === "ambiguous") return 0;
  if (item?.candidate?.parse_status === "failed" || item?.parse_status === "failed") return 1;
  if (item?.changed_fields?.length || item?.changed) return 2;
  if (item?.representative) return 3;
  return 4;
}

export function parserWorkbenchError(error, english = false) {
  const code = error?.message || "";
  const messages = {
    invalid_parser_pair_list: ["헤더와 쿼리는 name/value 배열로 입력하세요.", "Enter headers and query as arrays of name/value pairs."],
    parser_workbench_groups_unconfirmed: ["로그 형식을 확인한 뒤 규칙을 생성하세요.", "Confirm the format groups before generating rules."],
    parser_workbench_baseline_engine_unsupported: ["이 파서는 벤더 규칙의 비교 기준으로 사용할 수 없습니다. 작업 설정에서 다른 기준 파서를 선택하세요.", "This parser cannot serve as the baseline for vendor rule work. Choose another baseline under Work settings."],
    parser_protocol_baseline_save_failed: ["공통 파서 v4를 등록하지 못했습니다. 다시 시도하세요.", "Could not register common parser v4. Try again."],
    parser_workbench_validation_required: ["현재 규칙으로 파싱 검증을 실행하세요.", "Validate the current rules first."],
    parser_workbench_authoring_review_required: ["선택한 그룹의 추출값을 원문에서 확인한 뒤 저장하세요.", "Review the extracted values for the selected groups in the source before saving."],
    parser_workbench_authoring_checks_failed: ["선택한 그룹에 파서 적용 또는 원문 연결 문제가 있습니다. 검사 결과를 확인하세요.", "A selected group has a parsing or source-linkage issue. Check the results."],
    parser_workbench_holdout_unavailable: ["이 작업에는 별도 검증 로그가 없습니다. 생성에 사용한 로그를 확인하고 테스트용으로 저장할 수 있습니다.", "This work has no separate validation logs. Review the authoring logs and save for testing."],
    parser_split_requires_distinct_families: ["제안용과 검증용으로 나눌 서로 다른 요청 사례가 부족합니다. 중복되지 않는 문항을 추가하세요.", "Not enough distinct request families for authoring and validation. Add cases that are not duplicates."],
    parser_source_membership_changed: ["선택한 테스트 문항이 변경되었습니다. 표본 목록을 다시 불러오세요.", "Selected test cases have changed. Reload the case list."],
    parser_rule_target_invalid: ["기준 버전의 같은 벤더 규칙을 선택하세요. 한 규칙은 한 번만 선택할 수 있습니다.", "Select a rule for the same vendor in the baseline version. Each rule can be selected only once."],
    parser_workbench_job_in_progress: ["모델 작업이 진행 중입니다. 완료한 뒤 변경하세요.", "A model job is in progress. Wait before making changes."],
    parser_internal_vllm_required: ["사용할 수 있는 내부 vLLM을 다시 선택하세요.", "Choose an available internal vLLM model."],
    parser_verified_profile_required: ["이 모델은 사용할 수 없습니다. 검증된 내부 모델을 다시 선택하세요.", "This model is unavailable. Choose a validated internal model."],
    parser_vllm_target_blocked: ["이 모델의 연결 대상이 허용되지 않습니다. 다른 검증된 내부 모델을 선택하세요.", "This model's connection is blocked. Choose a different validated internal model."],
    parser_profile_changed: ["모델 설정이 바뀌었습니다. 사용할 내부 모델을 다시 선택하세요.", "The model's configuration changed. Choose an internal model again."],
    parser_workbench_revision_conflict: ["다른 작업으로 내용이 바뀌었습니다. 다시 조회한 뒤 변경하세요.", "The work changed elsewhere. Refresh before editing."],
    parser_holdout_rules_locked: ["검증용 입력을 확인해 규칙이 고정됐습니다. 규칙을 바꾸려면 새 입력으로 작업을 만드세요.", "Rules are locked after opening validation inputs. Use fresh inputs to change rules."],
    parser_format_confirmation_required: ["수집 범위와 경계 처리를 원문과 대조해 확인하세요.", "Compare the source and confirm the collection scope and boundary handling."],
    parser_workbench_preview_required: ["수정한 규칙의 추출 미리보기를 먼저 실행하세요.", "Preview extraction with the edited rules first."],
    parser_uncollected_not_confirmed: ["해당 형식의 수집 범위를 먼저 확인하세요. 없는 필드를 미수집으로 단정할 수 없습니다.", "Confirm the collection scope first. A missing field does not prove it was not collected."],
    parser_generated_rules_required: ["미분류 입력과 규칙이 없는 형식을 정리한 뒤 검증하세요.", "Resolve unclassified inputs and formats without rules before validation."],
    parser_group_not_found: ["선택한 그룹이 없습니다. 새로고침한 뒤 다시 선택하세요.", "The selected group no longer exists. Refresh and select it again."],
    parser_generation_selection_empty: ["다시 제안할 형식을 선택하거나 현재 초안의 추출 결과를 확인하세요.", "Select a format to propose again, or review extraction with the current drafts."],
    parser_rule_selection_invalid: ["현재 작업에서 생성에 성공한 형식을 선택하세요.", "Choose successfully generated formats in this work."],
    parser_improvement_source_invalid: ["이전 작업을 다시 연 뒤 새 개선 작업을 시작하세요.", "Reopen the prior work, then start a new improvement."],
    parser_improvement_baseline_mismatch: ["개선 작업은 이전에 저장한 후보 또는 기존 비교 기준을 사용해야 합니다.", "An improvement must use the prior saved candidate or baseline."],
    parser_improvement_fresh_holdout_required: ["새 검증 표본이 부족합니다. 이전 작업에서 사용한 요청 사례와 겹치지 않는 문항을 추가하세요.", "Fresh validation samples are needed. Add request cases that do not overlap earlier work."],
    parser_improvement_history_limit: ["이전 작업의 연결 한도에 도달했습니다. 새 표본을 별도 작업에서 확인하세요.", "The improvement history limit was reached. Review fresh samples in separate work."],
  };
  // Fixed UI messages only: never display an upstream body or arbitrary exception.
  if (messages[code]) return messages[code][english ? 1 : 0];
  if (error?.status === 401) return english ? "Your session expired. Sign in again." : "로그인이 만료되었습니다. 다시 로그인하세요.";
  if (error?.status === 409) return english ? "The source or configuration changed. Refresh and review it again." : "입력이나 설정이 바뀌었습니다. 다시 조회하고 확인하세요.";
  return english ? "The request could not be completed. Refresh and check the selected inputs and model." : "작업을 처리하지 못했습니다. 다시 조회하고 선택한 입력과 모델을 확인하세요.";
}
