import assert from "node:assert/strict";
import test from "node:test";
import { createRequire } from "node:module";
import { fileURLToPath } from "node:url";
import { runInNewContext } from "node:vm";
import { buildSync } from "esbuild";
import * as React from "react";
import { renderToStaticMarkup } from "react-dom/server";

const require = createRequire(import.meta.url);
const sources = Object.fromEntries(["R3Overview", "LifecycleViews"].map(name => [name, buildSync({
  entryPoints: [fileURLToPath(new URL(`./${name}.jsx`, import.meta.url))],
  bundle: true, write: false, platform: "node", format: "cjs", packages: "external", jsx: "automatic",
  external: ["./consolePreferences.jsx", "./visiblePolling.js"],
  loader: { ".css": "empty", ".md": "text" }, logLevel: "silent",
}).outputFiles[0].text]));

// Seed the parent page's hooks while keeping its real child components and
// renderer. Effects are captured, so tests never fetch or start timers.
function page(name, exported, states, locale = "ko", response) {
  const effects = [], polls = [];
  let cursor = 0;
  const module = { exports: {} };
  const loadedRequire = id => {
    if (id === "./consolePreferences.jsx") return { useConsolePreferences: () => ({ locale, t: key => key }) };
    if (id === "./visiblePolling.js") return { startVisiblePolling: (read, options) => { polls.push({ read, options }); return () => {}; } };
    if (id === "react") return {
      ...React,
      useState: initial => {
        const index = cursor++;
        const seeded = index < states.length;
        const [value, setValue] = React.useState(seeded ? states[index] : initial);
        return [value, seeded ? next => { states[index] = typeof next === "function" ? next(states[index]) : next; } : setValue];
      },
      useEffect: (effect, dependencies) => { effects.push(effect); React.useEffect(effect, dependencies); },
    };
    return require(id);
  };
  const fetch = async () => {
    assert.ok(response, "Unexpected API request in an isolated render test");
    return { ok: response.status === 200, status: response.status, headers: new Headers(), json: async () => response.body };
  };
  runInNewContext(sources[name], { module, exports: module.exports, require: loadedRequire, process, URL, AbortController, FormData, fetch });
  return {
    effects, polls,
    render: () => {
      cursor = 0; effects.length = 0;
      return renderToStaticMarkup(React.createElement(module.exports[exported], { onNavigate: () => {}, onOpen: () => {} }));
    },
  };
}

const observed = (value, error = false, errorCode = null) => ({ value, error, errorCode });
const live = () => ({
  summary: {
    counts: { total: 12, completed: 9, failed: 1, pending: 1, processing: 1, true_positive: 3, false_positive: 4, inconclusive: 2 },
    trend: [{ date: "2026-12-14", total: 12 }],
    window: { created_from: "2026-12-14T00:00:00Z", created_to: "2026-12-15T00:00:00Z" },
  },
  recent: [{ id: "synthetic-analysis", status: "completed", verdict: "false_positive", signature: "SYNTHETIC-RECENT-HOME" }],
});
const homeStates = overview => ["", 7, 0, 0, overview, observed({ items: [] }), observed({ items: [] }), observed(live())];
const runtime = extra => ({
  queue: { processing: 27, pending: 473 },
  outcome_summary: { completed: 9, failed: 1 },
  request_count: 510, retry_count: 0, request_volume_series: [],
  production_configuration: null,
  ...extra,
});
const runtimeStates = value => ["24h", "all", false, value, false, 0, { api_version: "synthetic-version" }, false, 0];
const editorWarning = "production_evidence_editor_implementation_mismatch";
const configuration = (warning = editorWarning) => ({
  configuration_id: "synthetic-approval", configuration_hash: "a".repeat(64),
  configuration_warning: warning, drifted: Boolean(warning), source_test_run_id: "synthetic-test",
  snapshot: {
    primary: { profile_id: "synthetic-profile" }, verifier: { profile_id: "synthetic-profile" },
    evidence_editor: { enabled: true, profile_id: "synthetic-profile", version: "evidence-display-editor-v4" },
    prompt: { prompt_version: "synthetic-approved-prompt" }, input_schema: { version_id: "synthetic-schema" },
  },
  profile_names: { "synthetic-profile": "SYNTHETIC-APPROVED-PRIMARY" }, version_names: {},
});
const evaluation = () => ({
  id: "synthetic-evaluation", created_at: "2026-12-14T00:00:00Z",
  summary: { ground_truth: { dataset_name: "SYNTHETIC-EVALUATION-HISTORY", dataset_revision: 1, sample_count: 12 },
    evaluation_summary: { metrics: { accuracy: .75, precision: .75, recall: .75, f1: .75, coverage: 1 } } },
});
const review = eligible => ({
  current: configuration(), candidate: { ...configuration().snapshot, evidence_editor: { enabled: false } },
  candidate_name: "SYNTHETIC-QUALIFIED-TEST", eligible, checks: [{ code: "candidate_snapshot_valid", passed: eligible }],
  schema_changed: false, comparable: false, evaluation: evaluation(),
});
const reviewStates = value => ["synthetic-test", value, "", false, false, 0, false, false];
function assertEditorNotice(html, locale) {
  assert.match(html, /role="alert"/);
  assert.match(html, locale === "ko" ? /승인된 이전 근거 정리기와 현재 배포 코드가 일치하지 않아/ : /deployed code differs from the approved legacy evidence editor/);
  assert.match(html, locale === "ko" ? /신규 Production 분석을 접수할 수 없습니다/ : /new Production analyses cannot be admitted/);
  assert.match(html, locale === "ko" ? /기존 이력은 계속 볼 수 있습니다/ : /Existing history remains available/);
  assert.match(html, locale === "ko" ? /테스트와 운영 반영 검토를 통과한 구성을 관리자 승인으로 반영/ : /Test and review a supported configuration, then apply it with administrator approval/);
  assert.doesNotMatch(html, /production_evidence_editor_implementation_mismatch|prompt_snapshot_invalid/);
}

