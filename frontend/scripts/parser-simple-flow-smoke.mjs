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
const candidateVersionId = "00000670-1111-4111-8111-111111111111";
const chosenProfileId = "00000002-1111-4111-8111-111111111111";
const replacementProfileId = "00000001-1111-4111-8111-111111111111";
const source = parserWorkbenchV2Fixture({ partial: true, progress: true, codeFirst: true, iterative: true, authoringSave: true })
  .replace("export async function request(path,options={})", "async function fixtureWorkbenchRequest(path,options={})") + `
const restored = window.__RESTORED_PARSER_WORK;
if (restored) Object.assign(wb, restored.work);
let savedProtocolVersion = restored?.protocolVersion || null;
api.createParser = async payload => {
  wb.writes.push({ path: "/api/v1/admin/parsers", payload });
  savedProtocolVersion = { id: ${JSON.stringify(protocolVersionId)}, ...payload };
  throw new Error("synthetic connection loss after saving");
};
api.parsers = async () => ({items: [{id:'generic-http-v3', name:'Generic HTTP v3'}]});
api.parser = async id => {
  if (id !== wb.session?.candidate_version_id) throw new Error('synthetic parser unavailable');
  return {id, name:'Synthetic HTTP parser'};
};
api.signatureExplanations = async () => ({items:[]});
export async function request(path, options = {}) {
  const result = await fixtureWorkbenchRequest(path, options);
  if (path.endsWith("/catalog")) {
    if (savedProtocolVersion) result.parser_versions.push(savedProtocolVersion);
    result.model_profiles.push({id: ${JSON.stringify(chosenProfileId)}, name: "두 번째 내부 모델", model_name: "synthetic-second-vllm"});
  }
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
async function chooseModelAndStart(text) {
  const setup = page.locator(".pws-model"), submit = button(text, setup);
  await submit.waitFor(); assert.ok(await submit.isDisabled());
  await setup.getByRole("combobox").selectOption(chosenProfileId);
  assert.equal((await fixtureWrites("/discover$|/generate$")).length, 0, "Selecting a model does not start a job");
  assert.equal(await setup.getByRole("checkbox", { name: /원문을 보내/ }).count(), 0);
  assert.ok(await submit.isEnabled());
  await submit.click(); await setup.waitFor({ state: "hidden" });
}
function assertModel(job, profileId = chosenProfileId) {
  assert.equal(job.payload.profile_id, profileId);
  assert.equal(job.payload.internal_data_confirmed, true);
}
try {
  await page.goto("https://fixture.invalid/#configure/parsers/workbench");
  await button("새 파서 만들기").waitFor();
  await button("기존 표식 수집 형식").click();
  await page.waitForURL(/#configure\/parsers\/rules\//);
  await page.getByText("규칙 설정", { exact: true }).click();
  await page.locator(".pws-rule-detail .parser-json-inspector").waitFor();
  await snap("01a-saved-parser");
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
  await page.locator(".pws-model").waitFor();
  assert.equal(await page.evaluate(() => fixture.workbench.reads.filter(item => /\/sessions\/[^/]+$/.test(item.path)).length), 0, "Creating work does not immediately fetch the same session again");
  assert.equal((await fixtureWrites("/discover$|/generate$")).length, 0);
  await chooseModelAndStart("분류 시작");
  assertModel((await fixtureWrites("/discover$"))[0]);
  const [createSession] = await fixtureWrites("/sessions$");
  assert.equal(createSession.payload.baseline_version_id, protocolVersionId);
  const board = page.locator(".pws-group");
  await button("파서 만들기", board).waitFor();
  assert.ok(!(await board.innerText()).includes("별도 HTTP 검증"));
  await snap("03-review-groups");

  // Simulate the server retaining this job through a reload. Start with a
  // clean browser selection cache so the prior job's profile must be restored.
  const savedWork = await page.evaluate(() => JSON.parse(JSON.stringify(fixture.workbench)));
  await page.addInitScript(snapshot => { window.__RESTORED_PARSER_WORK = snapshot; }, {
    work: savedWork, protocolVersion: { id: protocolVersionId, ...saveProtocol.payload },
  });
  await page.evaluate(() => { sessionStorage.clear(); localStorage.clear(); });
  await page.reload();
  await button("파서 만들기", board).waitFor();
  assert.equal((await fixtureWrites("/discover$|/generate$")).length, 1, "Reopening does not start a model job");
  await board.getByText("그룹 관리", { exact: true }).click();
  await button("다시 분류", board).click();
  await page.waitForFunction(() => fixture.workbench.writes.filter(item => item.path.endsWith("/discover")).length === 2);
  assertModel((await fixtureWrites("/discover$"))[1]);
  assert.equal(await page.locator(".pws-model:visible").count(), 0);
  await button("파서 만들기", board).click();
  await page.waitForFunction(() => fixture.workbench.writes.some(item => item.path.endsWith("/generate")));
  assertModel((await fixtureWrites("/generate$"))[0]);
  assert.equal(await page.locator(".pws-model:visible").count(), 0);
  await review.waitFor();
  await page.waitForFunction(() => fixture.workbench.pendingParserProgress != null);
  await page.evaluate(() => { fixture.workbench.advanceParserProgress(); });
  const choiceBefore = await review.getByRole("combobox", { name: "로그", exact: true }).inputValue();
  await snap("04-generation-running");
  await page.waitForFunction(() => fixture.workbench.reads.some(item => item.path.endsWith("/jobs")));
  assert.equal(await review.getByRole("combobox", { name: "로그", exact: true }).inputValue(), choiceBefore);
  await page.evaluate(() => { while (fixture.workbench.pendingParserProgress) fixture.workbench.advanceParserProgress(); });
  await page.waitForFunction(() => fixture.workbench.writes.some(item => item.path.endsWith("/preview")));
  const requestsBeforeSettings = await fixtureWrites("/discover$|/generate$");
  await button("모델 설정").click();
  const settings = page.locator(".pws-model");
  const model = settings.getByRole("combobox", { name: "내부 모델", exact: true });
  assert.equal(await model.inputValue(), chosenProfileId);
  await model.selectOption(replacementProfileId);
  await button("모델 선택 저장", settings).click();
  await settings.waitFor({ state: "hidden" });
  assert.deepEqual(await fixtureWrites("/discover$|/generate$"), requestsBeforeSettings, "Saving model settings does not start a job");
  const log = review.getByRole("combobox", { name: "로그", exact: true });
  await log.selectOption("00000653-1111-4111-8111-111111111111");
  // Keep the synthetic group failed after its targeted retry so the rest of
  // this scenario still exercises saving an explicitly selected partial result.
  await page.evaluate(() => { fixture.workbench.partialFailureInjected = false; });
  await button("이 그룹만 다시 생성", review).click();
  await page.waitForFunction(() => fixture.workbench.pendingParserProgress != null);
  const retryWrites = await fixtureWrites("/generate$");
  assert.equal(retryWrites.length, 2);
  assertModel(retryWrites[1], replacementProfileId);
  assert.deepEqual(retryWrites[1].payload.group_ids, ["body-tail"]);
  assert.equal(await page.locator(".pws-model:visible").count(), 0);
  await page.evaluate(() => { while (fixture.workbench.pendingParserProgress) fixture.workbench.advanceParserProgress(); });
  await button("추출값 확인", next).waitFor();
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
  const reviewWrites = "/selection$|/preview$|/validate$|/expectations$|/save-candidate$";
  const priorReviewWrites = (await fixtureWrites(reviewWrites)).length;
  await review.getByText("작업 도구", { exact: true }).click();
  await button("저장할 그룹 선택", review).click();
  const saveChoice = review.getByRole("region", { name: "저장할 그룹 선택" });
  await saveChoice.getByRole("checkbox", { name: /본문 \/ 실제 문자열 보존/ }).uncheck();
  await button("선택한 그룹 사용", saveChoice).click();
  await button("추출값 확인", next).click();
  await button("추출값 2개 확인", review).click();
  await button("테스트용 파서 저장", next).click();
  const name = review.getByLabel("테스트용 파서 이름");
  await name.fill("Synthetic HTTP parser");
  await button("테스트용으로 저장", review).click();
  const draftTest = review.getByRole("link", { name: "테스트 만들기", exact: true });
  await draftTest.waitFor();
  assert.match(await draftTest.getAttribute("href"), new RegExp(`candidate_parser_version_id=${candidateVersionId}`));
  const draftWrites = (await fixtureWrites(reviewWrites)).slice(priorReviewWrites);
  assert.deepEqual(draftWrites.map(item => item.path.split("/").at(-1)), ["selection", "preview", "expectations", "save-candidate"]);
  assert.deepEqual(draftWrites[0].payload.selected_group_ids, ["http"]);
  assert.equal(draftWrites.at(-1).payload.review_scope, "authoring");
  assert.deepEqual(await page.evaluate(() => ({ locked: Boolean(fixture.workbench.session.rules_locked), revealed: Boolean(fixture.workbench.session.holdout_revealed) })),
    { locked: false, revealed: false });
  assert.ok(!(await log.innerText()).includes("별도 HTTP 검증"));
  assert.ok(!await page.evaluate(() => fixture.workbench.reads.some(item => /\/cases\/0000065[67]-/.test(item.path))));
  await snap("06a-authoring-saved");
  const workUrl = page.url();
  const writesBeforeDraftTest = await page.evaluate(() => [fixture.writes.length, fixture.workbench.writes.length]);
  await draftTest.click();
  await page.waitForURL(`**/#evaluate/tests/new?candidate_parser_version_id=${candidateVersionId}`);
  const draftParser = page.getByRole("combobox", { name: "파서 버전", exact: true });
  await draftParser.waitFor();
  assert.equal(await draftParser.inputValue(), candidateVersionId);
  assert.deepEqual(await page.evaluate(() => [fixture.writes.length, fixture.workbench.writes.length]), writesBeforeDraftTest);
  await page.goBack();
  await page.waitForURL(workUrl);
  await button("별도 로그 검증", next).click();
  const groupChoice = review.getByRole("region", { name: "검증 대상 선택" });
  assert.ok(!await groupChoice.getByRole("checkbox", { name: /본문 \/ 실제 문자열 보존/ }).isChecked());
  assert.equal((await fixtureWrites("/validate$")).length, 0);
  await button("1개 그룹 검증 시작", groupChoice).click();
  await page.waitForURL("**/verify");
  await next.getByText(/검증에 필요한 추출값/).waitFor();
  assert.equal((await fixtureWrites("/selection$")).length, 1);
  const validate = await fixtureWrites("/validate$"); assert.equal(validate.length, 1);
  assert.equal(await review.getByRole("combobox", { name: "로그 용도", exact: true }).inputValue(), "holdout");
  assert.equal(await log.inputValue(), "00000657-1111-4111-8111-111111111111", "Prefer a log selected for validation over baseline-only logs");
  const reviewResults = review.locator(".pws-review-results"), reviewSource = review.locator(".pws-review-source");
  const resultBox = await reviewResults.boundingBox(), sourceBox = await reviewSource.boundingBox();
  assert.ok(resultBox.x + resultBox.width < sourceBox.x && Math.abs(resultBox.y - sourceBox.y) <= 1, "Results are left of the original at desktop size");
  assert.doesNotMatch(await next.innerText(), /0\/0/);
  await button("미확인 추출값 보기", next).focus();
  await page.keyboard.press("Enter");
  assert.ok(await button("메서드", reviewResults).evaluate(node => node === document.activeElement), "The guidance moves keyboard focus to the missing field");
  assert.ok(await reviewSource.locator("mark[data-source-start]").count(), "The selected field highlights its original source");
  assert.ok(await button("원문 기준값 입력", reviewResults.locator(".pws-review-pane-head")).isVisible(), "Manual source review is visible without scrolling the extraction results");
  await snap("07-heldout-review");
  await button("추출값 2개 확인", review).click();
  await button("검증 결과 갱신", next).click();
  await button("테스트용 파서 저장", next).click();
  assert.equal(await name.inputValue(), "Synthetic HTTP parser");
  await button("테스트용으로 저장", review).click();
  const officialTest = review.getByRole("link", { name: "공식 테스트 만들기", exact: true });
  await officialTest.waitFor();
  assert.match(await officialTest.getAttribute("href"), new RegExp(`candidate_parser_version_id=${candidateVersionId}`));
  const writes = (await fixtureWrites(reviewWrites)).slice(priorReviewWrites);
  assert.deepEqual(writes.map(item => item.path.split("/").at(-1)),
    ["selection", "preview", "expectations", "save-candidate", "validate", "expectations", "validate", "save-candidate"]);
  assert.equal(writes.at(-1).payload.review_scope ?? "independent", "independent");
  assert.deepEqual(writes.map(item => item.payload.expected_revision), writes.map((_, index) => writes[0].payload.expected_revision + index));
  await snap("08-test-parser-saved");
  assert.ok(!(await fixtureWrites("promote|activate|production")).length);
  checks.push("catalog and log selection, model restore and targeted retry, live generation, selection retention, source highlighting, and technical JSON",
    "authoring review saves a test parser and opens a test preset while heldout stays hidden; optional independent validation retains the exact saved parser ID");
  await button("EN").click();
  await button("Theme").click();
  await button("Dark").click();
  await review.getByRole("link", { name: "Create Official Test", exact: true }).waitFor();
  assert.equal(await page.locator("html").getAttribute("data-theme"), "dark");
  await snap("09-dark-en-validation");
  await button("Theme").click();
  await button("SK").click();
  await button("KR").click();
  assert.equal(await page.locator("html").getAttribute("data-theme"), "sk");
  await snap("10-sk-ko-validation");
  await page.setViewportSize({ width: 683, height: 384 });
  await snap("11-validation-reflow", false);
  const narrowResults = await reviewResults.boundingBox(), narrowSource = await reviewSource.boundingBox();
  assert.ok(narrowResults.y + narrowResults.height < narrowSource.y, "At half desktop width the right pane flows below the results");
  await page.setViewportSize({ width: 390, height: 844 });
  await snap("12-mobile-validation", false);
  checks.push("keyboard focus on missing field, verified source highlight, desktop Light, EN Dark, KR SK, half desktop width and 390px mobile reflow");
  await page.setViewportSize({ width: 1366, height: 768 });
  await button("테마").click();
  await button("Light").click();
  const writesBeforeOfficialTest = await page.evaluate(() => [fixture.writes.length, fixture.workbench.writes.length]);
  await officialTest.click();
  await page.waitForURL(`**/#evaluate/tests/new?candidate_parser_version_id=${candidateVersionId}`);
  const parserVersion = page.getByRole("combobox", { name: "파서 버전", exact: true });
  await parserVersion.waitFor();
  assert.equal(await parserVersion.inputValue(), candidateVersionId);
  assert.ok(await page.locator("input[name='test-purpose'][value='official_evaluation']").isChecked());
  assert.deepEqual(await page.evaluate(() => [fixture.writes.length, fixture.workbench.writes.length]), writesBeforeOfficialTest);
  await snap("13-official-test-prefill", false);
  checks.push("Official Test opens with the saved candidate parser and submits nothing");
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
