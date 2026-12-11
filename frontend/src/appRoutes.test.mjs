import assert from "node:assert/strict";
import test from "node:test";
import { applyAppRoute, isDetailOrigin, readAppHash, writeAppHash } from "./appRoutes.js";
import { initialListState } from "./analysisView.js";

const id = "10000000-0000-4000-8000-000000000001";
const initial = () => ({ page: "dashboard", resultsPurpose: "", listState: initialListState(), testResults: { view: "runs", runId: null, filters: {} }, settingsTab: "models", detailTab: "result" });

test("canonical workspace routes round trip", () => {
  for (const hash of ["#overview", "#connect/production-api", "#evaluate/tests/new", "#evaluate/tests/new/production", "#operate/inference", "#evaluate/tests", `#promotion/${id}`, "#operate/runtime", "#operate/activity",
    ...["llm-profiles", "agent-roles", "instructions", "input-schema"].map(tab => `#configure/${tab}`),
    ...["api-keys", "vllm-targets"].map(tab => `#connect/${tab}`),
    ...["result", "agent-trace", "input", "result-json", "report"].map(tab => `#evaluate/tests/${id}/case/${id}/${tab}`),
    `#evaluate/tests/${id}`, ...["result", "agent-trace", "input", "result-json", "report"].map(tab => `#operate/inference/${id}/${tab}`)]) {
    const route = readAppHash(hash);
    assert.ok(route, hash);
    assert.equal(writeAppHash(applyAppRoute(initial(), route)), hash);
  }
});

test("Production candidate starts from current Production and cannot carry unrelated Test sources", () => {
  const path = "#evaluate/tests/new/production";
  const state = applyAppRoute({ ...initial(), cloneRunId: id, sourceAnalysisId: id, candidateParserVersionId: id }, readAppHash(path));
  assert.equal(state.productionCandidate, true);
  assert.equal(state.cloneRunId, null);
  assert.equal(state.sourceAnalysisId, null);
  assert.equal(state.candidateParserVersionId, null);
  assert.equal(applyAppRoute(state, readAppHash("#evaluate/tests/new")).productionCandidate, false);
  assert.equal(readAppHash(`${path}?source_analysis_id=${id}`), null);
});

test("former case Drawer links open full details and return to their Test, not a Drawer", () => {
  const caseId = "20000000-0000-4000-8000-000000000002";
  const route = readAppHash(`#evaluate/tests/${id}/case/${caseId}`);
  assert.deepEqual(route, { page: "detail", purpose: "test", runId: id, id: caseId, tab: "result" });
  const state = applyAppRoute(initial(), route);
  assert.equal(state.detailReturnPage, "testRun");
  assert.equal(state.testResults.caseId, null);
  assert.equal(writeAppHash(state), `#evaluate/tests/${id}/case/${caseId}/result`);
  assert.equal(writeAppHash({ ...state, page: "analyses", testResults: { ...state.testResults, caseId } }), `#evaluate/tests/${id}`);
});

test("legacy promotion selects no candidate; dataset list and detail have distinct URLs", () => {
  assert.equal(writeAppHash(applyAppRoute(initial(), readAppHash("#promote"))), "#evaluate/tests");
  assert.equal(writeAppHash({ ...initial(), page: "datasets", datasetId: id }), `#evaluate/ground-truth/${id}`);
  assert.equal(writeAppHash({ ...initial(), page: "datasets", datasetId: null }), "#evaluate/ground-truth");
  assert.equal(readAppHash("#promotion/secret"), null);
});

test("unknown, malformed and non-UUID fragments cannot become API identifiers", () => {
  for (const hash of ["#workspace-content", "#unknown", "#analyses/../../admin", "#analyses/%2f", "#test-runs/secret", `#analyses/${id}/unknown`, "#settings/__proto__", "#analyses?payload=secret", `#analyses/${id}/raw/extra`]) {
    assert.equal(readAppHash(hash), null);
  }
  assert.deepEqual(readAppHash(""), { page: "dashboard" });
  assert.deepEqual(readAppHash("#settings"), { page: "settings", tab: "models" });
});

