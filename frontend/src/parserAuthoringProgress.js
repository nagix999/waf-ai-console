// Fixed-code presentation only. Raw logs, parser expressions and model text
// never belong in a live progress record.
const ACTIVE = new Set(["pending", "running", "processing"]);
const TERMINAL = new Set(["completed", "failed", "canceled"]);
const PHASES = new Set(["pending", "generating", "checking", "correcting", "regrouping", "regenerating", "rechecking", "completed", "partial", "failed"]);
const IDENTIFIER = /^[a-zA-Z0-9_-]{1,36}$/;
const MATCH = new Set(["matched", "not_matched", "error", "unknown"]);
const EXTRACTION = new Set(["success", "failed", "error", "unknown"]);
const RECOGNITION = new Set(["qualified", "failed", "error", "unknown"]);
const STATUS = new Set(["pending", "checking", "passed", "failed"]);
const CODE_WORDS = {
  parser_match_conditions_contradictory: ["한 로그에서 동시에 만족할 수 없는 시작 조건입니다.", "These starting conditions cannot all match the same log."],
  parser_rule_not_matched: ["적용 조건이 로그와 맞지 않습니다.", "The matching conditions do not fit this log."],
  parser_prefix_mismatch: ["시작 문자열이 원문과 다릅니다.", "The starting text differs from the source."],
  parser_match_condition_failed: ["적용 조건을 확인하지 못했습니다.", "The matching condition could not be verified."],
  parser_json_invalid: ["선택한 구간을 JSON으로 읽을 수 없습니다.", "The selected capture cannot be read as JSON."],
  parser_json_duplicate_keys: ["JSON에 같은 이름의 키가 반복됩니다.", "The JSON contains duplicate keys."],
  parser_json_limit: ["JSON을 읽는 크기 또는 깊이 한도를 넘었습니다.", "The JSON inspection size or depth limit was reached."],
  parser_json_pointer_missing: ["지정한 JSON 경로를 찾지 못했습니다.", "The configured JSON path was not found."],
  parser_json_string_missing: ["지정한 JSON 문자열 필드가 없습니다.", "The configured JSON string field was not found."],
  parser_json_value_mismatch: ["JSON 값이 적용 조건과 다릅니다.", "The JSON value differs from the matching condition."],
  parser_marker_missing: ["추출에 필요한 시작 또는 끝 표시가 없습니다.", "A required extraction marker was not found."],
  parser_marker_ambiguous: ["추출할 시작 또는 끝 표시를 하나로 정하지 못했습니다.", "The extraction markers are ambiguous."],
  parser_regex_no_match: ["정규식 조건과 맞는 구간이 없습니다.", "No capture matches the regular expression."],
  parser_regex_invalid: ["정규식 문법을 확인해야 합니다.", "The regular expression syntax needs correction."],
  parser_regex_unavailable: ["정규식 검사 기능을 사용할 수 없습니다.", "Regular expression inspection is unavailable."],
  parser_regex_capture_invalid: ["정규식의 추출 구간 설정이 올바르지 않습니다.", "The regular expression capture selection is invalid."],
  parser_regex_match_capture_forbidden: ["식별용 정규식에 추출 구간이 포함되어 있습니다.", "The matching expression contains a disallowed capture group."],
  parser_regex_ambiguous: ["정규식과 맞는 구간이 여러 개입니다.", "The regular expression matches multiple captures."],
  parser_regex_empty_capture: ["정규식이 빈 구간을 추출했습니다.", "The regular expression selected an empty capture."],
  parser_extraction_empty: ["추출한 구간이 비어 있습니다.", "The extracted capture is empty."],
  parser_extraction_not_string: ["지정한 위치에서 문자열을 추출하지 못했습니다.", "No string could be extracted at the configured location."],
  parser_request_not_qualified: ["추출한 내용을 지정한 요청 구조로 읽지 못했습니다.", "The capture does not qualify for the declared request structure."],
  parser_source_mapping_invalid: ["추출값의 원문 위치를 확인하지 못했습니다.", "The extracted value could not be linked to its source."],
  parser_source_invalid: ["원문 연결을 확인하지 못했습니다.", "The source linkage could not be verified."],
  parser_source_encoding_invalid: ["원문의 문자 위치를 안전하게 확인하지 못했습니다.", "The source character positions could not be verified safely."],
  parser_rule_source_limit: ["검사할 원문 크기 한도를 넘었습니다.", "The source exceeded the inspection size limit."],
  parser_rule_bundle_invalid: ["규칙 구성이 올바르지 않습니다.", "The rule configuration is invalid."],
  parser_rule_time_limit: ["규칙 검사 시간 한도를 넘었습니다.", "The rule inspection time limit was reached."],
  parser_terminal_marker_missing: ["지정한 끝 표시를 찾지 못했습니다.", "The configured end marker was not found."],
  parser_capture_layout_unrecognized: ["설정한 구분 표기로 HTTP 구조를 나누지 못했습니다.", "The configured separators did not establish HTTP structure."],
  parser_capture_layout_ambiguous: ["구분 표기와 요청 값의 경계를 구별하지 못했습니다.", "Separator notation could not be distinguished from request values."],
  parser_capture_layout_limit: ["구분 표기를 확인하는 처리 한도를 넘었습니다.", "The separator inspection limit was reached."],
  parser_framing_capture_unsupported: ["이 추출 방식에서는 선택한 장비 표시를 처리할 수 없습니다.", "This extraction method cannot process the selected device notation."],
  parser_separator_structure_unconfirmed: ["구분 표기에서 요청 구조를 확인하지 못했습니다.", "The separator notation did not establish request structure."],
};
const DIAGNOSTIC_CODES = new Set(["ok", "pending", "checking", "unrecorded_error", "parser_rule_qualified", ...Object.keys(CODE_WORDS)]);
const WARNING_CODES = new Set(["request_protocol_not_recognized", "headers_terminator_missing",
  "request_line_not_recognized", "request_target_not_recognized", "escaped_line_endings_not_decoded",
  "header_line_not_recognized", "capture_serialization_unverified", "capture_line_endings_ambiguous",
  "capture_extracted_not_wire_format", "capture_http_partial", "capture_body_only", "capture_inspection_limit"]);
