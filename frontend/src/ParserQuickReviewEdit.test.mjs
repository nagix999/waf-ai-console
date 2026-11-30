import assert from "node:assert/strict";
import test from "node:test";
import { createRequire } from "node:module";
import { fileURLToPath } from "node:url";
import { runInNewContext } from "node:vm";
import { buildSync } from "esbuild";
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { parserQuickFramingValues, parserQuickReviewDraft } from "./ParserQuickReviewEditState.js";

function rule(overrides = {}) {
  return { schema_version: "parser-rule-proposal-v3", name: "본문 확인", content_scope: "http_request",
    framing: { kind: "none" }, match: { all: [{ kind: "starts_with", value: "GET " }] }, extract: { kind: "raw_payload" },
    capture: { line_endings: "actual", request_line_whitespace: "strict", skip_leading_blank_lines: false }, reason_ko: "", limitations_ko: "", ...overrides };
}

test("quick framing edits preserve exact literal spaces and backslashes without changing the source rule", () => {
  const source = rule(), snapshot = JSON.stringify(source);
  const result = parserQuickReviewDraft(source, { kind: "framing", lineSeparator: " /@/ ", terminalMarker: "" });
  assert.equal(result.issue, null); assert.equal(result.changed, true);
  assert.deepEqual(result.rule.framing, { kind: "capture_layout", line_separator: " /@/ ", terminal_marker: null });
  assert.equal(JSON.stringify(source), snapshot);
  const escaped = parserQuickReviewDraft(source, { kind: "framing", lineSeparator: "\\r\\n", terminalMarker: "/@/" });
  assert.equal(escaped.rule.framing.line_separator, "\\r\\n");
});

test("quick framing rejects overlapping, control-character and whitespace-only tokens", () => {
  assert.equal(parserQuickReviewDraft(rule(), { kind: "framing", lineSeparator: "/@/", terminalMarker: " /@/" }).issue, "capture_layout_ambiguous");
  for (const lineSeparator of ["\r\n", " ", "\u2028", "a".repeat(65)]) {
    assert.equal(parserQuickReviewDraft(rule(), { kind: "framing", lineSeparator }).issue, "capture_layout_invalid_literal");
  }
});

test("explicitly clearing both notation fields disables framing instead of making an empty capture layout", () => {
  const source = rule({ framing: { kind: "capture_layout", line_separator: "#015#012", terminal_marker: "/@/" } });
  const result = parserQuickReviewDraft(source, { kind: "framing", lineSeparator: "", terminalMarker: "" });
  assert.equal(result.issue, null); assert.deepEqual(result.rule.framing, { kind: "none" });
  assert.equal(result.rule.schema_version, "parser-rule-proposal-v3");
});

test("scope edits do not silently replace incompatible capture options", () => {
  const source = rule({ capture: { line_endings: "escaped_crlf", request_line_whitespace: "flexible", skip_leading_blank_lines: true } });
  const blocked = parserQuickReviewDraft(source, { kind: "scope", scope: "body_only" });
  assert.equal(blocked.captureRequired, true); assert.equal(blocked.issue, "capture_confirmation_required"); assert.equal(blocked.rule, null);
  const agreed = parserQuickReviewDraft(source, { kind: "scope", scope: "body_only", acknowledgeCapture: true });
  assert.equal(agreed.issue, null); assert.deepEqual(agreed.rule.capture, rule().capture);
  assert.equal(source.capture.line_endings, "escaped_crlf");
});

test("body-only scope requires explicit removal of HTTP head separators and preserves the end marker", () => {
  const source = rule({ framing: { kind: "capture_layout", line_separator: "#015#012", terminal_marker: "/@/" } });
  const blocked = parserQuickReviewDraft(source, { kind: "scope", scope: "body_only" });
  assert.equal(blocked.issue, "body_separator"); assert.equal(blocked.rule, null);
  const agreed = parserQuickReviewDraft(source, { kind: "scope", scope: "body_only", removeHeadSeparator: true });
  assert.equal(agreed.issue, null); assert.deepEqual(agreed.rule.framing, { kind: "capture_layout", line_separator: null, terminal_marker: "/@/" });
  assert.equal(source.framing.line_separator, "#015#012");
});

