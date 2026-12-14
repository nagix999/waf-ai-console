import assert from "node:assert/strict";
import test from "node:test";
import { createRequire } from "node:module";
import { fileURLToPath } from "node:url";
import { runInNewContext } from "node:vm";
import { buildSync } from "esbuild";
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { runtimeQueueDiagnostics, runtimeScopeLabel } from "./runtimeQueueDiagnostics.js";

const fixture = () => ({
  purpose: "test", window: "24h", queue: { pending: 3, processing: 6 },
  queue_observation: { basis: "current_scope_all_admission_dates", pending: 3, processing: 6,
    oldest_pending_age_ms: 180000, processing_valid_lease: 4, processing_expired_lease: 1, processing_unrecorded_lease: 1 },
  completion_throughput: { basis: "analysis_completed_at", window_seconds: 300, completed: 6, per_minute: 1.2 },
});

const bundled = buildSync({ entryPoints: [fileURLToPath(new URL("./RuntimeQueueDiagnostics.jsx", import.meta.url))], bundle: true, write: false, platform: "node", format: "cjs", packages: "external", jsx: "automatic", loader: { ".css": "empty" }, logLevel: "silent" }).outputFiles[0].text;
const module = { exports: {} };
runInNewContext(bundled, { module, exports: module.exports, require: createRequire(import.meta.url), process });
const render = (summary, extra = {}) => renderToStaticMarkup(createElement(module.exports.default, { summary, ...extra }));

test("queue diagnostics display server observation and completion window, independent of admission window", () => {
  const source = fixture();
  const result = runtimeQueueDiagnostics(source);
  assert.equal(result.oldestPendingAgeMs, 180000);
  assert.equal(result.perMinute, 1.2);
  assert.equal(result.windowSeconds, 300);
  assert.equal(result.validLease + result.expiredLease + result.unrecordedLease, 6);
  const html = render(source);
  for (const text of ["Test 기준", "3.0분", "1.20건/분", "최근 5분간 6건 완료", "유효한 작업권", "만료된 작업권", "작업권 기한 미기록", "판정 보류도 포함", "결과 준비 시간"]) assert.ok(html.includes(text), text);
  assert.doesNotMatch(html, /24시간|전체 큐|정상 처리 중|모델 정상/);
  source.window = "7d";
  assert.deepEqual(runtimeQueueDiagnostics(source), result);
});

test("old API responses keep diagnostics unavailable instead of deriving from historical outcomes", () => {
  const source = { purpose: "production", queue: { pending: 0, processing: 7 }, outcome_summary: { completed: 600 }, latency_summary: { p95: 1000 } };
  const data = runtimeQueueDiagnostics(source);
  assert.equal(data.available, false);
  assert.equal(data.oldestPendingAgeMs, null);
  assert.equal(data.perMinute, null);
  assert.equal(data.validLease, null);
  const html = render(source);
  assert.match(html, /Production 기준/);
  assert.match(html, /큐 진단 정보가 미제공 상태입니다/);
  assert.doesNotMatch(html, /건\/분|대기 없음|<dd>0<\/dd>/);
  assert.equal(render(null), "");
});

test("measured zero is preserved while unknown and invalid observations remain missing", () => {
  const source = fixture();
  source.queue_observation = { basis: "current_scope_all_admission_dates", pending: 0, processing: 0,
    oldest_pending_age_ms: null, processing_valid_lease: 0, processing_expired_lease: 0, processing_unrecorded_lease: 0 };
  source.completion_throughput = { basis: "analysis_completed_at", window_seconds: 300, completed: 0, per_minute: 0 };
  const html = render(source);
  assert.match(html, /대기 없음/);
  assert.match(html, /0.00건\/분/);
  assert.match(html, /최근 5분간 0건 완료/);
  assert.equal((html.match(/<dd>0<\/dd>/g) || []).length, 3);
  for (const value of [null, undefined, false, "4", -1, Infinity, NaN, 1.5]) {
    source.queue_observation.processing_valid_lease = value;
    assert.equal(runtimeQueueDiagnostics(source).validLease, null);
  }
  source.queue_observation.pending = 1;
  source.queue_observation.oldest_pending_age_ms = 0;
  assert.match(render(source), /0.0초/);
  source.queue_observation.oldest_pending_age_ms = null;
  assert.doesNotMatch(render(source), /대기 없음|0.0초/);
});

test("unknown metric bases and invalid rate windows do not inherit existing meanings", () => {
  const source = fixture();
  source.queue_observation.basis = "another_scope";
  source.completion_throughput.basis = "result_ready_at";
  assert.equal(runtimeQueueDiagnostics(source).available, false);
  source.completion_throughput.basis = "analysis_completed_at";
  for (const window of [0, null, -1, "300", Infinity, .5]) {
    source.completion_throughput.window_seconds = window;
    assert.equal(runtimeQueueDiagnostics(source).perMinute, null);
    assert.doesNotMatch(render(source), /1.20건\/분/);
  }
});

test("purpose and key scope are explicit without exposing a raw key identifier", () => {
  assert.equal(runtimeScopeLabel(null, "production"), "Production");
  assert.equal(runtimeScopeLabel({ purpose: "test" }, "production"), "Test");
  assert.equal(runtimeScopeLabel({ purpose: "all", service_api_key_id: "test-key-id" }), "전체 용도, 선택한 API 키");
  const source = { ...fixture(), service_api_key_id: "test-key-id" };
  assert.match(render(source), /Test, 선택한 API 키 기준/);
  assert.doesNotMatch(render(source), /test-key-id/);
  const english = render(source, { words: (ko, en) => en });
  for (const text of ["Test, selected API key", "6 completed in the last 5 min", "1.20 / min", "lease deadline", "inconclusive verdicts"]) assert.ok(english.includes(text), text);
  assert.doesNotMatch(english, /[가-힣]/);
});
