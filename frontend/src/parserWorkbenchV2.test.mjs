import assert from "node:assert/strict";
import test from "node:test";
import { createRequire } from "node:module";
import { fileURLToPath } from "node:url";
import { runInNewContext } from "node:vm";
import { buildSync } from "esbuild";
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { expectationDraft, expectationPayload } from "./parserWorkbench.js";
import { explicitUncollected, workbenchV2Cases, parserLogPage, confirmedExcludedSpans, sourceSegments, latestGroupProposal, fixedRuleFailure, groupForCase, proposedFieldSpans, actualFieldSpans, parserFramingPayload, parserFramingDraftIssue } from "./parserWorkbenchV2.js";
import { parserWorkbenchApi } from "./parserWorkbenchApi.js";
import { readAppHash, writeAppHash } from "./appRoutes.js";
import { parserDraft, parserSuggestionDraft } from "./parserManagement.js";

function load(file, name = "default") {
  const source = buildSync({ entryPoints: [fileURLToPath(new URL(file, import.meta.url))], bundle: true, write: false, platform: "node", format: "cjs", packages: "external", jsx: "automatic", loader: { ".css": "empty" }, logLevel: "silent" }).outputFiles[0].text;
  const module = { exports: {} }; runInNewContext(source, { module, exports: module.exports, require: createRequire(import.meta.url), console, URL, setTimeout, clearTimeout, AbortController }); return module.exports[name];
}
const id = "11111111-1111-4111-8111-111111111111";
const rule = { schema_version: "parser-rule-proposal-v2", name: "본문 추출", content_scope: "body_only", framing: { kind: "none" }, match: { all: [{ kind: "starts_with", value: "{" }] }, extract: { kind: "raw_payload" }, capture: { line_endings: "actual", request_line_whitespace: "strict", skip_leading_blank_lines: false } };
const session = () => ({ id, workbench_version: 2, revision: 1, rules_locked: false, groups_confirmed: true, groups: [{ group_id: "format-a", rule_id: "rule-a", name: "본문 형식", waf_vendor: "Vendor A", case_ids: ["case-a"], rule, format_confirmation: { scope: false, framing: false } }], cases: [{ case_id: "case-a", case_name: "본문 안의 실제 문자열", waf_vendor: "Vendor A", role: "authoring", raw_payload: '{"message":"/@/ literal"}', candidate: { body: '{"message":"/@/ literal"}' }, field_states: { method: "unknown", body: "extracted" } }, { case_id: "case-heldout", case_name: "비공개 검증용", role: "holdout", heldout_hidden: true, raw_payload: "HELDOUT_PRIVATE" }], expectations: [] });

