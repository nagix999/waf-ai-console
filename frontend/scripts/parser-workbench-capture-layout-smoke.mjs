// Actual App/CSS, synthetic preview records only. This does not execute a
// parser, qualify a rule, call a model, contact a service, or mutate Production.
import assert from "node:assert/strict";
import { existsSync, readdirSync, mkdtempSync } from "node:fs";
import { homedir, tmpdir } from "node:os";
import { join } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";
import { build } from "esbuild";
import { parserWorkbenchV2Fixture } from "./parser-workbench-v2-fixture.mjs";

const output = mkdtempSync(join(tmpdir(), "waf-parser-capture-layout-"));
const separator = "#015#012", terminal = "/@/";
const body = '본문 시작 😀 /@/ 실제 값, 본문 안의 #015#012도 그대로\n<script>window.CAPTURE_LAYOUT_EXECUTED = true</script>\n<img src="https://external.invalid/body" onerror="window.CAPTURE_LAYOUT_EXECUTED = true">\n' + "분석할 텍스트😀 ".repeat(850) + "END_OF_BODY";
const prefix = `POST /upload?q=1&q=2 HTTP/1.1${separator}Host: example.invalid${separator}Content-Type: text/plain${separator}X-Padding: ${"긴 헤더😀 ".repeat(550)}${separator}${separator}`;
const populatedRaw = prefix + body + terminal;
const emptyRaw = `GET /health HTTP/1.1${separator}Host: example.invalid${separator}${separator}${terminal}`;
const bundle = await build({
  stdin: { contents: `import {createRoot} from 'react-dom/client';import App from './App.jsx';import './styles.css';import './console.css';import './lifecycle.css';import './r3.css';import './workspacePolish.css';createRoot(document.getElementById('root')).render(<App/>);`, loader: "jsx", resolveDir: fileURLToPath(new URL("../src", import.meta.url)) },
  plugins: [{ name: "offline-api", setup(builder) { builder.onLoad({ filter: /\/api\.js$/ }, () => ({ contents: parserWorkbenchV2Fixture(), loader: "js" })); } }],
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

  await page.evaluate(({ populatedRaw, emptyRaw, body, prefix, separator, terminal }) => {
    const session = fixture.workbench.session;
    const rows = [{ id: "layout-populated", caseId: "00000651-1111-4111-8111-111111111111", name: "표기 줄바꿈과 끝 표시", raw: populatedRaw, body, prefix, method: "POST", path: "/upload", target: "/upload?q=1&q=2" }, { id: "layout-empty", caseId: "00000652-1111-4111-8111-111111111111", name: "본문이 빈 HTTP 요청", raw: emptyRaw, body: "", prefix: emptyRaw.slice(0, -terminal.length), method: "GET", path: "/health", target: "/health" }];
    const pointLength = value => Array.from(value).length;
    function sourceSpan(raw, start, end) { return [pointLength(raw.slice(0, start)), pointLength(raw.slice(0, end))]; }
    session.engine_version = "vendor-payload-v4";
    session.groups = rows.map(row => ({ group_id: row.id, rule_id: row.id, name: row.name, waf_vendor: "Vendor A", case_ids: [row.caseId], generation_status: "generated", format_confirmation: { scope: false, framing: false }, rule: { schema_version: "parser-rule-proposal-v3", name: row.name, content_scope: "http_request", framing: { kind: "capture_layout", line_separator: separator, terminal_marker: terminal }, match: { all: [{ kind: "starts_with", value: row.method + " " }] }, extract: { kind: "raw_payload" }, capture: { line_endings: "actual", request_line_whitespace: "strict", skip_leading_blank_lines: false }, reason_ko: "확인한 표기 줄바꿈과 마지막 끝 표시를 본문 값과 구분합니다.", limitations_ko: "이 제안은 수집 형식 확인 전에는 실제 규칙으로 선택하지 않습니다." } }));
    session.baseline_rules = [{ rule_id: "legacy-rule", name: "기존 HTTP 규칙", schema_version: "parser-rule-proposal-v2", content_scope: "http_request", framing: { kind: "none" } }];
    session.cases = rows.map(row => {
      const headers = { Host: ["example.invalid"], ...(row.body ? { "Content-Type": ["text/plain"], "X-Padding": ["긴 헤더😀 ".repeat(550)] } : {}) };
      const bodyStart = pointLength(row.prefix), bodyEnd = bodyStart + pointLength(row.body);
      const methodSpan = [0, pointLength(row.method)], targetStart = row.method.length + 1, targetSpan = sourceSpan(row.raw, targetStart, targetStart + row.target.length);
      const pathSpan = [targetSpan[0], targetSpan[0] + pointLength(row.path)], protocolIndex = row.raw.indexOf("HTTP/1.1");
      const headerStart = row.raw.indexOf("Host:"), headerEnd = row.raw.indexOf(separator + separator);
      const rawSpans = { method: [methodSpan], path: [pathSpan], request_target: [targetSpan], protocol: [sourceSpan(row.raw, protocolIndex, protocolIndex + 8)], headers: [sourceSpan(row.raw, headerStart, headerEnd)], body: [[bodyStart, bodyEnd]] };
      const fieldStates = Object.fromEntries(["method", "uri", "protocol", "headers", "query", "body"].map(key => [key, key === "body" && row.body === "" ? "absent" : "extracted"]));
      const parsed = { parse_status: "success", method: row.method, uri: row.path, protocol: "HTTP/1.1", headers, query: row.body ? [{ name: "q", value: "1" }, { name: "q", value: "2" }] : [], body: row.body, raw_source_spans: rawSpans, normalization: { content_scope: "http_request", scope_confirmed: false, field_states: { ...fieldStates, request_target: "extracted" } } };
      const baseline = { parse_status: "partial", method: row.method, uri: row.path, protocol: null, headers: {}, query: [], body: null, raw_source_spans: { method: [methodSpan], path: [pathSpan], request_target: [targetSpan] }, capture_selection: { status: "matched", rule_id: "legacy-rule" } };
      const exclusions = [];
      let offset = 0;
      while ((offset = row.raw.indexOf(separator, offset)) >= 0 && offset < row.prefix.length) { exclusions.push(sourceSpan(row.raw, offset, offset + separator.length)); offset += separator.length; }
      exclusions.push([pointLength(row.raw) - pointLength(terminal), pointLength(row.raw)]);
      parsed.normalization.framing = { kind: "capture_layout", confirmed: false, excluded_spans: exclusions };
      const diagnostic = { rule_id: row.id, content_scope: "http_request", format_confirmation: { scope: false, framing: false }, confirmation_required: ["framing"], match: { status: "matched", code: "ok" }, extraction: { status: "success", code: "ok", source_spans: [[0, pointLength(row.raw)]], excluded_spans: exclusions }, recognition: { status: "qualified", code: "parser_rule_qualified" }, source: { valid: true }, runtime_eligible: false, parsed };
      return { case_id: row.caseId, case_name: row.name, waf_vendor: "Vendor A", role: "authoring", raw_payload: row.raw, baseline, candidate: baseline, proposed_rule_ids: [row.id], selected_rule_id: "legacy-rule", valid_source_spans: true, field_states: { method: "extracted", uri: "extracted", protocol: "unknown", headers: "unknown", query: "unknown", body: "unknown" }, comparisons: [], rule_diagnostics: [diagnostic, { rule_id: "legacy-rule", content_scope: "http_request", runtime_eligible: true, source: { valid: true }, parsed: baseline, extraction: { excluded_spans: [] } }] };
    });
    session.preview = null; session.expectations = []; session.selected_group_ids = rows.map(row => row.id); session.groups_confirmed = true; session.rules_locked = false; session.status = "generated"; session.validation_summary = null; session.group_attempts = []; session.unclassified_case_ids = []; session.revision++;
  }, { populatedRaw, emptyRaw, body, prefix, separator, terminal });
  await page.evaluate(() => { location.hash = `#configure/parsers/sessions/${fixture.workbench.session.id}/formats`; });
  const refresh = async () => { await page.getByRole("button", { name: /^(새로고침|Refresh)$/ }).click(); await page.waitForFunction(() => !document.querySelector('.pw-page-heading button[disabled]')); };
  const raw = () => page.locator(".pw-focus-review .pw-v2-raw pre");
  const extracted = () => page.locator(".pw-selected-field .pw-source-viewer pre");
  const notation = () => page.locator(".pw-v2-raw .pw-framing-summary");
  const snap = async name => {
    const path = join(output, `${name}.png`); await page.screenshot({ path, fullPage: true }); screenshots.push(path);
    const geometry = await page.evaluate(() => ({ width: innerWidth, height: innerHeight, scrollWidth: document.documentElement.scrollWidth, scrollHeight: document.documentElement.scrollHeight }));
    assert.ok(geometry.scrollWidth <= geometry.width && geometry.scrollHeight <= geometry.height + 2, JSON.stringify(geometry));
  };
  await refresh();
  assert.deepEqual(await notation().locator("code").allTextContents(), [JSON.stringify(separator), JSON.stringify(terminal)], "Both model-proposed tokens must be visible without opening technical JSON");
  assert.match(await notation().innerText(), /확인 전/);
  assert.equal(await raw().textContent(), populatedRaw, "Encoded separators and terminal marker must remain in immutable raw text");
  assert.equal(await extracted().textContent(), body, "Proposed body removes only server-confirmed framing, not literal body /@/");
  assert.equal(await raw().locator(".pw-excluded-source").count(), 0, "An unconfirmed framing draft must not visually claim source exclusions");
  assert.equal(await raw().locator("script,img").count(), 0); assert.equal(await extracted().locator("script,img").count(), 0);
  assert.equal(await page.evaluate(() => window.CAPTURE_LAYOUT_EXECUTED), undefined);
  assert.equal(await raw().locator("mark").textContent(), body, "Verified code-point links must locate Unicode body after a long encoded header");
  await page.getByRole("button", { name: "자동 선택으로 읽기", exact: true }).click();
  assert.equal(await raw().textContent(), populatedRaw);
  assert.notEqual(await extracted().textContent(), body, "The selected legacy result must remain distinguishable from a proposed draft");
  assert.equal(await raw().locator(".pw-excluded-source").count(), 0);
  assert.equal(await notation().count(), 0, "The selected legacy rule must not borrow the proposed rule's notation summary");
  await page.getByRole("button", { name: "만든 설정으로 읽기", exact: true }).click();
  await snap("capture-layout-unconfirmed-Light-KR-1600");

  // Only change the offline server fixture to an explicitly confirmed result.
  // No model action, automatic approval, expectation write, or promotion runs.
  await page.evaluate(() => {
    const session = fixture.workbench.session;
    for (const group of session.groups) group.format_confirmation = { scope: true, framing: true };
    for (const item of session.cases) {
      const diagnostic = item.rule_diagnostics[0]; diagnostic.format_confirmation = { scope: true, framing: true }; diagnostic.runtime_eligible = true; diagnostic.confirmation_required = []; diagnostic.parsed.normalization.scope_confirmed = true; diagnostic.parsed.normalization.framing.confirmed = true;
      item.selected_rule_id = diagnostic.rule_id; item.candidate = { ...diagnostic.parsed, capture_selection: { status: "matched", rule_id: diagnostic.rule_id } }; item.field_states = { method: "extracted", uri: "extracted", protocol: "extracted", headers: "extracted", query: "extracted", body: diagnostic.parsed.body === "" ? "absent" : "extracted" };
    }
    session.revision++;
  });
  await refresh();
  assert.match(await notation().innerText(), /확인됨/);
  assert.equal(await raw().textContent(), populatedRaw);
  assert.equal(await extracted().textContent(), body);
  const excluded = await raw().locator(".pw-excluded-source").allTextContents();
  assert.ok(excluded.includes(terminal) && excluded.includes(separator));
  assert.ok(excluded.every(value => value === separator || value === terminal || value === separator + separator), "Only verified separator and final marker spans may be excluded");
  assert.match(await extracted().textContent(), /본문 시작 😀 \/@\/ 실제 값/);
  assert.match(await extracted().textContent(), /본문 안의 #015#012도 그대로/, "A separator-shaped value inside the body must not be decoded or excluded");
  assert.ok(await raw().evaluate(node => node.scrollHeight > node.clientHeight));
  assert.ok(await extracted().evaluate(node => node.scrollHeight > node.clientHeight));
  await extracted().evaluate(node => { node.scrollTop = 0; });
  await page.getByRole("searchbox", { name: "원문 검색", exact: true }).first().fill("END_OF_BODY");
  assert.equal(await raw().locator(".pw-source-search-match").textContent(), "END_OF_BODY");
  assert.equal(await extracted().evaluate(node => node.scrollTop), 0);
  const sourcePosition = await raw().evaluate(node => node.scrollTop);
  await extracted().focus(); await extracted().press("Control+End");
  await page.waitForFunction(() => { const node = document.querySelector(".pw-selected-field .pw-source-viewer pre"); return node.scrollTop + node.clientHeight >= node.scrollHeight - 2; });
  assert.equal(await raw().evaluate(node => node.scrollTop), sourcePosition);
  assert.equal(await page.evaluate(() => scrollY), 0);
  await page.getByRole("searchbox", { name: "원문 검색", exact: true }).first().fill("");
  await page.getByRole("button", { name: "본문", exact: true }).click(); await extracted().evaluate(node => { node.scrollTop = 0; });

  for (const theme of ["SK", "Light", "Dark"]) {
    await page.getByRole("button", { name: /^(테마|Theme)$/ }).click(); await page.getByRole("button", { name: theme, exact: true }).click();
    for (const locale of ["KR", "EN"]) {
      await page.getByRole("button", { name: locale, exact: true }).click();
      for (const [width, height] of [[1600, 1050], [1366, 768]]) {
        await page.setViewportSize({ width, height });
        // A deliberate field selection repositions the source after wrapping
        // changes; ordinary viewport resize intentionally preserves scroll.
        await page.getByRole("button", { name: /^(본문|Body)$/, exact: true }).click();
        await extracted().evaluate(node => { node.scrollTop = 0; });
        assert.equal(await raw().textContent(), populatedRaw); assert.equal(await extracted().textContent(), body);
        await snap(`capture-layout-${theme}-${locale}-${width}`);
      }
    }
  }
  await page.getByRole("button", { name: "KR", exact: true }).click();
  await page.getByRole("button", { name: /^(테마|Theme)$/ }).click(); await page.getByRole("button", { name: "Light", exact: true }).click();
  await page.getByRole("combobox", { name: "로그 목록 페이지", exact: true }).selectOption("00000652-1111-4111-8111-111111111111");
  assert.equal(await raw().textContent(), emptyRaw);
  assert.equal(await extracted().textContent(), "수집된 본문 내용 없음", "An explicitly captured empty body must not look like a missing or failed value");
  assert.match(await page.locator(".pw-normalized-fields").innerText(), /수집된 본문 내용 없음/);
  await snap("capture-layout-empty-body-Light-KR-1366");
  await page.getByRole("button", { name: "원문과 대조해 확인", exact: true }).click();
  const editor = page.locator(".pw-field-expectation-editor");
  await editor.getByRole("button", { name: "추출값으로 초안 채우기", exact: true }).click();
  assert.equal(await editor.getByRole("textbox", { name: "기대 추출값", exact: true }).inputValue(), "", "The empty-body label is display text, never the copied expectation value");
  assert.equal(await editor.getByRole("combobox", { name: "기대값 상태", exact: true }).inputValue(), "unknown");
  await editor.getByRole("button", { name: "취소", exact: true }).click();
  await page.locator(".pw-v2-raw").getByRole("button", { name: "확대", exact: true }).click();
  const dialog = page.getByRole("dialog", { name: "원문과 추출값 확대", exact: true }); await dialog.waitFor();
  assert.equal(await dialog.locator('pre[aria-label="확대한 payload 원문"]').textContent(), emptyRaw);
  assert.equal(await dialog.locator('pre[aria-label="확대한 추출값"]').textContent(), "수집된 본문 내용 없음");
  await page.keyboard.press("Escape"); await dialog.waitFor({ state: "hidden" });
  await page.getByRole("button", { name: "파싱 설정", exact: true }).click();
  const formats = page.getByRole("dialog", { name: "파싱 설정", exact: true }); await formats.waitFor();
  await formats.getByRole("combobox", { name: "로그 그룹", exact: true }).selectOption("layout-populated");
  assert.deepEqual(await formats.locator(".pw-framing-summary code").allTextContents(), [JSON.stringify(separator), JSON.stringify(terminal)]);
  await formats.getByRole("button", { name: "고급 편집", exact: true }).click();
  await formats.getByRole("button", { name: "3. 수집 범위와 경계", exact: true }).click();
  const layout = formats.getByRole("combobox", { name: "수집 경계 처리", exact: true });
  const lineToken = () => formats.getByRole("textbox", { name: "줄/필드 구분 표기", exact: true });
  const terminalToken = () => formats.getByRole("textbox", { name: "끝 표시", exact: true });
  const apply = formats.getByRole("button", { name: "수정 초안 반영", exact: true });
  assert.equal(await layout.inputValue(), "capture_layout");
  assert.equal(await lineToken().inputValue(), separator); assert.equal(await terminalToken().inputValue(), terminal);
  await snap("capture-layout-editor-Light-KR-1366");
  await layout.selectOption("none"); await layout.selectOption("capture_layout");
  assert.equal(await lineToken().inputValue(), ""); assert.equal(await terminalToken().inputValue(), "", "Choosing a layout must not auto-insert /@/ as a universal delimiter");
  assert.equal(await apply.isDisabled(), true, "An empty layout must not be usable");
  await lineToken().fill(" "); await terminalToken().fill(terminal);
  assert.equal(await apply.isDisabled(), true, "A whitespace-only token is not a usable literal separator");
  await lineToken().fill(" " + separator);
  assert.equal(await apply.isDisabled(), false, "Whitespace around a nonblank literal token must remain an explicit valid value");
  assert.equal(await lineToken().inputValue(), " " + separator, "Do not silently trim an explicitly entered separator");
  await lineToken().fill(separator); assert.equal(await apply.isDisabled(), false);
  await formats.getByRole("combobox", { name: "수집된 내용", exact: true }).selectOption("body_only");
  assert.equal(await apply.isDisabled(), true, "A body-only format must not enable line/field token replacement");
  await lineToken().fill(""); assert.equal(await apply.isDisabled(), false, "A body-only format can explicitly keep only a terminal marker");
  await formats.locator(".pw-rule-editor").getByRole("button", { name: "취소", exact: true }).click();
  await page.keyboard.press("Escape"); await formats.waitFor({ state: "hidden" });
  assert.equal(await page.evaluate(() => fixture.workbench.session.groups[0].rule.content_scope), "http_request", "Canceling advanced edits must preserve the existing draft");
  assert.deepEqual(errors, []); assert.deepEqual(network, []);
  assert.equal(await page.evaluate(() => fixture.workbench.writes.some(call => /discover|generate|expectations|validate|save-candidate|activate|promote/.test(call.path))), false);
  console.log(JSON.stringify({ output, screenshots, errors, externalTraffic: network.length, checks: "actual App/CSS; capture_layout encoded #015#012 plus final /@/; v3 draft versus selected legacy preview; confirmation-gated notation summary and excluded spans; literal body /@/ and #015#012 unchanged; verified Unicode body jump; XSS escaped; independent native/keyboard scroll; empty captured HTTP body caption never copied as a value; layout editor without token autofill, exact whitespace preservation, body-only restrictions, and canceled-edit preservation; 1600/1366; SK/Light/Dark; KR/EN; no model, candidate, or Production writes" }));
} catch (error) {
  await page?.screenshot({ path: join(output, "failure.png"), fullPage: true });
  console.error(JSON.stringify({ output, failureScreenshot: join(output, "failure.png") }));
  throw error;
} finally { await browser.close(); }
