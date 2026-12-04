import assert from "node:assert/strict";
import test from "node:test";
import { createRequire } from "node:module";
import { fileURLToPath } from "node:url";
import { runInNewContext } from "node:vm";
import { buildSync } from "esbuild";
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { admitParserWorkbenchJob, safeParserAuthoringProgress, currentParserAuthoringProgress, mergeParserLiveJobs, parserJobsStillRunning,
  parserAuthoringPhaseLabel, parserGenerationFinished, PARSER_AUTO_REGROUP_LIMITS,
  parserAuthoringAttemptLabel, parserAuthoringCaseReasons, parserAutomaticStopLabel } from "./parserAuthoringProgress.js";

const record = (extra = {}) => ({ schema_version: "parser-authoring-progress-v1", sequence: 2,
  phase: "checking", group_id: "group-a", attempt: 1, total: 3, checked: 2, passed: 1, failed: 1,
  cases: [{ case_id: "case-a", status: "passed", match_status: "matched", extraction_status: "success", recognition_status: "qualified", source_valid: true },
    { case_id: "case-b", status: "failed", match_status: "not_matched", extraction_status: "success", recognition_status: "failed", source_valid: true }], ...extra });
const cases = [{ case_id: "case-a", role: "authoring", case_name: "첫 번째 로그" }, { case_id: "case-b", role: "authoring", case_name: "다른 구조의 로그" }, { case_id: "case-c", role: "authoring", case_name: "세 번째 로그" }, { case_id: "secret", role: "holdout", heldout_hidden: true }];
const session = (progress = record()) => ({ id: "work-a", revision: 5, groups: [{ group_id: "group-a", name: "JSON 로그" }], cases,
  jobs: [{ id: "job-a", workbench_id: "work-a", session_revision: 5, kind: "rule_generation", status: "running", summary: { progress } }] });

test("accepted parser jobs start polling without fetching another session first", () => {
  const value = { ...session(), jobs: [] };
  const job = { workbench_id: value.id, id: "job-next", session_revision: 6, kind: "format_discovery", status: "pending" };
  const updated = admitParserWorkbenchJob(value, job);
  assert.equal(updated.revision, 6);
  assert.equal(updated.groups, value.groups);
  assert.equal(updated.cases, value.cases);
  assert.equal(parserJobsStillRunning(updated.jobs, value.id, updated.revision), true);
  assert.equal(admitParserWorkbenchJob(value, { ...job, session_revision: 4 }), value);
  assert.equal(admitParserWorkbenchJob(value, { ...job, status: "completed" }), value);
});

test("live inspection only returns known authoring IDs and fixed fields", () => {
  const value = record({ raw_payload: "PRIVATE_PAYLOAD", rule: "PRIVATE_REGEX", cases: [...record().cases,
    { case_id: "secret", status: "failed" }, { case_id: "not-selected", status: "failed" },
    { ...record().cases[0], code: "PRIVATE_PROVIDER_TEXT" }] });
  const result = safeParserAuthoringProgress(value, cases);
  assert.equal(result.cases.length, 2);
  assert.doesNotMatch(JSON.stringify(result), /PRIVATE|secret|not-selected|code/);
});

test("inconsistent counters and unknown phases never produce a progress percentage", () => {
  for (const change of [{ checked: 4 }, { total: 101 }, { failed: 3 }, { sequence: -1 }, { phase: "PRIVATE_PHASE" }, { passed: 1.5 }]) {
    assert.equal(safeParserAuthoringProgress(record(change), cases), null);
  }
  const nextAttempt = safeParserAuthoringProgress(record({ sequence: 3, attempt: 2, checked: 0, passed: 0, failed: 0 }), cases);
  assert.equal(nextAttempt.checked, 0); assert.equal(nextAttempt.attempt, 2);
});

test("live job merges preserve source, groups, revision and edits by reference", () => {
  const value = session(), groupReference = value.groups, caseReference = value.cases;
  const next = mergeParserLiveJobs(value, [{ ...value.jobs[0], summary: { progress: record({ sequence: 3, checked: 3, passed: 2 }) } }]);
  assert.equal(next.cases, caseReference); assert.equal(next.groups, groupReference); assert.equal(next.revision, 5);
  assert.equal(next.jobs[0].summary.progress.sequence, 3); assert.equal(value.jobs[0].summary.progress.sequence, 2);
});

