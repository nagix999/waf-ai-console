// Actual App/CSS with synthetic offline API only. No service, DB or model calls.
import assert from "node:assert/strict";
import { existsSync, readdirSync, mkdtempSync } from "node:fs";
import { homedir, tmpdir } from "node:os";
import { join } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";
import { build } from "esbuild";
import { parserWorkbenchV2Fixture } from "./parser-workbench-v2-fixture.mjs";

const output = mkdtempSync(join(tmpdir(), "waf-parser-compact-"));
const bundle = await build({ stdin: { contents: `import {createRoot} from 'react-dom/client';import App from './App.jsx';import './styles.css';import './console.css';import './lifecycle.css';import './r3.css';import './workspacePolish.css';createRoot(document.getElementById('root')).render(<App/>);`, loader: "jsx", resolveDir: fileURLToPath(new URL("../src", import.meta.url)) }, plugins: [{ name: "offline-api", setup(builder) { builder.onLoad({ filter: /\/api\.js$/ }, () => ({ contents: parserWorkbenchV2Fixture(), loader: "js" })); } }], bundle: true, write: false, outfile: join(output, "bundle.js"), platform: "browser", format: "iife", jsx: "automatic", define: { "process.env.NODE_ENV": '"production"' }, loader: { ".md": "text", ".woff2": "dataurl" }, logLevel: "silent" });
const archive = join(homedir(), ".cache/uv/archive-v0"), driver = process.env.PLAYWRIGHT_MODULE || readdirSync(archive).map(name => join(archive, name, "playwright/driver/package/index.mjs")).find(existsSync);
const { chromium } = await import(pathToFileURL(driver).href);
const browser = await chromium.launch({ executablePath: process.env.CHROMIUM_PATH || join(homedir(), ".cache/ms-playwright/chromium-1208/chrome-linux64/chrome"), headless: true, args: ["--no-sandbox"] });
let page;
const errors = [], network = [], screenshots = [];
try {
  page = await browser.newPage({ viewport: { width: 1600, height: 1050 }, reducedMotion: "reduce" }); page.setDefaultTimeout(10000);
  page.on("pageerror", error => errors.push(error.message));
  await page.route("**/*", route => route.request().url().split("#")[0] === "https://fixture.invalid/" ? route.fulfill({ contentType: "text/html", body: '<html lang="ko"><head><meta name="viewport" content="width=device-width,initial-scale=1"></head><body><div id="root"></div></body></html>' }) : (network.push(route.request().url()), route.abort()));
  await page.goto("https://fixture.invalid/"); await page.addStyleTag({ content: bundle.outputFiles.find(file => file.path.endsWith(".css")).text }); await page.addScriptTag({ content: bundle.outputFiles.find(file => file.path.endsWith(".js")).text }); await page.locator(".r3-overview").waitFor();
  const snap = async name => { const path = join(output, name + ".png"); await page.screenshot({ path, fullPage: true }); screenshots.push(path); assert.equal(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), true, name + " horizontal overflow"); };
  const workspaceFits = async () => {
    await page.waitForFunction(() => [...document.querySelectorAll('.pw-focus-review .pw-source-pager pre')].every(node => node.clientHeight > 0));
    const sizes = await page.evaluate(() => ({ body: document.documentElement.scrollHeight, height: innerHeight, panes: [...document.querySelectorAll('.pw-focus-review .pw-source-pager pre')].map(node => ({ height: node.clientHeight, scroll: node.scrollHeight, width: node.clientWidth, scrollWidth: node.scrollWidth })), right: [...document.querySelector('.pw-v2-fields').children].map(node => ({ tag: node.tagName, cl: node.className, h:node.getBoundingClientRect().height, flex: getComputedStyle(node).flex, children: [...node.children].map(n => ({cl:n.className,h:n.getBoundingClientRect().height})) })) }));
    assert.ok(sizes.body <= sizes.height + 2, JSON.stringify(sizes));
    assert.ok(sizes.panes.every(node => node.scroll <= node.height + 1 && node.scrollWidth <= node.width + 1), JSON.stringify(sizes));
  };
  const formats = () => page.getByRole("dialog", { name: "형식과 규칙", exact: true });
  const openFormats = async () => { await page.getByRole("button", { name: "형식과 규칙", exact: true }).click(); await formats().waitFor(); };
  const closeFormats = async () => { await page.keyboard.press("Escape"); await formats().waitFor({ state: "hidden" }); };
  async function model(button) {
    assert.equal(await button.isDisabled(), false, "Model action must remain available without an unsaved selection");
    await button.click(); const dialog = page.getByRole("dialog").filter({ has: page.getByRole("combobox", { name: "검증된 내부 vLLM", exact: true }) });
    await dialog.getByRole("combobox").selectOption("00000001-1111-4111-8111-111111111111");
    assert.equal(await dialog.getByRole("button", { name: "확인 후 요청", exact: true }).isDisabled(), true);
    await dialog.getByRole("checkbox").check(); await dialog.getByRole("button", { name: "확인 후 요청", exact: true }).click(); await dialog.waitFor({ state: "hidden" });
  }
  await page.evaluate(() => { location.hash = "#configure/parsers"; }); await page.getByRole("button", { name: "규칙 만들기", exact: true }).click();
  await page.getByRole("combobox", { name: "평가 데이터셋", exact: true }).selectOption("00000620-1111-4111-8111-111111111111");
  await page.getByRole("combobox", { name: "고정 버전", exact: true }).selectOption("00000621-1111-4111-8111-111111111111"); await snap("source-choice-KR");
  await page.locator(".pw-input-footer").getByRole("button", { name: "다음", exact: true }).click(); await page.locator(".pw-source-preview .tabulator-row").first().waitFor();
  assert.ok(await page.locator(".pw-source-preview .tabulator-row").count() <= 4); await snap("sample-selection-KR");
  await page.setViewportSize({ width: 1366, height: 768 });
  assert.equal(await page.evaluate(() => document.documentElement.scrollHeight <= innerHeight), true, "Sample selection must fit a laptop"); await snap("sample-selection-laptop-KR");
  await page.setViewportSize({ width: 1600, height: 1050 });
  const firstSample = page.getByRole("checkbox", { name: "본문 안의 실제 /@/ 값 선택", exact: true });
  await firstSample.uncheck(); await page.locator(".pw-input-footer").getByRole("button", { name: "다음", exact: true }).click(); await page.locator(".pw-input-footer").getByRole("button", { name: "이전", exact: true }).click();
  await firstSample.waitFor(); assert.equal(await firstSample.isChecked(), false, "Back must preserve custom sample selection"); await firstSample.check();
  await page.locator(".pw-input-footer").getByRole("button", { name: "다음", exact: true }).click(); await page.getByRole("button", { name: "입력 고정 후 계속", exact: true }).click();
  await page.locator(".pw-focus-review").waitFor(); assert.equal(await page.evaluate(() => fixture.workbench.writes.find(row => row.path.endsWith("/sessions")).payload.workbench_version), 2);
  await openFormats(); await model(formats().getByRole("button", { name: "AI로 형식 찾기", exact: true }));
  await openFormats(); await formats().getByRole("button", { name: "형식과 확인 내용 저장", exact: true }).click();
  for (const id of ["body-literal", "body-tail", "http"]) {
    await formats().getByRole("combobox", { name: "로그 형식", exact: true }).selectOption(id);
    await model(formats().getByRole("button", { name: /^(이 형식 규칙 생성|이 형식 규칙 다시 제안|이 형식만 다시 요청)$/ })); await openFormats();
  }
  for (const id of ["body-literal", "body-tail", "http"]) {
    await formats().getByRole("combobox", { name: "로그 형식", exact: true }).selectOption(id);
    const confirmation = formats().locator(".pw-format-confirmations");
    for (const checkbox of await confirmation.getByRole("checkbox").all()) await checkbox.check();
    await formats().getByRole("button", { name: "형식과 확인 내용 저장", exact: true }).click();
  }
  await formats().getByRole("button", { name: /^검증 대상 선택/ }).click();
  await formats().getByRole("button", { name: "준비된 규칙만 선택", exact: true }).click(); await formats().getByRole("button", { name: "검증 대상 저장", exact: true }).click();
  await formats().getByRole("button", { name: /형식 편집/ }).click();
  await snap("format-management-KR"); await closeFormats();
  await page.getByRole("button", { name: "추출 미리보기", exact: true }).click();
  const raw = page.locator('.pw-focus-review pre[aria-label="선택한 payload 원문"]');
  assert.match(await raw.innerText(), /before \/@\/ after/); assert.equal(await raw.locator("script").count(), 0);
  assert.equal(await raw.locator(".pw-excluded-source").count(), 0);
  assert.match(await page.locator(".pw-normalized-fields").innerText(), /before \/@\/ after/);
  await page.getByRole("button", { name: "규칙 선택 결과", exact: true }).click(); await page.getByRole("button", { name: "제안 추출", exact: true }).click();
  await page.getByRole("combobox", { name: "로그 목록 페이지", exact: true }).selectOption("00000652-1111-4111-8111-111111111111"); assert.equal(await raw.innerText(), "literal text /@/");
  await page.getByRole("combobox", { name: "로그 목록 페이지", exact: true }).selectOption("00000653-1111-4111-8111-111111111111"); assert.equal(await raw.locator(".pw-excluded-source").innerText(), "/@/");
  await page.getByRole("button", { name: "헤더", exact: true }).click(); const selectedLog = await page.getByRole("combobox", { name: "로그 목록 페이지", exact: true }).inputValue();
  await page.getByRole("button", { name: "새로고침", exact: true }).click(); await page.waitForFunction(() => !document.querySelector('.pw-page-heading button[disabled]'));
  assert.equal(await page.getByRole("combobox", { name: "로그 목록 페이지", exact: true }).inputValue(), selectedLog); assert.equal(await page.getByRole("button", { name: "헤더", exact: true }).getAttribute("aria-pressed"), "true");
  await page.getByRole("button", { name: /^선택한 규칙 검증/ }).click(); assert.equal(await page.getByRole("combobox", { name: "로그 목록 페이지", exact: true }).inputValue(), selectedLog);
  await page.getByRole("combobox", { name: "로그 구분", exact: true }).selectOption("holdout"); assert.doesNotMatch(await page.locator("body").innerText(), /HELDOUT_SECRET/);
  await page.getByRole("button", { name: "규칙 고정 후 검증", exact: true }).click(); const lock = page.getByRole("dialog", { name: "선택한 규칙을 고정하고 검증할까요?", exact: true }); await lock.waitFor(); await page.keyboard.press("Escape"); await lock.waitFor({ state: "hidden" });
  await page.getByRole("button", { name: "규칙 고정 후 검증", exact: true }).click(); await lock.getByRole("button", { name: "고정하고 검증", exact: true }).click(); await lock.waitFor({ state: "hidden" });
  await page.getByRole("button", { name: "본문", exact: true }).click(); assert.match(await raw.innerText(), /HELDOUT_SECRET/);
  for (const theme of ["SK", "Light", "Dark"]) {
    await page.getByRole("button", { name: /^(테마|Theme)$/ }).click(); await page.getByRole("button", { name: theme, exact: true }).click();
    for (const locale of ["KR", "EN"]) { await page.getByRole("button", { name: locale, exact: true }).click(); await snap(`workspace-${locale}-${theme}`); await workspaceFits(); }
  }
  await page.getByRole("button", { name: "KR", exact: true }).click(); await page.setViewportSize({ width: 1366, height: 768 }); await workspaceFits(); await snap("workspace-laptop-KR");
  await openFormats(); await formats().getByRole("combobox", { name: "로그 형식", exact: true }).selectOption("body-tail"); await snap("formats-laptop-KR");
  assert.equal(await formats().evaluate(node => { const body = node.querySelector('.ux-dialog-body'); return body.scrollHeight <= body.clientHeight + 1 && node.scrollHeight <= node.clientHeight + 1; }), true, "Formats modal must not scroll on a laptop"); await closeFormats();
  await page.getByRole("combobox", { name: "로그 구분", exact: true }).selectOption("all"); await page.getByRole("combobox", { name: "로그 목록 페이지", exact: true }).selectOption("00000651-1111-4111-8111-111111111111");
  const longRaw = await page.evaluate(() => { const s = fixture.workbench.session; const raw = '{"message":"' + '한글😀/\t'.repeat(2000) + 'END_OF_PAYLOAD /@/"}'; s.cases[0].raw_payload = raw; return raw; });
  await page.getByRole("button", { name: "현재 규칙 다시 검증", exact: true }).click(); await page.getByRole("button", { name: "본문", exact: true }).click();
  await page.getByRole("searchbox", { name: "원문 검색", exact: true }).first().fill("END_OF_PAYLOAD"); await page.waitForFunction(() => document.querySelector('pre[aria-label="선택한 payload 원문"]').textContent.includes('END_OF_PAYLOAD'));
  await workspaceFits(); await snap("long-source-KR");
  const segmentSelect = page.locator('.pw-v2-raw .pw-source-navigation select'); const count = await segmentSelect.locator("option").count(); assert.ok(count > 1);
  let reconstructed = ""; for (let i = 0; i < count; i++) { await segmentSelect.selectOption(String(i)); reconstructed += await raw.textContent(); }
  assert.equal(reconstructed, longRaw, "Every raw character must remain accessible across segments");
  await page.getByRole("button", { name: "형식과 규칙", exact: true }).click(); assert.equal(await formats().getByRole("button", { name: /이 형식 규칙/ }).first().isDisabled(), true); await formats().getByRole("button", { name: "새 개선 작업", exact: true }).click(); await page.locator(".pw-improvement-note").waitFor(); await snap("fresh-improvement-KR");
  assert.equal(await page.getByRole("combobox", { name: "비교 기준 파서", exact: true }).count(), 0);
  assert.deepEqual(errors, []); assert.deepEqual(network, []); assert.equal(await page.evaluate(() => fixture.workbench.writes.some(call => /activate|promote/.test(call.path))), false);
  console.log(JSON.stringify({ output, screenshots, errors, externalTraffic: network.length, checks: "compact sample wizard, consent, per-format generation, selected validation, explicit scope/framing, source codepoint links, unchanged literal /@/, holdout lock, refresh/stage persistence, every long-source character, desktop1366/1600, SK/Light/Dark, KR/EN, new improvement" }));
} catch (error) {
  await page?.screenshot({ path: join(output, "failure.png"), fullPage: true });
  console.error(JSON.stringify({ output, text: await page?.locator("body").innerText() })); throw error;
} finally { await browser.close(); }
