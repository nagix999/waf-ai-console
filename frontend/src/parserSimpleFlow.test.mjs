import assert from "node:assert/strict";
import test from "node:test";
import { createRequire } from "node:module";
import { fileURLToPath } from "node:url";
import { runInNewContext } from "node:vm";
import { buildSync } from "esbuild";
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { preparedReviewSelection, reviewableExpectationFields } from "./ParserReadReviewState.js";
import { parserWorkbenchApi } from "./parserWorkbenchApi.js";

const prepared = { group_id: "ready", name: "읽을 수 있는 로그", generation_status: "generated", rule: { content_scope: "body_only", framing: { kind: "none" } } };
const failed = { group_id: "failed", name: "다시 만들 로그", generation_status: "failed" };
const waiting = { group_id: "waiting", name: "아직 만들지 않은 로그" };

test("simple review proposes only prepared whole groups without redefining a server null selection", () => {
  const value = { groups: [prepared, failed, waiting], selected_group_ids: null, rules_locked: false };
  assert.deepEqual(preparedReviewSelection(value), { ids: ["ready"], proposed: true });
  assert.equal(value.selected_group_ids, null, "Showing a proposal must not silently persist selection");
  assert.equal(preparedReviewSelection({ groups: [] }).ids.length, 0);
});

test("explicit selection remains authoritative and copied rather than mutated", () => {
  const value = { groups: [prepared, failed], selected_group_ids: ["ready"], rules_locked: false };
  const result = preparedReviewSelection(value);
  assert.deepEqual(result, { ids: ["ready"], proposed: false });
  result.ids.push("failed"); assert.deepEqual(value.selected_group_ids, ["ready"]);
  assert.deepEqual(preparedReviewSelection({ ...value, selected_group_ids: [] }), { ids: [], proposed: false });
});

test("locked historical null selection retains all groups instead of hiding failed or excluded history", () => {
  assert.deepEqual(preparedReviewSelection({ groups: [prepared, failed], selected_group_ids: null, rules_locked: true }), { ids: ["ready", "failed"], proposed: false });
});

test("per-log human confirmation accepts source-verified extracted values and preserves unconfirmed missing fields", () => {
  const values = { method: "GET", uri: "/catalog", protocol: "HTTP/1.1", headers: [], query: [], body: null };
  const states = { method: "extracted", uri: "extracted", protocol: "extracted", headers: "absent", query: "uncollected", body: "unknown" };
  const spans = { method: [{ start: 0, end: 3 }], uri: [{ start: 4, end: 12 }], protocol: [{ start: 13, end: 21 }] };
  const result = reviewableExpectationFields({ values, states, spans, rawLength: 24 });
  assert.deepEqual(result.accepted, ["method", "uri", "protocol"]);
  assert.deepEqual(result.fields.method, { state: "present", value: "GET" });
  for (const field of ["headers", "query", "body"]) assert.deepEqual(result.fields[field], { state: "unknown" });
});

test("per-log confirmation never approves unverified, out-of-range or zero-width candidates", () => {
  for (const range of [[], [{ start: -1, end: 4 }], [{ start: 0, end: 21 }], [{ start: 2, end: 2 }], [{ start: 0.5, end: 3 }]]) {
    const result = reviewableExpectationFields({ values: { body: "text" }, states: { body: "extracted" }, spans: { body: range }, rawLength: 20 });
    assert.deepEqual(result.accepted, []); assert.equal(result.fields.body.state, "unknown");
  }
});

test("per-log confirmation preserves previous manual absent or uncollected answers without inventing new ones", () => {
  const existing = { method: { state: "uncollected" }, body: { state: "absent" } };
  const result = reviewableExpectationFields({ values: {}, states: {}, spans: {}, existing, rawLength: 20 });
  assert.deepEqual(result.fields.method, existing.method); assert.deepEqual(result.fields.body, existing.body);
  assert.notEqual(result.fields.method, existing.method); assert.deepEqual(result.accepted, []);
});

