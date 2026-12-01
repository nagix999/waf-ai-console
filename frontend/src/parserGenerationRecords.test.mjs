import assert from "node:assert/strict";
import test from "node:test";
import { createRequire } from "node:module";
import { fileURLToPath } from "node:url";
import { runInNewContext } from "node:vm";
import { buildSync } from "esbuild";
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { parserGenerationRecords, parserGenerationRecordText, parserJobGenerationRecords } from "./parserGenerationRecords.js";
import { parserGenerationFailure } from "./parserWorkflow.js";
import { parserJobDiagnostics, parserJobFailure } from "./parserWorkbenchJobs.js";

const rule = mode => ({ schema_version: "parser-rule-proposal-v3", name: "합성 HTTP 초안", content_scope: "http_partial",
  framing: { kind: "none" }, match: { [mode]: [{ kind: "starts_with", value: "GET " }, { kind: "starts_with", value: "POST " }] },
  extract: { kind: "raw_payload" }, capture: { line_endings: "actual" } });
const rejected = proposal => ({ attempt: 1, stage: "rule_validation", code: "parser_match_conditions_contradictory", proposal,
  issues: [{ field: "match.all", type: "parser_match_conditions_contradictory" }] });
const inspected = (proposal, code = "parser_workbench_authoring_failed") => ({ attempt: 2, stage: "authoring", code, proposal,
  issues: code === "ok" ? [] : [{ field: "recognition", type: "parser_request_not_qualified" }] });
const session = (attempts, current = rule("any")) => ({ groups: [{ group_id: "group-a", rule: current, case_ids: ["synthetic-case"] }],
  group_attempts: [{ group_id: "group-a", status: "failed", attempts,
    _match_repair_plan: { context: { code: "parser_match_conditions_contradictory", conflicting_condition_indexes: [[0, 1]] } },
    _feedback: { code: "parser_workbench_authoring_failed" }, code_draft_pending: { proposal: rule("all") }, calls: [1, 2] }],
  workflow_summary: { blockers: [{ code: "generation_failed", group_id: "group-a", failure_kinds: ["recognition"] }] } });

test("all rejection followed by any recognition failure keeps current and earlier errors separate", () => {
  const value = session([rejected(rule("all")), inspected(rule("any"))]);
  const view = parserGenerationRecords(value, "group-a");
  assert.equal(view.latest.record.issues[0].type, "parser_request_not_qualified");
  assert.equal(view.inspected.record_index, 2); assert.equal(view.latestWasInspected, true);
  assert.equal(view.displayedMatchesInspection, true);
  assert.equal(view.technical.previous_generation_attempts[0].record.code, "parser_match_conditions_contradictory");
  assert.equal(view.technical.repair_and_recovery_records._match_repair_plan.context.code, "parser_match_conditions_contradictory");
  assert.equal(view.technical.last_log_inspection.proposal_pointer, "/latest_generation_attempt/record/proposal");
  assert.equal(Object.hasOwn(view.technical.last_log_inspection, "proposal"), false, "Do not duplicate the same full rule again");
  assert.match(parserGenerationRecordText(view).latest, /로그 검사 실패/);
  assert.match(parserGenerationFailure(value, "group-a").reason, /HTTP 구조나 본문/);
});

test("a newer all rejection does not replace the last actually inspected any rule", () => {
  const value = session([inspected(rule("any")), rejected(rule("all"))]);
  const view = parserGenerationRecords(value, "group-a");
  assert.deepEqual(view.inspected.record.proposal.match, rule("any").match);
  assert.deepEqual(view.latest.record.proposal.match, rule("all").match);
  assert.equal(view.inspected.record_index, 1); assert.equal(view.latestWasInspected, false);
  assert.equal(view.displayedMatchesInspection, true);
  assert.equal(view.technical.last_log_inspection.proposal_pointer, "/previous_generation_attempts/0/record/proposal");
  assert.match(parserGenerationRecordText(view).latest, /규칙 검사에서 거절/);
  assert.match(parserGenerationRecordText(view).notInspected, /새 로그 검사가 수행됐다고 보지 않습니다/);
  assert.match(parserGenerationFailure(value, "group-a").reason, /동시에 만족할 수 없는/);
});

test("successful latest generation retains earlier errors only as history", () => {
  const value = session([rejected(rule("all")), inspected(rule("any"), "ok")]);
  value.group_attempts[0].status = "generated";
  const view = parserGenerationRecords(value, "group-a");
  assert.equal(view.latest.record.code, "ok"); assert.equal(view.previousCount, 1);
  assert.match(parserGenerationRecordText(view).latest, /완료/);
  assert.equal(parserGenerationRecordText(view).notInspected, null);
  assert.equal(view.technical.previous_generation_attempts[0].record.code, "parser_match_conditions_contradictory");
});