test("body-only does not imply uncollected without explicit independent scope confirmation", () => {
  const group = session().groups[0];
  assert.equal(explicitUncollected(group, "method"), false);
  assert.equal(explicitUncollected({ ...group, format_confirmation: { framing: true } }, "method"), false);
  assert.equal(explicitUncollected({ ...group, format_confirmation: { scope: true } }, "method"), true);
  assert.equal(explicitUncollected({ ...group, format_confirmation: { scope: true } }, "body"), false);
  assert.equal(explicitUncollected({ ...group, rule: { ...rule, content_scope: "http_partial" }, format_confirmation: { scope: true } }, "uri"), false);
});
test("uncollected expectation is explicit v2-only and is not equivalent to absent or unknown", () => {
  const expected = { method: { state: "uncollected" }, uri: { state: "absent" } };
  assert.equal(expectationDraft(expected).method.state, "unknown");
  const draft = expectationDraft(expected, { allowUncollected: true });
  assert.equal(draft.method.state, "uncollected");
  assert.throws(() => expectationPayload(draft), /invalid_parser_expectation/);
  assert.deepEqual(expectationPayload(draft, { allowUncollected: true }).method, { state: "uncollected" });
  assert.deepEqual(expectationPayload(draft, { allowUncollected: true }).uri, { state: "absent" });
  draft.body.state = "uncollected";
  assert.throws(() => expectationPayload(draft, { allowUncollected: true }), /invalid_parser_expectation/);
});
test("authoring preview merges per-case results but never includes held-out inputs", () => {
  const value = session(); value.preview = { items: [{ case_id: "case-a", selected_rule_id: "rule-a" }, { case_id: "case-heldout", candidate: { body: "PRIVATE" } }] };
  const cases = workbenchV2Cases(value);
  assert.equal(cases.length, 1); assert.equal(cases[0].selected_rule_id, "rule-a");
  assert.equal(workbenchV2Cases(value, true).length, 2);
  assert.equal(groupForCase(value, cases[0]).group_id, "format-a");
});
test("literal /@/ at any position including the end is untouched without verified boundary spans", () => {
  for (const raw of ["/@/before", "a/@/b", "tail/@/", "/@/a/@/b/@/"]) {
    const parts = sourceSegments(raw);
    assert.equal(parts.map(part => part.text).join(""), raw);
    assert.equal(parts.some(part => part.excluded), false);
  }
});
test("only server-eligible and source-verified boundary exclusions can be highlighted", () => {
  const row = { rule_id: "selected", runtime_eligible: true, source: { valid: true }, extraction: { excluded_spans: [[2, 5]] } };
  assert.deepEqual(confirmedExcludedSpans({ selected_rule_id: "selected", rule_diagnostics: [row] }), [{ start: 2, end: 5 }]);
  assert.deepEqual(confirmedExcludedSpans({ selected_rule_id: "selected", rule_diagnostics: [{ ...row, runtime_eligible: false }, { ...row, source: { valid: false } }] }), []);
  assert.deepEqual(confirmedExcludedSpans({ rule_diagnostics: [row] }), []);
  assert.deepEqual(confirmedExcludedSpans({ selected_rule_id: "other", rule_diagnostics: [row] }), []);
  const parts = sourceSegments("🙂x/@/y", [{ start: 0, end: 2 }], [{ start: 2, end: 5 }]);
  assert.equal(parts.map(part => part.text).join(""), "🙂x/@/y");
  assert.equal(parts.filter(part => part.excluded).map(part => part.text).join(""), "/@/");
});
test("failed proposals remain discoverable as drafts without becoming qualified rules", () => {
  const value = { group_attempts: [{ group_id: "g", status: "failed", attempts: [{ proposal: rule }, { proposal: null }] }] };
  assert.equal(latestGroupProposal(value, "g"), rule);
  assert.equal(latestGroupProposal(value, "other"), null);
});
test("unclassified authoring cases stay unclassified even when another rule happens to match", () => {
  const value = session(), row = { case_id: "unclassified", role: "authoring", selected_rule_id: "rule-a", group_ids: ["format-a"] };
  assert.equal(groupForCase(value, row), null);
  assert.equal(groupForCase(value, { ...row, role: "holdout" }).group_id, "format-a");
});
test("v2 request path highlighting uses verified path spans rather than including query text", () => {
  const diagnostic = { source: { valid: true }, parsed: { raw_source_spans: { path: [[4, 10]], request_target: [[4, 14]] } } };
  assert.deepEqual(proposedFieldSpans(diagnostic, "uri"), [{ start: 4, end: 10 }]);
  assert.deepEqual(proposedFieldSpans({ ...diagnostic, source: { valid: false } }, "uri"), []);
});
test("actual v2 path highlighting excludes the query even before expectations exist", () => {
  const item = { valid_source_spans: true, candidate: { raw_source_spans: { path: [[4, 9]], request_target: [[4, 13]] } } };
  assert.deepEqual(actualFieldSpans(item, "uri"), [{ start: 4, end: 9 }]);
  assert.deepEqual(actualFieldSpans({ ...item, valid_source_spans: false }, "uri"), []);
  assert.deepEqual(actualFieldSpans({ ...item, comparisons: [{ field: "uri", source_spans: [{ start: 4, end: 8 }] }] }, "uri"), [{ start: 4, end: 8 }]);
});
test("log list pagination never changes the selected detail and defaults to five rows", () => {
  const cases = Array.from({ length: 13 }, (_, index) => ({ case_id: `log-${index}` }));
  const first = parserLogPage(cases, "log-2");
  assert.equal(first.limit, 5); assert.equal(first.rows.length, 5); assert.equal(first.current.case_id, "log-2");
  const second = parserLogPage(cases, "log-2", 5);
  assert.equal(second.current.case_id, "log-2"); assert.equal(second.rows[0].case_id, "log-5"); assert.equal(second.index, 2);
  assert.equal(parserLogPage(cases, "log-2", 99).offset, 10);
});
test("filtering away the selected log chooses the first remaining log rather than stale raw data", () => {
  assert.equal(parserLogPage([{ case_id: "remaining" }], "excluded", 5).current.case_id, "remaining");
  assert.equal(parserLogPage([], "excluded").current, null);
});
test("unknown errors never echo arbitrary provider content in stage labels", () => {
  for (const english of [false, true]) assert.doesNotMatch(fixedRuleFailure("PRIVATE sk-secret", english), /PRIVATE|sk-secret/);
});
test("new preview, rule reads and groups remain audited admin JSON with revision guards", async () => {
  const previous = globalThis.fetch, calls = [];
  globalThis.fetch = async (url, options) => { calls.push({ url, options }); return { ok: true, json: async () => ({}), headers: new Headers() }; };
  try {
    await parserWorkbenchApi.preview(id, 7); await parserWorkbenchApi.rule(id, "rule one"); await parserWorkbenchApi.groups(id, [], 8, ["case-a"]); await parserWorkbenchApi.selectGroups(id, ["prepared"], 9);
    assert.equal(calls[0].url, `/api/v1/admin/parser-workbench/sessions/${id}/preview`);
    assert.deepEqual(JSON.parse(calls[0].options.body), { expected_revision: 7 });
    assert.match(calls[1].url, /rules\/.*\/rule%20one$/);
    assert.deepEqual(JSON.parse(calls[2].options.body).unclassified_case_ids, ["case-a"]);
    assert.equal(calls[3].url, `/api/v1/admin/parser-workbench/sessions/${id}/selection`);
    assert.deepEqual(JSON.parse(calls[3].options.body), { selected_group_ids: ["prepared"], expected_revision: 9 });
    assert.ok(calls.every(call => call.options.credentials === "include" && call.options.cache === "no-store"));
  } finally { globalThis.fetch = previous; }
});
test("normalization has a clean URL and survives browser navigation state", () => {
  const hash = writeAppHash({ page: "settings", settingsTab: "parsers", parserRoute: { view: "normalization" } });
  assert.equal(hash, "#configure/parsers/normalization"); assert.equal(readAppHash(hash).parserRoute.view, "normalization");
});
test("v2 review shows proposed versus selected rules without exposing hidden validation payload", () => {
  const Page = load("./ParserWorkbenchV2Review.jsx"), value = session();
  const html = renderToStaticMarkup(createElement(Page, { session: value }));
  assert.match(html, /정규화 결과/); assert.match(html, /실제 선택 규칙/); assert.match(html, /사람 확인 전/);
  assert.match(html, /로그 목록/); assert.match(html, /로그 목록 페이지/); assert.match(html, /이전 로그/); assert.match(html, /다음 로그/);
  assert.doesNotMatch(html, /pw-v2-case-buttons|pw-v2-case-list|생성용 입력/);
  assert.match(html, /\/@\/ literal/); assert.doesNotMatch(html, /HELDOUT_PRIVATE|비공개 검증용|수집 대상 아님 확인/);
  assert.doesNotMatch(html, /<mark[^>]*class="pw-excluded-source"/);
});
test("result and validation stages share source comparison and enforce the same holdout gate", () => {
  const Page = load("./ParserWorkbenchV2Review.jsx"), value = session();
  let html = renderToStaticMarkup(createElement(Page, { session: value, unified: true, onContinue() {}, onManageGroups() {} }));
  assert.match(html, /현재 상태와 다음 작업/);
  assert.match(html, /data-stage="result"/);
  assert.match(html, /로그 원문/);
  assert.doesNotMatch(html, /선택한 규칙 검증|HELDOUT_PRIVATE/);
  // A historical verify URL must not expose validation inputs before locking.
  html = renderToStaticMarkup(createElement(Page, { session: value, unified: true, validation: true }));
  assert.match(html, /현재 상태와 다음 작업/);
  assert.match(html, /data-stage="validation"/);
  assert.doesNotMatch(html, /HELDOUT_PRIVATE|비공개 검증용/);
  value.rules_locked = true;
  html = renderToStaticMarkup(createElement(Page, { session: value, unified: true, onBack() {} }));
  assert.match(html, /data-stage="validation"/);
  assert.doesNotMatch(html, /HELDOUT_PRIVATE/);
  value.cases[1].heldout_hidden = false;
  html = renderToStaticMarkup(createElement(Page, { session: value, unified: true }));
  assert.match(html, /별도 검증용/);
  assert.match(html, /HELDOUT_PRIVATE/);
  assert.doesNotMatch(html, />추출 확인<|선택한 규칙 검증/);
});