test("per-log convenience never overwrites a human correction with a different current extraction", () => {
  const existing = { uri: { state: "present", value: "/corrected" } };
  const result = reviewableExpectationFields({ values: { uri: "/wrong" }, states: { uri: "extracted" }, spans: { uri: [{ start: 4, end: 10 }] }, existing, rawLength: 25 });
  assert.deepEqual(result.fields.uri, existing.uri); assert.deepEqual(result.accepted, []);
});

test("per-log confirmation copies ordered duplicate header values rather than sharing mutable pairs", () => {
  const headers = [{ name: "X-Test", value: "one" }, { name: "X-Test", value: "two" }];
  const result = reviewableExpectationFields({ values: { headers }, states: { headers: "extracted" }, spans: { headers: [{ start: 0, end: 30 }] }, rawLength: 30 });
  assert.deepEqual(result.accepted, ["headers"]); assert.deepEqual(result.fields.headers.value, headers);
  result.fields.headers.value[0].value = "changed"; assert.equal(headers[0].value, "one");
});

test("inline group confirmation is one revisioned no-store request without rewriting other groups", async () => {
  const previous = globalThis.fetch, calls = [];
  globalThis.fetch = async (url, options) => { calls.push({ url, options }); return { ok: true, json: async () => ({}), headers: new Headers() }; };
  try {
    await parserWorkbenchApi.groupConfirmation("work one", "group / one", { expected_revision: 9, scope: true, framing: false });
    assert.equal(calls.length, 1);
    assert.equal(calls[0].url, "/api/v1/admin/parser-workbench/sessions/work%20one/groups/group%20%2F%20one/confirmation");
    assert.deepEqual(JSON.parse(calls[0].options.body), { expected_revision: 9, scope: true, framing: false });
    assert.equal(calls[0].options.credentials, "include"); assert.equal(calls[0].options.cache, "no-store");
  } finally { globalThis.fetch = previous; }
});

function load(file, exportName = "default") {
  const source = buildSync({ entryPoints: [fileURLToPath(new URL(file, import.meta.url))], bundle: true, write: false, platform: "node", format: "cjs", packages: "external", jsx: "automatic", loader: { ".css": "empty" }, logLevel: "silent" }).outputFiles[0].text;
  const module = { exports: {} }; runInNewContext(source, { module, exports: module.exports, require: createRequire(import.meta.url), console, URL, setTimeout, clearTimeout, AbortController }); return module.exports[exportName];
}

test("advanced edits preserve another failed group's declared scope, framing and confirmation", () => {
  const payload = load("./ParserAdvancedEdit.jsx", "parserAdvancedGroupsPayload");
  const rule = { schema_version: "parser-rule-proposal-v2", name: "본문 추출", content_scope: "body_only", framing: { kind: "none" }, match: { all: [{ kind: "starts_with", value: "{" }] }, extract: { kind: "raw_payload" } };
  const failedGroup = { group_id: "failed", name: "다시 만들 그룹", waf_vendor: "Vendor A", case_ids: ["case-b"], generation_status: "failed", content_scope: "body_only", framing: { kind: "terminal_marker", value: "/@/" }, format_confirmation: { scope: true, framing: true } };
  const value = { groups: [{ group_id: "edited", name: "수정할 그룹", waf_vendor: "Vendor A", case_ids: ["case-a"], rule, format_confirmation: { scope: true, framing: true } }, failedGroup],
    cases: [{ case_id: "case-a", role: "authoring", waf_vendor: "Vendor A" }, { case_id: "case-b", role: "authoring", waf_vendor: "Vendor A" }], unclassified_case_ids: [] };
  const changedRule = { ...rule, name: "수정한 본문 추출" };
  const result = JSON.parse(JSON.stringify(payload(value, "edited", changedRule, "prior-rule")));
  const edited = result.groups.find(group => group.group_id === "edited"), retained = result.groups.find(group => group.group_id === "failed");
  assert.deepEqual(edited.rule, changedRule); assert.equal(edited.target_rule_id, "prior-rule");
  assert.deepEqual(edited.format_confirmation, { scope: false, framing: false });
  assert.equal(retained.content_scope, failedGroup.content_scope); assert.deepEqual(retained.framing, failedGroup.framing);
  assert.deepEqual(retained.format_confirmation, failedGroup.format_confirmation);
  assert.equal(Object.hasOwn(retained, "rule"), false); assert.equal(Object.hasOwn(retained, "generation_status"), false);
  assert.deepEqual(value.groups[0].format_confirmation, { scope: true, framing: true }, "Serializing edits must not mutate the original session");
});

