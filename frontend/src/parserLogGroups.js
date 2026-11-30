// A colon cannot occur in a real server group ID. Never let an AI-proposed
// identifier alias the UI-only unclassified bucket.
export const UNCLASSIFIED_PARSER_GROUP = ":unclassified";
export const PARSER_LOG_GROUP_LIMIT = 20;

// randomUUID is unavailable on plain-HTTP intranet origins. getRandomValues
// remains available there and provides the same random UUID format locally.
export function parserLogGroupId(cryptoProvider = globalThis.crypto) {
  try {
    if (typeof cryptoProvider?.randomUUID === "function") return cryptoProvider.randomUUID();
    if (typeof cryptoProvider?.getRandomValues !== "function") return null;
    const bytes = cryptoProvider.getRandomValues(new Uint8Array(16));
    bytes[6] = (bytes[6] & 15) | 64; bytes[8] = (bytes[8] & 63) | 128;
    const hex = Array.from(bytes, value => value.toString(16).padStart(2, "0")).join("");
    return `${hex.slice(0, 8)}-${hex.slice(8, 12)}-${hex.slice(12, 16)}-${hex.slice(16, 20)}-${hex.slice(20)}`;
  } catch { return null; }
}

const vendorKey = value => typeof value === "string" ? value.trim().toLowerCase() : "";
export function parserAuthoringCases(session) {
  const seen = new Set();
  return (session?.cases || []).filter(item => {
    if (item?.role !== "authoring" || item.heldout_hidden === true || typeof item.case_id !== "string" || !item.case_id || seen.has(item.case_id)) return false;
    seen.add(item.case_id); return true;
  });
}
export function parserLogGroupDraft(session) {
  const allowed = new Set(parserAuthoringCases(session).map(item => item.case_id));
  return (session?.groups || []).map(group => ({ ...group, case_ids: [...new Set(group.case_ids || [])].filter(id => allowed.has(id)),
    format_confirmation: { scope: group.format_confirmation?.scope === true, framing: group.format_confirmation?.framing === true } }));
}
export function parserLogGroupMembers(groups, cases, groupId) {
  const eligible = cases.filter(item => item.role === "authoring" && item.heldout_hidden !== true);
  const group = groups.find(item => item.group_id === groupId);
  if (group) return eligible.filter(item => group.case_ids.includes(item.case_id));
  if (groupId !== UNCLASSIFIED_PARSER_GROUP) return [];
  const assigned = new Set(groups.flatMap(item => item.case_ids));
  return eligible.filter(item => !assigned.has(item.case_id));
}
export function parserLogMoveTargets(groups, cases, caseId) {
  const item = cases.find(row => row.case_id === caseId && row.role === "authoring" && row.heldout_hidden !== true);
  if (!item) return [];
  const byId = new Map(cases.map(row => [row.case_id, row]));
  return groups.filter(group => {
    const existing = group.case_ids.map(id => byId.get(id)).filter(Boolean);
    const vendors = new Set(existing.map(row => vendorKey(row.waf_vendor)));
    if (vendors.size > 1 || existing.length !== group.case_ids.length || existing.some(row => row.role !== "authoring" || row.heldout_hidden === true)) return false;
    const expected = vendorKey(group.waf_vendor) || [...vendors][0];
    return !expected || expected === vendorKey(item.waf_vendor);
  });
}
function resetGeneratedGroup(group) {
  const copy = { ...group, format_confirmation: { scope: false, framing: false } };
  for (const field of ["rule", "generation_status", "content_scope", "framing", "generation_error", "error", "preview", "validation_summary"]) delete copy[field];
  return copy;
}
export function moveParserLog({ groups, cases, caseId, targetGroupId, locked = false }) {
  const unchanged = code => ({ groups, changed: false, code });
  if (locked) return unchanged("locked");
  const item = cases.find(row => row.case_id === caseId && row.role === "authoring" && row.heldout_hidden !== true);
  if (!item) return unchanged("case_missing");
  const owners = groups.filter(group => group.case_ids.includes(caseId));
  if (owners.length > 1) return unchanged("membership_invalid");
  const current = owners[0]?.group_id || UNCLASSIFIED_PARSER_GROUP;
  if (current === targetGroupId) return unchanged("unchanged");
  const unclassified = targetGroupId === UNCLASSIFIED_PARSER_GROUP;
  if (!unclassified && !groups.some(group => group.group_id === targetGroupId)) return unchanged("group_missing");
  if (!unclassified && !parserLogMoveTargets(groups, cases, caseId).some(group => group.group_id === targetGroupId)) return unchanged("vendor_mismatch");
  return { changed: true, code: "moved", groups: groups.map(group => {
    if (group.group_id !== current && group.group_id !== targetGroupId) return group;
    const next = resetGeneratedGroup(group);
    next.case_ids = group.case_ids.filter(id => id !== caseId);
    if (group.group_id === targetGroupId) {
      next.case_ids.push(caseId);
      if (!vendorKey(next.waf_vendor)) next.waf_vendor = item.waf_vendor || "";
    }
    return next;
  }) };
}
export function parserLogGroupsReady(groups, cases) {
  if (!groups.length || groups.length > PARSER_LOG_GROUP_LIMIT) return false;
  const known = new Map(cases.map(item => [item.case_id, item])), assigned = new Set(), ids = new Set();
  return groups.every(group => {
    if (!group.group_id || ids.has(group.group_id) || !group.name?.trim() || !group.case_ids?.length) return false;
    ids.add(group.group_id);
    const expected = vendorKey(group.waf_vendor) || vendorKey(known.get(group.case_ids[0])?.waf_vendor);
    if (!expected) return false;
    return group.case_ids.every(id => {
      const item = known.get(id);
      if (!item || item.role !== "authoring" || item.heldout_hidden === true || assigned.has(id) || vendorKey(item.waf_vendor) !== expected) return false;
      assigned.add(id); return true;
    });
  });
}
export function parserLogGroupsPayload(groups, cases, { preserveFailedDeclarations = false } = {}) {
  if (!parserLogGroupsReady(groups, cases)) throw new Error("invalid_parser_log_groups");
  const byId = new Map(cases.map(item => [item.case_id, item]));
  const payload = groups.map(group => {
    const validRule = group.rule && group.generation_status !== "failed";
    const preserveFailed = preserveFailedDeclarations && group.generation_status === "failed";
    return { group_id: group.group_id, name: group.name.trim(), waf_vendor: group.waf_vendor || byId.get(group.case_ids[0]).waf_vendor,
      case_ids: [...group.case_ids], ...(group.target_rule_id ? { target_rule_id: group.target_rule_id } : {}),
      ...(validRule ? { rule: group.rule } : {}),
      ...(preserveFailed && group.content_scope ? { content_scope: group.content_scope } : {}),
      ...(preserveFailed && group.framing ? { framing: group.framing } : {}),
      format_confirmation: validRule || preserveFailed ? { scope: group.format_confirmation?.scope === true, framing: group.format_confirmation?.framing === true } : { scope: false, framing: false } };
  });
  return { groups: payload, unclassified: parserLogGroupMembers(groups, cases, UNCLASSIFIED_PARSER_GROUP).map(item => item.case_id) };
}