test("stale and unrelated progress cannot replace a newer current workspace", () => {
  const value = session();
  for (const update of [{ ...value.jobs[0], workbench_id: "other" }, { ...value.jobs[0], session_revision: 4 },
    { ...value.jobs[0], id: "unknown-job", workbench_id: undefined }]) assert.equal(mergeParserLiveJobs(value, [update]), value);
  const next = mergeParserLiveJobs(value, [{ ...value.jobs[0], summary: { progress: record({ sequence: 1, checked: 1, failed: 0 }) } }]);
  assert.equal(next.jobs[0].summary.progress.sequence, 2);
  const terminal = { ...value, jobs: [{ ...value.jobs[0], status: "completed" }] };
  assert.equal(mergeParserLiveJobs(terminal, value.jobs), terminal);
});

test("only a terminal snapshot applied to the current revision remains visible", () => {
  const value = session();
  assert.equal(currentParserAuthoringProgress(value).phase, "checking");
  assert.equal(currentParserAuthoringProgress({ ...value, revision: 6 }), null);
  const terminal = { ...value, revision: 6, jobs: [{ ...value.jobs[0], status: "completed", summary: { applied_revision: 6, progress: record({ phase: "completed" }) } }] };
  assert.equal(currentParserAuthoringProgress(terminal).phase, "completed");
  assert.equal(currentParserAuthoringProgress({ ...terminal, revision: 7 }), null);
  assert.match(parserAuthoringPhaseLabel("completed"), /생성 검사 완료/);
  assert.doesNotMatch(parserAuthoringPhaseLabel("completed"), /검증 통과|운영/);
});

test("failed jobs without an applied revision retain their frozen-revision inspection results", () => {
  const value = session();
  value.jobs[0] = { ...value.jobs[0], status: "failed", summary: { progress_revision: 5, progress: record({ phase: "failed" }) } };
  assert.equal(currentParserAuthoringProgress(value).phase, "failed");
  assert.equal(currentParserAuthoringProgress({ ...value, revision: 6 }), null);
  value.jobs[0].summary.progress_revision = 4;
  assert.equal(currentParserAuthoringProgress(value), null);
});

test("a historical running job cannot keep a completed current job polling forever", () => {
  const jobs = [{ status: "running", workbench_id: "work-a", session_revision: 4 },
    { status: "running", workbench_id: "other", session_revision: 5 },
    { status: "completed", workbench_id: "work-a", session_revision: 5 }];
  assert.equal(parserJobsStillRunning(jobs, "work-a", 5), false);
  assert.equal(parserJobsStillRunning([...jobs, { status: "processing", workbench_id: "work-a", session_revision: 5 }], "work-a", 5), true);
});

test("a passed row requires successful identification, extraction, recognition and verified source", () => {
  for (const amendment of [{ source_valid: false }, { match_status: "not_matched" }, { extraction_status: "failed" }, { recognition_status: "unknown" }]) {
    assert.equal(safeParserAuthoringProgress(record({ cases: [{ ...record().cases[0], ...amendment }] }), cases), null);
  }
  assert.equal(safeParserAuthoringProgress(record({ checked: 3 }), cases), null);
});

test("automatic regrouping limits are explicit and finite", () => {
  assert.deepEqual(PARSER_AUTO_REGROUP_LIMITS, { rounds: 2, newGroups: 5, additionalCalls: 16 });
  assert.equal(Object.isFrozen(PARSER_AUTO_REGROUP_LIMITS), true);
});

test("completed automatic children can resume extraction after their parent is replaced", () => {
  const value = session();
  value.jobs[0].status = "completed";
  value.groups = [{ group_id: "child", auto_regroup_parent_id: "parent", rule: {}, generation_status: "generated" }];
  value.automatic_regrouping = { job_id: "job-a", lineage: [{ parent_group_id: "parent", child_group_ids: ["child"] }] };
  const pending = { jobId: "job-a", groupIds: ["parent"], priorAttempts: {} };
  assert.equal(parserGenerationFinished(value, pending), true);
  value.groups[0].generation_status = "failed";
  assert.equal(parserGenerationFinished(value, pending), false);
  value.groups[0].generation_status = "generated";
  value.automatic_regrouping.job_id = "old-job";
  assert.equal(parserGenerationFinished(value, pending), false, "An earlier job's successful child is not this job's result");
});

function component() {
  const source = buildSync({ entryPoints: [fileURLToPath(new URL("./ParserAuthoringProgress.jsx", import.meta.url))],
    bundle: true, write: false, platform: "node", format: "cjs", packages: "external", jsx: "automatic", loader: { ".css": "empty" }, logLevel: "silent" }).outputFiles[0].text;
  const module = { exports: {} };
  runInNewContext(source, { module, exports: module.exports, require: createRequire(import.meta.url), console, URL, setTimeout, clearTimeout, AbortController });
  return module.exports.default;
}

