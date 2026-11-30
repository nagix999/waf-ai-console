import { useState } from "react";
import { useConsolePreferences } from "./consolePreferences.jsx";
import { parserFramingDraftIssue, parserFramingPayload } from "./parserWorkbenchV2.js";

export function ParserFramingSummary({ framing, confirmed = false }) {
  const { locale } = useConsolePreferences(), w = (ko, en) => locale === "en" ? en : ko;
  if (!framing?.kind || framing.kind === "none") return null;
  const line = framing.kind === "capture_layout" ? framing.line_separator : framing.kind === "reserved_separator" ? framing.value : null;
  const terminal = framing.kind === "capture_layout" ? framing.terminal_marker : framing.kind === "terminal_marker" ? framing.value : null;
  return <div className="pw-framing-summary" role="group" aria-label={w("수집 표기 검토", "Review capture notation")}>
    {line && <span>{w("줄/필드 구분", "Line/field separator")} <code>{JSON.stringify(line)}</code></span>}
    {terminal && <span>{w("끝 표시", "End marker")} <code>{JSON.stringify(terminal)}</code></span>}
    <span className="pw-framing-confirmation">{confirmed ? w("확인됨", "Confirmed") : w("확인 전", "Not confirmed")}</span>
  </div>;
}

export function ParserCaptureLayoutFields({ framing, scope, onChange }) {
  const { locale } = useConsolePreferences(), w = (ko, en) => locale === "en" ? en : ko;
  return <div className="pw-capture-layout-fields">
    <div className="pw-field-pair"><label>{w("줄/필드 구분 표기", "Line/field separator")}<input maxLength={64} spellCheck={false} autoComplete="off" value={framing.line_separator ?? ""} onChange={event => onChange({ ...framing, line_separator: event.target.value || null })} placeholder={w("예: #015#012", "e.g. #015#012")} /></label>
      <label>{w("끝 표시", "End marker")}<input maxLength={256} spellCheck={false} autoComplete="off" value={framing.terminal_marker ?? ""} onChange={event => onChange({ ...framing, terminal_marker: event.target.value || null })} placeholder={w("예: /@/", "e.g. /@/")} /></label></div>
    <p className="pw-inline-note">{scope === "body_only"
      ? w("본문 전용에서는 끝 표시만 지정하세요. 본문의 줄/필드 구분 표기는 바꾸지 않습니다. ' /@/ '의 앞뒤 공백도 설정의 일부입니다.", "For body-only content, specify only an end marker. Do not replace line/field notation within the body. Leading and trailing spaces in ' /@/ ' are part of the setting.")
      : w("장비가 붙인 구분 표기로 확인한 뒤 처리합니다. 실제 줄바꿈은 별도 표기가 필요 없고, 문자 \\r\\n은 역슬래시까지, ' /@/ '는 앞뒤 공백까지 입력하세요. 끝 표시는 있을 때만 제외합니다.", "Confirm the notation is device-added framing for this log format. Actual line breaks need no separator token. Preserve the backslashes in literal \\r\\n and the spaces in ' /@/ '. Remove an end marker only when present.")}</p>
  </div>;
}

export function ParserExtractionHelp({ kind, scope, isV2 }) {
  const { locale } = useConsolePreferences(), w = (ko, en) => locale === "en" ? en : ko;
  if (kind === "json_string") return <p className="pw-inline-note">{w("payload가 실제 JSON이고 요청 문자열이 키 안에 있을 때만 사용하세요. 본문이 텍스트라면 payload 전체를 선택하세요.", "Use only when the payload is an actual JSON envelope containing a request string. For a text body, choose Whole payload.")}</p>;
  if (kind !== "raw_payload") return null;
  return <p className="pw-inline-note">{isV2 && scope === "body_only"
    ? w("본문 전용은 일반 텍스트와 multipart 본문도 지원합니다. JSON으로 바꾸지 않고 원문을 읽습니다. 수집 범위와 경계 확인은 별도로 저장해야 합니다.", "Body-only supports plain text and multipart bodies without converting the source to JSON. Scope and boundary confirmation must be saved separately.")
    : w("payload를 추출 구간으로 사용합니다. 수집 범위와 경계 처리는 다음 단계에서 별도로 확인합니다.", "Use the payload as the extraction region. Confirm scope and framing separately in the next step.")}</p>;
}