test("URL serialization ignores searches, drafts, source fields and arbitrary metadata", () => {
  const state = { ...initial(), page: "analyses", resultsPurpose: "test", secret: "not-in-url", testResults: { view: "items", runId: null, filters: { q: "not-in-url" }, items: { source_system: "not-in-url" } } };
  state.listState.draft.q = "not-in-url";
  assert.equal(writeAppHash(state), "#evaluate/tests/items");
  assert.equal(writeAppHash({ ...state, page: "detail", selectedId: "not-in-url" }), "#operate/inference");
  assert.equal(writeAppHash({ ...state, page: "settings", settingsTab: "not-in-url" }), "#configure/llm-profiles");
});

test("direct URL restoration uses the exact scope without mixing Test and Production", () => {
  const old = initial();
  old.testResults.runId = id;
  const next = applyAppRoute(old, readAppHash("#analyses/production"));
  assert.equal(next.resultsPurpose, "production");
  assert.equal(next.listState.applied.analysis_purpose, "production");
  assert.equal(next.listState.draft.analysis_purpose, "production");
  assert.equal(next.testResults.runId, null);
  assert.equal(old.testResults.runId, id);
  assert.equal(old.listState.applied.analysis_purpose, "");
  const detail = applyAppRoute(initial(), readAppHash(`#analyses/${id}/raw`));
  assert.equal(detail.detailReturnPage, "analyses");
  assert.equal(detail.selectedId, id);
  assert.equal(detail.detailTab, "raw");
});

test("Production and all-list Back ignore unrelated remembered Test execution state", () => {
  for (const purpose of ["", "production"]) {
    const detail = { ...initial(), page: "detail", detailReturnPage: "analyses", resultsPurpose: purpose, testResults: { runId: id, view: "runs" } };
    assert.equal(isDetailOrigin(detail, { ...detail, page: "analyses" }), true);
    assert.equal(isDetailOrigin(detail, { ...detail, page: "analyses", testResults: { runId: null, view: "items" } }), true);
    assert.equal(isDetailOrigin(detail, { ...detail, page: "analyses", resultsPurpose: "test" }), false);
  }
});

test("Test detail Back matches the originating execution or whole-item list only", () => {
  const detail = { ...initial(), page: "detail", resultsPurpose: "test", detailReturnPage: "testRun", testResults: { runId: id, view: "runs" } };
  assert.equal(isDetailOrigin(detail, { ...detail, page: "analyses" }), true);
  assert.equal(isDetailOrigin(detail, { ...detail, page: "analyses", testResults: { runId: null, view: "runs" } }), false);
  const item = { ...detail, detailReturnPage: "analyses", testResults: { runId: null, view: "items" } };
  assert.equal(isDetailOrigin(item, { ...item, page: "analyses" }), true);
  assert.equal(isDetailOrigin(item, { ...item, page: "analyses", testResults: { runId: null, view: "runs" } }), false);
  assert.equal(isDetailOrigin({ ...detail, detailReturnPage: "dashboard" }, { page: "dashboard" }), true);
});

test("feedback filters round trip without leaking free-text metadata", () => {
  const state = { ...initial(), page: "feedback", feedbackState: { start: "2026-11-01", end: "2026-11-25", purpose: "production", version: id, category: "evidence_mismatch", analysis: id, query: "PRIVATE_SEARCH", limit: 50, offset: 100, selectedId: id } };
  const hash = writeAppHash(state);
  assert.ok(hash.startsWith("#operate/feedback?"));
  assert.ok(!hash.includes("PRIVATE_SEARCH"));
  const restored = applyAppRoute(initial(), readAppHash(hash));
  assert.deepEqual(restored.feedbackState, { ...state.feedbackState, query: "" });
  assert.equal(isDetailOrigin({ ...initial(), detailReturnPage: "feedback" }, restored), true);
});

