import assert from "node:assert/strict";
import test from "node:test";
import { createRequire } from "node:module";
import { fileURLToPath } from "node:url";
import { runInNewContext } from "node:vm";
import { buildSync } from "esbuild";
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { runtimeQueueDiagnostics, runtimeQueueDispatch, runtimeScopeLabel } from "./runtimeQueueDiagnostics.js";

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

const dispatchRow = () => ({ configured_limit: 128, observed_limit_min: 64, observed_limit_max: 128,
  started_per_minute: 18.5, started: 12, claim_attempts: 43, claim_mean_ms: 25.5, claim_max_ms: 1500,
  sqlite_lock_retries: 3 });
const dispatchFixture = () => ({ ...fixture(), queue_dispatch: { basis: "worker_dispatch_heartbeat",
  freshness_seconds: 45, workers_reporting: 2, purposes: { test: dispatchRow() } } });
const dispatchMarkup = source => {
  const html = render(source);
  return html.slice(html.indexOf('<section class="runtime-dispatch"'));
};

test("dispatch diagnostics require the supported basis and do not fabricate absent observations", () => {
  for (const value of [undefined, null, {}, [], { basis: "live_http_calls" }]) {
    const source = { ...fixture(), queue_dispatch: value };
    assert.equal(runtimeQueueDispatch(source), null);
    assert.doesNotMatch(render(source), /작업 가져오기|runtime-dispatch-purpose/);
  }
  const source = dispatchFixture();
  source.queue_dispatch.purposes = {};
  assert.deepEqual(runtimeQueueDispatch(source).rows, []);
  assert.match(render(source), /용도별 작업 가져오기 정보가 제공되지 않았습니다/);
});

test("worker dispatch limits, short-interval starts and claim durations are displayed separately", () => {
  const source = dispatchFixture();
  const data = runtimeQueueDispatch(source);
  assert.equal(data.workersReporting, 2);
  assert.equal(data.freshnessSeconds, 45);
  assert.deepEqual(data.rows[0], { purpose: "test", configuredLimit: 128, observedLimitMin: 64,
    observedLimitMax: 128, startedPerMinute: 18.5, started: 12, claimAttempts: 43,
    claimMeanMs: 25.5, claimMaxMs: 1500, claimPhaseMeanMs: null, sqliteLockRetries: 3 });
  const html = dispatchMarkup(source);
  for (const text of ["최근 45초 안에 보고한 워커 2개", "Test 작업 가져오기", "설정한 분석 한도", "워커가 확인한 한도", "64–128", "18.50건/분", "최근 관측 구간 12건", "가져오기 시도", "가져오기 시간", "25.5 ms", "1.5초", "SQLite 잠금 재시도", "다시 맡은 작업과 LLM 호출은 제외", "워커별 짧은 최근 관측 구간", "잠금 시간 초과도 포함"]) assert.ok(html.includes(text), text);
  assert.doesNotMatch(html, /worker|선점/);
  assert.doesNotMatch(html, /최근 5분|최근 45초간 12건|128개 동시 실행|모델 정상/);
  source.window = "7d";
  assert.deepEqual(runtimeQueueDispatch(source), data);
});

test("dispatch purpose filtering never attributes all-key observations to the selected API key", () => {
  const source = dispatchFixture();
  source.service_api_key_id = "SYNTHETIC_KEY_ID_NOT_FOR_DISPLAY";
  source.queue_dispatch.purposes.production = { ...dispatchRow(), configured_limit: 32 };
  assert.deepEqual(runtimeQueueDispatch(source).rows.map(row => row.purpose), ["test"]);
  let html = render(source);
  assert.match(html, /Test, 선택한 API 키 기준/);
  assert.match(html, /모든 API 키와 웹에서 접수된 분석을 용도별로 합산/);
  assert.match(html, /접수 기간 필터는 적용하지 않습니다/);
  assert.doesNotMatch(html, /SYNTHETIC_KEY_ID_NOT_FOR_DISPLAY|Production 작업 가져오기|위 API 키/);
  source.purpose = "all";
  assert.deepEqual(runtimeQueueDispatch(source).rows.map(row => row.purpose), ["production", "test"]);
  html = render(source);
  assert.match(html, /Production 작업 가져오기/);
  assert.match(html, /Test 작업 가져오기/);
  delete source.purpose;
  assert.deepEqual(runtimeQueueDispatch(source, "production").rows.map(row => row.purpose), ["production"]);
  assert.doesNotMatch(render(source, { purpose: "production" }), /Test 작업 가져오기/);
});

