// Presentation only. Never infer collection scope, run rules, or strip payload text here.
import { PARSER_HTTP_GENERATION_ISSUES, verifiedParserSpans } from "./parserWorkbench.js";
export const NORMALIZATION_FIELDS = {
  method: ["메서드", "Method"], uri: ["요청 경로", "Request path"], protocol: ["HTTP 버전", "HTTP version"],
  headers: ["헤더", "Headers"], query: ["쿼리", "Query"], body: ["본문", "Body"],
};
export const SCOPE_WORDS = {
  http_request: ["HTTP 요청", "HTTP request"], http_partial: ["HTTP 일부", "Partial HTTP"], body_only: ["본문 전용", "Body only"],
};
export const FIELD_STATE_WORDS = {
  extracted: ["추출됨", "Extracted"], uncollected: ["수집 대상 아님 확인", "Confirmed outside collection scope"],
  absent: ["수집된 구간에 없음", "Absent in collected content"], unknown: ["확인 필요", "Needs confirmation"], failed: ["추출 실패", "Extraction failed"],
};
export function workbenchV2Cases(session, heldout = false) {
  const previews = new Map((session?.preview?.items || []).map(row => [row.case_id, row]));
  return (session?.cases || []).filter(row => heldout ? true : row.role !== "holdout")
    .map(row => ({ ...row, ...(previews.get(row.case_id) || {}) }));
}
export function parserLogPage(cases, selectedId, offset = 0, limit = 5) {
  const size = Number.isSafeInteger(limit) && limit > 0 ? limit : 5;
  const current = cases.find(row => row.case_id === selectedId) || cases[0] || null;
  const lastOffset = Math.max(0, (Math.ceil(cases.length / size) - 1) * size);
  const pageOffset = Math.min(Math.max(0, offset), lastOffset);
  return { current, index: current ? cases.findIndex(row => row.case_id === current.case_id) : -1,
    offset: pageOffset, limit: size, rows: cases.slice(pageOffset, pageOffset + size), total: cases.length };
}
export function groupForCase(session, item) {
  if (!item) return null;
  const groups = session?.groups || [];
  return groups.find(group => group.case_ids?.includes(item.case_id)) || (item.role === "holdout"
    ? groups.find(group => item.group_ids?.includes(group.group_id)) : null) || null;
}
export function ruleName(session, ruleId) {
  if (!ruleId) return null;
  const group = (session?.groups || []).find(row => [row.rule_id, row.target_rule_id, row.group_id].includes(ruleId));
  return group?.rule?.name || group?.name || (session?.baseline_rules || []).find(row => row.rule_id === ruleId)?.name || null;
}
export function caseSelection(item) {
  return item?.candidate?.capture_selection || item?.candidate?.selection || {};
}
export function normalizationState(parsed, field) {
  let state = parsed?.normalization?.field_states?.[field === "uri" ? "request_target" : field] || parsed?.normalization?.field_states?.[field];
  if (state && typeof state === "object") state = state.state;
  return ({ not_collected: "uncollected", needs_confirmation: "unknown", extraction_failed: "failed" })[state] || state || "unknown";
}
// Edit only explicit rule draft fields. Never detect framing from payload text.
export function parserFramingPayload(framing) {
  if (framing?.kind !== "capture_layout") return framing;
  return { kind: "capture_layout", line_separator: framing.line_separator === "" ? null : framing.line_separator ?? null,
    terminal_marker: framing.terminal_marker === "" ? null : framing.terminal_marker ?? null };
}
export function parserFramingDraftIssue(framing, scope) {
  if (framing?.kind !== "capture_layout") return null;
  const value = parserFramingPayload(framing), line = value.line_separator, terminal = value.terminal_marker;
  if (!line && !terminal) return "capture_layout_empty";
  if (scope === "body_only" && line != null) return "capture_layout_body_separator";
  const invalid = (text, limit) => text != null && (typeof text !== "string" || !text || /^\p{White_Space}+$/u.test(text)
    || Array.from(text).length > limit || /[\p{Cc}\p{Cs}\p{Zl}\p{Zp}]/u.test(text));
  if (invalid(line, 64) || invalid(terminal, 256)) return "capture_layout_invalid_literal";
  if (line && terminal && line !== terminal && (line.includes(terminal) || terminal.includes(line))) return "capture_layout_ambiguous";
  return null;
}
export function proposedFieldSpans(diagnostic, field) {
  if (diagnostic?.source?.valid !== true) return [];
  const spans = diagnostic.parsed?.raw_source_spans || {};
  const rows = field === "uri" ? spans.path || spans.request_target : spans[field];
  return Array.isArray(rows) ? rows.map(span => Array.isArray(span) ? { start: span[0], end: span[1] } : span) : [];
}
export function actualFieldSpans(item, field) {
  if (field !== "uri" || item?.comparisons?.some(row => row.field === field)) return verifiedParserSpans(item, field);
  if (item?.valid_source_spans !== true) return [];
  const rows = item?.candidate?.raw_source_spans?.path;
  return Array.isArray(rows) ? rows.map(span => Array.isArray(span) ? { start: span[0], end: span[1] } : span) : verifiedParserSpans(item, field);
}
export function explicitUncollected(group, field) {
  return field !== "body" && group?.rule?.content_scope === "body_only" && group?.format_confirmation?.scope === true;
}
export function confirmedExcludedSpans(item) {
  const selection = caseSelection(item), selected = item?.selected_rule_id || selection.selected_rule_id || selection.rule_id;
  if (!selected) return [];
  return (item?.rule_diagnostics || []).filter(row => row.rule_id === selected && row.runtime_eligible === true && row.source?.valid === true)
    .flatMap(row => row.extraction?.excluded_spans || [])
    .filter(span => Array.isArray(span) && span.length === 2).map(([start, end]) => ({ start, end }));
}
export function sourceSegments(raw, highlighted = [], excluded = []) {
  const points = Array.from(typeof raw === "string" ? raw : "");
  const valid = spans => spans.filter(span => Number.isInteger(span?.start) && Number.isInteger(span?.end)
    && span.start >= 0 && span.end > span.start && span.end <= points.length);
  const marks = valid(highlighted), omissions = valid(excluded);
  const edges = [...new Set([0, points.length, ...marks.flatMap(span => [span.start, span.end]), ...omissions.flatMap(span => [span.start, span.end])])].sort((a, b) => a - b);
  return edges.slice(0, -1).map((start, index) => {
    const end = edges[index + 1];
    return { text: points.slice(start, end).join(""), highlighted: marks.some(span => start >= span.start && end <= span.end), excluded: omissions.some(span => start >= span.start && end <= span.end) };
  });
}
export function latestGroupProposal(session, groupId) {
  const record = (session?.group_attempts || []).find(row => row.group_id === groupId);
  return [...(record?.attempts || [])].reverse().find(row => row.proposal)?.proposal || null;
}
export function fixedRuleFailure(code, english = false) {
  const words = {
    parser_rule_not_matched: ["형식 식별 조건 불일치", "Format conditions do not match"],
    parser_prefix_mismatch: ["시작 조건 불일치", "Starting condition does not match"], parser_marker_missing: ["표식을 찾지 못함", "Marker not found"],
    parser_request_not_qualified: ["선언한 수집 범위로 읽지 못함", "Cannot read the declared scope"], parser_authoring_not_qualified: ["생성용 입력 검사 실패", "Authoring input check failed"],
    parser_format_confirmation_required: ["수집 형식 확인 필요", "Collection format needs confirmation"],
    parser_terminal_marker_missing: ["지정한 끝 표시가 없음", "Specified terminal marker is missing"],
    parser_separator_structure_unconfirmed: ["예약 구분자 경계를 확인할 수 없음", "Reserved separator boundaries cannot be established"],
    parser_framing_capture_unsupported: ["수집 범위와 경계 옵션 조합 확인 필요", "Review the scope and boundary option combination"],
    parser_capture_layout_empty: ["수집 구분 표기 또는 끝 표시 필요", "Capture separator notation or end marker is required"],
    parser_capture_layout_token_invalid: ["수집 표기의 문자와 길이 확인 필요", "Review capture notation characters and length"],
    parser_capture_layout_tokens_ambiguous: ["구분 표기와 끝 표시가 겹침", "Separator notation and end marker overlap"],
    parser_capture_layout_ambiguous: ["수집 구분 표기의 경계를 확인할 수 없음", "Capture notation boundaries are ambiguous"],
    parser_capture_layout_limit: ["수집 구분 표기 처리 한도 초과", "Capture notation processing limit exceeded"],
    parser_capture_layout_unrecognized: ["지정한 구분 표기로 HTTP 구조를 읽지 못함", "Cannot read HTTP structure with the specified notation"],
    parser_json_pointer_missing: ["지정한 JSON 키가 없음", "Specified JSON key is missing"],
    parser_marker_ambiguous: ["표식 구간이 여러 개여서 선택할 수 없음", "Multiple marker regions cannot be selected safely"],
    parser_regex_ambiguous: ["정규식 추출 구간이 여러 개임", "The regex matches multiple extraction regions"],
    ok: ["통과", "Passed"],
  };
  return (PARSER_HTTP_GENERATION_ISSUES[code]?.message || words[code])?.[english ? 1 : 0]
    || (english ? "See the technical record" : "기술 기록에서 확인");
}
