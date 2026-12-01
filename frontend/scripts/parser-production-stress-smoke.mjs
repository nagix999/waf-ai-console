// Production Vite entry, chunks and CSS. Only API transport is synthetic.
// No live service, model, database, external traffic or downloaded tooling.
import assert from "node:assert/strict";
import { existsSync, readdirSync, mkdtempSync, readFileSync, writeFileSync } from "node:fs";
import { homedir, tmpdir } from "node:os";
import { join, extname } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";
import { createHash } from "node:crypto";
import { build } from "vite";
import { parserWorkbenchV2Fixture } from "./parser-workbench-v2-fixture.mjs";

const root = fileURLToPath(new URL("..", import.meta.url));
const output = mkdtempSync(join(tmpdir(), "waf-parser-production-stress-"));
const reusedAssets = process.argv.find(value => value.startsWith("--reuse-build="))?.slice("--reuse-build=".length);
if (reusedAssets) assert.ok(reusedAssets.startsWith(join(tmpdir(), "waf-parser-production-stress-")) && existsSync(join(reusedAssets, "index.html")), "Reuse only a preceding temporary stress build");
const assets = reusedAssets || join(output, "production");
const offlineApi = parserWorkbenchV2Fixture({ partial: true })
  .replace("export async function request(path,options={})", "async function originalStressRequest(path,options={})") + `
const stressOptions=new URL(location.href).searchParams;
const stressMode=stressOptions.get('scenario')||'review';
const stressBytes=Math.min(262144,Math.max(1024,Number(stressOptions.get('bytes'))||1024));
const stressVendor='SyntheticVendor_'+'장비벤더_'.repeat(16);
const stressCases=[],stressGroups=[];
function stressBody(bytes,role,index){
 const value={message:'SYNTHETIC_'+(role==='holdout'?'HELDOUT_SECRET':'AUTHORING'),
  nested:{allowed:true,missing:null,count:index,list:Array.from({length:12},(_,j)=>({index:j,value:'Synthetic row '+j}))},padding:''};
 const length=Math.max(0,bytes-JSON.stringify(value).length),token='source /@/ preserved ';
 value.padding=token.repeat(Math.ceil(length/token.length)).slice(0,length);return JSON.stringify(value);
}
for(let i=0;i<20;i++){
 const gid='stress-'+String(i).padStart(2,'0'),bodyOnly=i%2===0,failed=[3,7,11,15,19].includes(i);
 const rule={...v2Rule(bodyOnly?'body_only':'http_request'),schema_version:'parser-rule-proposal-v3'};
 rule.name='수집 구조 '+i+' '+('공통 접두사와 헤더 경계 확인 '.repeat(6)).slice(0,95);
 if(failed)rule.match={all:[{kind:'starts_with',value:'GET '},{kind:'starts_with',value:'POST '}]};
 const members=[];
 for(let n=0;n<3;n++){
  const cid=id(1000+i*3+n),role=n===2?'holdout':'authoring';if(role==='authoring')members.push(cid);
  const target='/synthetic/resource/'+i+'?q=one&q=two';
  const bytes=i===0?stressBytes:1024;
  const raw=bodyOnly?stressBody(bytes,role,i)
   :'GET '+target+' HTTP/1.1\\r\\n'+Array.from({length:48},(_,j)=>'X-Synthetic-'+j+': '+('value-'+j+'-').repeat(12)).join('\\r\\n')+'\\r\\n\\r\\n';
  stressCases.push({case_id:cid,case_name:'합성 로그 '+i+'-'+n+' '+('긴 로그 이름 원문과 추출 결과 비교 '.repeat(8)).slice(0,145),role,waf_vendor:stressVendor,
   internal_only:true,raw_payload:raw,baseline:{parse_status:'failed',method:null,uri:null,body:null,headers:{},query:[]}});
 }
 stressGroups.push({group_id:gid,rule_id:gid,name:('로그 그룹 '+String(i+1).padStart(2,'0')+' '+('장비 표기와 복잡한 저장 구조 확인 '.repeat(8))).slice(0,120),
  waf_vendor:stressVendor,case_ids:members,content_scope:bodyOnly?'body_only':'http_request',framing:{kind:'none'},
  format_confirmation:{scope:true,framing:true},rule,generation_status:failed?'failed':'generated'});
}
v2Cases.splice(0,v2Cases.length,...stressCases);
wb.session={id:id(640),name:'운영 크기 파서 작업 '+('서로 다른 수집 구조와 실패 원인을 확인하는 작업 '.repeat(3)).slice(0,90),
 workbench_version:2,status:'groups_confirmed',revision:9,normalization_contract:v2Contract,
 source_summary:{dataset_version_id:id(621),dataset_version_name:'합성 운영 크기 입력',selected_count:60,source_total:60},
 split_summary:{authoring_count:40,holdout_count:20,family_count:60,internal_only_count:60},cases:stressCases,
 groups:stressGroups,groups_confirmed:true,selected_group_ids:null,unclassified_case_ids:[],expectations:[],validation_summary:null,
 candidate_version_id:null,rules_locked:false,jobs:[],group_attempts:stressGroups.filter(g=>g.generation_status==='failed').map((g,i)=>({
  group_id:g.group_id,status:'failed',attempts:[{attempt:i+1,stage:'rule_validation',code:'parser_match_conditions_contradictory',
   proposal:g.rule,failed_sample_ids:g.case_ids,issues:[{field:'match.all',type:'parser_match_conditions_contradictory'},
    {field:'recognition',type:'parser_request_not_qualified'},{field:'match',type:'parser_prefix_mismatch'}]}]}))};
v2Preview();
// Header/query collections use realistic object/list sizes rather than the
// small convenience values in the ordinary workflow fixture.
for(const c of wb.session.cases){
 if(!c.raw_payload.startsWith('GET '))continue;
 const headers=Object.fromEntries(Array.from({length:48},(_,j)=>['X-Synthetic-'+j,[('value-'+j+'-').repeat(12)]]));
 if(c.candidate)c.candidate.headers=headers;
 for(const diagnostic of c.rule_diagnostics||[])if(diagnostic.parsed)diagnostic.parsed.headers=headers;
}
if(stressMode==='progress'||stressMode==='iterative'){
 if(stressMode==='iterative'){wb.session.groups[0].format_confirmation.scope=false;v2Preview();}
 const rows=stressCases.filter(c=>c.role==='authoring').map((c,i)=>({case_id:c.case_id,status:i<30?i%4===0?'failed':'passed':'pending',
  match_status:i<30?i%4===0?'not_matched':'matched':'unknown',extraction_status:i<30?'success':'unknown',
  recognition_status:i<30?i%4===0?'failed':'qualified':'unknown',source_valid:i<30,
  match_code:i%4===0?'parser_prefix_mismatch':'ok',extraction_code:'ok',recognition_code:i%4===0?'parser_request_not_qualified':'parser_rule_qualified',
  warning_codes:i%4===0?['request_protocol_not_recognized','headers_terminator_missing','escaped_line_endings_not_decoded']:[]}));
 wb.session.jobs=[{id:id(1990),kind:'rule_generation',status:'running',workbench_id:id(640),session_revision:9,
  summary:{call_count:2,progress:{schema_version:'parser-authoring-progress-v1',sequence:6,phase:'checking',proposal_source:'model',attempt:2,
   group_id:'stress-00',group_index:1,group_total:20,checked:30,total:40,passed:22,failed:8,regrouped_group_count:3,remaining_call_budget:8,cases:rows}}}];
 if(stressMode==='iterative'){
  const job=wb.session.jobs[0];job.status='completed';job.summary.applied_revision=9;
  job.summary.progress.phase='partial';job.summary.progress.global_progress={schema_version:'parser-iterative-progress-v1',scope:'authoring',total:40,
   passed:22,failed:8,unchecked:10,remaining:18,round:2,max_rounds:2,call_count:6,call_limit:38,target_total:40,stop_reason:'no_improvement',cases:rows};
  wb.session.iterative_authoring={schema_version:'parser-iterative-authoring-v1',job_id:job.id,round_count:2,lineage:[],stops:[{round:2,code:'no_improvement'}]};
 }
}
export async function request(path,options={}){
 if(path.endsWith('/confirmation')){
  const payload=JSON.parse(options.body),g=wb.session.groups.find(g=>path.includes('/'+g.group_id+'/'));
  if(!g||payload.expected_revision!==wb.session.revision)v2Error('parser_workbench_revision_conflict');
  wb.writes.push({path,payload});g.format_confirmation={scope:payload.scope===true,framing:payload.framing===true};wb.session.revision++;return v2Read();
 }
 return originalStressRequest(path,options);
}
`;

