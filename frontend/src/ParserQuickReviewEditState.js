import { parserFramingDraftIssue, parserFramingPayload } from "./parserWorkbenchV2.js";

const DEFAULT_CAPTURE = { line_endings: "actual", request_line_whitespace: "strict", skip_leading_blank_lines: false };
const SCOPES = ["http_request", "http_partial", "body_only"];

export function parserQuickFramingValues(rule) {
  const framing = rule?.framing || { kind: "none" };
  return {
    lineSeparator: framing.kind === "capture_layout" ? framing.line_separator ?? "" : framing.kind === "reserved_separator" ? framing.value || "" : "",
    terminalMarker: framing.kind === "capture_layout" ? framing.terminal_marker ?? "" : framing.kind === "terminal_marker" ? framing.value || "" : "",
  };
}

// A draft edit only. No format confirmation, normalization answer or runtime
// activation is created by this helper. The parent resets approval separately.
export function parserQuickReviewDraft(rule, {
  kind, scope = rule?.content_scope || "http_request", lineSeparator = "", terminalMarker = "",
  removeHeadSeparator = false, acknowledgeCapture = false,
}) {
  if (!rule || !["scope", "framing"].includes(kind) || !SCOPES.includes(scope)) return { rule: null, issue: "invalid" };
  const previous = rule.framing || { kind: "none" }, initial = parserQuickFramingValues(rule);
  let framing = previous;
  if (kind === "framing" && (lineSeparator !== initial.lineSeparator || terminalMarker !== initial.terminalMarker)) {
    framing = lineSeparator || terminalMarker ? parserFramingPayload({ kind: "capture_layout", line_separator: lineSeparator, terminal_marker: terminalMarker }) : { kind: "none" };
  }
  const removeRequired = scope === "body_only" && (framing.kind === "reserved_separator"
    || framing.kind === "capture_layout" && framing.line_separator != null);
  if (removeRequired && kind === "scope" && removeHeadSeparator) {
    framing = framing.kind === "capture_layout" && framing.terminal_marker != null
      ? { ...framing, line_separator: null } : { kind: "none" };
  }
  const captureRequired = (scope === "body_only" || ["capture_layout", "reserved_separator"].includes(framing.kind))
    && Object.entries(DEFAULT_CAPTURE).some(([key, value]) => rule.capture?.[key] !== value);
  const info = { removeRequired, captureRequired };
  if (removeRequired && (kind !== "scope" || !removeHeadSeparator)) return { ...info, rule: null, issue: "body_separator" };
  const framingIssue = parserFramingDraftIssue(framing, scope);
  if (framingIssue) return { ...info, rule: null, issue: framingIssue };
  if (captureRequired && !acknowledgeCapture) return { ...info, rule: null, issue: "capture_confirmation_required" };
  const declarationChanged = kind === "scope" && scope !== (rule.content_scope || "http_request")
    || JSON.stringify(framing) !== JSON.stringify(previous);
  const useNewContract = framing.kind === "capture_layout";
  const schemaVersion = useNewContract ? "parser-rule-proposal-v3"
    : declarationChanged && rule.schema_version === "parser-rule-proposal-v1" ? "parser-rule-proposal-v2" : rule.schema_version;
  const draft = {
    ...rule,
    ...(schemaVersion !== rule.schema_version ? { schema_version: schemaVersion } : {}),
    ...(rule.content_scope || declarationChanged ? { content_scope: scope, framing } : {}),
    ...(captureRequired ? { capture: { ...DEFAULT_CAPTURE } } : {}),
  };
  return { ...info, issue: null, rule: draft, changed: JSON.stringify(draft) !== JSON.stringify(rule) };
}
