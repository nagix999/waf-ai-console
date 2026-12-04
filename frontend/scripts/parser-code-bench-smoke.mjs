// Browser smoke against synthetic responses only. The route blocks all external requests.
import assert from "node:assert/strict";
import { existsSync, mkdtempSync, readFileSync, readdirSync, writeFileSync } from "node:fs";
import { homedir, tmpdir } from "node:os";
import { extname, join } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";
import { build } from "vite";
import { r5BrowserFixture } from "./r5-browser-fixture.mjs";

const root = fileURLToPath(new URL("..", import.meta.url));
const output = mkdtempSync(join(tmpdir(), "waf-parser-code-bench-"));
const assets = join(output, "dist");
const base = "/api/v1/admin/parser-workbench";
const baseline = "generic-http-v4";
const candidate = "generic-http-v5";
const candidateId = "00000680-1111-4111-8111-111111111111";
const datasetId = "00000681-1111-4111-8111-111111111111";
const caseId = "00000682-1111-4111-8111-111111111111";
const requestLine = "POST /health?item=1 HTTP/1.1";
const header = "Host: example.test";
const body = "본문 /@/ 값";
const raw = [requestLine, header, "", body].join("#015#12");
const span = value => {
  const start = raw.indexOf(value);
  assert.ok(start >= 0);
  return [Array.from(raw.slice(0, start)).length, Array.from(raw.slice(0, start + value.length)).length];
};
const parsed = {
  parse_status: "success", method: "POST", uri: "/health", protocol: "HTTP/1.1",
  query: [["item", "1"]], headers: { host: ["example.test"] }, body,
  raw_source_spans: { method: [span("POST")], path: [span("/health")], protocol: [span("HTTP/1.1")],
    query: [span("item=1")], headers: [span(header)], body: [span(body)] },
  warnings: ["capture_serialization_unverified"],
};
const previous = { ...parsed, parse_status: "partial", protocol: null, headers: {}, body: "",
  warnings: ["request_protocol_not_recognized", "headers_terminator_missing"],
  raw_source_spans: { method: parsed.raw_source_spans.method, path: parsed.raw_source_spans.path, query: parsed.raw_source_spans.query } };
const cases = [{ case_id: caseId, case_name: "합성 요청 로그", waf_vendor: "합성 장비", parser_status: "partial" }];
const comparison = { raw_payload: raw, source_bytes: Buffer.byteLength(raw), source: null,
  results: [{ engine_version: baseline, parsed: previous, valid_source_spans: true },
    { engine_version: candidate, parsed, valid_source_spans: true }],
  changed_fields: ["parse_status", "protocol", "headers", "body", "warnings", "raw_source_spans"] };

const source = r5BrowserFixture() + `
const codeBase = ${JSON.stringify(base)};
const fixtureCandidate = ${JSON.stringify(candidateId)};
const fixtureDataset = ${JSON.stringify(datasetId)};
const fixtureCases = ${JSON.stringify(cases)};
const fixtureComparison = ${JSON.stringify(comparison)};
state.codeRequests = [];
let savedCodeParser = null;
const oldParsers = methods.parsers;
methods.parsers = async () => {
  const original = await oldParsers();
  return {...original, items: savedCodeParser ? [...original.items, savedCodeParser] : original.items};
};
methods.createParser = async payload => {
  state.writes.push({name:'createParser', payload});
  savedCodeParser = { ...payload, id: fixtureCandidate };
  return savedCodeParser;
};
export async function request(path, options = {}) {
  const payload = options.body ? JSON.parse(options.body) : null;
  state.codeRequests.push({path, method: options.method || 'GET', cache: options.cache, payload});
  if (path === codeBase + '/code-parsers') return {items: [
    {engine_version:'generic-http-v3', name:'Generic HTTP v3', version_id:'generic-http-v3', active:true},
    {engine_version:${JSON.stringify(baseline)}, name:'Generic HTTP v4', version_id:null, active:false},
    {engine_version:${JSON.stringify(candidate)}, name:'Generic HTTP v5', version_id:savedCodeParser?.id || null, active:false},
  ], active_version_id:'generic-http-v3', limits:{source_bytes:65536}};
  if (path === codeBase + '/catalog') return {dataset_versions:[{id:fixtureDataset, dataset_name:'합성 입력', name:'검토본'}]};
  if (path === codeBase + '/source-preview') return {items:fixtureCases, total:fixtureCases.length};
  if (path === codeBase + '/compare-code') return {...fixtureComparison, source: payload.source ?
    {kind:'dataset_version', ...fixtureCases[0]} : null};
  state.unknown.push(path);
  throw Error('Unexpected synthetic request');
}
`;

