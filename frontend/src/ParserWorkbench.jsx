import { useEffect, useRef, useState } from "react";
import { useConsolePreferences } from "./consolePreferences.jsx";
import DataTable from "./DataTable.jsx";
import Pagination from "./Pagination.jsx";
import Dialog from "./Dialog.jsx";
import ParserJsonInspector from "./ParserJsonInspector.jsx";
import { Icon } from "./Icon.jsx";
import LegacyParserManagement from "./LegacyParserManagement.jsx";
import ParserWorkbenchInput from "./ParserWorkbenchInput.jsx";
import ParserWorkbenchGroups from "./ParserWorkbenchGroups.jsx";
import ParserWorkbenchReview from "./ParserWorkbenchReview.jsx";
import ParserWorkbenchJobs from "./ParserWorkbenchJobs.jsx";
import ParserWorkbenchV2Review from "./ParserWorkbenchV2Review.jsx";
import ParserAdvancedEdit, { parserAdvancedGroupsPayload } from "./ParserAdvancedEdit.jsx";
import ParserQuickReviewEdit from "./ParserQuickReviewEdit.jsx";
import ParserModelSetup from "./ParserModelSetup.jsx";
import ParserLogGroups from "./ParserLogGroups.jsx";
import ParserNormalizationContract from "./ParserNormalizationContract.jsx";
import { api as adminApi } from "./api.js";
import { BASELINE_PARSER_ID, PROTOCOL_PARSER_ENGINE, defaultParserOptions } from "./parserManagement.js";
import { parserWorkflowText } from "./parserWorkflow.js";
import { SCOPE_WORDS } from "./parserWorkbenchV2.js";
import { parserWorkbenchApi as api } from "./parserWorkbenchApi.js";
import { parserSessionBusy, parserWorkbenchError } from "./parserWorkbench.js";
import { mergeParserLiveJobs, parserJobsStillRunning, parserGenerationFinished } from "./parserAuthoringProgress.js";
import { startVisiblePolling } from "./visiblePolling.js";
import "./parserManagement.css";
import "./parserWorkspace.css";

const stepNames = { data: ["입력 선택", "Choose inputs"], formats: ["형식 확인 / 규칙 생성", "Formats / rules"], verify: ["원문 대조 / 파싱 검증", "Review / validate"] };

const phases = [["로그 선택", "Choose logs"], ["그룹 확인", "Review groups"], ["추출 결과", "Review extraction"], ["검증 및 저장", "Validate and save"]];