test("execution selection is safe, shareable and scoped to the detail", () => {
  const state = { ...initial(), page: "detail", selectedId: id, detailTab: "agent", executionSelection: { runId: id, stepId: id, view: "input", payload: "PRIVATE_PAYLOAD" } };
  const hash = writeAppHash(state);
  assert.ok(!hash.includes("PRIVATE_PAYLOAD"));
  const restored = applyAppRoute(initial(), readAppHash(hash));
  assert.deepEqual(restored.executionSelection, { runId: id, stepId: id, view: "input" });
  const unsafe = readAppHash(`#operate/inference/${id}/agent-trace?run=secret&step=../admin&view=secret`);
  assert.deepEqual(unsafe.executionSelection, { runId: null, stepId: null, view: "output" });
  assert.equal(applyAppRoute(state, readAppHash(`#operate/inference/${id}/agent-trace`)).executionSelection, null);
  assert.ok(!writeAppHash({ ...state, detailTab: "report" }).includes("?"));
});

test("final JSON is a UI-only execution selection, not an arbitrary API step", () => {
  const state = { ...initial(), page: "detail", selectedId: id, detailTab: "agent", executionSelection: { runId: id, stepId: "result", view: "output" } };
  const hash = writeAppHash(state);
  assert.match(hash, /step=result/);
  assert.deepEqual(applyAppRoute(initial(), readAppHash(hash)).executionSelection, state.executionSelection);
  for (const step of ["final", "result/../admin", "result-json", "metadata", "__proto__"]) {
    assert.equal(readAppHash(`#operate/inference/${id}/agent-trace?step=${encodeURIComponent(step)}`).executionSelection.stepId, null);
  }
});

test("single analysis copies use only a normalized server UUID and canonical new-Test URL", () => {
  const sourceId = "ABCDEF01-2345-4678-9ABC-DEF012345678";
  for (const path of ["#evaluate/tests/new", "#test"]) {
    const route = readAppHash(`${path}?source_analysis_id=${sourceId}`);
    assert.deepEqual(route, { page: "test", sourceAnalysisId: sourceId.toLowerCase() });
    const state = applyAppRoute(initial(), route);
    assert.equal(state.sourceAnalysisId, sourceId.toLowerCase());
    assert.equal(writeAppHash(state), `#evaluate/tests/new?source_analysis_id=${sourceId.toLowerCase()}`);
  }
});

test("a saved parser opens a new official Test with only the candidate UUID", () => {
  const hash = `#evaluate/tests/new?candidate_parser_version_id=${id}`;
  const state = applyAppRoute({ ...initial(), sourceAnalysisId: id, cloneRunId: id }, readAppHash(hash));
  assert.equal(state.candidateParserVersionId, id);
  assert.equal(state.sourceAnalysisId, null);
  assert.equal(state.cloneRunId, null);
  assert.equal(writeAppHash(state), hash);
  assert.equal(applyAppRoute(state, readAppHash("#evaluate/tests/new")).candidateParserVersionId, null);
  assert.equal(readAppHash(`${hash}&source_analysis_id=${id}`), null);
  assert.equal(readAppHash("#evaluate/tests/new?candidate_parser_version_id=secret"), null);
  assert.equal(readAppHash(`#configure/parsers?candidate_parser_version_id=${id}`), null);
});

test("the pinned HTTP v3 baseline can be tested from a parser comparison", () => {
  const hash = "#evaluate/tests/new?candidate_parser_version_id=generic-http-v3";
  assert.equal(writeAppHash(applyAppRoute(initial(), readAppHash(hash))), hash);
  assert.equal(readAppHash(hash.replace("candidate_parser_version_id", "source_analysis_id")), null);
  assert.equal(readAppHash(hash.replace("http-v3", "http-v5")), null);
});

test("saved parser details have a URL for reload and Back", () => {
  const hash = `#configure/parsers/rules/${id}/vendor-http_1`;
  const route = readAppHash(hash);
  assert.deepEqual(route.parserRoute, { view: "rule", versionId: id, ruleId: "vendor-http_1" });
  assert.equal(writeAppHash(applyAppRoute(initial(), route)), hash);
  assert.equal(readAppHash(`#configure/parsers/rules/${id}/..%2Fraw`), null);
});

