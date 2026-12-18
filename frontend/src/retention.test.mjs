import assert from "node:assert/strict";
import test from "node:test";
import { createRequire } from "node:module";
import { fileURLToPath } from "node:url";
import { runInNewContext } from "node:vm";
import { buildSync } from "esbuild";
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { api } from "./api.js";
import { consoleDestination, consoleLocation } from "./consoleNavigation.js";
import { readAppHash, writeAppHash } from "./appRoutes.js";

const bundle = buildSync({
  stdin: { contents: 'export { RetentionHistory, ArchiveResult } from "./RetentionSettings.jsx";',
    resolveDir: fileURLToPath(new URL(".", import.meta.url)) },
  bundle: true, write: false, platform: "node", format: "cjs", packages: "external", jsx: "automatic",
  loader: { ".css": "empty", ".md": "text" }, logLevel: "silent",
});
const module = { exports: {} };
runInNewContext(bundle.outputFiles[0].text, { module, exports: module.exports, require: createRequire(import.meta.url), process, URL });
const { RetentionHistory, ArchiveResult } = module.exports;
const render = (component, props) => renderToStaticMarkup(createElement(component, props));

test("retention is a stable settings route", () => {
  const destination = consoleDestination({}, "retention");
  assert.equal(consoleLocation(destination).group, "configure");
  assert.equal(writeAppHash(destination), "#configure/retention");
  assert.deepEqual(readAppHash("#configure/retention"), { page: "settings", tab: "retention" });
});

test("preview is separate from saving, no confirmation in URLs", async t => {
  const calls = [];
  t.mock.method(globalThis, "fetch", async (path, opts) => {
    calls.push({ path, ...opts });
    return Response.json({});
  });
  const url = "/api/v1/admin/retention";
  const policy = { revision: 1, enabled: true, detail_days: 30, stats_days: 365, minute_kst: 180 };
  await api.retention();
  await api.previewRetention(policy);
  assert.equal(calls.length, 2);
  await api.saveRetention({ policy, confirmation: "synthetic" });
  await api.retentionStatistics({ date_from: "2026-01-01", date_to: "2026-01-31", key_id: "one" });
  assert.deepEqual(calls.map(c => [c.method || "GET", c.path]), [
    ["GET", url], ["POST", url + "/preview"], ["PUT", url], ["GET", url + "/statistics?date_from=2026-01-01&date_to=2026-01-31&key_id=one"],
  ]);
  assert.equal(calls.every(c => c.cache === "no-store"), true);
  assert.deepEqual(JSON.parse(calls[2].body), { policy, confirmation: "synthetic" });
});

test("history and statistics distinguish unavailable values, measured zeros and failures", () => {
  const runs = [{ id: 1, status: "failed", started_at: "2026-01-01T18:00:00Z", finished_at: "2026-01-01T18:00:03Z", removed: 20 }];
  assert.match(render(RetentionHistory, { runs, locale: "ko" }), /마지막 묶음/);
  assert.match(render(RetentionHistory, { runs, locale: "en" }), /3.00 s/);
  const data = { counts: {}, evaluation: { confusion_matrix: { tp: 2 }, metrics: { accuracy: null } },
    timings: { queue: { mean_ms: 0 }, processing: {}, ready: { p99_ms: 4700 } }, severity: {}, errors: {}, categories: { other: 3 } };
  assert.match(render(ArchiveResult, { data, locale: "ko" }), /통계가 없습니다/);
  data.counts = { total: 4, verified: 2 };
  const html = render(ArchiveResult, { data, locale: "en" });
  for (const text of ["50.0%", "0.00 s", "4.70 s", "Other", "Reference vs. analysis", "—"]) assert.ok(html.includes(text));
  assert.doesNotMatch(html, /NaN|Infinity|undefined/);
});
