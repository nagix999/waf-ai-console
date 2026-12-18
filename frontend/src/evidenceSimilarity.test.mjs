import assert from "node:assert/strict";
import test from "node:test";
import { createRequire } from "node:module";
import { fileURLToPath } from "node:url";
import { runInNewContext } from "node:vm";
import { buildSync } from "esbuild";
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { api } from "./api.js";

const bundle = buildSync({
  stdin: { contents: `export { EvidenceSimilarityResult } from "./EvidenceSimilarity.jsx";
    export { AnalysisWorkspace } from "./AnalysisDecision.jsx";
    export { ConsolePreferencesProvider } from "./consolePreferences.jsx";`,
    resolveDir: fileURLToPath(new URL(".", import.meta.url)) },
  bundle: true, write: false, platform: "node", format: "cjs", packages: "external", jsx: "automatic",
  loader: { ".css": "empty", ".md": "text" }, logLevel: "silent",
});
const module = { exports: {} };
runInNewContext(bundle.outputFiles[0].text, { module, exports: module.exports, require: createRequire(import.meta.url),
  process, URL, Date, window: { localStorage: { getItem: key => key === "waf-console-locale" ? "en" : null } } });
const { AnalysisWorkspace, EvidenceSimilarityResult, ConsolePreferencesProvider } = module.exports;
const render = (component, props, english = false) => {
  const view = createElement(component, props);
  return renderToStaticMarkup(english ? createElement(ConsolePreferencesProvider, null, view) : view);
};

const model = "BAAI/bge-m3";
const comparison = (overrides = {}) => ({ status: "completed", model, threshold: null, duration_ms: 1700,
  completed_at: "2026-12-11T00:00:00Z", comparisons: [{ primary_evidence_id: "e1", verifier_evidence_id: "e2",
    supports: "normal_request", cosine_similarity: 0.90125, primary_interpretation_ko: "원문 <안내> 확인",
    verifier_interpretation_ko: "안내 문자 확인", editor_grouped: null }], ...overrides });
const detail = (overrides = {}) => ({ id: "synthetic-test", status: "completed", analysis_purpose: "test", model_profile: "verified-model",
  result: { schema_version: "waf-analysis-v3", verdict: "false_positive", summary_ko: "테스트 응답", evidence: [] }, ...overrides });

test("shows comparison history on active, completed Test and Production v3 details only", () => {
  const present = /근거 유사도 비교/;
  for (const analysis_purpose of ["test", "production"]) {
    const current = detail({ analysis_purpose });
    assert.match(render(AnalysisWorkspace, { detail: current }), present);
    assert.doesNotMatch(render(AnalysisWorkspace, { detail: current, active: false }), present);
    for (const overrides of [{ analysis_purpose: "legacy" }, { model_profile: "stub" }, { status: "processing" }, { result: {} }]) {
      assert.doesNotMatch(render(AnalysisWorkspace, { detail: { ...current, ...overrides } }), present);
    }
  }
});