test("actual model response and server-preserved validation rule remain distinct without mutation", () => {
  const model = { ...rule("any"), content_scope: "body_only", framing: { kind: "terminal_marker", value: "END" } };
  const applied = rule("any"), attempt = { ...inspected(applied), model_proposal: model,
    server_preserved_fields: ["extract", "capture", "content_scope", "framing"] };
  const value = session([rejected(rule("all")), attempt]), before = JSON.stringify(value);
  const view = parserGenerationRecords(value, "group-a");
  assert.equal(view.hasModelOriginal, true);
  assert.equal(view.technical.latest_generation_attempt.record.model_proposal.content_scope, "body_only");
  assert.equal(view.technical.latest_generation_attempt.record.proposal.content_scope, "http_partial");
  assert.equal(JSON.stringify(value), before);
  // The group record can be reconstructed exactly from the separated view.
  const restored = { ...view.technical.group_record_state, ...view.technical.repair_and_recovery_records,
    attempts: [...view.technical.previous_generation_attempts, view.technical.latest_generation_attempt].map(item => item.record) };
  assert.deepEqual(restored, value.group_attempts[0]);
});

test("a missing latest rule labels the older fallback instead of claiming it was newly inspected", () => {
  const value = session([inspected(rule("any")), { attempt: 3, stage: "response", code: "parser_workbench_output_incomplete" }], null);
  const view = parserGenerationRecords(value, "group-a");
  assert.equal(view.source, "generation_record"); assert.equal(view.proposalRecordIndex, 1);
  assert.equal(view.latestWasInspected, false);
  assert.match(parserGenerationRecordText(view).draft, /기록 1의 초안/);
  assert.match(parserGenerationRecordText(view, true).latest, /Model response processing failed/);
});

test("manual draft changes and historical records without inspection stages are not given invented provenance", () => {
  const value = session([{ proposal: rule("any"), code: "older_error" }], rule("all"));
  const view = parserGenerationRecords(value, "group-a");
  assert.equal(view.source, "group_draft"); assert.equal(view.inspected, null);
  assert.equal(view.displayedMatchesInspection, false);
  assert.equal(parserGenerationRecordText(view).inspected, "검사에 사용한 규칙을 확인할 기록이 없습니다.");
  assert.equal(parserGenerationRecords({ groups: [] }, "missing").latest, null);
  assert.equal(parserGenerationRecordText(parserGenerationRecords({ groups: [] }, "missing")).latest, "생성 기록 없음");
});

test("safe job metadata separates the latest issue from all prior attempts without changing the failure helper", () => {
  const job = { status: "failed", error_code: "parser_workbench_authoring_failed", summary: { diagnostics: {
    attempts: [rejected(rule("all")), inspected(rule("any"))], last_error_code: "parser_workbench_authoring_failed" } } };
  const diagnostics = parserJobDiagnostics(job), view = parserJobGenerationRecords(diagnostics);
  assert.equal(view.latest_generation_attempt.record.issues[0].type, "parser_request_not_qualified");
  assert.equal(view.previous_generation_attempts[0].record.issues[0].type, "parser_match_conditions_contradictory");
  assert.deepEqual([...view.previous_generation_attempts, view.latest_generation_attempt].map(item => item.record), diagnostics.attempts);
  assert.doesNotMatch(parserJobFailure(job).message, /동시에 만족/);
  assert.equal(JSON.stringify(view).includes("model_proposal"), false, "No rule text is added to the safe job metadata projection");
});

function component() {
  const output = buildSync({ entryPoints: [fileURLToPath(new URL("./ParserGenerationRecords.jsx", import.meta.url))], bundle: true,
    write: false, platform: "node", format: "cjs", packages: "external", jsx: "automatic", loader: { ".css": "empty" }, logLevel: "silent" }).outputFiles[0].text;
  const module = { exports: {} }; runInNewContext(output, { module, exports: module.exports, require: createRequire(import.meta.url),
    console, URL, setTimeout, clearTimeout, AbortController }); return module.exports.default;
}
test("the existing JSON viewer explains provenance without adding another modal or action", () => {
  const value = session([rejected(rule("all")), { ...inspected(rule("any")), model_proposal: rule("any"), server_preserved_fields: ["capture"] }]);
  const html = renderToStaticMarkup(createElement(component(), { session: value, groupId: "group-a", label: "기술 기록" }));
  assert.match(html, /마지막 로그 검사에 사용한 규칙/); assert.match(html, /최신 생성 시도/);
  assert.match(html, /이전 오류가 남아 있어도 현재 실패를 뜻하지 않습니다/);
  assert.match(html, /model_proposal은 모델이 반환한 규칙/);
  assert.match(html, /트리/); assert.match(html, /JSON/); assert.match(html, /원문/);
  assert.doesNotMatch(html, /<dialog/);
});
