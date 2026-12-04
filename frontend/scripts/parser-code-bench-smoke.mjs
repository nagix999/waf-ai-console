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
const baseline = "generic-http-v5";
const candidate = "generic-http-v6";
const candidateId = "00000680-1111-4111-8111-111111111111";
const datasetId = "00000681-1111-4111-8111-111111111111";
const caseId = "00000682-1111-4111-8111-111111111111";
const firstPartialId = "00000683-1111-4111-8111-111111111111";
const unreadId = "00000684-1111-4111-8111-111111111111";
const secondPartialId = "00000685-1111-4111-8111-111111111111";
const unavailableId = "00000686-1111-4111-8111-111111111111";
const testRunId = "00000687-1111-4111-8111-111111111111";
const testCaseId = "00000688-1111-4111-8111-111111111111";
const requestLine = "POST /health?item=1 HTTP/1.1";
const header = "Host: example.test";
const body = "본문 /@/ 값";
const raw = [requestLine, header, "", body].join("#015#12");
const endMarker = '" /@/';
const emptyBodyRaw = [requestLine, header, "", endMarker].join("#015#12");
const emptyBodyDatasetRaw = ["GET /health HTTP/1.1", header, "Content-Length: 0"].join("#015#12");
const span = value => {
  const start = raw.indexOf(value);
  assert.ok(start >= 0);
  return [Array.from(raw.slice(0, start)).length, Array.from(raw.slice(0, start + value.length)).length];
};
const parsed = {
  parse_status: "success", method: "POST", uri: "/health", protocol: "HTTP/1.1",
  query: [["item", "1"]], query_status: "present", headers: { host: ["example.test"] }, body, body_status: "present",
  raw_source_spans: { method: [span("POST")], path: [span("/health")], protocol: [span("HTTP/1.1")],
    query: [span("item=1")], headers: [span(header)], body: [span(body)] },
  warnings: ["capture_serialization_unverified"],
};
const previous = { ...parsed, body_status: undefined };
const comparison = { raw_payload: raw, source_bytes: Buffer.byteLength(raw), source: null,
  results: [{ engine_version: baseline, parsed: previous, valid_source_spans: true },
    { engine_version: candidate, parsed, valid_source_spans: true }],
  changed_fields: [] };
const emptyBodySpans = { ...parsed.raw_source_spans };
delete emptyBodySpans.body;
const emptyBodyComparison = { ...comparison, raw_payload: emptyBodyRaw, source_bytes: Buffer.byteLength(emptyBodyRaw),
  results: [{ ...comparison.results[0], parsed: { ...previous, body: endMarker,
    raw_source_spans: { ...emptyBodySpans, body: [[emptyBodyRaw.length - endMarker.length, emptyBodyRaw.length]] } } },
    { engine_version: candidate, valid_source_spans: true,
      parsed: { ...parsed, body: "", body_status: "absent", raw_source_spans: emptyBodySpans } }],
  changed_fields: ["body"] };
const firstPartial = "GET /first HTTP/1.1#015#12Host: example.test#015#12Content-Length: 5";
const secondPartial = "GET /later HTTP/1.1#015#12Host: example.test#015#12Content-Length: 5";
const unread = "HTTP 요청을 포함하지 않는 합성 값";
function datasetCase(id, name, oldStatus, newStatus, errorCode = null) {
  return { case_id: id, case_name: name, statuses: { [baseline]: oldStatus, [candidate]: newStatus }, error_code: errorCode };
}
const batch = { dataset_version_id: datasetId, engine_versions: [baseline, candidate], total: 5,
  counts: { [baseline]: { success: 0, partial: 3, failed: 1, unavailable: 1 }, [candidate]: { success: 1, partial: 2, failed: 1, unavailable: 1 } },
  items: [datasetCase(caseId, "합성 요청 로그", "partial", "success"),
    datasetCase(firstPartialId, "일부 인식 첫 로그", "partial", "partial"),
    datasetCase(unreadId, "미인식 로그", "failed", "failed"),
    datasetCase(secondPartialId, "일부 인식 다음 로그", "partial", "partial"),
    datasetCase(unavailableId, "원문 확인 불가", "unavailable", "unavailable", "parser_source_unreadable")],
};
function partialParsed(value, uri, contentLength = "5") {
  const targetStart = value.indexOf(uri), protocolStart = value.indexOf("HTTP/1.1");
  return { parse_status: "partial", method: "GET", uri, protocol: "HTTP/1.1", query: [],
    headers: { host: ["example.test"], "content-length": [contentLength] }, body: "", body_status: "unrecognized", warnings: ["headers_terminator_missing"],
    raw_source_spans: { method: [[0, 3]], path: [[targetStart, targetStart + uri.length]],
      protocol: [[protocolStart, protocolStart + 8]], headers: [[value.indexOf(header), value.length]],
      request_target: [[targetStart, targetStart + uri.length]] },
  };
}
const unreadParsed = { parse_status: "failed", method: null, uri: null, protocol: null, query: [],
  headers: {}, body: "", warnings: ["request_line_not_recognized"], raw_source_spans: {} };
