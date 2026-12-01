// Actual Vite production UI, synthetic histories, no service/model/API writes.
import assert from "node:assert/strict";
import { existsSync, readdirSync, mkdtempSync, readFileSync, writeFileSync } from "node:fs";
import { homedir, tmpdir } from "node:os";
import { join, extname } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";
import { build } from "vite";
import { parserWorkbenchV2Fixture } from "./parser-workbench-v2-fixture.mjs";

const root = fileURLToPath(new URL("..", import.meta.url));
const targeted = process.argv.includes("--targeted");
const output = mkdtempSync(join(tmpdir(), "waf-parser-generation-records-")), assets = join(output, "production");
const offlineApi = parserWorkbenchV2Fixture() + `
{
const historyScenario=new URL(location.href).searchParams.get('history')||'recognition_after_all';
const copy=value=>JSON.parse(JSON.stringify(value));
const baseRule={...v2Rule('http_request'),schema_version:'parser-rule-proposal-v3'};
const allRule={...copy(baseRule),match:{all:[{kind:'starts_with',value:'GET '},{kind:'starts_with',value:'POST '}]}};
const anyRule={...copy(baseRule),match:{any:[{kind:'starts_with',value:'GET '},{kind:'starts_with',value:'POST '}]}};
const goodRule={...copy(anyRule),framing:{kind:'capture_layout',line_separator:String.raw\x60\\r\\n\x60,terminal_marker:null}};
const reject={attempt:1,stage:'rule_validation',code:'parser_match_conditions_contradictory',proposal:copy(allRule),
 issues:[{field:'match.all',type:'parser_match_conditions_contradictory'}],failed_sample_ids:[]};
const inspectedFailure={attempt:2,stage:'authoring',code:'parser_workbench_authoring_failed',proposal:copy(anyRule),
 issues:[{field:'recognition',type:'parser_request_not_qualified'}],failed_sample_ids:[id(651),id(654)]};
let attempts=[reject,inspectedFailure],current=copy(anyRule),success=false;
if(historyScenario==='rejected_after_inspection')attempts=[{...copy(inspectedFailure),attempt:1},{...copy(reject),attempt:2}];
if(historyScenario==='success_after_errors'){
 success=true;current=copy(goodRule);attempts=[reject,inspectedFailure,{attempt:3,stage:'authoring',code:'ok',proposal:copy(goodRule),failed_sample_ids:[]}];
}
if(historyScenario==='model_vs_server')attempts=[reject,{...copy(inspectedFailure),model_proposal:copy(goodRule),
 server_preserved_fields:['extract','capture','content_scope','framing']}];
const cases=['GET','POST','GET'].map((method,index)=>({case_id:[id(651),id(654),id(657)][index],case_name:'Synthetic record '+(index+1),
 role:index===2?'holdout':'authoring',waf_vendor:'SyntheticVendor',internal_only:true,
 raw_payload:method+' /synthetic/record HTTP/1.1'+String.raw\x60\\r\\n\x60+'Host: fixture.invalid'+String.raw\x60\\r\\n\\r\\n\x60+'Synthetic body',
 baseline:{parse_status:'failed',method:null,uri:null,protocol:null,body:null,headers:{},query:[]}}));
const group={group_id:'http',rule_id:'http',name:'Synthetic current draft',waf_vendor:'SyntheticVendor',case_ids:[id(651),id(654)],
 content_scope:'http_request',framing:current.framing,format_confirmation:{scope:false,framing:false},rule:current,generation_status:success?'generated':'failed'};
const repair={policy:{version:'parser-match-repair-v1'},previous_rule_hash:'synthetic-old-rule',case_ids:group.case_ids,
 context:{schema_version:'parser-match-repair-v1',code:'parser_match_conditions_contradictory',allowed_change:'match',
  conflicting_condition_indexes:[[0,1]],preserved_fields:{extract:allRule.extract,capture:allRule.capture,content_scope:allRule.content_scope,framing:allRule.framing}},
 context_hash:'synthetic-old-plan'};
const groupRecord={group_id:'http',status:success?'generated':'failed',stop_reason:success?'completed':'shared_repair_budget_exhausted',
 calls:attempts.map(a=>a.attempt),attempts:copy(attempts),_match_repair_plan:repair};
if(!success)groupRecord._feedback={code:attempts.at(-1).code,stage:attempts.at(-1).stage,previous_rule:attempts.at(-1).proposal};
v2Cases.splice(0,v2Cases.length,...cases);
wb.session={id:id(640),name:'Synthetic generation history',workbench_version:2,status:success?'generated':'groups_confirmed',revision:9,
 normalization_contract:v2Contract,source_summary:{selected_count:3,source_total:3},split_summary:{authoring_count:2,holdout_count:1},
 cases,groups:[group],groups_confirmed:true,selected_group_ids:null,unclassified_case_ids:[],expectations:[],validation_summary:null,
 candidate_version_id:null,rules_locked:false,jobs:[],group_attempts:[groupRecord]};
for(const c of cases.filter(c=>c.role==='authoring')){
 const method=c.raw_payload.startsWith('POST ')?'POST':'GET',start=method.length+1,target='/synthetic/record';
 const parsed={parse_status:'partial',method,uri:target,protocol:success?'HTTP/1.1':null,headers:success?{Host:['fixture.invalid']}:{},query:[],body:success?'Synthetic body':'',
  warnings:success?['capture_extracted_not_wire_format']:['request_protocol_not_recognized','headers_terminator_missing','escaped_line_endings_not_decoded'],
  raw_source_spans:{method:[[0,method.length]],request_target:[[start,start+target.length]],path:[[start,start+target.length]]}};
 c.candidate=copy(c.baseline);c.proposed_rule_ids=['http'];c.selected_rule_id=null;c.group_ids=[];c.valid_source_spans=true;
 c.rule_diagnostics=[{rule_id:'http',content_scope:'http_request',format_confirmation:group.format_confirmation,confirmation_required:success?['framing']:[],
  match:{status:'matched',code:'ok'},extraction:{status:'success',code:'ok',source_spans:[[0,c.raw_payload.length]],excluded_spans:[]},
  recognition:{status:success?'qualified':'failed',code:success?'parser_rule_qualified':'parser_request_not_qualified'},source:{valid:true},runtime_eligible:false,parsed}];
 c.field_states={method:'unknown',uri:'unknown',protocol:'unknown',headers:'unknown',query:'unknown',body:'unknown'};
}
wb.session.preview={authoring_only:true,items:cases.filter(c=>c.role==='authoring').map(c=>({case_id:c.case_id,candidate:c.candidate,
 rule_diagnostics:c.rule_diagnostics,proposed_rule_ids:c.proposed_rule_ids,selected_rule_id:null,field_states:c.field_states,valid_source_spans:true}))};
if(historyScenario==='jobs')wb.session.jobs=[{id:id(690),kind:'rule_generation',status:'failed',created_at:'2026-11-30T12:00:00Z',
 error_code:'parser_workbench_authoring_failed',summary:{diagnostics:{last_error_code:'parser_match_conditions_contradictory',last_error_stage:'rule_validation',attempt_count:2,
  attempts:[{attempt:1,stage:'rule_validation',code:'parser_match_conditions_contradictory',proposal:{private_field:'DO_NOT_RENDER_RAW'}},
   {attempt:2,stage:'authoring',code:'parser_workbench_authoring_failed',provider_text:'DO_NOT_RENDER_RAW',issues:[{field:'match.any',type:'parser_rule_not_matched'}]}]}}}];
window.expectedHistoryScenario=historyScenario;
}
`;