for (const locale of ["ko", "en"]) {
  test(`Home keeps independent stats and history when Production instructions are invalid (${locale})`, () => {
    const states = homeStates(observed(null));
    const view = page("R3Overview", "default", states, locale);
    view.render();
    // Exercise the real observation error callback, including its initial reset.
    view.effects[0]();
    view.polls[0].options.onError(Object.assign(new Error("prompt_snapshot_invalid"), { status: 503 }));
    const html = view.render();
    assert.match(html, locale === "ko" ? /저장된 운영 분석 지침을 검증하지 못했습니다/ : /saved Production instructions could not be verified/);
    assert.match(html, /role="alert"/);
    assert.match(html, /SYNTHETIC-RECENT-HOME/);
    assert.match(html, /<strong>12<\/strong>/);
    assert.match(html, /75\.0%/);
    assert.match(html, locale === "ko" ? /공식 평가 정보를 표시할 수 없습니다/ : /Official evaluation information.*unavailable/);
    assert.match(html, locale === "ko" ? /운영 구성 정보를 표시할 수 없습니다/ : /Production configuration is unavailable/);
    assert.doesNotMatch(html, /공식 평가가 없습니다|No official evaluation is linked|미지정|Not assigned|prompt_snapshot_invalid/);
    assert.doesNotMatch(html, /현황을 불러오지 못했습니다|Could not load the overview/);
  });

  test(`Runtime retains real queue data and hides legacy configuration fallback on validation error (${locale})`, () => {
    const value = runtime({ production_configuration_error: "prompt_snapshot_invalid" });
    const html = page("LifecycleViews", "RuntimeWorkspace", runtimeStates(value), locale).render();
    assert.match(html, /<dd>27<\/dd>/);
    assert.match(html, /<dd>473<\/dd>/);
    assert.match(html, /synthetic-version/);
    assert.match(html, locale === "ko" ? /저장된 운영 분석 지침을 검증하지 못했습니다/ : /saved Production instructions could not be verified/);
    assert.doesNotMatch(html, /첫 운영 반영 전|not yet applied|prompt_snapshot_invalid/);
    assert.match(html, /<button[^>]*disabled=""[^>]*><span>(?:구성 상세|Configuration details)<\/span>/);
  });

  test(`Home shows the editor warning while retaining approved metadata, evaluation and independent history (${locale})`, () => {
    const value = {
      production: configuration(), evaluation: evaluation(),
      setup: {
        production_state: "blocked", drifted: true,
        steps: Object.fromEntries(["model_connection", "test_configuration", "ground_truth_published", "official_candidate_test", "first_promotion"].map(key => [key, { state: "ready" }])),
        production_api_credentials: "ready", production_api_traffic: { status: "observed" },
      },
      actions: [{ kind: "promotion", test_run_id: "synthetic-test", name: "SYNTHETIC-QUALIFIED-CANDIDATE" }],
    };
    const html = page("R3Overview", "default", homeStates(observed(value)), locale).render();
    assertEditorNotice(html, locale);
    assert.match(html, /SYNTHETIC-APPROVED-PRIMARY/);
    assert.match(html, /SYNTHETIC-EVALUATION-HISTORY/);
    assert.match(html, /SYNTHETIC-RECENT-HOME/);
    assert.match(html, /<strong>12<\/strong>/);
    assert.match(html, /<button type="button" class="primary">[^]*?(?:새 테스트|New Test)<\/button>/);
    assert.match(html, /SYNTHETIC-QUALIFIED-CANDIDATE/);
    assert.doesNotMatch(html, /운영 구성 정보를 표시할 수 없습니다|Production configuration is unavailable|saved Production instructions could not be verified|현재 운영은 그대로 유지됩니다|Current Production is unchanged|운영 설정과 반영 기록을 확인하세요|Review the current configuration and application record|현재 설정과 마지막 운영 반영 기록이 다릅니다|Current settings differ from the last Production application/);
  });

  test(`Runtime keeps approved configuration details available with the editor warning (${locale})`, () => {
    const value = runtime({ production_configuration: configuration() });
    const html = page("LifecycleViews", "RuntimeWorkspace", runtimeStates(value), locale).render();
    assertEditorNotice(html, locale);
    assert.match(html, /<dd>27<\/dd>/);
    assert.match(html, /<dd>473<\/dd>/);
    assert.match(html, /SYNTHETIC-APPROVED-PRIMARY/);
    const detailButton = html.match(/<button([^>]*)><span>(?:구성 상세|Configuration details)<\/span>/);
    assert.ok(detailButton);
    assert.doesNotMatch(detailButton[1], /disabled/);
    assert.doesNotMatch(html, /Could not load the Production configuration|운영 구성 정보를 불러오지 못했습니다|구성 변경 확인 필요|Configuration drift detected/);
  });

  test(`Home distinguishes an unavailable current evaluation from no evaluation on editor mismatch (${locale})`, () => {
    const html = page("R3Overview", "default", homeStates(observed({ production: configuration(), evaluation: null })), locale).render();
    assertEditorNotice(html, locale);
    assert.match(html, locale === "ko" ? /공식 평가 정보를 표시할 수 없습니다/ : /Official evaluation information.*unavailable/);
    assert.doesNotMatch(html, /공식 평가가 없습니다|No official evaluation is linked/);
  });

  test(`Production Review explains additional current drift without sending the user to rerun a Test (${locale})`, () => {
    const value = review(false);
    value.checks = [{ code: "current_production_configuration_consistent", passed: false }];
    const html = page("LifecycleViews", "Promotion", reviewStates(value), locale).render();
    assert.match(html, locale === "ko" ? /현재 운영 구성과 승인 기록 일치/ : /Current Production configuration matches approval/);
    assert.match(html, locale === "ko" ? /배포 버전과 운영 설정을 확인한 뒤 다시 확인/ : /Check the deployed version and Production settings, then refresh the checks/);
    assert.doesNotMatch(html, /current_production_configuration_consistent|확인할 곳 열기|>Resolve</);
    assert.match(html, /<button class="brand-mutation" disabled="">(?:운영에 반영|Apply to Production)<\/button>/);
  });

  for (const eligible of [false, true]) {
    test(`Production Review shows the editor warning and follows the actual Apply eligibility (${locale}, eligible=${eligible})`, () => {
      const html = page("LifecycleViews", "Promotion", reviewStates(review(eligible)), locale).render();
      assertEditorNotice(html, locale);
      assert.match(html, /SYNTHETIC-QUALIFIED-TEST/);
      assert.match(html, /SYNTHETIC-APPROVED-PRIMARY/);
      assert.match(html, /SYNTHETIC-EVALUATION-HISTORY/);
      const apply = html.match(/<button class="brand-mutation"([^>]*)>(?:운영에 반영|Apply to Production)<\/button>/);
      assert.ok(apply, "The existing Apply action must remain available to review");
      assert.equal(apply[1].includes("disabled"), !eligible);
    });
  }
}