export function ParserRuleCatalog({ catalog, loading, error, onRetry }) {
  const { locale } = useConsolePreferences(), w = (ko, en) => locale === "en" ? en : ko;
  const [vendor, setVendor] = useState(""), [query, setQuery] = useState(""), [offset, setOffset] = useState(0);
  const [selected, setSelected] = useState(null), [definition, setDefinition] = useState(null);
  const [detailError, setDetailError] = useState(""), [detailLoading, setDetailLoading] = useState(false);
  const detailTitle = useRef(null), listTitle = useRef(null), returning = useRef(false);
  useEffect(() => {
    setDefinition(null); setDetailError("");
    if (!selected) {
      if (returning.current) listTitle.current?.focus({ preventScroll: true });
      returning.current = false;
      return;
    }
    detailTitle.current?.focus();
    const controller = new AbortController();
    setDetailLoading(true);
    api.rule(selected.version_id, selected.rule_id, { signal: controller.signal })
      .then(value => { if (!controller.signal.aborted) setDefinition(value); })
      .catch(err => { if (!controller.signal.aborted) setDetailError(parserWorkbenchError(err, locale === "en")); })
      .finally(() => { if (!controller.signal.aborted) setDetailLoading(false); });
    return () => controller.abort();
  }, [selected, locale]);
  const rules = catalog?.rules || [];
  const vendors = [...new Set(rules.map(rule => rule.waf_vendor).filter(Boolean))].sort((a, b) => a.localeCompare(b, locale));
  const rows = rules.filter(rule => (!vendor || rule.waf_vendor === vendor) && `${rule.name} ${rule.waf_vendor}`.toLocaleLowerCase().includes(query.trim().toLocaleLowerCase()));
  const page = Math.min(offset, Math.max(0, Math.ceil(rows.length / 6) - 1) * 6);
  const methods = { raw_payload: w("원문 전체", "Whole payload"), between_markers: w("표식 사이", "Between markers"), json_string: w("JSON 키", "JSON key"), regex_capture: w("정규식", "Regex") };
  function closeDetail() { returning.current = true; setSelected(null); }
  return <section className="pws-panel pws-catalog" aria-busy={loading}>
    <div hidden={Boolean(selected)}>
      <div className="pws-section-title"><Icon name="layers" size={19} /><h2 ref={listTitle} tabIndex={-1}>{w("벤더별 파서", "Parsers by vendor")}</h2>{catalog && <span>{rules.length}</span>}</div>
      {error ? <div className="pws-empty" role="alert"><p>{error}</p><button type="button" className="secondary" onClick={onRetry}>{w("다시 불러오기", "Reload")}</button></div> : <>
        {rules.length > 0 && <div className="pws-catalog-filters"><label>{w("벤더", "Vendor")}<select value={vendor} onChange={event => { setVendor(event.target.value); setOffset(0); }}><option value="">{w("모든 벤더", "All vendors")}</option>{vendors.map(value => <option key={value} value={value}>{value}</option>)}</select></label><label>{w("검색", "Search")}<input type="search" maxLength={120} value={query} onChange={event => { setQuery(event.target.value); setOffset(0); }} placeholder={w("파서 이름", "Parser name")} /></label></div>}
        <DataTable label={w("파서 목록", "Parser list")} data={rows.slice(page, page + 6)} getRowId={row => `${row.version_id}:${row.rule_id}`} columns={[
          { id: "name", header: w("파서", "Parser"), render: row => <div className="pws-row-title"><button type="button" className="text-button" onClick={() => setSelected(row)}>{row.name}</button><small>{row.waf_vendor || w("벤더 미기록", "Vendor unrecorded")}</small></div> },
          { id: "scope", header: w("읽는 내용", "Reads"), render: row => <div className="pws-row-title">{SCOPE_WORDS[row.content_scope] ? w(...SCOPE_WORDS[row.content_scope]) : w("HTTP 요청", "HTTP request")}<small>{methods[row.method] || "—"}</small></div> },
          { id: "use", header: w("상태", "Status"), render: row => <div className="pws-row-title">{row.in_production === true ? <span className="pws-label" data-tone="ok">{w("운영 사용 중", "In Production")}</span> : row.in_production === false ? w("저장됨", "Saved") : "—"}<small>{row.version_name}</small></div> },
        ]} empty={loading ? w("파서를 불러오는 중…", "Loading parsers…") : vendor || query ? w("검색 조건에 맞는 파서가 없습니다.", "No matching parsers.") : w("저장된 파서가 없습니다.", "No saved parsers.")} />
        {rows.length > 6 && <Pagination total={rows.length} limit={6} offset={page} onOffsetChange={setOffset} label={w("파서 목록 페이지", "Parser list pages")} />}
      </>}
    </div>
    {selected && <section className="pws-rule-detail"><button type="button" className="text-button" onClick={closeDetail}>← {w("목록", "Back to list")}</button><h2 ref={detailTitle} tabIndex={-1}>{selected.name}</h2>
      <p>{[selected.waf_vendor, selected.version_name].filter(Boolean).join(" / ")}</p>
      {detailLoading ? <p role="status">{w("저장한 파서를 불러오는 중…", "Loading saved parser…")}</p> : detailError ? <p className="error" role="alert">{detailError}</p> : definition && <ParserJsonInspector value={definition} label={w("저장한 규칙", "Saved rule")} />}
    </section>}
  </section>;
}

export function ParserRecentWork({ sessions = [], onOpen, loading }) {
  const { locale } = useConsolePreferences(), w = (ko, en) => locale === "en" ? en : ko;
  const [offset, setOffset] = useState(0), limit = 5;
  const page = Math.min(offset, Math.max(0, Math.ceil(sessions.length / limit) - 1) * limit);
  const statuses = { saved: w("저장됨", "Saved"), validated: w("검증 기록 있음", "Validation recorded"), generated: w("추출 결과 있음", "Results available"), groups_confirmed: w("그룹 확인됨", "Groups reviewed"), draft: w("작성 중", "Draft") };
  return <section className="pws-panel pws-recent" aria-busy={loading}>
    <div className="pws-section-title"><Icon name="clock" size={19} /><h2>{w("최근 작업", "Recent work")}</h2></div>
    {sessions.length ? <ul className="pws-session-list">{sessions.slice(page, page + limit).map(row => <li key={row.id}>
      <button type="button" onClick={() => onOpen(row)}><span className="pws-row-title"><strong>{row.name}</strong>
        <small>{row.workflow_summary ? parserWorkflowText(row.workflow_summary, locale === "en").title : statuses[row.status] || w("상세에서 확인", "See details")}{row.updated_at && <> / <time dateTime={row.updated_at}>{new Date(row.updated_at).toLocaleDateString(locale === "en" ? "en-US" : "ko-KR")}</time></>}</small></span><Icon name="arrow" size={16} /></button>
      </li>)}</ul> : <p className="pws-empty">{loading ? w("작업을 불러오는 중…", "Loading work…") : w("아직 만든 작업이 없습니다.", "No parser work yet.")}</p>}
    {sessions.length > limit && <Pagination total={sessions.length} limit={limit} offset={page} onOffsetChange={setOffset} label={w("규칙 작업 페이지", "Parser work pages")} />}
  </section>;
}