function detail(value, id, oldParsed, newParsed, comparisonStatus = newParsed.parse_status) {
  const changedFields = Object.keys(newParsed).filter(field => JSON.stringify(oldParsed[field]) !== JSON.stringify(newParsed[field]));
  return { raw_payload: value, source_bytes: Buffer.byteLength(value),
    source: { kind: "dataset_version", case_id: id, case_name: batch.items.find(item => item.case_id === id).case_name },
    results: [{ engine_version: baseline, parsed: oldParsed, valid_source_spans: true },
      { engine_version: candidate, parsed: newParsed, valid_source_spans: true, comparison_status: comparisonStatus }],
    changed_fields: changedFields,
  };
}
const firstPartialParsed = partialParsed(firstPartial, "/first");
const secondPartialParsed = partialParsed(secondPartial, "/later");
const emptyBodyDatasetParsed = partialParsed(emptyBodyDatasetRaw, "/health", "0");
const details = { [caseId]: detail(emptyBodyDatasetRaw, caseId, emptyBodyDatasetParsed,
    { ...emptyBodyDatasetParsed, query_status: "absent", body_status: "absent" }, "success"),
  [firstPartialId]: detail(firstPartial, firstPartialId, { ...firstPartialParsed, body_status: undefined }, firstPartialParsed),
  [unreadId]: detail(unread, unreadId, unreadParsed, { ...unreadParsed, query_status: "unrecognized" }),
  [secondPartialId]: detail(secondPartial, secondPartialId, secondPartialParsed, secondPartialParsed),
};