test("unchanged legacy framing retains its historical rule contract and exact marker", () => {
  for (const framing of [{ kind: "terminal_marker", value: " /@/ " }, { kind: "reserved_separator", value: "/@/" }]) {
    const source = rule({ schema_version: "parser-rule-proposal-v2", framing });
    const values = parserQuickFramingValues(source);
    const unchanged = parserQuickReviewDraft(source, { kind: "framing", ...values });
    assert.equal(unchanged.changed, false); assert.deepEqual(unchanged.rule, source);
  }
});

test("an explicit legacy framing edit upgrades only that draft to the existing capture-layout contract", () => {
  const source = rule({ schema_version: "parser-rule-proposal-v2", framing: { kind: "terminal_marker", value: "/@/" } });
  const result = parserQuickReviewDraft(source, { kind: "framing", lineSeparator: "#015#012", terminalMarker: "/@/" });
  assert.equal(result.rule.schema_version, "parser-rule-proposal-v3");
  assert.deepEqual(result.rule.match, source.match); assert.deepEqual(result.rule.extract, source.extract);
  assert.equal("format_confirmation" in result.rule, false);
});

test("body-only framing cannot add a line separator and unknown editor modes are rejected", () => {
  assert.equal(parserQuickReviewDraft(rule({ content_scope: "body_only" }), { kind: "framing", lineSeparator: "#015#012" }).issue, "body_separator");
  for (const options of [{ kind: "unknown" }, { kind: "scope", scope: "unknown" }]) assert.equal(parserQuickReviewDraft(rule(), options).rule, null);
});

function load(file, exportName = "default") {
  const source = buildSync({ entryPoints: [fileURLToPath(new URL(file, import.meta.url))], bundle: true, write: false,
    platform: "node", format: "cjs", packages: "external", jsx: "automatic", loader: { ".css": "empty" }, logLevel: "silent" }).outputFiles[0].text;
  const module = { exports: {} }; runInNewContext(source, { module, exports: module.exports, require: createRequire(import.meta.url), console, URL, setTimeout, clearTimeout, AbortController });
  return module.exports[exportName];
}

test("quick scope editor contains one plain question and no matching or JSON controls", () => {
  const Component = load("./ParserQuickReviewEdit.jsx"), Provider = load("./consolePreferences.jsx", "ConsolePreferencesProvider");
  const html = renderToStaticMarkup(createElement(Provider, null, createElement(Component, { group: { name: "벤더 로그", rule: rule() }, kind: "scope", onSave: async () => true })));
  assert.match(html, /이 그룹의 로그에는 무엇이 담겨 있나요/); assert.match(html, /HTTP 본문만/);
  assert.doesNotMatch(html, /적용 조건 JSON|정규식|JSON Pointer|확인할 설정 선택/);
  assert.match(html, /초안만 수정합니다/); assert.match(html, /수정 저장/);
});

test("quick framing editor displays quoted exact notation and requires no approval within the editor", () => {
  const Component = load("./ParserQuickReviewEdit.jsx"), Provider = load("./consolePreferences.jsx", "ConsolePreferencesProvider");
  const html = renderToStaticMarkup(createElement(Provider, null, createElement(Component, {
    group: { name: "<script>not html</script>", rule: rule({ framing: { kind: "capture_layout", line_separator: " /@/ ", terminal_marker: "/END/" } }) }, kind: "framing", onSave: async () => true,
  })));
  assert.match(html, /value=" \/@\/ "/); assert.match(html, /&quot; \/@\/ &quot;/);
  assert.match(html, /&lt;script&gt;not html&lt;\/script&gt;/); assert.doesNotMatch(html, /<script>/);
  assert.doesNotMatch(html, /checked=""/); assert.match(html, /확인 전/);
});