const number = value => Number.isSafeInteger(value) && value >= 0 && value <= 1_000_000 ? value : null;
const identifier = value => typeof value === "string" && IDENTIFIER.test(value);

export const PARSER_AUTO_REGROUP_LIMITS = Object.freeze({ rounds: 1, newGroups: 5, additionalCalls: 8 });

export function safeParserAuthoringProgress(value, cases = []) {
  if (value?.schema_version !== "parser-authoring-progress-v1" || !PHASES.has(value.phase)
    || number(value.sequence) === null) return null;
  const counters = Object.fromEntries(["checked", "total", "passed", "failed"].map(key => [key, number(value[key])]));
  if (Object.values(counters).some(count => count === null) || counters.total > 100
    || counters.checked > counters.total || counters.passed + counters.failed !== counters.checked) return null;
  const known = new Set((Array.isArray(cases) ? cases : []).filter(item => item.role === "authoring" && item.heldout_hidden !== true).map(item => item.case_id));
  if (counters.total > known.size) return null;
  const seen = new Set(), checkedCases = [];
  for (const item of (Array.isArray(value.cases) ? value.cases : []).slice(0, 100)) {
    if (!identifier(item?.case_id) || !known.has(item.case_id) || seen.has(item.case_id) || !STATUS.has(item.status)) continue;
    if (item.status === "passed" && (item.match_status !== "matched" || item.extraction_status !== "success"
      || item.recognition_status !== "qualified" || item.source_valid !== true)) return null;
    seen.add(item.case_id);
    const diagnostics = Object.fromEntries(["code", "match_code", "extraction_code", "recognition_code"]
      .filter(key => Object.hasOwn(item, key)).map(key => [key, DIAGNOSTIC_CODES.has(item[key]) ? item[key] : "unrecorded_error"]));
    if (Array.isArray(item.warning_codes)) diagnostics.warning_codes = [...new Set(item.warning_codes.slice(0, 12).filter(code => WARNING_CODES.has(code)))];
    checkedCases.push({ case_id: item.case_id, status: item.status,
      match_status: MATCH.has(item.match_status) ? item.match_status : "unknown",
      extraction_status: EXTRACTION.has(item.extraction_status) ? item.extraction_status : "unknown",
      recognition_status: RECOGNITION.has(item.recognition_status) ? item.recognition_status : "unknown",
      source_valid: item.source_valid === true, ...diagnostics });
  }
  return { schema_version: value.schema_version, sequence: value.sequence, phase: value.phase, ...counters,
    ...(["code", "model"].includes(value.proposal_source) ? { proposal_source: value.proposal_source } : {}),
    ...(identifier(value.group_id) ? { group_id: value.group_id } : {}),
    ...Object.fromEntries(["group_index", "group_total", "attempt", "regrouped_group_count", "remaining_call_budget"]
      .filter(key => number(value[key]) !== null).map(key => [key, value[key]])), cases: checkedCases };
}

