import { useEffect, useRef, useState } from "react";
import { useConsolePreferences } from "./consolePreferences.jsx";
import DataTable from "./DataTable.jsx";
import Pagination from "./Pagination.jsx";
import Dialog from "./Dialog.jsx";
import TextInspector from "./TextInspector.jsx";
import NavigationAction from "./NavigationAction.jsx";
import { SettingsPageActions, SettingsSummary } from "./SettingsWorkspace.jsx";
import LegacyParserManagement from "./LegacyParserManagement.jsx";
import ParserWorkbenchInput from "./ParserWorkbenchInput.jsx";
import ParserWorkbenchGroups from "./ParserWorkbenchGroups.jsx";
import ParserWorkbenchReview from "./ParserWorkbenchReview.jsx";
import ParserWorkbenchJobs from "./ParserWorkbenchJobs.jsx";
import ParserWorkbenchV2Review from "./ParserWorkbenchV2Review.jsx";
import ParserAdvancedEdit, { parserAdvancedGroupsPayload } from "./ParserAdvancedEdit.jsx";
import ParserQuickReviewEdit from "./ParserQuickReviewEdit.jsx";
import ParserLogGroups from "./ParserLogGroups.jsx";
import ParserSourcePager from "./ParserSourcePager.jsx";
import ParserNormalizationContract from "./ParserNormalizationContract.jsx";
import { parserWorkflowText, parserWorkflowPhases } from "./parserWorkflow.js";
import { SCOPE_WORDS } from "./parserWorkbenchV2.js";
import { parserWorkbenchApi as api } from "./parserWorkbenchApi.js";
import { parserSessionBusy, parserWorkbenchError } from "./parserWorkbench.js";
import { mergeParserLiveJobs, parserJobsStillRunning, parserGenerationFinished, PARSER_AUTO_REGROUP_LIMITS } from "./parserAuthoringProgress.js";
import { startVisiblePolling } from "./visiblePolling.js";
import "./parserManagement.css";
import "./parserSimpleFlow.css";

const stepNames = { data: ["입력 선택", "Choose inputs"], formats: ["형식 확인 / 규칙 생성", "Formats / rules"], verify: ["원문 대조 / 파싱 검증", "Review / validate"] };

export function ParserRuleCatalog({ catalog, loading, error, onRetry, onCreate }) {
  const { locale } = useConsolePreferences(), w = (ko, en) => locale === "en" ? en : ko;
  const [vendor, setVendor] = useState(""), [query, setQuery] = useState(""), [offset, setOffset] = useState(0), [selected, setSelected] = useState(null);
  const [definition, setDefinition] = useState(null), [detailError, setDetailError] = useState(""), [detailLoading, setDetailLoading] = useState(false);
  useEffect(() => {
    setDefinition(null); setDetailError("");
    if (!selected) return;
    const controller = new AbortController(); setDetailLoading(true);
    api.rule(selected.version_id, selected.rule_id, { signal: controller.signal }).then(value => { if (!controller.signal.aborted) setDefinition(value); }).catch(err => { if (!controller.signal.aborted) setDetailError(parserWorkbenchError(err, locale === "en")); }).finally(() => { if (!controller.signal.aborted) setDetailLoading(false); });
    return () => controller.abort();
  }, [selected, locale]);
  const rules = catalog?.rules || [], vendors = [...new Set(rules.map(rule => rule.waf_vendor).filter(Boolean))].sort((left, right) => left.localeCompare(right, locale === "en" ? "en" : "ko"));
  const rows = rules.filter(rule => (!vendor || rule.waf_vendor === vendor) && `${rule.name} ${rule.waf_vendor}`.toLocaleLowerCase().includes(query.toLocaleLowerCase()));
  const methods = { raw_payload: w("payload 전체", "Whole payload"), between_markers: w("시작 / 종료 표식", "Start / end markers"), json_string: w("JSON 키", "JSON key"), regex_capture: w("제한된 정규식", "Bounded regex") };
  return <section className="panel pw-rule-catalog" aria-busy={loading}>
    <SettingsPageActions><button type="button" className="primary" disabled={loading || !catalog} onClick={onCreate}>{w("파서 만들기", "Create parser")}</button></SettingsPageActions>
    <div className="pw-section-heading"><div><h2>{w("벤더별 파서", "Parsers by vendor")}</h2><p>{w("같은 벤더라도 로그 모양이 다르면 읽는 방법을 따로 저장합니다.", "Keep separate rules for different formats, even for the same vendor.")}</p></div></div>
    <div className="pw-catalog-filters"><label>{w("벤더", "Vendor")}<select value={vendor} onChange={event => { setVendor(event.target.value); setOffset(0); }}><option value="">{w("모든 벤더", "All vendors")}</option>{vendors.map(value => <option key={value} value={value}>{value}</option>)}</select></label><label>{w("설정 검색", "Find settings")}<input type="search" maxLength={120} value={query} onChange={event => { setQuery(event.target.value); setOffset(0); }} placeholder={w("이름 또는 벤더", "Name or vendor")} /></label><button type="button" className="secondary" onClick={onRetry}>{w("새로고침", "Refresh")}</button></div>
    {error ? <p className="error" role="alert">{error}</p> : <><DataTable label={w("파서 목록", "Parser list")} data={rows.slice(offset, offset + 6)} getRowId={row => `${row.version_id}:${row.rule_id}`} columns={[
      { id: "name", header: w("이름", "Name"), width: "32%", render: row => <button type="button" className="text-button" onClick={() => setSelected(row)}>{row.name}</button> },
      { id: "waf_vendor", header: w("벤더", "Vendor"), render: row => row.waf_vendor || w("미기록", "Not recorded") },
      { id: "scope", header: w("수집 범위", "Scope"), render: row => SCOPE_WORDS[row.content_scope] ? w(...SCOPE_WORDS[row.content_scope]) : w("HTTP 요청 / 이전 규칙", "HTTP request / legacy rule") },
      { id: "method", header: w("추출 방식", "Extraction"), render: row => methods[row.method] || w("상세에서 확인", "See details") },
      { id: "version_name", header: w("저장 버전", "Saved version"), render: row => row.version_name || "—" },
      { id: "use", header: w("사용 상태", "Use"), render: row => row.in_production === true ? <span className="pw-pill production">{w("운영 사용 중", "In Production")}</span> : row.in_production === false ? <span className="pw-pill">{w("저장됨", "Saved")}</span> : "—" },
    ]} empty={loading ? w("파서를 불러오는 중…", "Loading parsers…") : vendor || query ? w("조건에 맞는 파서가 없습니다.", "No matching parsers.") : w("저장된 파서가 없습니다. 로그를 선택해 새 파서를 생성하세요.", "No parsers are saved. Choose logs to generate a new parser.")} /><Pagination total={rows.length} limit={6} offset={offset} onOffsetChange={setOffset} label={w("파서 목록 페이지", "Parser list pages")} /></>}
    <Dialog open={Boolean(selected)} title={w("규칙 상세", "Rule details")} onClose={() => setSelected(null)} className="parser-dialog">{detailLoading ? <p role="status">{w("열람 이력을 기록하고 규칙을 불러오는 중…", "Recording access and loading the rule…")}</p> : detailError ? <p className="error" role="alert">{detailError}</p> : definition ? <><p>{w("저장 당시의 규칙을 읽기 전용으로 표시합니다. 운영 설정을 변경하지 않습니다.", "The saved rule is read only. Viewing it does not change Production.")}</p><TextInspector value={definition} label={w("저장한 규칙", "Saved rule")} /></> : null}</Dialog>
  </section>;
}

