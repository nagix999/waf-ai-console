import { matrixDrilldown } from "./evaluationMetrics.js";
import { initialAssessmentError } from "./initialAssessmentInput.js";

export const runKinds = { direct: "단건 분석", upload: "배치 파일 분석", dataset: "평가 데이터셋 분석", api: "API 테스트", model_validation: "150건 모델 검증" };
export const runStatuses = { pending: "대기", processing: "진행 중", completed: "처리 완료", failed: "실행 실패" };
export const caseStatuses = { ...runStatuses, canceled: "중지됨" };
runStatuses.stopped = "중지됨";

const displayRunStatuses = {
  pending: ["대기", "Pending"], processing: ["진행 중", "In progress"],
  completed: ["처리 완료", "Completed"], failed: ["실행 실패", "Execution failed"],
  stopped: ["중지됨", "Stopped"], accepting: ["접수 중", "Accepting requests"],
  evaluating: ["평가 집계 중", "Finalizing evaluation"],
  passed: ["검증 통과", "Passed"], unknown: ["미확인", "Unknown"],
};
const validRunCount = value => Number.isSafeInteger(value) && value >= 0;
const runHasCount = (run, key) => validRunCount(run?.[key]) && run[key] > 0;

// Display the test's processing lifecycle separately from individual failures.
// The server status, frozen evaluations and qualification checks stay unchanged.
export function testRunDisplayState(run) {
  const display = status => ({ status, labelKo: displayRunStatuses[status][0], labelEn: displayRunStatuses[status][1] });
  const original = Object.hasOwn(displayRunStatuses, run?.status) ? run.status : "unknown";
  if (run?.stopped_at || run?.status === "stopped" || run?.status === "canceled") return display("stopped");
  // A profile-validation result is not a TestRunSummary batch rollup.
  if (run?.status === "passed") return display("passed");
  if (run?.accepting_items === true) return display("accepting");
  if (runHasCount(run, "processing")) return display("processing");
  if (runHasCount(run, "pending")) return display("pending");
  if (["pending", "processing"].includes(original)) return display(original);
  if (run?.official_evaluation_pending === true) return display("evaluating");

  const counts = ["total", "accepted", "completed", "failed", "rejected", "duplicates", "canceled", "pending", "processing"];
  const terminal = run?.accepting_items === false && counts.every(key => validRunCount(run[key]))
    && run.pending === 0 && run.processing === 0 && run.total > 0
    && run.accepted === run.completed + run.failed + run.canceled
    && run.total === run.accepted + run.rejected + run.duplicates;
  if (terminal && ["completed", "failed"].includes(original)) {
    if (run.canceled > 0) return display("stopped");
    // Raw VLLM validation records lack this batch counter contract, so their
    // failed/passed qualification result cannot be converted here.
    return display("completed");
  }
  return display(original);
}

export function newTestRequestKey() {
  return globalThis.crypto?.randomUUID?.() || `test-${Date.now()}-${Math.random().toString(16).slice(2)}-${Math.random().toString(16).slice(2)}`;
}

const generatedNames = new Map();
export function autoTestName(name, requestId) {
  if (typeof name === "string" && name.trim()) return name.trim();
  if (generatedNames.has(requestId)) return generatedNames.get(requestId);
  const date = new Date(); const pad = n => String(n).padStart(2, "0");
  const generated = `Test ${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())} ${pad(date.getHours())}:${pad(date.getMinutes())}`;
  generatedNames.set(requestId, generated);
  if (generatedNames.size > 512) generatedNames.delete(generatedNames.keys().next().value);
  return generated;
}

export function emptySingleTest() {
  return { event_id: "", company_name: "", src_ip: "", dest_ip: "", src_port: "", dest_port: "", waf_vendor: "", waf_action: "", signature: "", event_name: "", payload: "" };
}

export function singleTestEvent(form, requestId) {
  const event = { ...form, event_id: form.event_id.trim() || `event-${requestId}` };
  for (const key of ["src_port", "dest_port"]) {
    if (form[key] === "") delete event[key];
    else event[key] = Number(form[key]);
  }
  for (const key of ["signature", "event_name"]) if (!form[key].trim()) delete event[key];
  return event;
}

export function validateTestName(name) {
  return typeof name !== "string" || !name.trim() || name.trim().length > 120 ? "테스트명을 1~120자로 입력하세요." : "";
}