export default function ParserWorkbench({ route: controlledRoute, onNavigate, onInlineEditingChange }) {
  const { locale } = useConsolePreferences(), w = (ko, en) => locale === "en" ? en : ko;
  const mounted = useRef(true), mutation = useRef(false), title = useRef(null);
  const [localRoute, setRoute] = useState({ view: "list" }), [catalog, setCatalog] = useState(null), [catalogError, setCatalogError] = useState(""), [catalogLoading, setCatalogLoading] = useState(true), [revision, reload] = useState(0);
  const [sessionRecord, setSession] = useState(null), [sessionLoading, setSessionLoading] = useState(false), [busy, setBusy] = useState(false), [error, setError] = useState("");
  const [modelAction, setModelAction] = useState(null), [profileId, setProfileId] = useState(""), [consent, setConsent] = useState(false), [pollStopped, setPollStopped] = useState(false);
  const [modelGroups, setModelGroups] = useState(null);
  const [autoRegroup, setAutoRegroup] = useState(true);
  const [progressDialogOpen, setProgressDialogOpen] = useState(false);
  const [advancedGroupId, setAdvancedGroupId] = useState("");
  const [quickEdit, setQuickEdit] = useState(null);
  const returnToExtraction = useRef(null), modelTarget = useRef(null), currentRoute = useRef(null), groupDrafts = useRef(new Map()), sourceSelections = useRef(new Map());
  const [groupsDirty, setGroupsDirty] = useState(false), [discardRoute, setDiscardRoute] = useState(null);
  const [inlineEditing, setInlineEditing] = useState(false);
  useEffect(() => { onInlineEditingChange?.(inlineEditing || groupsDirty); return () => onInlineEditingChange?.(false); }, [inlineEditing, groupsDirty, onInlineEditingChange]);
  const [tool, setTool] = useState(null), [discardTool, setDiscardTool] = useState(false), [improvement, setImprovement] = useState(null);
  const viewport = useRef(null);
  const route = controlledRoute || localRoute, step = route.step || "data";
  const session = route.view === "session" && sessionRecord?.id === route.sessionId ? sessionRecord : null;
  currentRoute.current = route;
  const performNavigate = value => { setGroupsDirty(false); setInlineEditing(false); setQuickEdit(null); setTool(null); setDiscardTool(false); if (onNavigate) onNavigate(value); else setRoute(value); };
  const navigate = value => { if (groupsDirty || inlineEditing) setDiscardRoute(value); else performNavigate(value); };
  useEffect(() => { mounted.current = true; return () => { mounted.current = false; }; }, []);
  useEffect(() => {
    if (route.view === "legacy") return;
    const controller = new AbortController(); setCatalogLoading(true); setCatalogError("");
    api.catalog({ signal: controller.signal }).then(value => { if (!controller.signal.aborted) setCatalog(value); }).catch(err => { if (!controller.signal.aborted) setCatalogError(parserWorkbenchError(err, locale === "en")); }).finally(() => { if (!controller.signal.aborted) setCatalogLoading(false); });
    return () => controller.abort();
  }, [revision, locale, route.view === "legacy", route.view === "list"]);
  useEffect(() => {
    setError(""); title.current?.focus({ preventScroll: true });
    if (route.view !== "session" || !route.sessionId) { setSession(null); return; }
    const controller = new AbortController();
    const changingSession = session?.id !== route.sessionId;
    setSessionLoading(changingSession); if (changingSession) setSession(null);
    api.session(route.sessionId, { signal: controller.signal }).then(value => { if (!controller.signal.aborted) setSession(value); }).catch(err => { if (!controller.signal.aborted) setError(parserWorkbenchError(err, locale === "en")); }).finally(() => { if (!controller.signal.aborted) setSessionLoading(false); });
    return () => controller.abort();
  }, [route.view, route.sessionId, revision]);
  useEffect(() => { title.current?.focus({ preventScroll: true }); }, [step]);
  useEffect(() => { setProgressDialogOpen(false); setTool(null); setDiscardTool(false); }, [route.view, route.sessionId, step]);
  useEffect(() => {
    if (returnToExtraction.current && (route.view !== "session" || route.sessionId !== returnToExtraction.current.sessionId || step !== returnToExtraction.current.resumeStep)) returnToExtraction.current = null;
    if (modelTarget.current && (route.view !== "session" || route.sessionId !== modelTarget.current)) {
      modelTarget.current = null; setModelAction(null); setModelGroups(null); setConsent(false);
    }
  }, [route.view, route.sessionId, step]);
  useEffect(() => {
    if (!groupsDirty && !inlineEditing) return;
    const warn = event => { event.preventDefault(); event.returnValue = ""; };
    window.addEventListener("beforeunload", warn);
    return () => window.removeEventListener("beforeunload", warn);
  }, [groupsDirty, inlineEditing]);
  useEffect(() => {
    const element = viewport.current;
    if (!element || typeof window === "undefined") return;
    const measure = () => {
      let trailingSpace = 18;
      for (let parent = element.parentElement; parent && parent !== document.body; parent = parent.parentElement) trailingSpace += parseFloat(getComputedStyle(parent).paddingBottom) || 0;
      element.style.setProperty("--pws-workspace-height", `${Math.max(0, window.innerHeight - element.getBoundingClientRect().top - trailingSpace)}px`);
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
    if (mutation.current) return false; mutation.current = true; setBusy(true); setError("");
    try { await callback(); return true; } catch (err) { if (mounted.current) setError(parserWorkbenchError(err, locale === "en")); return false; } finally { mutation.current = false; if (mounted.current) setBusy(false); }
  }
  async function registerProtocolBaseline() {
    const origin = currentRoute.current;
    let versionId = null;
    await action(async () => {
      try {
        // A prior response may have been lost, or another administrator may
        // have already registered the version since this page was loaded.
        const latest = await api.catalog();
        if (!mounted.current || currentRoute.current !== origin) return;
        const versions = latest.parser_versions || [];
        const existing = versions.find(version => version.engine_version === PROTOCOL_PARSER_ENGINE);
        const saved = existing || await adminApi.createParser({
          name: "Generic HTTP v4",
          engine_version: PROTOCOL_PARSER_ENGINE,
          options: defaultParserOptions(),
          parent_id: BASELINE_PARSER_ID,
        });
        if (!saved?.id || saved.engine_version !== PROTOCOL_PARSER_ENGINE) throw new Error();
        if (mounted.current && currentRoute.current === origin) {
          setCatalog(previous => ({
            ...(previous || latest),
            parser_versions: [saved, ...(previous?.parser_versions || versions).filter(version => version.id !== saved.id)],
          }));
          versionId = saved.id;
        }
      } catch (err) {
        if (err?.status === 401) throw err;
        throw new Error("parser_protocol_baseline_save_failed");
      }
    });
    return versionId;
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
    if (!session || !pending || busy || active || session.id !== pending.sessionId || route.view !== "session" || route.sessionId !== session.id || step !== pending.resumeStep) return;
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
        if (session.workbench_version === 2 && currentRoute.current?.view === "session" && currentRoute.current.sessionId === session.id) {
          returnToExtraction.current = { sessionId: session.id, jobId: job?.id || null, groupIds, priorAttempts, resumeStep: "formats" };
          // Generation and later automatic repair share the result workspace.
          // Group editing remains available, without putting round-by-round
          // decisions in front of the user or hiding the selected raw input.
          performNavigate({ view: "session", sessionId: session.id, step: "formats" });
        }
      }
      setModelAction(null); setModelGroups(null); modelTarget.current = null; setConsent(false); await refresh();
    });
  }
  function requestModel(kind, ids) { setTool(null); setProgressDialogOpen(false); if (kind === "discover" && session?.workbench_version === 2) sessionRoute("groups"); modelTarget.current = session?.id || null; setModelAction(kind); setModelGroups(ids || null); setConsent(false); }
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
  function improve() { setTool(null); setImprovement({ ...session, improvement_from_session_id: session.id, improvement_parent_revision: session.revision }); navigate({ view: "new", step: "data" }); }
  const closeTool = () => { if (busy) return; if (tool === "edit" && groupsDirty) setDiscardTool(true); else setTool(null); };
  const currentV2 = route.view === "session" && session?.workbench_version === 2;
  const showLogGroups = currentV2 && !session.rules_locked && (step === "groups" || !session.groups_confirmed);
  const reviewingValidation = step === "verify" || session?.rules_locked === true;
  const phase = route.view === "new" ? 0 : showLogGroups ? 1 : reviewingValidation ? 3 : 2;
  const openExtraction = () => action(async () => {
    const chosen = (session.groups || []).filter(group => !session.selected_group_ids || session.selected_group_ids.includes(group.group_id));
    if (!session.rules_locked && chosen.some(group => group.rule && group.generation_status !== "failed")) { const inspected = await api.preview(session.id, session.revision); if (mounted.current && currentRoute.current?.sessionId === session.id) setSession(inspected); } if (currentRoute.current?.sessionId === session.id) sessionRoute("formats"); });
  const handleGroupTask = task => {
    if (busy || active || groupsDirty) return;
    if (task.kind === "group_logs") requestModel("discover");
    else if (task.kind === "generate_rules") requestModel("generate", task.group_id ? [task.group_id] : undefined);
    else if (["review_generation", "confirm_scope", "confirm_framing", "start_validation", "review_expected", "review_mismatch", "review_rule", "refresh_validation", "save_candidate"].includes(task.kind)) void openExtraction();
    else if (task.kind === "create_improvement") improve();
    else if (task.kind === "refresh") reload(value => value + 1);
  };
  const modelSetup = modelAction && <ParserModelSetup kind={modelAction} profiles={profiles} profileId={profileId}
    onProfileChange={value => { setProfileId(value); setConsent(false); }} consent={consent} onConsentChange={setConsent}
    autoRegroup={autoRegroup} onAutoRegroupChange={value => { setAutoRegroup(value); setConsent(false); }}
    useCodeFirst={session?.workbench_version === 2} groupCount={modelGroups?.length || (session?.groups || []).filter(row => !row.rule || row.generation_status === "failed").length} busy={busy} disabled={!session || sessionLoading || active || groupsDirty || session?.rules_locked}
    onSubmit={runModel} onCancel={() => { setModelAction(null); setModelGroups(null); modelTarget.current = null; setConsent(false); }} />;
  const quickEditPanel = quickEdit && <section className="pw-inline-editor" aria-label={quickEdit.kind === "scope" ? w("수집된 내용 수정", "Edit collected content") : w("장비 표시 수정", "Edit device notation")}>
    <ParserQuickReviewEdit key={`${quickEdit.groupId}:${quickEdit.kind}`} group={session?.groups?.find(row => row.group_id === quickEdit.groupId)} kind={quickEdit.kind}
      busy={busy || active || session?.rules_locked || quickEdit.revision !== session?.revision} onClose={() => setQuickEdit(null)}
      onSave={async rule => { if (quickEdit.revision !== session.revision) return false; const success = await saveGroupRule(quickEdit.groupId, rule); if (success) setQuickEdit(null); return success; }} />
    {!busy && quickEdit.revision !== session?.revision && <p className="error" role="alert">{w("저장된 내용이 변경되었습니다. 수정을 취소한 뒤 최신 내용을 확인하세요.", "Saved work has changed. Cancel editing and review the latest work.")}</p>}
    {error && <p className="error" role="alert">{error}</p>}
  </section>;
  if (route.view === "normalization") return <div className="parser-management parser-workbench"><ParserNormalizationContract contract={catalog?.normalization_contract} loading={catalogLoading} onBack={() => navigate({ view: "list" })} />{catalogError && <p className="error" role="alert">{catalogError}</p>}</div>;
  if (route.view === "legacy") return <div className="page-stack"><div className="pw-page-heading"><button className="back" type="button" onClick={() => navigate({ view: "list" })}>← {w("파서 관리", "Parser Management")}</button><p>{w("기존 버전과 비교, 개선안 및 확인 이력을 그대로 관리합니다.", "Manage legacy versions, comparisons, suggestions and review history.")}</p></div><LegacyParserManagement /></div>;
  const toolTitle = { edit: session?.rules_locked ? w("저장 규칙", "Saved rule") : w("규칙 편집", "Edit rule"), jobs: w("작업 이력", "Job history"), source: w("선택한 로그 정보", "Selected logs") }[tool];
  const onCreate = () => { setImprovement(null); navigate({ view: "new", step: "data" }); };
  const workIsOpen = route.view === "session" && !sessionLoading && currentV2;
  return <div ref={viewport} className={`pws-shell parser-management${workIsOpen || route.view === "new" ? " pws-constrained" : ""}`}>
    {route.view === "list" ? <>
      <div className="pws-home-header"><div><h2 ref={title} tabIndex={-1}>{w("로그를 읽는 파서", "Log parsers")}</h2><p>{w("로그를 골라 파서를 만들고, 추출 결과를 원문에서 확인합니다.", "Choose logs, build parsers and verify what they extract against the source.")}</p></div><button type="button" className="primary" disabled={catalogLoading || !catalog} onClick={onCreate}>{w("새 파서 만들기", "Create parser")} <Icon name="arrow" size={16} /></button></div>
      <div className="pws-home-grid">
        <ParserRuleCatalog catalog={catalog} loading={catalogLoading} error={catalogError} onRetry={() => reload(value => value + 1)} />
        {!catalogError && <ParserRecentWork sessions={catalog?.sessions} loading={catalogLoading} onOpen={row => navigate({ view: "session", sessionId: row.id, step: ["validated", "saved"].includes(row.status) ? "verify" : "formats" })} />}
      </div>
      <footer className="pws-home-links"><button type="button" className="text-button" onClick={() => navigate({ view: "normalization" })}>{w("파서가 읽는 항목", "Fields parsers read")}</button><button type="button" className="text-button" onClick={() => navigate({ view: "legacy" })}>{w("이전 파서 / 비교 이력", "Legacy parsers / comparisons")}</button></footer>
    </> : <>
      <header className="pws-work-header"><div><button className="text-button pws-back" type="button" onClick={() => navigate({ view: "list" })}>← {w("파서 목록", "Parser list")}</button><h2 ref={title} tabIndex={-1} title={session?.name || undefined}>{session?.name || w("새 파서 만들기", "Create parser")}</h2></div>
        {currentV2 && <div className="pws-log-counts"><span>{w("생성용", "Authoring")} <strong>{session.split_summary?.authoring_count ?? "—"}</strong></span><span>{w("검증용", "Validation")} <strong>{session.split_summary?.holdout_count ?? "—"}</strong></span></div>}
      </header>
      {(currentV2 || route.view === "new") && <ol className="pws-steps" aria-label={w("파서 만들기 순서", "Parser creation steps")}>{phases.map(([ko, en], index) => <li key={ko} data-phase={index < phase ? "done" : index === phase ? "current" : "next"} aria-current={index === phase ? "step" : undefined}><span>{index + 1}</span><strong>{w(ko, en)}</strong></li>)}</ol>}
      {session && !currentV2 && <nav className="pws-legacy-steps" aria-label={w("이전 파서 작업 순서", "Legacy parser steps")}>{Object.entries(stepNames).map(([name, labels]) => <button key={name} type="button" className="secondary" aria-current={step === name ? "step" : undefined} disabled={busy || active || groupsDirty || name === "verify" && !readyToVerify} onClick={() => sessionRoute(name)}>{w(...labels)}</button>)}</nav>}
      {error && <div className="pws-alert error" role="alert"><span>{error}</span>{!session && <button type="button" className="secondary" disabled={sessionLoading} onClick={() => reload(value => value + 1)}>{w("다시 불러오기", "Reload")}</button>}</div>}
      {catalogError && <div className="pws-alert error" role="alert"><span>{catalogError}</span><button type="button" className="secondary" onClick={() => reload(value => value + 1)}>{w("다시 불러오기", "Reload")}</button></div>}
      {discardRoute && <div className="pws-alert pws-confirm-leave" role="alert"><span>{w("저장하지 않은 수정이 있습니다.", "You have unsaved changes.")}</span><button type="button" className="secondary" onClick={() => setDiscardRoute(null)}>{w("계속 수정", "Keep editing")}</button><button type="button" className="secondary" onClick={() => { const next = discardRoute; groupDrafts.current.delete(session?.id); setDiscardRoute(null); performNavigate(next); }}>{w("수정 버리고 이동", "Discard and leave")}</button></div>}
      <div className="pws-stage">
      {route.view === "new" ? <ParserWorkbenchInput catalog={catalog} improvement={improvement} busy={busy || catalogLoading} onRegisterProtocolBaseline={registerProtocolBaseline} onSubmit={payload => action(async () => { const origin = currentRoute.current; const value = await api.createSession(payload); if (mounted.current && currentRoute.current === origin) { setSession(value); setImprovement(null); navigate({ view: "session", sessionId: value.id, step: "groups" }); modelTarget.current = value.id; setModelAction("discover"); setModelGroups(null); setConsent(false); } })} /> : sessionLoading ? <p role="status">{w("열람 이력을 기록하고 입력을 불러오는 중…", "Recording access and loading inputs…")}</p> : currentV2 ? <div className="pws-stage-content" hidden={Boolean(tool)}>
        {pollStopped && <p className="notice" role="status">{w("진행 정보를 갱신하지 못했습니다. 자동으로 다시 연결합니다. 서버 작업은 계속 진행됩니다.", "Progress could not be updated. Reconnecting automatically; the server job continues.")}</p>}
        {showLogGroups ? <ParserLogGroups key={session.id} session={session} busy={busy || active} profiles={profiles} inlineSetup={modelSetup} onDirty={setGroupsDirty} onModel={requestModel} onBuildParser={buildParser} draftStore={groupDrafts.current} selectionStore={sourceSelections.current} onTask={handleGroupTask} onSources={() => setTool("source")} progressDialogOpen={progressDialogOpen} onProgressDialogOpenChange={setProgressDialogOpen}
          onContinue={openExtraction}
          onConfirm={(groups, unclassified) => action(async () => { await api.groups(session.id, groups, session.revision, unclassified); await refresh(); })} /> : <ParserWorkbenchV2Review unified session={session} validation={reviewingValidation} busy={busy || active || groupsDirty}
          inlineSetup={modelSetup} quickEditPanel={quickEditPanel} selectionStore={sourceSelections.current}
          onEditingChange={setInlineEditing}
          onManageFormats={(groupId, kind) => { if (["scope", "framing"].includes(kind)) setQuickEdit({ groupId, kind, revision: session.revision }); else { setAdvancedGroupId(typeof groupId === "string" ? groupId : ""); setTool("edit"); } }} onManageGroups={() => sessionRoute("groups")} onJobs={() => setTool("jobs")} onModel={profiles.length ? requestModel : undefined} onImprove={improve} onContinue={() => sessionRoute("verify")} onBack={() => sessionRoute("groups")}
          onConfirmGroup={(groupId, flags) => action(async () => { const value = await api.groupConfirmation(session.id, groupId, { ...flags, expected_revision: session.revision }); if (mounted.current && currentRoute.current?.sessionId === session.id) setSession(value); const inspected = await api.preview(session.id, value.revision); if (mounted.current && currentRoute.current?.sessionId === session.id) setSession(inspected); })}
          onPreview={() => action(async () => { const value = await api.preview(session.id, session.revision); if (mounted.current && currentRoute.current?.sessionId === session.id) setSession(value); })}
          onRefresh={() => action(refresh)}
          onSources={() => setTool("source")}
          progressDialogOpen={progressDialogOpen} onProgressDialogOpenChange={setProgressDialogOpen}
          onSaveExpectation={items => action(async () => { const value = await api.expectations(session.id, items, session.revision); if (mounted.current && currentRoute.current?.sessionId === session.id) setSession(value); })}
          onValidate={validateGroups}
          onSaveCandidate={payload => action(async () => { await api.saveCandidate(session.id, { ...payload, expected_revision: session.revision }); await refresh(); })} />}
      </div> : session && <>
        <div className="pw-session-context"><span>{w("입력 고정됨", "Inputs frozen")}</span><span>{w("제안용", "Authoring")} <strong>{session.split_summary?.authoring_count ?? "—"}</strong></span><span>{w("별도 검증용", "Validation")} <strong>{session.split_summary?.holdout_count ?? "—"}</strong></span><span>{w("기존 결과 / 운영 변경 없음", "Existing results / Production unchanged")}</span></div>
        {active && <p className="pw-running" role="status">{w("내부 모델이 작업 중입니다. 완료하면 결과를 표시합니다.", "The internal model is working. Results appear when ready.")}</p>}{pollStopped && <p className="notice" role="status">{w("진행 정보를 갱신하지 못했습니다. 자동으로 다시 연결합니다. 서버 작업은 계속 진행됩니다.", "Progress could not be updated. Reconnecting automatically; the server job continues.")}</p>}
        <ParserWorkbenchJobs jobs={session.jobs} />
        {step === "data" ? <section className="panel"><h3>{w("고정한 입력", "Frozen inputs")}</h3><p>{w("입력을 바꾸려면 새 작업을 만드세요. 이 작업의 입력은 변경하지 않습니다.", "Start new work to change inputs. This source remains frozen.")}</p><ParserJsonInspector value={session.source_summary} label={w("입력 범위", "Input scope")} /><button type="button" className="primary" onClick={() => sessionRoute("formats")}>{w("형식 확인으로 계속", "Continue to formats")}</button></section> : step === "formats" ? <>
          <ParserWorkbenchGroups onDirty={setGroupsDirty} session={session} busy={busy || active || session.rules_locked} profiles={profiles} onModel={requestModel} onConfirm={(groups, unclassified) => action(async () => { await api.groups(session.id, groups, session.revision, unclassified); await refresh(); })} />
          {session.workbench_version === 2 && <ParserWorkbenchV2Review session={session} busy={busy || active || groupsDirty} onPreview={() => action(async () => { await api.preview(session.id, session.revision); await refresh(); })} onSaveExpectation={items => action(async () => { await api.expectations(session.id, items, session.revision); await refresh(); })} />}
          {readyToVerify && <div className="pw-next"><button type="button" className="primary" disabled={busy || active || groupsDirty} onClick={() => sessionRoute("verify")}>{session.workbench_version === 2 ? w("별도 검증으로 계속", "Continue to separate validation") : w("원문 대조 / 검증으로 계속", "Continue to review / validation")} →</button></div>}
        </> : session.workbench_version === 2 ? <ParserWorkbenchV2Review validation session={session} busy={busy || active} onSaveExpectation={items => action(async () => { await api.expectations(session.id, items, session.revision); await refresh(); })} onValidate={() => action(async () => { await api.validate(session.id, session.revision); await refresh(); })} onSaveCandidate={payload => action(async () => { await api.saveCandidate(session.id, { ...payload, expected_revision: session.revision }); await refresh(); reload(value => value + 1); })} /> : <ParserWorkbenchReview session={session} busy={busy || active} onSaveExpectation={items => action(async () => { await api.expectations(session.id, items, session.revision); await refresh(); })} onValidate={() => action(async () => { await api.validate(session.id, session.revision); await refresh(); })} onSaveCandidate={payload => action(async () => { await api.saveCandidate(session.id, { ...payload, expected_revision: session.revision }); await refresh(); reload(value => value + 1); })} />}
      </>}
      {workIsOpen && tool && <ParserToolPanel title={toolTitle} close={closeTool} busy={busy}>
        {tool === "jobs" && <ParserWorkbenchJobs jobs={session.jobs} compact />}
        {tool === "source" && <ParserJsonInspector value={session.source_summary} label={w("선택한 로그 정보", "Selected logs")} />}
        {tool === "edit" && <>
          {discardTool && <div className="pws-alert pws-confirm-leave" role="alert"><span>{w("저장하지 않은 규칙 수정이 있습니다.", "Your rule changes are unsaved.")}</span><button type="button" className="secondary" onClick={() => setDiscardTool(false)}>{w("계속 수정", "Keep editing")}</button><button type="button" className="secondary" onClick={() => { setDiscardTool(false); setGroupsDirty(false); setTool(null); }}>{w("수정 버리고 닫기", "Discard and close")}</button></div>}
          <div hidden={discardTool}><ParserAdvancedEdit initialGroupId={advancedGroupId} onDirty={setGroupsDirty} session={session} busy={busy || active} onCancel={closeTool} onClose={() => { setGroupsDirty(false); setTool(null); }} onImprove={session.rules_locked ? improve : undefined} onModel={profiles.length ? requestModel : undefined}
            onSave={(groups, unclassified) => action(async () => { await api.groups(session.id, groups, session.revision, unclassified); await refresh(); })} /></div>
        </>}
      </ParserToolPanel>}
      </div>
    </>}
    <Dialog open={Boolean(modelAction) && !currentV2} title={modelAction === "discover" ? w("로그 묶기", "Group logs") : w("파서 만들기", "Create parser")} onClose={() => { if (!busy) setModelAction(null); }}>{!currentV2 && modelSetup}</Dialog>
  </div>;
}

function ParserToolPanel({ title, close, busy, children }) {
  const { locale } = useConsolePreferences(), heading = useRef(null);
  useEffect(() => { heading.current?.focus({ preventScroll: true }); }, [title]);
  return <section className="pws-panel pws-tool-panel"><header><h3 ref={heading} tabIndex={-1}>{title}</h3><button type="button" className="secondary" onClick={close} disabled={busy}>{locale === "en" ? "Back to work" : "작업으로 돌아가기"}</button></header><div className="pws-tool-body">{children}</div></section>;
}