test("parsing settings review does not duplicate group editing or AI regrouping controls", () => {
  const Page = load("./ParserWorkbenchV2Groups.jsx"), value = session();
  let modelCalls = 0;
  const html = renderToStaticMarkup(createElement(Page, { session: value, settingsOnly: true, profiles: [{ id }], onModel() { modelCalls++; }, onSelectGroups() {} }));
  assert.match(html, /파싱 설정|로그 그룹/);
  assert.match(html, /확인 내용 저장/);
  assert.match(html, /확인할 설정 선택/);
  assert.doesNotMatch(html, /형식과 규칙|형식 이동|형식 추가|빈 형식 삭제|AI로 형식 찾기|형식 다시 찾기|새 형식 이름/);
  assert.doesNotMatch(html, /HELDOUT_PRIVATE|비공개 검증용/);
  assert.equal(modelCalls, 0);
});

test("raw HTML payload is escaped in normalized values and original text", () => {
  const Page = load("./ParserWorkbenchV2Review.jsx"), value = session(); value.cases[0].raw_payload = "<script>not executable</script>"; value.cases[0].candidate.body = value.cases[0].raw_payload;
  const html = renderToStaticMarkup(createElement(Page, { session: value }));
  assert.match(html, /&lt;script&gt;/); assert.doesNotMatch(html, /<script>/);
});
function bodyOnlySession(raw, { confirmed = false, bodyState = "extracted", parseStatus = "partial" } = {}) {
  const value = session(), item = value.cases[0];
  const states = { method: confirmed ? "not_collected" : "needs_confirmation", body: bodyState };
  const parsed = { parse_status: parseStatus, method: null, uri: null, protocol: null, headers: {}, query: [], body: raw,
    normalization: { content_scope: "body_only", scope_confirmed: confirmed, field_states: states } };
  value.groups[0].format_confirmation = { scope: confirmed, framing: false };
  Object.assign(item, { raw_payload: raw, candidate: parsed, proposed_rule_ids: ["rule-a"], selected_rule_id: confirmed ? "rule-a" : null,
    field_states: { method: confirmed ? "uncollected" : "unknown", body: bodyState },
    rule_diagnostics: [{ rule_id: "rule-a", content_scope: "body_only", format_confirmation: { scope: confirmed },
      source: { valid: true }, runtime_eligible: confirmed, parsed }] });
  return value;
}
test("body-only review preserves a long non-JSON multipart body in both text viewers without parsing inner part headers as HTTP fields", () => {
  const Page = load("./ParserWorkbenchV2Review.jsx");
  const raw = '------SyntheticBoundary\r\nContent-Disposition: form-data; name="sample"\r\n\r\n' + "가🙂A".repeat(1600) + '<script>literal only</script>/@/';
  const value = bodyOnlySession(raw), html = renderToStaticMarkup(createElement(Page, { session: value }));
  const escaped = renderToStaticMarkup(createElement("span", null, raw)).slice(6, -7);
  const literal = `<span data-source-start="0">${escaped}</span>`;
  assert.equal(html.split(literal).length - 1, 2);
  assert.match(html, /본문 전용 초안입니다/); assert.match(html, /텍스트와 multipart도 가능/);
  assert.doesNotMatch(html, /<script>|수집 대상 아님 확인|HTTP 정보 미수집과 본문 추출 실패는 구분합니다/);
  assert.equal(value.groups[0].format_confirmation.scope, false);
  assert.equal(value.cases[0].candidate.headers && Object.keys(value.cases[0].candidate.headers).length, 0);
});
test("confirmed body-only extraction explains incomplete HTTP context without relabeling every partial result", () => {
  const Page = load("./ParserWorkbenchV2Review.jsx"), value = bodyOnlySession("plain body /@/ 그대로", { confirmed: true });
  const html = renderToStaticMarkup(createElement(Page, { session: value }));
  assert.match(html, /본문 전용입니다/); assert.match(html, /텍스트와 multipart 본문도 그대로/);
  assert.match(html, /HTTP 정보 미수집과 본문 추출 실패는 구분합니다/);
  assert.match(html, /수집 대상 아님 확인/);
  const failed = bodyOnlySession("plain body", { confirmed: true, bodyState: "extraction_failed" });
  const failedHtml = renderToStaticMarkup(createElement(Page, { session: failed }));
  assert.match(failedHtml, /추출 실패/);
  assert.doesNotMatch(failedHtml, /HTTP 정보 미수집과 본문 추출 실패는 구분합니다/);
});
test("body-only hints follow the displayed rule rather than a different group draft", () => {
  const Page = load("./ParserWorkbenchV2Review.jsx"), value = bodyOnlySession("GET /sample HTTP/1.1\r\n\r\n", { confirmed: true });
  const item = value.cases[0], parsed = { method: "GET", uri: "/sample", protocol: "HTTP/1.1", body: "", parse_status: "partial" };
  Object.assign(item, { proposed_rule_ids: [], selected_rule_id: "http-rule", candidate: parsed,
    rule_diagnostics: [{ rule_id: "http-rule", content_scope: "http_request", source: { valid: true }, parsed }] });
  const html = renderToStaticMarkup(createElement(Page, { session: value }));
  assert.doesNotMatch(html, /pw-body-only-guidance|본문 전용입니다|본문 전용 초안입니다|HTTP 정보 미수집과 본문 추출 실패는 구분합니다/);
  assert.match(html, /GET/);
});
test("new framing draft preserves literal tokens and only normalizes empty edit controls to null", () => {
  const layout = { kind: "capture_layout", line_separator: "#015#012", terminal_marker: "/@/" };
  assert.deepEqual(parserFramingPayload(layout), layout);
  assert.equal(parserFramingDraftIssue(layout, "http_request"), null);
  assert.deepEqual(parserFramingPayload({ kind: "capture_layout", line_separator: "", terminal_marker: "/@/" }), { kind: "capture_layout", line_separator: null, terminal_marker: "/@/" });
  const legacy = { kind: "terminal_marker", value: "/@/" };
  assert.equal(parserFramingPayload(legacy), legacy); assert.equal(parserFramingDraftIssue(legacy, "body_only"), null);
  assert.equal(parserFramingDraftIssue({ ...layout, line_separator: "/@/" }, "http_request"), null);
  assert.equal(parserFramingDraftIssue({ ...layout, line_separator: null }, "body_only"), null);
  assert.equal(parserFramingDraftIssue(layout, "body_only"), "capture_layout_body_separator");
  assert.equal(parserFramingDraftIssue({ ...layout, line_separator: "", terminal_marker: "" }, "http_request"), "capture_layout_empty");
  for (const line_separator of [" #015#012", "#015#012 "]) {
    assert.equal(parserFramingDraftIssue({ ...layout, line_separator }, "http_request"), null);
    assert.equal(parserFramingPayload({ ...layout, line_separator }).line_separator, line_separator);
  }
  for (const line_separator of ["\r\n", " ", "\u2028", "\ud800", "x".repeat(65)]) {
    assert.equal(parserFramingDraftIssue({ ...layout, line_separator }, "http_request"), "capture_layout_invalid_literal");
  }
  assert.equal(parserFramingDraftIssue({ ...layout, terminal_marker: "x".repeat(257) }, "http_request"), "capture_layout_invalid_literal");
  assert.equal(parserFramingDraftIssue({ ...layout, line_separator: "@" }, "http_request"), "capture_layout_ambiguous");
});
test("framing summary describes custom tokens without interpreting payload content or approving the draft", () => {
  const Summary = load("./ParserRuleEditor.jsx", "ParserFramingSummary"), framing = { kind: "capture_layout", line_separator: "#015#012", terminal_marker: "/@/" };
  const html = renderToStaticMarkup(createElement(Summary, { framing }));
  assert.match(html, /수집 표기 검토/); assert.match(html, /줄\/필드 구분/); assert.match(html, /<code>&quot;#015#012&quot;<\/code>/); assert.match(html, /<code>&quot;\/@\/&quot;<\/code>/); assert.match(html, /확인 전/);
  const malicious = renderToStaticMarkup(createElement(Summary, { framing: { ...framing, terminal_marker: "<script>literal</script>" }, confirmed: true }));
  assert.match(malicious, /&lt;script&gt;/); assert.doesNotMatch(malicious, /<script>/); assert.match(malicious, /확인됨/);
  assert.equal(renderToStaticMarkup(createElement(Summary, { framing: { kind: "none" } })), "");
});
test("framing summary quotes exact spaces and literal backslashes without changing saved tokens", () => {
  const Summary = load("./ParserRuleEditor.jsx", "ParserFramingSummary");
  const framing = { kind: "capture_layout", line_separator: String.raw`\r\n`, terminal_marker: " /@/ " };
  const before = JSON.stringify(framing), html = renderToStaticMarkup(createElement(Summary, { framing }));
  assert.ok(html.includes(`<code>&quot;\\\\r\\\\n&quot;</code>`));
  assert.ok(html.includes("<code>&quot; /@/ &quot;</code>"));
  assert.equal(JSON.stringify(framing), before);
  assert.deepEqual(JSON.parse(JSON.stringify(parserFramingPayload(framing))), framing);
  assert.equal(parserFramingDraftIssue(framing, "http_request"), null);
  assert.equal(parserFramingDraftIssue({ ...framing, line_separator: "\r\n" }, "http_request"), "capture_layout_invalid_literal");
});
test("capture notation edit fields explain device-added framing and keep body-only restrictions explicit", () => {
  const Fields = load("./ParserRuleEditor.jsx", "ParserCaptureLayoutFields");
  const framing = { kind: "capture_layout", line_separator: "#015#012", terminal_marker: "/@/" };
  const html = renderToStaticMarkup(createElement(Fields, { framing, scope: "http_request", onChange() {} }));
  assert.match(html, /줄\/필드 구분 표기/); assert.match(html, /value="#015#012"/); assert.match(html, /value="\/@\/"/);
  assert.match(html, /장비가 붙인 구분 표기로 확인한 뒤/); assert.match(html, /끝 표시는 있을 때만 제외/);
  assert.match(html, /실제 줄바꿈은 별도 표기가 필요 없/); assert.match(html, /문자 \\r\\n은 역슬래시까지/); assert.match(html, /앞뒤 공백까지 입력/);
  const body = renderToStaticMarkup(createElement(Fields, { framing: { ...framing, line_separator: null }, scope: "body_only", onChange() {} }));
  assert.match(body, /본문 전용에서는 끝 표시만 지정/); assert.match(body, /본문의 줄\/필드 구분 표기는 바꾸지/);
  assert.match(body, /앞뒤 공백도 설정의 일부/);
});
test("review shows framing for the displayed rule and distinguishes empty captured body without inventing missing request content", () => {
  const Page = load("./ParserWorkbenchV2Review.jsx"), value = bodyOnlySession("", { confirmed: true, bodyState: "absent" });
  value.groups[0].rule = { ...rule, schema_version: "parser-rule-proposal-v3", framing: { kind: "capture_layout", line_separator: null, terminal_marker: "/@/" } };
  const item = value.cases[0]; item.rule_diagnostics[0].format_confirmation.framing = true;
  const html = renderToStaticMarkup(createElement(Page, { session: value }));
  assert.match(html, /수집된 본문 내용 없음/); assert.match(html, /pw-framing-summary/); assert.match(html, /끝 표시/); assert.match(html, /<code>&quot;\/@\/&quot;<\/code>/);
  assert.doesNotMatch(html, /원래 요청에 본문이 없|본문이 없는 요청|빈 요청/);
  const actual = { body: "", parse_status: "partial" }; item.candidate = actual; item.proposed_rule_ids = []; item.selected_rule_id = "legacy";
  item.field_states = { body: "unknown" }; item.rule_diagnostics = [{ rule_id: "legacy", content_scope: "http_request", parsed: actual, source: { valid: true } }];
  const fallback = renderToStaticMarkup(createElement(Page, { session: value }));
  assert.doesNotMatch(fallback, /pw-framing-summary|수집된 본문 내용 없음/);
});
test("extraction help distinguishes raw body text from actual JSON envelopes without auto-confirming scope", () => {
  const Help = load("./ParserRuleEditor.jsx", "ParserExtractionHelp");
  const raw = renderToStaticMarkup(createElement(Help, { kind: "raw_payload", scope: "body_only", isV2: true }));
  assert.match(raw, /일반 텍스트와 multipart 본문도 지원/); assert.match(raw, /JSON으로 바꾸지 않고/); assert.match(raw, /확인은 별도로 저장/);
  const json = renderToStaticMarkup(createElement(Help, { kind: "json_string", scope: "body_only", isV2: true }));
  assert.match(json, /실제 JSON이고 요청 문자열이 키 안에 있을 때만/); assert.match(json, /본문이 텍스트라면 payload 전체/);
  const http = renderToStaticMarkup(createElement(Help, { kind: "raw_payload", scope: "http_request", isV2: true }));
  assert.doesNotMatch(http, /본문 전용|수집 대상 아님/);
  assert.equal(renderToStaticMarkup(createElement(Help, { kind: "between_markers", scope: "body_only", isV2: true })), "");
});
test("source chooser makes clear that payload content need not be JSON", () => {
  const Page = load("./ParserWorkbenchInput.jsx"), html = renderToStaticMarkup(createElement(Page, { catalog: { parser_versions: [], dataset_versions: [], test_runs: [] } }));
  assert.match(html, /payload는 JSON이 아니어도 됩니다/); assert.match(html, /일반 텍스트와 multipart 본문도 사용할 수 있습니다/);
});
test("proposed extraction never borrows the actually selected rule's parsed content", () => {
  const Page = load("./ParserWorkbenchV2Review.jsx"), value = session(), item = value.cases[0];
  item.proposed_rule_ids = ["rule-a"]; item.selected_rule_id = "other-rule";
  item.candidate = { body: "ACTUAL_DIFFERENT_CONTENT" };
  item.rule_diagnostics = [{ rule_id: "other-rule", runtime_eligible: true, source: { valid: true }, parsed: { body: "ACTUAL_DIFFERENT_CONTENT" } }, { rule_id: "rule-a", runtime_eligible: false, source: { valid: true }, parsed: { body: "OWN_PROPOSED_CONTENT", normalization: { field_states: { body: "extracted" } } } }];
  const html = renderToStaticMarkup(createElement(Page, { session: value }));
  assert.match(html, /OWN_PROPOSED_CONTENT/); assert.doesNotMatch(html, /ACTUAL_DIFFERENT_CONTENT/);
  assert.match(html, /규칙과 검사 상세/); assert.match(html, /제안 추출 \/ 초안/);
});
test("v2 format confirmations are independent unchecked controls, not inferred from /@/", () => {
  const Page = load("./ParserWorkbenchV2Groups.jsx"), value = session(); value.groups[0].rule = { ...rule, framing: { kind: "terminal_marker", value: "/@/" } };
  const html = renderToStaticMarkup(createElement(Page, { session: value, profiles: [{ id }] }));
  assert.equal((html.match(/type="checkbox"/g) || []).length, 2);
  assert.doesNotMatch(html, /checked=""/); assert.match(html, /실제 값이 아닌 수집 경계/); assert.match(html, /이 로그 형식에서 장비가 붙인 구분 표기로 확인한 뒤 처리/);
  assert.doesNotMatch(html, /pw-framing-summary/);
});
test("format confirmation supports capture layouts without mislabeling them as legacy reserved separators", () => {
  const Page = load("./ParserWorkbenchV2Groups.jsx"), value = session();
  value.groups[0].rule = { ...rule, schema_version: "parser-rule-proposal-v3", framing: { kind: "capture_layout", line_separator: "#015#012", terminal_marker: "/@/" } };
  const html = renderToStaticMarkup(createElement(Page, { session: value, profiles: [{ id }] }));
  assert.match(html, /구분 표기와 끝 표시/); assert.match(html, /<code>&quot;#015#012&quot;<\/code>/); assert.match(html, /이 로그 형식에서 장비가 붙인 수집 표기/);
  assert.doesNotMatch(html, /예약 구분자이며 실제 값과 구분됨|checked=""/);
  assert.match(html, /pw-group-layout-facts/); assert.match(html, /<dd><div class="pw-framing-summary"/);
});
test("v3 bundles cannot be cloned or suggested by the legacy v1 options editor", () => {
  const version = { engine_version: "vendor-payload-v3", options: { rule_count: 2 } };
  assert.throws(() => parserDraft(version), /parser_new_workbench_required/);
  assert.equal(parserSuggestionDraft({}, version), null);
  const Facts = load("./LegacyParserManagement.jsx", "ParserVersionFacts");
  const html = renderToStaticMarkup(createElement(Facts, { version }));
  assert.match(html, /벤더별 규칙 묶음/); assert.match(html, /새 규칙 작업/); assert.doesNotMatch(html, /줄바꿈/);
});
test("normalization is read-only and never offers freeform output field editing", () => {
  const Page = load("./ParserNormalizationContract.jsx"); const html = renderToStaticMarkup(createElement(Page, { contract: { schema_version: "payload-normalization-v1", fields: [{ name: "body", label_ko: "본문", label_en: "Body", description_ko: "수집된 본문", type: "string" }], states: [], scopes: [] } }));
  assert.match(html, /읽기 전용/); assert.match(html, /입력 스키마와는 별개/); assert.match(html, /본문/); assert.doesNotMatch(html, /<input|<textarea|필드 추가/);
});
