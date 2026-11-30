// Actual React/CSS, synthetic partial generation only. No service, DB or LLM calls.
import assert from "node:assert/strict";
import { existsSync, readdirSync, mkdtempSync } from "node:fs";
import { homedir, tmpdir } from "node:os";
import { join } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";
import { build } from "esbuild";
import { parserWorkbenchV2PartialFixture } from "./parser-workbench-v2-fixture.mjs";

const output = mkdtempSync(join(tmpdir(), "waf-parser-partial-"));
const bundle = await build({
  stdin: { contents: `import {createRoot} from 'react-dom/client';import App from './App.jsx';import './styles.css';import './console.css';import './lifecycle.css';import './r3.css';import './workspacePolish.css';createRoot(document.getElementById('root')).render(<App/>);`, loader: "jsx", resolveDir: fileURLToPath(new URL("../src", import.meta.url)) },
  plugins: [{ name: "offline-partial-api", setup(builder) { builder.onLoad({ filter: /\/api\.js$/ }, () => ({ contents: parserWorkbenchV2PartialFixture(), loader: "js" })); } }],
  bundle: true, write: false, outfile: join(output, "bundle.js"), platform: "browser", format: "iife", jsx: "automatic",
  define: { "process.env.NODE_ENV": '"production"' }, loader: { ".md": "text", ".woff2": "dataurl" }, logLevel: "silent",
});
const archive = join(homedir(), ".cache/uv/archive-v0");
const driver = process.env.PLAYWRIGHT_MODULE || readdirSync(archive).map(name => join(archive, name, "playwright/driver/package/index.mjs")).find(existsSync);
if (!driver) throw Error("An existing development browser is required; no download is attempted.");
const { chromium } = await import(pathToFileURL(driver).href);
const browser = await chromium.launch({ executablePath: process.env.CHROMIUM_PATH || join(homedir(), ".cache/ms-playwright/chromium-1208/chrome-linux64/chrome"), headless: true, args: ["--no-sandbox"] });
const errors = [], network = [], screenshots = [];
let page;
const caseId = number => `${String(number).padStart(8, "0")}-1111-4111-8111-111111111111`;

async function openApp() {
  const current = await browser.newPage({ viewport: { width: 1600, height: 1050 }, reducedMotion: "reduce" });
  current.setDefaultTimeout(10000);
  current.on("pageerror", error => errors.push(error.message));
  await current.route("**/*", route => route.request().url().split("#")[0] === "https://fixture.invalid/"
    ? route.fulfill({ contentType: "text/html", body: '<html lang="ko"><head><meta name="viewport" content="width=device-width,initial-scale=1"></head><body><div id="root"></div></body></html>' })
    : (network.push(route.request().url()), route.abort()));
  await current.goto("https://fixture.invalid/");
  await current.addStyleTag({ content: bundle.outputFiles.find(file => file.path.endsWith(".css")).text });
  await current.addScriptTag({ content: bundle.outputFiles.find(file => file.path.endsWith(".js")).text });
  await current.locator(".r3-overview").waitFor();
  return current;
}

async function screenshot(name) {
  const path = join(output, `${name}.png`);
  await page.screenshot({ path, fullPage: true }); screenshots.push(path);
  assert.equal(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), true, `${name}: horizontal overflow`);
  assert.ok(await page.locator("dialog[open]").count() <= 1, "Do not stack modal dialogs");
}

function controls(current) {
  const formats = () => current.getByRole("dialog", { name: "형식과 규칙", exact: true });
  const openFormats = async () => { await current.getByRole("button", { name: "형식과 규칙", exact: true }).click(); await formats().waitFor(); };
  const closeFormats = async () => { await current.keyboard.press("Escape"); await formats().waitFor({ state: "hidden" }); };
  async function model(button) {
    assert.equal(await button.isDisabled(), false, "Prepared-rule selection must not disable per-format generation");
    await button.click();
    const dialog = current.getByRole("dialog").filter({ has: current.getByRole("combobox", { name: "검증된 내부 vLLM", exact: true }) });
    await dialog.getByRole("combobox").selectOption(caseId(1));
    assert.equal(await dialog.getByRole("button", { name: "확인 후 요청", exact: true }).isDisabled(), true);
    await dialog.getByRole("checkbox").check(); await dialog.getByRole("button", { name: "확인 후 요청", exact: true }).click();
    await dialog.waitFor({ state: "hidden" });
  }
  return { formats, openFormats, closeFormats, model };
}