export function testRunQuery({ difficulty = "", test_category = "", difficulty_missing = false, test_category_missing = false, status = "", evaluation_outcome = "", evaluation_id = "latest", cell = "", offset = 0, limit = 25, sort_by = "row_number", sort_order = "asc", group_field = "", group_value = "", group_missing = false, group_filters = [], case_filter = null } = {}) {
  const basis = !evaluation_id || evaluation_id === "latest" ? { reference_basis: "latest" }
    : evaluation_id === "initial" ? { reference_basis: "initial" } : { evaluation_id };
  return Object.fromEntries(Object.entries({ limit, offset, sort_by, sort_order, ...basis, ...(difficulty_missing ? { difficulty_missing: true } : { difficulty }), ...(test_category_missing ? { test_category_missing: true } : { test_category }), status, evaluation_outcome, ...matrixDrilldown(cell), ...(case_filter ? { case_filter } : {}), ...(group_filters.length ? { group_filters: JSON.stringify(group_filters) } : group_field ? { group_field, ...(group_missing ? { group_missing: true } : { group_value }) } : {}) }).filter(([, value]) => value !== ""));
}

export function testScopeSelection(name, value) {
  if (!["difficulty", "test_category"].includes(name)) return {};
  return { [name]: value.startsWith("value:") ? value.slice(6) : "", [`${name}_missing`]: value === "missing:" };
}

export function testRunError(error) {
  const initialError = initialAssessmentError(error);
  if (initialError) return initialError;
  const messages = {
    candidate_requires_llm_test: "실제 LLM 실행 모드에서만 후보 구성을 선택할 수 있습니다.",
    agent_context_budget_too_small: "선택한 지침을 담을 모델 입력 공간이 부족합니다. 입력·출력 한도를 확인하세요.",
    test_run_idempotency_conflict: "같은 접수 키로 다른 요청을 보낼 수 없습니다. 실행 이력을 확인한 뒤 새 테스트로 접수하세요.",
    idempotency_key_conflict: "같은 접수 키의 요청 내용이 다릅니다. 실행 이력을 확인한 뒤 새 테스트로 접수하세요.",
    production_model_not_configured: "운영 모델이 설정되지 않았습니다. 설정에서 모델을 검증하고 Production으로 지정하세요.",
    no_production_model: "운영 모델이 설정되지 않았습니다. 설정에서 모델을 검증하고 Production으로 지정하세요.",
    test_model_profile_required: "Test 모델이 지정되지 않았습니다. 설정 → LLM 프로필에서 전체 검증을 통과한 프로필을 Test로 지정하세요. Production으로 자동 대체하지 않습니다.",
    matching_full_test_required: "Test 모델의 현재 설정과 일치하는 전체 검증 통과 이력이 필요합니다. 설정에서 검증 상태를 확인하세요.",
    profile_not_verified: "Test 모델의 검증 상태를 확인하세요. 현재 설정으로 전체 검증을 통과한 프로필을 Test로 지정한 뒤 다시 접수하세요.",
    embedding_profile_not_found: "선택한 임베딩 프로필이 삭제되었습니다. 테스트 설정에서 다른 모델을 선택하세요.",
    embedding_profile_not_verified: "선택한 임베딩 모델의 연결을 다시 검증한 뒤 접수하세요.",
    embedding_target_not_allowed: "선택한 임베딩 모델의 내부 연결 대상을 확인하세요.",
    prompt_policy_version_not_found: "공통 활성 프롬프트 버전을 찾지 못했습니다. 설정의 프롬프트 적용 상태를 확인하세요.",
    prompt_policy_content_unavailable: "공통 활성 프롬프트 내용을 확인하지 못했습니다. 설정과 암호화 키 상태를 확인하세요.",
    prompt_policy_integrity_failed: "공통 활성 프롬프트의 저장 내용을 검증하지 못했습니다. 관리자가 버전 상태를 확인해야 합니다.",
    prompt_policy_context_budget_too_small: "공통 활성 프롬프트가 Test 모델의 입력 예산에 비해 깁니다. 지침 길이와 모델의 컨텍스트·출력 예산을 확인하세요.",
    invalid_test_name: "테스트명을 1~120자로 입력하세요.",
  };
  return Object.hasOwn(messages, error?.message) ? messages[error.message] : error?.status === 422 ? "테스트명·이벤트 필드·파일 형식을 확인하세요. 입력 검증을 통과하지 못했습니다." : error?.status ? "테스트 요청을 처리하지 못했습니다. 실행 이력과 입력을 확인한 뒤 다시 시도하세요." : "접수 응답을 확인하지 못했습니다. 자동 재전송하지 않습니다. 실행 이력을 확인하거나 같은 입력으로 다시 접수하면 동일 요청으로 확인합니다.";
}