export function currentParserAuthoringProgress(session) {
  for (const job of session?.jobs || []) {
    if (job.kind !== "rule_generation" || job.workbench_id && job.workbench_id !== session.id) continue;
    if (job.summary?.progress_revision !== undefined && job.summary.progress_revision !== session.revision) continue;
    if (ACTIVE.has(job.status) && job.session_revision !== session.revision) continue;
    // The backend exposes a terminal snapshot only while it belongs to the
    // applied revision. Never resurrect a result from an unrelated old job.
    if (!ACTIVE.has(job.status) && (!TERMINAL.has(job.status)
      || job.session_revision !== session.revision && job.summary?.applied_revision !== session.revision
        && job.summary?.progress_revision !== session.revision)) continue;
    const progress = safeParserAuthoringProgress(job.summary?.progress, session.cases);
    if (progress) return { ...progress, job_id: job.id, running: ACTIVE.has(job.status) };
  }
  return null;
}

export function mergeParserLiveJobs(session, incomingJobs) {
  if (!session || !Array.isArray(incomingJobs)) return session;
  const previous = new Map((session.jobs || []).map(job => [job.id, job]));
  const updates = new Map();
  for (const incoming of incomingJobs) {
    if (!identifier(incoming?.id) || incoming.workbench_id && incoming.workbench_id !== session.id
      || incoming.session_revision !== session.revision) continue;
    const prior = previous.get(incoming.id);
    if (!prior && incoming.workbench_id !== session.id) continue;
    if (prior && TERMINAL.has(prior.status) && ACTIVE.has(incoming.status)) continue;
    const oldProgress = prior?.summary?.progress, nextProgress = incoming.summary?.progress;
    const progress = number(oldProgress?.sequence) !== null && (number(nextProgress?.sequence) === null
      || nextProgress.sequence < oldProgress.sequence) ? oldProgress : nextProgress;
    updates.set(incoming.id, { ...prior, ...incoming,
      summary: { ...prior?.summary, ...incoming.summary, ...(progress ? { progress } : {}) } });
  }
  if (!updates.size) return session;
  const jobs = (session.jobs || []).map(job => updates.get(job.id) || job);
  for (const [id, job] of updates) if (!previous.has(id)) jobs.unshift(job);
  // Preserve the exact source/group references and revision. Progress reads
  // must not replace a workspace, discard edits or reset its selected log.
  return { ...session, jobs };
}

export function parserJobsStillRunning(jobs, sessionId, revision) {
  return (Array.isArray(jobs) ? jobs : []).some(job => ACTIVE.has(job?.status)
    && job.session_revision === revision && (!job.workbench_id || job.workbench_id === sessionId));
}

export function parserAuthoringPhaseLabel(phase, english = false, proposalSource) {
  if (proposalSource === "code" && ["generating", "checking", "rechecking"].includes(phase)) {
    return english ? "Inspecting a code-generated rule" : "코드로 만든 규칙 검사 중";
  }
  const words = {
    pending: ["생성 대기", "Waiting to generate"], generating: ["규칙 생성 중", "Generating rules"],
    checking: ["로그에 규칙 적용 중", "Applying rules to logs"], correcting: ["규칙 교정 중", "Correcting rules"],
    regrouping: ["실패한 로그 자동 분리 중", "Automatically regrouping failed logs"],
    regenerating: ["분리한 그룹의 규칙 생성 중", "Generating rules for split groups"],
    rechecking: ["분리 후 규칙 적용 중", "Checking rules after regrouping"],
    completed: ["생성 검사 완료", "Authoring checks complete"], partial: ["생성 검사 일부 완료", "Some authoring checks need attention"],
    failed: ["생성 검사 중단", "Authoring checks stopped"],
  };
  return (words[phase] || ["진행 정보 확인 중", "Checking progress"])[english ? 1 : 0];
}

export function parserAuthoringAttemptLabel(progress, english = false) {
  if (progress?.proposal_source === "code") return english ? "Code draft" : "코드 초안";
  if (number(progress?.attempt) > 0) return progress.proposal_source === "model"
    ? english ? `Model attempt ${progress.attempt}` : `모델 시도 ${progress.attempt}`
    : english ? `Attempt ${progress.attempt}` : `시도 ${progress.attempt}`;
  return null;
}

