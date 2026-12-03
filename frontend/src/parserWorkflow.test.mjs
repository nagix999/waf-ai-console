import assert from "node:assert/strict";
import test from "node:test";
import { parserWorkflowSummary, parserWorkflowText, parserWorkflowBlocker, parserGenerationFailure, parserWorkflowPhases } from "./parserWorkflow.js";

const session = (state, action, extra = {}) => ({ revision: 12, rules_locked: false, groups: [], ...extra,
  workflow_summary: { version: "parser-workflow-v1", revision: 12, state, stage: "validation", next_action: { kind: action }, can_save: false, blockers: [], ...extra.workflow_summary } });

test("human extraction review and genuine parsing mismatch have separate instructions and next actions", () => {
  const pending = parserWorkflowText(parserWorkflowSummary(session("expected_values_required", "review_expected", { workflow_summary: { blockers: [{ code: "expected_values_unconfirmed", count: 2 }] } })));
  const mismatch = parserWorkflowText(parserWorkflowSummary(session("extraction_mismatch", "review_mismatch")));
  assert.match(pending.title, /2개/); assert.match(pending.reason, /파서 오류로 판정된 상태는 아닙니다/);
  assert.equal(pending.action.kind, "review_expected"); assert.equal(mismatch.action.kind, "review_mismatch");
  assert.match(mismatch.reason, /새 초안/); assert.doesNotMatch(pending.actionLabel, /재생성|다시 실행/);
});
test("only a current authoritative ready state enables candidate save", () => {
  assert.equal(parserWorkflowSummary({ status: "validated", validation_summary: { ready: true } }).can_save, false);
  const ready = session("ready_to_save", "save_candidate", { workflow_summary: { can_save: true } });
  assert.equal(parserWorkflowSummary(ready).can_save, true);
  const stale = { ...ready, revision: 13 };
  assert.equal(parserWorkflowSummary(stale).can_save, false);
  assert.equal(parserWorkflowSummary(stale).next_action.kind, "refresh");
  const failed = session("extraction_mismatch", "save_candidate", { workflow_summary: { can_save: true } });
  assert.equal(parserWorkflowSummary(failed).can_save, false);
  assert.equal(parserWorkflowText(parserWorkflowSummary(failed)).action.kind, "refresh");
});
test("saved candidate and Production state remain separate and can be unknown", () => {
  const saved = parserWorkflowSummary(session("saved", "create_official_test", { workflow_summary: { stage: "saved", production_applied: false } }));
  assert.equal(saved.can_save, false); assert.equal(saved.production_applied, false);
  assert.match(parserWorkflowText(saved).title, /테스트용 파서/);
  assert.match(parserWorkflowText(saved).actionLabel, /공식 테스트/);
  assert.equal(parserWorkflowSummary({ status: "saved", candidate_version_id: "saved-id" }).production_applied, null);
});
test("grouping has a different running status from parser generation", () => {
  const grouping = session("generation_running", "wait", { workflow_summary: { active_job_kind: "format_discovery" } });
  assert.match(parserWorkflowText(parserWorkflowSummary(grouping)).title, /로그를 분류/);
  assert.match(parserWorkflowText(parserWorkflowSummary(grouping), true).title, /Grouping/);
  const generation = session("generation_running", "wait", { workflow_summary: { active_job_kind: "rule_generation" } });
  assert.match(parserWorkflowText(parserWorkflowSummary(generation)).title, /파서를 생성/);
});
test("grouping failures offer grouping and preserve a distinct failure reason", () => {
  const value = parserWorkflowText(parserWorkflowSummary(session("grouping_failed", "group_logs")));
  assert.match(value.title, /로그 그룹을 분류하지 못/); assert.equal(value.action.kind, "group_logs");
});
test("blocker names are fixed and links retain exact authorized group, log and field", () => {
  const value = { groups: [{ group_id: "g1", name: "본문 그룹" }], cases: [{ case_id: "c1", case_name: "확인할 로그" }, { case_id: "hidden", case_name: "PRIVATE", heldout_hidden: true }] };
  const blocker = parserWorkflowBlocker({ code: "expected_values_unconfirmed", count: 1, group_id: "g1", case_id: "c1", field: "body", action: { kind: "review_expected", group_id: "g1", case_id: "c1", field: "body" } }, value);
  assert.equal(blocker.groupName, "본문 그룹"); assert.equal(blocker.caseName, "확인할 로그"); assert.equal(blocker.field, "body");
  assert.deepEqual(blocker.action, { kind: "review_expected", group_id: "g1", case_id: "c1", field: "body" });
  assert.equal(parserWorkflowBlocker({ case_id: "hidden", code: "RAW_PRIVATE_DATA", action: { kind: "RAW_PRIVATE_DATA" } }, value).caseName, null);
  assert.doesNotMatch(parserWorkflowBlocker({ code: "RAW_PRIVATE_DATA" }, value).title, /RAW_PRIVATE_DATA/);
});
test("generation diagnostics explain matching and recognition failures together", () => {
  const value = { workflow_summary: { blockers: [{ code: "generation_failed", group_id: "g1", failure_kinds: ["matching", "recognition"] }] }, group_attempts: [{ group_id: "g1", stop_reason: "shared_repair_budget_exhausted", attempts: [{ issues: [{ type: "parser_request_not_qualified" }] }] }] };
  const result = parserGenerationFailure(value, "g1");
  assert.match(result.reason, /형식 식별 조건/); assert.match(result.reason, /HTTP 구조나 본문/);
  assert.match(result.next, /교정 기회를 모두 사용/);
  assert.match(parserGenerationFailure({ group_attempts: value.group_attempts }, "g1").reason, /HTTP 구조나 본문/);
});
test("a current group failure shows specific HTTP generation reasons and their corrective actions", () => {
  const attempt = { stage: "authoring", code: "parser_authoring_not_qualified", issues: [
    { field: "match", type: "parser_http_match_too_broad" },
    { field: "protocol", type: "parser_http_observed_fields_mismatch" },
    { field: "headers", type: "parser_http_observed_fields_mismatch" },
  ] };
  const value = { group_attempts: [{ group_id: "g", stop_reason: "shared_repair_budget_exhausted", attempts: [attempt] }], workflow_summary: {
    blockers: [{ code: "generation_failed", group_id: "g", failure_kinds: ["matching", "recognition"] }],
  } };
  const result = parserGenerationFailure(value, "g");
  assert.match(result.reason, /식별 조건이 너무 넓어.*원문에 있는 HTTP 필드/);
  assert.equal(result.reason.match(/원문에 있는 HTTP 필드/g).length, 1);
  assert.match(result.next, /식별 조건을 좁히세요.*추출 구간이나 구분 표기/);
  assert.match(result.next, /교정 기회를 모두 사용/);
  assert.match(parserGenerationFailure(value, "g", true).reason, /too broad.*missed or misread/);
  value.group_attempts[0].attempts.push({ stage: "authoring", issues: [{ field: "extract", type: "parser_request_not_qualified" }] });
  assert.doesNotMatch(parserGenerationFailure(value, "g").reason, /너무 넓어|원문에 있는 HTTP 필드/);
});
test("unsupported diagnostic text is never echoed as a failure reason", () => {
  const result = parserGenerationFailure({ group_attempts: [{ group_id: "g", attempts: [{ issues: [{ type: "PRIVATE_RAW_PROVIDER_TEXT" }] }] }] }, "g");
  assert.doesNotMatch(result.reason, /PRIVATE_RAW_PROVIDER_TEXT/);
});

