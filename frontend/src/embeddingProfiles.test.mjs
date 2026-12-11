import assert from "node:assert/strict";
import test from "node:test";
import { api } from "./api.js";
import { applyAppRoute, readAppHash, writeAppHash } from "./appRoutes.js";
import { consoleLocation } from "./consoleNavigation.js";
import { embeddingDraft, embeddingProfileError, embeddingProfilePayload, embeddingProfileProblem, safeEmbeddingIssue } from "./embeddingProfiles.js";

const targets = [
  { id: "approved-one", ip_address: "10.2.3.4", port: 8800 },
  { id: "approved-two", ip_address: "fd00::cafe", port: 8800 },
];
const profile = { id: "saved-profile", name: "근거 비교", model_name: "BAAI/bge-m3", base_url: "http://10.2.3.4:8800/v1", threshold: 0.92,
  has_api_key: true, verification_status: "verified", is_active: true, revision: 3 };

test("new embedding profile uses the approved endpoint and leaves threshold optional", () => {
  const draft = { ...embeddingDraft(), name: "근거 비교", targetId: "approved-two", protocol: "https" };
  assert.deepEqual(embeddingProfilePayload(draft, null, targets), { payload: { name: "근거 비교", model_name: "BAAI/bge-m3",
    base_url: "https://[fd00::cafe]:8800/v1", threshold: null } });
  assert.equal(embeddingProfilePayload(draft, null, targets.slice(0, 1)).error, "target");
  assert.equal(embeddingProfilePayload({ ...draft, threshold: "1.1" }, null, targets).error, "threshold");
  assert.equal(embeddingProfilePayload({ ...draft, apiKey: "invalid key" }, null, targets).error, "key");
});

test("name or threshold edits preserve the existing endpoint and never populate an API key", () => {
  const draft = embeddingDraft({ ...profile, api_key: "unexpected fixture secret" }, targets);
  assert.equal(draft.apiKey, "");
  assert.equal(embeddingProfilePayload(draft, profile, targets).error, "unchanged");
  assert.deepEqual(embeddingProfilePayload({ ...draft, name: "새 이름", threshold: "" }, profile, targets),
    { payload: { name: "새 이름", threshold: null, expected_revision: 3 } });
});

test("changing host or protocol requires a fresh key or explicit removal", () => {
  const draft = embeddingDraft(profile, targets);
  for (const change of [{ targetId: "approved-two" }, { protocol: "https" }]) {
    assert.equal(embeddingProfilePayload({ ...draft, ...change }, profile, targets).error, "replace_key");
  }
  assert.deepEqual(embeddingProfilePayload({ ...draft, targetId: "approved-two", clearKey: true }, profile, targets),
    { payload: { base_url: "http://[fd00::cafe]:8800/v1", api_key: null, expected_revision: 3 } });
  assert.deepEqual(embeddingProfilePayload({ ...draft, protocol: "https", apiKey: "fixture-new-key" }, profile, targets),
    { payload: { base_url: "https://10.2.3.4:8800/v1", api_key: "fixture-new-key", expected_revision: 3 } });
  assert.match(embeddingProfileError("embedding_profile_secret_update_required", (_ko, en) => en), /enter a new API key/);
});

test("embedding deep link round-trips under LLM profiles", () => {
  const hash = "#configure/llm-profiles/embeddings";
  const route = readAppHash(hash);
  assert.deepEqual(route, { page: "settings", tab: "embeddings" });
  const state = applyAppRoute({}, route);
  assert.equal(writeAppHash(state), hash);
  assert.equal(consoleLocation(state).item, "profiles");
  assert.deepEqual(readAppHash("#configure/llm-profiles"), { page: "settings", tab: "models" });
});

