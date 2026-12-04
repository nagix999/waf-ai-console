import { WORKBENCH_FIELDS } from "./parserWorkbench.js";

// A proposed selection is not the server's historical null (= all groups).
// The caller must persist these IDs explicitly in the lock/validate action.
export function preparedReviewSelection(session) {
  const groups = session?.groups || [];
  const prepared = groups.filter(group => group.rule && group.generation_status !== "failed");
  const frozen = session?.selected_group_ids;
  return {
    ids: Array.isArray(frozen) ? frozen.slice() : session?.rules_locked
      ? groups.map(group => group.group_id) : prepared.map(group => group.group_id),
    proposed: frozen == null && session?.rules_locked !== true,
  };
}

// Only a server-projected, whole-work authoring result can classify a log in
// the automatic-result filter. A missing row is not a parsing failure.
export function parserAutomaticCaseResult(progress, caseId) {
  return progress?.global_progress?.cases?.find(item => item.case_id === caseId) || null;
}

export function parserCaseMatchesResult(progress, caseId, filter) {
  if (filter === "all") return true;
  const row = parserAutomaticCaseResult(progress, caseId);
  return filter === "unchecked" ? Boolean(row && ["pending", "checking"].includes(row.status))
    : Boolean(row && row.status === filter);
}

export function parserCaseMatchesValidation(item, filter, blockedCases) {
  if (filter === "attention") return blockedCases.has(item.case_id);
  if (filter === "selected") return item.validation_scope === "selected";
  if (filter === "baseline") return item.validation_scope === "baseline_preserved";
  return true;
}

export function parserReviewIssues(workflow, groups, cases) {
  const blockers = workflow.blockers || [];
  const groupIdsByCase = new Map((cases || []).map(item => [item.case_id, item.group_ids || []]));
  for (const group of groups) {
    for (const caseId of group.case_ids || []) groupIdsByCase.set(caseId, [group.group_id]);
  }
  const blockedCases = new Set(), blockedGroups = new Set();
  for (const row of blockers) {
    const caseId = row.case_id || row.action?.case_id;
    const groupId = row.group_id || row.action?.group_id;
    if (caseId) blockedCases.add(caseId);
    if (groupId) blockedGroups.add(groupId);
    else for (const id of groupIdsByCase.get(caseId) || []) blockedGroups.add(id);
  }
  const count = key => workflow.counts?.[key]
    ?? blockers.filter(row => row.code === key).reduce((total, row) => total + (row.count || 0), 0);
  return { blockedCases, blockedGroups, unconfirmedFields: count("expected_values_unconfirmed"),
    mismatchedFields: count("extraction_mismatch"), automaticDifferences: count("independent_field_mismatch"),
    isPartial: workflow.blockers_truncated === true };
}

export function parserGroupAfterRegroup(groups, selectedId, filter, previous) {
  const next = groups.find(group => group.case_ids?.includes(selectedId))?.group_id;
  if (filter && previous?.caseId === selectedId && previous.groupId === filter && next && next !== filter) return next;
  return !filter || groups.some(group => group.group_id === filter) ? filter : next || "";
}

// Invoked only by the explicit per-log human confirmation action. Never turn
// a missing value into absent/uncollected, or copy an unverified model value.
export function reviewableExpectationFields({ values, states, spans, existing = {}, rawLength = 0 }) {
  const fields = Object.fromEntries(WORKBENCH_FIELDS.map(field => [field,
    existing[field] && ["present", "absent", "unknown", "uncollected"].includes(existing[field].state)
      ? { ...existing[field] } : { state: "unknown" }]));
  const accepted = [];
  for (const field of WORKBENCH_FIELDS) {
    // A reviewed correction has priority over a fresh parser preview. Changing
    // it requires the field's explicit Edit action, not the convenience button.
    if (["present", "absent", "uncollected"].includes(existing[field]?.state)) continue;
    const value = values[field], ranges = spans[field] || [];
    const verified = ranges.length > 0 && ranges.every(range => Number.isInteger(range?.start)
      && Number.isInteger(range?.end) && range.start >= 0 && range.end > range.start && range.end <= rawLength);
    const scalar = typeof value === "string" && value.length > 0;
    const pairs = ["headers", "query"].includes(field) && Array.isArray(value) && value.length > 0
      && value.every(pair => pair && typeof pair.name === "string" && typeof pair.value === "string");
    if (states[field] !== "extracted" || !verified || !scalar && !pairs) continue;
    fields[field] = { state: "present", value: Array.isArray(value) ? value.map(pair => ({ name: pair.name, value: pair.value })) : value };
    accepted.push(field);
  }
  return { fields, accepted };
}