test("other Home errors stay generic and do not expose raw server details or imply an absent evaluation", () => {
  const view = page("R3Overview", "default", homeStates(observed(null)), "en");
  view.render(); view.effects[0]();
  view.polls[0].options.onError(new Error("SYNTHETIC-PRIVATE-ERROR"));
  const html = view.render();
  assert.match(html, /Could not load the overview/);
  assert.match(html, /Official evaluation information.*unavailable/);
  assert.match(html, /SYNTHETIC-RECENT-HOME/);
  assert.doesNotMatch(html, /SYNTHETIC-PRIVATE-ERROR|instructions could not be verified|No official evaluation is linked/);
});

test("successful Home refresh clears the validation notice and retains legitimate evaluation absence", async () => {
  const view = page("R3Overview", "default", homeStates(observed(null, true, "prompt_snapshot_invalid")), "en", { status: 200, body: { production: null } });
  view.render(); view.effects[0]();
  await view.polls[0].read(new AbortController().signal);
  const html = view.render();
  assert.match(html, /No official evaluation is linked/);
  assert.doesNotMatch(html, /instructions could not be verified|configuration is unavailable/);
});

test("the API client carries the exact 503 detail into the Home validation notice", async () => {
  const view = page("R3Overview", "default", homeStates(observed(null)), "en", { status: 503, body: { detail: "prompt_snapshot_invalid" } });
  view.render(); view.effects[0]();
  await assert.rejects(view.polls[0].read(new AbortController().signal), error => {
    assert.equal(error.status, 503);
    view.polls[0].options.onError(error);
    return true;
  });
  assert.match(view.render(), /saved Production instructions could not be verified/);
});

