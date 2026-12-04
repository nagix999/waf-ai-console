// Actual React UI and synthetic API state only. No live service/model/network.
import assert from "node:assert/strict";
import { existsSync, readdirSync, mkdtempSync } from "node:fs";
import { homedir, tmpdir } from "node:os";
import { join } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";
import { build } from "esbuild";
import { parserWorkbenchV2Fixture } from "./parser-workbench-v2-fixture.mjs";

const output = mkdtempSync(join(tmpdir(), "waf-parser-live-progress-"));
const codeFirst = process.argv.includes("--code-first");
const iterative = process.argv.includes("--iterative");
const source = codeFirst ? "GET /health HTTP/1.1\r\nHost: example.invalid\r\n\r\n" + "Synthetic body ".repeat(1600)
  : JSON.stringify({ message: "Synthetic source", padding: "원문 위치 보존😀 ".repeat(1400) }, null, 2);
const offlineApi = parserWorkbenchV2Fixture({ partial: !codeFirst, progress: true, codeFirst, iterative })
  .replace("export async function request(path,options={})", "async function originalProgressRequest(path,options={})") + `
const codeFirstSmoke=${JSON.stringify(codeFirst)};
if(codeFirstSmoke)v2Cases.splice(0,v2Cases.length,...v2Cases.filter(c=>[id(654),id(657)].includes(c.case_id)));
v2Cases[0].raw_payload=${JSON.stringify(source)};
window.__PARSER_PROGRESS_READS=[];
export async function request(path,options={}){
 if(!options.method||options.method==='GET')window.__PARSER_PROGRESS_READS.push(path);
 const result=await originalProgressRequest(path,options);
 if(codeFirstSmoke&&path.endsWith('/sessions')&&options.method==='POST'){
  wb.session.split_summary={authoring_count:1,holdout_count:1};return v2Read();
 }
 if(codeFirstSmoke&&path.endsWith('/discover')){
  wb.session.groups=wb.session.groups.filter(g=>g.group_id==='http');wb.session.unclassified_case_ids=[];return v2Read();
 }
 return result;
}
`;
const bundle = await build({
  stdin: { contents: `import {createRoot} from 'react-dom/client';import App from './App.jsx';import './styles.css';import './console.css';import './lifecycle.css';import './r3.css';import './workspacePolish.css';createRoot(document.getElementById('root')).render(<App/>);`, loader: "jsx", resolveDir: fileURLToPath(new URL("../src", import.meta.url)) },
  plugins: [{ name: "offline-api", setup(builder) { builder.onLoad({ filter: /\/api\.js$/ }, () => ({ contents: offlineApi, loader: "js" })); } }],
  bundle: true, write: false, outfile: join(output, "bundle.js"), platform: "browser", format: "iife", jsx: "automatic", define: { "process.env.NODE_ENV": '"production"' }, loader: { ".md": "text", ".woff2": "dataurl" }, logLevel: "silent",
});
const archive = join(homedir(), ".cache/uv/archive-v0");
const driver = process.env.PLAYWRIGHT_MODULE || readdirSync(archive).map(name => join(archive, name, "playwright/driver/package/index.mjs")).find(existsSync);
assert.ok(driver, "Use an already installed Playwright without downloading");
const { chromium } = await import(pathToFileURL(driver).href);
const browser = await chromium.launch({ executablePath: process.env.CHROMIUM_PATH || join(homedir(), ".cache/ms-playwright/chromium-1208/chrome-linux64/chrome"), headless: true, args: ["--no-sandbox"] });
const errors = [], external = [], screenshots = [];
let page;
try {
  page = await browser.newPage({ viewport: { width: 1600, height: 1050 }, reducedMotion: "reduce" });
  page.setDefaultTimeout(15000); page.on("pageerror", error => errors.push(error.message));
  await page.route("**/*", route => route.request().url().split("#")[0] === "https://fixture.invalid/"
    ? route.fulfill({ contentType: "text/html", body: '<html lang="ko"><head><meta name="viewport" content="width=device-width,initial-scale=1"></head><body><div id="root"></div></body></html>' })
    : (external.push(route.request().url()), route.abort()));
  await page.goto("https://fixture.invalid/");
  await page.evaluate(() => { localStorage.setItem("waf-console-theme", "light"); localStorage.setItem("waf-console-locale", "ko"); });
  await page.addStyleTag({ content: bundle.outputFiles.find(file => file.path.endsWith(".css")).text });
  await page.addScriptTag({ content: bundle.outputFiles.find(file => file.path.endsWith(".js")).text });
  await page.locator(".r3-overview").waitFor();
  await page.evaluate(() => { location.hash = "#configure/parsers/workbench"; });
  await page.getByRole("button", { name: "파서 만들기", exact: true }).click();
  await page.getByRole("combobox", { name: "평가 데이터셋", exact: true }).selectOption("00000620-1111-4111-8111-111111111111");
  await page.getByRole("combobox", { name: "고정 버전", exact: true }).selectOption("00000621-1111-4111-8111-111111111111");
  await page.locator(".pw-input-footer").getByRole("button", { name: "다음", exact: true }).click();
  await page.locator(".pw-source-preview .tabulator-row").first().waitFor();
  await page.locator(".pw-input-footer").getByRole("button", { name: "다음", exact: true }).click();
  await page.getByRole("button", { name: /^(로그 묶기|로그 선택하고 그룹 나누기|입력 고정 후 계속)$/, exact: true }).click();
  const consent = () => page.locator("section.pw-model-setup:visible");
  async function approveModel() {
    await consent().getByRole("combobox").selectOption("00000001-1111-4111-8111-111111111111");
    await consent().getByRole("checkbox", { name: "이 내부 모델로 원문을 보내는 것을 확인했습니다.", exact: true }).check();
    await consent().getByRole("button", { name: /^(로그 묶기|파서 만들기)$/, exact: true }).click();
    await consent().waitFor({ state: "hidden" });
  }
  await approveModel();
  const board = () => page.locator(".parser-log-groups");
  await board().waitFor();
  await board().getByRole("button", { name: "그룹 확정 후 파서 생성", exact: true }).click();
  await consent().waitFor();
  await consent().locator(".pw-model-options > summary").click();
  assert.match(await consent().innerText(), /16/);
  await approveModel();
  const progress = () => page.locator(".pw-live-progress");
  await progress().waitFor();
  const workspace = () => page.locator(".pw-focus-review");
  await workspace().waitFor();
  const raw = () => workspace().locator('pre[aria-label="선택한 payload 원문"]');
  assert.equal(await raw().textContent(), source);
  await raw().focus(); await raw().press("Control+End");
  await page.waitForFunction(() => {
    const node = document.querySelector('.pw-focus-review pre[aria-label="선택한 payload 원문"]');
    return node && node.scrollTop > 0 && node.scrollTop + node.clientHeight >= node.scrollHeight - 2;
  });
  const position = await raw().evaluate(node => node.scrollTop);
  assert.ok(position > 0);
  const initialDetailReads = await page.evaluate(() => window.__PARSER_PROGRESS_READS.filter(path => /\/sessions\/[^/]+$/.test(path)).length);
  const initialText = await progress().innerText();
  await page.evaluate(() => fixture.workbench.advanceParserProgress());
  await page.waitForFunction(previous => document.querySelector(".pw-live-progress")?.innerText !== previous, initialText);
  assert.equal(await raw().textContent(), source);
  assert.equal(await raw().evaluate(node => node.scrollTop), position, "Progress polling preserves the source reader and scroll");
  assert.equal(await page.evaluate(() => window.__PARSER_PROGRESS_READS.filter(path => /\/sessions\/[^/]+$/.test(path)).length), initialDetailReads,
    "Active polling fetches lightweight jobs without rereading the raw session");
  if (codeFirst) {
    const outcomes = page.locator(".pw-live-details");
    await outcomes.locator("summary").click();
    await outcomes.waitFor();
    assert.equal(await outcomes.evaluate(node => node.open), true);
    assert.equal(await page.locator("dialog[open]").count(), 0, "Per-log progress is read inline");
    assert.match(await outcomes.innerText(), /코드 초안/);
    assert.doesNotMatch(await outcomes.innerText(), /모델 시도|시도 0|모델 응답 대기/);
    await page.evaluate(() => fixture.workbench.advanceParserProgress());
    await page.waitForFunction(() => document.querySelector(".pw-live-progress")?.dataset.phase === "completed");
    await outcomes.waitFor();
    assert.match(await outcomes.innerText(), /자동 검사 통과/);
    assert.equal(await page.evaluate(() => fixture.workbench.session.jobs.find(job => job.kind === 'rule_generation').summary.call_count), 0);
    assert.equal(await raw().evaluate(node => node.scrollTop), position);
    const codePath = join(output, "parser-code-first-Light-KR-1600.png");
    await page.screenshot({ path: codePath, fullPage: true, animations: "disabled" }); screenshots.push(codePath);
    await outcomes.locator("summary").click();
    await page.locator(".pw-focus-review").waitFor();
    assert.equal(await page.evaluate(() => fixture.workbench.session.rules_locked), false,
      "Code-generated drafts still require human review and heldout verification");
    assert.deepEqual(errors, []); assert.deepEqual(external, []);
    console.log(JSON.stringify({ output, screenshots, errors, externalTraffic: external.length,
      checks: "actual React; synthetic HTTP-only dataset; explicit inline consent; code draft source with zero model calls; per-log success; source scroll preserved; terminal inline details retained; next review opens after close; human/heldout gate retained; no real model/database/network" }));
  } else {
  await page.evaluate(() => fixture.workbench.advanceParserProgress());
  await progress().getByText("확인 필요 1", { exact: true }).waitFor();
  for (const width of [1600, 1366]) {
    await page.setViewportSize({ width, height: width === 1600 ? 1050 : 768 });
    await page.evaluate(() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve))));
    const path = join(output, `parser-live-Light-KR-${width}.png`);
    await page.screenshot({ path, fullPage: true, animations: "disabled" }); screenshots.push(path);
    const bounds = await page.evaluate(() => ({ width: innerWidth, height: innerHeight, scrollWidth: document.documentElement.scrollWidth, scrollHeight: document.documentElement.scrollHeight }));
    assert.ok(bounds.scrollWidth <= bounds.width + 2 && bounds.scrollHeight <= bounds.height + 2, "Desktop workspace remains contained");
  }
  await page.setViewportSize({ width: 1600, height: 1050 });
  if(iterative){
    assert.match(await progress().innerText(), /생성용 로그 5건/);
    assert.equal(await workspace().getByRole("combobox",{name:"자동 검사",exact:true}).count(),1);
  }
  const outcomes = () => page.locator(".pw-live-details");
  await outcomes().locator("summary").click();
  await outcomes().waitFor();
  assert.equal(await outcomes().evaluate(node => node.open), true);
  assert.equal(await page.locator("dialog[open]").count(), 0, "Per-log progress is inline, not a blocking dialog");
  assert.doesNotMatch(await outcomes().innerText(), /HELDOUT_SECRET|별도 본문 검증|별도 HTTP 검증/);
  assert.match(await outcomes().innerText(), /시작 문자열이 원문과 다릅니다/);
  assert.match(await outcomes().innerText(), /문자로 저장된 줄바꿈을 해석하지 못했습니다/,
    "Matching and stored-newline recognition failures are explained independently");
  const reasonsPath = join(output, "parser-live-reasons-Light-KR-1600.png");
  await page.screenshot({ path: reasonsPath, fullPage: true, animations: "disabled" }); screenshots.push(reasonsPath);
  await outcomes().getByRole("button", { name: "/@/로 끝나는 실제 값", exact: true }).click();
  assert.equal(await outcomes().evaluate(node => node.open), false);
  assert.equal(await raw().textContent(), "literal text /@/", "A result opens its actual frozen authoring source");
  await workspace().getByRole("combobox", { name: "로그 목록 페이지", exact: true }).selectOption("00000651-1111-4111-8111-111111111111");
  assert.equal(await raw().textContent(), source);
  await outcomes().locator("summary").click();
  await raw().focus(); await raw().press("Control+End");
  await page.waitForFunction(() => {
    const node = document.querySelector('.pw-focus-review pre[aria-label="선택한 payload 원문"]');
    return node && node.scrollTop > 0 && node.scrollTop + node.clientHeight >= node.scrollHeight - 2;
  });
  const retainedScroll = await raw().evaluate(node => node.scrollTop);
  assert.ok(retainedScroll > 0);
  for (const phase of ["correcting", "checking", "regrouping", "rechecking", "partial"]) {
    await page.evaluate(() => fixture.workbench.advanceParserProgress());
    await page.waitForFunction(expected => document.querySelector(".pw-live-progress")?.dataset.phase === expected, phase);
    await outcomes().waitFor();
    assert.equal(await raw().textContent(), source, "Progress does not automatically change the selected source");
    if(iterative)assert.match(await progress().innerText(), /생성용 로그 5건/, "The whole-work denominator survives every local retry");
  }
  await page.waitForFunction(() => fixture.workbench.session.preview?.items.length > 0);
  assert.equal(await outcomes().evaluate(node => node.open), true, "A completed preview does not close work records being read");
  assert.equal(await raw().evaluate(node => node.scrollTop), retainedScroll, "New preview highlights do not reset the source scroll");
  assert.equal(await workspace().count(), 1, "Generation and completion retain the same result workspace");
  if(iterative){
    assert.match(await progress().innerText(), /자동 검사 통과 3/);
    assert.match(await progress().innerText(), /확인 필요 1/);
    assert.match(await progress().innerText(), /검사 미완료 1/);
    assert.match(await progress().innerText(), /자동 보완 2\/2회/);
    assert.match(await progress().innerText(), /개선되는 로그가 없어/);
  }
  const resultsPath = join(output, "parser-live-results-Light-KR-1600.png");
  await page.screenshot({ path: resultsPath, fullPage: true, animations: "disabled" }); screenshots.push(resultsPath);
  await outcomes().locator("summary").click();
  await page.locator(".pw-focus-review").waitFor();
  await progress().waitFor();
  assert.equal(await progress().getAttribute("data-phase"), "partial", "Read-only preview preserves the final authoring result");
  if(iterative){
    const filter=workspace().getByRole("combobox",{name:"자동 검사",exact:true});
    await workspace().getByRole("button", { name: "확인 필요한 항목 보기", exact: true }).click();
    await workspace().locator(".pw-task-generation-detail").waitFor();
    await filter.selectOption("all");
    await workspace().getByRole("combobox", { name: "로그 그룹", exact: true }).selectOption("body-literal");
    assert.equal(await workspace().locator(".pw-task-generation-detail").count(), 0,
      "A failed group's explanation cannot remain beside a different selected group's raw log");
    await workspace().getByRole("combobox", { name: "로그 그룹", exact: true }).selectOption("");
    await filter.selectOption("failed");
    assert.equal(await raw().textContent(), '{"message":"🙂 unicode"}/@/');
    await filter.selectOption("unchecked");
    assert.equal(await raw().textContent(), "capture unknown /@/ middle");
    await filter.selectOption("passed");
    assert.equal(await raw().textContent(), source);
    assert.doesNotMatch(await workspace().innerText(), /HELDOUT_SECRET/);
    await page.getByRole("button", { name: "EN", exact: true }).click();
    await page.setViewportSize({ width: 1366, height: 768 });
    await page.evaluate(() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve))));
    assert.match(await progress().innerText(), /5 authoring logs/);
    assert.match(await progress().innerText(), /1 checks incomplete/);
    assert.equal(await workspace().getByRole("combobox", { name: "Automatic checks", exact: true }).inputValue(), "passed");
    const englishBounds = await page.evaluate(() => ({ width: innerWidth, height: innerHeight,
      scrollWidth: document.documentElement.scrollWidth, scrollHeight: document.documentElement.scrollHeight }));
    assert.ok(englishBounds.scrollWidth <= englishBounds.width + 2 && englishBounds.scrollHeight <= englishBounds.height + 2);
    const englishPath = join(output, "parser-live-results-Light-EN-1366.png");
    await page.screenshot({ path: englishPath, fullPage: true, animations: "disabled" }); screenshots.push(englishPath);
    await page.getByRole("button", { name: "KR", exact: true }).click();
    await page.setViewportSize({ width: 1600, height: 1050 });
    await filter.selectOption("all");
    await workspace().getByRole("combobox", { name: "로그 그룹", exact: true }).selectOption("body-tail");
    const selectedSource = await raw().textContent();
    await page.evaluate(() => {
      const s = fixture.workbench.session, parent = s.groups.find(group => group.group_id === "body-tail");
      s.groups = s.groups.filter(group => group.group_id !== parent.group_id).concat({ ...parent, group_id: "split-tail", name: "자동 분리한 로그" });
      s.iterative_authoring = { schema_version: "parser-iterative-authoring-v1", job_id: s.jobs[0].id,
        round_count: 2, lineage: [{ round: 2, parent_group_ids: [parent.group_id], child_group_ids: ["split-tail"], moved_count: parent.case_ids.length }], stops: [] };
      s.revision++; s.jobs[0].summary.progress_revision = s.revision;
    });
    await page.locator(".pw-page-heading").getByRole("button", { name: "새로고침", exact: true }).click();
    await page.waitForFunction(() => document.querySelector('.pw-workspace-selectors select')?.value === "split-tail");
    assert.equal(await raw().textContent(), selectedSource, "Regrouping follows the selected frozen log into its new group");
    assert.equal(await workspace().getByRole("combobox", { name: "로그 목록 페이지", exact: true }).inputValue(), "00000653-1111-4111-8111-111111111111");
  }
  assert.deepEqual(errors, []); assert.deepEqual(external, []);
  console.log(JSON.stringify({ output, screenshots, errors, externalTraffic: external.length,
    checks: "actual React; explicit inline internal transfer consent; automatic regroup policy disclosed; progress changes on jobs polling; source text/selection/scroll retained; no active raw-session reread; per-log source links; no heldout exposure; terminal results do not close inline details; final snapshot survives a pure preview; desktop containment; no real model, database or network" }));
  }
} catch (error) {
  await page?.screenshot({ path: join(output, "failure.png"), fullPage: true });
  console.error(JSON.stringify({ output, failureScreenshot: join(output, "failure.png") })); throw error;
} finally { await browser.close(); }
