import { useEffect, useRef, useState } from "react";
import { useConsolePreferences } from "./consolePreferences.jsx";
import ParserRuleEditor from "./ParserRuleEditor.jsx";
import ParserJsonInspector from "./ParserJsonInspector.jsx";
import { latestGroupProposal } from "./parserWorkbenchV2.js";
import { parserAuthoringCases, parserLogGroupDraft, parserLogGroupsPayload } from "./parserLogGroups.js";

export function parserAdvancedGroupsPayload(session, groupId, rule, target) {
  const originals = session.groups || [];
  const drafts = parserLogGroupDraft(session).map(row => row.group_id === groupId
    ? { ...row, rule, generation_status: undefined, target_rule_id: target ?? row.target_rule_id,
      format_confirmation: { scope: false, framing: false } } : row);
  const payload = parserLogGroupsPayload(drafts, parserAuthoringCases(session));
  // The ordinary group-move serializer deliberately clears failed drafts.
  // Technical edits must not erase another group's saved declaration/history.
  payload.groups = payload.groups.map(row => {
    if (row.group_id === groupId) return row;
    const original = originals.find(item => item.group_id === row.group_id);
    return { ...row, ...(original.content_scope ? { content_scope: original.content_scope } : {}),
      ...(original.framing ? { framing: original.framing } : {}),
      format_confirmation: { scope: original.format_confirmation?.scope === true, framing: original.format_confirmation?.framing === true } };
  });
  return payload;
}

// Optional technical editing only. Scope/framing approval lives beside the
// source in the normal review flow, never in this editor.
export default function ParserAdvancedEdit({ session, busy, onSave, onClose, onCancel = onClose, onDirty, onImprove, onModel, initialGroupId = "" }) {
  const { locale } = useConsolePreferences(), w = (ko, en) => locale === "en" ? en : ko;
  const [id, setId] = useState(initialGroupId), [target, setTarget] = useState(null), [dirty, setDirty] = useState(false);
  const editingRevision = useRef(session.revision), stale = editingRevision.current !== session.revision;
  const groups = session.groups || [], current = groups.find(row => row.group_id === id) || groups[0];
  const proposal = current?.rule || latestGroupProposal(session, current?.group_id);
  useEffect(() => { onDirty?.(dirty); }, [dirty, onDirty]);
  useEffect(() => () => onDirty?.(false), [onDirty]);
  async function save(rule) {
    if (busy || stale || session.rules_locked) return;
    const payload = parserAdvancedGroupsPayload(session, current.group_id, rule, target);
    if (await onSave(payload.groups, payload.unclassified)) { setDirty(false); onClose(); }
  }
  return <section className="pw-advanced-editor">
    {stale && <p className="error" role="alert">{w("저장된 파서가 바뀌었습니다. 이 창을 닫고 다시 열어 최신 내용을 확인하세요. 작성한 내용은 아직 저장하지 않았습니다.", "The saved parser changed. Close and reopen this editor to review the latest version. Your edits have not been saved.")}</p>}
    <p className="pw-inline-note">{w("적용 조건과 추출 방식을 직접 수정할 때만 사용하세요. 수정한 그룹은 원문 확인과 검사를 다시 해야 합니다.", "Use this editor only to change matching and extraction. Edited groups require source review and a new check.")}</p>
    <label>{w("편집할 그룹", "Group to edit")}<select value={current?.group_id || ""} disabled={busy || dirty} onChange={event => { setId(event.target.value); setTarget(null); }}>
      {!groups.length && <option value="">{w("그룹 없음", "No groups")}</option>}{groups.map(row => <option key={row.group_id} value={row.group_id}>{row.name}</option>)}
    </select></label>
    {!session.rules_locked && current && onModel && <button type="button" className="secondary" disabled={busy || stale || dirty} onClick={() => onModel("generate", [current.group_id])}>{w("이 그룹의 파서 다시 만들기", "Recreate this group's parser")}</button>}
    {session.rules_locked ? <><p className="pw-warning">{w("검사를 시작한 파서는 수정할 수 없습니다. 새 로그로 개선 작업을 만들어 주세요.", "A parser is locked once checks begin. Start improvement work with fresh logs.")}</p>
      {proposal && <ParserJsonInspector value={proposal} label={w("저장한 파서", "Saved parser")} />}
      {onImprove && <button type="button" className="primary" disabled={busy} onClick={onImprove}>{w("새 개선 작업", "New improvement work")}</button>}</>
      : proposal ? <div onChangeCapture={() => setDirty(true)}>
        <label>{w("저장 방법", "Save as")}<select value={target ?? current.target_rule_id ?? ""} disabled={busy} onChange={event => setTarget(event.target.value)}>
          <option value="">{w("새 파서로 추가", "Add a new parser")}</option>{(session.baseline_rules || []).filter(row => row.waf_vendor?.trim().toLocaleLowerCase() === current.waf_vendor?.trim().toLocaleLowerCase()).map(row => <option key={row.rule_id} value={row.rule_id}>{row.name}</option>)}
        </select></label>
        <ParserRuleEditor key={current.group_id} rule={proposal} busy={busy || stale} onCancel={onCancel} onApply={save} />
      </div> : <p>{w("이 그룹은 아직 파서가 없습니다. 원래 화면에서 ‘다시 시도’를 눌러 주세요.", "This group has no parser yet. Use Retry on the review screen.")}</p>}
  </section>;
}
