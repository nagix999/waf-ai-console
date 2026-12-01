import assert from "node:assert/strict";
import test from "node:test";
import { safeParserGlobalProgress, safeParserAuthoringProgress, parserAutomaticStopLabel, parserGenerationFinished, parserAuthoringCaseReasons } from "./parserAuthoringProgress.js";
import { parserGenerationFailure } from "./parserWorkflow.js";
import { parserAutomaticCaseResult, parserCaseMatchesResult, parserGroupAfterRegroup } from "./ParserReadReviewState.js";

const samples = [{ case_id: "a", role: "authoring" }, { case_id: "b", role: "authoring" },
  { case_id: "c", role: "authoring" }, { case_id: "held-out", role: "holdout", heldout_hidden: true }];
const passed = id => ({ case_id: id, status: "passed", match_status: "matched", extraction_status: "success",
  recognition_status: "qualified", source_valid: true });
const failed = id => ({ ...passed(id), status: "failed", match_status: "not_matched", code: "parser_prefix_mismatch" });
const pending = id => ({ case_id: id, status: "pending", match_status: "unknown", extraction_status: "unknown",
  recognition_status: "unknown", source_valid: false, code: "parser_group_not_qualified" });
const global = (extra = {}) => ({ schema_version: "parser-iterative-progress-v1", scope: "authoring", total: 3,
  passed: 1, failed: 1, unchecked: 1, remaining: 2, round: 1, max_rounds: 2, call_count: 4, call_limit: 21,
  target_total: 2, stop_reason: null, cases: [passed("a"), failed("b"), pending("c")], ...extra });

test("whole-work progress preserves the authoring denominator while a smaller retry changes local counts", () => {
  const value = { schema_version: "parser-authoring-progress-v1", sequence: 9, phase: "checking", total: 2,
    checked: 1, passed: 0, failed: 1, cases: [failed("b"), pending("c")], global_progress: global() };
  const progress = safeParserAuthoringProgress(value, samples);
  assert.equal(progress.total, 2); assert.equal(progress.global_progress.total, 3);
  assert.equal(progress.global_progress.passed, 1); assert.equal(progress.global_progress.target_total, 2);
  const next = safeParserAuthoringProgress({ ...value, sequence: 10, total: 1, checked: 0, failed: 0,
    cases: [pending("c")], global_progress: global({ round: 2 }) }, samples);
  assert.equal(next.total, 1); assert.equal(next.global_progress.total, 3);
  assert.equal(next.global_progress.passed, 1, "Retained successful logs do not restart at zero when a new attempt begins");
});

test("global progress rejects a holdout denominator, inconsistent outcomes and unsupported budgets", () => {
  for (const patch of [{ scope: "holdout" }, { total: 4, unchecked: 2, remaining: 3 }, { remaining: 1 },
    { passed: 2, failed: 0 }, { round: 3 }, { call_count: 22 }, { cases: [passed("a"), failed("b"), pending("held-out")] },
    { cases: [passed("a"), passed("a"), pending("c")] }]) {
    assert.equal(safeParserGlobalProgress(global(patch), samples), null);
  }
  const old = safeParserAuthoringProgress({ schema_version: "parser-authoring-progress-v1", sequence: 1,
    phase: "checking", total: 1, checked: 1, passed: 1, failed: 0, cases: [passed("a")] }, samples);
  assert.equal(Object.hasOwn(old, "global_progress"), false, "Older local-attempt records are not relabeled as whole-work progress");
});

test("global rows expose only known IDs, fixed diagnostic codes and explicit incomplete group state", () => {
  const projected = safeParserGlobalProgress(global({ stop_reason: "PRIVATE_PROVIDER_TEXT", raw_payload: "PRIVATE_PAYLOAD",
    cases: [{ ...passed("a"), raw_payload: "PRIVATE_COOKIE" }, failed("b"), { ...pending("c"), proposal: "PRIVATE_REGEX" }] }), samples);
  assert.equal(projected.stop_reason, "unrecorded_error");
  assert.equal(projected.cases[2].status, "pending"); assert.equal(projected.cases[2].code, "parser_group_not_qualified");
  assert.doesNotMatch(JSON.stringify(projected), /PRIVATE|held-out/);
  assert.match(parserAutomaticStopLabel(projected.stop_reason), /완료하지 못|기술 기록/);
});