// Vite performs the normal production transformation and CSS extraction. The
// production main.jsx, plugins, imports and ordering are not reconstructed.
if (!reusedAssets) await build({ root, configFile: join(root, "vite.config.js"), logLevel: "error",
  plugins: [{ name: "offline-parser-stress-api", enforce: "pre", load(id) {
    if (id === join(root, "src/api.js")) return offlineApi;
  } }], build: { outDir: assets, emptyOutDir: true, reportCompressedSize: false } });
const cssFiles = readdirSync(join(assets, "assets")).filter(name => name.endsWith(".css"));
const hash = file => createHash("sha256").update(readFileSync(file)).digest("hex");
const productionCss = cssFiles.map(name => ({ name, hash: hash(join(assets, "assets", name)) }));
const existingCss = existsSync(join(root, "dist/assets")) ? readdirSync(join(root, "dist/assets"))
  .filter(name => name.endsWith(".css")).map(name => ({ name, hash: hash(join(root, "dist/assets", name)) })) : [];
const archive = join(homedir(), ".cache/uv/archive-v0");
const driver = process.env.PLAYWRIGHT_MODULE || readdirSync(archive).map(name => join(archive, name, "playwright/driver/package/index.mjs")).find(existsSync);
assert.ok(driver, "Use installed Playwright; do not download tools");
const { chromium } = await import(pathToFileURL(driver).href);
const browser = await chromium.launch({ executablePath: process.env.CHROMIUM_PATH || join(homedir(), ".cache/ms-playwright/chromium-1208/chrome-linux64/chrome"), headless: true, args: ["--no-sandbox"] });
const report = { output, build: "Vite production entry and assets with API-only fixture replacement", productionCss, existingCss,
  screenshots: [], measurements: [], failures: [], errors: [], external: [], assets: [] };