test("no fresh worker report preserves configured limits and shows observations as missing, not zero", () => {
  const source = dispatchFixture();
  source.queue_dispatch.workers_reporting = 0;
  const row = runtimeQueueDispatch(source).rows[0];
  assert.equal(row.configuredLimit, 128);
  for (const key of ["observedLimitMin", "observedLimitMax", "startedPerMinute", "started", "claimAttempts", "claimMeanMs", "claimMaxMs", "sqliteLockRetries"]) assert.equal(row[key], null, key);
  const html = dispatchMarkup(source);
  assert.match(html, /최근 워커 보고가 없습니다/);
  assert.match(html, /<dd>128<\/dd>/);
  assert.match(html, /시작 횟수 미기록/);
  assert.doesNotMatch(html, /0.00건\/분|<dd>0<\/dd>|64–128|25.5 ms/);
  source.queue_dispatch.workers_reporting = null;
  assert.match(dispatchMarkup(source), /워커 보고 수가 제공되지 않았습니다/);
  assert.equal(runtimeQueueDispatch(source).rows[0].startedPerMinute, null);
});

test("reported zero starts and attempts remain distinct from missing claim timings", () => {
  const source = dispatchFixture();
  source.queue_dispatch.workers_reporting = 1;
  source.queue_dispatch.purposes.test = { configured_limit: 128, observed_limit_min: 128, observed_limit_max: 128,
    started_per_minute: 0, started: 0, claim_attempts: 0, claim_mean_ms: null, claim_max_ms: null, sqlite_lock_retries: 0 };
  const html = dispatchMarkup(source);
  assert.match(html, /0.00건\/분/);
  assert.match(html, /최근 관측 구간 0건/);
  assert.match(html, /<dd>0<\/dd>/);
  assert.doesNotMatch(html, /128–128|0 ms|시작 횟수 미기록/);
  const row = runtimeQueueDispatch(source).rows[0];
  assert.equal(row.claimAttempts, 0);
  assert.equal(row.sqliteLockRetries, 0);
  assert.equal(row.claimMeanMs, null);
  assert.equal(row.claimMaxMs, null);
});

test("malformed dispatch values do not turn into apparently measured numbers", () => {
  const numericFields = { started_per_minute: "startedPerMinute", claim_mean_ms: "claimMeanMs", claim_max_ms: "claimMaxMs" };
  const countFields = { configured_limit: "configuredLimit", started: "started", claim_attempts: "claimAttempts", sqlite_lock_retries: "sqliteLockRetries" };
  for (const [field, property] of Object.entries({ ...numericFields, ...countFields })) {
    for (const value of [undefined, null, false, "4", -1, Infinity, NaN, {}, []]) {
      const source = dispatchFixture();
      source.queue_dispatch.purposes.test[field] = value;
      assert.equal(runtimeQueueDispatch(source).rows[0][property], null, `${field}: ${String(value)}`);
    }
  }
  for (const [field, property] of Object.entries(countFields)) {
    const source = dispatchFixture();
    source.queue_dispatch.purposes.test[field] = 1.5;
    assert.equal(runtimeQueueDispatch(source).rows[0][property], null, field);
  }
  for (const [minimum, maximum] of [[128, 64], [0, 128], [64, null], ["64", 128], [64, Infinity]]) {
    const source = dispatchFixture();
    Object.assign(source.queue_dispatch.purposes.test, { observed_limit_min: minimum, observed_limit_max: maximum });
    const row = runtimeQueueDispatch(source).rows[0];
    assert.equal(row.observedLimitMin, null);
    assert.equal(row.observedLimitMax, null);
  }
});