await build({ root, configFile: join(root, "vite.config.js"), logLevel: "error",
  plugins: [{ name: "code-bench-fixture", enforce: "pre", load: id => id === join(root, "src/api.js") ? source : null }],
  build: { outDir: assets, reportCompressedSize: false } });
const archive = join(homedir(), ".cache/uv/archive-v0");
const driver = process.env.PLAYWRIGHT_MODULE || readdirSync(archive).map(name => join(archive, name, "playwright/driver/package/index.mjs")).find(existsSync);
assert.ok(driver, "An installed Playwright is required");
const { chromium } = await import(pathToFileURL(driver).href);
const browser = await chromium.launch({ executablePath: process.env.CHROMIUM_PATH || join(homedir(), ".cache/ms-playwright/chromium-1208/chrome-linux64/chrome"), args: ["--no-sandbox"] });
const page = await browser.newPage({ viewport: { width: 1366, height: 768 }, reducedMotion: "reduce" });
const pageErrors = [], external = [], screenshots = [];
const mime = { ".html": "text/html", ".js": "application/javascript", ".css": "text/css", ".woff2": "font/woff2", ".png": "image/png", ".svg": "image/svg+xml" };
page.setDefaultTimeout(10000);
page.on("pageerror", error => pageErrors.push(error.message));
await page.route("**/*", route => {
  const url = new URL(route.request().url());
  if (url.origin !== "https://fixture.invalid") { external.push(url.href); return route.abort(); }
  const file = join(assets, url.pathname === "/" ? "index.html" : url.pathname.slice(1));
  if (file.startsWith(assets + "/") && existsSync(file)) return route.fulfill({ contentType: mime[extname(file)] || "application/octet-stream", body: readFileSync(file) });
  return route.abort();
});
await page.addInitScript(() => { localStorage.setItem("waf-console-theme", "light"); localStorage.setItem("waf-console-locale", "ko"); });

async function capture(name) {
  const layout = await page.evaluate(async () => {
    window.scrollTo({ top: 0, behavior: "instant" });
    await new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)));
    return { width: innerWidth, document: document.documentElement.scrollWidth };
  });
  assert.ok(layout.document <= layout.width + 1, `${name} overflows the viewport`);
  const filename = join(output, `${name}.png`);
  await page.screenshot({ path: filename, fullPage: true });
  screenshots.push(filename);
}