const source = r5BrowserFixture() + `
const codeBase = ${JSON.stringify(base)};
const fixtureCandidate = ${JSON.stringify(candidateId)};
const fixtureDataset = ${JSON.stringify(datasetId)};
const fixtureTest = ${JSON.stringify(testRunId)};
const fixtureTestCase = ${JSON.stringify(testCaseId)};
const fixtureComparison = ${JSON.stringify(comparison)};
const fixtureEmptyBodyComparison = ${JSON.stringify(emptyBodyComparison)};
const fixtureBatch = ${JSON.stringify(batch)};
const fixtureDetails = ${JSON.stringify(details)};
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
    {engine_version:'generic-http-v4', name:'Generic HTTP v4', version_id:null, active:false},
    {engine_version:${JSON.stringify(baseline)}, name:'Generic HTTP v5', version_id:null, active:false},
    {engine_version:${JSON.stringify(candidate)}, name:'Generic HTTP v6', version_id:savedCodeParser?.id || null, active:false},
  ], active_version_id:'generic-http-v3', limits:{source_bytes:65536}};
  if (path === codeBase + '/catalog') return {dataset_versions:[{id:fixtureDataset, dataset_name:'합성 입력', name:'검토본'}],
    test_runs:[{id:fixtureTest, name:'합성 테스트'}]};
  if (path === codeBase + '/source-preview' && payload.source.test_run_id === fixtureTest) {
    return {items:[{case_id:fixtureTestCase, case_name:'합성 테스트 문항'}], total:1};
  }
  if (path === codeBase + '/compare-code/dataset' && payload.dataset_version_id === fixtureDataset) return fixtureBatch;
  if (path === codeBase + '/compare-code') {
    if (!payload.source) return fixtureComparison;
    if (payload.source.test_run_id === fixtureTest && payload.source.case_id === fixtureTestCase) {
      return {...fixtureEmptyBodyComparison, source:{kind:'test_run', case_id:fixtureTestCase, case_name:'합성 테스트 문항'}};
    }
    if (payload.source.dataset_version_id === fixtureDataset && fixtureDetails[payload.source.case_id]) {
      return fixtureDetails[payload.source.case_id];
    }
  }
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
  await baselineSelect.getByRole("option", { name: "HTTP v5", exact: true }).waitFor({ state: "attached" });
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
  const version = results.getByRole("button", { name: "HTTP v6 HTTP 버전", exact: true });
  await version.focus();
  await version.press("Enter");
  await original.locator("mark").waitFor();
  assert.equal(await original.locator("mark").textContent(), "HTTP/1.1");
  assert.equal(await original.textContent(), raw);
  assert.equal(await version.getAttribute("aria-pressed"), "true");
  await results.getByRole("button", { name: "HTTP v6 본문", exact: true }).click();
  assert.equal(await original.locator("mark").textContent(), body);
  const before = await page.evaluate(() => fixture.writes.length);
  assert.equal(before, 0, "Comparison should not register a version, start a model task or update Production");
  const desktopSource = await sourcePane.boundingBox();
  const desktopResults = await results.boundingBox();
  assert.ok(desktopSource.x + desktopSource.width <= desktopResults.x);
  await capture("01-manual-comparison");

  await page.setViewportSize({ width: 390, height: 844 });
  await results.getByRole("button", { name: "HTTP v6 헤더", exact: true }).click();
  assert.equal(await original.locator("mark").textContent(), header);
  const narrowSource = await sourcePane.boundingBox();
  const narrowResults = await results.boundingBox();
  assert.ok(narrowSource.y + narrowSource.height <= narrowResults.y);
  await capture("02-narrow-comparison");
  await page.setViewportSize({ width: 1366, height: 768 });

  const logSource = bench.getByRole("combobox", { name: "로그 출처", exact: true });
  await logSource.selectOption("test");
  await bench.getByRole("combobox", { name: "테스트", exact: true }).selectOption(testRunId);
  await bench.getByRole("combobox", { name: "비교할 로그", exact: true }).selectOption(testCaseId);
  await compare.click();
  await original.waitFor();
  assert.equal(await original.textContent(), emptyBodyRaw);
  const bodyCells = results.getByRole("row").filter({ has: page.getByRole("rowheader", { name: /^본문/ }) }).getByRole("cell");
  const queryCells = results.getByRole("row").filter({ has: page.getByRole("rowheader", { name: /^쿼리/ }) }).getByRole("cell");
  assert.deepEqual(await bodyCells.allTextContents(), [endMarker, "본문 없음"]);
  assert.equal(await results.getByRole("button", { name: "HTTP v6 본문", exact: true }).count(), 0);

  await logSource.selectOption("dataset");
  const datasets = bench.getByRole("combobox", { name: "데이터셋 버전", exact: true });
  const compareDataset = bench.getByRole("button", { name: "데이터셋 전체 비교", exact: true });
  assert.ok(await compareDataset.isDisabled());
  await datasets.selectOption(datasetId);
  assert.equal(await bench.getByRole("combobox", { name: "비교할 로그", exact: true }).count(), 0);
  assert.equal(await page.evaluate(() => fixture.codeRequests.filter(item => item.path.endsWith("/compare-code/dataset")).length), 0);
  await compareDataset.click();

  const summary = bench.getByRole("region", { name: "데이터셋 비교 결과", exact: true });
  await summary.waitFor();
  assert.match(await summary.getByRole("heading").textContent(), /5건/);
  const status = name => summary.getByRole("button", { name, exact: true });
  const filters = [["HTTP v5 인식", 0], ["HTTP v5 미인식", 1], ["HTTP v6 인식", 1],
    ["HTTP v6 일부 인식", 2], ["HTTP v6 미인식", 1], ["HTTP v6 비교 불가", 1]];
  for (const [name, count] of filters) assert.equal(await status(name).locator("b").textContent(), String(count));
  assert.equal(await status("전체 보기").getAttribute("aria-pressed"), "true");
  const accessibility = await page.context().newCDPSession(page);
  const { root: documentNode } = await accessibility.send("DOM.getDocument");
  const { nodeId } = await accessibility.send("DOM.querySelector", {
    nodeId: documentNode.nodeId, selector: '[aria-label="HTTP v6 일부 인식"]',
  });
  const { nodes } = await accessibility.send("Accessibility.queryAXTree", { nodeId, role: "button" });
  assert.equal(nodes[0]?.description?.value, "2");
  await accessibility.detach();
  const selectedLog = summary.getByRole("combobox", { name: "비교한 로그", exact: true });
  const previousLog = status("이전 로그");
  const nextLog = status("다음 로그");
  const waitForRaw = value => page.waitForFunction(text => document.querySelector(".parser-code-bench pre.pw-raw-source")?.textContent === text, value);
  assert.equal(await selectedLog.inputValue(), caseId);
  await waitForRaw(emptyBodyDatasetRaw);
  assert.deepEqual(await bodyCells.allTextContents(), ["미인식", "본문 없음"]);
  assert.deepEqual(await queryCells.allTextContents(), ["쿼리 없음", "쿼리 없음"]);
  assert.deepEqual(await results.locator(".parser-code-state").allTextContents(), ["일부 인식", "인식"]);
  await capture("03-dataset-comparison");

  await status("HTTP v6 인식").click();
  assert.equal(await selectedLog.inputValue(), caseId);
  assert.ok(await previousLog.isDisabled());
  assert.ok(await nextLog.isDisabled());
  await status("HTTP v6 일부 인식").focus();
  await status("HTTP v6 일부 인식").press("Enter");
  await waitForRaw(firstPartial);
  assert.deepEqual(await bodyCells.allTextContents(), ["미인식", "미인식"]);
  assert.equal(await selectedLog.inputValue(), firstPartialId);
  assert.equal(await status("HTTP v6 일부 인식").getAttribute("aria-pressed"), "true");
  assert.equal(await original.locator("mark").count(), 0);
  assert.ok(await previousLog.isDisabled());
  await nextLog.click();
  await waitForRaw(secondPartial);
  assert.equal(await selectedLog.inputValue(), secondPartialId);
  assert.ok(await nextLog.isDisabled());
  await previousLog.click();
  await waitForRaw(firstPartial);
  assert.equal(await selectedLog.inputValue(), firstPartialId);
  await capture("04-filtered-dataset");
  await page.setViewportSize({ width: 390, height: 844 });
  await capture("05-narrow-filtered-dataset");
  await page.setViewportSize({ width: 1366, height: 768 });

  await status("HTTP v6 미인식").click();
  await waitForRaw(unread);
  assert.equal(await selectedLog.inputValue(), unreadId);
  assert.deepEqual(await queryCells.allTextContents(), ["미인식", "미인식"]);
  await status("전체 보기").click();
  assert.equal(await selectedLog.inputValue(), unreadId);
  assert.equal(await original.textContent(), unread);
  await status("HTTP v6 비교 불가").click();
  await results.getByRole("alert").waitFor();
  assert.equal(await selectedLog.inputValue(), unavailableId);
  assert.equal(await original.count(), 0);
  await status("HTTP v5 인식").click();
  await summary.getByText("이 상태에 해당하는 로그가 없습니다.", { exact: true }).waitFor();
  assert.equal(await selectedLog.count(), 0);
  assert.equal(await original.count(), 0);
  await status("전체 보기").click();
  await selectedLog.selectOption(caseId);
  await waitForRaw(emptyBodyDatasetRaw);

  const calls = await page.evaluate(() => fixture.codeRequests);
  assert.ok(calls.every(call => call.cache === "no-store"));
  assert.deepEqual(calls.filter(item => item.path.endsWith("/compare-code/dataset")).map(item => item.payload), [
    { dataset_version_id: datasetId, engine_versions: [baseline, candidate] },
  ]);
  const singleCalls = calls.filter(item => item.path.endsWith("/compare-code")).map(item => item.payload);
  assert.deepEqual(singleCalls.slice(0, 2), [
    { engine_versions: [baseline, candidate], raw_payload: raw },
    { engine_versions: [baseline, candidate], source: { test_run_id: testRunId, case_id: testCaseId } },
  ]);
  const datasetDetailCalls = singleCalls.slice(2);
  assert.deepEqual(new Set(datasetDetailCalls.map(call => call.source.case_id)), new Set(Object.keys(details)));
  for (const call of datasetDetailCalls) assert.deepEqual(call, {
    engine_versions: [baseline, candidate], source: { dataset_version_id: datasetId, case_id: call.source.case_id },
  });
  assert.deepEqual(calls.filter(item => item.path.endsWith("/source-preview")).map(item => item.payload.source), [{ test_run_id: testRunId }]);

  await results.getByRole("button", { name: "HTTP v6로 테스트", exact: true }).click();
  await page.waitForURL(`**/#evaluate/tests/new?candidate_parser_version_id=${candidateId}`);
  const parser = page.getByRole("combobox", { name: "파서 버전", exact: true });
  await parser.waitFor();
  assert.equal(await parser.inputValue(), candidateId);
  assert.deepEqual(await page.evaluate(() => fixture.writes), [{ name: "createParser", payload: {
    name: "Generic HTTP v6", engine_version: candidate, parent_id: "generic-http-v3",
  } }]);
  assert.deepEqual(await page.evaluate(() => fixture.unknown), []);
  assert.deepEqual(pageErrors, []);
  assert.deepEqual(external, []);
  await capture("06-test-candidate");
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
