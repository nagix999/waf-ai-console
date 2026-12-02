export const BASELINE_PARSER_ID = "generic-http-v3";
export const PROTOCOL_PARSER_ENGINE = "generic-http-v4";
export const PARSER_ENGINES = [BASELINE_PARSER_ID, PROTOCOL_PARSER_ENGINE, "http-capture-v1", "http-capture-v2"];
export const defaultParserOptions = () => ({ line_endings: "actual", request_line_whitespace: "strict", skip_leading_blank_lines: false });
const VENDOR_RULE_ENGINES = new Set(["vendor-http-v2", "vendor-payload-v3", "vendor-payload-v4", "vendor-payload-v5"]);
export const isVendorRuleBundle = version => VENDOR_RULE_ENGINES.has(version?.engine_version);

export function parserDraft(version) {
  if (isVendorRuleBundle(version)) throw new Error("parser_new_workbench_required");
  const options = { ...defaultParserOptions(), ...(version?.options || {}) };
  if (options.profiles) options.profiles = options.profiles.map(profile => ({ ...profile }));
  const engine = version?.engine_version;
  return { name: "", description: "", engine_version: ["http-capture-v2", PROTOCOL_PARSER_ENGINE].includes(engine) ? engine : "http-capture-v1", options, parent_id: version?.id || BASELINE_PARSER_ID };
}
const formatOptionsValid = options => options != null && typeof options === "object" && !Array.isArray(options)
    && ["actual", "escaped_crlf", "escaped_lf"].includes(options.line_endings)
    && ["strict", "flexible"].includes(options.request_line_whitespace)
    && typeof options.skip_leading_blank_lines === "boolean";
export function safeParserOptions(options) {
  if (!formatOptionsValid(options) || !Object.keys(options).every(key => ["line_endings", "request_line_whitespace", "skip_leading_blank_lines", "profiles"].includes(key))) return false;
  if (options.profiles === undefined) return true;
  if (!Array.isArray(options.profiles) || options.profiles.length > 20) return false;
  const seen = new Set();
  for (const profile of options.profiles) {
    if (!formatOptionsValid(profile) || Object.keys(profile).some(key => !["name", "waf_vendor", "line_endings", "request_line_whitespace", "skip_leading_blank_lines", "field_separator"].includes(key)) || ![undefined, "none", "slash_at_slash"].includes(profile.field_separator) || typeof profile.name !== "string" || !profile.name.trim() || profile.name.length > 120 || typeof profile.waf_vendor !== "string" || !profile.waf_vendor.trim() || profile.waf_vendor.length > 120) return false;
    if (profile.field_separator === "slash_at_slash" && (profile.line_endings !== "actual" || profile.request_line_whitespace !== "strict" || profile.skip_leading_blank_lines)) return false;
    const key = `${profile.waf_vendor.trim().toLowerCase()}\u0000${profile.line_endings}\u0000${profile.field_separator || "none"}`;
    if (seen.has(key)) return false; seen.add(key);
  }
  return true;
}
export function parserDraftPayload(draft) {
  if (!draft?.name?.trim() || draft.name.length > 120 || draft.description?.length > 2000 || !PARSER_ENGINES.includes(draft.engine_version) || !safeParserOptions(draft.options)) throw new Error("invalid_parser_version");
  const metadata = { name: draft.name.trim(), description: draft.description?.trim() || "", parent_id: draft.parent_id || BASELINE_PARSER_ID };
  if (draft.engine_version === PROTOCOL_PARSER_ENGINE) {
    return { ...metadata, engine_version: PROTOCOL_PARSER_ENGINE, options: defaultParserOptions() };
  }
  const options = { ...draft.options };
  if (options.profiles?.length) options.profiles = options.profiles.map(profile => ({ ...profile, name: profile.name.trim(), waf_vendor: profile.waf_vendor.trim() }));
  else delete options.profiles;
  const usesSeparator = options.profiles?.some(profile => profile.field_separator === "slash_at_slash");
  if (usesSeparator && draft.engine_version === BASELINE_PARSER_ID) throw new Error("invalid_parser_version");
  return { ...metadata, engine_version: usesSeparator ? "http-capture-v2" : draft.engine_version,
    options: draft.engine_version === BASELINE_PARSER_ID ? defaultParserOptions() : options };
}

export function parserWorkbenchBaseline(catalog, preferredId) {
  const versions = catalog?.parser_versions || [];
  const isAvailable = id => id === BASELINE_PARSER_ID || versions.some(version => version.id === id);
  const activeId = catalog?.active_version_id;
  const activeUnavailable = Boolean(activeId && !isAvailable(activeId));
  const selectedId = isAvailable(preferredId) ? preferredId : activeId && !activeUnavailable ? activeId : BASELINE_PARSER_ID;
  return { versions, selectedId, activeUnavailable };
}
export function parserSourcePayload({ source, testRunId, analysisIds, maxCases }, kind = "comparison") {
  const ceiling = kind === "suggestion" ? 20 : 100;
  const max_cases = Number(maxCases);
  if (!Number.isInteger(max_cases) || max_cases < 1 || max_cases > ceiling) throw new Error("invalid_parser_case_limit");
  if (source === "test") {
    if (!testRunId) throw new Error("parser_test_required");
    return { test_run_id: testRunId, max_cases };
  }
  const analysis_ids = [...new Set(String(analysisIds || "").split(/[\s,]+/).filter(Boolean))];
  if (!analysis_ids.length || analysis_ids.length > max_cases || analysis_ids.some(id => !/^[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}$/i.test(id))) throw new Error("invalid_parser_analysis_ids");
  return { analysis_ids, max_cases };
}
export function parserSuggestionDraft(result, baseline) {
  if (isVendorRuleBundle(baseline)) return null;
  const suggestion = result?.suggestion;
  if (suggestion?.engine_version !== "http-capture-v1" || !safeParserOptions(suggestion.options) || suggestion.options.profiles?.length) return null;
  const draft = parserDraft(baseline);
  return { ...draft, engine_version: suggestion.engine_version, options: { ...suggestion.options, ...(draft.options.profiles?.length ? { profiles: draft.options.profiles } : {}) },
    // Free-form model prose may quote operational inputs. Keep it in the
    // audited encrypted job result, not plaintext version metadata.
    description: "" };
}
export function parserVersionLabel(version, missing = "—") {
  return version?.name || version?.engine_version || missing;
}
export const parserJobFinished = job => ["completed", "failed", "canceled"].includes(job?.status);
export function parserCatalogVersions(catalog) {
  const items = [...(catalog?.items || [])];
  if (catalog?.active_version && !items.some(version => version.id === catalog.active_version.id)) items.push(catalog.active_version);
  return items;
}
