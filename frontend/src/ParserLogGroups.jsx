import { useEffect, useMemo, useRef, useState } from "react";
import { useConsolePreferences } from "./consolePreferences.jsx";
import ParserSourceViewer from "./ParserSourceViewer.jsx";
import ParserTaskSummary from "./ParserTaskSummary.jsx";
import ParserAuthoringProgress from "./ParserAuthoringProgress.jsx";
import { parserGenerationFailure, parserWorkflowSummary } from "./parserWorkflow.js";
import { currentParserAuthoringProgress } from "./parserAuthoringProgress.js";
import { UNCLASSIFIED_PARSER_GROUP, PARSER_LOG_GROUP_LIMIT, parserAuthoringCases, parserLogGroupDraft,
  parserLogGroupMembers, parserLogMoveTargets, moveParserLog, parserLogGroupsReady, parserLogGroupsPayload,
  parserLogGroupSnapshotKey, parserLogGroupCacheEntry, restoreParserLogGroupCache, rememberParserLogGroupDraft, parserLogGroupId } from "./parserLogGroups.js";
import "./parserLogGroups.css";

const DRAG_TYPE = "application/x-waf-parser-group-log";

export default function ParserLogGroups({ session, busy = false, profiles = [], onDirty, onModel, onConfirm, onBuildParser, onContinue, draftStore, selectionStore, onTask, onSources, progressDialogOpen, onProgressDialogOpenChange, inlineSetup }) {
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
  const [announcement, setAnnouncement] = useState(""), [over, setOver] = useState(null);
  const accepted = useRef({ id: session.id, key: initial.current.key }), latest = useRef(null), pendingSave = useRef(false), drag = useRef(null);
  latest.current = { id: session.id, key: snapshotKey, groups: incomingGroups, cases };
  const locked = session.rules_locked === true, readOnly = busy || saving || stale || locked || dirty && accepted.current.key !== snapshotKey;
  const current = cases.find(item => item.case_id === selected) || cases[0];
  useEffect(() => { if (current) selectionStore?.set(session.id, current.case_id); }, [session.id, current?.case_id, selectionStore]);
  const unclassified = parserLogGroupMembers(groups, cases, UNCLASSIFIED_PARSER_GROUP);
  const ready = parserLogGroupsReady(groups, cases), needsSave = dirty || session.groups_confirmed !== true;
  const preparedCount = groups.filter(group => group.rule && group.generation_status !== "failed").length;
  const prepared = groups.length > 0 && preparedCount === groups.length;
  const canModel = !readOnly && !dirty && profiles.length > 0 && Boolean(onModel);
  const liveAuthoring = busy && Boolean(currentParserAuthoringProgress(session));

  function adopt(snapshot) {
    draftStore?.delete?.(snapshot.id);
    setGroups(snapshot.groups); setDirty(false); setStale(false);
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
    update(result.groups); setSelected(caseId);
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
    drag.current = { token, caseId: item.case_id, snapshotKey }; setSelected(item.case_id);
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
  function renderCard(group) {
    const id = group?.group_id || UNCLASSIFIED_PARSER_GROUP, rows = group ? parserLogGroupMembers(groups, cases, id) : unclassified;
    const name = group?.name || w("미분류", "Unclassified");
    return <section key={id} className={`parser-log-group-card${over === id ? " is-drop-target" : ""}${group ? "" : " is-unclassified"}`} data-group-id={id}
      role="group" aria-label={group ? w(`그룹: ${name}`, `Group: ${name}`) : w("미분류 로그", "Unclassified logs")}
      onDragOver={event => acceptDrag(event, id)} onDrop={event => drop(event, id)} onDragLeave={event => { if (!event.currentTarget.contains(event.relatedTarget)) setOver(null); }}>
      <div className="parser-log-group-heading">{group ? <input aria-label={w(`${name} 그룹 이름`, `${name} group name`)} maxLength={120} disabled={readOnly} value={group.name}
        onChange={event => update(groups.map(row => row.group_id === id ? { ...row, name: event.target.value } : row))} /> : <h3>{w("미분류", "Unclassified")}</h3>}<span>{rows.length}{w("건", " logs")}</span>
        {group && !rows.length && <button type="button" className="text-button" disabled={readOnly} aria-label={w(`${name} 빈 그룹 삭제`, `Delete empty group ${name}`)} onClick={() => update(groups.filter(row => row.group_id !== id))}>{w("삭제", "Delete")}</button>}</div>
      <p className="parser-log-group-vendor" title={group?.waf_vendor || undefined}>{group ? group.waf_vendor || w("첫 로그의 벤더로 정해집니다.", "The first log sets the vendor.") : w("다른 그룹으로 옮기거나 미분류로 남길 수 있습니다.", "Move these logs into a group or leave them unclassified.")}</p>
      {group && <div className="parser-group-build-status"><span>{group.generation_status === "failed" ? w("확인 필요", "Needs attention") : group.rule ? w("초안 생성됨 / 별도 검증 전", "Draft created / before separate validation") : w("아직 파서 없음", "No parser yet")}</span>
        {group.generation_status === "failed" && <button type="button" className="text-button" disabled={busy || dirty} onClick={() => onTask?.({ kind: "review_generation", group_id: id })}>{w("실패 원인 보기", "Review failure")}</button>}</div>}
      {group?.generation_status === "failed" && <p className="parser-group-failure-reason">{parserGenerationFailure(session, id, locale === "en").reason}</p>}
      <ul className="parser-log-group-rows">{rows.map(item => <li key={item.case_id} className={`parser-group-log${current?.case_id === item.case_id ? " is-selected" : ""}`} data-case-id={item.case_id} draggable={!readOnly}
        onDragStart={event => startDrag(event, item)} onDragEnd={() => { drag.current = null; setOver(null); }}>
        <button type="button" className="parser-group-log-select" title={item.case_name || undefined} aria-pressed={current?.case_id === item.case_id} onClick={() => setSelected(item.case_id)}><span className="parser-group-drag-handle" aria-hidden="true">⠿</span><span>{item.case_name || w("이름 없는 로그", "Unnamed log")}</span></button>
        <label><span className="sr-only">{w(`${item.case_name || "로그"} 그룹 이동`, `Move ${item.case_name || "log"} to group`)}</span><select value={id} title={name} disabled={readOnly} onChange={event => move(item.case_id, event.target.value)}>
          <option value={UNCLASSIFIED_PARSER_GROUP}>{w("미분류", "Unclassified")}</option>{parserLogMoveTargets(groups, cases, item.case_id).map(row => <option key={row.group_id} value={row.group_id}>{row.name || w("이름 없는 그룹", "Unnamed group")}</option>)}</select></label>
      </li>)}</ul>{!rows.length && <p className="parser-log-group-empty">{w("여기로 로그를 끌어 놓으세요.", "Drag logs here.")}</p>}
    </section>;
  }
  return <section className="parser-log-groups" aria-label={w("로그 그룹 나누기", "Organize log groups")} aria-busy={saving || busy && !liveAuthoring}>
    {inlineSetup || !liveAuthoring && <ParserTaskSummary session={session} compact busy={busy || saving || stale} groupChangesPending={dirty} actionDisabled={dirty ? !ready : parserWorkflowSummary(session).next_action?.kind === "confirm_groups" && (!ready || !profiles.length && !prepared)} onViewIssues={onContinue} onAction={task => task.kind === "save_groups" ? save() : task.kind === "confirm_groups" ? build() : onTask?.(task)} />}
    <ParserAuthoringProgress session={session} hidden={Boolean(inlineSetup)} open={progressDialogOpen} onOpenChange={onProgressDialogOpenChange} onSelectCase={caseId => { if (cases.some(item => item.case_id === caseId)) setSelected(caseId); }} />
    <header className="parser-log-groups-title"><div><h2>{liveAuthoring ? w("그룹별 생성 상태", "Generation by group") : w("비슷한 로그를 함께 묶어 주세요", "Group logs that look alike")}</h2>{!liveAuthoring && <p>{w("그룹마다 파서를 하나 만듭니다. 잘못 묶인 로그만 드래그하거나 옆의 그룹을 바꿔 주세요.", "Each group gets one parser. Drag a misplaced log or choose another group beside it.")}</p>}</div><div className="parser-actions">
      <details className="pw-inline-tools pw-work-menu" onClick={event => { if (event.target.closest("button")) { event.currentTarget.querySelector("summary")?.focus({ preventScroll: true }); event.currentTarget.open = false; } }}
        onKeyDown={event => { if (event.key === "Escape") { event.preventDefault(); event.currentTarget.open = false; event.currentTarget.querySelector("summary")?.focus(); } }}><summary>{w("그룹 관리", "Group tools")}</summary><div className="pw-inline-tool-list">
        {onSources && <button type="button" onClick={onSources}>{w("선택한 로그 정보", "Selected log information")}</button>}
        {groups.length > 0 && <button type="button" disabled={!canModel} onClick={() => onModel("discover")}>{w("AI로 다시 묶기", "Regroup with AI")}</button>}
        <button type="button" disabled={readOnly || groups.length >= PARSER_LOG_GROUP_LIMIT} onClick={addGroup}>{w("새 그룹", "New group")}</button>
        {!needsSave && preparedCount > 0 && onContinue && <button type="button" disabled={busy || saving || stale} onClick={onContinue}>{w("추출된 필드 보기", "View extracted fields")}</button>}
        {groups.length > 0 && needsSave && !dirty && <button type="button" disabled={readOnly || !ready} onClick={save}>{w("그룹만 저장", "Save groups only")}</button>}
      </div></details></div></header>
    {locked && <p className="parser-group-notice">{w("검증을 위해 고정한 그룹입니다. 원문은 확인할 수 있지만 그룹은 바꿀 수 없습니다.", "These groups are locked for validation. You can review the source but cannot change grouping.")}</p>}
    {busy && !locked && !liveAuthoring && <p className="parser-group-notice" role="status">{w("작업 중입니다. 완료되면 그룹을 수정할 수 있습니다.", "Work is in progress. You can edit groups when it completes.")}</p>}
    {!profiles.length && !locked && <p className="parser-group-notice">{w("AI로 그룹을 나누려면 검증된 내부 vLLM 프로필이 필요합니다. 직접 그룹을 나누고 저장하는 것은 가능합니다.", "AI grouping requires a validated internal vLLM profile. You can still group logs manually and save them.")}</p>}
    {stale && <div className="parser-group-notice" role="alert"><span>{w("저장된 작업이 변경되었습니다. 옮긴 내용은 아직 저장되지 않았습니다.", "The saved work changed. Your moves have not been saved.")}</span><button type="button" className="secondary" disabled={busy || saving} onClick={() => { adopt(latest.current); setNotice(""); }}>{w("최신 그룹 다시 불러오기", "Reload latest groups")}</button></div>}
    {notice && <p className="error" role="alert">{notice}</p>}
    <div className="parser-log-groups-workspace"><div className="parser-log-group-board">
      {!groups.length && <div className="parser-log-group-start"><h3>{w("선택한 로그를 먼저 묶어 보세요", "Start by grouping the selected logs")}</h3><p>{w("AI가 비슷한 형식을 제안합니다. 제안된 그룹은 직접 바꿀 수 있습니다.", "AI proposes similar formats. You can change the suggested groups.")}</p></div>}
      <div className="parser-log-group-cards">{groups.map(renderCard)}{renderCard(null)}</div>
    </div><section className="parser-group-source"><div><h3>{w("payload 원문", "Raw payload")}</h3><span>{current?.case_name || w("로그를 선택하세요", "Select a log")}</span></div>
      <ParserSourceViewer value={current?.raw_payload} label={w("선택한 로그 원문", "Selected log source")} resetKey={current?.case_id} searchable />
      <p>{w("원문은 바꾸지 않습니다. 별도 검증용 로그는 여기서 보여주지 않습니다.", "The source is unchanged. Separate validation logs are not shown here.")}</p></section></div>
    <footer className="parser-log-groups-footer"><div><span>{w("선택한 로그", "Selected logs")} <strong>{cases.length}</strong></span><span>{w("그룹", "Groups")} <strong>{groups.length}</strong></span><span>{w("미분류", "Unclassified")} <strong>{unclassified.length}</strong></span>
      {dirty ? <span>{w("그룹 변경이 아직 저장되지 않았습니다.", "Group changes are not saved.")}</span> : session.groups_confirmed && <span>{session.automatic_regrouping?.grouping_source === "automatic" && session.automatic_regrouping.round_count > 0
        ? session.automatic_regrouping.lineage?.length > 0 ? w("자동 분리한 그룹 / 구성 저장됨", "Automatically regrouped / grouping saved") : w("자동 분리 시도 / 원래 그룹 유지", "Regrouping attempted / original groups retained")
        : w("그룹 확인됨", "Groups confirmed")}</span>}
      {preparedCount > 0 && <span>{w(`${groups.length}개 그룹 중 ${preparedCount}개 생성됨`, `${preparedCount} of ${groups.length} groups created`)}</span>}
      {groups.some(group => !group.case_ids.length) && <span>{w("빈 그룹은 로그를 넣거나 삭제하세요.", "Add logs to empty groups or delete them.")}</span>}
    </div></footer><p className="sr-only parser-group-announcement" role="status" aria-live="polite">{announcement}</p>
  </section>;
}
