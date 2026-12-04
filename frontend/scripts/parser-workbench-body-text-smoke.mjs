// Actual App/CSS with synthetic server-like results only. No service, DB, rule
// execution, model generation, or external network calls occur in this test.
import assert from "node:assert/strict";
import { existsSync, readdirSync, mkdtempSync } from "node:fs";
import { homedir, tmpdir } from "node:os";
import { join } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";
import { build } from "esbuild";
import { parserWorkbenchV2Fixture } from "./parser-workbench-v2-fixture.mjs";

const output = mkdtempSync(join(tmpdir(), "waf-parser-body-text-"));
const plain = '상담 입력 😀\n본문 안의 /@/는 그대로 보존합니다.\n<script>window.BODY_TEXT_EXECUTED = true</script>\n<img src="https://external.invalid/payload" onerror="window.BODY_TEXT_EXECUTED = true">\n마지막 텍스트 /@/';
const boundary = "------WebKitFormBoundaryfkSHnWNDhan";
const multipart = `${boundary}\r\nContent-Disposition: form-data; name="junk"\r\n\r\n${"A".repeat(7200)}\r\n한글😀 원문 /@/ 내부 값\r\n${"B".repeat(9000)}\r\nEND_OF_COLLECTED_BODY`;
const bundle = await build({
  stdin: { contents: `import {createRoot} from 'react-dom/client';import App from './App.jsx';import './styles.css';import './console.css';import './lifecycle.css';import './r3.css';import './workspacePolish.css';createRoot(document.getElementById('root')).render(<App/>);`, loader: "jsx", resolveDir: fileURLToPath(new URL("../src", import.meta.url)) },
  plugins: [{ name: "offline-api", setup(builder) { builder.onLoad({ filter: /\/api\.js$/ }, () => ({ contents: parserWorkbenchV2Fixture(), loader: "js" })); } }],
  bundle: true, write: false, outfile: join(output, "bundle.js"), platform: "browser", format: "iife", jsx: "automatic", define: { "process.env.NODE_ENV": '"production"' }, loader: { ".md": "text", ".woff2": "dataurl" }, logLevel: "silent",
});
const archive = join(homedir(), ".cache/uv/archive-v0");
const driver = process.env.PLAYWRIGHT_MODULE || readdirSync(archive).map(name => join(archive, name, "playwright/driver/package/index.mjs")).find(existsSync);
assert.ok(driver, "Use the already installed Playwright package; do not download one");
const { chromium } = await import(pathToFileURL(driver).href);
const browser = await chromium.launch({ executablePath: process.env.CHROMIUM_PATH || join(homedir(), ".cache/ms-playwright/chromium-1208/chrome-linux64/chrome"), headless: true, args: ["--no-sandbox"] });
const errors = [], network = [], screenshots = [];
let page;
try {
  page = await browser.newPage({ viewport: { width: 1600, height: 1050 }, reducedMotion: "reduce" });
  page.setDefaultTimeout(10000);
  page.on("pageerror", error => errors.push(error.message));
  await page.route("**/*", route => route.request().url().split("#")[0] === "https://fixture.invalid/"
    ? route.fulfill({ contentType: "text/html", body: '<html lang="ko"><head><meta name="viewport" content="width=device-width,initial-scale=1"></head><body><div id="root"></div></body></html>' })
    : (network.push(route.request().url()), route.abort()));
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
  await page.getByRole("button", { name: "로그 선택하고 그룹 나누기", exact: true }).click();
  await page.getByRole("dialog", { name: "비슷한 로그로 그룹 나누기", exact: true }).waitFor();
  await page.keyboard.press("Escape");
  await page.locator(".parser-log-groups").waitFor();

  // The UI fixture supplies explicit server-like diagnostics, not actual rule
  // qualification. Match prefixes are stable format descriptions, never the
  // varying boundary suffix, a run of padding, or a guessed HTTP request line.
  await page.evaluate(({ plain, multipart }) => {
    const session = fixture.workbench.session;
    const rows = [
      { id: "body-plain", caseId: "00000651-1111-4111-8111-111111111111", name: "일반 텍스트 본문", raw: plain, prefix: "상담 입력" },
      { id: "body-multipart", caseId: "00000652-1111-4111-8111-111111111111", name: "multipart 본문만 수집", raw: multipart, prefix: "------WebKitFormBoundary" },
    ];
    session.groups = rows.map(row => ({ group_id: row.id, rule_id: row.id, name: row.name, waf_vendor: "Vendor A", case_ids: [row.caseId], generation_status: "generated", format_confirmation: { scope: false, framing: false }, rule: { schema_version: "parser-rule-proposal-v2", name: row.name, content_scope: "body_only", framing: { kind: "none" }, match: { all: [{ kind: "starts_with", value: row.prefix }] }, extract: { kind: "raw_payload" }, capture: { line_endings: "actual", request_line_whitespace: "strict", skip_leading_blank_lines: false }, reason_ko: "수집된 본문 전체를 원문 그대로 보존합니다.", limitations_ko: "HTTP 요청 줄과 외부 헤더는 수집되지 않았는지 별도 확인합니다." } }));
    session.cases = rows.map(row => {
      const states = Object.fromEntries(["method", "uri", "protocol", "headers", "query", "body"].map(key => [key, key === "body" ? "extracted" : "unknown"]));
      const parsed = { parse_status: "partial", method: null, uri: null, protocol: null, headers: {}, query: [], body: row.raw, raw_source_spans: { body: [[0, Array.from(row.raw).length]] }, normalization: { field_states: { ...states, request_target: "needs_confirmation" } } };
      return { case_id: row.caseId, case_name: row.name, waf_vendor: "Vendor A", role: "authoring", raw_payload: row.raw, baseline: { parse_status: "failed", method: null, uri: null, protocol: null, headers: {}, query: [], body: null }, candidate: { parse_status: "failed", capture_selection: { status: "generic_fallback" } }, proposed_rule_ids: [row.id], selected_rule_id: null, valid_source_spans: true, field_states: Object.fromEntries(Object.keys(states).map(key => [key, "unknown"])), comparisons: [], rule_diagnostics: [{ rule_id: row.id, content_scope: "body_only", format_confirmation: { scope: false, framing: false }, confirmation_required: ["scope"], match: { status: "matched", code: "ok" }, extraction: { status: "success", code: "ok", source_spans: [[0, Array.from(row.raw).length]], excluded_spans: [] }, recognition: { status: "qualified", code: "parser_rule_qualified" }, source: { valid: true }, runtime_eligible: false, parsed }] };
    });
    session.preview = null; session.expectations = []; session.selected_group_ids = rows.map(row => row.id); session.groups_confirmed = true; session.rules_locked = false; session.status = "generated"; session.validation_summary = null; session.group_attempts = []; session.unclassified_case_ids = []; session.revision++;
  }, { plain, multipart });
  await page.evaluate(() => { location.hash = `#configure/parsers/sessions/${fixture.workbench.session.id}/formats`; });
  const refresh = async () => { await page.getByRole("button", { name: "새로고침", exact: true }).click(); await page.waitForFunction(() => !document.querySelector('.pw-page-heading button[disabled]')); };
  const raw = page.locator('.pw-focus-review pre[aria-label="선택한 payload 원문"]');
  const bodyValue = page.locator('.pw-selected-field pre[aria-label="본문 추출값"]');
  const snap = async name => {
    const path = join(output, `${name}.png`);
    await page.screenshot({ path, fullPage: true }); screenshots.push(path);
    const geometry = await page.evaluate(() => ({ width: innerWidth, height: innerHeight, scrollWidth: document.documentElement.scrollWidth, scrollHeight: document.documentElement.scrollHeight }));
    assert.ok(geometry.scrollWidth <= geometry.width && geometry.scrollHeight <= geometry.height + 2, JSON.stringify(geometry));
  };
  await refresh();
  assert.match(await page.locator(".pw-body-only-guidance").innerText(), /본문 전용 초안.*수집 범위 확인/);
  assert.doesNotMatch(await page.locator(".pw-body-only-guidance").innerText(), /HTTP 정보 미수집과 본문 추출 실패는 구분/);
  assert.equal(await raw.textContent(), plain);
  assert.equal(await bodyValue.textContent(), plain, "Plain text must not be wrapped in JSON quotes or escaped backslashes");
  assert.equal(await raw.locator("script,img").count(), 0, "Payload must be text, never interpreted HTML");
  assert.equal(await bodyValue.locator("script,img").count(), 0, "Extracted text must never be interpreted HTML either");
  assert.equal(await page.evaluate(() => window.BODY_TEXT_EXECUTED), undefined);
  assert.equal(await raw.locator(".pw-excluded-source").count(), 0, "Literal /@/ is not a confirmed separator");
  assert.equal(await raw.locator("mark").textContent(), plain, "Whole-body verified span must preserve emoji, Korean, and newlines");
  const fieldTable = page.locator(".pw-normalized-fields");
  assert.doesNotMatch(await fieldTable.innerText(), /수집 대상 아님 확인/, "A proposed body-only scope must not claim human confirmation");
  await page.getByRole("button", { name: "헤더", exact: true }).click();
  await page.getByRole("button", { name: "원문과 대조해 확인", exact: true }).click();
  assert.equal(await page.getByRole("combobox", { name: "기대값 상태", exact: true }).locator('option[value="uncollected"]').count(), 0, "Not-collected confirmation must remain unavailable before scope confirmation");
  await page.locator(".pw-field-expectation-editor").getByRole("button", { name: "취소", exact: true }).click();

  // Change only the synthetic server response to the separately confirmed
  // state. No UI click silently confirms scope or saves a human expectation.
  await page.evaluate(() => {
    const session = fixture.workbench.session;
    for (const group of session.groups) group.format_confirmation.scope = true;
    for (const item of session.cases) {
      const diagnostic = item.rule_diagnostics[0];
      diagnostic.format_confirmation.scope = true; diagnostic.confirmation_required = []; diagnostic.runtime_eligible = true;
      for (const key of ["method", "uri", "protocol", "headers", "query", "request_target"]) diagnostic.parsed.normalization.field_states[key] = "not_collected";
      item.candidate = { ...diagnostic.parsed, capture_selection: { status: "matched", rule_id: diagnostic.rule_id } };
      item.selected_rule_id = diagnostic.rule_id;
      item.field_states = Object.fromEntries(["method", "uri", "protocol", "headers", "query", "body"].map(key => [key, key === "body" ? "extracted" : "uncollected"]));
    }
    session.revision++;
  });
  await refresh();
  await page.getByRole("combobox", { name: "로그 목록 페이지", exact: true }).selectOption("00000652-1111-4111-8111-111111111111");
  await page.getByRole("button", { name: "본문", exact: true }).click();
  assert.match(await page.locator(".pw-body-only-guidance").innerText(), /텍스트와 multipart 본문도 그대로.*HTTP 정보 미수집과 본문 추출 실패는 구분/);
  assert.equal(await raw.textContent(), multipart);
  assert.equal(await bodyValue.textContent(), multipart, "Multipart part headers and boundary text belong to the body");
  assert.equal(await raw.locator("mark").textContent(), multipart);
  assert.equal(await fieldTable.locator("tbody tr").filter({ has: page.getByRole("button", { name: "헤더", exact: true }) }).getByRole("cell").first().innerText(), "", "Inner multipart Content-Disposition must not become an HTTP header");
  assert.equal(await raw.locator(".pw-excluded-source").count(), 0);
  assert.doesNotMatch(await raw.textContent(), new RegExp(boundary + "--"), "This synthetic sample intentionally has no closing multipart boundary");
  for (const label of ["메서드", "요청 경로", "HTTP 버전", "헤더", "쿼리"]) {
    const row = fieldTable.locator("tbody tr").filter({ has: page.getByRole("button", { name: label, exact: true }) });
    assert.match(await row.innerText(), /수집 대상 아님 확인/);
    assert.doesNotMatch(await row.getByRole("cell").first().innerText(), /(?:POST|HTTP\/1|Content-Disposition)/);
  }
  assert.equal(await raw.evaluate(node => node.scrollHeight > node.clientHeight), true);
  assert.equal(await bodyValue.evaluate(node => node.scrollHeight > node.clientHeight), true);
  await raw.evaluate(node => { node.scrollTop = 0; }); await bodyValue.evaluate(node => { node.scrollTop = 0; });
  await page.getByRole("searchbox", { name: "원문 검색", exact: true }).first().fill("한글😀 원문 /@/ 내부 값");
  assert.equal(await raw.locator(".pw-source-search-match").textContent(), "한글😀 원문 /@/ 내부 값");
  await page.waitForFunction(() => document.querySelector('pre[aria-label="선택한 payload 원문"]').scrollTop > 0);
  assert.equal(await bodyValue.evaluate(node => node.scrollTop), 0, "Source search must not scroll extraction");
  assert.equal(await page.evaluate(() => scrollY), 0);
  const rawPosition = await raw.evaluate(node => node.scrollTop);
  await bodyValue.focus(); await bodyValue.press("Control+End");
  await page.waitForFunction(() => { const node = document.querySelector('pre[aria-label="본문 추출값"]'); return node.scrollTop + node.clientHeight >= node.scrollHeight - 2; });
  assert.equal(await raw.evaluate(node => node.scrollTop), rawPosition, "Keyboard extraction scrolling must not move the source pane");
  await page.getByRole("searchbox", { name: "원문 검색", exact: true }).first().fill("");
  await page.getByRole("button", { name: "본문", exact: true }).click();
  await bodyValue.evaluate(node => { node.scrollTop = 0; });
  await snap("multipart-body-Light-KR-1600");
  await page.setViewportSize({ width: 1366, height: 768 });
  await snap("multipart-body-Light-KR-1366");
  await page.getByRole("button", { name: "원문과 대조해 확인", exact: true }).click();
  const editor = page.locator(".pw-field-expectation-editor");
  await editor.getByRole("button", { name: "추출값으로 초안 채우기", exact: true }).click();
  const expectedBody = editor.getByRole("textbox", { name: "기대 추출값", exact: true });
  // HTML textarea value exposes LF-normalized line endings by specification;
  // the immutable source and extraction <pre> values above remain exact CRLF.
  assert.equal(await expectedBody.inputValue(), multipart.replace(/\r\n/g, "\n"), "A body-only draft must retain all text without JSON stringification");
  assert.equal(await editor.getByRole("combobox", { name: "기대값 상태", exact: true }).inputValue(), "unknown", "Copying a body must not approve its expected extraction");
  assert.equal(await expectedBody.evaluate(node => node.scrollHeight > node.clientHeight && ["auto", "scroll"].includes(getComputedStyle(node).overflowY)), true);
  const editingGeometry = await editor.evaluate(node => ({ top: node.getBoundingClientRect().top, bottom: node.getBoundingClientRect().bottom, paneBottom: node.closest(".pw-v2-fields").getBoundingClientRect().bottom, footerTop: document.querySelector(".pw-workspace-footer").getBoundingClientRect().top, textareaBottom: node.querySelector("textarea").getBoundingClientRect().bottom, noteTop: node.querySelector(".pw-inline-note").getBoundingClientRect().top, noteBottom: node.querySelector(".pw-inline-note").getBoundingClientRect().bottom, actionsTop: node.querySelector(".parser-actions").getBoundingClientRect().top }));
  assert.ok(editingGeometry.bottom <= editingGeometry.paneBottom + 1 && editingGeometry.bottom <= editingGeometry.footerTop, `Long expected-body editing must remain inside its pane above the footer: ${JSON.stringify(editingGeometry)}`);
  assert.ok(editingGeometry.textareaBottom <= editingGeometry.noteTop + 1 && editingGeometry.noteBottom <= editingGeometry.actionsTop + 1, `Expected-value text, guidance, and buttons must not overlap: ${JSON.stringify(editingGeometry)}`);
  await snap("multipart-body-expectation-Light-KR-1366");
  await editor.getByRole("button", { name: "취소", exact: true }).click();
  await page.setViewportSize({ width: 1600, height: 1050 });
  await page.getByRole("combobox", { name: "로그 목록 페이지", exact: true }).selectOption("00000651-1111-4111-8111-111111111111");
  await snap("plain-body-Light-KR-1600");
  for (const theme of ["SK", "Light", "Dark"]) {
    await page.getByRole("button", { name: /^(테마|Theme)$/ }).click(); await page.getByRole("button", { name: theme, exact: true }).click();
    for (const locale of ["KR", "EN"]) {
      await page.getByRole("button", { name: locale, exact: true }).click();
      const visibleRaw = page.locator('.pw-focus-review .pw-v2-raw pre');
      assert.equal(await visibleRaw.textContent(), plain);
      await snap(`plain-body-${theme}-${locale}-1600`);
    }
  }
  assert.deepEqual(errors, []); assert.deepEqual(network, []);
  assert.equal(await page.evaluate(() => fixture.workbench.writes.some(call => /discover|generate|expectations|validate|save-candidate|activate|promote/.test(call.path))), false, "Inspection must not start a model or mutate expectations, candidates, or Production");
  console.log(JSON.stringify({ output, screenshots, errors, externalTraffic: network.length, checks: "actual App/CSS; plain text and multipart body-only payload; scope-specific guidance; no JSON stringification; exact Unicode verified spans; literal /@/ and HTML; inner part headers remain body; unknown draft versus explicit collection confirmation; full text; independent native scrolling and keyboard; long expectation draft containment without autoapproval; 1600/1366; SK/Light/Dark; KR/EN; no model or promotion actions" }));
} catch (error) {
  await page?.screenshot({ path: join(output, "failure.png"), fullPage: true });
  console.error(JSON.stringify({ output, failureScreenshot: join(output, "failure.png") }));
  throw error;
} finally { await browser.close(); }