function reviewSession() {
  return { id: "11111111-1111-4111-8111-111111111111", workbench_version: 2, revision: 3, groups_confirmed: true, rules_locked: false,
    selected_group_ids: null, groups: [{ ...prepared, rule_id: "ready", case_ids: ["visible"], format_confirmation: { scope: false, framing: false } }, { ...failed, case_ids: ["failed-log"] }],
    cases: [{ case_id: "visible", case_name: "확인할 본문", role: "authoring", raw_payload: "body text", candidate: { body: "body text" }, field_states: { body: "extracted" } },
      { case_id: "failed-log", case_name: "다시 만들 본문", role: "authoring", raw_payload: "unread" },
      { case_id: "heldout", case_name: "HIDDEN_CASE_NAME", role: "holdout", heldout_hidden: true, raw_payload: "HIDDEN_RAW_PAYLOAD" }], expectations: [] };
}

test("review keeps group selection and collection confirmation inline with one field selection entry", () => {
  const Page = load("./ParserWorkbenchV2Review.jsx"), value = reviewSession();
  const html = renderToStaticMarkup(createElement(Page, { session: value, unified: true, onConfirmGroup() {}, onSelectGroups() {}, onModel() {}, onManageFormats() {} }));
  assert.match(html, /현재 상태와 다음 작업/); assert.match(html, /<summary>검증 대상 1개 그룹<\/summary>/); assert.match(html, /<summary>도구<\/summary>/);
  assert.match(html, /pw-simple-checks/); assert.match(html, /본문 수집 확인/);
  assert.doesNotMatch(html, /pw-field-value-button|작업 메뉴|선택 완료|<dialog[^>]*open/);
  assert.doesNotMatch(html, /추출값이 맞음/, "An unverified model value must not offer one-click confirmation");
  assert.match(html, /추출된 필드/); assert.match(html, /올바른 추출값 지정/);
  assert.doesNotMatch(html, /확인할 설정 선택|완료하지 못한 설정 다시 만들기|>파싱 설정<|HIDDEN_CASE_NAME|HIDDEN_RAW_PAYLOAD/);
});

test("inline run settings retain explicit consent and the validated profile gate", () => {
  const Setup = load("./ParserModelSetup.jsx"), base = { kind: "generate", profiles: [{ id: "profile-a", name: "검증된 내부 모델" }],
    profileId: "profile-a", consent: false, useCodeFirst: true, autoRegroup: true, groupCount: 3,
    onProfileChange() {}, onConsentChange() {}, onAutoRegroupChange() {}, onSubmit() {}, onCancel() {} };
  const render = change => renderToStaticMarkup(createElement(Setup, { ...base, ...change }));
  const html = render({});
  assert.match(html, /pw-model-setup/); assert.match(html, /처리하지 못한 그룹의 생성용 원문과 Cookie 전체/);
  assert.match(html, /별도 검증용 로그와 참고 판정은 보내지 않습니다/); assert.doesNotMatch(html, /<dialog/);
  assert.match(html, /자동 보완 켜짐 \/ 추가 호출 최대 16회/);
  assert.match(html, /3개 그룹 \/ 전체 모델 호출 최대 21회/);
  assert.match(render({ autoRegroup: false }), /전체 모델 호출 최대 5회/);
  assert.match(render({ autoRegroup: false }), /자동 보완 꺼짐/);
  assert.match(render({ useCodeFirst: false }), /파서 초안을 만듭니다/);
  assert.match(html.match(/<button[^>]*class="primary"[^>]*>/)[0], /disabled/);
  assert.doesNotMatch(render({ consent: true }).match(/<button[^>]*class="primary"[^>]*>/)[0], /disabled/);
  assert.match(render({ consent: true, profileId: "not-validated" }).match(/<button[^>]*class="primary"[^>]*>/)[0], /disabled/);
});