test("new-Test reload and Back/Forward restore only a source pointer, not previous input", () => {
  const originalDetail = applyAppRoute(initial(), readAppHash(`#operate/inference/${id}/result`));
  const copy = { ...originalDetail, page: "test", sourceAnalysisId: id };
  const hash = writeAppHash(copy);
  const reloaded = applyAppRoute(initial(), readAppHash(hash));
  assert.equal(reloaded.page, "test");
  assert.equal(reloaded.sourceAnalysisId, id);
  const back = applyAppRoute(reloaded, readAppHash(writeAppHash(originalDetail)));
  assert.equal(back.page, "detail");
  assert.equal(back.selectedId, id);
  assert.equal(writeAppHash(back), `#operate/inference/${id}/result`);
  const forward = applyAppRoute(back, readAppHash(hash));
  assert.equal(forward.sourceAnalysisId, id);
  const normalNewTest = applyAppRoute(forward, readAppHash("#evaluate/tests/new"));
  assert.equal(normalNewTest.sourceAnalysisId, null);
  assert.equal(writeAppHash(normalNewTest), "#evaluate/tests/new");
  assert.equal(applyAppRoute(forward, readAppHash("#test")).sourceAnalysisId, null);
  assert.equal(forward.sourceAnalysisId, id);
});

test("single-Test source pointers reject malformed, duplicate and unrelated query parameters", () => {
  for (const value of ["", "secret", "../admin", "undefined", "null", `${id}/raw`, `[${id}]`, ` ${id}`]) {
    assert.equal(readAppHash(`#evaluate/tests/new?source_analysis_id=${encodeURIComponent(value)}`), null);
  }
  for (const query of [
    `source_analysis_id=${id}&source_analysis_id=${id}`,
    `source_analysis_id=${id}&payload=PRIVATE_PAYLOAD`,
    `source_analysis_id=${id}?payload=PRIVATE_PAYLOAD`,
    "payload=PRIVATE_PAYLOAD", "sourceAnalysisId=PRIVATE_PAYLOAD", "source_analysis_id[]=PRIVATE_PAYLOAD",
  ]) assert.equal(readAppHash(`#evaluate/tests/new?${query}`), null);
  assert.deepEqual(readAppHash("#evaluate/tests/new?"), { page: "test" });
  for (const path of ["#overview", "#operate/feedback", "#operate/inference", `#operate/inference/${id}/agent-trace`, "#configure/parsers"]) {
    assert.equal(readAppHash(`${path}?source_analysis_id=${id}`), null);
  }
});

test("single-Test URL never includes form contents or a source pointer on another page", () => {
  const source = { ...initial(), page: "test", sourceAnalysisId: id,
    payload: "PRIVATE_PAYLOAD", summary_ko: "PRIVATE_RESULT", testName: "PRIVATE_NAME",
    form: { event_id: "PRIVATE_EVENT", payload: "PRIVATE_PAYLOAD", extra_fields: { private: "PRIVATE_EXTRA" } },
    listState: { ...initial().listState, draft: { q: "PRIVATE_SEARCH" } } };
  assert.equal(writeAppHash(source), `#evaluate/tests/new?source_analysis_id=${id}`);
  for (const value of [null, undefined, "", "not-a-server-id", 123, {}, [id]]) {
    assert.equal(writeAppHash({ ...source, sourceAnalysisId: value }), "#evaluate/tests/new");
    assert.equal(applyAppRoute(source, { page: "test", sourceAnalysisId: value }).sourceAnalysisId, null);
  }
  for (const page of ["dashboard", "analyses", "settings", "detail", "feedback"]) {
    const hash = writeAppHash({ ...source, page, selectedId: id });
    assert.ok(!hash.includes("source_analysis_id"));
    assert.ok(!hash.includes("PRIVATE_"));
  }
});