test("inspection summary shows actual counters without source identifiers or arbitrary text", () => {
  const html = renderToStaticMarkup(createElement(component(), { session: session(), onSelectCase() {} }));
  assert.match(html, /2\/3건 검사/); assert.match(html, /통과 1/); assert.match(html, /확인 필요 1/);
  assert.match(html, /현재 검사와 작업 기록/); assert.match(html, /<progress/);
  assert.doesNotMatch(html, /job-a|case-a|case-b|group-a/);
});

test("model waiting uses a phase label instead of a completed-looking progress bar", () => {
  const html = renderToStaticMarkup(createElement(component(), { session: session(record({ phase: "regrouping" })) }));
  assert.match(html, /실패한 로그 자동 분리 중/); assert.match(html, /모델 응답 대기 중/);
  assert.doesNotMatch(html, /<progress/);
});

test("independent matching and recognition reasons remain visible without exposing arbitrary text", () => {
  const failed = { ...record().cases[1], code: "parser_rule_not_matched", match_code: "parser_prefix_mismatch",
    extraction_code: "ok", recognition_code: "parser_request_not_qualified", warning_codes: [
      "request_protocol_not_recognized", "headers_terminator_missing", "escaped_line_endings_not_decoded", "PRIVATE SOURCE"] };
  const value = safeParserAuthoringProgress(record({ cases: [record().cases[0], failed] }), cases);
  assert.equal(value.cases[1].match_code, "parser_prefix_mismatch");
  assert.equal(value.cases[1].recognition_code, "parser_request_not_qualified");
  assert.equal(value.cases[1].warning_codes.length, 3);
  const reasons = parserAuthoringCaseReasons(value.cases[1]);
  assert.equal(reasons.length, 2);
  assert.match(reasons[0], /식별.*시작 문자열/);
  assert.match(reasons[1], /구조.*문자로 저장된 줄바꿈/);
  assert.match(parserAuthoringCaseReasons(value.cases[1], true)[1], /Stored newline notation/);
  assert.doesNotMatch(JSON.stringify(value), /PRIVATE/);
});

test("HTTP draft diagnostics distinguish broad matching from fields missed in the source", () => {
  const failed = { ...record().cases[1], match_status: "error", match_code: "parser_http_match_too_broad",
    recognition_code: "parser_http_observed_fields_mismatch", warning_codes: ["request_protocol_not_recognized"] };
  const progress = record({ cases: [record().cases[0], failed] });
  const value = safeParserAuthoringProgress(progress, cases);
  assert.equal(value.cases[1].match_code, failed.match_code);
  assert.equal(value.cases[1].recognition_code, failed.recognition_code);
  assert.deepEqual(parserAuthoringCaseReasons(value.cases[1]), [
    "식별: 식별 조건이 너무 넓어 예상한 HTTP 구조가 없는 로그도 선택했습니다.",
    "구조: 원문에 있는 HTTP 필드 일부를 빠뜨렸거나 다르게 읽었습니다.",
  ]);
  assert.match(parserAuthoringCaseReasons(value.cases[1], true).join(" "), /Matching: .*too broad.*Structure: .*missed or misread/);
  const html = renderToStaticMarkup(createElement(component(), { session: session(progress), open: true }));
  assert.match(html, /예상한 HTTP 구조가 없는 로그/);
  assert.match(html, /원문에 있는 HTTP 필드/);
  assert.doesNotMatch(html, /parser_http_/);
});

test("advisory warnings do not label a qualified capture as failed", () => {
  const successful = { ...record().cases[0], warning_codes: ["request_protocol_not_recognized",
    "headers_terminator_missing", "capture_http_partial"] };
  assert.deepEqual(parserAuthoringCaseReasons(successful), []);
  assert.deepEqual(parserAuthoringCaseReasons({ ...record().cases[1], status: "pending" }), []);
});

test("old records can explain only the failure code actually retained", () => {
  const failed = { ...record().cases[1], code: "parser_rule_not_matched" };
  assert.deepEqual(parserAuthoringCaseReasons(failed), ["식별: 적용 조건이 로그와 맞지 않습니다."]);
  const missing = safeParserAuthoringProgress(record(), cases).cases[1];
  assert.equal(Object.hasOwn(missing, "warning_codes"), false);
  assert.deepEqual(parserAuthoringCaseReasons(missing), ["자세한 실패 이유가 기록되지 않았습니다."]);
  assert.doesNotMatch(parserAuthoringCaseReasons(missing).join(""), /줄바꿈|HTTP 버전/);
  const untrusted = safeParserAuthoringProgress(record({ cases: [{ ...failed,
    match_code: "PRIVATE RULE TEXT", recognition_code: { secret: "PRIVATE" }, warning_codes: ["PRIVATE SOURCE"] }] }), cases);
  assert.doesNotMatch(JSON.stringify(untrusted), /PRIVATE/);
  assert.doesNotMatch(parserAuthoringCaseReasons(untrusted.cases[0]).join(""), /PRIVATE/);
});

