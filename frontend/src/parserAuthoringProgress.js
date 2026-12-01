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
    checkedCases.push({ case_id: item.case_id, status: item.status,
      match_status: MATCH.has(item.match_status) ? item.match_status : "unknown",
      extraction_status: EXTRACTION.has(item.extraction_status) ? item.extraction_status : "unknown",
      recognition_status: RECOGNITION.has(item.recognition_status) ? item.recognition_status : "unknown",
      source_valid: item.source_valid === true });
  }
  return { schema_version: value.schema_version, sequence: value.sequence, phase: value.phase, ...counters,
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

export function parserAuthoringPhaseLabel(phase, english = false) {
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

export function parserGenerationFinished(session, pending) {
  const job = (session.jobs || []).find(item => item.id === pending.jobId);
  const lineage = session.automatic_regrouping?.job_id === pending.jobId && Array.isArray(session.automatic_regrouping.lineage)
    ? session.automatic_regrouping.lineage : [];
  const childGroups = new Set(lineage.flatMap(item => Array.isArray(item.child_group_ids) ? item.child_group_ids : []));
  return (session.groups || []).some(group => {
    const attempt = session.group_attempts?.find(item => item.group_id === group.group_id);
    const wasRequested = pending.groupIds.includes(group.group_id);
    const isChild = childGroups.has(group.group_id);
    return group.rule && group.generation_status !== "failed" && attempt?.status !== "failed"
      && (wasRequested && (attempt?.attempts?.length || 0) > (pending.priorAttempts[group.group_id] || 0)
        || isChild && job && TERMINAL.has(job.status));
  });
}
