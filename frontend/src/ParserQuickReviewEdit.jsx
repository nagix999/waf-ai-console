import { useState } from "react";
import { useConsolePreferences } from "./consolePreferences.jsx";
import { ParserFramingSummary } from "./ParserRuleEditor.jsx";
import { parserQuickFramingValues, parserQuickReviewDraft } from "./ParserQuickReviewEditState.js";

// Inline editor content. The parent owns the revision fence and save.
export default function ParserQuickReviewEdit({ group, kind, busy, onSave, onClose }) {
  const { locale } = useConsolePreferences(), w = (ko, en) => locale === "en" ? en : ko;
  const rule = group?.rule, initial = parserQuickFramingValues(rule);
  const [scope, setScope] = useState(rule?.content_scope || "http_request");
  const [lineSeparator, setLineSeparator] = useState(initial.lineSeparator), [terminalMarker, setTerminalMarker] = useState(initial.terminalMarker);
  const [removeHeadSeparator, setRemoveHeadSeparator] = useState(false), [acknowledgeCapture, setAcknowledgeCapture] = useState(false);
  const [saving, setSaving] = useState(false);
  const draft = parserQuickReviewDraft(rule, { kind, scope, lineSeparator, terminalMarker, removeHeadSeparator, acknowledgeCapture });
  const disabled = busy || saving;
  const errors = {
    body_separator: ["본문만 읽을 때는 HTTP 줄 구분 표기를 사용하지 않습니다.", "Body-only captures do not use HTTP head separators."],
    capture_layout_empty: ["구분 표기나 끝 표시를 입력하세요.", "Enter a separator or an end marker."],
    capture_layout_body_separator: ["본문만 읽을 때는 줄 구분 표기를 비우세요.", "Leave the line separator empty for body-only captures."],
    capture_layout_invalid_literal: ["실제 제어문자나 공백만 있는 표기는 사용할 수 없습니다. 입력 길이도 확인하세요.", "Actual control characters or whitespace-only tokens are not supported. Check the length too."],
    capture_layout_ambiguous: ["서로 다른 표기가 겹칩니다. 한 표기가 다른 표기의 일부가 되지 않게 입력하세요.", "The tokens overlap. One distinct token cannot contain the other."],
  };
  if (!rule) return <p>{w("이 그룹에는 아직 만든 파서가 없습니다.", "No parser has been created for this group.")}</p>;
  async function save(event) {
    event.preventDefault();
    if (disabled || !draft.rule || !draft.changed) return;
    setSaving(true);
    try { if (await onSave(draft.rule)) onClose?.(); }
    finally { setSaving(false); }
  }
  return <form className="parser-form pw-quick-review-edit" onSubmit={save}>
    <p>{group.name}</p>
    {kind === "scope" ? <>
      <label>{w("이 그룹의 로그에는 무엇이 담겨 있나요?", "What is collected in this group's logs?")}<select value={scope} disabled={disabled}
        onChange={event => { setScope(event.target.value); setRemoveHeadSeparator(false); setAcknowledgeCapture(false); }}>
        <option value="http_request">{w("HTTP 요청", "HTTP request")}</option>
        <option value="http_partial">{w("HTTP 요청 일부", "Partial HTTP request")}</option>
        <option value="body_only">{w("HTTP 본문만", "HTTP body only")}</option>
      </select></label>
      <p className="pw-inline-note">{w("필드를 못 찾았다는 이유만으로 본문만 수집했다고 판단하지 마세요. 원문과 실제 로그 수집 방식을 비교하세요.",
        "A missing field does not prove body-only collection. Compare the source and how the device collects logs.")}</p>
      {draft.removeRequired && <div className="pw-warning"><ParserFramingSummary framing={rule.framing} />
        <label className="checkbox-row"><input type="checkbox" disabled={disabled} checked={removeHeadSeparator} onChange={event => setRemoveHeadSeparator(event.target.checked)} />
          {w("본문만 읽으므로 HTTP 줄 구분 처리를 해제합니다. 끝 표시는 유지합니다.", "Disable HTTP head-separator handling for body-only content. Keep the end marker, if any.")}</label>
      </div>}
    </> : <>
      <div className="pw-field-pair"><label>{w("줄을 나누는 장비 표기", "Device notation between lines")}<input autoComplete="off" spellCheck={false} maxLength={64}
        value={lineSeparator} disabled={disabled} placeholder={w("예: #015#012", "e.g. #015#012")} onChange={event => { setLineSeparator(event.target.value); setAcknowledgeCapture(false); }} /></label>
        <label>{w("맨 끝에 붙는 장비 표시", "Device marker at the end")}<input autoComplete="off" spellCheck={false} maxLength={256}
          value={terminalMarker} disabled={disabled} placeholder={w("예: /@/", "e.g. /@/")} onChange={event => { setTerminalMarker(event.target.value); setAcknowledgeCapture(false); }} /></label></div>
      <p className="pw-inline-note">{w("실제 줄바꿈은 첫 칸을 비우세요. 문자 \\r\\n과 앞뒤 공백은 그대로 입력합니다. 두 칸 모두 비우면 표기를 처리하지 않습니다.",
        "Leave the first field empty for actual line breaks. Preserve literal \\r\\n and surrounding spaces. Leave both empty to disable notation handling.")}</p>
      <ParserFramingSummary framing={lineSeparator || terminalMarker ? { kind: "capture_layout", line_separator: lineSeparator || null, terminal_marker: terminalMarker || null } : { kind: "none" }} />
      {draft.rule?.framing?.kind === "capture_layout" && rule.framing?.kind !== "capture_layout" && <p className="pw-inline-note">{w(
        "저장하면 새 구분 표기 처리로 바뀝니다. 끝 표시는 있을 때만 제외하며, 원문 확인과 검사를 다시 해야 합니다.",
        "Saving switches this draft to capture-notation handling. An end marker is excluded only when present. Source review and checks must be repeated.")}</p>}
    </>}
    {draft.captureRequired && <div className="pw-warning"><p>{w("이 선택은 실제 줄바꿈, 엄격한 요청 줄 공백, 앞쪽 빈 줄 유지 옵션이 필요합니다.",
      "This selection requires actual line breaks, strict request-line spacing and preserved leading blank lines.")}</p>
      <label className="checkbox-row"><input type="checkbox" disabled={disabled} checked={acknowledgeCapture} onChange={event => setAcknowledgeCapture(event.target.checked)} />
        {w("기존 처리 옵션을 위 옵션으로 바꾸는 것에 동의합니다.", "I agree to replace the current capture options with these options.")}</label></div>}
    {draft.issue && errors[draft.issue] && <p className="error" role="alert">{w(...errors[draft.issue])}</p>}
    <p className="pw-inline-note">{w("초안만 수정합니다. 저장 후 원문과 대조해 수집 방식을 다시 확인하세요. 원문과 운영 파서는 바뀌지 않습니다.",
      "This edits a draft only. Confirm the collection details against the source again after saving. The original payload and Production parser are unchanged.")}</p>
    <div className="parser-actions"><button type="button" className="secondary" disabled={disabled} onClick={onClose}>{w("취소", "Cancel")}</button>
      <button type="submit" className="primary" disabled={disabled || !draft.rule || !draft.changed}>{w("수정 저장", "Save changes")}</button></div>
  </form>;
}