test("known structure warnings explain failed recognition without turning missing fields into absence", () => {
  const failed = { ...record().cases[1], match_status: "matched", recognition_code: "parser_request_not_qualified" };
  assert.match(parserAuthoringCaseReasons({ ...failed, warning_codes: ["request_line_not_recognized"] })[0], /시작 줄/);
  assert.match(parserAuthoringCaseReasons({ ...failed, warning_codes: ["request_protocol_not_recognized", "headers_terminator_missing"] })[0], /HTTP 버전과 헤더 경계/);
  assert.match(parserAuthoringCaseReasons({ ...failed, warning_codes: ["headers_terminator_missing"] })[0], /경계를 찾지 못/);
});

test("code drafts use no fake model attempt or response wait", () => {
  const progress = record({ proposal_source: "code", attempt: 0 });
  const safe = safeParserAuthoringProgress(progress, cases);
  assert.equal(safe.proposal_source, "code");
  assert.equal(parserAuthoringAttemptLabel(safe), "코드 초안");
  assert.equal(parserAuthoringAttemptLabel(safe, true), "Code draft");
  const html = renderToStaticMarkup(createElement(component(), { session: session(progress) }));
  assert.match(html, /코드로 만든 파서 검사 중/); assert.match(html, /코드 초안/);
  assert.doesNotMatch(html, /모델 응답 대기|시도 0/);
  assert.equal(parserAuthoringAttemptLabel({ attempt: 2, proposal_source: "model" }), "모델 시도 2");
  assert.equal(parserAuthoringAttemptLabel({ attempt: 0 }), null);
  assert.equal(Object.hasOwn(safeParserAuthoringProgress(record({ proposal_source: "PRIVATE" }), cases), "proposal_source"), false);
});

test("a code-only generation completes the existing detail transition with zero model reservations", () => {
  const value = session(record({ proposal_source: "code", attempt: 0, phase: "completed" }));
  value.jobs[0] = { ...value.jobs[0], status: "completed", summary: { call_count: 0, applied_revision: 5,
    progress: record({ proposal_source: "code", attempt: 0, phase: "completed" }) } };
  value.groups = [{ group_id: "group-a", rule: {}, generation_status: "generated", proposal_source: "code" }];
  value.group_attempts = [{ group_id: "group-a", status: "generated", proposal_source: "code", attempts: [
    { attempt: null, operation: "code_http_draft", stage: "authoring", code: "ok", proposal_source: "code" }] }];
  assert.equal(parserGenerationFinished(value, { jobId: "job-a", groupIds: ["group-a"], priorAttempts: {} }), true);
  assert.equal(value.jobs[0].summary.call_count, 0);
  assert.equal(currentParserAuthoringProgress(value).proposal_source, "code");
});

test("all backend regroup stop reasons have a visible explanation and unknown reasons stay generic", () => {
  for (const code of ["context_budget", "rule_limit", "regroup_interrupted"]) {
    const label = parserAutomaticStopLabel(code);
    assert.doesNotMatch(label, /기술 기록/);
    assert.notEqual(label, parserAutomaticStopLabel("PRIVATE SOURCE"));
    assert.equal(typeof parserAutomaticStopLabel(code, true), "string");
  }
  assert.match(parserAutomaticStopLabel("context_budget"), /입력.*한도/);
  assert.match(parserAutomaticStopLabel("rule_limit"), /규칙 수 한도/);
  assert.match(parserAutomaticStopLabel("regroup_interrupted"), /중단/);
  assert.doesNotMatch(parserAutomaticStopLabel("PRIVATE SOURCE"), /PRIVATE/);
});

test("bounded code attempt history still finishes only for the freshly applied job", () => {
  const value = session();
  value.jobs[0] = { ...value.jobs[0], status: "completed", summary: { applied_revision: 5, call_count: 0 } };
  value.groups = [{ group_id: "group-a", rule: {}, generation_status: "generated", proposal_source: "code" }];
  value.group_attempts = [{ group_id: "group-a", status: "generated", proposal_source: "code",
    attempts: Array.from({ length: 30 }, () => ({ operation: "code_http_draft", code: "ok", attempt: null })) }];
  const pending = { jobId: "job-a", groupIds: ["group-a"], priorAttempts: { "group-a": 30 } };
  assert.equal(parserGenerationFinished(value, pending), true);
  value.jobs[0].summary.applied_revision = 4;
  assert.equal(parserGenerationFinished(value, pending), false);
  value.jobs[0].summary.applied_revision = 5;
  value.jobs[0].workbench_id = "other";
  assert.equal(parserGenerationFinished(value, pending), false);
});