test("result filters use server outcomes and never turn a missing or pending record into failure", () => {
  const progress = { global_progress: safeParserGlobalProgress(global(), samples) };
  assert.equal(parserAutomaticCaseResult(progress, "a").status, "passed");
  assert.equal(parserCaseMatchesResult(progress, "a", "passed"), true);
  assert.equal(parserCaseMatchesResult(progress, "b", "failed"), true);
  assert.equal(parserCaseMatchesResult(progress, "c", "unchecked"), true);
  assert.equal(parserCaseMatchesResult(progress, "c", "failed"), false);
  assert.equal(parserCaseMatchesResult(progress, "held-out", "unchecked"), false);
  assert.equal(parserCaseMatchesResult({ cases: [failed("a")] }, "a", "failed"), false,
    "A legacy current-attempt row is not enough for a global result filter");
  assert.equal(parserCaseMatchesResult(progress, "unknown", "all"), true);
});

test("automatic regrouping follows the selected log without changing an unrelated filter", () => {
  const groups = [{ group_id: "retained", case_ids: ["a"] }, { group_id: "child", case_ids: ["b", "c"] }];
  assert.equal(parserGroupAfterRegroup(groups, "b", "parent", { caseId: "b", groupId: "parent" }), "child");
  assert.equal(parserGroupAfterRegroup([...groups, { group_id: "parent", case_ids: [] }], "b", "parent",
    { caseId: "b", groupId: "parent" }), "child", "A parent that still exists cannot hide the moved selected log");
  assert.equal(parserGroupAfterRegroup(groups, "b", "retained", { caseId: "b", groupId: "parent" }), "retained");
  assert.equal(parserGroupAfterRegroup(groups, "b", "", { caseId: "b", groupId: "parent" }), "");
});

test("current multi-parent iterative children can continue to result preview without reusing an older job", () => {
  const session = { id: "work", revision: 6,
    jobs: [{ id: "job", workbench_id: "work", status: "completed", summary: { applied_revision: 6 } }],
    groups: [{ group_id: "child", rule: {}, generation_status: "generated" }], group_attempts: [],
    iterative_authoring: { job_id: "job", lineage: [{ round: 2, parent_group_ids: ["first", "second"], child_group_ids: ["child"] }] } };
  const pending = { jobId: "job", groupIds: ["first", "second"], priorAttempts: {} };
  assert.equal(parserGenerationFinished(session, pending), true);
  session.iterative_authoring.job_id = "earlier-job";
  assert.equal(parserGenerationFinished(session, pending), false);
});

test("automatic stopping explanations distinguish completion, no improvement and limits", () => {
  assert.match(parserAutomaticStopLabel("completed"), /마쳤습니다/);
  assert.match(parserAutomaticStopLabel("no_improvement"), /개선되는 로그가 없어/);
  assert.match(parserAutomaticStopLabel("same_partition", true), /no different grouping/);
  assert.match(parserAutomaticStopLabel("round_limit"), /횟수 한도/);
  assert.match(parserAutomaticStopLabel("call_limit", true), /call limit/);
  assert.doesNotMatch(parserAutomaticStopLabel("PRIVATE_DATA"), /PRIVATE_DATA/);
});

test("bundle rejection is explained even when the individual HTTP extraction succeeded", () => {
  const item = { ...passed("a"), status: "failed", code: "parser_bundle_regression_failed" };
  assert.match(parserAuthoringCaseReasons(item).join(" "), /다른 로그의 추출 결과와 충돌/);
  assert.doesNotMatch(parserAuthoringCaseReasons(item).join(" "), /미기록|기록되지 않았|모델 실행/);
  const session = { group_attempts: [{ group_id: "g", attempts: [{ code: "parser_workbench_authoring_failed",
    issues: [{ field: "match", type: "parser_bundle_regression_failed" }] }] }],
    workflow_summary: { blockers: [{ group_id: "g", code: "generation_failed", failure_kinds: ["matching"] }] } };
  assert.match(parserGenerationFailure(session, "g").reason, /다른 로그의 추출 결과와 충돌/);
  assert.match(parserGenerationFailure(session, "g", true).reason, /draft was not accepted/);
});