test("validation, assignment and deletion use explicit revision-controlled requests", async t => {
  const requests = [];
  t.mock.method(globalThis, "fetch", async (path, options) => {
    requests.push({ path, method: options.method || "GET", body: options.body });
    return new Response("{}", { status: 200 });
  });
  await api.embeddingProfiles();
  await api.verifyEmbeddingProfile("test/profile", 3);
  await api.activateEmbeddingProfile("test/profile", 4);
  await api.deactivateEmbeddingProfile("test/profile", 5);
  await api.removeEmbeddingProfile("test/profile", 6);
  const root = "/api/v1/admin/embedding-profiles";
  assert.deepEqual(requests, [
    { path: root, method: "GET", body: undefined },
    { path: `${root}/test%2Fprofile/verify`, method: "POST", body: '{"expected_revision":3}' },
    { path: `${root}/test%2Fprofile/activate`, method: "POST", body: '{"expected_revision":4}' },
    { path: `${root}/test%2Fprofile/deactivate`, method: "POST", body: '{"expected_revision":5}' },
    { path: `${root}/test%2Fprofile?expected_revision=6`, method: "DELETE", body: undefined },
  ]);
});

test("stored validation failures explain both old transport codes and specific upstream faults", () => {
  const w = ko => ko;
  const expected = {
    embedding_timeout: /응답 시간이 초과/,
    embedding_call_failed: /서버 호출에 실패/,
    embedding_upstream_auth: /인증을 거부/,
    embedding_upstream_endpoint: /모델이나 임베딩 경로/,
    embedding_upstream_input: /검증 요청을 거부/,
    embedding_upstream_rate_limit: /서버의 요청 한도/,
    embedding_upstream_unavailable: /서버에서 오류/,
    embedding_upstream_redirect: /다른 주소로 이동/,
    embedding_response_model_mismatch: /다른 모델 ID/,
    embedding_connection_unavailable: /내부 IP, 포트/,
  };
  for (const [code, message] of Object.entries(expected)) {
    const problem = embeddingProfileProblem(code, w, "verify");
    assert.match(problem.message, message);
    assert.equal(problem.reference, code);
  }
});

test("transport and HTTP errors display a safe reference instead of the raw response", () => {
  const w = ko => ko, privateDetail = "embedding_api_key_never_display_fixture";
  const statusMessages = { 401: /다시 로그인/, 403: /관리자 권한/, 404: /배포 버전/, 422: /요청 형식/, 500: /운영 로그/, 502: /게이트웨이/, 504: /시간이 초과/ };
  for (const [status, message] of Object.entries(statusMessages)) {
    const state = safeEmbeddingIssue({ message: privateDetail, status: Number(status) });
    const problem = embeddingProfileProblem(state, w, "verify");
    assert.match(problem.message, message);
    assert.equal(problem.reference, `HTTP ${status}`);
    assert.doesNotMatch(JSON.stringify(state), new RegExp(privateDetail));
  }
  const network = embeddingProfileProblem(new TypeError(privateDetail), w, "verify");
  assert.match(network.message, /네트워크/);
  assert.equal(network.reference, "network_error");
  const csrf = embeddingProfileProblem({ message: "csrf_origin_invalid", status: 403 }, w);
  assert.match(csrf.message, /접속|콘솔 주소/);
  assert.equal(csrf.reference, "csrf_origin_invalid / HTTP 403");
  const saved = embeddingProfileProblem(privateDetail, w, "verify");
  assert.match(saved.message, /검증 실패 원인/);
  assert.equal(saved.reference, "embedding_verification_failed");
});

test("a rejected API request only exposes recognized field labels and status", async t => {
  t.mock.method(globalThis, "fetch", async () => new Response(JSON.stringify({ detail: [
    { field: "body.api_key", type: "value_error", message: "synthetic-secret-never-display" },
    { field: "body.model_name", type: "value_error", message: "unused" },
    { field: "body.synthetic-hidden-field", type: "value_error", message: "unused" },
  ] }), { status: 422 }));
  await assert.rejects(api.verifyEmbeddingProfile("fixture", 1), error => {
    const state = safeEmbeddingIssue(error);
    const problem = embeddingProfileProblem(state, (_ko, en) => en, "verify");
    assert.equal(problem.reference, "HTTP 422");
    assert.match(problem.message, /API key, Model ID/);
    assert.doesNotMatch(JSON.stringify({ state, problem }), /synthetic|secret/);
    return true;
  });
});
