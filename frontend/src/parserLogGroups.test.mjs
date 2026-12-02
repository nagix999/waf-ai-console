import assert from "node:assert/strict";
import test from "node:test";
import { createRequire } from "node:module";
import { fileURLToPath } from "node:url";
import { runInNewContext } from "node:vm";
import { buildSync } from "esbuild";
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { UNCLASSIFIED_PARSER_GROUP, PARSER_LOG_GROUP_LIMIT, parserAuthoringCases, parserLogGroupDraft,
  parserLogGroupMembers, parserLogMoveTargets, moveParserLog, parserLogGroupsReady, parserLogGroupsPayload,
  parserLogGroupSnapshotKey, parserLogGroupCacheEntry, restoreParserLogGroupCache, rememberParserLogGroupDraft, parserLogGroupId } from "./parserLogGroups.js";

const originalRule = { schema_version: "parser-rule-proposal-v3", name: "Synthetic reader", framing: { kind: "none" } };
test("group creation and local drag tokens support plain-HTTP intranet browsers without randomUUID", () => {
  assert.equal(parserLogGroupId({ randomUUID: () => "native-id" }), "native-id");
  assert.match(parserLogGroupId({ getRandomValues: bytes => { bytes.fill(17); return bytes; } }), /^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/);
  assert.equal(parserLogGroupId({}), null);
  assert.equal(parserLogGroupId({ getRandomValues() { throw new Error("unavailable"); } }), null);
});
function sample() {
  return { id: "synthetic-session", revision: 4, groups_confirmed: false, rules_locked: false,
    groups: [
      { group_id: "a", name: "첫 그룹", waf_vendor: "Vendor A", case_ids: ["a1", "a2"], rule: originalRule, target_rule_id: "baseline-a", generation_status: "succeeded", format_confirmation: { scope: true, framing: true } },
      { group_id: "b", name: "둘째 그룹", waf_vendor: "Vendor A", case_ids: ["a3"], rule: originalRule, format_confirmation: { scope: true, framing: true } },
    ], cases: [
      { case_id: "a1", case_name: "첫 로그", waf_vendor: "Vendor A", role: "authoring", raw_payload: 'GET /synthetic HTTP/1.1\r\nCookie: synthetic\r\n\r\n/@/' },
      { case_id: "a2", case_name: "둘째 로그", waf_vendor: "Vendor A", role: "authoring", raw_payload: "plain text 가🙂" },
      { case_id: "a3", case_name: "셋째 로그", waf_vendor: "Vendor A", role: "authoring", raw_payload: "multipart synthetic" },
      { case_id: "b1", case_name: "다른 벤더 로그", waf_vendor: "Vendor B", role: "authoring", raw_payload: "synthetic B" },
      { case_id: "hidden", case_name: "HIDDEN_CASE_NAME", waf_vendor: "Vendor A", role: "holdout", raw_payload: "HOLDOUT_PRIVATE" },
    ] };
}
function input(value = sample()) { return { groups: parserLogGroupDraft(value), cases: parserAuthoringCases(value) }; }