export function ParserRecentWork({ sessions, onOpen }) {
  const { locale } = useConsolePreferences(), w = (ko, en) => locale === "en" ? en : ko;
  const [offset, setOffset] = useState(0), limit = 5;
  const currentOffset = Math.min(offset, Math.max(0, Math.ceil(sessions.length / limit) - 1) * limit);
  return <section className="panel pw-task-list"><div className="pw-section-heading"><div><h3>{w("파서 생성 작업", "Parser work")}</h3><p>{w("작업을 이어서 진행하거나 저장 기록을 확인하세요. 정확한 완료 조건과 남은 항목은 상세에서 확인합니다.", "Continue work or inspect saved records. Detail shows authoritative completion requirements and remaining items.")}</p></div></div><DataTable label={w("파서 작업", "Parser work")} data={sessions.slice(currentOffset, currentOffset + limit)} columns={[
    { id: "name", header: w("작업", "Work"), width: "32%", render: row => <button type="button" className="text-button" onClick={() => onOpen(row)}>{row.name}</button> },
    { id: "state", header: w("작업 기록", "Work record"), render: row => <span className="pw-task-row-status">{row.workflow_summary ? parserWorkflowText(row.workflow_summary, locale === "en").title : row.status === "saved" ? w("저장 기록 있음", "Saved record exists") : ["generating", "discovering"].includes(row.status) ? w("모델 작업 기록 있음", "Model job recorded") : w("상세에서 상태 확인", "Inspect current status in detail")}</span> },
    { id: "updated_at", header: w("최근 변경", "Updated"), render: row => row.updated_at ? new Date(row.updated_at).toLocaleString() : "—" },
    { id: "next", header: w("다음 행동", "Next action"), render: row => <button type="button" className="secondary" onClick={() => onOpen(row)}>{w("작업 상세 / 계속하기", "Open / continue work")}</button> },
  ]} /><Pagination total={sessions.length} limit={limit} offset={currentOffset} onOffsetChange={setOffset} label={w("규칙 작업 페이지", "Rule work pages")} /></section>;
}

