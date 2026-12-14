import assert from "node:assert/strict";
import test from "node:test";
import { createRequire } from "node:module";
import { fileURLToPath } from "node:url";
import { runInNewContext } from "node:vm";
import { buildSync } from "esbuild";
import * as React from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { concurrencyDraft } from "./concurrencySettings.js";

const require = createRequire(import.meta.url);
const bundled = buildSync({ entryPoints: [fileURLToPath(new URL("./ConcurrencySettings.jsx", import.meta.url))],
  bundle: true, write: false, platform: "node", format: "cjs", packages: "external", jsx: "automatic",
  external: ["./Dialog.jsx", "./consolePreferences.jsx"], loader: { ".css": "empty" }, logLevel: "silent" }).outputFiles[0].text;

function render({ production = 1, test = 1, maxCalls = 1, reserved, confirm = false, locale = "ko" } = {}) {
  const catalog = { state_token: "a".repeat(64), production, test,
    servers: [{ server_key: "10.0.0.10:8000", max_calls: maxCalls, ...(reserved === undefined ? {} : { production_reserved: reserved }), profiles: [{ name: "Synthetic model" }] }] };
  const state = { catalog, draft: concurrencyDraft(catalog), loading: false, busy: false,
    needsRefresh: false, error: "", notice: "" };
  const module = { exports: {} };
  // Seed only the existing component's state. The real hook dispatcher and
  // renderer still render inputs; the shared portal is replaced for SSR.
  const loadedRequire = name => {
    if (name === "./consolePreferences.jsx") return { useConsolePreferences: () => ({ locale }) };
    if (name === "react") return { ...React, useState: initial => React.useState(
      typeof initial === "function" ? state : confirm) };
    if (name === "./Dialog.jsx") return ({ open, children }) =>
      open ? React.createElement("section", { "data-dialog": true }, children) : null;
    return require(name);
  };
  runInNewContext(bundled, { module, exports: module.exports, require: loadedRequire, process, URL });
  return renderToStaticMarkup(React.createElement(module.exports.default));
}

test("both analysis inputs and the server call input allow 512", () => {
  const html = render({ production: 512, test: 512, maxCalls: 512 });
  assert.equal((html.match(/type="number" min="1" max="512" step="1"/g) || []).length, 3);
  assert.equal((html.match(/value="512"/g) || []).length, 3);
  assert.match(html, /1~512건/);
  assert.match(html, /실제 LLM 호출 수는 서버별 제한/);
  assert.match(html, /Console 서버의 CPU와 메모리 부하/);
  assert.doesNotMatch(html, /max="32"|1~32건|설정을 다시 조회/);
});

test("rendering and confirmation retain the saved counts without automatically selecting 512", () => {
  const html = render({ production: 1, test: 7, confirm: true });
  assert.match(html, /max="512" step="1" value="1"/);
  assert.match(html, /max="512" step="1" value="7"/);
  assert.match(html, /동시 분석: 프로덕션 1건, 테스트 7건/);
  assert.match(html, /서버별 호출 수는 LLM 서버 부하/);
  assert.match(html, /OpenAI 비용이 더 빠르게 발생/);
  assert.doesNotMatch(html, /value="512"/);
});

test("reservation input and confirmation show the saved allocation and remaining shared capacity", () => {
  const html = render({ maxCalls: 10, reserved: 3, confirm: true });
  assert.match(html, /Production 예약 호출 수/);
  assert.match(html, /type="number" min="0" max="9" step="1" value="3"/);
  assert.match(html, /Test와 관리 작업이 함께 사용할 상한: 7회/);
  assert.match(html, /최대 10회, Production 예약 3회/);
  assert.match(html, /Production은 빈 호출 자리를 모두 사용할 수 있습니다/);
  assert.match(html, /진행 중인 호출은 완료까지 유지/);
  const defaults = render();
  assert.match(defaults, /type="number" min="0" max="0" step="1" value="0"/);
  assert.match(defaults, /예약 기본값은 0/);
});

test("invalid reservation stays visible and blocks saving without silently reducing it", () => {
  const html = render({ maxCalls: 3, reserved: 3 });
  assert.match(html, /min="0" max="2" step="1" value="3"/);
  assert.match(html, /Production 예약 호출 수는 0 이상/);
  assert.match(html, /<button class="primary" disabled="">설정 저장<\/button>/);
  assert.doesNotMatch(html, /공유.*0회|사용할 상한: 0회/);
});

test("English concurrency labels, reservation help and confirmation are localized", () => {
  const html = render({ maxCalls: 512, reserved: 511, confirm: true, locale: "en" });
  for (const text of ["Calls reserved for Production", "min=\"0\" max=\"511\"", "Shared limit for Test and administrative work: 1 call", "Reservations default to 0", "Production can use any free call capacity", "511 reserved for Production", "in-flight calls finish"]) assert.ok(html.includes(text), text);
  assert.doesNotMatch(html, /[가-힣]/);
});
