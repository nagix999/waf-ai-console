// Real React/App and styles with synthetic, in-memory API fixtures only.
// No service, database, live parser, model, external traffic or Production writes.
import assert from "node:assert/strict";
import { existsSync, readdirSync, mkdtempSync } from "node:fs";
import { homedir, tmpdir } from "node:os";
import { join } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";
import { build } from "esbuild";
import { parserWorkbenchV2Fixture } from "./parser-workbench-v2-fixture.mjs";

const output = mkdtempSync(join(tmpdir(), "waf-parser-simple-flow-"));
const longRaw = JSON.stringify({ message: "before /@/ after", text: '<script>window.SIMPLE_FLOW_SOURCE_EXECUTED = true</script><img src="https://external.invalid/source">', padding: "원문 보존😀 ".repeat(1100) }, null, 2);
const offlineApi = parserWorkbenchV2Fixture({ partial: true })
  .replace("export async function request(path,options={})", "async function originalSimpleRequest(path,options={})") + `
v2Cases[0].raw_payload=${JSON.stringify(longRaw)};
export async function request(path,options={}){
 const payload=options.body?JSON.parse(options.body):{};
 const found=path.match(/\\/groups\\/([^/]+)\\/confirmation$/);
 if(found){
  const s=wb.session;if(payload.expected_revision!==s.revision)v2Error('parser_workbench_revision_conflict');
  if(s.rules_locked)v2Error('parser_holdout_rules_locked');
  const g=s.groups.find(g=>g.group_id===decodeURIComponent(found[1]));if(!g)v2Error('parser_group_membership_invalid',422);
  wb.writes.push({path,payload});g.format_confirmation={scope:payload.scope===true,framing:payload.framing===true};
  s.preview=null;s.validation_summary=null;s.revision++;return v2Read();
 }
 return originalSimpleRequest(path,options);
}
`;
const bundle = await build({
  stdin: { contents: `import {createRoot} from 'react-dom/client';import App from './App.jsx';import './styles.css';import './console.css';import './lifecycle.css';import './r3.css';import './workspacePolish.css';createRoot(document.getElementById('root')).render(<App/>);`, loader: "jsx", resolveDir: fileURLToPath(new URL("../src", import.meta.url)) },
  plugins: [{ name: "offline-api", setup(builder) { builder.onLoad({ filter: /\/api\.js$/ }, () => ({ contents: offlineApi, loader: "js" })); } }],
  bundle: true, write: false, outfile: join(output, "bundle.js"), platform: "browser", format: "iife", jsx: "automatic", define: { "process.env.NODE_ENV": '"production"' }, loader: { ".md": "text", ".woff2": "dataurl" }, logLevel: "silent",
});
const archive = join(homedir(), ".cache/uv/archive-v0");
const driver = process.env.PLAYWRIGHT_MODULE || readdirSync(archive).map(name => join(archive, name, "playwright/driver/package/index.mjs")).find(existsSync);
assert.ok(driver, "Use the existing installed Playwright; never download one");
const { chromium } = await import(pathToFileURL(driver).href);
const browser = await chromium.launch({ executablePath: process.env.CHROMIUM_PATH || join(homedir(), ".cache/ms-playwright/chromium-1208/chrome-linux64/chrome"), headless: true, args: ["--no-sandbox"] });
const errors = [], network = [], screenshots = [], layoutFailures = [];
let page;
try {
  page = await browser.newPage({ viewport: { width: 1600, height: 1050 }, reducedMotion: "reduce" });
  page.setDefaultTimeout(10000); page.on("pageerror", error => errors.push(error.message));
  await page.route("**/*", route => route.request().url().split("#")[0] === "https://fixture.invalid/"
    ? route.fulfill({ contentType: "text/html", body: '<html lang="ko"><head><meta name="viewport" content="width=device-width,initial-scale=1"></head><body><div id="root"></div></body></html>' })
    : (network.push(route.request().url()), route.abort()));
  await page.goto("https://fixture.invalid/");
  await page.evaluate(() => { localStorage.setItem("waf-console-theme", "light"); localStorage.setItem("waf-console-locale", "ko"); });
  await page.addStyleTag({ content: bundle.outputFiles.find(file => file.path.endsWith(".css")).text });
  await page.addScriptTag({ content: bundle.outputFiles.find(file => file.path.endsWith(".js")).text });
  await page.locator(".r3-overview").waitFor();
  await page.evaluate(() => { location.hash = "#configure/parsers"; });
  await page.getByRole("button", { name: "파서 만들기", exact: true }).click();
  await page.getByRole("combobox", { name: "평가 데이터셋", exact: true }).selectOption("00000620-1111-4111-8111-111111111111");
  await page.getByRole("combobox", { name: "고정 버전", exact: true }).selectOption("00000621-1111-4111-8111-111111111111");
  await page.locator(".pw-input-footer").getByRole("button", { name: "다음", exact: true }).click();
  await page.locator(".pw-source-preview .tabulator-row").first().waitFor();
  await page.locator(".pw-input-footer").getByRole("button", { name: "다음", exact: true }).click();
  await page.getByRole("button", { name: /^(로그 묶기|로그 선택하고 그룹 나누기|입력 고정 후 계속)$/, exact: true }).click();
  const consent = () => page.locator("section.pw-model-setup:visible");
  const modelSubmit = () => consent().getByRole("button", { name: /^(그룹 나누기|로그 묶기|파서 만들기|파싱 설정 만들기)$/, exact: true });
  const countWrites = pattern => page.evaluate(pattern => fixture.workbench.writes.filter(call => new RegExp(pattern).test(call.path)).length, pattern);
  const snap = async name => {
    // Allow the existing ResizeObserver workspace sizing to settle after a
    // viewport/locale change before taking a full-page image.
    await page.evaluate(() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve))));
    assert.equal(await page.locator("dialog[open]").count(), name.includes("json-inspector") ? 1 : 0,
      "Daily work stays inline; optional technical inspection never stacks dialogs");
    const path = join(output, `${name}.png`); await page.screenshot({ path, fullPage: true, animations: "disabled", timeout: 20000 }); screenshots.push(path);
    const box = await page.evaluate(() => ({ width: innerWidth, height: innerHeight, scrollWidth: document.documentElement.scrollWidth, scrollHeight: document.documentElement.scrollHeight }));
    if (box.scrollWidth > box.width + 2) layoutFailures.push({ name, ...box });
    if (box.width >= 1000) {
      if (box.scrollHeight > box.height + 2) layoutFailures.push({ name, ...box });
      const readers = await page.locator(".pw-simple-review .pw-source-viewer pre, .pw-simple-review .pw-selected-field .inspector-content").evaluateAll(nodes => nodes.filter(node => node.getClientRects().length > 0).map(node => ({ label: node.getAttribute("aria-label"), height: node.getBoundingClientRect().height, contentHeight: node.scrollHeight })));
      for (const reader of readers) if (reader.height < 100) layoutFailures.push({ name, ...reader });
    }
    const editor = await page.locator(".pw-field-expectation-editor").evaluateAll(forms => forms.filter(form => form.getClientRects().length > 0).map(form => {
      const pair = form.querySelector(".pw-pair-row"), submit = form.querySelector('button[type="submit"]');
      return pair && submit ? { pairBottom: pair.getBoundingClientRect().bottom, submitTop: submit.getBoundingClientRect().top } : null;
    }).filter(Boolean));
    for (const bounds of editor) if (bounds.pairBottom > bounds.submitTop + 2) layoutFailures.push({ name, editorOverlap: bounds });
  };
  async function approveModel() {
    await consent().waitFor(); assert.equal(await modelSubmit().isDisabled(), true);
    assert.equal(await page.locator("dialog[open]").count(), 0, "Model settings and explicit transfer consent are inline");
    await consent().getByRole("combobox").selectOption("00000001-1111-4111-8111-111111111111");
    assert.equal(await modelSubmit().isDisabled(), true, "Choosing a model alone is not raw-data transfer consent");
    await consent().getByRole("checkbox", { name: "이 내부 모델로 원문을 보내는 것을 확인했습니다.", exact: true }).check();
    await modelSubmit().click(); await consent().waitFor({ state: "hidden" });
  }
  assert.equal(await countWrites("/discover$|/generate$"), 0);
  await approveModel();
  const board = () => page.locator(".parser-log-groups");
  await board().waitFor(); assert.equal(await countWrites("/discover$"), 1);
  assert.doesNotMatch(await board().innerText(), /HELDOUT_SECRET|별도 본문 검증|별도 HTTP 검증/);
  await board().locator(".pw-work-menu > summary").click();
  await board().getByRole("button", { name: "선택한 로그 정보", exact: true }).click();
  const sources = () => page.locator(".pw-inline-meta");
  await sources().waitFor(); await sources().getByRole("button", { name: "닫기", exact: true }).click(); await sources().waitFor({ state: "hidden" });
  if (await board().locator(".pw-work-menu").evaluate(node => node.open)) await board().locator(".pw-work-menu > summary").click();
  const groupName = "본문 / 실제 문자열 보존";
  await board().getByRole("textbox", { name: `${groupName} 그룹 이름`, exact: true }).fill(`${groupName} 수정`);
  await board().getByRole("textbox", { name: `${groupName} 수정 그룹 이름`, exact: true }).fill(groupName);
  await board().getByRole("button", { name: "그룹 변경 저장", exact: true }).click();
  await page.waitForFunction(() => fixture.workbench.session.groups_confirmed === true);
  assert.equal(await countWrites("/generate$"), 0, "Saving changed groups must not call a model");
  await snap("simple-flow-groups-Light-KR-1600");
  // Parent implementation continues from reviewed groups with one clear action.
  await board().getByRole("button", { name: "파서 생성", exact: true }).click();
  await consent().waitFor(); assert.equal(await countWrites("/generate$"), 0, "Opening consent never starts generation");
  await snap("simple-flow-authoring-consent-Light-KR-1600");
  await approveModel();
  await page.locator(".pw-focus-review").waitFor();
  const review = () => page.locator(".pw-focus-review"), raw = () => review().locator('pre[aria-label="선택한 payload 원문"]');
  const selectionPanel = () => review().locator(".pw-selection-details");
  const openSelection = async () => {
    if (!await selectionPanel().evaluate(node => node.open)) await selectionPanel().locator("summary").click();
    await selectionPanel().locator(".pw-simple-groups").waitFor();
    assert.equal(await page.locator("dialog[open]").count(), 0, "Routine group selection stays beside the source");
  };
  const closeSelection = async () => {
    if (await selectionPanel().evaluate(node => node.open)) await selectionPanel().locator("summary").click();
  };
  const taskButton = () => review().locator(".pw-task-next > button");
  const openField = async name => {
    const all = review().getByRole("button", { name: "← 전체 필드", exact: true });
    if (await all.isVisible()) await all.click();
    await review().getByRole("button", { name, exact: true }).click();
  };
  await review().locator(".pw-inline-tools summary").click();
  await review().locator(".pw-inline-tools").getByRole("button", { name: "선택한 로그 정보", exact: true }).click();
  await sources().waitFor(); await sources().getByRole("button", { name: "닫기", exact: true }).click(); await sources().waitFor({ state: "hidden" });
  assert.equal(await countWrites("/generate$"), 1);
  assert.equal(await page.getByRole("dialog", { name: "파싱 설정", exact: true }).count(), 0, "Normal review never requires a hidden settings modal");
  assert.doesNotMatch(await review().innerText(), /확인할 설정 선택|완료하지 못한 설정 다시 만들기|HELDOUT_SECRET/);
  assert.equal(await page.evaluate(() => fixture.workbench.session.rules_locked), false);
  assert.equal(await countWrites("/validate$|/save-candidate$"), 0);
  assert.equal(await page.locator(".pw-task-phases li").count(), 3);
  const groupRow = name => selectionPanel().locator(".pw-simple-group").filter({ hasText: name });
  assert.match(await review().locator(".pw-task-current").innerText(), /생성된 파서와 확인할 로그/);
  await openSelection();
  assert.equal(await selectionPanel().locator('.pw-simple-group input[type="checkbox"]:checked').count(), 2, "The visible proposal includes prepared groups only");
  assert.equal(await selectionPanel().locator('.pw-simple-group input[type="checkbox"]:disabled').count(), 1, "A failed group is kept visible but cannot be selected");
  await closeSelection();
  assert.equal(await page.evaluate(() => fixture.workbench.session.selected_group_ids), null, "A proposed checkbox state is not a persisted all-groups selection");
  assert.equal(await review().getByRole("button", { name: "파싱 검증 시작", exact: true }).count(), 0, "Partial generation must not pretend that all groups are ready");
  assert.match(await review().locator(".pw-footer-guidance").innerText(), /본문만 수집했는지/);
  assert.equal(await page.evaluate(() => fixture.workbench.session.expectations.length), 0, "Showing candidates never confirms answers");
  const originalRaw = await raw().textContent();
  assert.match(originalRaw, /before \/@\/ after/);
  assert.equal(await raw().locator("script,img").count(), 0, "Payload is escaped text, not executable markup");
  await snap("simple-flow-partial-review-Light-KR-1600");
  await page.setViewportSize({ width: 1366, height: 768 }); await snap("simple-flow-unreviewed-Light-KR-1366");
  await page.setViewportSize({ width: 1600, height: 1050 });
  await review().getByRole("combobox", { name: "로그 그룹", exact: true }).selectOption("body-literal");
  const declaration = () => review().locator(".pw-simple-checks");
  await declaration().waitFor(); await closeSelection();
  assert.equal(await page.locator("dialog[open]").count(), 0, "Collection confirmation stays next to the original source");
  await declaration().locator(".pw-simple-check").getByRole("button", { name: "수정", exact: true }).click();
  const scopeEdit = page.getByRole("region", { name: "수집된 내용 수정", exact: true }); await scopeEdit.waitFor();
  assert.equal(await review().getByRole("combobox", { name: "로그 그룹", exact: true }).isDisabled(), true,
    "Changing logs cannot discard an inline collection edit");
  assert.equal(await scopeEdit.locator("textarea").count(), 0, "Ordinary scope correction does not require JSON or regex editing");
  await scopeEdit.getByRole("combobox", { name: "이 그룹의 로그에는 무엇이 담겨 있나요?", exact: true }).selectOption("http_request");
  await scopeEdit.getByRole("button", { name: "취소", exact: true }).click(); await scopeEdit.waitFor({ state: "hidden" });
  assert.equal(await countWrites("/groups$"), 1); assert.equal(await countWrites("/confirmation$"), 0);
  assert.equal(await page.evaluate(() => fixture.workbench.session.groups.find(g => g.group_id === "body-literal").rule.content_scope), "body_only");
  await declaration().getByRole("button", { name: "본문 수집 확인", exact: true }).click();
  await page.waitForFunction(() => fixture.workbench.session.groups.find(g => g.group_id === "body-literal").format_confirmation.scope === true);
  await declaration().getByText("확인됨", { exact: true }).waitFor();
  assert.equal(await countWrites("/confirmation$"), 1);
  assert.equal(await countWrites("/groups$"), 1, "An inline answer does not rewrite all grouping metadata");
  assert.equal(await page.evaluate(() => fixture.workbench.session.expectations.length), 0, "Scope confirmation does not approve extracted values");
  await openField("본문");
  assert.ok(await raw().locator("mark:not(.pw-excluded-source)").count() > 0, "Field selection highlights a verified original span");
  const bodyInspector = review().locator(".pw-selected-field .parser-json-inspector");
  if (await bodyInspector.count()) await bodyInspector.getByRole("button", { name: "원문", exact: true }).click();
  const extracted = () => review().locator('pre[aria-label="본문 추출값"]');
  await raw().focus(); await raw().press("Control+End");
  await page.waitForFunction(() => { const node = document.querySelector('pre[aria-label="선택한 payload 원문"]'); return node.scrollTop > 0 && node.scrollTop + node.clientHeight >= node.scrollHeight - 2; });
  assert.equal(await extracted().evaluate(node => node.scrollTop), 0);
  const rawScroll = await raw().evaluate(node => node.scrollTop);
  await extracted().focus(); await extracted().press("Control+End");
  await page.waitForFunction(() => { const node = document.querySelector('pre[aria-label="본문 추출값"]'); return node.scrollTop > 0 && node.scrollTop + node.clientHeight >= node.scrollHeight - 2; });
  assert.equal(await raw().evaluate(node => node.scrollTop), rawScroll, "The two source/value readers scroll independently");
  assert.equal(await page.evaluate(() => scrollY), 0, "Reader keyboard scrolling must not move the page");
  await raw().press("Control+Home"); await extracted().press("Control+Home");
  assert.equal(await page.evaluate(() => window.SIMPLE_FLOW_SOURCE_EXECUTED), undefined);
  await review().getByRole("button", { name: "추출값이 맞음", exact: true }).click();
  await page.waitForFunction(() => fixture.workbench.session.expectations.length === 1);
  const authoringAnswer = await page.evaluate(() => fixture.workbench.session.expectations[0]);
  assert.equal(authoringAnswer.case_id, "00000651-1111-4111-8111-111111111111");
  assert.equal(authoringAnswer.fields.body.state, "present");
  assert.equal(authoringAnswer.fields.body.value, originalRaw);
  assert.equal(authoringAnswer.fields.method.state, "unknown", "The simple confirmation does not invent absence or non-collection");
  await review().getByRole("combobox", { name: "로그 그룹", exact: true }).selectOption("http");
  await openField("헤더");
  await review().locator(".pw-selected-field-heading").getByRole("button", { name: "올바른 추출값 지정", exact: true }).click();
  const fieldEditor = page.locator(".pw-field-expectation-editor"); await fieldEditor.waitFor();
  assert.equal(await review().locator(".pw-selected-field-heading h4").isVisible(), true,
    "The field being edited stays visible beside the source");
  assert.equal(await review().getByRole("combobox", { name: "로그 목록 페이지", exact: true }).isDisabled(), true,
    "Changing source logs is disabled during expected-value editing");
  assert.equal(await review().locator(".pw-field-summary button").evaluateAll(nodes =>
    nodes.every(node => node.disabled || !node.getClientRects().length)), true,
    "Other fields cannot replace an unsaved expected-value draft");
  assert.equal(await page.locator("dialog[open]").count(), 0, "Expected-value correction is inline, with the original source still visible");
  assert.match(await raw().textContent(), /^GET \/catalog/);
  assert.equal(await fieldEditor.locator("textarea").count(), 0, "Header correction uses name/value rows, never a JSON textarea");
  assert.equal(await fieldEditor.getByRole("textbox", { name: "항목 1 이름", exact: true }).inputValue(), "Host");
  assert.equal(await fieldEditor.getByRole("textbox", { name: "항목 1 값", exact: true }).inputValue(), "example.invalid");
  assert.equal(await fieldEditor.getByRole("button", { name: "이 값으로 저장", exact: true }).isDisabled(), true, "Opening a copied draft does not silently confirm it");
  await fieldEditor.getByRole("combobox", { name: "원문에서 확인한 내용", exact: true }).selectOption("present");
  assert.equal(await fieldEditor.getByRole("button", { name: "이 값으로 저장", exact: true }).isDisabled(), false);
  await fieldEditor.getByRole("textbox", { name: "항목 1 값", exact: true }).fill("draft.invalid");
  const editRoute = page.url();
  await page.locator(".pw-page-heading .back").click();
  const discard = page.getByRole("dialog", { name: "저장하지 않은 수정 내용", exact: true }); await discard.waitFor();
  assert.equal(await page.locator("dialog[open]").count(), 1, "Leaving an inline draft opens one discard confirmation");
  await discard.getByRole("button", { name: "계속 작성", exact: true }).click(); await discard.waitFor({ state: "hidden" });
  assert.equal(page.url(), editRoute);
  assert.equal(await fieldEditor.getByRole("textbox", { name: "항목 1 값", exact: true }).inputValue(), "draft.invalid",
    "Keeping an inline draft preserves the entered value");
  await page.locator(".console-sidebar").getByRole("button", { name: "홈", exact: true }).click();
  const leaveParser = page.getByRole("dialog", { name: "저장하지 않은 파서 수정", exact: true }); await leaveParser.waitFor();
  assert.equal(await page.locator("dialog[open]").count(), 1, "Sidebar navigation never stacks discard dialogs");
  await leaveParser.getByRole("button", { name: "계속 작성", exact: true }).click(); await leaveParser.waitFor({ state: "hidden" });
  assert.equal(page.url(), editRoute);
  assert.equal(await fieldEditor.getByRole("textbox", { name: "항목 1 값", exact: true }).inputValue(), "draft.invalid",
    "Canceling sidebar navigation preserves the inline field draft");
  await page.setViewportSize({ width: 1366, height: 768 }); await snap("simple-flow-header-edit-Light-KR-1366");
  await page.setViewportSize({ width: 1600, height: 1050 });
  await fieldEditor.getByRole("button", { name: "취소", exact: true }).click(); await fieldEditor.waitFor({ state: "hidden" });
  assert.equal(await page.evaluate(() => fixture.workbench.session.expectations.length), 1, "Canceling value correction never records an expected answer");

  // Technical records reuse the same safe JSON inspector as analysis traces.
  await review().locator(".pw-work-menu > summary").click();
  await review().locator(".pw-work-menu").getByRole("button", { name: "현재 로그 기술 기록", exact: true }).click();
  const technical = page.getByRole("dialog", { name: "기술 기록", exact: true }); await technical.waitFor();
  assert.equal(await page.locator("dialog[open]").count(), 1, "A technical inspection opens one optional modal");
  const inspector = technical.locator(".parser-json-inspector .text-inspector"); await inspector.waitFor();
  await inspector.getByRole("button", { name: "트리", exact: true }).click();
  assert.equal(await inspector.getByRole("button", { name: "트리", exact: true }).getAttribute("aria-pressed"), "true");
  assert.ok(await inspector.locator(".json-tree:visible").count() > 0, "Structured history has a visible tree");
  await inspector.getByRole("button", { name: "JSON", exact: true }).click();
  const colored = await inspector.locator("pre.inspector-content").evaluate(node => {
    const color = type => { const token = node.querySelector(`.json-${type}`); return token ? getComputedStyle(token).color : null; };
    return { string: color("string"), number: color("number"), boolean: color("boolean"), null: color("null") };
  });
  assert.ok(colored.string && colored.number && colored.boolean && colored.null, "Every JSON value type has a rendered token");
  assert.ok(new Set(Object.values(colored)).size >= 3, "JSON value types use distinct colors");
  const search = inspector.getByRole("searchbox"); await search.fill("content_scope");
  assert.ok(await inspector.locator("pre mark").count() > 0, "Search finds keys throughout the JSON record");
  await search.fill("");
  await inspector.getByRole("button", { name: "원문", exact: true }).click();
  const serialized = await inspector.locator("pre.inspector-content").textContent();
  assert.ok(JSON.parse(serialized).proposed_rule, "Raw mode preserves the complete returned JSON record");
  await page.context().grantPermissions(["clipboard-read", "clipboard-write"], { origin: "https://fixture.invalid" });
  await inspector.getByRole("button", { name: "전체 복사", exact: true }).click();
  assert.equal(await page.evaluate(() => navigator.clipboard.readText()), serialized, "Copy preserves the exact serialized record");
  await inspector.getByRole("button", { name: "JSON", exact: true }).click();
  await snap("simple-flow-json-inspector-Light-KR-1600");
  await page.keyboard.press("Escape"); await technical.waitFor({ state: "hidden" });
  assert.equal(await page.locator("dialog[open]").count(), 0, "Closing technical inspection restores the inline work area");

  // A failed group's Retry acts only on that group and still asks for consent.
  await review().getByRole("combobox", { name: "로그 그룹", exact: true }).selectOption("body-tail");
  const generationFailure = () => review().locator(".pw-task-generation-detail");
  await generationFailure().waitFor(); await closeSelection();
  await generationFailure().getByRole("button", { name: "이 그룹만 다시 생성", exact: true }).click();
  await consent().waitFor(); await consent().getByRole("button", { name: "취소", exact: true }).click();
  assert.equal(await countWrites("/generate$"), 1, "Canceling Retry must not submit a model job");
  await generationFailure().waitFor();
  await generationFailure().getByRole("button", { name: "이 그룹만 다시 생성", exact: true }).click();
  await approveModel();
  await page.waitForFunction(() => fixture.workbench.session.groups.find(g => g.group_id === "body-tail").generation_status === "generated");
  assert.deepEqual(await page.evaluate(() => fixture.workbench.writes.filter(c => c.path.endsWith("/generate")).at(-1).payload.group_ids), ["body-tail"]);
  await page.waitForFunction(() => fixture.workbench.session.preview?.items.some(item => item.case_id === "00000653-1111-4111-8111-111111111111" && item.proposed_rule_ids?.includes("body-tail")));
  await review().getByRole("combobox", { name: "로그 그룹", exact: true }).selectOption("body-tail");
  await declaration().waitFor();
  assert.equal(await declaration().getByRole("button", { name: /^(본문 수집 확인|장비 표시 확인)$/ }).count(), 2);
  assert.deepEqual(await declaration().locator(".pw-framing-summary code").allTextContents(), [JSON.stringify("/@/")]);
  assert.equal(await raw().locator("mark.pw-excluded-source").count(), 0, "A model proposal alone must not mark text excluded");
  await snap("simple-flow-framing-draft-Light-KR-1600");
  await declaration().locator(".pw-simple-check").last().getByRole("button", { name: "수정", exact: true }).click();
  const framingEdit = page.getByRole("region", { name: "장비 표시 수정", exact: true }); await framingEdit.waitFor();
  assert.equal(await framingEdit.getByRole("textbox", { name: "맨 끝에 붙는 장비 표시", exact: true }).inputValue(), "/@/");
  await framingEdit.getByRole("textbox", { name: "줄을 나누는 장비 표기", exact: true }).fill("#015#012");
  await framingEdit.getByRole("button", { name: "취소", exact: true }).click(); await framingEdit.waitFor({ state: "hidden" });
  assert.equal(await countWrites("/groups$"), 1);
  assert.equal(await page.evaluate(() => fixture.workbench.session.groups.find(g => g.group_id === "body-tail").format_confirmation.framing), false);
  await declaration().getByRole("button", { name: "본문 수집 확인", exact: true }).click();
  await page.waitForFunction(() => fixture.workbench.session.groups.find(g => g.group_id === "body-tail").format_confirmation.scope === true);
  assert.equal(await page.evaluate(() => fixture.workbench.session.groups.find(g => g.group_id === "body-tail").format_confirmation.framing), false);
  await declaration().getByRole("button", { name: "장비 표시 확인", exact: true }).click();
  await page.waitForFunction(() => fixture.workbench.session.groups.find(g => g.group_id === "body-tail").format_confirmation.framing === true);
  assert.equal(await declaration().locator('.pw-simple-check[data-confirmed="true"]').count(), 2);
  await page.waitForFunction(() => fixture.workbench.session.preview?.items.some(item => item.case_id === "00000653-1111-4111-8111-111111111111" && item.rule_diagnostics?.some(rule => rule.runtime_eligible)));
  await openField("본문");
  assert.equal(await raw().locator("mark.pw-excluded-source").textContent(), "/@/");
  const tailRaw = await raw().textContent(); assert.ok(tailRaw.endsWith("/@/"), "Excluded notation remains in the frozen original");
  assert.equal(await review().locator('pre[aria-label="본문 추출값"]').textContent(), tailRaw.slice(0, -3));
  // Keep the newly retried format for later improvement rather than pretending
  // that another group's held-out case covers it.
  await openSelection();
  await groupRow("본문 / 확인할 끝 표시").getByRole("checkbox").uncheck();
  await closeSelection();
  await review().getByRole("combobox", { name: "로그 그룹", exact: true }).selectOption("body-literal");
  assert.equal(await taskButton().textContent(), "파싱 검증 시작");
  assert.equal(await taskButton().isDisabled(), false);
  assert.equal(await countWrites("/selection$"), 0, "Group checkbox edits are local until the explicit check action");
  assert.equal(await page.evaluate(() => fixture.workbench.session.rules_locked), false);

  for (const theme of ["SK", "Light", "Dark"]) {
    await page.getByRole("button", { name: /^(테마|Theme)$/ }).click(); await page.getByRole("button", { name: theme, exact: true }).click();
    for (const locale of ["KR", "EN"]) {
      await page.getByRole("button", { name: locale, exact: true }).click();
      for (const [width, height] of [[1600, 1050], [1366, 768]]) {
        await page.setViewportSize({ width, height }); await snap(`simple-flow-review-${theme}-${locale}-${width}`);
      }
    }
  }
  await page.getByRole("button", { name: "KR", exact: true }).click();
  await page.getByRole("button", { name: /^(테마|Theme)$/ }).click(); await page.getByRole("button", { name: "Light", exact: true }).click();
  await page.setViewportSize({ width: 390, height: 844 }); await snap("simple-flow-review-Light-KR-mobile");
  await page.getByRole("button", { name: "EN", exact: true }).click(); await snap("simple-flow-review-Light-EN-mobile");
  await page.setViewportSize({ width: 1600, height: 1050 }); await page.getByRole("button", { name: "KR", exact: true }).click();
  await taskButton().focus();
  assert.equal(await page.evaluate(() => document.activeElement?.textContent), "파싱 검증 시작");
  await page.keyboard.press("Enter");
  const lock = () => page.getByRole("dialog", { name: "파싱 검증 시작", exact: true });
  await lock().waitFor(); assert.equal(await countWrites("/validate$"), 0);
  assert.equal(await page.locator("dialog[open]").count(), 1, "The irreversible heldout lock has one explicit confirmation");
  assert.equal(await page.evaluate(() => fixture.workbench.session.rules_locked), false);
  await page.keyboard.press("Escape"); await lock().waitFor({ state: "hidden" });
  assert.equal(await countWrites("/selection$"), 0, "Canceling the lock dialog preserves the uncommitted selection");
  await taskButton().click();
  await lock().getByRole("button", { name: "고정하고 검증 시작", exact: true }).click();
  await lock().waitFor({ state: "hidden" });
  await page.waitForFunction(() => fixture.workbench.session.rules_locked === true);
  assert.deepEqual(await page.evaluate(() => fixture.workbench.session.selected_group_ids), ["body-literal", "http"]);
  assert.equal(await countWrites("/selection$"), 1); assert.equal(await countWrites("/validate$"), 1);
  const validationWrites = await page.evaluate(() => fixture.workbench.writes.filter(c => /\/(selection|validate)$/.test(c.path)));
  assert.equal(validationWrites[1].payload.expected_revision, validationWrites[0].payload.expected_revision + 1, "Validation uses the newly returned selection revision");
  await openSelection();
  assert.equal(await selectionPanel().locator('.pw-simple-group input[type="checkbox"]:enabled').count(), 0, "Validation source opens only after parser and selection lock");
  await closeSelection();
  assert.match(await raw().textContent(), /HELDOUT_SECRET/);
  await review().getByRole("combobox", { name: "로그 구분", exact: true }).selectOption("authoring");
  assert.match(await review().locator(".pw-v2-raw .pw-pane-heading").innerText(), /생성용 샘플/);
  assert.doesNotMatch(await review().locator(".pw-v2-raw .pw-pane-heading").innerText(), /검증용/);
  await review().getByRole("combobox", { name: "로그 구분", exact: true }).selectOption("holdout");
  assert.match(await raw().textContent(), /HELDOUT_SECRET/);
  assert.equal(await review().getByRole("button", { name: "테스트용 파서 저장", exact: true }).count(), 0, "Unconfirmed held-out values cannot be saved as a qualified parser");
  await snap("simple-flow-holdout-review-Light-KR-1600");
  await review().getByRole("button", { name: "추출값이 맞음", exact: true }).click();
  await review().getByRole("combobox", { name: "로그 목록 페이지", exact: true }).selectOption("00000657-1111-4111-8111-111111111111");
  assert.match(await raw().textContent(), /GET \/holdout/);
  await openField("요청 경로");
  assert.match(await raw().locator("mark").allTextContents().then(values => values.join("")), /\/holdout/);
  await review().getByRole("button", { name: "추출값이 맞음", exact: true }).click();
  assert.equal(await taskButton().textContent(), "검증 결과 갱신");
  await taskButton().click();
  await review().getByRole("button", { name: "테스트용 파서 저장", exact: true }).waitFor();
  assert.equal(await page.evaluate(() => fixture.workbench.session.validation_summary.ready), true);
  await review().getByRole("button", { name: "테스트용 파서 저장", exact: true }).click();
  const save = page.locator("form.pw-save-parser-form"); await save.waitFor();
  assert.equal(await page.locator("dialog[open]").count(), 0, "Saving a Test candidate uses an inline name form");
  await save.getByRole("textbox", { name: "파서 이름", exact: true }).fill("합성 로그 읽기 확인");
  await save.getByRole("button", { name: "파서 저장", exact: true }).click(); await save.waitFor({ state: "hidden" });
  await review().getByRole("button", { name: "공식 테스트 시작", exact: true }).waitFor();
  assert.equal(await countWrites("/save-candidate$"), 1);
  assert.equal(await countWrites("/activate|/promote|/production"), 0);
  assert.deepEqual(errors, []); assert.deepEqual(network, []);
  await snap("simple-flow-parser-saved-Light-KR-1600");
  assert.deepEqual(layoutFailures, [], "Reader minimum height, page containment and horizontal overflow checks");
  console.log(JSON.stringify({ output, screenshots, errors, externalTraffic: network.length, checks: "actual App/CSS; one generation action; changed-group save without model calls; source-selection information remains accessible; separate explicit model-transfer consent; partial success and isolated retry; explicit body/framing human confirmations; no auto expected values; exact quoted framing; original source retained; field highlights; explicit selected whole groups; lock canceled safely then commits returned revision; hidden holdout until lock; fresh-log review required before save; candidate only, no Production writes; keyboard Enter/Escape; desktop1366/1600 and mobile390; SK/Light/Dark; KR/EN; no real service/model/network" }));
} catch (error) {
  await page?.screenshot({ path: join(output, "failure.png"), fullPage: true });
  console.error(JSON.stringify({ output, failureScreenshot: join(output, "failure.png") })); throw error;
} finally { await browser.close(); }