async function createPartial(current) {
  const actions = controls(current), { formats, openFormats, model } = actions;
  await current.evaluate(() => { location.hash = "#configure/parsers"; });
  await current.getByRole("button", { name: "규칙 만들기", exact: true }).click();
  await current.getByRole("combobox", { name: "평가 데이터셋", exact: true }).selectOption(caseId(620));
  await current.getByRole("combobox", { name: "고정 버전", exact: true }).selectOption(caseId(621));
  await current.getByRole("button", { name: "다음", exact: true }).click();
  await current.locator(".pw-source-preview .tabulator-row").first().waitFor();
  assert.ok(await current.locator(".pw-source-preview .tabulator-row").count() <= 4);
  await current.getByRole("button", { name: "다음", exact: true }).click();
  await current.getByRole("button", { name: "입력 고정 후 계속", exact: true }).click();
  await current.locator(".pw-focus-review").waitFor();
  await openFormats(); await model(formats().getByRole("button", { name: "AI로 형식 찾기", exact: true }));
  await openFormats(); await formats().getByRole("button", { name: "형식과 확인 내용 저장", exact: true }).click();
  for (const identifier of ["body-literal", "body-tail", "http"]) {
    await formats().getByRole("combobox", { name: "로그 형식", exact: true }).selectOption(identifier);
    await model(formats().getByRole("button", { name: /^(이 형식 규칙 생성|이 형식 규칙 다시 제안|이 형식만 다시 요청)$/ }));
    await openFormats();
  }
  const result = await current.evaluate(() => fixture.workbench.session);
  assert.equal(result.groups.filter(group => group.rule && group.generation_status !== "failed").length, 2);
  assert.equal(result.groups.find(group => group.group_id === "body-tail").rule, undefined);
  assert.equal(result.group_attempts.find(group => group.group_id === "body-tail").status, "failed");
  assert.equal(await current.getByRole("dialog").count() > 0, true);
  assert.doesNotMatch(await current.locator("body").innerText(), /HELDOUT_SECRET/);
  return actions;
}

async function saveExpected(identifier, field, value) {
  await page.getByRole("combobox", { name: "로그 목록 페이지", exact: true }).selectOption(caseId(identifier));
  await page.getByRole("button", { name: field, exact: true }).click();
  await page.getByRole("button", { name: "원문과 대조해 확인", exact: true }).click();
  await page.getByRole("combobox", { name: "기대값 상태", exact: true }).selectOption("present");
  await page.getByRole("textbox", { name: "기대 추출값", exact: true }).fill(value);
  await page.getByRole("button", { name: "이 필드 확인 저장", exact: true }).click();
  await page.getByRole("button", { name: "원문과 대조해 확인", exact: true }).waitFor();
}