export default function ParserWorkbench({ route: controlledRoute, onNavigate }) {
  const { locale } = useConsolePreferences(), w = (ko, en) => locale === "en" ? en : ko;
  const mounted = useRef(true), mutation = useRef(false), title = useRef(null);
  const [localRoute, setRoute] = useState({ view: "list" }), [catalog, setCatalog] = useState(null), [catalogError, setCatalogError] = useState(""), [catalogLoading, setCatalogLoading] = useState(true), [revision, reload] = useState(0);
  const [session, setSession] = useState(null), [sessionLoading, setSessionLoading] = useState(false), [busy, setBusy] = useState(false), [error, setError] = useState(""), [notice, setNotice] = useState("");
  const [modelAction, setModelAction] = useState(null), [profileId, setProfileId] = useState(""), [consent, setConsent] = useState(false), [pollStopped, setPollStopped] = useState(false);
  const [modelGroups, setModelGroups] = useState(null);
  const [autoRegroup, setAutoRegroup] = useState(true);
  const [progressDialogOpen, setProgressDialogOpen] = useState(false);
  const [advancedGroupId, setAdvancedGroupId] = useState("");
  const [quickEdit, setQuickEdit] = useState(null);
  const returnToExtraction = useRef(null), modelTarget = useRef(null), currentRoute = useRef(null), groupDrafts = useRef(new Map());
  const [groupsDirty, setGroupsDirty] = useState(false), [discardRoute, setDiscardRoute] = useState(null);
  const [formatsOpen, setFormatsOpen] = useState(false), [jobsOpen, setJobsOpen] = useState(false), [samplesOpen, setSamplesOpen] = useState(false), [groupsDiscard, setGroupsDiscard] = useState(false), [improvement, setImprovement] = useState(null);
  const viewport = useRef(null);
  const route = controlledRoute || localRoute, step = route.step || "data";
  currentRoute.current = route;
  const performNavigate = value => { setGroupsDirty(false); if (onNavigate) onNavigate(value); else setRoute(value); };
  const navigate = value => { if (groupsDirty) setDiscardRoute(value); else performNavigate(value); };
  useEffect(() => { mounted.current = true; return () => { mounted.current = false; }; }, []);
  useEffect(() => {
    if (route.view === "legacy") return;
    const controller = new AbortController(); setCatalogLoading(true); setCatalogError("");
    api.catalog({ signal: controller.signal }).then(value => { if (!controller.signal.aborted) setCatalog(value); }).catch(err => { if (!controller.signal.aborted) setCatalogError(parserWorkbenchError(err, locale === "en")); }).finally(() => { if (!controller.signal.aborted) setCatalogLoading(false); });
    return () => controller.abort();
  }, [revision, locale, route.view === "legacy"]);
  useEffect(() => {
    setError(""); setNotice(""); title.current?.focus({ preventScroll: true });
    if (route.view !== "session" || !route.sessionId) { setSession(null); return; }
    const controller = new AbortController();
    const changingSession = session?.id !== route.sessionId;
    setSessionLoading(changingSession); if (changingSession) setSession(null);
    api.session(route.sessionId, { signal: controller.signal }).then(value => { if (!controller.signal.aborted) setSession(value); }).catch(err => { if (!controller.signal.aborted) setError(parserWorkbenchError(err, locale === "en")); }).finally(() => { if (!controller.signal.aborted) setSessionLoading(false); });
    return () => controller.abort();
  }, [route.view, route.sessionId, revision]);
  useEffect(() => { title.current?.focus({ preventScroll: true }); }, [step]);
  useEffect(() => { setProgressDialogOpen(false); }, [route.view, route.sessionId]);
  useEffect(() => {
    if (returnToExtraction.current && (route.view !== "session" || route.sessionId !== returnToExtraction.current.sessionId || step !== returnToExtraction.current.resumeStep)) returnToExtraction.current = null;
    if (modelTarget.current && (route.view !== "session" || route.sessionId !== modelTarget.current)) {
      modelTarget.current = null; setModelAction(null); setModelGroups(null); setConsent(false);
    }
  }, [route.view, route.sessionId, step]);
  useEffect(() => {
    if (!groupsDirty) return;
    const warn = event => { event.preventDefault(); event.returnValue = ""; };
    window.addEventListener("beforeunload", warn);
    return () => window.removeEventListener("beforeunload", warn);
  }, [groupsDirty]);
  useEffect(() => {
    const element = viewport.current;
    if (!element || typeof window === "undefined") return;
    const measure = () => {
      let trailingSpace = 18;
      for (let parent = element.parentElement; parent && parent !== document.body; parent = parent.parentElement) trailingSpace += parseFloat(getComputedStyle(parent).paddingBottom) || 0;
      element.style.setProperty("--pw-workspace-height", `${Math.max(240, window.innerHeight - element.getBoundingClientRect().top - trailingSpace)}px`);
    };
    const observer = typeof ResizeObserver !== "undefined" ? new ResizeObserver(measure) : null;
    observer?.observe(element.parentElement || element); window.addEventListener("resize", measure); measure();
    return () => { observer?.disconnect(); window.removeEventListener("resize", measure); };
  }, [route.view, session?.workbench_version]);
  const active = parserSessionBusy(session);
  useEffect(() => {
    if (!session?.id || !active) return;
    const targetId = session.id, targetRevision = session.revision;
    setPollStopped(false);
    const stop = startVisiblePolling(async signal => {
      const jobs = await api.jobs(targetId, { signal });
      if (signal.aborted || currentRoute.current?.sessionId !== targetId) return false;
      setPollStopped(false);
      const running = parserJobsStillRunning(jobs.items, targetId, targetRevision);
      if (running) setSession(previous => previous?.id === targetId && previous.revision === targetRevision
        ? mergeParserLiveJobs(previous, jobs.items) : previous);
      else {
        // Refresh the source workspace only after completion. Updating just
        // jobs while active keeps selection, edits and reader scroll intact.
        const value = await api.session(targetId, { signal });
        if (!signal.aborted && currentRoute.current?.sessionId === targetId) setSession(previous =>
          previous?.id === targetId && previous.revision === targetRevision ? value : previous);
      }
      return running;
    }, { interval: null, activeInterval: 2500, onError: () => setPollStopped(true) });
    return stop;
  }, [session?.id, session?.revision, active]);
  async function action(callback) {
    if (mutation.current) return false; mutation.current = true; setBusy(true); setError(""); setNotice("");
    try { await callback(); return true; } catch (err) { if (mounted.current) setError(parserWorkbenchError(err, locale === "en")); return false; } finally { mutation.current = false; if (mounted.current) setBusy(false); }
  }
  async function refresh() {
    const targetId = session.id, value = await api.session(targetId);
    if (mounted.current && currentRoute.current?.view === "session" && currentRoute.current.sessionId === targetId) setSession(value);
    return value;
  }
  const profiles = catalog?.model_profiles || [], readyToVerify = session?.groups?.some(group => group.rule);
  const sessionRoute = next => navigate({ view: "session", sessionId: session.id, step: next });
  useEffect(() => {
    const pending = returnToExtraction.current;
    if (!session || !pending || busy || active || progressDialogOpen || session.id !== pending.sessionId || route.view !== "session" || route.sessionId !== session.id || step !== pending.resumeStep) return;
    if (pending.jobId && !session.jobs?.some(job => job.id === pending.jobId && !["pending", "running", "processing"].includes(job.status))) return;
    returnToExtraction.current = null;
    if (parserGenerationFinished(session, pending)) {
      // Local authoring-only inspection, never another model request or a
      // holdout reveal. Show the generated values immediately on arrival.
      void action(async () => {
        await api.preview(session.id, session.revision); await refresh();
        if (mounted.current && currentRoute.current?.view === "session" && currentRoute.current.sessionId === session.id && currentRoute.current.step === pending.resumeStep) performNavigate({ view: "session", sessionId: session.id, step: "formats" });
      });
    }
  }, [session, busy, active, progressDialogOpen, route.view, route.sessionId, step]);
  async function runModel() {
    if (!session || route.view !== "session" || route.sessionId !== session.id || modelTarget.current !== session.id || active || groupsDirty || session.rules_locked || !consent || !profiles.some(profile => profile.id === profileId)) return;
    await action(async () => {
      const payload = { profile_id: profileId, internal_data_confirmed: true, expected_revision: session.revision,
        ...(modelGroups?.length ? { group_ids: modelGroups } : {}),
        ...(modelAction !== "discover" && session.workbench_version === 2 ? { auto_regroup_failed: autoRegroup } : {}) };
      if (modelAction === "discover") await api.discover(session.id, payload);
      else {
        const groupIds = modelGroups?.length ? [...modelGroups] : (session.groups || []).filter(group => !group.rule || group.generation_status === "failed").map(group => group.group_id);
        const priorAttempts = Object.fromEntries((session.group_attempts || []).map(row => [row.group_id, row.attempts?.length || 0]));
        const job = await api.generate(session.id, payload);
        if (session.workbench_version === 2 && currentRoute.current?.view === "session" && currentRoute.current.sessionId === session.id) returnToExtraction.current = { sessionId: session.id, jobId: job?.id || null, groupIds, priorAttempts, resumeStep: currentRoute.current.step };
      }
      setModelAction(null); setModelGroups(null); modelTarget.current = null; setConsent(false); await refresh();
    });
  }
  function requestModel(kind, ids) { setFormatsOpen(false); if (kind === "discover" && session?.workbench_version === 2) sessionRoute("groups"); modelTarget.current = session?.id || null; setModelAction(kind); setModelGroups(ids || null); setConsent(false); }
  async function buildParser(groups, unclassified) {
    if (!session || active || session.rules_locked) return false;
    return action(async () => {
      const targetId = session.id;
      // Saving group moves and model authoring are distinct operations. The
      // next screen asks for transfer consent; no model is called by this save.
      const value = groups ? await api.groups(targetId, groups, session.revision, unclassified) : session;
      if (!mounted.current || currentRoute.current?.sessionId !== targetId) return;
      setSession(value); setGroupsDirty(false);
      const missing = (value.groups || []).filter(row => !row.rule || row.generation_status === "failed");
      if (!missing.length) {
        const inspected = await api.preview(targetId, value.revision);
        if (mounted.current && currentRoute.current?.sessionId === targetId) { setSession(inspected); performNavigate({ view: "session", sessionId: targetId, step: "formats" }); }
        return;
      }
      modelTarget.current = targetId; setModelAction("generate"); setConsent(false);
      setModelGroups(missing.map(row => row.group_id));
    });
  }
  async function validateGroups(ids) {
    return action(async () => {
      let value = session;
      const targetId = value.id;
      const adopt = updated => {
        if (mounted.current && currentRoute.current?.sessionId === targetId) setSession(updated);
      };
      if (!value.rules_locked && Array.isArray(ids)) {
        const saved = value.selected_group_ids;
        if (saved == null || JSON.stringify([...saved].sort()) !== JSON.stringify([...ids].sort())) {
          value = await api.selectGroups(targetId, ids, value.revision);
          adopt(value);
        }
      }
      // Always use the revision returned by the selection save. If validation
      // fails, retain that saved selection but never claim that checks passed.
      value = await api.validate(targetId, value.revision); adopt(value);
      if (mounted.current && currentRoute.current?.sessionId === targetId) performNavigate({ view: "session", sessionId: targetId, step: "verify" });
    });
  }
  async function saveGroupRule(groupId, rule) {
    return action(async () => {
      const payload = parserAdvancedGroupsPayload(session, groupId, rule);
      const value = await api.groups(session.id, payload.groups, session.revision, payload.unclassified);
      if (mounted.current && currentRoute.current?.sessionId === session.id) setSession(value);
      const inspected = await api.preview(session.id, value.revision);
      if (mounted.current && currentRoute.current?.sessionId === session.id) setSession(inspected);
    });
  }
  function improve() { setFormatsOpen(false); setImprovement({ ...session, improvement_from_session_id: session.id, improvement_parent_revision: session.revision }); navigate({ view: "new", step: "data" }); }
  const closeFormats = () => { if (busy) return; if (groupsDirty) setGroupsDiscard(true); else setFormatsOpen(false); };
  const currentV2 = route.view === "session" && session?.workbench_version === 2;
  const showLogGroups = currentV2 && (step === "groups" || step !== "verify" && !session.groups_confirmed);
  const phaseRecords = parserWorkflowPhases(session, locale === "en");
  const openExtraction = () => action(async () => { if (!session.rules_locked) { const inspected = await api.preview(session.id, session.revision); if (mounted.current && currentRoute.current?.sessionId === session.id) setSession(inspected); } if (currentRoute.current?.sessionId === session.id) sessionRoute("formats"); });
  const handleGroupTask = task => {
    if (busy || active || groupsDirty) return;
    if (task.kind === "group_logs") requestModel("discover");
    else if (task.kind === "generate_rules") requestModel("generate", task.group_id ? [task.group_id] : undefined);
    else if (["review_generation", "confirm_scope", "confirm_framing", "start_validation", "review_expected", "review_mismatch", "review_rule", "refresh_validation", "save_candidate"].includes(task.kind)) void openExtraction();
    else if (task.kind === "create_improvement") improve();
    else if (task.kind === "refresh") reload(value => value + 1);
  };
  if (route.view === "normalization") return <div className="parser-management parser-workbench"><ParserNormalizationContract contract={catalog?.normalization_contract} loading={catalogLoading} onBack={() => navigate({ view: "list" })} />{catalogError && <p className="error" role="alert">{catalogError}</p>}</div>;
  if (route.view === "legacy") return <div className="page-stack"><div className="pw-page-heading"><button className="back" type="button" onClick={() => navigate({ view: "list" })}>← {w("파서 관리", "Parser Management")}</button><p>{w("기존 버전과 비교, 개선안 및 확인 이력을 그대로 관리합니다.", "Manage legacy versions, comparisons, suggestions and review history.")}</p></div><LegacyParserManagement /></div>;
  return <div ref={viewport} className={`page-stack parser-management parser-workbench settings-workspace${currentV2 || route.view === "new" ? " pw-viewport-workbench" : ""}`}>
    {route.view === "list" ? <><h2 className="sr-only" ref={title} tabIndex={-1}>{w("벤더별 파서", "Parsers by vendor")}</h2><SettingsPageActions><NavigationAction onClick={() => navigate({ view: "legacy" })}>{w("이전 파서 / 비교 이력", "Legacy parsers / comparisons")}</NavigationAction></SettingsPageActions></> : <div className="pw-page-heading"><div><button className="back" type="button" onClick={() => navigate({ view: "list" })}>← {w("파서 목록", "Parser list")}</button><h2 ref={title} tabIndex={-1}>{session?.name || w("파서 만들기", "Create parser")}</h2><p>{w("원문은 보존합니다. 확인한 파싱 설정은 공식 테스트와 운영 반영 검토를 거쳐 적용합니다.", "Raw inputs are preserved. Reviewed parsing settings proceed through Official Test and Production Review.")}</p></div><div className="parser-actions"><NavigationAction onClick={() => navigate({ view: "legacy" })}>{w("이전 파서 / 비교 이력", "Legacy parsers / comparisons")}</NavigationAction>{route.view === "session" && <button type="button" className="secondary" disabled={busy || sessionLoading} onClick={() => reload(value => value + 1)}>{w("새로고침", "Refresh")}</button>}</div></div>}
    {error && <p className="error" role="alert">{error}</p>}{notice && <p className="notice" role="status">{notice}</p>}
    {route.view === "list" ? <><SettingsSummary label={w("조회된 규칙 현황", "Loaded rule summary")} items={[
      { label: w("벤더", "Vendors"), value: catalogLoading || catalogError ? null : new Set((catalog?.rules || []).map(rule => rule.waf_vendor).filter(Boolean)).size, note: w("조회된 규칙 기준", "Within the loaded rules") },
      { label: w("저장된 파서", "Saved parsers"), value: catalogLoading || catalogError ? null : catalog?.rules?.length, note: w("벤더별 여러 로그 모양 지원", "Multiple log layouts per vendor"), tone: "blue" },
      { label: w("운영 사용 파서", "Parsers in Production"), value: catalogLoading || catalogError ? null : (catalog?.rules || []).filter(rule => rule.in_production === true).length, note: w("운영에 승인된 파서", "Approved for Production"), tone: "teal" },
    ]} /><ParserRuleCatalog catalog={catalog} loading={catalogLoading} error={catalogError} onRetry={() => reload(value => value + 1)} onCreate={() => { setImprovement(null); navigate({ view: "new", step: "data" }); }} />{catalog?.sessions?.length > 0 && <ParserRecentWork sessions={catalog.sessions} onOpen={row => navigate({ view: "session", sessionId: row.id, step: "formats" })} />}</> : <>
      {currentV2 || route.view === "new" ? <ol className="pw-task-phases" aria-label={w("파서 만들기 순서", "Parser creation steps")}>{phaseRecords.map((record, index) => <li key={index} data-state={record.state} aria-current={record.current ? "step" : undefined}><span aria-hidden="true">{record.state === 2 ? "✓" : index + 1}</span><div>{record.label}<small className="pw-task-stage-status">{record.status}</small></div></li>)}</ol> : <ol className="pw-progress" aria-label={w("이전 파서 작업 순서", "Legacy parser steps")}>{Object.entries(stepNames).map(([name, labels], index) => <li key={name} aria-current={step === name ? "step" : undefined}><button type="button" disabled={!session || busy || active || groupsDirty || name === "verify" && !readyToVerify} onClick={() => sessionRoute(name)}><span>{index + 1}</span>{w(...labels)}</button></li>)}</ol>}
      {catalogError && <p className="error" role="alert">{catalogError} <button type="button" className="text-button" onClick={() => reload(value => value + 1)}>{w("다시 조회", "Retry")}</button></p>}
      {route.view === "new" ? <ParserWorkbenchInput catalog={catalog} improvement={improvement} busy={busy || catalogLoading} onSubmit={payload => action(async () => { const origin = currentRoute.current; const value = await api.createSession(payload); if (mounted.current && currentRoute.current === origin) { setSession(value); setImprovement(null); navigate({ view: "session", sessionId: value.id, step: "groups" }); modelTarget.current = value.id; setModelAction("discover"); setModelGroups(null); setConsent(false); } })} /> : sessionLoading ? <p role="status">{w("열람 이력을 기록하고 입력을 불러오는 중…", "Recording access and loading inputs…")}</p> : currentV2 ? <>
        {pollStopped && <p className="notice" role="status">{w("진행 정보를 갱신하지 못했습니다. 자동으로 다시 연결합니다. 서버 작업은 계속 진행됩니다.", "Progress could not be updated. Reconnecting automatically; the server job continues.")}</p>}
        {showLogGroups ? <ParserLogGroups key={session.id} session={session} busy={busy || active} profiles={profiles} onDirty={setGroupsDirty} onModel={requestModel} onBuildParser={buildParser} draftStore={groupDrafts.current} onTask={handleGroupTask} onSources={() => setSamplesOpen(true)} progressDialogOpen={progressDialogOpen} onProgressDialogOpenChange={setProgressDialogOpen}
          onContinue={openExtraction}
          onConfirm={(groups, unclassified) => action(async () => { await api.groups(session.id, groups, session.revision, unclassified); await refresh(); })} /> : <ParserWorkbenchV2Review unified session={session} validation={step === "verify"} busy={busy || active || groupsDirty}
          onManageFormats={(groupId, kind) => { if (["scope", "framing"].includes(kind)) setQuickEdit({ groupId, kind, revision: session.revision }); else { setAdvancedGroupId(typeof groupId === "string" ? groupId : ""); setFormatsOpen(true); } }} onManageGroups={() => sessionRoute("groups")} onJobs={() => setJobsOpen(true)} onModel={profiles.length ? requestModel : undefined} onImprove={improve} onContinue={() => sessionRoute("verify")} onBack={() => sessionRoute("groups")}
          onConfirmGroup={(groupId, flags) => action(async () => { const value = await api.groupConfirmation(session.id, groupId, { ...flags, expected_revision: session.revision }); if (mounted.current && currentRoute.current?.sessionId === session.id) setSession(value); const inspected = await api.preview(session.id, value.revision); if (mounted.current && currentRoute.current?.sessionId === session.id) setSession(inspected); })}
          onPreview={() => action(async () => { const value = await api.preview(session.id, session.revision); if (mounted.current && currentRoute.current?.sessionId === session.id) setSession(value); })}
          onRefresh={() => action(refresh)}
          onSources={() => setSamplesOpen(true)}
          progressDialogOpen={progressDialogOpen} onProgressDialogOpenChange={setProgressDialogOpen}
          onSaveExpectation={items => action(async () => { const value = await api.expectations(session.id, items, session.revision); if (mounted.current && currentRoute.current?.sessionId === session.id) setSession(value); })}
          onValidate={validateGroups}
          onSaveCandidate={payload => action(async () => { await api.saveCandidate(session.id, { ...payload, expected_revision: session.revision }); await refresh(); })} />}
        <Dialog open={formatsOpen} title={w("고급 편집", "Advanced edit")} onClose={closeFormats} className="parser-dialog pw-formats-dialog">
          {groupsDiscard && <div className="parser-form"><p>{w("저장하지 않은 파서 수정이 있습니다. 닫으면 수정 초안은 사라지고 저장된 파서는 유지됩니다.", "There are unsaved parser edits. Closing discards these edits but preserves the saved parser.")}</p><div className="parser-actions"><button type="button" className="secondary" onClick={() => setGroupsDiscard(false)}>{w("계속 작성", "Keep editing")}</button><button type="button" className="primary" onClick={() => { setGroupsDiscard(false); setFormatsOpen(false); setGroupsDirty(false); }} >{w("수정 버리고 닫기", "Discard edits and close")}</button></div></div>}<div hidden={groupsDiscard}>
            {error && <p className="error" role="alert">{error}</p>}
            {formatsOpen && <ParserAdvancedEdit initialGroupId={advancedGroupId} onDirty={setGroupsDirty} session={session} busy={busy || active} onClose={() => { setGroupsDirty(false); setFormatsOpen(false); }} onImprove={session.rules_locked ? improve : undefined} onModel={profiles.length ? requestModel : undefined}
              onSave={(groups, unclassified) => action(async () => { await api.groups(session.id, groups, session.revision, unclassified); await refresh(); })} />}
          </div>
        </Dialog>
        <Dialog open={Boolean(quickEdit)} title={quickEdit?.kind === "scope" ? w("수집된 내용 수정", "Edit collected content") : w("장비 표시 수정", "Edit device notation")} onClose={() => { if (!busy) setQuickEdit(null); }} className="parser-dialog">
          {quickEdit && <ParserQuickReviewEdit key={`${quickEdit.groupId}:${quickEdit.kind}`} group={session.groups?.find(row => row.group_id === quickEdit.groupId)} kind={quickEdit.kind} busy={busy || active || session.rules_locked || quickEdit.revision !== session.revision} onClose={() => setQuickEdit(null)} onSave={async rule => { if (quickEdit.revision !== session.revision) return false; const success = await saveGroupRule(quickEdit.groupId, rule); if (success) setQuickEdit(null); return success; }} />}
          {quickEdit && !busy && quickEdit.revision !== session.revision && <p className="error" role="alert">{w("저장된 내용이 변경되었습니다. 이 창을 닫고 최신 내용을 확인한 뒤 다시 수정하세요.", "The saved work has changed. Close this dialog, review the latest work and edit again.")}</p>}
          {error && <p className="error" role="alert">{error}</p>}
        </Dialog>
        <Dialog open={jobsOpen} title={w("파서 생성 작업 이력", "Parser authoring jobs")} onClose={() => setJobsOpen(false)} className="parser-dialog pw-jobs-dialog"><ParserWorkbenchJobs jobs={session.jobs} compact /></Dialog>
        <Dialog open={samplesOpen} title={w("고정한 샘플", "Frozen samples")} onClose={() => setSamplesOpen(false)} className="parser-dialog pw-paged-dialog"><p>{w("원문과 제안용 및 별도 검증용 문항은 접수 당시 고정했습니다. 입력을 바꾸려면 새 작업을 만드세요.", "Source cases and authoring/validation splits are frozen at creation. Start new work to change inputs.")}</p><ParserSourcePager value={JSON.stringify(session.source_summary, null, 2)} label={w("입력 범위", "Input scope")} /></Dialog>
      </> : session && <>
        <div className="pw-session-context"><span>{w("입력 고정됨", "Inputs frozen")}</span><span>{w("제안용", "Authoring")} <strong>{session.split_summary?.authoring_count ?? "—"}</strong></span><span>{w("별도 검증용", "Validation")} <strong>{session.split_summary?.holdout_count ?? "—"}</strong></span><span>{w("기존 결과 / 운영 변경 없음", "Existing results / Production unchanged")}</span></div>
        {active && <p className="pw-running" role="status">{w("내부 모델이 작업 중입니다. 완료하면 결과를 표시합니다.", "The internal model is working. Results appear when ready.")}</p>}{pollStopped && <p className="notice" role="status">{w("진행 정보를 갱신하지 못했습니다. 자동으로 다시 연결합니다. 서버 작업은 계속 진행됩니다.", "Progress could not be updated. Reconnecting automatically; the server job continues.")}</p>}
        <ParserWorkbenchJobs jobs={session.jobs} />
        {step === "data" ? <section className="panel"><h3>{w("고정한 입력", "Frozen inputs")}</h3><p>{w("입력을 바꾸려면 새 작업을 만드세요. 이 작업의 입력은 변경하지 않습니다.", "Start new work to change inputs. This source remains frozen.")}</p><TextInspector value={session.source_summary} label={w("입력 범위", "Input scope")} /><button type="button" className="primary" onClick={() => sessionRoute("formats")}>{w("형식 확인으로 계속", "Continue to formats")}</button></section> : step === "formats" ? <>
          <ParserWorkbenchGroups onDirty={setGroupsDirty} session={session} busy={busy || active || session.rules_locked} profiles={profiles} onModel={requestModel} onConfirm={(groups, unclassified) => action(async () => { await api.groups(session.id, groups, session.revision, unclassified); await refresh(); })} />
          {session.workbench_version === 2 && <ParserWorkbenchV2Review session={session} busy={busy || active || groupsDirty} onPreview={() => action(async () => { await api.preview(session.id, session.revision); await refresh(); })} onSaveExpectation={items => action(async () => { await api.expectations(session.id, items, session.revision); await refresh(); })} />}
          {readyToVerify && <div className="pw-next"><button type="button" className="primary" disabled={busy || active || groupsDirty} onClick={() => sessionRoute("verify")}>{session.workbench_version === 2 ? w("별도 검증으로 계속", "Continue to separate validation") : w("원문 대조 / 검증으로 계속", "Continue to review / validation")} →</button></div>}
        </> : session.workbench_version === 2 ? <ParserWorkbenchV2Review validation session={session} busy={busy || active} onSaveExpectation={items => action(async () => { await api.expectations(session.id, items, session.revision); await refresh(); })} onValidate={() => action(async () => { await api.validate(session.id, session.revision); await refresh(); })} onSaveCandidate={payload => action(async () => { await api.saveCandidate(session.id, { ...payload, expected_revision: session.revision }); await refresh(); reload(value => value + 1); })} /> : <ParserWorkbenchReview session={session} busy={busy || active} onSaveExpectation={items => action(async () => { await api.expectations(session.id, items, session.revision); await refresh(); })} onValidate={() => action(async () => { await api.validate(session.id, session.revision); await refresh(); })} onSaveCandidate={payload => action(async () => { await api.saveCandidate(session.id, { ...payload, expected_revision: session.revision }); await refresh(); reload(value => value + 1); })} />}
      </>}
    </>}
    <Dialog open={Boolean(discardRoute)} title={w("저장하지 않은 규칙 초안", "Unsaved rule draft")} onClose={() => setDiscardRoute(null)}><p>{w("확인하지 않은 규칙 수정이 있습니다. 나가면 이 수정 초안은 사라지며 저장된 설정은 유지됩니다.", "Unconfirmed edits will be discarded if you leave. Saved settings are retained.")}</p><div className="parser-actions"><button type="button" className="secondary" onClick={() => setDiscardRoute(null)}>{w("계속 작성", "Keep editing")}</button><button type="button" className="primary" onClick={() => { const nextRoute = discardRoute; groupDrafts.current.delete(session?.id); setDiscardRoute(null); performNavigate(nextRoute); }}>{w("수정 버리고 이동", "Discard edits and leave")}</button></div></Dialog>
    {!currentV2 && route.view !== "new" && <><div className="pw-contract-link"><NavigationAction onClick={() => navigate({ view: "normalization" })}>{w("정규화 기준", "Normalization contract")}</NavigationAction><span>{w("공통 결과 필드와 상태 / 읽기 전용", "Common result fields and states / read only")}</span></div><p className="pw-safety-footer">{w("후보 저장은 운영 반영이 아닙니다. 공식 테스트 → 운영 반영 검토 → 운영에 반영. 파싱 결과와 LLM 제안은 정오탐 정답으로 자동 사용하지 않습니다.", "Saving is not applying to Production. Official Test → Production Review → Apply to Production. Parsed values and model suggestions never become verdict Ground Truth automatically.")}</p></>}
    <Dialog open={Boolean(modelAction)} title={modelAction === "discover" ? w("로그 묶기", "Group logs") : w("파서 만들기", "Create parser")} onClose={() => { if (!busy) setModelAction(null); }}>
      <div className="parser-form">
        <p>{modelAction === "generate" && session?.workbench_version === 2
          ? w("코드로 먼저 규칙을 만들고 검사합니다. 처리하지 못한 그룹은 생성용 로그 전체의 원문과 Cookie를 내부 모델로 보내 보완합니다. 별도 검증용 로그와 참고 판정은 보내지 않습니다. 모델 보완에는 GPU와 처리 시간이 사용됩니다.", "Code prepares and checks rules first. For unsupported groups, all authoring inputs and cookies in that group are sent to the internal model for assistance. Held-out inputs and reference verdicts are excluded. Model assistance uses GPU resources and processing time.")
          : w("제안용 문항의 원문과 Cookie를 내부 모델로 보냅니다. 별도 검증용 문항과 기대 판정은 보내지 않습니다. GPU와 처리 시간이 사용됩니다.", "Authoring inputs and cookies are sent to the internal model. Validation cases and expected verdicts are excluded. This uses GPU resources and processing time.")}</p>
        <label>{w("검증된 내부 vLLM", "Validated internal vLLM")}<select value={profileId} disabled={busy} onChange={event => { setProfileId(event.target.value); setConsent(false); }}><option value="">{w("모델 선택", "Select model")}</option>{profiles.map(profile => <option key={profile.id} value={profile.id}>{profile.name}</option>)}</select></label>
        {modelAction === "generate" && session?.workbench_version === 2 && <div className="pw-auto-regroup-option">
          <label className="checkbox-row"><input type="checkbox" checked={autoRegroup} disabled={busy} onChange={event => { setAutoRegroup(event.target.checked); setConsent(false); }} />{w("실패한 로그 자동 분리 후 다시 생성", "Automatically regroup failed logs and generate again")}</label>
          <p>{w(`기존 교정 후에도 규칙 적용에 실패한 로그를 최대 ${PARSER_AUTO_REGROUP_LIMITS.rounds}회 분리하고 새 그룹을 최대 ${PARSER_AUTO_REGROUP_LIMITS.newGroups}개 만듭니다. 추가 모델 호출은 최대 ${PARSER_AUTO_REGROUP_LIMITS.additionalCalls}회이며, 수집 범위 확인과 운영 승인은 자동으로 처리하지 않습니다.`, `After the existing corrections, failed inputs can be regrouped once into up to ${PARSER_AUTO_REGROUP_LIMITS.newGroups} new groups, using at most ${PARSER_AUTO_REGROUP_LIMITS.additionalCalls} extra model calls. Collection-scope review and Production approval remain manual.`)}</p>
        </div>}
        <label className="checkbox-row"><input type="checkbox" checked={consent} disabled={busy || !profileId} onChange={event => setConsent(event.target.checked)} />{w("이 내부 모델로 원문을 보내는 것을 확인했습니다.", "I confirm sending raw input to this internal model.")}</label>
        <p>{w("생성한 규칙은 초안입니다. 원문 사본과 작업 이력은 암호화되어 보존되며 운영 적용에는 별도 검증과 승인이 필요합니다.", "Generated rules are drafts. Source copies and jobs are retained encrypted. Production use requires separate validation and approval.")}</p>
        <div className="parser-actions"><button type="button" className="secondary" disabled={busy} onClick={() => setModelAction(null)}>{w("취소", "Cancel")}</button><button type="button" className="primary" disabled={busy || !session || sessionLoading || active || groupsDirty || session?.rules_locked || !consent || !profiles.some(profile => profile.id === profileId)} onClick={runModel}>{busy ? w("접수 중…", "Submitting…") : modelAction === "discover" ? w("로그 묶기", "Group logs") : w("파서 만들기", "Create parser")}</button></div>
      </div>
    </Dialog>
  </div>;
}
