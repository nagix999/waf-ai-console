import * as transport from "./api.js";

const request = (path, options) => transport.request(path, options);

const base = "/api/v1/admin/parser-workbench";
const segment = value => encodeURIComponent(value);
const post = (path, payload = {}) => request(path, { method: "POST", body: JSON.stringify(payload), cache: "no-store" });
const sessionPath = (id, suffix = "", summary = false) => `${base}/sessions${id ? `/${segment(id)}` : ""}${suffix}${summary ? "?view=summary" : ""}`;

export const parserWorkbenchApi = {
  catalog: (options = {}) => request(`${base}/catalog`, { ...options, cache: "no-store" }),
  codeParsers: (options = {}) => request(`${base}/code-parsers`, { ...options, cache: "no-store" }),
  codeTestLogs: (id, options = {}) => request(`${base}/code-test-runs/${segment(id)}/logs`, { ...options, cache: "no-store" }),
  compareCode: (payload, options = {}) => request(`${base}/compare-code`, { ...options, method: "POST", body: JSON.stringify(payload), cache: "no-store" }),
  compareCodeDataset: (payload, options = {}) => request(`${base}/compare-code/dataset`, { ...options, method: "POST", body: JSON.stringify(payload), cache: "no-store" }),
  sourcePreview: (payload, options = {}) => request(`${base}/source-preview`, { ...options, method: "POST", body: JSON.stringify(payload), cache: "no-store" }),
  createSession: (payload, { summary } = {}) => post(sessionPath(null, "", summary), payload),
  session: (id, { summary, ...options } = {}) => request(sessionPath(id, "", summary), { ...options, cache: "no-store" }),
  caseDetail: ({ workbenchId, caseId, revision, signal }) => request(`${sessionPath(workbenchId, `/cases/${segment(caseId)}`)}?expected_revision=${segment(revision)}`, { signal, cache: "no-store" }),
  rule: (versionId, ruleId, options = {}) => request(`${base}/rules/${segment(versionId)}/${segment(ruleId)}`, { ...options, cache: "no-store" }),
  jobs: (id, options = {}) => request(`${base}/sessions/${segment(id)}/jobs`, { ...options, cache: "no-store" }),
  discover: (id, payload) => post(`${base}/sessions/${segment(id)}/discover`, payload),
  groups: (id, groups, expected_revision, unclassified_case_ids, { summary } = {}) => post(sessionPath(id, "/groups", summary), { groups, expected_revision, ...(unclassified_case_ids ? { unclassified_case_ids } : {}) }),
  generate: (id, payload) => post(`${base}/sessions/${segment(id)}/generate`, payload),
  selectGroups: (id, selected_group_ids, expected_revision, { summary } = {}) => post(sessionPath(id, "/selection", summary), { selected_group_ids, expected_revision }),
  groupConfirmation: (id, groupId, payload, { summary } = {}) => post(sessionPath(id, `/groups/${segment(groupId)}/confirmation`, summary), payload),
  preview: (id, expected_revision, { summary } = {}) => post(sessionPath(id, "/preview", summary), { expected_revision }),
  expectations: (id, items, expected_revision, { summary } = {}) => request(sessionPath(id, "/expectations", summary), { method: "PUT", body: JSON.stringify({ items, expected_revision }), cache: "no-store" }),
  validate: (id, expected_revision, { summary } = {}) => post(sessionPath(id, "/validate", summary), { expected_revision }),
  saveCandidate: (id, payload, { summary } = {}) => post(sessionPath(id, "/save-candidate", summary), payload),
};