test("local input-budget failures explain that no model call or per-log check occurred", () => {
  const attempt = { attempt: null, stage: "input_budget", operation: "model_input_budget",
    code: "parser_workbench_context_limit", proposal_source: "model", failed_sample_ids: [] };
  const value = { groups: [{ group_id: "g", generation_status: "failed", case_ids: ["case-a"] }],
    group_attempts: [{ group_id: "g", attempts: [attempt] }],
    workflow_summary: { blockers: [{ code: "generation_failed", group_id: "g", failure_kinds: ["execution"] }] } };
  const result = parserGenerationFailure(value, "g");
  assert.equal(result.reason, "입력이 모델의 처리 한도를 초과했습니다. 모델 호출은 실행하지 않았습니다.");
  assert.match(result.next, /그룹을 더 작게|입력 한도가 큰 모델/);
  assert.deepEqual(result.failedCaseIds, []);
  assert.equal(result.attempt.attempt, null);
  assert.match(parserGenerationFailure(value, "g", true).reason, /No model call was made/);
  assert.match(parserGenerationFailure(value, "g", true).next, /larger input limit/);
  // Context errors from another stage cannot claim a request was never sent.
  value.group_attempts[0].attempts = [{ ...attempt, stage: "response", operation: undefined }];
  assert.doesNotMatch(parserGenerationFailure(value, "g").reason, /호출은 실행하지 않았습니다/);
});

test("contradictory starts take priority over generic matching and never invent per-case failures", () => {
  const value = { groups: [{ group_id: "g", case_ids: ["case-a"] }],
    group_attempts: [{ group_id: "g", attempts: [{ stage: "rule_validation", code: "parser_match_conditions_contradictory",
      issues: [{ field: "match.all", type: "parser_match_conditions_contradictory" }], failed_sample_ids: [] }] }],
    workflow_summary: { blockers: [{ code: "generation_failed", group_id: "g", failure_kinds: ["matching"] }] } };
  const result = parserGenerationFailure(value, "g");
  assert.equal(result.reason, "한 로그에서 동시에 만족할 수 없는 시작 조건입니다.");
  assert.match(result.next, /식별 조건을 수정/); assert.deepEqual(result.failedCaseIds, []);
  assert.match(parserGenerationFailure(value, "g", true).reason, /cannot all match the same log/);
});
test("three task phases leave result review active until a test candidate is saved", () => {
  const value = session("validation_not_started", "start_validation", { groups_confirmed: true, groups: [{ group_id: "g", rule: {}, generation_status: "generated" }] });
  assert.deepEqual(parserWorkflowPhases(value).map(row => row.state), [2, 2, 1]);
  const ready = session("ready_to_save", "save_candidate", { ...value, workflow_summary: { can_save: true, stage: "save" } });
  assert.deepEqual(parserWorkflowPhases(ready).map(row => row.state), [2, 2, 1]);
  const saved = session("saved", "create_official_test", { ...value, workflow_summary: { stage: "saved" } });
  assert.deepEqual(parserWorkflowPhases(saved).map(row => row.state), [2, 2, 2]);
  assert.deepEqual(parserWorkflowPhases(null).map(row => row.state), [1, 0, 0]);
  assert.deepEqual(parserWorkflowPhases(ready, true).map(row => row.label), ["Choose logs", "Generate parsers", "Review results"]);
  const running = { ...value, workflow_summary: { version: "parser-workflow-v1", revision: value.revision,
    state: "generation_running", stage: "generation", next_action: { kind: "wait" } } };
  assert.deepEqual(parserWorkflowPhases(running).map(row => row.state), [2, 1, 0]);
  assert.equal(parserWorkflowPhases(running).filter(row => row.current).length, 1);
});