const saveReport = () => writeFileSync(join(output, "report.json"), JSON.stringify(report, null, 2));
const mime = { ".html": "text/html", ".js": "application/javascript", ".css": "text/css", ".woff2": "font/woff2", ".png": "image/png" };
const viewports = [{ width: 1280, height: 720 }, { width: 1366, height: 768 }, { width: 1536, height: 864 },
  { width: 1024, height: 576, label: "1280-125pct-equivalent" }, { width: 853, height: 480, label: "1280-150pct-equivalent" }];
const scenarios = process.argv.includes("--baseline") ? ["groups", "review"] : ["groups", "review", "selection", "progress", "header-edit", "technical", "model-setup"];
if (process.argv.includes("--iterative-layout")) {
  viewports.splice(0, viewports.length, { width: 1366, height: 768 }, { width: 1280, height: 720 },
    { width: 853, height: 480, label: "1280-150pct-equivalent" });
  scenarios.splice(0, scenarios.length, "iterative", "iterative-en");
}
if (process.argv.includes("--first")) { viewports.splice(1); scenarios.splice(1); }
const onlyScenario = process.argv.find(value => value.startsWith("--only="))?.slice("--only=".length);
if (onlyScenario) {
  const requestedViewport = process.argv.find(value => value.startsWith("--viewport="))?.slice("--viewport=".length) || "1536x864";
  const chosen = viewports.find(value => `${value.width}x${value.height}` === requestedViewport);
  assert.ok(chosen, "Choose one of the existing bounded stress viewports");
  viewports.splice(0, viewports.length, chosen); scenarios.splice(0, scenarios.length, onlyScenario);
}
try {
  for (const viewport of viewports) for (const scenario of [...scenarios,
    ...(!onlyScenario && !process.argv.includes("--baseline") && !process.argv.includes("--iterative-layout") && viewport.width === 1536 ? ["technical-en", "model-setup-en", "failure-unbroken"] : [])]) {
    const currentScenario = scenario.replace(/-en$/, "");
    const bytes = viewport.width === 1280 ? 262144 : viewport.width === 1366 ? 65536 : 1024;
    const context = await browser.newContext({ viewport: { width: viewport.width, height: viewport.height }, reducedMotion: "reduce" });
    const page = await context.newPage(); page.setDefaultTimeout(10000);
    const name = `${scenario}-${viewport.label || `${viewport.width}x${viewport.height}`}-${bytes}`;
    page.on("pageerror", error => report.errors.push({ name, code: error.name, message: error.message }));
    await page.route("**/*", route => {
      const url = new URL(route.request().url());
      if (url.origin !== "https://fixture.invalid") { report.external.push(url.origin); return route.abort(); }
      const file = url.pathname === "/" ? join(assets, "index.html") : join(assets, url.pathname.slice(1));
      if (!file.startsWith(assets + "/") || !existsSync(file)) { report.external.push(url.pathname); return route.abort(); }
      report.assets.push(url.pathname);
      return route.fulfill({ contentType: mime[extname(file)] || "application/octet-stream", body: readFileSync(file) });
    });
    await page.addInitScript(() => { localStorage.setItem("waf-console-theme", "light"); localStorage.setItem("waf-console-locale", "ko"); });
    try {
      const step = ["groups", "progress"].includes(currentScenario) ? "groups" : "formats";
      await page.goto(`https://fixture.invalid/?scenario=${currentScenario}&bytes=${bytes}#configure/parsers/sessions/00000640-1111-4111-8111-111111111111/${step}`);
      await page.locator(currentScenario === "groups" || currentScenario === "progress" ? ".parser-log-groups" : ".pw-focus-review").waitFor();
      if (currentScenario === "selection") await page.locator(".pw-selection-details > summary").click();
      if (currentScenario === "progress") await page.locator(".pw-live-details > summary").click();
      if (currentScenario === "header-edit" || currentScenario === "technical") {
        await page.getByRole("combobox", { name: "로그 그룹", exact: true }).selectOption("stress-01");
        await page.getByRole("button", { name: "헤더", exact: true }).click();
      }
      if (scenario.endsWith("-en") && currentScenario === "technical") await page.getByRole("button", { name: "EN", exact: true }).click();
      if (currentScenario === "header-edit") await page.locator(".pw-selected-field-heading").getByRole("button", { name: "올바른 추출값 지정", exact: true }).click();
      if (currentScenario === "technical") {
        await page.locator(".pw-work-menu > summary").click();
        await page.getByRole("button", { name: scenario.endsWith("-en") ? "Technical record for this log" : "현재 로그 기술 기록", exact: true }).click();
        await page.getByRole("dialog", { name: scenario.endsWith("-en") ? "Technical record" : "기술 기록", exact: true }).waitFor();
      }
      if (currentScenario === "model-setup") {
        await page.getByRole("combobox", { name: "로그 그룹", exact: true }).selectOption("stress-03");
        await page.locator(".pw-task-generation-detail").getByRole("button", { name: "이 그룹만 다시 생성", exact: true }).click();
        const setup = page.locator("section.pw-model-setup:visible"); await setup.waitFor();
        assert.equal(await setup.getByRole("button", { name: "파서 만들기", exact: true }).isDisabled(), true,
          "Stress layout cannot bypass explicit model-transfer consent");
      }
      if (currentScenario === "failure-unbroken") {
        await page.evaluate(() => {
          const s = window.fixture.workbench.session, group = s.groups.find(row => row.group_id === "stress-03");
          group.name = "A".repeat(120); group.waf_vendor = "V".repeat(120);
          for (const item of s.cases) if (group.case_ids.includes(item.case_id)) item.waf_vendor = group.waf_vendor;
        });
        await page.locator(".pw-page-heading").getByRole("button", { name: "새로고침", exact: true }).click();
        await page.waitForFunction(() => [...document.querySelectorAll("select option")].some(node => node.textContent === "A".repeat(120)));
        await page.getByRole("combobox", { name: "로그 그룹", exact: true }).selectOption("stress-03");
        await page.locator(".pw-task-generation-detail").waitFor();
      }
      if (scenario.endsWith("-en") && currentScenario !== "technical") await page.getByRole("button", { name: "EN", exact: true }).click();
      await page.evaluate(() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve))));
      const measurement = await page.evaluate(() => {
        const rect = node => { const r = node.getBoundingClientRect(); return { top: r.top, bottom: r.bottom, left: r.left, right: r.right, width: r.width, height: r.height }; };
        const visible = node => node.getClientRects().length && getComputedStyle(node).visibility !== "hidden";
        const visibleHeight = node => {
          const r = node.getBoundingClientRect(); let top = Math.max(0, r.top), bottom = Math.min(innerHeight, r.bottom);
          for (let parent = node.parentElement; parent && parent !== document.body; parent = parent.parentElement) {
            if (/(auto|scroll|hidden|clip)/.test(getComputedStyle(parent).overflowY)) {
              const box = parent.getBoundingClientRect(); top = Math.max(top, box.top); bottom = Math.min(bottom, box.bottom);
            }
          }
          return Math.max(0, bottom - top);
        };
        const readers = [...document.querySelectorAll(".parser-log-groups .pw-source-viewer pre, .pw-simple-review .pw-source-viewer pre, .pw-selected-field .inspector-content")]
          .filter(visible).map(node => ({ label: node.getAttribute("aria-label"), ...rect(node), contentHeight: node.scrollHeight,
            visibleHeight: visibleHeight(node), parentHeight: node.parentElement.clientHeight, overflow: getComputedStyle(node).overflowY }));
        const controls = [...document.querySelectorAll(".pw-task-next button, .pw-workspace-selectors select, .pw-field-expectation-editor button[type=submit]")]
          .filter(visible).map(node => ({ role: node.tagName, name: (node.getAttribute("aria-label") || node.textContent || "").slice(0, 90), ...rect(node) }));
        const edit = document.querySelector(".pw-field-expectation-editor"), pair = edit?.querySelector(".pw-pair-row"), submit = edit?.querySelector("button[type=submit]");
        return { width: innerWidth, height: innerHeight, scrollWidth: document.documentElement.scrollWidth, scrollHeight: document.documentElement.scrollHeight,
          dialogs: document.querySelectorAll("dialog[open]").length, readers, controls,
          chrome: [".pw-page-heading", ".pw-task-phases", ".pw-task-summary", ".pw-authoring-status", ".pw-workspace-tools", ".pw-focus-compare"]
            .map(selector => { const node = document.querySelector(selector); return node ? { selector, ...rect(node) } : { selector, missing: true }; }),
          fieldRows: [...document.querySelectorAll(".pw-field-summary tbody tr")].filter(visible).map(node => ({ field: node.dataset.field, ...rect(node) })),
          groups: [".parser-log-groups-workspace", ".parser-log-group-board", ".parser-log-group-cards", ".parser-log-group-card", ".parser-log-group-card .parser-log-group-heading", ".parser-log-group-card .parser-log-group-vendor", ".parser-log-group-card .parser-group-build-status", ".parser-log-group-card .parser-log-group-rows", ".parser-log-group-card[data-group-id=stress-03] .parser-group-failure-reason", ".parser-group-announcement"].map(selector => {
            const node = document.querySelector(selector); if (!node) return { selector, missing: true };
            const style = getComputedStyle(node); return { selector, ...rect(node), clientHeight: node.clientHeight, scrollHeight: node.scrollHeight,
              display: style.display, gridTemplateRows: style.gridTemplateRows, overflowY: style.overflowY,
              flex: style.flex, minHeight: style.minHeight, position: style.position, clip: style.clip, clipPath: style.clipPath };
          }),
          offscreenLabels: [...document.querySelectorAll(".parser-workbench .sr-only, .parser-workbench .pw-field-summary thead")].map(node => ({ ...rect(node),
            tag: node.tagName, className: node.className, position: getComputedStyle(node).position, offsetParent: node.offsetParent?.className || node.offsetParent?.tagName || null }))
            .filter(node => node.bottom > innerHeight + 2).sort((a, b) => b.bottom - a.bottom).slice(0, 6),
          editor: pair && submit ? { pairBottom: rect(pair).bottom, submitTop: rect(submit).top } : null,
          groupCount: window.fixture.workbench.session.groups.length, caseCount: window.fixture.workbench.session.cases.length,
          rawBytes: new TextEncoder().encode(window.fixture.workbench.session.cases[0].raw_payload).length,
          failedPanel: [...document.querySelectorAll(".pw-task-generation-detail, .pw-task-generation-detail strong, .pw-task-generation-detail button")]
            .map(node => ({ tag: node.tagName, ...rect(node), clientWidth: node.clientWidth, scrollWidth: node.scrollWidth,
              ownerRight: node.closest(".pw-v2-fields")?.getBoundingClientRect().right ?? null })),
          heldoutVisible: document.body.innerText.includes("HELDOUT_SECRET"), expectedCount: window.fixture.workbench.session.expectations.length };
      });
      report.measurements.push({ name, ...measurement });
      const issue = code => { if (!report.failures.some(item => item.name === name && item.code === code)) report.failures.push({ name, code, measurement }); };
      if (measurement.scrollWidth > viewport.width + 2) issue("page_horizontal_overflow");
      if (measurement.scrollHeight > viewport.height + 2) issue("page_vertical_overflow");
      if (measurement.dialogs !== (currentScenario === "technical" ? 1 : 0)) issue("unexpected_modal_count");
      if (measurement.heldoutVisible || measurement.expectedCount) issue("human_or_holdout_boundary_changed");
      for (const reader of measurement.readers) if (reader.height < 100) issue("reader_height_below_100");
      if (currentScenario === "iterative" && viewport.width >= 1280) {
        const raw = measurement.readers.find(reader => ["선택한 payload 원문", "Selected raw payload"].includes(reader.label));
        const minimum = viewport.width >= 1366 ? 190 : 180;
        if (!raw || raw.height < minimum || raw.visibleHeight < minimum - 1) issue("iterative_source_reader_too_short");
      }
      for (const part of measurement.failedPanel) if (part.ownerRight !== null && part.right > part.ownerRight + 2) issue("failure_detail_exits_pane");
      if (measurement.editor && measurement.editor.pairBottom > measurement.editor.submitTop + 2) issue("editor_row_overlaps_submit");
      const screenshot = join(output, `${name}.png`); await page.screenshot({ path: screenshot, fullPage: true, animations: "disabled" }); report.screenshots.push(screenshot);
      // Lower windows may use a bounded workspace/pane scroller. Prove that
      // essential controls/readers can actually be reached; merely allowing a
      // rectangle outside the viewport would hide inaccessible controls.
      const reachSelector = currentScenario === "technical"
        ? "dialog[open] .inspector-modes button, dialog[open] .inspector-tools input, dialog[open] .inspector-tools button"
        : ".pw-task-next button, .pw-task-generation-detail button, .pw-model-setup select, .pw-model-setup input[type=checkbox], .pw-model-setup button.primary, .pw-workspace-selectors select, .pw-field-summary button, .pw-simple-check button, .pw-field-expectation-editor button[type=submit], .pw-pair-row:first-child input, .pw-pair-row:last-child input, .pw-source-search input, .parser-log-groups .pw-source-viewer pre, .pw-simple-review .pw-source-viewer pre, .pw-selected-field .inspector-content";
      const candidates = page.locator(reachSelector), reachability = [];
      for (let index = 0; index < await candidates.count(); index++) {
        const target = candidates.nth(index); if (!await target.isVisible()) continue;
        await target.evaluate(node => node.scrollIntoView({ block: "nearest", inline: "nearest" }));
        const accessible = await target.evaluate(node => {
          const r = node.getBoundingClientRect(); let left = Math.max(0, r.left), right = Math.min(innerWidth, r.right), top = Math.max(0, r.top), bottom = Math.min(innerHeight, r.bottom);
          for (let parent = node.parentElement; parent && parent !== document.body; parent = parent.parentElement) {
            const style = getComputedStyle(parent), box = parent.getBoundingClientRect();
            if (/(auto|scroll|hidden|clip)/.test(style.overflowX)) { left = Math.max(left, box.left); right = Math.min(right, box.right); }
            if (/(auto|scroll|hidden|clip)/.test(style.overflowY)) { top = Math.max(top, box.top); bottom = Math.min(bottom, box.bottom); }
          }
          const hit = right > left && bottom > top ? document.elementFromPoint((left + right) / 2, (top + bottom) / 2) : null;
          return { tag: node.tagName, label: (node.getAttribute("aria-label") || node.textContent || "").slice(0, 90),
            visibleWidth: right - left, visibleHeight: bottom - top, reachable: Boolean(hit && (hit === node || node.contains(hit))),
            hitTag: hit?.tagName || null, hitClass: typeof hit?.className === "string" ? hit.className : null,
            minimumHeight: node.tagName === "PRE" || node.classList.contains("inspector-content") ? 100 : node.type === "checkbox" ? 12 : 16,
            pageY: scrollY };
        });
        if (currentScenario === "iterative" && viewport.width >= 1280
          && ["선택한 payload 원문", "Selected raw payload"].includes(accessible.label)) accessible.minimumHeight = viewport.width >= 1366 ? 190 : 180;
        reachability.push(accessible);
        if (!accessible.reachable || accessible.visibleHeight + 1 < accessible.minimumHeight || accessible.visibleWidth < 12) issue("essential_control_inaccessible");
        if (accessible.pageY > 2) issue("reaching_control_scrolls_document");
      }
      report.measurements.at(-1).reachability = reachability;
      saveReport();
      console.log(JSON.stringify({ output, name, failures: report.failures.filter(item => item.name === name).map(item => item.code), screenshot }));
    } catch (error) {
      report.failures.push({ name, code: "scenario_interaction_failed", message: error.message });
      // Preserve the first failure even when Chromium has disconnected and a
      // screenshot is unavailable. A second capture error must not hide it.
      saveReport();
      const screenshot = join(output, `${name}-failed.png`);
      let captured = false;
      try { await page.screenshot({ path: screenshot, fullPage: true }); report.screenshots.push(screenshot); captured = true; }
      catch { /* A closed page has no screenshot; the recorded failure remains. */ }
      saveReport();
      console.log(JSON.stringify({ output, name, failures: ["scenario_interaction_failed"], message: error.message, ...(captured ? { screenshot } : {}) }));
    } finally { await context.close(); }
  }
  saveReport();
  assert.deepEqual(report.external, [], "No external network requests are permitted");
  assert.deepEqual(report.errors, [], "The real production UI must have no browser errors");
  assert.ok(report.assets.some(path => path.endsWith(".css")) && report.assets.some(path => path.endsWith(".js")), "Actual Vite assets were served");
  assert.deepEqual(report.failures.map(({ name, code }) => ({ name, code })), [], "Stress layouts and controls must remain usable");
  console.log(JSON.stringify({ output, screenshots: report.screenshots, productionCss, existingCss, errors: 0, externalTraffic: 0 }));
} finally { await browser.close(); }
