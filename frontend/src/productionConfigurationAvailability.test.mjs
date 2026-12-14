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
