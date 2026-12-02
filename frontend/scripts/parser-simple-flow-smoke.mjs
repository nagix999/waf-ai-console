// Exercise the current parser workspace using synthetic API responses.
import assert from "node:assert/strict";
import { existsSync, mkdtempSync, readFileSync, readdirSync, writeFileSync } from "node:fs";
import { homedir, tmpdir } from "node:os";
import { extname, join } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";
import { build } from "vite";
import { parserWorkbenchV2Fixture } from "./parser-workbench-v2-fixture.mjs";

const root = fileURLToPath(new URL("..", import.meta.url));
const output = mkdtempSync(join(tmpdir(), "waf-parser-workspace-"));
const assets = join(output, "dist");
const protocolVersionId = "00000664-1111-4111-8111-111111111111";
const source = parserWorkbenchV2Fixture({ partial: true, progress: true, codeFirst: true, iterative: true })
  .replace("export async function request(path,options={})", "async function fixtureWorkbenchRequest(path,options={})") + `
let savedProtocolVersion = null;
api.createParser = async payload => {
  wb.writes.push({ path: "/api/v1/admin/parsers", payload });
  savedProtocolVersion = { id: ${JSON.stringify(protocolVersionId)}, ...payload };
  throw new Error("synthetic connection loss after saving");
};
export async function request(path, options = {}) {
  const result = await fixtureWorkbenchRequest(path, options);
  if (path.endsWith("/catalog") && savedProtocolVersion) result.parser_versions.push(savedProtocolVersion);
  return result;
}
`;
await build({ root, configFile: join(root, "vite.config.js"), logLevel: "error",
  plugins: [{ name: "workspace-fixture", enforce: "pre", load: id => id === join(root, "src/api.js") ? source : null }],
  build: { outDir: assets, reportCompressedSize: false } });