// This fingerprint only detects a changed display snapshot. Server revision and
// permission checks remain authoritative. No source text is retained in it.
export function parserLogGroupSnapshotKey(session, groups, cases) {
  const text = JSON.stringify([session.rules_locked, groups, cases.map(item => [item.case_id, item.waf_vendor])]);
  let first = 2166136261, second = 2246822519;
  for (let index = 0; index < text.length; index++) {
    first = Math.imul(first ^ text.charCodeAt(index), 16777619) >>> 0;
    second = Math.imul(second ^ text.charCodeAt(index), 3266489917) >>> 0;
  }
  return `${session.id}:${session.revision}:${first.toString(16)}:${second.toString(16)}:${text.length}`;
}
export function parserLogGroupCacheEntry(snapshotKey, groups, baselineGroups) {
  const byId = new Map(baselineGroups.map(group => [group.group_id, group]));
  return { schema_version: "parser-group-draft-v1", snapshotKey,
    invalidated: groups.filter(group => {
      const baseline = byId.get(group.group_id);
      return baseline && (baseline.rule && !group.rule || baseline.generation_status != null && group.generation_status == null);
    }).map(group => group.group_id),
    groups: groups.map(group => ({ group_id: group.group_id, name: group.name, waf_vendor: group.waf_vendor,
      case_ids: [...group.case_ids], ...(group.target_rule_id ? { target_rule_id: group.target_rule_id } : {}),
      format_confirmation: { scope: group.format_confirmation?.scope === true, framing: group.format_confirmation?.framing === true } })) };
}
export function restoreParserLogGroupCache(entry, baselineGroups) {
  if (entry?.schema_version !== "parser-group-draft-v1" || !Array.isArray(entry.groups) || typeof entry.snapshotKey !== "string") return null;
  const byId = new Map(baselineGroups.map(group => [group.group_id, group])), invalidated = new Set(entry.invalidated || []);
  return entry.groups.map(metadata => {
    const combined = { ...byId.get(metadata.group_id), ...metadata, case_ids: [...metadata.case_ids], format_confirmation: { ...metadata.format_confirmation } };
    return invalidated.has(metadata.group_id) ? resetGeneratedGroup(combined) : combined;
  });
}
export function rememberParserLogGroupDraft(store, sessionId, entry) {
  if (!store?.set || !store?.delete) return;
  store.delete(sessionId); store.set(sessionId, entry);
  while (store.size > 5) store.delete(store.keys().next().value);
}
