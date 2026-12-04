// Actual App/CSS with a synthetic offline API. No service, database, actual
// parser execution, model request, external network, or Production mutation.
import assert from "node:assert/strict";
import { existsSync, readdirSync, mkdtempSync } from "node:fs";
import { homedir, tmpdir } from "node:os";
import { join } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";
import { build } from "esbuild";
import { parserWorkbenchV2Fixture } from "./parser-workbench-v2-fixture.mjs";

const output = mkdtempSync(join(tmpdir(), "waf-parser-log-groups-"));
const source = JSON.stringify({ message: "before /@/ after 😀", text: '<script>window.GROUP_SOURCE_EXECUTED = true</script><img src="https://external.invalid/group-source">', padding: "한글😀 원문 보존 ".repeat(1500) }, null, 2);
// Add a second vendor consistently to source preview and frozen session.
// Authoring and holdout membership are still separate; no hidden raw input is
// exposed and no expected verdict is supplied to the model fixture.
const offlineApi = parserWorkbenchV2Fixture().replace("export async function request(path,options={})", "async function inheritedGroupsRequest(path,options={})") + `
const extraGroupCase={case_id:id(658),case_name:'다른 벤더의 본문',role:'authoring',waf_vendor:'Vendor B',raw_payload:'vendor-b plain body /@/ literal',baseline:{parse_status:'failed',method:null,uri:null,protocol:null,headers:{},query:[],body:null}};
export async function request(path,options={}){
 const result=await inheritedGroupsRequest(path,options),base='/api/v1/admin/parser-workbench';
 if(path===base+'/catalog'){result.dataset_versions[0].item_count=8;result.test_runs[0].item_count=8;return result;}
 if(path===base+'/source-preview'){
  const payload=options.body?JSON.parse(options.body):{},offset=payload.offset??0,limit=payload.limit??50;
  const all=[...v2Cases.map(c=>({case_id:c.case_id,case_name:c.case_name,waf_vendor:c.waf_vendor,parser_status:'partial',recommended:true})),{case_id:extraGroupCase.case_id,case_name:extraGroupCase.case_name,waf_vendor:extraGroupCase.waf_vendor,parser_status:'failed',recommended:true}];
  return{...result,items:all.slice(offset,offset+limit),total:all.length,scanned_count:all.length,recommended_case_ids:all.map(c=>c.case_id)};
 }
 if(path===base+'/sessions'&&options.method==='POST'){
  wb.session.cases[0].raw_payload=${JSON.stringify(source)};wb.session.cases.push(JSON.parse(JSON.stringify(extraGroupCase)));
  wb.session.source_summary={...wb.session.source_summary,selected_count:8,source_total:8};wb.session.split_summary={authoring_count:6,holdout_count:2};wb.session.unclassified_case_ids.push(extraGroupCase.case_id);return v2Read();
 }
 if(path.endsWith('/discover')){if(!wb.session.unclassified_case_ids.includes(extraGroupCase.case_id))wb.session.unclassified_case_ids.push(extraGroupCase.case_id);return result;}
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
assert.ok(driver, "Use the installed Playwright package; never download one");
const { chromium } = await import(pathToFileURL(driver).href);
const browser = await chromium.launch({ executablePath: process.env.CHROMIUM_PATH || join(homedir(), ".cache/ms-playwright/chromium-1208/chrome-linux64/chrome"), headless: true, args: ["--no-sandbox"] });
const errors = [], network = [], screenshots = [];
let page;
try {
  page = await browser.newPage({ viewport: { width: 1600, height: 1050 }, reducedMotion: "reduce" });
  page.setDefaultTimeout(10000); page.on("pageerror", error => errors.push(error.message));
  await page.route("**/*", route => route.request().url().split("#")[0] === "https://fixture.invalid/"
    ? route.fulfill({ contentType: "text/html", body: '<html lang="ko"><head><meta name="viewport" content="width=device-width,initial-scale=1"></head><body><div id="root"></div></body></html>' })
    : (network.push(route.request().url()), route.abort()));
  await page.goto("https://fixture.invalid/");
  await page.evaluate(() => {
    localStorage.setItem("waf-console-theme", "light"); localStorage.setItem("waf-console-locale", "ko");
    // Internal HTTP deployments may expose getRandomValues but not randomUUID.
    // Exercise the secure random fallback for every new group and drag token.
    Object.defineProperty(window.crypto, "randomUUID", { value: undefined, configurable: true });
  });
  assert.equal(await page.evaluate(() => typeof crypto.randomUUID), "undefined");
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
  await page.getByRole("button", { name: /^(로그 선택하고 그룹 나누기|입력 고정 후 계속)$/, exact: true }).click();
  const board = () => page.locator(".parser-log-groups");
  const consent = () => page.getByRole("dialog").filter({ has: page.getByRole("combobox", { name: "검증된 내부 vLLM", exact: true }) });
  const consentAction = () => consent().getByRole("button", { name: /^(확인 후 요청|그룹 나누기|파싱 설정 만들기)$/, exact: true });
  const countWrites = pattern => page.evaluate(pattern => fixture.workbench.writes.filter(call => new RegExp(pattern).test(call.path)).length, pattern);
  const snap = async name => {
    const path = join(output, `${name}.png`); await page.screenshot({ path, fullPage: true, animations: "disabled", timeout: 20000 }); screenshots.push(path);
    const geometry = await page.evaluate(() => ({ width: innerWidth, height: innerHeight, scrollWidth: document.documentElement.scrollWidth, scrollHeight: document.documentElement.scrollHeight }));
    assert.ok(geometry.scrollWidth <= geometry.width && geometry.scrollHeight <= geometry.height + 2, JSON.stringify(geometry));
  };
  await consent().waitFor();
  assert.equal(await countWrites("/discover$|/generate$"), 0, "Opening the first consent dialog must not call a model");
  assert.equal(await consentAction().isDisabled(), true);
  await consent().getByRole("button", { name: "취소", exact: true }).click(); await consent().waitFor({ state: "hidden" });
  await board().waitFor();
  assert.equal(await page.locator(".pw-focus-review").count(), 0, "A new session starts with visible grouping, not an empty parsing review");
  assert.doesNotMatch(await board().innerText(), /HELDOUT_SECRET|별도 본문 검증|별도 HTTP 검증/, "Holdout content and cases are excluded from grouping");
  await snap("log-groups-empty-Light-KR-1600");
  const groupsHash = await page.evaluate(() => location.hash);
  const raw = () => board().locator('pre[aria-label="선택한 로그 원문"]');
  assert.equal(await raw().textContent(), source, "Group selection must expose the whole unmodified raw text");
  assert.equal(await raw().locator("script,img").count(), 0); assert.equal(await page.evaluate(() => window.GROUP_SOURCE_EXECUTED), undefined);
  await board().getByRole("button", { name: /^(AI로 그룹 나누기|AI로 비슷한 로그 묶기)$/, exact: true }).click(); await consent().waitFor();
  await consent().getByRole("combobox").selectOption("00000001-1111-4111-8111-111111111111");
  assert.equal(await consentAction().isDisabled(), true, "Model choice alone is not consent to raw-input transfer");
  await consent().getByRole("checkbox").check(); await consentAction().click();
  await consent().waitFor({ state: "hidden" }); await board().waitFor();
  assert.equal(await countWrites("/discover$"), 1); assert.equal(await countWrites("/generate$"), 0);
  assert.equal(await page.evaluate(() => fixture.workbench.session.groups_confirmed), false);
  assert.equal(await page.locator(".pw-focus-review").count(), 0, "AI grouping remains on the board until a human reviews it");

  const card = id => board().locator(`.parser-log-group-card[data-group-id="${id}"]`);
  const log = id => board().locator(`.parser-group-log[data-case-id="${id}"]`);
  const owner = item => item.evaluate(node => node.closest("[data-group-id]").dataset.groupId);
  const ids = { literal: "00000651-1111-4111-8111-111111111111", tailLiteral: "00000652-1111-4111-8111-111111111111", unknown: "00000655-1111-4111-8111-111111111111", vendorB: "00000658-1111-4111-8111-111111111111" };
  assert.equal(await board().locator(".parser-group-log").count(), 6, "Every authoring case must appear once, including a second vendor");
  assert.equal(await log("00000656-1111-4111-8111-111111111111").count(), 0);
  assert.equal(await log("00000657-1111-4111-8111-111111111111").count(), 0);

  // Unsaved changes survive a canceled leave, and are discarded only after an
  // explicit confirmation. Reopening the same groups URL uses saved data.
  const originalGroupName = await card("body-literal").getByRole("textbox").inputValue();
  await card("body-literal").getByRole("textbox").fill("새로고침해도 남겨둘 로컬 초안");
  await page.evaluate(() => { fixture.workbench.session.revision++; });
  await page.getByRole("button", { name: "새로고침", exact: true }).click();
  await board().getByRole("button", { name: "최신 그룹 다시 불러오기", exact: true }).waitFor();
  assert.equal(await card("body-literal").getByRole("textbox").inputValue(), "새로고침해도 남겨둘 로컬 초안", "A concurrent revision must not overwrite local edits");
  assert.equal(await card("body-literal").getByRole("textbox").isDisabled(), true, "Stale local edits must not be submitted against a new server revision");
  await board().getByRole("button", { name: "최신 그룹 다시 불러오기", exact: true }).click();
  assert.equal(await card("body-literal").getByRole("textbox").inputValue(), originalGroupName);
  assert.equal(await card("body-literal").getByRole("textbox").isDisabled(), false);
  await card("body-literal").getByRole("textbox").fill("뒤로 가도 남겨둘 그룹 초안");
  await page.evaluate(() => { location.hash = "#configure/parsers/workbench"; }); await page.locator(".pw-rule-catalog").waitFor();
  await page.goBack(); await board().waitFor();
  assert.equal(await card("body-literal").getByRole("textbox").inputValue(), "뒤로 가도 남겨둘 그룹 초안", "Browser back must restore unsaved grouping metadata without storing raw input in the draft cache");
  await page.goForward(); await page.locator(".pw-rule-catalog").waitFor();
  await page.goBack(); await board().waitFor();
  assert.equal(await card("body-literal").getByRole("textbox").inputValue(), "뒤로 가도 남겨둘 그룹 초안", "Browser forward/back must not silently discard local grouping");
  await card("body-literal").getByRole("textbox").fill("저장하지 않은 그룹 이름");
  await page.getByRole("button", { name: /파서 목록/ }).click();
  const discard = page.getByRole("dialog", { name: "저장하지 않은 규칙 초안", exact: true }); await discard.waitFor();
  await discard.getByRole("button", { name: "계속 작성", exact: true }).click(); await discard.waitFor({ state: "hidden" });
  assert.equal(await card("body-literal").getByRole("textbox").inputValue(), "저장하지 않은 그룹 이름");
  assert.equal(await countWrites("/groups$"), 0);
  await page.getByRole("button", { name: /파서 목록/ }).click(); await discard.waitFor();
  await discard.getByRole("button", { name: "수정 버리고 이동", exact: true }).click();
  await page.locator(".pw-rule-catalog").waitFor();
  await page.evaluate(hash => { location.hash = hash; }, groupsHash); await board().waitFor();
  assert.equal(await card("body-literal").getByRole("textbox").inputValue(), originalGroupName);
  assert.equal(await countWrites("/groups$"), 0, "Discarding local edits must not rewrite saved groups");

  async function createGroup(name) {
    const previous = await board().locator(".parser-log-group-card").evaluateAll(nodes => nodes.map(node => node.dataset.groupId));
    await board().getByRole("button", { name: "새 그룹", exact: true }).click();
    const added = (await board().locator(".parser-log-group-card").evaluateAll(nodes => nodes.map(node => node.dataset.groupId))).find(id => !previous.includes(id));
    assert.ok(added, "Create must add an editable empty card");
    await card(added).getByRole("textbox").fill(name); return added;
  }
  const throwaway = await createGroup("삭제할 빈 그룹");
  assert.equal(await board().getByRole("button", { name: "그룹 확인하고 저장", exact: true }).isDisabled(), true, "Empty groups require a deliberate fix before saving");
  await card(throwaway).getByRole("button", { name: "삭제할 빈 그룹 빈 그룹 삭제", exact: true }).click();
  assert.equal(await card(throwaway).count(), 0);
  await card("body-literal").getByRole("textbox").fill("본문의 실제 값 보존");
  await log(ids.tailLiteral).getByRole("combobox").selectOption("body-tail");
  assert.equal(await owner(log(ids.tailLiteral)), "body-tail");

  await page.evaluate(() => {
    window.PARSER_GROUP_DRAGS = [];
    document.addEventListener("dragstart", event => {
      window.PARSER_GROUP_DRAGS.push(Array.from(event.dataTransfer.types).map(type => ({ type, value: event.dataTransfer.getData(type) })));
    });
  });
  await log(ids.tailLiteral).dragTo(card("body-literal"));
  assert.equal(await owner(log(ids.tailLiteral)), "body-literal", "Native drag and drop must move the log, not just select it");
  const transfers = await page.evaluate(() => window.PARSER_GROUP_DRAGS);
  assert.ok(transfers.some(rows => rows.some(row => row.type === "application/x-waf-parser-group-log")));
  assert.ok(transfers.flat().every(row => row.value !== ids.tailLiteral && !row.value.includes("literal text") && !row.value.includes("/@/")), "Native drag data contains only a local opaque token, never log identifiers or payload");
  const optionsB = await log(ids.vendorB).getByRole("combobox").locator("option").evaluateAll(nodes => nodes.map(node => node.value));
  assert.equal(optionsB.includes("body-literal"), false, "A second vendor must not be offered a first-vendor group");
  await log(ids.vendorB).dragTo(card("body-literal"));
  assert.equal(await owner(log(ids.vendorB)), ":unclassified", "Cross-vendor native drops must not alter membership");

  const unknownGroup = await createGroup("일반 텍스트 본문");
  await log(ids.unknown).getByRole("combobox").selectOption(unknownGroup);
  const vendorBGroup = await createGroup("Vendor B 본문");
  await log(ids.vendorB).getByRole("combobox").selectOption(vendorBGroup);
  assert.match(await card(vendorBGroup).innerText(), /Vendor B/);
  assert.equal(await card(vendorBGroup).getByRole("button", { name: /빈 그룹 삭제/ }).count(), 0, "A populated group must not have an empty-group delete action");
  const membership = await board().locator(".parser-group-log").evaluateAll(nodes => nodes.map(node => node.dataset.caseId));
  assert.equal(new Set(membership).size, 6); assert.equal(membership.length, 6);
  await log(ids.literal).getByRole("button").click();
  assert.equal(await raw().textContent(), source);
  const boardScroll = await board().locator(".parser-log-group-board").evaluate(node => node.scrollTop);
  await raw().focus(); await raw().press("Control+End");
  await page.waitForFunction(() => { const node = document.querySelector('pre[aria-label="선택한 로그 원문"]'); return node.scrollTop > 0 && node.scrollTop + node.clientHeight >= node.scrollHeight - 2; });
  assert.equal(await board().locator(".parser-log-group-board").evaluate(node => node.scrollTop), boardScroll);
  assert.equal(await page.evaluate(() => scrollY), 0, "Source keyboard navigation must stay inside the fixed workspace");
  await raw().press("Control+Home");
  await board().getByRole("button", { name: "그룹 확인하고 저장", exact: true }).click();
  await board().getByRole("button", { name: /^이 그룹으로 파싱 설정 만들기/ }).waitFor();
  assert.equal(await page.evaluate(() => fixture.workbench.session.groups_confirmed), true);
  assert.equal(await countWrites("/groups$"), 1); assert.equal(await countWrites("/generate$"), 0, "Saving reviewed groups must not start rule generation automatically");
  const saved = await page.evaluate(() => fixture.workbench.writes.find(call => call.path.endsWith("/groups")).payload);
  assert.equal(saved.groups.length, 5);
  assert.deepEqual(saved.unclassified_case_ids, []);
  assert.ok(saved.groups.every(group => group.case_ids.every(id => !["00000656-1111-4111-8111-111111111111", "00000657-1111-4111-8111-111111111111"].includes(id))));

  for (const theme of ["SK", "Light", "Dark"]) {
    await page.getByRole("button", { name: /^(테마|Theme)$/ }).click(); await page.getByRole("button", { name: theme, exact: true }).click();
    for (const locale of ["KR", "EN"]) {
      await page.getByRole("button", { name: locale, exact: true }).click();
      for (const [width, height] of [[1600, 1050], [1366, 768]]) { await page.setViewportSize({ width, height }); await snap(`log-groups-${theme}-${locale}-${width}`); }
    }
  }
  await page.getByRole("button", { name: "KR", exact: true }).click();
  await page.getByRole("button", { name: /^(테마|Theme)$/ }).click(); await page.getByRole("button", { name: "Light", exact: true }).click();
  await page.setViewportSize({ width: 1600, height: 1050 });
  await board().getByRole("button", { name: /^이 그룹으로 파싱 설정 만들기/ }).click(); await consent().waitFor();
  assert.equal(await consentAction().isDisabled(), true, "Previously approved grouping consent must not authorize a new model job");
  await consent().getByRole("checkbox").check(); await consentAction().click();
  await consent().waitFor({ state: "hidden" }); await page.locator(".pw-focus-review").waitFor();
  assert.equal(await countWrites("/generate$"), 1);
  assert.doesNotMatch(await page.locator(".pw-focus-review").innerText(), /HELDOUT_SECRET/);
  assert.equal(await countWrites("/validate|/save-candidate"), 0);
  await snap("log-groups-parsing-review-Light-KR-1600");
  await page.locator(".pw-progress").getByRole("button", { name: /로그 그룹/ }).click(); await board().waitFor();
  assert.equal(await board().getByRole("button", { name: /^추출 결과 보기/ }).isDisabled(), false);
  const generatedBeforeNoop = await page.evaluate(() => JSON.stringify(fixture.workbench.session.groups));
  await log(ids.literal).dragTo(card("body-literal"));
  assert.equal(await board().getByRole("button", { name: /^추출 결과 보기/ }).isDisabled(), false, "A no-op drop must not invalidate generated settings or mark the board dirty");
  assert.equal(await page.evaluate(() => JSON.stringify(fixture.workbench.session.groups)), generatedBeforeNoop);
  // Simulate a separately locked server record only to inspect read-only UI.
  // This is not a rule qualification or an actual validation API request.
  await page.evaluate(() => { fixture.workbench.session.rules_locked = true; fixture.workbench.session.revision++; });
  await page.getByRole("button", { name: "새로고침", exact: true }).click();
  await page.waitForFunction(() => [...document.querySelectorAll(".parser-log-group-heading input")].every(node => node.disabled));
  assert.equal(await board().locator(".parser-group-log").count(), 6, "Revealed holdout data must still be excluded from grouping");
  assert.doesNotMatch(await board().innerText(), /HELDOUT_SECRET|별도 본문 검증|별도 HTTP 검증/);
  assert.equal(await board().locator(".parser-group-log").evaluateAll(nodes => nodes.every(node => node.draggable === false)), true);
  assert.equal(await board().getByRole("button", { name: "새 그룹", exact: true }).isDisabled(), true);
  await log(ids.literal).getByRole("button").click(); assert.equal(await raw().textContent(), source, "Read-only grouping must preserve source inspection");
  assert.deepEqual(errors, []); assert.deepEqual(network, []);
  assert.equal(await countWrites("/activate|/promote|/validate|/save-candidate"), 0);
  console.log(JSON.stringify({ output, screenshots, errors, externalTraffic: network.length, checks: "actual App/CSS; grouping first; separate explicit consent for grouping and rule generation; holdout exclusion before and after locking; group rename/create/empty-delete; dropdown and native opaque-token drag/drop with randomUUID unavailable; cross-vendor rejection; no duplicated membership; stale revision preserves drafts until explicit reload; browser back/forward restores unsaved metadata; explicit discard clears drafts; unchanged raw source and inner keyboard scrolling; human save before rule generation; existing review after generated drafts; no-op drops preserve generated settings; locked groups remain inspectable but not editable; desktop1366/1600; SK/Light/Dark; KR/EN; no real service/model/network or Production writes" }));
} catch (error) {
  await page?.screenshot({ path: join(output, "failure.png"), fullPage: true });
  const geometry = await page?.evaluate(() => ({ width: innerWidth, height: innerHeight, scrollWidth: document.documentElement.scrollWidth, scrollHeight: document.documentElement.scrollHeight })).catch(() => null);
  console.error(JSON.stringify({ output, failureScreenshot: join(output, "failure.png"), geometry })); throw error;
} finally { await browser.close(); }
