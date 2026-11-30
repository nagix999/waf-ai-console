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