test("dispatch explanations and missing values render entirely in English", () => {
  const source = dispatchFixture();
  source.purpose = "all";
  source.queue_dispatch.purposes.production = { configured_limit: 64 };
  const html = render(source, { words: (ko, en) => en });
  for (const text of ["Analysis starts and claims", "Test claims", "Production claims", "Configured analysis limit", "Worker-observed limit", "18.50 / min", "25.5 ms", "all API keys and web submissions per purpose", "admission-window filter does not apply", "excluding reclaims and LLM calls", "short recent observation interval", "SQLite lock timeouts", "Unrecorded values appear as", "Start count unavailable"]) assert.ok(html.includes(text), text);
  assert.doesNotMatch(html, /[가-힣]/);
});

test("worker reporting coverage distinguishes recently active workers from dispatch reporters", () => {
  const source = dispatchFixture();
  source.queue_dispatch.scope = "all_api_keys_by_purpose";
  source.queue_dispatch.workers_active = 3;
  assert.equal(runtimeQueueDispatch(source).workersActive, 3);
  assert.match(dispatchMarkup(source), /최근 동작 확인 워커 3개 \/ 정보 보고 2개/);
  const english = render(source, { words: (ko, en) => en });
  assert.match(english, /3 recently active workers \/ 2 reporting/);
  assert.doesNotMatch(english, /[가-힣]/);
  source.queue_dispatch.workers_reporting = 0;
  assert.match(dispatchMarkup(source), /최근 동작 확인 워커 3개 \/ 정보 보고 0개/);
  assert.match(dispatchMarkup(source), /최근 워커 보고가 없습니다/);
  assert.equal(runtimeQueueDispatch(source).rows[0].startedPerMinute, null);
  source.queue_dispatch.workers_reporting = null;
  assert.match(dispatchMarkup(source), /최근 동작 확인 워커 3개 \/ 정보 보고 수 미제공/);
});

test("older dispatch responses omit coverage without turning a missing active count into zero", () => {
  for (const value of [undefined, null, "3", false, -1, .5, Infinity, NaN]) {
    const source = dispatchFixture();
    source.queue_dispatch.workers_active = value;
    assert.equal(runtimeQueueDispatch(source).workersActive, null);
    const html = dispatchMarkup(source);
    assert.doesNotMatch(html, /최근 동작 확인 워커|runtime-dispatch-coverage/);
    assert.match(html, /최근 45초 안에 보고한 워커 2개/);
    assert.match(html, /18.50건\/분/);
  }
});

test("a different dispatch scope is not mislabeled as all API keys and web submissions", () => {
  const source = dispatchFixture();
  source.queue_dispatch.scope = "selected_api_key";
  assert.equal(runtimeQueueDispatch(source), null);
  assert.doesNotMatch(render(source), /모든 API 키와 웹|runtime-dispatch-purpose/);
});

test("claim phase means are an accessible collapsed detail beside the total duration", () => {
  const source = dispatchFixture();
  source.queue_dispatch.purposes.test.claim_mean_ms = 1700;
  source.queue_dispatch.purposes.test.claim_phase_mean_ms = {
    connection: 0, ready_check: 12.5, configuration: null, assignment: 1500,
    private_extra: "SYNTHETIC_VALUE_NOT_FOR_DISPLAY",
  };
  const row = runtimeQueueDispatch(source).rows[0];
  assert.equal(row.claimMeanMs, 1700);
  assert.deepEqual(row.claimPhaseMeanMs, { connection: 0, ready_check: 12.5, configuration: null, assignment: 1500 });
  const html = dispatchMarkup(source);
  assert.match(html, /<details class="runtime-dispatch-claim-phases">/);
  assert.match(html, /<summary aria-label="Test 작업 가져오기 단계별 평균 시간">단계별 평균<\/summary>/);
  assert.doesNotMatch(html, /<details[^>]*\bopen\b|SYNTHETIC_VALUE_NOT_FOR_DISPLAY/);
  assert.match(html, /data-claim-phase="connection"><dt>DB 연결<\/dt><dd>0 ms<\/dd>/);
  assert.match(html, /data-claim-phase="configuration"><dt>한도 확인\/잠금<\/dt><dd>—<\/dd>/);
  for (const text of ["평균", "1.7초", "대기 확인", "12.5 ms", "배정과 저장", "1.5초", "최대 4건 배정", "시도 횟수와 시간은 이 DB 처리 단위 기준", "이전 시도 정리와 DB 반영/취소"]) assert.ok(html.includes(text), text);
});

