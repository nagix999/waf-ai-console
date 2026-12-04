// Synthetic UI fixture. No production data, actual model calls or database.
import { parserWorkbenchFixture } from "./parser-workbench-fixture.mjs";

export function parserWorkbenchV2Fixture({ partial = false, progress = false, codeFirst = false, iterative = false, authoringSave = false } = {}) {
  return parserWorkbenchFixture().replace("export async function request(path,options={})", "async function legacyWorkbenchRequest(path,options={})") + `
const v2PartialScenario=${JSON.stringify(partial)};
const v2ProgressScenario=${JSON.stringify(progress)};
const v2CodeFirstScenario=${JSON.stringify(codeFirst)};
const v2IterativeScenario=${JSON.stringify(iterative)};
const v2AuthoringSaveScenario=${JSON.stringify(authoringSave)};
const v2Contract={schema_version:'payload-normalization-v1',fields:[['method','메서드','Method'],['uri','요청 경로','Request path'],['protocol','HTTP 버전','HTTP version'],['headers','헤더','Headers'],['query','쿼리','Query'],['body','본문','Body']].map(([name,label_ko,label_en])=>({name,label_ko,label_en,type:['headers','query'].includes(name)?'pairs':'string',description_ko:'원문에서 확인한 값을 보존합니다.',description_en:'Preserve values observed in the source.'})),states:[{value:'extracted',label_ko:'추출됨',label_en:'Extracted'},{value:'unknown',label_ko:'확인 필요',label_en:'Needs confirmation'},{value:'uncollected',label_ko:'수집 대상 아님',label_en:'Not collected'}],scopes:[{value:'body_only',label_ko:'본문 전용',label_en:'Body only',required_fields:['body']}],principles:[{ko:'원본을 보존하고 없는 필드를 만들지 않습니다.',en:'Preserve the original and never invent missing fields.'}]};
const v2Rule=(scope='body_only',framing={kind:'none'})=>({schema_version:'parser-rule-proposal-v2',name:scope==='body_only'?'본문 원문 추출':'HTTP 요청 추출',content_scope:scope,framing,match:{all:[{kind:'starts_with',value:scope==='body_only'?'{':'GET '}]},extract:{kind:'raw_payload'},capture:{line_endings:'actual',request_line_whitespace:'strict',skip_leading_blank_lines:false},reason_ko:'수집된 내용의 원문 위치를 유지하며 추출합니다.',limitations_ko:'다른 형식은 별도 규칙으로 확인합니다.'});
const v2Cases=[
{case_id:id(651),case_name:'본문 안의 실제 /@/ 값',role:'authoring',raw_payload:'{"message":"before /@/ after","text":"<script>not executed</script>"}'},
{case_id:id(652),case_name:'/@/로 끝나는 실제 값',role:'authoring',raw_payload:'literal text /@/'},
{case_id:id(653),case_name:'별도 확인이 필요한 끝 표시',role:'authoring',raw_payload:'{"message":"🙂 unicode"}/@/'},
{case_id:id(654),case_name:'HTTP 요청 전체',role:'authoring',raw_payload:'GET /catalog?q=1&q=2 HTTP/1.1\\r\\nHost: example.invalid\\r\\n\\r\\n'},
{case_id:id(655),case_name:'아직 분류하지 않은 입력',role:'authoring',raw_payload:'capture unknown /@/ middle'},
{case_id:id(656),case_name:'별도 본문 검증',role:'holdout',raw_payload:'{"message":"HELDOUT_SECRET"}'},
{case_id:id(657),case_name:'별도 HTTP 검증',role:'holdout',raw_payload:'GET /holdout HTTP/1.1\\r\\nHost: example.invalid\\r\\n\\r\\n'}
].map(c=>({...c,waf_vendor:'Vendor A',internal_only:true,baseline:{parse_status:'failed',method:null,uri:null,body:null,headers:{},query:[]}}));
const v2Groups=()=>[{group_id:'body-literal',rule_id:'body-literal',name:'본문 / 실제 문자열 보존',waf_vendor:'Vendor A',case_ids:[id(651),id(652)]},{group_id:'body-tail',rule_id:'body-tail',name:'본문 / 확인할 끝 표시',waf_vendor:'Vendor A',case_ids:[id(653)]},{group_id:'http',rule_id:'http',name:'HTTP 전체 수집',waf_vendor:'Vendor A',case_ids:[id(654)]}].map(g=>({...g,format_confirmation:{scope:false,framing:false}}));
function v2Error(code,status=409){const error=Error(code);error.status=status;throw error;}
function v2Chosen(){const s=wb.session;return s.selected_group_ids==null?s.groups:s.groups.filter(g=>s.selected_group_ids.includes(g.group_id));}
function v2AuthoringReview(s, chosen, prepared, active){
 if(!v2AuthoringSaveScenario)return {};
 const authoring_blockers=[];
 for(const g of prepared){
  const scope=g.rule.content_scope==='body_only';
  if(scope&&!g.format_confirmation?.scope)authoring_blockers.push({code:'scope_unconfirmed',action:{kind:'confirm_scope',group_id:g.group_id}});
  if(g.rule.framing.kind!=='none'&&!g.format_confirmation?.framing)authoring_blockers.push({code:'framing_unconfirmed',action:{kind:'confirm_framing',group_id:g.group_id}});
  const required=scope?['body']:['method','uri'];
  const reviewed=g.case_ids.some(caseId=>required.every(field=>s.expectations.find(row=>row.case_id===caseId)?.fields?.[field]?.state==='present'));
  if(!reviewed)for(const field of required){
   const target={group_id:g.group_id,case_id:g.case_ids[0],field};
   authoring_blockers.push({code:'authoring_fields_unconfirmed',count:1,severity:'warning',...target,action:{kind:'review_expected',...target}});
  }
 }
 const saved_authoring=s.saved_review_scope==='authoring'&&Boolean(s.candidate_version_id);
 return {authoring_blockers,saved_authoring,independent_validation_available:saved_authoring&&!active,
  can_save_authoring:!active&&s.groups_confirmed&&prepared.length>0&&(s.selected_group_ids==null||prepared.length===chosen.length)
   &&!authoring_blockers.length&&!s.saved_review_scope,
  authoring_selection_required:s.selected_group_ids==null&&Boolean(s.unclassified_case_ids?.length||prepared.length<chosen.length)};
}
function v2WorkflowSummary(s){
 const groups=s.groups||[],chosen=s.selected_group_ids==null?groups:groups.filter(g=>s.selected_group_ids.includes(g.group_id)),failed=chosen.filter(g=>g.generation_status==='failed'),prepared=chosen.filter(g=>g.rule&&g.generation_status!=='failed'),blockers=[];
 let state='groups_unconfirmed',stage='groups',next={kind:groups.length?'confirm_groups':'group_logs'};
 const add=(code,action,extra={})=>blockers.push({code,severity:'warning',count:1,action,...extra});
 const active=(s.jobs||[]).find(job=>['pending','running','processing'].includes(job.status));
 const authoring=v2AuthoringReview(s,chosen,prepared,active);
 if(active){state='generation_running';stage='generation';next={kind:'wait'};}
 else if(authoring.saved_authoring&&!s.rules_locked){state='saved_for_test';stage='saved';next={kind:'create_official_test'};}
 else if(s.groups_confirmed){
  if(failed.length){state=prepared.length?'generation_partial':'generation_failed';stage='generation';next={kind:'review_generation',group_id:failed[0].group_id};for(const g of failed)add('generation_failed',{kind:'review_generation',group_id:g.group_id},{group_id:g.group_id,failure_kinds:['matching']});}
  else if(prepared.length<chosen.length){state='generation_pending';stage='generation';next={kind:'generate_rules'};}
  else if(chosen.some(g=>g.rule.content_scope==='body_only'&&!g.format_confirmation?.scope)){const g=chosen.find(g=>g.rule.content_scope==='body_only'&&!g.format_confirmation?.scope);state='scope_confirmation_required';stage='review';next={kind:'confirm_scope',group_id:g.group_id};add('scope_unconfirmed',next,{group_id:g.group_id});}
  else if(chosen.some(g=>g.rule.framing.kind!=='none'&&!g.format_confirmation?.framing)){const g=chosen.find(g=>g.rule.framing.kind!=='none'&&!g.format_confirmation?.framing);state='framing_confirmation_required';stage='review';next={kind:'confirm_framing',group_id:g.group_id};add('framing_unconfirmed',next,{group_id:g.group_id});}
  else if(!s.rules_locked){state='validation_not_started';stage='validation';next={kind:'start_validation'};}
  else if(!s.validation_summary){state='validation_stale';stage='validation';next={kind:'refresh_validation'};add('validation_stale',next);}
  else if(s.validation_summary.ready){state=s.status==='saved'&&s.candidate_version_id?'saved':'ready_to_save';stage=state==='saved'?'saved':'save';next={kind:state==='saved'?'create_official_test':'save_candidate'};}
  else{
   stage='validation';for(const g of chosen){const c=s.cases.find(c=>c.role==='holdout'&&c.group_ids?.includes(g.group_id));if(!c){add('holdout_match_missing',{kind:'create_improvement',group_id:g.group_id},{group_id:g.group_id});continue;}for(const field of g.rule.content_scope==='body_only'?['body']:['method','uri']){const exp=s.expectations.find(row=>row.case_id===c.case_id)?.fields?.[field];if(!exp||exp.state==='unknown')add('expected_values_unconfirmed',{kind:'review_expected',group_id:g.group_id,case_id:c.case_id,field},{group_id:g.group_id,case_id:c.case_id,field});}}
   const missing=blockers.find(b=>b.code==='holdout_match_missing');state=missing?'holdout_match_missing':blockers.length?'expected_values_required':'extraction_mismatch';next=missing?.action||blockers[0]?.action||{kind:'review_mismatch'};
  }
 }
 return {version:'parser-workflow-v1',revision:s.revision,state,stage,next_action:next,can_save:state==='ready_to_save',rules_locked:s.rules_locked===true,production_applied:false,selection:{selected_count:chosen.length,excluded_count:groups.length-chosen.length,prepared_count:prepared.length,failed_count:failed.length},blockers,notices:[],counts:{},blockers_truncated:false,active_job_kind:active?.kind||null,...authoring};
}
function v2Read(){
 const copy=JSON.parse(JSON.stringify(wb.session)),groups=copy.groups||[],prepared=groups.filter(g=>g.rule&&g.generation_status!=='failed').length,failed=groups.filter(g=>g.generation_status==='failed').length;
 copy.selected_group_ids??=null;copy.selection_summary={explicit:copy.selected_group_ids!==null,selected_count:copy.selected_group_ids?.length??groups.length,excluded_count:copy.selected_group_ids===null?0:groups.length-copy.selected_group_ids.length};
 copy.generation_summary={prepared,failed,pending:groups.length-prepared-failed,total:groups.length,outcome:groups.length&&prepared===groups.length?'all':prepared?'partial':failed?'none':'pending'};
 copy.holdout_revealed=Boolean(copy.rules_locked);copy.workflow_summary=v2WorkflowSummary(copy);
 if(!copy.rules_locked)copy.cases=copy.cases.map(c=>c.role==='holdout'?{case_id:c.case_id,case_name:c.case_name,waf_vendor:c.waf_vendor,role:c.role,heldout_hidden:true}:c);return copy;
}
function v2Preview(holdout=false){
 const s=wb.session,chosen=v2Chosen();
 for(const c of s.cases){
  if(c.role==='holdout'&&!holdout)continue;
  c.candidate={...c.baseline,capture_selection:{status:'generic_fallback'}};c.rule_diagnostics=[];c.proposed_rule_ids=[];c.selected_rule_id=null;c.group_ids=[];c.valid_source_spans=true;c.field_states={};c.comparisons=[];
  const g=chosen.find(g=>g.case_ids.includes(c.case_id))||(c.role==='holdout'?chosen.find(g=>g.group_id===(c.case_id===id(656)?'body-literal':'http')):null);
  if(!g?.rule||g.generation_status==='failed')continue;
  const scope=g.rule.content_scope,isBody=scope==='body_only',tail=g.rule.framing.kind==='terminal_marker',raw=c.raw_payload,points=Array.from(raw),body=isBody?(tail?points.slice(0,-3).join(''):raw):'';
  const target=isBody?null:raw.split(' ')[1],path=target?.split('?')[0],bodySpan=[0,Array.from(body).length],flags=g.format_confirmation,eligible=(!isBody||flags.scope)&&(!tail||flags.framing);
  const query=isBody||!target.includes('?')?[]:target.slice(target.indexOf('?')+1).split('&').map(pair=>{const [name,value]=pair.split('=');return{name,value:value||''};});
  const parsed={parse_status:'partial',method:isBody?null:'GET',uri:path,protocol:isBody?null:'HTTP/1.1',headers:isBody?{}:{Host:['example.invalid']},query,body,raw_source_spans:isBody?{body:[bodySpan]}:{method:[[0,3]],request_target:[[4,4+Array.from(target).length]],path:[[4,4+Array.from(path).length]]},normalization:{field_states:{method:isBody?(flags.scope?'not_collected':'needs_confirmation'):'extracted',request_target:isBody?(flags.scope?'not_collected':'needs_confirmation'):'extracted',protocol:isBody?(flags.scope?'not_collected':'needs_confirmation'):'extracted',headers:isBody?(flags.scope?'not_collected':'needs_confirmation'):'extracted',query:isBody?(flags.scope?'not_collected':'needs_confirmation'):'extracted',body:'extracted'}}};
  const diag={rule_id:g.rule_id,content_scope:scope,format_confirmation:flags,confirmation_required:[...(!isBody||flags.scope?[]:['scope']),...(!tail||flags.framing?[]:['framing'])],match:{status:'matched',code:'ok'},extraction:{status:'success',code:'ok',source_spans:[[0,points.length]],excluded_spans:tail?[[points.length-3,points.length]]:[]},recognition:{status:'qualified',code:'parser_rule_qualified'},source:{valid:true},runtime_eligible:eligible,parsed};
  c.candidate=eligible?{...parsed,capture_selection:{status:'matched',rule_id:g.rule_id}}:c.candidate;c.proposed_rule_ids=[g.rule_id];c.selected_rule_id=eligible?g.rule_id:null;c.rule_diagnostics=[diag];c.group_ids=eligible?[g.group_id]:[];c.field_states=Object.fromEntries(['method','uri','protocol','headers','query','body'].map(field=>[field,eligible?isBody&&field!=='body'?'uncollected':'extracted':'unknown']));
 }
 s.preview={authoring_only:!holdout,items:s.cases.filter(c=>holdout||c.role==='authoring').map(c=>({case_id:c.case_id,candidate:c.candidate,rule_diagnostics:c.rule_diagnostics,selected_rule_id:c.selected_rule_id,proposed_rule_ids:c.proposed_rule_ids,field_states:c.field_states,valid_source_spans:c.valid_source_spans,comparisons:c.comparisons}))};
}
function v2Counts(fields){const matches=fields.filter(f=>f.status==='match').length,mismatches=fields.filter(f=>f.status==='mismatch').length;return{field_total:matches+mismatches,field_matches:matches,field_mismatches:mismatches,field_accuracy:matches+mismatches?matches/(matches+mismatches):null};}
function v2Validate(){
 const s=wb.session,chosen=v2Chosen();
 if(!s.groups_confirmed||!chosen.length||chosen.some(g=>!g.rule||g.generation_status==='failed')||s.selected_group_ids==null&&s.unclassified_case_ids?.length)v2Error('parser_generated_rules_required');
 if(chosen.some(g=>g.rule.content_scope==='body_only'&&!g.format_confirmation?.scope||g.rule.framing.kind!=='none'&&!g.format_confirmation?.framing))v2Error('parser_format_confirmation_required',422);
 s.rules_locked=true;s.holdout_revealed=true;v2Preview(true);
 const all=[],selected=[],roles={authoring:[],holdout:[]},selectedRoles={authoring:[],holdout:[]},covered=new Set();let excluded=0;
 for(const c of s.cases){
  const expected=s.expectations.find(row=>row.case_id===c.case_id)?.fields||{},scope=s.selected_group_ids==null||c.group_ids.length>0,parsed=c.candidate;
  c.validation_scope=scope?'selected':'baseline_preserved';if(!scope)excluded++;
  c.comparisons=Object.entries(expected).map(([field,e])=>{let actual=parsed[field]??null;if(field==='headers'&&actual&&!Array.isArray(actual))actual=Object.entries(actual).flatMap(([name,values])=>(Array.isArray(values)?values:[values]).map(value=>({name,value})));const status=e.state==='unknown'?'unknown':e.state==='uncollected'?c.field_states[field]==='uncollected'?'match':'mismatch':e.state==='absent'?actual===null||actual===''||Array.isArray(actual)&&!actual.length?'match':'mismatch':JSON.stringify(e.value)===JSON.stringify(actual)?'match':'mismatch';const source=parsed.raw_source_spans?.[field==='uri'?'path':field]||[];return{field,expected:e,actual,status,source_spans:source.map(([start,end])=>({start,end}))};});
  all.push(...c.comparisons);roles[c.role].push(...c.comparisons);if(scope){selected.push(...c.comparisons);selectedRoles[c.role].push(...c.comparisons);}
  if(c.role==='holdout')for(const g of chosen.filter(g=>c.group_ids.includes(g.group_id))){const required=g.rule.content_scope==='body_only'?['body']:['method','uri'];if(required.every(field=>expected[field]?.state==='present'&&c.comparisons.some(row=>row.field===field&&row.status==='match')))covered.add(g.rule_id);}
 }
 const counted=v2Counts(selected),minimum=chosen.every(g=>covered.has(g.rule_id));s.validation_summary={completed:true,...v2Counts(all),authoring:v2Counts(roles.authoring),holdout:v2Counts(roles.holdout),...Object.fromEntries(Object.entries(counted).map(([key,value])=>['selected_'+key,value])),selected_authoring:v2Counts(selectedRoles.authoring),selected_holdout:v2Counts(selectedRoles.holdout),source_error_count:0,regression_count:0,edge_case_count:8,edge_case_failures:0,authoring_unqualified_count:0,required_rule_count:chosen.length,holdout_rule_count:covered.size,minimum_holdout_fields_confirmed:minimum,format_confirmations_complete:true,excluded_case_count:excluded,unimproved_case_count:excluded,unexpected_selected_match_count:0,ready:minimum&&counted.field_total>0&&!counted.field_mismatches};s.preview=null;s.status='validated';
}
export async function request(path,options={}){
 const url=new URL(path,'https://fixture.invalid'), caseId=url.pathname.split('/cases/')[1];
 if(caseId){
  const session=v2Read(), item=session.cases.find(row=>row.case_id===caseId);
  wb.reads.push({path:url.pathname,method:'GET'});
  if(String(session.revision)!==url.searchParams.get('expected_revision'))v2Error('parser_workbench_revision_conflict',409);
  if(!item || item.heldout_hidden)v2Error('parser_holdout_hidden',422);
  return {revision:session.revision,case:item,expectation:session.expectations.find(row=>row.case_id===item.case_id)||null};
 }
 const result=await workbenchRequest(url.pathname,options);
 if(url.searchParams.get('view')!=='summary'||result?.workbench_version!==2)return result;
 const {cases,preview,expectations,...rest}=result;
 return {...rest,view:'summary',cases:cases.map(({raw_payload,candidate,baseline,rule_diagnostics,comparisons,...metadata})=>metadata),
  preview:preview?{authoring_only:preview.authoring_only,case_count:preview.items?.length||0}:null,
  expectations:expectations.map(({case_id,fields})=>({case_id,fields:Object.fromEntries(Object.entries(fields).map(([field,value])=>[field,{state:value.state}]))}))};
}
async function workbenchRequest(path,options={}){const base='/api/v1/admin/parser-workbench',payload=options.body?JSON.parse(options.body):{};if(path===base+'/catalog'){const value=await legacyWorkbenchRequest(path,options);value.normalization_contract=v2Contract;value.dataset_versions[0].item_count=v2Cases.length;value.test_runs[0].item_count=v2Cases.length;value.rules[0].content_scope='http_request';return value;}
if(path.startsWith(base+'/rules/'))return {rule:v2Rule('http_request'),normalization_contract:v2Contract};
if(path===base+'/source-preview'){const offset=payload.offset??0,limit=payload.limit??50;return {items:v2Cases.slice(offset,offset+limit).map(c=>({case_id:c.case_id,case_name:c.case_name,waf_vendor:c.waf_vendor,parser_status:'partial',recommended:true})),total:v2Cases.length,offset,limit,scanned_count:v2Cases.length,scan_limited:false,recommended_case_ids:v2Cases.map(c=>c.case_id),limits:{max_cases:100,scan_limit:1000},recommendation:{strategy:'fixture',status_counts:{partial:v2Cases.length}}};}
if(path===base+'/sessions'&&options.method==='POST'){await legacyWorkbenchRequest(path,options);wb.partialFailureInjected=false;wb.session={...wb.session,workbench_version:payload.workbench_version,normalization_contract:v2Contract,cases:JSON.parse(JSON.stringify(v2Cases)),source_summary:{...wb.session.source_summary,selected_count:v2Cases.length,source_total:v2Cases.length},split_summary:{authoring_count:5,holdout_count:2},groups:[],selected_group_ids:null,unclassified_case_ids:[id(655)],group_attempts:[]};return v2Read();}
if(!wb.session||wb.session.workbench_version!==2)return legacyWorkbenchRequest(path,options);wb.reads.push({path,method:options.method||'GET'});if(path.endsWith('/jobs'))return{items:JSON.parse(JSON.stringify(wb.session.jobs))};if(!options.method||options.method==='GET')return v2Read();wb.writes.push({path,payload});if(payload.expected_revision!==wb.session.revision)throw Error('parser_workbench_revision_conflict');
if(path.endsWith('/discover')){const s=wb.session;s.groups=v2Groups();s.groups_confirmed=false;s.revision++;const job={id:id(671+2*s.jobs.length),workbench_id:s.id,session_revision:s.revision,profile_id:payload.profile_id,kind:'format_discovery',status:'completed',created_at:date};s.jobs.unshift(job);return job;}
if(path.endsWith('/groups')){if(wb.session.rules_locked)v2Error('parser_holdout_rules_locked');wb.session.groups=payload.groups.map(g=>{const prior=wb.session.groups.find(row=>row.group_id===g.group_id),changed=prior&&(JSON.stringify(prior.case_ids)!==JSON.stringify(g.case_ids)||prior.waf_vendor!==g.waf_vendor);return{...g,rule_id:g.group_id,...(prior?.generation_status?{generation_status:prior.generation_status}:{}),...(changed?{format_confirmation:{scope:false,framing:false}}:{})};});if(wb.session.selected_group_ids?.some(gid=>!wb.session.groups.some(g=>g.group_id===gid)))wb.session.selected_group_ids=null;wb.session.groups_confirmed=true;wb.session.unclassified_case_ids=payload.unclassified_case_ids||[];wb.session.preview=null;wb.session.validation_summary=null;wb.session.revision++;return v2Read();}
if(path.endsWith('/selection')){const s=wb.session,ids=payload.selected_group_ids;if(s.rules_locked)v2Error('parser_holdout_rules_locked');if(!Array.isArray(ids)||!ids.length||ids.length>20||ids.length!==new Set(ids).size||ids.some(gid=>!s.groups.some(g=>g.group_id===gid)))v2Error('parser_rule_selection_invalid',422);const chosen=s.groups.filter(g=>ids.includes(g.group_id));if(!s.groups_confirmed||chosen.some(g=>!g.rule||g.generation_status==='failed'))v2Error('parser_generated_rules_required');const ordered=chosen.map(g=>g.group_id);if(JSON.stringify(s.selected_group_ids)!==JSON.stringify(ordered)){s.selected_group_ids=ordered;s.validation_summary=null;s.preview=null;s.status='generated';s.revision++;}return v2Read();}
if(path.endsWith('/generate')){
 const s=wb.session,before=JSON.parse(JSON.stringify(s));if(s.rules_locked)v2Error('parser_holdout_rules_locked');const ids=payload.group_ids;if(ids&&(!Array.isArray(ids)||!ids.length||new Set(ids).size!==ids.length||ids.some(gid=>!s.groups.some(g=>g.group_id===gid))))v2Error('parser_group_membership_invalid',422);
 const selected=s.groups.filter(g=>ids?ids.includes(g.group_id):!g.rule||g.generation_status==='failed');if(!selected.length)v2Error('parser_generation_selection_empty',422);let failed=false;
 for(const g of selected){
  const previous=s.group_attempts.find(row=>row.group_id===g.group_id),attempts=[...(previous?.attempts||[])],value=v2Rule(g.group_id==='http'?'http_request':'body_only',g.group_id==='body-tail'?{kind:'terminal_marker',value:'/@/'}:{kind:'none'});
  if(v2PartialScenario&&g.group_id==='body-tail'&&!wb.partialFailureInjected){wb.partialFailureInjected=true;failed=true;delete g.rule;g.generation_status='failed';attempts.push({attempt:attempts.length+1,stage:'authoring',code:'parser_workbench_authoring_failed',proposal:null,failed_sample_ids:g.case_ids,issues:[{field:'match',type:'parser_prefix_mismatch'}]});}
  else{g.rule=value;g.generation_status='generated';if(v2CodeFirstScenario&&g.group_id==='http'){g.proposal_source='code';attempts.push({attempt:null,stage:'authoring',code:'ok',operation:'code_http_draft',proposal_source:'code',proposal:value,failed_sample_ids:[]});}else attempts.push({attempt:attempts.length+1,stage:'authoring',code:'ok',proposal:value,failed_sample_ids:[]});}
  const entry={group_id:g.group_id,status:g.generation_status,attempts,...(v2CodeFirstScenario?{proposal_source:g.group_id==='http'?'code':'model'}:{})};if(previous)s.group_attempts.splice(s.group_attempts.indexOf(previous),1,entry);else s.group_attempts.push(entry);
 }
 s.validation_summary=null;s.preview=null;s.status=failed?'groups_confirmed':'generated';s.revision++;const job={id:id(672+2*s.jobs.length),workbench_id:s.id,session_revision:s.revision,profile_id:payload.profile_id,kind:'rule_generation',status:failed?'failed':'completed',error_code:failed?'parser_workbench_authoring_failed':null,created_at:date};s.jobs.unshift(job);
 const codeOnly=v2CodeFirstScenario&&selected.every(g=>g.group_id==='http');
 if(v2ProgressScenario||codeOnly){
  const selectedCases=v2Cases.filter(c=>c.role==='authoring'&&selected.some(g=>g.case_ids.includes(c.case_id))),total=selectedCases.length;
  const statuses=(checked,failIndex=-1)=>selectedCases.map((c,i)=>({case_id:c.case_id,status:i>=checked?'pending':i===failIndex?'failed':'passed',match_status:i>=checked?'unknown':i===failIndex?'not_matched':'matched',extraction_status:i>=checked?'unknown':'success',recognition_status:i>=checked?'unknown':i===failIndex?'failed':'qualified',source_valid:i<checked,...(i===failIndex?{code:'parser_rule_not_matched',match_code:'parser_prefix_mismatch',extraction_code:'ok',recognition_code:'parser_request_not_qualified',warning_codes:['request_protocol_not_recognized','headers_terminator_missing','escaped_line_endings_not_decoded']}:{})}));
  const frame=(sequence,phase,checked,failedCount=0,attempt=1)=>({schema_version:'parser-authoring-progress-v1',sequence,phase,group_id:selected[0].group_id,group_index:1,group_total:selected.length,attempt:codeOnly?0:attempt,...(v2CodeFirstScenario?{proposal_source:codeOnly?'code':'model'}:{}),checked,total,passed:checked-failedCount,failed:failedCount,regrouped_group_count:0,remaining_call_budget:8,cases:statuses(checked,failedCount?Math.min(2,checked-1):-1)});
  const frames=codeOnly?[frame(0,'checking',0),frame(1,'checking',total),frame(2,'completed',total)]:[frame(0,'generating',0),frame(1,'checking',Math.min(1,total)),frame(2,'checking',Math.min(2,total),total>1?1:0),frame(3,'correcting',0,0,2),frame(4,'checking',total,total?1:0,2),frame(5,'regrouping',total,total?1:0,2),frame(6,'rechecking',total,failed?1:0,3),frame(7,failed?'partial':'completed',total,failed?1:0,3)];
  if(v2IterativeScenario){
   const all=v2Cases.filter(c=>c.role==='authoring'),outcomes=new Map(all.map(c=>[c.case_id,{case_id:c.case_id,status:'pending',match_status:'unknown',extraction_status:'unknown',recognition_status:'unknown',source_valid:false}]));
   for(const f of frames){
    if(['checking','rechecking','completed','partial'].includes(f.phase))for(const g of selected){
     const rows=f.cases.filter(c=>g.case_ids.includes(c.case_id)),qualified=rows.length===g.case_ids.length&&rows.every(c=>c.status==='passed');
     for(const row of rows)if(qualified||row.status==='failed')outcomes.set(row.case_id,JSON.parse(JSON.stringify(row)));
    }
    const values=[...outcomes.values()],passed=values.filter(c=>c.status==='passed').length,failures=values.filter(c=>c.status==='failed').length;
    f.global_progress={schema_version:'parser-iterative-progress-v1',scope:'authoring',total:all.length,passed,failed:failures,unchecked:all.length-passed-failures,remaining:all.length-passed,round:f.sequence>=6?2:f.sequence>=5?1:0,max_rounds:2,call_count:Math.min(f.sequence,4),call_limit:selected.length+18,target_total:total,stop_reason:f.phase==='partial'?'no_improvement':f.phase==='completed'?'completed':null,cases:JSON.parse(JSON.stringify(values))};
   }
   s.iterative_authoring={schema_version:'parser-iterative-authoring-v1',job_id:job.id,round_count:2,lineage:[],stops:failed?[{round:2,code:'no_improvement'}]:[]};
  }
  const callSummary=v2CodeFirstScenario?{call_count:selected.filter(g=>g.group_id!=='http').length}:{};
  const completed=JSON.parse(JSON.stringify(s));completed.revision++;completed.jobs[0]={...job,workbench_id:s.id,session_revision:before.revision+1,summary:{...callSummary,applied_revision:completed.revision,progress:frames.at(-1)}};
  if(codeOnly&&!v2ProgressScenario){wb.session=completed;return JSON.parse(JSON.stringify(completed.jobs[0]));}
  wb.session={...before,revision:before.revision+1,status:'generating',jobs:[{...job,workbench_id:s.id,session_revision:before.revision+1,status:'running',summary:{...callSummary,progress:frames[0]}},...before.jobs]};
  wb.pendingParserProgress={frames,index:0,completed};
  wb.advanceParserProgress=()=>{const p=wb.pendingParserProgress;if(!p)return false;p.index=Math.min(p.frames.length-1,p.index+1);if(p.index===p.frames.length-1){wb.session=p.completed;wb.pendingParserProgress=null;}else wb.session.jobs[0].summary.progress=p.frames[p.index];return p.frames[p.index].phase;};
  return JSON.parse(JSON.stringify(wb.session.jobs[0]));
 }
 return job;
}
if(path.endsWith('/preview')){if(wb.session.rules_locked)v2Error('parser_holdout_rules_locked');const s=wb.session,previousRevision=s.revision;const progressJob=s.jobs.find(job=>['completed','failed','canceled'].includes(job.status)&&job.summary?.progress&&(job.summary.progress_revision===previousRevision||job.summary.applied_revision===previousRevision||job.session_revision===previousRevision));v2Preview();s.revision++;if(progressJob)progressJob.summary.progress_revision=s.revision;return v2Read();}
if(path.endsWith('/expectations')){for(const item of payload.items){const c=wb.session.cases.find(c=>c.case_id===item.case_id);if(c?.role==='holdout'&&!wb.session.rules_locked)v2Error('parser_holdout_hidden',422);const at=wb.session.expectations.findIndex(row=>row.case_id===item.case_id);if(at<0)wb.session.expectations.push(item);else wb.session.expectations[at]=item;}wb.session.validation_summary=null;wb.session.revision++;return v2Read();}
if(path.endsWith('/validate')){v2Validate();wb.session.revision++;return v2Read();}
if(path.endsWith('/save-candidate')){
 const s=wb.session;
 if(v2AuthoringSaveScenario&&payload.review_scope==='authoring'){
  const review=v2WorkflowSummary(s);
  if(!review.can_save_authoring||review.authoring_selection_required)v2Error('parser_workbench_authoring_review_required');
  s.saved_review_scope='authoring';
 }else{
  if(!s.validation_summary?.ready)v2Error('parser_workbench_validation_required');
  if(v2AuthoringSaveScenario&&s.saved_review_scope==='authoring'){
   if(payload.name!==s.candidate_name)s.candidate_version_id=id(669);
   s.saved_review_scope='independent';
  }
 }
 s.candidate_version_id??=id(670);
 s.candidate_name=payload.name;s.status='saved';s.revision++;return v2Read();
}
throw Error('unsupported v2 fixture path');}
`;
}

export function parserWorkbenchV2PartialFixture() {
  return parserWorkbenchV2Fixture({ partial: true });
}
