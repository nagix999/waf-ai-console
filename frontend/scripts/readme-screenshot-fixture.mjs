// Public fictional examples for README images. No environment, API or DB reads.
import { parserWorkbenchV2Fixture } from './parser-workbench-v2-fixture.mjs';
import { readFileSync } from 'node:fs';

export function readmeScreenshotFixture() {
  const payload = 'POST /api/login HTTP/1.1\r\nHost: shop.example.invalid\r\nContent-Type: application/json\r\nUser-Agent: DemoClient/1.0\r\n\r\n' + JSON.stringify({ username: "admin' OR 1=1 --", password: 'example' });
  const contract = JSON.parse(readFileSync(new URL('../../backend/tests/fixtures/core_evidence_v3.json', import.meta.url), 'utf8'))[0].result;
  const base = parserWorkbenchV2Fixture().replace('get(target,name){if(!target[name])', 'get(target,name){if(name===\'analysisEvidenceMeta\')return analysisEvidenceMeta;if(!target[name])');
  return `import {analysisEvidenceMeta,rememberEvidenceMeta} from './analysisEvidenceMeta.js';\n` + base + `
const demoDate='2026-11-29T01:30:00Z';
profiles.forEach((profile,i)=>Object.assign(profile,{name:i===0?'사내 분석 모델':'평가용 모델',model_name:'example-security-model'}));
methods.me=async()=>({username:'demo-admin',kind:'admin_session',scopes:['admin']});
const payload=${JSON.stringify(payload)};
const excerpt="' OR 1=1 --", start=payload.indexOf(excerpt);
const result={schema_version:'waf-analysis-v3',verdict:'true_positive',confidence_score:.96,
 summary_ko:'로그인 입력에 SQL 조건식과 주석 구문이 함께 포함되어 있습니다. 인증 조건을 우회하려는 입력이며 WAF에서 차단되었습니다.',
 threat_analysis:{severity:'HIGH',category:'sql_injection',target:'로그인 요청 본문',technique_ko:'입력값의 따옴표로 SQL 문자열을 종료한 뒤 항상 참인 조건과 주석을 넣어 인증 조건을 바꾸려는 요청입니다.',potential_impact_ko:'로그인 입력을 SQL에 직접 연결하는 환경에서는 인증 우회로 이어질 수 있습니다.',obfuscations:[]},
 signature_assessment:{relation:'exact',explanation_ko:'로그인 입력의 조건식과 주석이 SQL Injection 탐지 내용과 일치합니다.',matched_points:['인증 입력에 SQL 조건식과 주석이 결합되어 있습니다.'],mismatched_points:[],uncertainty_ko:null},
 evidence:[{evidence_id:'e1',field:'payload.body',excerpt,interpretation_ko:'로그인 username 값에 문자열 종료, 항상 참인 조건과 SQL 주석이 결합되어 있습니다. 인증 쿼리의 조건을 우회하려는 SQL Injection 입력으로 해석됩니다.',supports:'attack_request',origins:[{role:'primary',index:0,source_id:'c1'}],source_spans:[{start,end:start+excerpt.length}]},
 {evidence_id:'e2',field:'waf_action',excerpt:'D',interpretation_ko:'WAF가 요청을 차단한 기록입니다. 실제 SQL 실행이나 인증 우회 성공이 확인된 것은 아닙니다.',supports:'context',origins:[{role:'primary',index:1,source_id:'c2'}],source_spans:[]}],
 decision_issues:[],input_truncated:false,interpretation_conflict:false};
// Preserve the real closed public result shape, including role references and
// transport-only core-evidence metadata. No invented result fields are added.
const contract=${JSON.stringify(contract)},core=Object.fromEntries(['verdict','confidence_score','summary_ko','threat_analysis','signature_assessment','input_truncated','interpretation_conflict'].map(key=>[key,result[key]]));
result.signature_assessment.version='signature-assessment-v2';result.signature_assessment.explanation_ko=null;
Object.assign(result,{omitted_issue_count:0,primary:{...core,evidence_ids:['e1','e2'],decision_issues:[]},
 verifier:{...contract.verifier,executed:false,agreement:null,reasons:[],failure_id:null,error:null,output:null,framework_run_id:null},
 diagnostics:{...contract.diagnostics,inconclusive_reasons:[],input_signals:[],roles:{primary:{...contract.diagnostics.roles.primary,initial_model_verdict:'true_positive',validated_verdict:'true_positive',resolved_source_count:2},verifier:null}},
 analyst_guidance:{summary_ko:result.summary_ko,limitations:[]},policy:{...contract.policy,decision_evidence_ids:['e1']},
 agent:{...contract.agent,model_name:'example-security-model',role_profiles:Object.fromEntries(['primary','verifier'].map(role=>[role,{...contract.agent.role_profiles[role],model_profile:'사내 분석 모델',model_name:'example-security-model'}]))}});
Object.assign(state.detail,{event_id:'demo-login-001',event_name:'로그인 요청 분석',company_name:'예시 쇼핑몰',signature:'SQL Injection',waf_vendor:'Example WAF',waf_action:'D',src_ip:'192.0.2.25',dest_ip:'198.51.100.10',src_port:51234,dest_port:443,model_profile:'사내 분석 모델',created_at:demoDate,total_elapsed_ms:18800,queue_wait_ms:400,processing_duration_ms:18400,result,
 evaluation:{outcome:'match',reference_label:{verdict:'true_positive',source_kind:'reference',ai_visible:false}}});
methods.analysis=async which=>{const detail={...structuredClone(state.detail),id:which,analysis_purpose:'production',test_run_id:null,initial_assessment:null};rememberEvidenceMeta(detail,{view:'core-v2',status:'completed'});return detail;};
methods.rawEvent=async which=>({analysis_id:which,event_id:'demo-login-001',payload,extra_fields:{},decoding:{decoder_version:'waf-text-decoder-v2',items:[],warnings:[],scan_truncated:false}});
Object.assign(evaluation,{total:150,labeled:150,evaluable:150,matches:139,binary_evaluable:140,binary_decided:135,support_positive:70,support_negative:70,label_coverage:1,
 metrics:{accuracy:131/135,precision:65/67,recall:65/67,f1:65/67,coverage:135/140,abstention_rate:5/140,balanced_accuracy:(65/67+66/68)/2,mcc:.9407},
 outcomes:{match:131,abstained:5,false_positive:2,false_negative:2,expected_abstention_match:8,expected_abstention_mismatch:2,unlabeled:0,failed:0,pending:0,canceled:0},
 confusion_matrix:{tp:65,tn:66,fp:2,fn:2,abstained_positive:3,abstained_negative:2,expected_hold_positive:1,expected_hold_negative:1,expected_hold_match:8}});
runs.forEach(run=>Object.assign(run,{name:'WAF 요청 분석 평가',test_purpose:'development',evaluation_mode:'reference',ground_truth:null,total:150,accepted:150,completed:150,pending:0,processing:0,failed:0,canceled:0,accepting_items:false,total_elapsed_ms:284000,created_at:demoDate,evaluation_summary:evaluation}));
const statisticsRows=[
 ['SQL Injection','예시 쇼핑몰','D',42,38,2,2,39,1,1],['Cross-site Scripting','예시 쇼핑몰','D',31,20,9,2,28,1,0],
 ['File Access','예시 업무 서비스','D',23,6,15,2,21,0,1],['Protocol Anomaly','예시 쇼핑몰','A',20,1,18,1,19,0,0],
 ['SQL Injection','예시 업무 서비스','A',18,2,14,2,17,0,0],['File Access','예시 쇼핑몰','D',16,1,11,4,15,0,0]
].map(([signature,company_name,waf_action,cases,true_positive,false_positive,inconclusive,matches,false_positives,false_negatives])=>({signature,company_name,waf_action,cases,completed:cases,failed:0,pending:0,processing:0,canceled:0,true_positive,false_positive,inconclusive,distribution_total:cases,comparable:cases,labeled:cases,matches,false_positives,false_negatives,accuracy:matches/cases,verdict_rates:{true_positive:true_positive/cases,false_positive:false_positive/cases,inconclusive:inconclusive/cases}}));
const aggregate=rows=>{const sum={};for(const key of ['cases','completed','failed','pending','processing','canceled','true_positive','false_positive','inconclusive','distribution_total','comparable','labeled','matches','false_positives','false_negatives'])sum[key]=rows.reduce((total,row)=>total+row[key],0);sum.accuracy=sum.comparable?sum.matches/sum.comparable:null;sum.verdict_rates=Object.fromEntries(['true_positive','false_positive','inconclusive'].map(key=>[key,sum.distribution_total?sum[key]/sum.distribution_total:0]));return sum;};
const demoStatistics=aggregate(statisticsRows), matrix=evaluation.confusion_matrix;
if(demoStatistics.cases!==evaluation.total||demoStatistics.matches!==evaluation.matches||demoStatistics.true_positive!==matrix.tp+matrix.fp+matrix.expected_hold_positive||demoStatistics.false_positive!==matrix.tn+matrix.fn+matrix.expected_hold_negative||demoStatistics.inconclusive!==matrix.abstained_positive+matrix.abstained_negative+matrix.expected_hold_match||demoStatistics.false_positives!==matrix.fp||demoStatistics.false_negatives!==matrix.fn)throw Error('README fictional statistics must match the evaluation matrix');
state.statisticsReads=[];
methods.testStatistics=async(which,query)=>{state.statisticsReads.push(query);const fields=query.group_by.split(','),grouped=new Map();for(const row of statisticsRows){const key=JSON.stringify(fields.map(field=>row[field]));if(!grouped.has(key))grouped.set(key,[]);grouped.get(key).push(row);}const rows=[...grouped.values()].map(group=>({...aggregate(group),value:group[0][fields[0]],values:Object.fromEntries(fields.map(field=>[field,group[0][field]]))}));return {test_run_id:which,group_by:query.group_by,group_fields:fields,items:rows,total_groups:rows.length,limit:query.limit,offset:0,summary:aggregate(statisticsRows),scope_cases:150,case_filter_applied:false,reference_basis:'latest',rejected:0,duplicates:0,accuracy_includes_inconclusive:true};};
const demoMeasured=n=>({recorded:150,unrecorded:0,mean_ms:n,p50_ms:n*.8,p95_ms:n*1.4,p99_ms:n*1.8,min_ms:n/2,max_ms:n*2});
const demoTimings={analysis_queue_ms:demoMeasured(400),analysis_processing_ms:demoMeasured(18400),decision_elapsed_ms:demoMeasured(18800),result_ready_elapsed_ms:demoMeasured(20100)};
methods.testPerformance=async which=>({version:'test-performance-summary-v1',test_run_id:which,cases:150,completed_cases:150,statuses:{completed:150,failed:0,pending:0,processing:0,canceled:0},timings:demoTimings,completed_timings:demoTimings,phases:{},roles:{},display:{states:{completed:150},no_job_cases:0}});

// A saved authoring session. Browser actions only read this fictional draft.
v2Cases[0].case_name='로그인 요청 / JSON 본문';v2Cases[0].raw_payload='{"username":"demo-user","action":"login","message":"literal /@/ value"}';
v2Cases[1].case_name='상품 검색 / JSON 본문';v2Cases[1].raw_payload='{"query":"wireless keyboard","page":1}';
v2Cases[2].case_name='문의 접수 / JSON 본문';v2Cases[2].raw_payload='{"message":"배송 일정 문의","category":"delivery"}';
v2Cases[3].case_name='상품 목록 / HTTP 요청';v2Cases[4].case_name='사용자 조회 / HTTP 요청';v2Cases[4].raw_payload='GET /catalog?q=1&q=2 HTTP/1.1\\r\\nHost: example.invalid\\r\\n\\r\\n';
const demoGroups=[{group_id:'body-literal',rule_id:'body-literal',name:'JSON 본문 수집',waf_vendor:'Example WAF',case_ids:v2Cases.slice(0,3).map(row=>row.case_id),rule:v2Rule('body_only'),format_confirmation:{scope:true,framing:false}},
 {group_id:'http',rule_id:'http',name:'HTTP 요청 전체',waf_vendor:'Example WAF',case_ids:v2Cases.slice(3,5).map(row=>row.case_id),rule:v2Rule('http_request'),format_confirmation:{scope:true,framing:false}}];
v2Cases.forEach(row=>row.waf_vendor='Example WAF');demoGroups[0].rule.name='JSON 본문 원문 추출';demoGroups[1].rule.name='HTTP 요청 원문 추출';
wb.session={id:id(640),name:'Example WAF 수집 형식 확인',workbench_version:2,status:'generated',revision:4,created_at:demoDate,normalization_contract:v2Contract,source_summary:{dataset_version_id:id(621),dataset_version_name:'WAF 수집 형식 예시',selected_count:7,source_total:7},split_summary:{authoring_count:5,holdout_count:2,internal_only_count:0},cases:JSON.parse(JSON.stringify(v2Cases)),groups:demoGroups,groups_confirmed:true,unclassified_case_ids:[],expectations:[],rules_locked:false,holdout_revealed:false,validation_summary:null,jobs:[]};
v2Preview();
state.blockedFetches=[];window.fetch=async(...args)=>{state.blockedFetches.push(String(args[0]));throw Error('Network fetch is disabled in the README fixture');};
`;
}