test("scores are rendered as numbers and explanations are escaped; a missing threshold stays absent", () => {
  const value = comparison();
  const before = JSON.stringify(value), html = render(EvidenceSimilarityResult, { comparison: value });
  assert.match(html, /BAAI\/bge-m3|BAAI&#x2F;bge-m3/);
  assert.match(html, /0\.9012|0\.9013/);
  assert.match(html, /원문 &lt;안내&gt; 확인/);
  assert.match(html, /1\.70초/);
  assert.match(html, /안내 문자 확인/);
  assert.doesNotMatch(html, /중복 후보|기준 미달|90\.12%|<안내>/);
  assert.equal(JSON.stringify(value), before);
});

test("English labels distinguish a duplicate candidate from the editor's group", () => {
  const value = comparison({ threshold: 0.9 });
  Object.assign(value.comparisons[0], { possible_duplicate: true, editor_grouped: false });
  const html = render(EvidenceSimilarityResult, { comparison: value }, true);
  assert.match(html, /Duplicate candidate threshold/);
  assert.match(html, /Possible duplicate/);
  assert.match(html, /Kept separate by the Evidence Editor/);
  assert.match(html, /Primary analysis/);
  assert.match(html, /Additional verification/);
});

test("an automatic comparison shows the pair the worker grouped", () => {
  const value = comparison({ threshold: 0.85 });
  Object.assign(value.comparisons[0], { possible_duplicate: true, editor_grouped: true });
  const korean = render(EvidenceSimilarityResult, { comparison: value, automatic: true });
  const english = render(EvidenceSimilarityResult, { comparison: value, automatic: true }, true);
  assert.match(korean, /자동으로 묶음/);
  assert.match(english, /Grouped automatically/);
  assert.doesNotMatch(korean, /근거 정리에서 묶음/);
});

test("historical unclassified pairs keep their saved score without an invented decision", () => {
  const value = comparison({ threshold: 0.9 });
  Object.assign(value.comparisons[0], { linked_context_differs: true, cosine_similarity: 0.9999 });
  const korean = render(EvidenceSimilarityResult, { comparison: value });
  const english = render(EvidenceSimilarityResult, { comparison: value }, true);
  assert.match(korean, /연결 근거 다름/);
  assert.match(korean, /0\.9999/);
  assert.doesNotMatch(korean, /양쪽 연결 근거 유지|자동으로 묶음/);
  assert.doesNotMatch(korean, /<b>중복 후보 기준|>중복 후보<|>기준 미달</);
  assert.match(english, /Different linked evidence/);
  assert.match(english, /0\.9999/);
  assert.doesNotMatch(english, /<b>Duplicate candidate threshold|>Possible duplicate<|>Below threshold</);
});

test("automatic grouping reports the saved outcome even when the linked evidence differs", () => {
  const value = comparison({ threshold: 0.85 });
  const row = value.comparisons[0];
  Object.assign(row, { linked_context_differs: true, possible_duplicate: true, editor_grouped: true });
  const renderAuto = (en = false) => render(EvidenceSimilarityResult, { comparison: value, automatic: true }, en);
  assert.match(renderAuto(), /자동으로 묶음/);
  assert.match(renderAuto(), /양쪽 연결 근거 유지/);
  assert.match(renderAuto(true), /Both sets of links kept/);
  row.editor_grouped = false;
  assert.match(renderAuto(), /다른 쌍을 먼저 묶음/);
  assert.doesNotMatch(renderAuto(), /양쪽 연결 근거 유지/);
  row.possible_duplicate = false;
  row.cosine_similarity = 0.83;
  assert.match(renderAuto(), /기준 미달/);
  delete row.possible_duplicate;
  assert.match(renderAuto(), /연결 근거 다름/);
});

test("a skipped comparison explains the missing pairs instead of showing a zero score", () => {
  const html = render(EvidenceSimilarityResult, { comparison: comparison({ status: "skipped", comparisons: [] }) });
  assert.match(html, /근거 쌍이 없습니다/);
  assert.doesNotMatch(html, /0\.0000|<table/);
});

test("loads the saved comparison with GET and uses POST only to request one", async t => {
  const seen = [];
  t.mock.method(globalThis, "fetch", async (path, options) => {
    seen.push({ path, options });
    return new Response(JSON.stringify({ configured: true, model, comparison: null }), { status: 200 });
  });
  const controller = new AbortController();
  await api.evidenceEmbeddingComparison("test/detail", { signal: controller.signal });
  await api.compareEvidenceEmbeddings("test/detail", { signal: controller.signal });
  assert.deepEqual(seen.map(({ path }) => path), Array(2).fill("/api/v1/analyses/test%2Fdetail/evidence-embedding-comparison"));
  assert.equal(seen[0].options.method || "GET", "GET");
  assert.equal(seen[1].options.method, "POST");
  for (const { options } of seen) {
    assert.equal(options.signal, controller.signal);
    assert.equal(options.cache, "no-store");
    assert.equal(options.body, undefined);
  }
});
