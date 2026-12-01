import assert from "node:assert/strict";
import test from "node:test";
import { createRequire } from "node:module";
import { fileURLToPath } from "node:url";
import { runInNewContext } from "node:vm";
import { buildSync } from "esbuild";
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { safeParserAuthoringProgress, currentParserAuthoringProgress, mergeParserLiveJobs, parserJobsStillRunning,
  parserAuthoringPhaseLabel, parserGenerationFinished, PARSER_AUTO_REGROUP_LIMITS } from "./parserAuthoringProgress.js";

const record = (extra = {}) => ({ schema_version: "parser-authoring-progress-v1", sequence: 2,
  phase: "checking", group_id: "group-a", attempt: 1, total: 3, checked: 2, passed: 1, failed: 1,
  cases: [{ case_id: "case-a", status: "passed", match_status: "matched", extraction_status: "success", recognition_status: "qualified", source_valid: true },
    { case_id: "case-b", status: "failed", match_status: "not_matched", extraction_status: "success", recognition_status: "failed", source_valid: true }], ...extra });
const cases = [{ case_id: "case-a", role: "authoring", case_name: "첫 번째 로그" }, { case_id: "case-b", role: "authoring", case_name: "다른 구조의 로그" }, { case_id: "case-c", role: "authoring", case_name: "세 번째 로그" }, { case_id: "secret", role: "holdout", heldout_hidden: true }];
const session = (progress = record()) => ({ id: "work-a", revision: 5, groups: [{ group_id: "group-a", name: "JSON 로그" }], cases,
  jobs: [{ id: "job-a", workbench_id: "work-a", session_revision: 5, kind: "rule_generation", status: "running", summary: { progress } }] });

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
  assert.deepEqual(PARSER_AUTO_REGROUP_LIMITS, { rounds: 1, newGroups: 5, additionalCalls: 8 });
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
  assert.match(html, /2\/3건 검사/); assert.match(html, /성공 1/); assert.match(html, /실패 1/);
  assert.match(html, /문항별 진행 보기/); assert.match(html, /<progress/);
  assert.doesNotMatch(html, /job-a|case-a|case-b|group-a/);
});

test("model waiting uses a phase label instead of a completed-looking progress bar", () => {
  const html = renderToStaticMarkup(createElement(component(), { session: session(record({ phase: "regrouping" })) }));
  assert.match(html, /실패한 로그 자동 분리 중/); assert.match(html, /모델 응답 대기 중/);
  assert.doesNotMatch(html, /<progress/);
});