try {
  await page.goto("https://fixture.invalid/#configure/parsers");
  const bench = page.locator(".parser-code-bench");
  await bench.waitFor();
  const baselineSelect = bench.getByRole("combobox", { name: "기준 파서", exact: true });
  const candidateSelect = bench.getByRole("combobox", { name: "비교 파서", exact: true });
  await baselineSelect.getByRole("option", { name: "HTTP v4", exact: true }).waitFor({ state: "attached" });
  assert.equal(await baselineSelect.inputValue(), baseline);
  assert.equal(await candidateSelect.inputValue(), candidate);
  assert.equal(await bench.getByRole("button", { name: /파서 만들기|LLM/ }).count(), 0);
  const compare = bench.getByRole("button", { name: "파싱 비교", exact: true });
  assert.ok(await compare.isDisabled());
  await bench.getByRole("textbox", { name: "로그 원문", exact: true }).fill(raw);
  await compare.click();

  const results = bench.getByRole("region", { name: "파싱 비교 결과" });
  const sourcePane = bench.getByRole("region", { name: "원문 입력" });
  const original = bench.locator("pre.pw-raw-source");
  const version = results.getByRole("button", { name: "HTTP v5 HTTP 버전", exact: true });
  await version.focus();
  await version.press("Enter");
  await original.locator("mark").waitFor();
  assert.equal(await original.locator("mark").textContent(), "HTTP/1.1");
  assert.equal(await original.textContent(), raw);
  assert.equal(await version.getAttribute("aria-pressed"), "true");
  const before = await page.evaluate(() => fixture.writes.length);
  assert.equal(before, 0, "Comparison should not register a version, start a model task or update Production");
  const desktopSource = await sourcePane.boundingBox();
  const desktopResults = await results.boundingBox();
  assert.ok(desktopSource.x + desktopSource.width <= desktopResults.x);
  await capture("01-manual-comparison");

  await page.setViewportSize({ width: 390, height: 844 });
  await results.getByRole("button", { name: "HTTP v5 헤더", exact: true }).click();
  assert.equal(await original.locator("mark").textContent(), header);
  const narrowSource = await sourcePane.boundingBox();
  const narrowResults = await results.boundingBox();
  assert.ok(narrowSource.y + narrowSource.height <= narrowResults.y);
  await capture("02-narrow-comparison");
  await page.setViewportSize({ width: 1366, height: 768 });

  await bench.getByRole("combobox", { name: "로그 출처", exact: true }).selectOption("dataset");
  const datasets = bench.getByRole("combobox", { name: "데이터셋 버전", exact: true });
  await datasets.selectOption(datasetId);
  await bench.getByRole("combobox", { name: "비교할 로그", exact: true }).selectOption(caseId);
  await compare.click();
  await results.getByRole("button", { name: "HTTP v5 본문", exact: true }).click();
  assert.equal(await original.locator("mark").textContent(), body);
  const calls = await page.evaluate(() => fixture.codeRequests);
  assert.ok(calls.every(call => call.cache === "no-store"));
  assert.deepEqual(calls.filter(item => item.path.endsWith("/compare-code")).map(item => item.payload), [
    { engine_versions: [baseline, candidate], raw_payload: raw },
    { engine_versions: [baseline, candidate], source: { dataset_version_id: datasetId, case_id: caseId } },
  ]);
  assert.deepEqual(calls.filter(item => item.path.endsWith("/source-preview")).map(item => item.payload.source), [{ dataset_version_id: datasetId }]);

  await results.getByRole("button", { name: "HTTP v5로 테스트", exact: true }).click();
  await page.waitForURL(`**/#evaluate/tests/new?candidate_parser_version_id=${candidateId}`);
  const parser = page.getByRole("combobox", { name: "파서 버전", exact: true });
  await parser.waitFor();
  assert.equal(await parser.inputValue(), candidateId);
  assert.deepEqual(await page.evaluate(() => fixture.writes), [{ name: "createParser", payload: {
    name: "Generic HTTP v5", engine_version: candidate, parent_id: "generic-http-v3",
  } }]);
  assert.deepEqual(await page.evaluate(() => fixture.unknown), []);
  assert.deepEqual(pageErrors, []);
  assert.deepEqual(external, []);
  await capture("03-test-candidate");
  const report = { status: "passed", output, screenshots, pageErrors, external };
  writeFileSync(join(output, "report.json"), JSON.stringify(report, null, 2));
  console.log(JSON.stringify(report));
} catch (error) {
  await page.screenshot({ path: join(output, "failure.png"), fullPage: true });
  console.error(`Parser code bench smoke failed. Screenshots in ${output}`);
  throw error;
} finally {
  await browser.close();
}