test("legacy dispatch responses retain totals without inventing phase timings", () => {
  for (const phases of [undefined, null, [], false, "invalid"]) {
    const source = dispatchFixture();
    source.queue_dispatch.purposes.test.claim_phase_mean_ms = phases;
    assert.equal(runtimeQueueDispatch(source).rows[0].claimPhaseMeanMs, null);
    const html = dispatchMarkup(source);
    assert.match(html, /25.5 ms/);
    assert.match(html, /1.5초/);
    assert.doesNotMatch(html, /runtime-dispatch-claim-phases|단계별 평균|data-claim-phase/);
  }
});

test("missing phase observations stay unknown and malformed values are never coerced", () => {
  const keys = ["connection", "ready_check", "configuration", "assignment"];
  for (const key of keys) {
    for (const value of [undefined, null, false, "4", -1, Infinity, NaN, {}, []]) {
      const source = dispatchFixture();
      source.queue_dispatch.purposes.test.claim_phase_mean_ms = { [key]: value };
      assert.deepEqual(runtimeQueueDispatch(source).rows[0].claimPhaseMeanMs,
        { connection: null, ready_check: null, configuration: null, assignment: null });
    }
  }
  const source = dispatchFixture();
  source.queue_dispatch.purposes.test.claim_phase_mean_ms = { ready_check: 0 };
  const html = dispatchMarkup(source);
  assert.match(html, /data-claim-phase="ready_check"><dt>대기 확인<\/dt><dd>0 ms<\/dd>/);
  for (const key of ["connection", "configuration", "assignment"]) {
    assert.match(html, new RegExp(`data-claim-phase="${key}"><dt>[^<]+</dt><dd>—</dd>`));
  }
});

test("missing fresh reporters never expose stale claim phase timings", () => {
  const source = dispatchFixture();
  source.queue_dispatch.purposes.test.claim_phase_mean_ms = { connection: 13, ready_check: 21, configuration: 34, assignment: 55 };
  for (const reporting of [0, null]) {
    source.queue_dispatch.workers_reporting = reporting;
    assert.deepEqual(runtimeQueueDispatch(source).rows[0].claimPhaseMeanMs,
      { connection: null, ready_check: null, configuration: null, assignment: null });
    assert.doesNotMatch(dispatchMarkup(source), /13 ms|21 ms|34 ms|55 ms/);
  }
});

test("claim phase details have per-purpose accessible names and complete English explanations", () => {
  const source = dispatchFixture();
  source.purpose = "all";
  source.queue_dispatch.purposes.test.claim_phase_mean_ms = { connection: 2, ready_check: 3, configuration: 4, assignment: 5 };
  source.queue_dispatch.purposes.production = { ...dispatchRow(), claim_phase_mean_ms: { connection: null } };
  const html = render(source, { words: (ko, en) => en });
  for (const text of ["Test mean claim duration by phase", "Production mean claim duration by phase", "Phase means", "DB connection", "Queue ready check", "Capacity / write lock", "Assignment / commit", "up to 4 analyses of the same purpose", "Attempt counts and durations use this transaction unit", "closing abandoned attempts", "DB commit or rollback"]) assert.ok(html.includes(text), text);
  assert.doesNotMatch(html, /[가-힣]/);
  assert.equal((html.match(/class="runtime-dispatch-claim-phases"/g) || []).length, 2);
});