test("inline parser editing pins the selected source while leaving its form readable", () => {
  const Page = load("./ParserWorkbenchV2Review.jsx"), value = reviewSession();
  const html = renderToStaticMarkup(createElement(Page, { session: value, unified: true,
    quickEditPanel: createElement("form", { "aria-label": "장비 표시 수정" }, createElement("input", { defaultValue: "#015#012" })) }));
  assert.match(html, /저장하거나 취소하면 다른 로그로 이동할 수 있습니다/);
  assert.match(html, /<select[^>]*aria-label="로그 목록 페이지"[^>]*disabled/);
  assert.match(html, /<button[^>]*disabled[^>]*aria-label="다음 로그"/);
  assert.match(html, /<button[^>]*disabled[^>]*title="본문:/);
  assert.match(html, /<form aria-label="장비 표시 수정"><input value="#015#012"\/><\/form>/);
  assert.match(html, /선택한 payload 원문/);
});

test("a saved candidate retains its next action while viewing an excluded failed group", () => {
  const Page = load("./ParserWorkbenchV2Review.jsx"), value = reviewSession();
  value.rules_locked = true; value.selected_group_ids = ["ready"];
  value.workflow_summary = { version: "parser-workflow-v1", revision: value.revision, state: "saved", stage: "saved",
    next_action: { kind: "create_official_test" }, can_save: false, blockers: [], production_applied: false };
  value.cases[2] = { case_id: "heldout", role: "holdout", heldout_hidden: false, raw_payload: "synthetic capture",
    case_name: "제외한 그룹의 기록", group_ids: ["failed"] };
  const html = renderToStaticMarkup(createElement(Page, { session: value, unified: true, onModel() {} }));
  assert.match(html, /pw-task-generation-detail/);
  assert.match(html, /<button[^>]*class="primary"[^>]*>공식 테스트/);
  assert.doesNotMatch(html, /이 그룹만 다시 생성/);
});

test("simple review offers per-log confirmation only for source-verified extracted values", () => {
  const Page = load("./ParserWorkbenchV2Review.jsx"), value = reviewSession();
  value.cases[0].valid_source_spans = true;
  value.cases[0].candidate.raw_source_spans = { body: [[0, 9]] };
  const html = renderToStaticMarkup(createElement(Page, { session: value, unified: true, onSaveExpectation() {} }));
  assert.match(html, /추출값이 맞음/);
});

test("body-only preview distinguishes an unconfirmed collection scope from a failed HTTP field", () => {
  const Page = load("./ParserWorkbenchV2Review.jsx"), value = reviewSession();
  value.cases[0].proposed_rule_ids = ["ready"];
  value.cases[0].rule_diagnostics = [{ rule_id: "ready", source: { valid: true }, parsed: { body: "body text",
    normalization: { field_states: { method: "not_collected", body: "extracted" } } } }];
  const render = () => renderToStaticMarkup(createElement(Page, { session: value, unified: true, onConfirmGroup() {} }));
  assert.match(render(), /수집 범위 확인 전/); assert.doesNotMatch(render(), /수집 대상 아님 확인/);
  value.groups[0].format_confirmation.scope = true;
  assert.match(render(), /수집 대상 아님 확인/);
});

test("partial-result validation is offered only for a current server state and prepared confirmed groups", () => {
  const Page = load("./ParserWorkbenchV2Review.jsx"), value = reviewSession();
  value.groups[0].format_confirmation.scope = true;
  value.workflow_summary = { version: "parser-workflow-v1", revision: value.revision, state: "generation_partial",
    stage: "generation", next_action: { kind: "review_generation" }, can_save: false, blockers: [] };
  const render = () => renderToStaticMarkup(createElement(Page, { session: value, unified: true }));
  assert.match(render(), /<button[^>]*class="primary"[^>]*>준비된 그룹으로 별도 검증/);
  value.groups[0].format_confirmation.scope = false;
  assert.doesNotMatch(render(), /<button[^>]*class="primary"[^>]*>준비된 그룹으로 별도 검증/);
  value.groups[0].format_confirmation.scope = true;
  value.revision++;
  assert.doesNotMatch(render(), /<button[^>]*class="primary"[^>]*>준비된 그룹으로 별도 검증/);
  assert.doesNotMatch(render(), /<button[^>]*class="primary"[^>]*>테스트용 파서 저장/);
});