test("group drafts and lists never expose holdout, hidden or unknown-role input", () => {
  const value = sample(); value.cases.push({ case_id: "unknown", role: "unknown", raw_payload: "PRIVATE" }, { case_id: "concealed", role: "authoring", heldout_hidden: true });
  value.groups[0].case_ids.push("hidden", "unknown", "concealed", "missing");
  const rows = parserAuthoringCases(value), groups = parserLogGroupDraft(value);
  assert.equal(rows.length, 4); assert.deepEqual(groups[0].case_ids, ["a1", "a2"]);
  assert.equal(parserLogGroupMembers(groups, rows, "a").length, 2);
  assert.deepEqual(parserLogGroupMembers(groups, rows, UNCLASSIFIED_PARSER_GROUP).map(row => row.case_id), ["b1"]);
  assert.deepEqual(parserLogGroupMembers(groups, value.cases, UNCLASSIFIED_PARSER_GROUP).map(row => row.case_id), ["b1"]);
});
test("the unclassified bucket cannot collide with a valid server group identifier", () => {
  assert.equal(/^[a-zA-Z0-9_-]+$/.test(UNCLASSIFIED_PARSER_GROUP), false);
  const value = sample(); value.groups[0].group_id = "__unclassified";
  const args = input(value);
  assert.deepEqual(parserLogGroupMembers(args.groups, args.cases, "__unclassified").map(item => item.case_id), ["a1", "a2"]);
  assert.deepEqual(parserLogGroupMembers(args.groups, args.cases, UNCLASSIFIED_PARSER_GROUP).map(item => item.case_id), ["b1"]);
});
test("moving an authoring log clears generated settings and confirmations only on affected groups", () => {
  const value = sample(), args = input(value), unaffected = { group_id: "third", name: "세 번째", waf_vendor: "Vendor B", case_ids: ["b1"], rule: originalRule, format_confirmation: { scope: true, framing: true } };
  args.groups.push(unaffected);
  const result = moveParserLog({ ...args, caseId: "a2", targetGroupId: "b" });
  assert.equal(result.changed, true); assert.deepEqual(result.groups[0].case_ids, ["a1"]); assert.deepEqual(result.groups[1].case_ids, ["a3", "a2"]);
  for (const group of result.groups.slice(0, 2)) { assert.equal(group.rule, undefined); assert.equal(group.generation_status, undefined); assert.deepEqual(group.format_confirmation, { scope: false, framing: false }); }
  assert.equal(result.groups[0].target_rule_id, "baseline-a"); assert.equal(result.groups[2], unaffected);
  assert.equal(value.groups[0].rule, originalRule); assert.deepEqual(value.groups[0].case_ids, ["a1", "a2"]);
});
test("a same-group move is a true no-op and preserves the saved rule and confirmation", () => {
  const args = input(), result = moveParserLog({ ...args, caseId: "a1", targetGroupId: "a" });
  assert.equal(result.changed, false); assert.equal(result.code, "unchanged"); assert.equal(result.groups, args.groups);
  assert.equal(result.groups[0].rule, originalRule); assert.equal(result.groups[0].format_confirmation.scope, true);
  assert.equal(moveParserLog({ ...args, caseId: "b1", targetGroupId: UNCLASSIFIED_PARSER_GROUP }).changed, false);
});
test("only matching-vendor targets are offered and cross-vendor move attempts are rejected", () => {
  const args = input();
  assert.deepEqual(parserLogMoveTargets(args.groups, args.cases, "b1"), []);
  assert.equal(moveParserLog({ ...args, caseId: "b1", targetGroupId: "a" }).code, "vendor_mismatch");
  const empty = { group_id: "new", name: "새 그룹", waf_vendor: "", case_ids: [] };
  const result = moveParserLog({ ...args, groups: [...args.groups, empty], caseId: "b1", targetGroupId: "new" });
  assert.equal(result.changed, true); assert.equal(result.groups[2].waf_vendor, "Vendor B"); assert.equal(result.groups[2].target_rule_id, undefined);
  assert.deepEqual(parserLogMoveTargets(result.groups, args.cases, "a1").map(group => group.group_id), ["a", "b"]);
});
test("unknown cases, holdout, missing targets, duplicate membership and locked work cannot move", () => {
  const args = input();
  for (const caseId of ["missing", "hidden"]) assert.equal(moveParserLog({ ...args, caseId, targetGroupId: "a" }).code, "case_missing");
  assert.equal(moveParserLog({ ...args, cases: sample().cases, caseId: "hidden", targetGroupId: "a" }).code, "case_missing");
  assert.equal(moveParserLog({ ...args, caseId: "a1", targetGroupId: "missing" }).code, "group_missing");
  assert.equal(moveParserLog({ ...args, caseId: "a1", targetGroupId: "b", locked: true }).code, "locked");
  const groups = args.groups.map(group => ({ ...group, case_ids: [...group.case_ids, "a1"] }));
  assert.equal(moveParserLog({ ...args, groups, caseId: "a1", targetGroupId: "b" }).code, "membership_invalid");
});
test("moving to unclassified clears the source rule while keeping the complete authoring partition", () => {
  const args = input(), result = moveParserLog({ ...args, caseId: "a1", targetGroupId: UNCLASSIFIED_PARSER_GROUP });
  assert.equal(result.changed, true); assert.equal(result.groups[0].rule, undefined);
  assert.deepEqual(parserLogGroupMembers(result.groups, args.cases, UNCLASSIFIED_PARSER_GROUP).map(row => row.case_id), ["a1", "b1"]);
  const payload = parserLogGroupsPayload(result.groups, args.cases);
  assert.equal(new Set([...payload.groups.flatMap(group => group.case_ids), ...payload.unclassified]).size, args.cases.length);
});
test("saving rejects empty, oversized, duplicate, mixed-vendor or invalid-case group drafts", () => {
  const args = input(); assert.equal(parserLogGroupsReady(args.groups, args.cases), true);
  assert.equal(parserLogGroupsReady([], args.cases), false);
  for (const changed of [
    [{ ...args.groups[0], case_ids: [] }], [{ ...args.groups[0], name: " " }], [{ ...args.groups[0], case_ids: ["hidden"] }],
    [{ ...args.groups[0], case_ids: ["a1", "b1"] }], [{ ...args.groups[0], case_ids: ["a1", "a1"] }],
    [args.groups[0], { ...args.groups[1], group_id: "a" }],
    Array.from({ length: PARSER_LOG_GROUP_LIMIT + 1 }, (_, index) => ({ ...args.groups[0], group_id: `g${index}` })),
  ]) {
    assert.equal(parserLogGroupsReady(changed, args.cases), false); assert.throws(() => parserLogGroupsPayload(changed, args.cases), /invalid_parser_log_groups/);
  }
});
test("confirmation payload keeps eligible rules but never resubmits failed proposals or internal status", () => {
  const args = input(); args.groups[1].generation_status = "failed"; args.groups[0].id = "INTERNAL"; args.groups[0].preview = "INTERNAL";
  const payload = parserLogGroupsPayload(args.groups, args.cases);
  assert.equal(payload.groups[0].rule, originalRule); assert.deepEqual(payload.groups[0].format_confirmation, { scope: true, framing: true });
  assert.equal(payload.groups[1].rule, undefined); assert.deepEqual(payload.groups[1].format_confirmation, { scope: false, framing: false });
  for (const group of payload.groups) assert.ok(Object.keys(group).every(key => ["group_id", "name", "waf_vendor", "case_ids", "target_rule_id", "rule", "format_confirmation"].includes(key)));
  assert.deepEqual(payload.unclassified, ["b1"]);
});
test("group save preserves untouched failed declarations but never sends their rejected rule as prepared", () => {
  const args = input();
  Object.assign(args.groups[1], { generation_status: "failed", content_scope: "body_only", framing: { kind: "terminal_marker", value: "/@/" } });
  const payload = parserLogGroupsPayload(args.groups, args.cases, { preserveFailedDeclarations: true });
  assert.equal(payload.groups[1].rule, undefined);
  assert.equal(payload.groups[1].content_scope, "body_only");
  assert.deepEqual(payload.groups[1].framing, args.groups[1].framing);
  assert.deepEqual(payload.groups[1].format_confirmation, { scope: true, framing: true });
  assert.equal(payload.groups[1].generation_status, undefined);
  const moved = moveParserLog({ ...args, caseId: "a2", targetGroupId: "b" });
  const changed = parserLogGroupsPayload(moved.groups, args.cases, { preserveFailedDeclarations: true });
  assert.equal(changed.groups[1].content_scope, undefined);
  assert.equal(changed.groups[1].framing, undefined);
  assert.deepEqual(changed.groups[1].format_confirmation, { scope: false, framing: false });
});
test("memory draft cache contains group edits only, restores invalidated rules correctly and is bounded to five sessions", () => {
  const value = sample(), args = input(value), key = parserLogGroupSnapshotKey(value, args.groups, args.cases);
  const moved = moveParserLog({ ...args, caseId: "a2", targetGroupId: "b" });
  const entry = parserLogGroupCacheEntry(key, moved.groups, args.groups), text = JSON.stringify(entry);
  assert.doesNotMatch(text, /raw_payload|Cookie|plain text|rule"|Synthetic reader|capture/);
  const restored = restoreParserLogGroupCache(entry, args.groups);
  assert.deepEqual(restored[0].case_ids, ["a1"]); assert.equal(restored[0].rule, undefined); assert.equal(restored[1].rule, undefined);
  assert.equal(restored[0].target_rule_id, "baseline-a"); assert.deepEqual(restored[0].format_confirmation, { scope: false, framing: false });
  assert.equal(restoreParserLogGroupCache(null, args.groups), null);
  const unchanged = restoreParserLogGroupCache(parserLogGroupCacheEntry(key, args.groups, args.groups), args.groups);
  assert.equal(unchanged[0].rule, originalRule);
  const store = new Map();
  for (let index = 0; index < 6; index++) rememberParserLogGroupDraft(store, `session${index}`, entry);
  assert.equal(store.size, 5); assert.equal(store.has("session0"), false);
  rememberParserLogGroupDraft(store, "session1", entry); rememberParserLogGroupDraft(store, "session6", entry);
  assert.equal(store.has("session1"), true); assert.equal(store.has("session2"), false);
});
test("snapshot fingerprints ignore source text but distinguish grouping, lock state and revision changes", () => {
  const value = sample(), args = input(value), key = parserLogGroupSnapshotKey(value, args.groups, args.cases);
  assert.equal(parserLogGroupSnapshotKey({ ...value }, JSON.parse(JSON.stringify(args.groups)), [...args.cases]), key);
  assert.equal(parserLogGroupSnapshotKey(value, args.groups, args.cases.map(item => ({ ...item, raw_payload: "CHANGED_PRIVATE_SOURCE" }))), key);
  assert.notEqual(parserLogGroupSnapshotKey({ ...value, revision: 5 }, args.groups, args.cases), key);
  assert.notEqual(parserLogGroupSnapshotKey({ ...value, rules_locked: true }, args.groups, args.cases), key);
  assert.notEqual(parserLogGroupSnapshotKey(value, args.groups.map(group => ({ ...group, name: "changed" })), args.cases), key);
});

function Page() {
  const source = buildSync({ entryPoints: [fileURLToPath(new URL("./ParserLogGroups.jsx", import.meta.url))], bundle: true, write: false, platform: "node", format: "cjs", packages: "external", jsx: "automatic", loader: { ".css": "empty" }, logLevel: "silent" }).outputFiles[0].text;
  const module = { exports: {} }; runInNewContext(source, { module, exports: module.exports, require: createRequire(import.meta.url), console, URL, setTimeout, clearTimeout, AbortController }); return module.exports.default;
}
test("group board exposes accessible move controls, selected raw text and one confirmation action without model calls", () => {
  let calls = 0; const html = renderToStaticMarkup(createElement(Page(), { session: sample(), profiles: [{ id: "synthetic-model" }], onModel() { calls++; }, onBuildParser() { calls++; } }));
  assert.equal(calls, 0); assert.match(html, /class="primary">파서 만들기/); assert.match(html, /그룹 이동/); assert.match(html, /draggable="true"/);
  assert.equal((html.match(/class="primary"/g) || []).length, 1);
  assert.match(html, /role="status" aria-live="polite"/); assert.match(html, /선택한 로그 원문/); assert.match(html, /synthetic/);
  assert.doesNotMatch(html, /HOLDOUT_PRIVATE|HIDDEN_CASE_NAME/);
});
test("group board escapes labels and payload while keeping the original text unchanged", () => {
  const value = sample(); value.groups[0].name = '<img src=x onerror="attack">'; value.cases[0].raw_payload = "<script>not executable</script>🙂/@/";
  const html = renderToStaticMarkup(createElement(Page(), { session: value }));
  assert.match(html, /&lt;img/); assert.match(html, /&lt;script&gt;/); assert.doesNotMatch(html, /<img|<script>/);
  assert.equal(value.cases[0].raw_payload, "<script>not executable</script>🙂/@/");
});
test("locked groups stay read-only and the board explains why model actions are unavailable", () => {
  const value = sample(); value.rules_locked = true; value.groups_confirmed = true;
  const html = renderToStaticMarkup(createElement(Page(), { session: value, onContinue() {} }));
  assert.match(html, /그룹 구성 고정/); assert.doesNotMatch(html, /draggable="true"|그룹 이동/); assert.match(html, /추출 결과 보기/);
  const needsModel = sample();
  needsModel.groups.forEach(group => { delete group.rule; });
  const withoutModel = renderToStaticMarkup(createElement(Page(), { session: needsModel }));
  assert.match(withoutModel, /검증된 내부 vLLM 프로필이 필요/);
});
test("re-entering the board restores an in-memory draft and blocks it when the saved revision changed", () => {
  const value = sample(), args = input(value), key = parserLogGroupSnapshotKey(value, args.groups, args.cases);
  const moved = moveParserLog({ ...args, caseId: "a2", targetGroupId: "b" }); moved.groups[0].name = "복원한 그룹";
  const store = new Map([[value.id, parserLogGroupCacheEntry(key, moved.groups, args.groups)]]);
  const html = renderToStaticMarkup(createElement(Page(), { session: value, draftStore: store, onConfirm() {} }));
  assert.match(html, /복원한 그룹/); assert.match(html, /변경사항 저장 전/); assert.match(html, /그룹 저장/); assert.doesNotMatch(html, /다른 곳에서 그룹을 변경했습니다/);
  const stale = renderToStaticMarkup(createElement(Page(), { session: { ...value, revision: 5 }, draftStore: store }));
  assert.match(stale, /복원한 그룹/); assert.match(stale, /다른 곳에서 그룹을 변경했습니다/); assert.match(stale, /최신 그룹 불러오기/);
  assert.doesNotMatch(stale, /draggable="true"/);
});