test("Runtime handles unknown configuration errors generically without exposing details or a stale configuration", () => {
  const states = runtimeStates(runtime({
    production_configuration_error: "SYNTHETIC-PRIVATE-ERROR",
    production_configuration: { configuration_id: "stale", snapshot: { primary: { profile_id: "stale-model" } }, profile_names: { "stale-model": "STALE-MODEL" } },
  }));
  states[2] = true;
  const html = page("LifecycleViews", "RuntimeWorkspace", states, "en").render();
  assert.match(html, /Could not load the Production configuration/);
  assert.match(html, /<dd>473<\/dd>/);
  assert.doesNotMatch(html, /SYNTHETIC-PRIVATE-ERROR|STALE-MODEL|not yet applied|Configuration ID/);
});

test("older Runtime responses without the optional error field retain real legacy configuration status", () => {
  const value = runtime({ production_configuration: { snapshot: { primary: { profile_id: "synthetic-model" } }, profile_names: { "synthetic-model": "Synthetic Primary" } } });
  const html = page("LifecycleViews", "RuntimeWorkspace", runtimeStates(value), "en").render();
  assert.match(html, /Synthetic Primary/);
  assert.match(html, /Previous Production configuration.*not yet applied/);
  assert.doesNotMatch(html, /instructions could not be verified|Could not load the Production configuration/);
});

test("a successful Home refresh removes the editor warning only when the backend removes it", async () => {
  const view = page("R3Overview", "default", homeStates(observed({ production: configuration() })), "en",
    { status: 200, body: { production: configuration(null), evaluation: evaluation() } });
  assertEditorNotice(view.render(), "en");
  view.effects[0]();
  await view.polls[0].read(new AbortController().signal);
  const html = view.render();
  assert.match(html, /SYNTHETIC-APPROVED-PRIMARY|SYNTHETIC-EVALUATION-HISTORY/);
  assert.doesNotMatch(html, /new Production analyses cannot be admitted|approved legacy evidence editor/);
});

test("successful Apply does not retain the obsolete warning from the preflight snapshot", () => {
  const states = reviewStates(review(true));
  states[6] = true;
  const html = page("LifecycleViews", "Promotion", states, "en").render();
  assert.match(html, /Promoted to Production/);
  assert.doesNotMatch(html, /new Production analyses cannot be admitted/);
});

test("unknown optional warnings do not expose raw values or turn valid metadata into an error", () => {
  const value = runtime({ production_configuration: configuration("SYNTHETIC-PRIVATE-WARNING") });
  const html = page("LifecycleViews", "RuntimeWorkspace", runtimeStates(value), "en").render();
  assert.match(html, /SYNTHETIC-APPROVED-PRIMARY/);
  assert.doesNotMatch(html, /SYNTHETIC-PRIVATE-WARNING|new Production analyses cannot be admitted|Could not load the Production configuration/);
});
