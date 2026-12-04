import { useEffect, useMemo, useRef, useState } from "react";
import { useConsolePreferences } from "./consolePreferences.jsx";
import ParserSourceViewer from "./ParserSourceViewer.jsx";
import ParserAuthoringProgress from "./ParserAuthoringProgress.jsx";
import { parserGenerationFailure, parserWorkflowSummary } from "./parserWorkflow.js";
import { currentParserAuthoringProgress } from "./parserAuthoringProgress.js";
import { useParserCase } from "./useParserCase.js";
import { parserJobFailure, parserJobTimeline } from "./parserWorkbenchJobs.js";
import { UNCLASSIFIED_PARSER_GROUP, PARSER_LOG_GROUP_LIMIT, parserAuthoringCases, parserLogGroupDraft,
  parserLogGroupMembers, parserLogMoveTargets, moveParserLog, parserLogGroupsReady, parserLogGroupsPayload,
  parserLogGroupSnapshotKey, parserLogGroupCacheEntry, restoreParserLogGroupCache, rememberParserLogGroupDraft, parserLogGroupId } from "./parserLogGroups.js";
import "./parserLogGroups.css";

const DRAG_TYPE = "application/x-waf-parser-group-log";

export default function ParserLogGroups({ session, busy = false, profiles = [], onDirty, onModel, onConfirm, onBuildParser, onContinue, draftStore, selectionStore, onTask, onSources, onCaseRead, progressDialogOpen, onProgressDialogOpenChange, inlineSetup }) {
  const { locale } = useConsolePreferences(), w = (ko, en) => locale === "en" ? en : ko;
  const cases = useMemo(() => parserAuthoringCases(session), [session]);
  const incomingGroups = useMemo(() => parserLogGroupDraft(session), [session]);
  const snapshotKey = useMemo(() => parserLogGroupSnapshotKey(session, incomingGroups, cases), [session.id, session.revision, session.rules_locked, incomingGroups, cases]);
  const initial = useRef(null);
  if (!initial.current) {
    const cached = draftStore?.get?.(session.id), restored = restoreParserLogGroupCache(cached, incomingGroups);
    initial.current = { groups: restored || incomingGroups, dirty: Boolean(restored), stale: Boolean(restored && cached.snapshotKey !== snapshotKey), key: restored ? cached.snapshotKey : snapshotKey };
  }
  const [groups, setGroups] = useState(initial.current.groups), [dirty, setDirty] = useState(initial.current.dirty), [stale, setStale] = useState(initial.current.stale);
  const [selected, setSelected] = useState(() => selectionStore?.get(session.id) || cases[0]?.case_id || ""), [saving, setSaving] = useState(false), [notice, setNotice] = useState("");
  const [emptyGroupId, setEmptyGroupId] = useState(null);
  const [announcement, setAnnouncement] = useState(""), [over, setOver] = useState(null);
  const accepted = useRef({ id: session.id, key: initial.current.key }), latest = useRef(null), pendingSave = useRef(false), drag = useRef(null);
  latest.current = { id: session.id, key: snapshotKey, groups: incomingGroups, cases };
  const locked = session.rules_locked === true;
  const readOnly = busy || saving || stale || locked || Boolean(inlineSetup) || dirty && accepted.current.key !== snapshotKey;
  const unclassified = parserLogGroupMembers(groups, cases, UNCLASSIFIED_PARSER_GROUP);
  const emptyGroup = groups.find(group => group.group_id === emptyGroupId && group.case_ids.length === 0);
  const emptyUnclassified = emptyGroupId === UNCLASSIFIED_PARSER_GROUP && !unclassified.length;
  const current = emptyGroup || emptyUnclassified ? null : cases.find(item => item.case_id === selected) || cases[0];
  const original = useParserCase(session, current, onCaseRead);
  useEffect(() => { if (current) selectionStore?.set(session.id, current.case_id); }, [session.id, current?.case_id, selectionStore]);
  const currentGroup = groups.find(group => group.case_ids.includes(current?.case_id)) || emptyGroup;
  const currentGroupId = currentGroup?.group_id || UNCLASSIFIED_PARSER_GROUP;
  const visibleLogs = currentGroup ? parserLogGroupMembers(groups, cases, currentGroupId) : unclassified;
  const ready = parserLogGroupsReady(groups, cases), needsSave = dirty || session.groups_confirmed !== true;
  const preparedCount = groups.filter(group => group.rule && group.generation_status !== "failed").length;
  const prepared = groups.length > 0 && preparedCount === groups.length;
  const canModel = !readOnly && !dirty && profiles.length > 0 && Boolean(onModel);
  const liveAuthoring = currentParserAuthoringProgress(session)?.running === true;

  function adopt(snapshot) {
    draftStore?.delete?.(snapshot.id);
    setGroups(snapshot.groups); setDirty(false); setStale(false); setEmptyGroupId(null);
    setSelected(previous => snapshot.cases.some(item => item.case_id === previous) ? previous : snapshot.cases[0]?.case_id || "");
    accepted.current = { id: snapshot.id, key: snapshot.key }; drag.current = null; setOver(null);
  }
  useEffect(() => {
    if (accepted.current.key === snapshotKey || pendingSave.current) return;
    drag.current = null; setOver(null);
    if (accepted.current.id !== session.id) {
      const cached = draftStore?.get?.(session.id), restored = restoreParserLogGroupCache(cached, incomingGroups);
      if (restored) {
        setGroups(restored); setDirty(true); setStale(cached.snapshotKey !== snapshotKey);
        accepted.current = { id: session.id, key: cached.snapshotKey };
        setSelected(cases[0]?.case_id || "");
      } else adopt(latest.current);
      setNotice("");
    } else if (!dirty) { adopt(latest.current); setNotice(""); }
    else setStale(true);
  }, [snapshotKey, saving]);
  useEffect(() => { onDirty?.(dirty); }, [dirty, onDirty]);
  useEffect(() => () => onDirty?.(false), [onDirty]);

  function update(next) {
    rememberParserLogGroupDraft(draftStore, session.id, parserLogGroupCacheEntry(accepted.current.key, next, incomingGroups));
    setGroups(next); setDirty(true); setNotice("");
  }
  function groupName(id) { return id === UNCLASSIFIED_PARSER_GROUP ? w("미분류", "Unclassified") : groups.find(group => group.group_id === id)?.name || w("선택한 그룹", "Selected group"); }
  function move(caseId, targetGroupId) {
    if (readOnly) return false;
    const result = moveParserLog({ groups, cases, caseId, targetGroupId, locked });
    if (!result.changed) {
      if (result.code !== "unchanged") setNotice(result.code === "vendor_mismatch"
        ? w("같은 벤더의 로그끼리만 묶을 수 있습니다.", "Only logs from the same vendor can share a group.")
        : w("이 로그를 옮길 수 없습니다. 저장된 그룹 상태를 다시 확인하세요.", "This log cannot be moved. Review the saved grouping state."));
      return false;
    }
    update(result.groups);
    if (current?.case_id === caseId) {
      const index = visibleLogs.findIndex(item => item.case_id === caseId);
      const next = visibleLogs[index + 1] ?? visibleLogs[index - 1];
      setSelected(next?.case_id || "");
      setEmptyGroupId(next ? null : currentGroupId);
    }
    const name = cases.find(item => item.case_id === caseId)?.case_name || w("선택한 로그", "Selected log");
    setAnnouncement(w(`${name}을 ${groupName(targetGroupId)} 그룹으로 옮겼습니다.`, `Moved ${name} to ${groupName(targetGroupId)}.`));
    return true;
  }
  function addGroup() {
    if (readOnly || groups.length >= PARSER_LOG_GROUP_LIMIT) return;
    const id = parserLogGroupId();
    if (!id) { setNotice(w("새 그룹을 만들 수 없습니다. 지원되는 브라우저에서 다시 시도하세요.", "Cannot create a group. Retry in a supported browser.")); return; }
    const name = w(`새 그룹 ${groups.length + 1}`, `New group ${groups.length + 1}`);
    update([...groups, { group_id: id, name, waf_vendor: "", case_ids: [], format_confirmation: { scope: false, framing: false } }]);
    setAnnouncement(w(`${name}을 만들었습니다. 로그를 옮겨 담으세요.`, `Created ${name}. Move logs into it.`));
  }
  function startDrag(event, item) {
    if (readOnly || item.role !== "authoring") { event.preventDefault(); return; }
    const token = parserLogGroupId();
    if (!token) { event.preventDefault(); return; }
    drag.current = { token, caseId: item.case_id, snapshotKey };
    event.dataTransfer.effectAllowed = "move";
    // Opaque, local drag token only. No source text, event data or external ID.
    event.dataTransfer.setData(DRAG_TYPE, token);
  }
  function acceptDrag(event, target) {
    const record = drag.current;
    if (readOnly || !record || record.snapshotKey !== snapshotKey || !Array.from(event.dataTransfer.types || []).includes(DRAG_TYPE)) return;
    if (target !== UNCLASSIFIED_PARSER_GROUP && !parserLogMoveTargets(groups, cases, record.caseId).some(group => group.group_id === target)) return;
    event.preventDefault(); event.dataTransfer.dropEffect = "move"; setOver(target);
  }
  function drop(event, target) {
    event.preventDefault(); setOver(null);
    const record = drag.current; drag.current = null;
    if (readOnly || !record || record.snapshotKey !== snapshotKey || event.dataTransfer.getData(DRAG_TYPE) !== record.token) return;
    move(record.caseId, target);
  }
  async function save() {
    if (readOnly || !ready || !needsSave || !onConfirm) return;
    const payload = parserLogGroupsPayload(groups, cases, { preserveFailedDeclarations: true });
    pendingSave.current = true; setSaving(true); setNotice("");
    try {
      if (await onConfirm(payload.groups, payload.unclassified)) {
        draftStore?.delete?.(session.id);
        // A parent refresh can commit after this promise resolves. Keep the
        // submitted grouping visible until that newer snapshot arrives.
        if (latest.current.key !== accepted.current.key) adopt(latest.current);
        else { setDirty(false); setStale(false); drag.current = null; setOver(null); }
        setAnnouncement(w("그룹을 저장했습니다.", "Groups saved."));
      } else setNotice(w("그룹을 저장하지 못했습니다. 옮긴 내용은 화면에 남아 있습니다.", "Groups were not saved. Your moves remain on this screen."));
    } catch { setNotice(w("그룹을 저장하지 못했습니다. 옮긴 내용은 화면에 남아 있습니다.", "Groups were not saved. Your moves remain on this screen.")); }
    finally { pendingSave.current = false; setSaving(false); }
  }
  async function build() {
    if (readOnly || !ready || !onBuildParser) return;
    const payload = needsSave ? parserLogGroupsPayload(groups, cases, { preserveFailedDeclarations: true }) : null;
    pendingSave.current = true; setSaving(true); setNotice("");
    try {
      if (await onBuildParser(payload?.groups, payload?.unclassified)) {
        draftStore?.delete?.(session.id); setDirty(false); setStale(false);
        if (latest.current.key !== accepted.current.key) adopt(latest.current);
      }
    } finally { pendingSave.current = false; setSaving(false); }
  }
  function chooseGroup(groupId) {
    if (groupId === currentGroupId) return;
    const first = parserLogGroupMembers(groups, cases, groupId)[0];
    setEmptyGroupId(first ? null : groupId);
    if (first) setSelected(first.case_id);
  }

  function chooseLog(caseId) {
    setEmptyGroupId(null);
    setSelected(caseId);
  }

  const failedCount = groups.filter(group => group.generation_status === "failed").length;
  const showResults = !needsSave && preparedCount + failedCount > 0 && onContinue;
  const groupingFailed = !groups.length && parserWorkflowSummary(session).state === "grouping_failed";
  const discoveryJob = parserJobTimeline(session.jobs).latest.find(job => job.kind === "format_discovery");
  const discovery = discoveryJob?.summary?.discovery_summary;
  const discoveryProgress = {
    queued: w("분류 시작을 기다리는 중입니다.", "Waiting for grouping to start."),
    code: w("로그 구조를 비교해 비슷한 로그를 묶고 있습니다.", "Comparing log structure to group similar logs."),
    model: w("코드로 구분하기 어려운 로그를 내부 모델이 확인하고 있습니다.", "The internal model is reviewing logs that could not be grouped by structure."),
  }[discovery?.phase];
  const discoveryReason = discoveryJob?.status === "failed" || discovery?.stop_reason
    ? parserJobFailure({ ...discoveryJob, error_code: discoveryJob.error_code || discovery?.stop_reason }, locale === "en").message : "";
  let groupingSummary = "";
  if (!busy && !dirty && discovery?.phase === "finished") {
    if (discovery.previous_groups_preserved) {
      groupingSummary = discoveryReason
        ? `${discoveryReason} ${w("기존 그룹으로 계속 작업할 수 있습니다.", "You can continue using the previous groups.")}`
        : w("기존 그룹과 같은 결과가 나와 그룹을 유지했습니다.", "The regrouping matched the existing groups, so they were kept.");
    } else if (discoveryJob.status === "completed") {
      const counts = w(
        `구조로 분류 ${discovery.code_grouped_count}건, 모델로 분류 ${discovery.model_grouped_count}건, 미분류 ${discovery.unclassified_count}건`,
        `By structure ${discovery.code_grouped_count}, by model ${discovery.model_grouped_count}, unclassified ${discovery.unclassified_count}`,
      );
      groupingSummary = [counts, discoveryReason].filter(Boolean).join(" / ");
    }
  }
  const showBuild = Boolean(onBuildParser) && (profiles.length > 0 || prepared);
  const showSave = !locked && needsSave && Boolean(onConfirm);
  const manualStart = !locked && !groups.length && !profiles.length;
  const showTools = onSources || !locked && (!manualStart && groups.length < PARSER_LOG_GROUP_LIMIT || canModel || showSave && showBuild);
  const failure = currentGroup?.generation_status === "failed"
    ? parserGenerationFailure(session, currentGroupId, locale === "en") : null;
  const statusText = locked ? w("검증에 사용한 그룹입니다.", "Groups used for validation.")
    : busy ? discoveryProgress || w("작업이 끝나면 이 화면에 결과가 표시됩니다.", "Results appear here when the job finishes.")
    : stale ? w("다른 곳에서 그룹을 변경했습니다. 이 화면의 이동 내용은 저장하지 못했습니다.", "Grouping changed elsewhere. Your local moves were not saved.")
    : groupingFailed ? parserJobFailure(discoveryJob, locale === "en").message
      || w("그룹을 만들지 못했습니다. 다시 분류하거나 직접 그룹을 추가하세요.", "Grouping failed. Try again or add groups manually.")
    : !groups.length ? profiles.length > 0
      ? w("비슷한 구조의 로그를 한 그룹으로 묶습니다.", "Group logs that share a structure.")
      : w("검증된 내부 vLLM 프로필을 등록하거나 직접 그룹을 추가하세요.", "Register a validated internal vLLM profile or add groups manually.")
    : groups.some(group => !group.case_ids.length) ? w("빈 그룹에 로그를 옮기거나 빈 그룹을 삭제하세요.", "Move logs into empty groups or delete them.")
    : groups.some(group => !group.name.trim()) ? w("그룹 이름을 입력하세요.", "Enter a group name.")
    : !profiles.length && !prepared && !showResults ? w("파서를 만들려면 검증된 내부 vLLM 프로필이 필요합니다.", "A validated internal vLLM profile is required to create parsers.")
    : showResults ? w("생성한 파서를 로그에 적용한 결과를 확인하세요.", "Review how the generated parsers read your logs.")
    : w("그룹이 맞는지 확인하고 파서를 만드세요.", "Review the groups, then create parsers.");

  function renderGroup(group) {
    const id = group?.group_id || UNCLASSIFIED_PARSER_GROUP;
    const name = group?.name || (group ? w("이름 없는 그룹", "Unnamed group") : w("미분류", "Unclassified"));
    const count = group?.case_ids.length ?? unclassified.length;
    const failed = group?.generation_status === "failed";
    const state = failed ? w("확인 필요", "Needs attention") : group?.rule ? w("파서 있음", "Parser ready") : group?.waf_vendor;
    return <li key={id} data-group-id={id} className="pws-group-nav-row" data-over={over === id}
      onDragOver={event => acceptDrag(event, id)} onDrop={event => drop(event, id)} onDragLeave={event => {
        if (!(event.relatedTarget instanceof Node) || !event.currentTarget.contains(event.relatedTarget)) setOver(null);
      }}>
      <button type="button" className="pws-group-pick" aria-pressed={currentGroupId === id} onClick={() => chooseGroup(id)}>
        <span><strong title={name}>{name}</strong>{state && <small data-failed={failed}>{state}</small>}</span>
        <span className="pws-group-count" aria-label={w(`${count}건`, `${count} logs`)}>{count}</span>
      </button>
    </li>;
  }

  return <section className="pws-group" aria-label={w("로그 그룹", "Log groups")} aria-busy={saving}>
    {inlineSetup || !liveAuthoring && <header className="pws-group-action pws-panel">
      <div>
        <strong>{busy ? w("작업 진행 중", "Work in progress")
          : locked ? w("그룹 구성 고정", "Groups locked")
            : showResults ? w("파서 생성 결과", "Generation results")
              : groups.length ? w("그룹 확인", "Review groups") : w("로그 분류", "Group logs")}</strong>
        <p role={stale ? "alert" : busy ? "status" : undefined}>{statusText}</p>
        {groupingSummary && <p className="pws-group-summary" role="status">{groupingSummary}</p>}
      </div>
      <div className="pws-group-actions">
        {showTools && !busy && !stale && <details className="pws-group-tools" onClick={event => {
          if (!event.target.closest("button")) return;
          event.currentTarget.open = false;
          event.currentTarget.querySelector("summary")?.focus({ preventScroll: true });
        }} onKeyDown={event => {
          if (event.key !== "Escape") return;
          event.preventDefault();
          event.currentTarget.open = false;
          event.currentTarget.querySelector("summary")?.focus({ preventScroll: true });
        }}>
          <summary>{w("그룹 관리", "Group tools")}</summary>
          <div>
            {!locked && !manualStart && groups.length < PARSER_LOG_GROUP_LIMIT && <button type="button" disabled={readOnly} onClick={addGroup}>{w("직접 그룹 추가", "Add a group")}</button>}
            {groups.length > 0 && canModel && <button type="button" onClick={() => onModel("discover")}>{w("다시 분류", "Regroup logs")}</button>}
            {canModel && showResults && !prepared && <button type="button" onClick={() => onBuildParser?.()}>{w("남은 파서 만들기", "Create remaining parsers")}</button>}
            {showSave && showBuild && <button type="button" disabled={readOnly || !ready} onClick={save}>{w("그룹만 저장", "Save only groups")}</button>}
            {onSources && <button type="button" onClick={onSources}>{w("사용한 로그 정보", "Log source details")}</button>}
          </div>
        </details>}
        {stale ? <button type="button" className="primary" disabled={busy || saving} onClick={() => { adopt(latest.current); setNotice(""); }}>{w("최신 그룹 불러오기", "Load latest groups")}</button>
          : showResults ? <button type="button" className="primary" disabled={busy || saving} onClick={onContinue}>{w("추출 결과 보기", "View extracted values")}</button>
          : manualStart ? <button type="button" className="primary" disabled={readOnly} onClick={addGroup}>{w("직접 그룹 추가", "Add a group")}</button>
          : !groups.length ? Boolean(onModel) && <button type="button" className="primary" disabled={!canModel}
            onClick={() => onModel("discover")}>{groupingFailed ? w("다시 분류", "Try grouping again") : w("로그 분류 시작", "Group logs")}</button>
            : !locked && (showBuild || showSave) && <button type="button" className="primary" disabled={readOnly || !ready}
              onClick={showBuild ? build : save}>{saving ? w("저장 중…", "Saving…")
                : showBuild ? w("파서 만들기", "Create parsers") : w("그룹 저장", "Save groups")}</button>}
      </div>
    </header>}
    {liveAuthoring && <ParserAuthoringProgress session={session} open={progressDialogOpen} onOpenChange={onProgressDialogOpenChange}
      onSelectCase={caseId => { if (cases.some(item => item.case_id === caseId)) chooseLog(caseId); }} />}
    {notice && <p className="error" role="alert">{notice}</p>}
    <div className="pws-group-workspace" data-ungrouped={!groups.length}>
      <div className="pws-group-browser pws-panel" data-ungrouped={!groups.length}>
      {groups.length > 0 && <section className="pws-group-pane">
        <div className="pws-group-pane-heading"><h3>{w("그룹", "Groups")}</h3><span>{groups.length}</span></div>
        <ul className="pws-group-list" aria-label={w("그룹 목록", "Groups list")}>
          {groups.map(renderGroup)}{renderGroup(null)}
        </ul>
      </section>}
      <section className="pws-group-pane">
        <div className="pws-group-pane-heading"><h3 title={groupName(currentGroupId)}>{groups.length ? groupName(currentGroupId) : w("선택한 로그", "Selected logs")}</h3><span>{w(`${visibleLogs.length}건`, `${visibleLogs.length} logs`)}</span></div>
        <ul className="pws-group-list" aria-label={w("그룹의 로그", "Logs in group")}>
          {visibleLogs.map(item => <li key={item.case_id} draggable={!readOnly} onDragStart={event => startDrag(event, item)} onDragEnd={() => { drag.current = null; setOver(null); }}>
            <button type="button" className="pws-group-pick pws-group-log" aria-pressed={item.case_id === current?.case_id}
              title={item.case_name || undefined} onClick={() => chooseLog(item.case_id)}>
              {!readOnly && <span className="pws-group-grip" aria-hidden="true">⠿</span>}
              <span><strong>{item.case_name || w("이름 없는 로그", "Unnamed log")}</strong>
                {!currentGroup && item.waf_vendor && <small>{item.waf_vendor}</small>}</span>
            </button>
          </li>)}
        </ul>
        {!visibleLogs.length && <p className="pws-group-empty">{currentGroup ? w("로그를 이 그룹으로 옮겨 주세요.", "Move logs into this group.") : w("미분류 로그가 없습니다.", "No unclassified logs.")}</p>}
        {currentGroup && !locked && <details className="pws-group-edit">
          <summary>{w("그룹 편집", "Edit group")}</summary>
          <label>{w("그룹 이름", "Group name")}<input type="text" maxLength={120} value={currentGroup.name} disabled={readOnly}
            onChange={event => update(groups.map(group => group.group_id === currentGroupId ? { ...group, name: event.target.value } : group))} /></label>
          {visibleLogs.length === 0 && <button type="button" className="text-button" disabled={readOnly} onClick={() => {
            update(groups.filter(group => group.group_id !== currentGroupId));
            setEmptyGroupId(null);
          }}>{w("빈 그룹 삭제", "Delete empty group")}</button>}
        </details>}
      </section>
      </div>
      <section className="pws-group-pane pws-group-source pws-panel">
        <div className="pws-group-pane-heading"><h3>{w("로그 원문", "Raw log")}</h3>{current?.waf_vendor && <span title={current.waf_vendor}>{current.waf_vendor}</span>}</div>
        {current && <div className="pws-group-source-toolbar">
          <strong title={current.case_name || undefined}>{current.case_name || w("이름 없는 로그", "Unnamed log")}</strong>
          {groups.length > 0 && !locked && <label><span>{w("그룹 이동", "Move to group")}</span>
            <select value={currentGroupId} disabled={readOnly} onChange={event => move(current.case_id, event.target.value)}>
              <option value={UNCLASSIFIED_PARSER_GROUP}>{w("미분류", "Unclassified")}</option>
              {parserLogMoveTargets(groups, cases, current.case_id).map(row => <option key={row.group_id} value={row.group_id}>{row.name || w("이름 없는 그룹", "Unnamed group")}</option>)}
            </select>
          </label>}
        </div>}
        {failure && <details className="pws-group-failure"><summary>{w("생성하지 못한 이유", "Generation failure")}</summary>
          <p>{failure.reason}</p>
          {onTask && <button type="button" className="text-button" disabled={busy || dirty} onClick={() => onTask({ kind: "review_generation", group_id: currentGroupId })}>{w("추출 결과에서 확인", "Inspect extraction results")}</button>}
        </details>}
        {original.loading ? <p className="pws-group-empty" role="status">{w("원문을 불러오는 중…", "Loading source…")}</p> : original.error ? <div className="pws-group-empty" role="alert"><p>{original.error}</p><button type="button" className="secondary" onClick={original.retry}>{w("원문 다시 불러오기", "Reload source")}</button></div> : <ParserSourceViewer value={original.item?.raw_payload} label={w("선택한 로그 원문", "Selected raw log")} resetKey={current?.case_id}
          searchable={Boolean(current)} emptyLabel={current ? undefined : w("로그를 선택하면 여기에 표시합니다.", "Select a log to see its source.")} />}
      </section>
    </div>
    <p className="pws-group-footnote">{w(
      `생성용 로그 ${cases.length}건${dirty ? " / 변경사항 저장 전" : ""}`,
      `${cases.length} authoring logs${dirty ? " / unsaved changes" : ""}`)}</p>
    <p className="sr-only" role="status" aria-live="polite">{announcement}</p>
  </section>;
}