await build({ root, configFile: join(root, "vite.config.js"), logLevel: "error",
  plugins: [{ name: "offline-generation-records-api", enforce: "pre", load(id) { if (id === join(root, "src/api.js")) return offlineApi; } }],
  build: { outDir: assets, emptyOutDir: true, reportCompressedSize: false } });
const archive = join(homedir(), ".cache/uv/archive-v0");
const driver = process.env.PLAYWRIGHT_MODULE || readdirSync(archive).map(name => join(archive, name, "playwright/driver/package/index.mjs")).find(existsSync);
assert.ok(driver, "Use installed Playwright without downloading");
const { chromium } = await import(pathToFileURL(driver).href);
const browser = await chromium.launch({ executablePath: process.env.CHROMIUM_PATH || join(homedir(), ".cache/ms-playwright/chromium-1208/chrome-linux64/chrome"), headless: true, args: ["--no-sandbox"] });
const report = { output, screenshots: [], cases: [], errors: [], external: [] };
const mime = { ".html": "text/html", ".js": "application/javascript", ".css": "text/css", ".woff2": "font/woff2" };
const save = () => writeFileSync(join(output, "report.json"), JSON.stringify(report, null, 2));
try {
  const runs = targeted ? [{ scenario: "jobs", locale: "ko" }, { scenario: "jobs", locale: "en" },
    { scenario: "model_vs_server", locale: "ko", viewport: { width: 853, height: 480 } }]
    : ["recognition_after_all", "rejected_after_inspection", "success_after_errors", "model_vs_server"].flatMap(scenario => ["ko", "en"].map(locale => ({ scenario, locale })));
  for (const { scenario, locale, viewport = { width: 1536, height: 864 } } of runs) {
    const context = await browser.newContext({ viewport, reducedMotion: "reduce" }), page = await context.newPage();
    const name = `${scenario}-${locale}-${viewport.width}x${viewport.height}`; page.setDefaultTimeout(10000);
    page.on("pageerror", error => report.errors.push({ name, message: error.message }));
    await page.route("**/*", route => {
      const url = new URL(route.request().url());
      if (url.origin !== "https://fixture.invalid") { report.external.push(url.origin); return route.abort(); }
      const file = url.pathname === "/" ? join(assets, "index.html") : join(assets, url.pathname.slice(1));
      if (!file.startsWith(assets + "/") || !existsSync(file)) { report.external.push(url.pathname); return route.abort(); }
      return route.fulfill({ contentType: mime[extname(file)] || "application/octet-stream", body: readFileSync(file) });
    });
    await page.addInitScript(locale => { localStorage.setItem("waf-console-theme", "light"); localStorage.setItem("waf-console-locale", locale); }, locale);
    try {
      await page.goto(`https://fixture.invalid/?history=${scenario}#configure/parsers/sessions/00000640-1111-4111-8111-111111111111/formats`);
      await page.locator(".pw-focus-review").waitFor();
      const before = await page.evaluate(() => JSON.stringify(fixture.workbench.session.group_attempts));
      assert.equal(await page.locator("dialog[open]").count(), 0);
      if (scenario === "success_after_errors") assert.equal(await page.locator(".pw-task-generation-detail").count(), 0, "Retained prior errors do not turn success into current failure");
      await page.locator(".pw-work-menu > summary").click();
      await page.getByRole("button", { name: scenario === "jobs" ? locale === "en" ? "Job history" : "작업 이력"
        : locale === "en" ? "Technical record for this log" : "현재 로그 기술 기록", exact: true }).click();
      const modal = page.getByRole("dialog", { name: scenario === "jobs" ? locale === "en" ? "Parser authoring jobs" : "파서 생성 작업 이력"
        : locale === "en" ? "Technical record" : "기술 기록", exact: true }); await modal.waitFor();
      assert.equal(await page.locator("dialog[open]").count(), 1, "Record separation does not introduce another modal");
      if (scenario === "jobs") {
        await modal.getByRole("button", { name: locale === "en" ? "Rule generation" : "규칙 생성", exact: true }).click();
        assert.equal(await page.locator("dialog[open]").count(), 1, "Opening compact job details does not nest dialogs");
        const wording = await modal.innerText();
        assert.match(wording, locale === "en" ? /Latest attempt code.*parser_workbench_authoring_failed/ : /마지막 시도 코드.*parser_workbench_authoring_failed/);
        assert.ok(wording.includes(locale === "en" ? "last failure and can differ from the latest attempt" : "마지막 실패 기록으로 최신 시도와 다를 수"));
        const inspector = modal.locator(".parser-json-inspector .text-inspector");
        await inspector.getByRole("button", { name: "JSON", exact: true }).click();
        assert.ok(await inspector.locator("pre .json-string").count());
        await inspector.getByRole("button", { name: "원문", exact: true }).click();
        const record = JSON.parse(await inspector.locator("pre.inspector-content").textContent());
        assert.equal(record.latest_generation_attempt.record.code, "parser_workbench_authoring_failed");
        assert.equal(record.job_record_state.last_error_code, "parser_match_conditions_contradictory");
        assert.equal(record.previous_generation_attempts.length, 1);
        assert.ok(!JSON.stringify(record).includes("DO_NOT_RENDER_RAW"), "Job records retain fixed safe diagnostics only");
        await inspector.getByRole("button", { name: "트리", exact: true }).click();
        const screenshot = join(output, `${name}.png`); await page.screenshot({ path: screenshot, fullPage: true, animations: "disabled" }); report.screenshots.push(screenshot);
        await page.keyboard.press("Escape"); await modal.waitFor({ state: "hidden" });
        assert.equal(await page.locator("dialog[open]").count(), 0);
        assert.equal(await page.evaluate(() => JSON.stringify(fixture.workbench.session.group_attempts)), before);
        assert.equal(await page.evaluate(() => fixture.workbench.writes.length), 0);
        report.cases.push({ name, status: "passed", screenshot }); save(); console.log(JSON.stringify({ name, status: "passed", screenshot }));
        continue;
      }
      const wording = await modal.innerText();
      for (const text of locale === "en" ? ["Displayed draft", "Rule used for the last log check", "Latest generation attempt", "historical records"]
        : ["표시된 초안", "마지막 로그 검사에 사용한 규칙", "최신 생성 시도", "별도 이력"]) assert.ok(wording.includes(text), `Origin explanation is present: ${text}`);
      if (scenario === "rejected_after_inspection") assert.match(wording, locale === "en" ? /does not establish that new log checks ran/ : /새 로그 검사가 수행됐다고 보지 않습니다/);
      if (scenario === "success_after_errors") assert.match(wording, locale === "en" ? /Record 3 \/ Completed/ : /기록 3 \/ 완료/);
      if (scenario === "model_vs_server") assert.ok(wording.includes("model_proposal") && wording.includes("server_preserved_fields"));
      const inspector = modal.locator(".parser-json-inspector .text-inspector");
      await inspector.getByRole("button", { name: "트리", exact: true }).click();
      assert.ok(await inspector.locator(".json-tree:visible").count());
      if (viewport.height < 600) {
        const close = modal.locator(".ux-dialog-head button");
        await close.scrollIntoViewIfNeeded();
        assert.ok(await close.isVisible(), "Small-screen technical dialog close remains reachable");
        assert.equal(await close.evaluate(element => { const r = element.getBoundingClientRect(); return element.contains(document.elementFromPoint(r.x + r.width / 2, r.y + r.height / 2)); }), true);
        await inspector.getByRole("button", { name: "JSON", exact: true }).scrollIntoViewIfNeeded();
      }
      await inspector.getByRole("button", { name: "JSON", exact: true }).click();
      assert.ok(await inspector.locator("pre .json-string").count());
      const search = inspector.getByRole("searchbox"); await search.fill("parser_match_conditions_contradictory");
      assert.ok(await inspector.locator("pre mark").count(), "Historical errors remain searchable"); await search.fill("");
      await inspector.getByRole("button", { name: "원문", exact: true }).click();
      const record = JSON.parse(await inspector.locator("pre.inspector-content").textContent());
      for (const key of ["proposed_rule", "last_log_inspection", "latest_generation_attempt", "previous_generation_attempts", "repair_and_recovery_records", "group_record_state"]) assert.ok(Object.hasOwn(record, key), key);
      assert.ok(record.repair_and_recovery_records._match_repair_plan.context.code === "parser_match_conditions_contradictory");
      assert.ok(record.previous_generation_attempts.some(row => row.record.code !== "ok"));
      assert.ok(!Object.hasOwn(record.group_record_state, "_match_repair_plan"));
      const latest = record.latest_generation_attempt.record;
      const inspectedPointer = record.last_log_inspection.proposal_pointer;
      assert.ok(typeof inspectedPointer === "string" && inspectedPointer.startsWith("/"));
      const inspectedRule = inspectedPointer.split("/").slice(1).reduce((value, token) =>
        value?.[token.replaceAll("~1", "/").replaceAll("~0", "~")], record);
      assert.ok(inspectedRule, "The last-log-inspection reference resolves to a preserved proposal");
      if (scenario === "rejected_after_inspection") {
        assert.equal(latest.stage, "rule_validation"); assert.ok(latest.proposal.match.all);
        assert.equal(record.last_log_inspection.record_index, 1); assert.ok(inspectedRule.match.any);
        assert.equal(inspectedPointer, "/previous_generation_attempts/0/record/proposal");
        assert.ok(record.proposed_rule.match.any, "The rejected latest ALL rule is not shown as the stored draft");
      } else if (scenario === "success_after_errors") {
        assert.equal(latest.code, "ok"); assert.equal(record.last_log_inspection.code, "ok");
        assert.equal(record.previous_generation_attempts.length, 2);
      } else {
        assert.equal(latest.stage, "authoring"); assert.equal(latest.code, "parser_workbench_authoring_failed");
        assert.ok(latest.proposal.match.any); assert.equal(record.last_log_inspection.code, latest.code);
      }
      if (scenario === "model_vs_server") {
        assert.equal(latest.model_proposal.framing.kind, "capture_layout"); assert.equal(latest.proposal.framing.kind, "none");
        assert.equal(record.proposed_rule.framing.kind, "none"); assert.ok(latest.server_preserved_fields.includes("framing"));
      }
      await inspector.getByRole("button", { name: "트리", exact: true }).click();
      const screenshot = join(output, `${name}.png`); await page.screenshot({ path: screenshot, fullPage: true, animations: "disabled" }); report.screenshots.push(screenshot);
      await page.keyboard.press("Escape"); await modal.waitFor({ state: "hidden" });
      assert.equal(await page.locator("dialog[open]").count(), 0);
      assert.equal(await page.evaluate(() => JSON.stringify(fixture.workbench.session.group_attempts)), before, "Viewing never rewrites history");
      assert.equal(await page.evaluate(() => fixture.workbench.writes.length), 0, "No public or admin API writes occur while viewing records");
      assert.equal(await page.evaluate(() => fixture.workbench.session.expectations.length), 0);
      assert.equal(await page.evaluate(() => fixture.workbench.session.rules_locked), false);
      report.cases.push({ name, status: "passed", screenshot }); save(); console.log(JSON.stringify({ name, status: "passed", screenshot }));
    } catch (error) {
      report.cases.push({ name, status: "failed", message: error.message }); save();
      try { await page.screenshot({ path: join(output, `${name}-failed.png`), fullPage: true }); } catch { /* Keep the original failure. */ }
      throw error;
    } finally { await context.close(); }
  }
  assert.deepEqual(report.errors, []); assert.deepEqual(report.external, []); save();
  console.log(JSON.stringify({ output, cases: report.cases.length, screenshots: report.screenshots, errors: 0, externalTraffic: 0 }));
} finally { await browser.close(); }
