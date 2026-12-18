import { initialListState } from "./analysisView.js";

export const consoleGroups = [
  { key: "overview", icon: "dashboard", items: ["status"] },
  { key: "evaluate", icon: "test", items: ["runs", "groundTruth", "quality"] },
  { key: "configure", icon: "settings", items: ["profiles", "agents", "instructions", "schema", "parsers", "signatureExplanations", "retention"] },
  { key: "operate", icon: "analyses", items: ["runtime", "history", "feedback", "changes"] },
  { key: "connect", icon: "server", items: ["api", "keys", "targets"] },
];
const settings = { retention: "retention", profiles: "models", agents: "agents", instructions: "instructions", concurrency: "concurrency", keys: "keys", schema: "schema", parsers: "parsers", signatureExplanations: "signature-explanations", targets: "egress" };
export function consoleDestination(state, key) {
  if (["promote", "runtime"].includes(key)) return { ...state, page: key };
  if (["concurrency", "diagnostics"].includes(key)) return { ...state, page: "runtime" };
  if (key === "parsers") return { ...state, page: "settings", settingsTab: "parsers", parserRoute: { view: "list" } };
  if (Object.hasOwn(settings, key)) return { ...state, page: "settings", settingsTab: settings[key] };
  if (["quality", "diagnostics", "deployment", "changes", "feedback"].includes(key)) return { ...state, page: key };
  if (key === "runs") return { ...state, page: "analyses", resultsPurpose: "test", testResults: { ...state.testResults, view: "runs", runId: null } };
  if (key === "history") return { ...state, page: "analyses", resultsPurpose: "production", listState: { ...state.listState, draft: { ...state.listState.draft, analysis_purpose: "production" }, applied: { ...state.listState.applied, analysis_purpose: "production" } }, testResults: { ...state.testResults, view: "items", runId: null } };
  if (key === "groundTruth") return { ...state, page: "datasets", datasetId: null };
  return { ...state, page: { status: "dashboard", run: "test", api: "apiDocs" }[key] || state.page };
}
export function consoleLocation(state) {
  if (state.page === "promote") return { item: null, group: null, title: "promote" };
  let item;
  if (state.page === "detail") item = state.resultsPurpose === "test" || state.detailReturnPage === "testRun" ? "runs" : state.detailReturnPage === "test" ? "run" : "history";
  else if (state.page === "analyses") item = state.resultsPurpose === "test" ? "runs" : "history";
  else if (state.page === "settings") item = Object.keys(settings).find(key => settings[key] === state.settingsTab) || "profiles";
  else item = { dashboard: "status", test: "run", apiDocs: "api", datasets: "groundTruth" }[state.page] || state.page;
  const parent = item === "run" ? "runs" : item === "deployment" ? "changes" : ["diagnostics", "concurrency"].includes(item) ? "runtime" : item;
  return { item: parent, group: consoleGroups.find(group => group.items.includes(parent))?.key || "overview", title: state.page === "detail" ? "detail" : item };
}
export const globalSearchFields = ["analysis_id", "event_id", "src_ip", "company_name", "signature"];
export function consoleSearch(state, field, text) {
  const term = text.trim();
  if (!term || !globalSearchFields.includes(field)) return { state };
  if (field === "analysis_id") {
    if (!/^[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}$/i.test(term)) return { error: "invalidId" };
    return { state: { ...state, page: "detail", selectedId: term.toLowerCase(), detailTab: "result", detailReturnPage: "analyses",
      resultsPurpose: "", listState: initialListState(), testResults: { ...state.testResults, view: "items", runId: null } } };
  }
  const list = initialListState();
  list.draft = { ...list.draft, search_field: field, q: term }; list.applied = { ...list.draft };
  return { state: { ...state, page: "analyses", resultsPurpose: "", listState: list, testResults: { ...state.testResults, view: "items", runId: null } } };
}