const archive = join(homedir(), ".cache/uv/archive-v0");
const driver = process.env.PLAYWRIGHT_MODULE || readdirSync(archive).map(name => join(archive, name, "playwright/driver/package/index.mjs")).find(existsSync);
assert.ok(driver, "An installed Playwright is required");
const { chromium } = await import(pathToFileURL(driver).href);
const browser = await chromium.launch({ executablePath: process.env.CHROMIUM_PATH || join(homedir(), ".cache/ms-playwright/chromium-1208/chrome-linux64/chrome"), args: ["--no-sandbox"] });
const errors = [], external = [], screenshots = [];
const mime = { ".html": "text/html", ".js": "application/javascript", ".css": "text/css", ".woff2": "font/woff2", ".png": "image/png", ".svg": "image/svg+xml" };
const page = await browser.newPage({ viewport: { width: 1366, height: 768 }, reducedMotion: "reduce" });
page.setDefaultTimeout(10000);
page.on("pageerror", error => errors.push(error.message));
await page.route("**/*", route => {
  const url = new URL(route.request().url());
  if (url.origin !== "https://fixture.invalid") { external.push(url.href); return route.abort(); }
  const file = join(assets, url.pathname === "/" ? "index.html" : url.pathname.slice(1));
  if (file.startsWith(assets + "/") && existsSync(file)) return route.fulfill({ contentType: mime[extname(file)] || "application/octet-stream", body: readFileSync(file) });
  return route.abort();
});
await page.addInitScript(() => { localStorage.setItem("waf-console-theme", "light"); localStorage.setItem("waf-console-locale", "ko"); });
const checks = [];
const sleepFrame = () => page.evaluate(() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve))));
async function snap(name, scrollCheck = true) {
  await sleepFrame();
  const viewport = await page.evaluate(() => ({ width: innerWidth, height: innerHeight, scrollWidth: document.documentElement.scrollWidth, scrollHeight: document.documentElement.scrollHeight }));
  assert.ok(viewport.scrollWidth <= viewport.width + 1, name + " " + JSON.stringify(viewport));
  if (scrollCheck) assert.ok(viewport.scrollHeight <= viewport.height + 2, name + " " + JSON.stringify(viewport));
  assert.equal(await page.locator("dialog[open]").count(), 0, name);
  const path = join(output, name + ".png");
  await page.screenshot({ path, fullPage: true }); screenshots.push(path);
}
const button = (name, within = page) => within.getByRole("button", { name, exact: typeof name === "string" });
const fixtureWrites = pattern => page.evaluate(pattern => fixture.workbench.writes.filter(c => new RegExp(pattern).test(c.path)), pattern);
const review = page.locator(".pws-review");
const next = review.locator(".pws-review-next");
async function approve(text) {
  const setup = page.locator(".pws-model"), submit = button(text, setup);
  await submit.waitFor(); assert.ok(await submit.isDisabled());
  await setup.getByRole("combobox").selectOption("00000001-1111-4111-8111-111111111111");
  assert.ok(await submit.isDisabled());
  await setup.getByRole("checkbox", { name: "이 내부 모델로 원문을 보내는 것을 확인했습니다.", exact: true }).check();
  await submit.click(); await setup.waitFor({ state: "hidden" });
}
try {
  await page.goto("https://fixture.invalid/#configure/parsers");
  await button("새 파서 만들기").waitFor();
  await button("기존 표식 수집 형식").click();
  await page.locator(".pws-rule-detail .parser-json-inspector").waitFor();
  await button("← 목록").click(); await sleepFrame();
  assert.ok(await page.getByRole("heading", { name: "벤더별 파서", exact: true }).evaluate(node => node === document.activeElement));
  await snap("01-parser-list");
  await button("새 파서 만들기").click();
  await page.getByRole("combobox", { name: "데이터셋 버전", exact: true }).selectOption("00000621-1111-4111-8111-111111111111");
  await page.locator(".pws-intake-cases tbody tr").first().waitFor();
  await snap("02-choose-logs");
  await page.locator(".pws-intake-options summary").click();
  const baseline = page.getByRole("combobox", { name: "비교할 기존 파서", exact: true });
  const addProtocol = button("HTTP 버전 보완 추가");
  const excludedCase = page.getByRole("checkbox", { name: "아직 분류하지 않은 입력", exact: true });
  await excludedCase.uncheck();
  assert.equal(await baseline.inputValue(), "generic-http-v3");
  assert.equal((await fixtureWrites("/admin/parsers$")).length, 0);
  await addProtocol.click();
  await page.getByText("공통 파서 v4를 등록하지 못했습니다. 다시 시도하세요.").waitFor();
  assert.equal(await baseline.inputValue(), "generic-http-v3");
  await addProtocol.click();
  await addProtocol.waitFor({ state: "hidden" });
  assert.equal(await baseline.inputValue(), protocolVersionId);
  assert.equal(await excludedCase.isChecked(), false);
  assert.ok(await baseline.evaluate(node => node === document.activeElement));
  const [saveProtocol] = await fixtureWrites("/admin/parsers$");
  assert.equal((await fixtureWrites("/admin/parsers$")).length, 1);
  assert.equal(saveProtocol.payload.engine_version, "generic-http-v4");
  assert.equal(saveProtocol.payload.parent_id, "generic-http-v3");
  await snap("02a-protocol-baseline");
  await button("선택한 로그로 시작").click();
  assert.equal((await fixtureWrites("/discover$|/generate$")).length, 0);
  await approve("분류 시작");
  const [createSession] = await fixtureWrites("/sessions$");
  assert.equal(createSession.payload.baseline_version_id, protocolVersionId);
  await button("파서 만들기", page.locator(".pws-group")).waitFor();
  assert.ok(!(await page.locator(".pws-group").innerText()).includes("별도 HTTP 검증"));
  await snap("03-review-groups");
  await button("파서 만들기", page.locator(".pws-group")).click();
  assert.equal((await fixtureWrites("/generate$")).length, 0);
  await approve("생성 시작");
  await review.waitFor();
  await page.waitForFunction(() => fixture.workbench.pendingParserProgress != null);
  await page.evaluate(() => { fixture.workbench.advanceParserProgress(); });
  const choiceBefore = await review.getByRole("combobox", { name: "로그", exact: true }).inputValue();
  await snap("04-generation-running");
  await page.waitForFunction(() => fixture.workbench.reads.some(item => item.path.endsWith("/jobs")));
  assert.equal(await review.getByRole("combobox", { name: "로그", exact: true }).inputValue(), choiceBefore);
  await page.evaluate(() => { while (fixture.workbench.pendingParserProgress) fixture.workbench.advanceParserProgress(); });
  await page.waitForFunction(() => fixture.workbench.writes.some(item => item.path.endsWith("/preview")));
  const log = review.getByRole("combobox", { name: "로그", exact: true });
  const previousLog = button("이전 로그", review);
  const nextLog = button("다음 로그", review);
  const logIds = await log.locator("option").evaluateAll(options => options.map(option => option.value));
  assert.ok(logIds.length > 2);
  await log.selectOption(logIds[0]);
  assert.ok(await previousLog.isDisabled());
  await nextLog.click();
  assert.equal(await log.inputValue(), logIds[1]);
  await previousLog.click();
  assert.equal(await log.inputValue(), logIds[0]);
  await log.selectOption(logIds.at(-1));
  assert.ok(await nextLog.isDisabled());
  const groups = review.getByRole("combobox", { name: "그룹", exact: true });
  await groups.selectOption("http");
  assert.equal(await log.inputValue(), "00000654-1111-4111-8111-111111111111");
  assert.ok(await previousLog.isDisabled() && await nextLog.isDisabled());
  await groups.selectOption("");
  await log.selectOption("00000654-1111-4111-8111-111111111111");
  await button("메서드", review).click();
  assert.equal(await review.locator(".pw-raw-source mark").first().innerText(), "GET");
  assert.ok(!(await log.innerText()).includes("별도 HTTP 검증"));
  await snap("05-extraction-result");
  await review.getByText("작업 도구", { exact: true }).click();
  await button("현재 로그 기술 기록", review).click();
  await review.getByRole("button", { name: "JSON", exact: true }).click();
  await snap("06-technical-record");
  await button("추출 결과 보기", review).click();
  await button("검증할 그룹 선택", next).click();
  const groupChoice = review.getByRole("region", { name: "검증 대상 선택" });
  await groupChoice.getByRole("checkbox", { name: /본문 \/ 실제 문자열 보존/ }).uncheck();
  assert.equal((await fixtureWrites("/selection$|/validate$")).length, 0);
  await button("1개 그룹 검증 시작", groupChoice).click();
  await page.waitForURL("**/verify");
  await next.getByText(/검증에 필요한 추출값/).waitFor();
  assert.equal((await fixtureWrites("/selection$")).length, 1);
  const validate = await fixtureWrites("/validate$"); assert.equal(validate.length, 1);
  assert.equal(await review.getByRole("combobox", { name: "로그 용도", exact: true }).inputValue(), "holdout");
  assert.equal(await log.inputValue(), "00000657-1111-4111-8111-111111111111", "Prefer a log selected for validation over baseline-only logs");
  await snap("07-heldout-review");
  await button("추출값 2개 확인", review).click();
  await button("검증 결과 갱신", next).click();
  await button("테스트용 파서 저장", next).click();
  await review.getByLabel("테스트용 파서 이름").fill("Synthetic HTTP parser");
  await button("테스트용으로 저장", review).click();
  await review.getByRole("link", { name: "공식 테스트 만들기 →" }).waitFor();
  const writes = await fixtureWrites("/selection$|/validate$|/expectations$|/save-candidate$");
  assert.deepEqual(writes.map(item => item.path.split("/").at(-1)), ["selection", "validate", "expectations", "validate", "save-candidate"]);
  assert.deepEqual(writes[0].payload.selected_group_ids, ["http"]);
  assert.deepEqual(writes.map(item => item.payload.expected_revision), writes.map((_, index) => writes[0].payload.expected_revision + index));
  await snap("08-test-parser-saved");
  assert.ok(!(await fixtureWrites("promote|activate|production")).length);
  checks.push("home catalog detail and focus, choose logs, explicit consent, group review, live generation, selection retention, source highlighting, technical JSON, partial validation with explicit group lock, heldout reveal, reviewed value save, validation refresh and test parser save");
  await page.setViewportSize({ width: 390, height: 844 });
  await snap("09-mobile-validation", false);
  assert.deepEqual(errors, []);
  assert.deepEqual(external, []);
  const report = { output, screenshots, errors, external, checks };
  writeFileSync(join(output, "report.json"), JSON.stringify(report, null, 2));
  console.log(JSON.stringify(report));
} catch (error) {
  const path = join(output, "failure.png");
  await page.screenshot({ path, fullPage: true }).catch(() => {});
  console.error(JSON.stringify({ output, screenshots, errors, external, checks }));
  throw error;
} finally { await browser.close(); }