// Edit a declarative draft in short sections. Rules never execute in the browser.
export default function ParserRuleEditor({ rule, busy, onApply, onCancel }) {
  const { locale } = useConsolePreferences(), w = (ko, en) => locale === "en" ? en : ko;
  const [name, setName] = useState(rule.name), [match, setMatch] = useState(JSON.stringify(rule.match, null, 2)), [extract, setExtract] = useState({ ...rule.extract }), [capture, setCapture] = useState({ ...rule.capture }), [error, setError] = useState(""), [step, setStep] = useState(0);
  const isV2 = ["parser-rule-proposal-v2", "parser-rule-proposal-v3"].includes(rule.schema_version) || Boolean(rule.content_scope);
  const [schemaVersion, setSchemaVersion] = useState(rule.schema_version);
  const [scope, setScope] = useState(rule.content_scope || "http_request"), [framing, setFraming] = useState(rule.framing || { kind: "none" });
  const captureRestricted = isV2 && (scope === "body_only" || ["reserved_separator", "capture_layout"].includes(framing.kind));
  const incompatible = captureRestricted && (capture.line_endings !== "actual" || capture.request_line_whitespace !== "strict" || capture.skip_leading_blank_lines !== false);
  const framingIssue = parserFramingDraftIssue(framing, scope);
  const framingIssueText = ({
    capture_layout_empty: ["줄/필드 구분 표기나 끝 표시 중 하나 이상을 입력하세요.", "Enter a line/field separator, an end marker, or both."],
    capture_layout_body_separator: ["본문 전용에서는 줄/필드 구분 표기를 비우고 끝 표시만 사용하세요.", "For body-only content, leave the line/field separator empty and use only an end marker."],
    capture_layout_invalid_literal: ["길이 제한 안에서 실제 제어문자 없이 입력하세요. 공백만 있는 표기는 사용할 수 없습니다.", "Keep notation within its length limit and omit actual control characters. Whitespace-only notation is not supported."],
    capture_layout_ambiguous: ["한 표기가 다른 표기의 일부이면 구분하기 어렵습니다. 서로 다른 표기를 사용하거나 정확히 같은 표기를 확인하세요.", "One token cannot be part of the other. Use distinct tokens, or confirm exactly identical notation."],
  })[framingIssue];
  const change = (key, value) => setExtract(current => ({ ...current, [key]: value }));
  function changeFraming(kind) {
    setFraming(kind === "capture_layout" ? { kind, line_separator: null, terminal_marker: null }
      : kind === "none" ? { kind } : { kind, value: kind === "reserved_separator" ? "/@/" : "" });
    if (kind === "capture_layout") setSchemaVersion("parser-rule-proposal-v3");
    setError("");
  }
  function method(kind) { setExtract(({ raw_payload: { kind }, json_string: { kind, json_pointer: "" }, between_markers: { kind, start_marker: "", end_marker: "", start_anchor: "line_start" }, regex_capture: { kind, pattern: "" } })[kind]); }
  function parseMatch() {
    const parsed = JSON.parse(match);
    if (!parsed || Array.isArray(parsed) || typeof parsed !== "object" || Object.keys(parsed).length !== 1 || !["all", "any"].includes(Object.keys(parsed)[0]) || !Array.isArray(Object.values(parsed)[0]) || !Object.values(parsed)[0].length) throw new Error();
    return parsed;
  }
  function next() {
    setError("");
    if (!step) {
      try { parseMatch(); }
      catch { setError(w("적용 조건을 all 또는 any 조건 배열로 작성하세요.", "Use an all or any predicate array for matching conditions.")); return; }
      if (!name.trim()) { setError(w("규칙 이름을 입력하세요.", "Enter a rule name.")); return; }
    }
    setStep(current => Math.min(2, current + 1));
  }
  function submit(event) {
    event.preventDefault(); setError("");
    if (step < 2) { next(); return; }
    if (framingIssueText) { setError(w(...framingIssueText)); return; }
    if (incompatible) { setError(w("이 수집 범위에 맞는 옵션을 명시적으로 선택하세요.", "Explicitly choose options compatible with this collection scope.")); return; }
    let parsed;
    try { parsed = parseMatch(); }
    catch { setStep(0); setError(w("적용 조건을 all 또는 any 조건 배열로 작성하세요.", "Use an all or any predicate array for matching conditions.")); return; }
    onApply({ ...rule, name: name.trim(), match: parsed, extract, capture, ...(isV2 ? { schema_version: schemaVersion, content_scope: scope, framing: parserFramingPayload(framing) } : {}) });
  }
  const labels = [["형식 식별", "Identification"], ["구간 추출", "Extraction"], ["수집 범위와 경계", "Scope and boundary"]];
  return <form className="parser-form pw-rule-editor" onSubmit={submit}><p className="pw-inline-note">{w("표현식은 서버에서 검사합니다. 초안을 바꾸면 기존 파싱 검증은 무효가 됩니다.", "The server checks expressions. Editing a draft invalidates earlier parsing validation.")}</p><ol className="pw-editor-progress" aria-label={w("규칙 편집 순서", "Rule editing steps")}>{labels.map(([ko, en], index) => <li key={en} aria-current={step === index ? "step" : undefined}><button type="button" disabled={busy} onClick={() => { setStep(index); setError(""); }}>{index + 1}. {w(ko, en)}</button></li>)}</ol>
    <fieldset disabled={busy} className="pw-rule-editor-section">
      {step === 0 && <><label>{w("규칙 이름", "Rule name")}<input required maxLength={120} value={name} onChange={event => setName(event.target.value)} /></label><label>{w("적용 조건 JSON", "Matching conditions JSON")}<textarea rows={7} spellCheck={false} maxLength={16000} value={match} onChange={event => setMatch(event.target.value)} /><small>{w("포장 구조만 지정하세요. 공격 내용이나 정오탐 판정을 조건으로 사용하지 마세요.", "Describe wrapper structure, not attack content or a desired verdict.")}</small></label></>}
      {step === 1 && <>
        <label>{w("추출 방식", "Extraction method")}<select value={extract.kind} onChange={event => method(event.target.value)}><option value="raw_payload">{isV2 ? w("payload 전체", "Whole payload") : w("HTTP 요청 전체", "Whole HTTP request")}</option><option value="json_string">{w("JSON 문자열 키", "JSON string key")}</option><option value="between_markers">{w("시작 / 종료 표식", "Start / end markers")}</option><option value="regex_capture">{w("제한된 정규식", "Bounded regex")}</option></select></label>
        {extract.kind === "json_string" && <label>{w("JSON Pointer", "JSON Pointer")}<input maxLength={512} value={extract.json_pointer} onChange={event => change("json_pointer", event.target.value)} placeholder="/request_text" /></label>}
        {extract.kind === "between_markers" && <><div className="pw-field-pair"><label>{w("시작 표식", "Start marker")}<input required maxLength={256} value={extract.start_marker} onChange={event => change("start_marker", event.target.value)} /></label><label>{w("종료 표식", "End marker")}<input required maxLength={256} value={extract.end_marker} onChange={event => change("end_marker", event.target.value)} /></label></div><label>{w("시작 위치", "Start anchor")}<select value={extract.start_anchor} onChange={event => change("start_anchor", event.target.value)}><option value="line_start">{w("줄 시작", "Line start")}</option><option value="payload_start">{w("원문 시작", "Payload start")}</option></select></label></>}
        {extract.kind === "regex_capture" && <label>{w("정규식", "Regex")}<textarea required rows={5} maxLength={1024} value={extract.pattern} spellCheck={false} onChange={event => change("pattern", event.target.value)} /><small>{w("서버가 허용한 문법과 시간 및 입력 제한을 적용합니다. 브라우저에서는 실행하지 않습니다.", "Server syntax, time and input limits apply. Nothing executes in the browser.")}</small></label>}
        <ParserExtractionHelp kind={extract.kind} scope={scope} isV2={isV2} />
      </>}
      {step === 2 && <>{isV2 && <>
        <div className="pw-field-pair"><label>{w("수집된 내용", "Collected content")}<select value={scope} onChange={event => setScope(event.target.value)}><option value="http_request">{w("HTTP 요청", "HTTP request")}</option><option value="http_partial">{w("HTTP 일부", "Partial HTTP")}</option><option value="body_only">{w("본문 전용", "Body only")}</option></select></label>
          <label>{w("수집 경계 처리", "Collection boundary handling")}<select value={framing.kind} onChange={event => changeFraming(event.target.value)}><option value="none">{w("처리하지 않음 / 원문 보존", "None / preserve source")}</option><option value="capture_layout">{w("구분 표기와 끝 표시", "Separator notation and end marker")}</option><option value="terminal_marker">{w("확인한 끝 표시만 제외", "Exclude confirmed terminal marker")}</option><option value="reserved_separator">{w("확인한 예약 구분자 경계", "Confirmed reserved separator")}</option></select></label></div>
        {framing.kind === "capture_layout" ? <ParserCaptureLayoutFields framing={framing} scope={scope} onChange={setFraming} /> : <>
          <p className="pw-inline-note">{w("이 로그 형식에서 장비가 붙인 구분 표기로 확인한 뒤 처리합니다. 없는 필드를 미수집으로 단정하지 마세요.", "Process notation only after confirming the device added it for this log format. Missing fields alone do not prove non-collection.")}</p>
          {framing.kind !== "none" && <label>{w("경계 문자열", "Boundary text")}<input required maxLength={256} readOnly={framing.kind === "reserved_separator"} value={framing.value || ""} onChange={event => setFraming(current => ({ ...current, value: event.target.value }))} /></label>}
        </>}
        {framingIssueText && <p className="pw-warning" role="alert">{w(...framingIssueText)}</p>}
        {schemaVersion === "parser-rule-proposal-v3" && rule.schema_version !== schemaVersion && <p className="pw-inline-note">{w("새 수집 표기를 지원하는 초안으로 변경됩니다. 저장과 형식 확인 전에는 적용되지 않습니다.", "This draft will support the new capture notation. It is not applied before saving and confirming the format.")}</p>}
        <p className="pw-inline-note">{w("편집만으로 승인되지 않습니다. 원문과 대조한 수집 범위와 경계 확인을 따로 저장해야 합니다.", "Editing is not approval. Separately save human confirmation of scope and framing against the source.")}</p>
      </>}
        <div className="pw-field-pair"><label>{w("줄바꿈 형식", "Line ending format")}<select value={capture.line_endings} disabled={captureRestricted} onChange={event => setCapture(value => ({ ...value, line_endings: event.target.value }))}><option value="actual">{w("실제 줄바꿈", "Actual line breaks")}</option><option value="escaped_crlf">{w("문자로 저장된 \\r\\n", "Literal \\r\\n")}</option><option value="escaped_lf">{w("문자로 저장된 \\n", "Literal \\n")}</option></select></label><label>{w("요청 줄 공백", "Request line spaces")}<select value={capture.request_line_whitespace} disabled={captureRestricted} onChange={event => setCapture(value => ({ ...value, request_line_whitespace: event.target.value }))}><option value="strict">{w("기존 형식", "Strict")}</option><option value="flexible">{w("탭 / 연속 공백 허용", "Allow tabs / repeated spaces")}</option></select></label></div>
        <label className="checkbox-row"><input type="checkbox" checked={capture.skip_leading_blank_lines} disabled={captureRestricted} onChange={event => setCapture(value => ({ ...value, skip_leading_blank_lines: event.target.checked }))} />{w("앞쪽 빈 줄 건너뛰기", "Skip leading blank lines")}</label>
        {captureRestricted && <div className={incompatible ? "pw-warning" : "pw-inline-note"}><span>{w("본문 전용과 수집 표기 처리는 실제 줄바꿈, 엄격한 공백 및 앞쪽 빈 줄 보존을 사용합니다.", "Body-only content and capture notation require actual line endings, strict spacing and preserved leading blanks.")}</span>{incompatible && <button type="button" className="secondary" onClick={() => setCapture({ line_endings: "actual", request_line_whitespace: "strict", skip_leading_blank_lines: false })}>{w("이 형식에 맞는 옵션으로 변경", "Use compatible options")}</button>}</div>}
      </>}
    </fieldset>{error && <p className="error" role="alert">{error}</p>}<div className="pw-format-modal-footer"><button type="button" className="text-button" disabled={busy} onClick={onCancel}>{w("취소", "Cancel")}</button><div className="parser-actions">{step > 0 && <button type="button" className="secondary" disabled={busy} onClick={() => { setStep(current => current - 1); setError(""); }}>{w("이전", "Previous")}</button>}{step < 2 ? <button type="submit" className="primary" disabled={busy}>{w("다음", "Next")} →</button> : <button type="submit" className="primary" disabled={busy || !name.trim() || incompatible || Boolean(framingIssue)}>{w("수정 초안 반영", "Use edited draft")}</button>}</div></div>
  </form>;
}