try {
  page = await openApp();
  const { formats, openFormats, closeFormats } = await createPartial(page);
  await formats().getByRole("combobox", { name: "로그 형식", exact: true }).selectOption("body-tail");
  assert.equal(await formats().getByRole("button", { name: "이 형식만 다시 요청", exact: true }).isDisabled(), false);
  assert.match(await formats().innerText(), /규칙 생성에 실패했습니다/);
  await screenshot("partial-no-rule-KR");
  await formats().getByRole("button", { name: "규칙과 생성 이력", exact: true }).click();
  await formats().getByRole("searchbox", { name: "원문 검색", exact: true }).fill("parser_prefix_mismatch");
  assert.match(await formats().locator('pre[aria-label="규칙과 생성 이력"]').innerText(), /parser_prefix_mismatch/);
  await screenshot("partial-failure-history-KR");
  await formats().locator(".pw-format-history .back").click();
  await formats().getByRole("button", { name: /^검증 대상 선택/ }).click();
  await formats().getByRole("button", { name: "준비된 규칙만 선택", exact: true }).click();
  await formats().getByRole("button", { name: "검증 대상 저장", exact: true }).click();
  assert.deepEqual(await page.evaluate(() => fixture.workbench.session.selected_group_ids), ["body-literal", "http"]);
  await screenshot("partial-prepared-selection-KR");
  await formats().getByRole("button", { name: /형식 편집/ }).click();
  for (const identifier of ["body-literal", "http"]) {
    await formats().getByRole("combobox", { name: "로그 형식", exact: true }).selectOption(identifier);
    for (const checkbox of await formats().locator(".pw-format-confirmations").getByRole("checkbox").all()) await checkbox.check();
    await formats().getByRole("button", { name: "형식과 확인 내용 저장", exact: true }).click();
  }
  await screenshot("partial-selected-scope-KR"); await closeFormats();
  assert.match(await page.locator(".pw-workspace-status").innerText(), /초안 준비 2개 \/ 개선 필요 1개/);
  await page.getByRole("button", { name: "추출 미리보기", exact: true }).click();
  await screenshot("partial-authoring-comparison-KR");
  await page.getByRole("button", { name: /^선택한 규칙 검증/ }).click();
  await page.getByRole("button", { name: "규칙 고정 후 검증", exact: true }).click();
  const lock = page.getByRole("dialog", { name: "선택한 규칙을 고정하고 검증할까요?", exact: true });
  assert.match(await lock.innerText(), /선택한 2개 형식/);
  await lock.getByRole("button", { name: "고정하고 검증", exact: true }).click(); await lock.waitFor({ state: "hidden" });
  const initial = await page.evaluate(() => fixture.workbench.session);
  assert.equal(initial.cases.length, 7); assert.equal(initial.validation_summary.ready, false);
  assert.equal(initial.validation_summary.unimproved_case_count, 2);
  assert.match(await page.locator(".pw-footer-guidance").innerText(), /기존 처리 유지 2/);
  await screenshot("partial-validation-before-confirmation-KR");
  for (const identifier of [651, 652, 656]) {
    const original = await page.evaluate(which => fixture.workbench.session.cases.find(row => row.case_id === which).raw_payload, caseId(identifier));
    await saveExpected(identifier, "본문", original);
  }
  for (const [identifier, path] of [[654, "/catalog"], [657, "/holdout"]]) {
    await saveExpected(identifier, "메서드", "GET"); await saveExpected(identifier, "요청 경로", path);
  }
  await page.getByRole("button", { name: "현재 규칙 다시 검증", exact: true }).click();
  await page.getByRole("button", { name: "후보 저장", exact: true }).waitFor();
  assert.match(await page.locator(".pw-footer-guidance").innerText(), /후보 저장 가능/);
  await page.getByRole("button", { name: "후보 저장", exact: true }).click();
  const save = page.getByRole("dialog", { name: "후보 버전 저장", exact: true });
  await save.getByRole("textbox", { name: "버전 이름", exact: true }).fill("검증 통과한 두 형식");
  assert.match(await save.innerText(), /저장만으로 운영은 바뀌지 않습니다/);
  await save.getByRole("button", { name: "후보 저장", exact: true }).click(); await save.waitFor({ state: "hidden" });
  await page.getByRole("link", { name: /공식 테스트 만들기/ }).waitFor(); await screenshot("partial-saved-candidate-KR");
  assert.equal(await page.evaluate(() => fixture.workbench.session.status), "saved");
  assert.equal(await page.evaluate(() => fixture.workbench.session.cases.length), 7);
  assert.equal(await page.evaluate(() => fixture.workbench.session.groups.find(group => group.group_id === "body-tail").generation_status), "failed");
  assert.equal(await page.evaluate(() => fixture.workbench.writes.some(call => /activate|promote/.test(call.path))), false);
  await openFormats(); await formats().getByRole("combobox", { name: "로그 형식", exact: true }).selectOption("body-tail");
  assert.equal(await formats().getByRole("button", { name: "이 형식만 다시 요청", exact: true }).isDisabled(), true);
  await closeFormats();

  page = await openApp();
  const retry = await createPartial(page);
  await retry.formats().getByRole("combobox", { name: "로그 형식", exact: true }).selectOption("body-tail");
  const successfulBefore = await page.evaluate(() => JSON.stringify(fixture.workbench.session.groups.filter(group => group.generation_status !== "failed")));
  await retry.model(retry.formats().getByRole("button", { name: "이 형식만 다시 요청", exact: true }));
  assert.equal(await page.evaluate(() => JSON.stringify(fixture.workbench.session.groups.filter(group => group.group_id !== "body-tail"))), successfulBefore);
  const requested = await page.evaluate(() => fixture.workbench.writes.filter(row => row.path.endsWith("/generate")).at(-1).payload.group_ids);
  assert.deepEqual(requested, ["body-tail"]);
  assert.equal(await page.evaluate(() => fixture.workbench.session.group_attempts.find(group => group.group_id === "body-tail").attempts.length), 2);
  assert.match(await page.locator(".pw-workspace-status").innerText(), /초안 준비 3개 \/ 개선 필요 0개/);
  await screenshot("failed-format-retry-only-KR");
  assert.equal(await page.evaluate(() => fixture.workbench.writes.some(call => /activate|promote/.test(call.path))), false);
  assert.deepEqual(errors, []); assert.deepEqual(network, []);
  console.log(JSON.stringify({ output, screenshots, errors, externalTraffic: network.length, checks: "Partial 2/3 generation; no-rule failure history and retry; selected successful rules only; confirmation and holdout lock; all 7 inputs retained; expected values reviewed through UI; candidate save; retry only failed format; successful drafts unchanged; no Production mutation" }));
} catch (error) {
  await page?.screenshot({ path: join(output, "failure.png"), fullPage: true });
  console.error(JSON.stringify({ output, text: await page?.locator("body").innerText() })); throw error;
} finally { await browser.close(); }