export function parserAuthoringCaseReasons(item, english = false) {
  if (item?.status !== "failed") return [];
  const words = value => value?.[english ? 1 : 0];
  const messages = [], seen = new Set();
  const firstFailure = ["not_matched", "error"].includes(item.match_status) ? "match"
    : ["failed", "error"].includes(item.extraction_status) ? "extraction"
      : ["failed", "error"].includes(item.recognition_status) ? "recognition" : "source";
  const stageCode = stage => item[`${stage}_code`] || (firstFailure === stage ? item.code : undefined);
  const add = (stage, message) => {
    if (!message || seen.has(message)) return;
    seen.add(message); messages.push(`${stage}: ${message}`);
  };
  if (["not_matched", "error"].includes(item.match_status)) {
    add(english ? "Matching" : "식별", words(CODE_WORDS[stageCode("match")]));
  }
  if (["failed", "error"].includes(item.extraction_status)) {
    add(english ? "Extraction" : "추출", words(CODE_WORDS[stageCode("extraction")]));
  }
  if (["failed", "error"].includes(item.recognition_status)) {
    const warnings = new Set(Array.isArray(item.warning_codes) ? item.warning_codes : []);
    const message = warnings.has("escaped_line_endings_not_decoded")
      ? english ? "Stored newline notation was not interpreted." : "문자로 저장된 줄바꿈을 해석하지 못했습니다."
      : warnings.has("request_line_not_recognized")
        ? english ? "The HTTP request line was not found." : "HTTP 요청 시작 줄을 찾지 못했습니다."
        : warnings.has("request_protocol_not_recognized") && warnings.has("headers_terminator_missing")
          ? english ? "The HTTP version and header boundary were not recognized." : "HTTP 버전과 헤더 경계를 읽지 못했습니다."
          : warnings.has("request_protocol_not_recognized")
            ? english ? "The HTTP version was not recognized." : "HTTP 버전을 읽지 못했습니다."
            : warnings.has("headers_terminator_missing")
              ? english ? "The boundary between headers and body was not found." : "헤더와 본문의 경계를 찾지 못했습니다."
              : words(CODE_WORDS[stageCode("recognition")]);
    add(english ? "Structure" : "구조", message);
  }
  if (!messages.length && item.source_valid === false && item.code?.startsWith("parser_source_")) {
    add(english ? "Source" : "원문", words(CODE_WORDS[item.code]));
  }
  return messages.length ? messages : [english ? "A detailed failure reason was not recorded." : "자세한 실패 이유가 기록되지 않았습니다."];
}

export function parserAutomaticStopLabel(code, english = false) {
  const words = {
    replacement_requires_review: ["기존 규칙을 교체할 그룹을 확인해야 합니다.", "Review which group should replace the existing rule."],
    no_structural_change: ["나눌 구조 차이를 찾지 못해 원래 그룹을 유지했습니다.", "No structural difference was found, so the original group was retained."],
    group_limit: ["그룹 수 한도에 도달했습니다.", "The group limit was reached."],
    rule_limit: ["저장할 수 있는 파서 규칙 수 한도에 도달했습니다.", "The saved parser rule limit was reached."],
    invalid_regroup_proposal: ["재분류 결과가 로그 배정 조건을 충족하지 못했습니다.", "The regrouping proposal did not satisfy the log partition requirements."],
    regroup_request_failed: ["자동 분리 요청을 완료하지 못했습니다.", "The automatic regrouping request did not complete."],
    input_budget: ["모델 입력 한도를 넘어 자동 분리를 진행하지 못했습니다.", "The model input limit prevented automatic regrouping."],
    context_budget: ["입력이 모델의 처리 한도를 넘어 원래 그룹을 유지했습니다.", "The inputs exceeded the model context limit, so the original group was retained."],
    regroup_interrupted: ["자동 분리가 중단되어 저장된 그룹을 유지했습니다.", "Automatic regrouping was interrupted; saved groups were retained."],
  };
  return (Object.hasOwn(words, code) ? words[code]
    : ["자동 분리를 완료하지 못했습니다. 기술 기록을 확인하세요.", "Automatic regrouping did not complete. Inspect the technical record."])[english ? 1 : 0];
}

export function parserGenerationFinished(session, pending) {
  const job = (session.jobs || []).find(item => item.id === pending.jobId);
  const appliedCurrentJob = job && ["completed", "failed"].includes(job.status)
    && job.workbench_id === session.id && job.summary?.applied_revision === session.revision;
  const lineage = session.automatic_regrouping?.job_id === pending.jobId && Array.isArray(session.automatic_regrouping.lineage)
    ? session.automatic_regrouping.lineage : [];
  const childGroups = new Set(lineage.flatMap(item => Array.isArray(item.child_group_ids) ? item.child_group_ids : []));
  return (session.groups || []).some(group => {
    const attempt = session.group_attempts?.find(item => item.group_id === group.group_id);
    const wasRequested = pending.groupIds.includes(group.group_id);
    const isChild = childGroups.has(group.group_id);
    // History is capped at 30 entries. A fresh code-only result can therefore
    // replace its last entry without increasing the array length or reserving
    // a model call. Its applied job revision, never a historical source label,
    // establishes that it belongs to this request.
    const latest = attempt?.attempts?.at(-1);
    const appliedCodeDraft = appliedCurrentJob && attempt?.proposal_source === "code"
      && latest?.operation === "code_http_draft" && latest?.code === "ok";
    return group.rule && group.generation_status !== "failed" && attempt?.status !== "failed"
      && (wasRequested && ((attempt?.attempts?.length || 0) > (pending.priorAttempts[group.group_id] || 0) || appliedCodeDraft)
        || isChild && job && TERMINAL.has(job.status));
  });
}
