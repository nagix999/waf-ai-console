import { allowedInternalTarget, internalEndpoint, internalTargetURL } from "./internalEgress.js";

export function embeddingDraft(profile, targets) {
  return {
    name: profile?.name ?? "", modelName: profile?.model_name ?? "BAAI/bge-m3",
    targetId: allowedInternalTarget(profile?.base_url, targets)?.id ?? "",
    protocol: profile?.base_url?.startsWith("https://") ? "https" : "http",
    threshold: profile?.threshold == null ? "" : String(profile.threshold),
    apiKey: "", clearKey: false,
  };
}

export function embeddingBaseURL(draft, targets) {
  const target = targets?.find(item => item.id === draft.targetId);
  return target ? internalTargetURL(target, `${draft.protocol}://`) : "";
}

export function embeddingTargetChanged(baseURL, previousURL) {
  if (!baseURL || !previousURL) return false;
  const next = internalEndpoint(baseURL), previous = internalEndpoint(previousURL);
  return !next || !previous || next.ip_address !== previous.ip_address || next.port !== previous.port
    || baseURL.split(":", 1)[0] !== previousURL.split(":", 1)[0];
}

export function embeddingProfilePayload(draft, profile, targets) {
  const name = draft.name.trim(), model_name = draft.modelName.trim(), base_url = embeddingBaseURL(draft, targets);
  if (!name || !model_name) return { error: "incomplete" };
  if (!/^[!-~]{1,255}$/.test(model_name)) return { error: "model_id" };
  if (!base_url) return { error: "target" };
  const threshold = draft.threshold.trim() ? Number(draft.threshold) : null;
  if (threshold !== null && (!Number.isFinite(threshold) || threshold < -1 || threshold > 1)) return { error: "threshold" };
  if (draft.apiKey && !/^[!-~]{1,4096}$/.test(draft.apiKey)) return { error: "key" };
  const moved = embeddingTargetChanged(base_url, profile?.base_url);
  if (profile?.has_api_key && moved && !draft.clearKey && !draft.apiKey) return { error: "replace_key" };

  const payload = { name, model_name, base_url, threshold };
  if (draft.clearKey) payload.api_key = null;
  else if (draft.apiKey) payload.api_key = draft.apiKey;
  if (!profile) return { payload };
  for (const field of ["name", "model_name", "threshold"]) if (payload[field] === profile[field]) delete payload[field];
  if (!moved) delete payload.base_url;
  if (!Object.keys(payload).length) return { error: "unchanged" };
  return { payload: { ...payload, expected_revision: profile.revision } };
}

const errorMessages = {
    incomplete: ["프로필 이름과 모델 ID를 입력하세요.", "Enter a profile name and model ID."],
    model_id: ["공백 없이 vLLM에 등록된 모델 ID를 입력하세요.", "Enter the model ID registered in vLLM, without spaces."],
    target: ["등록된 내부 연결 대상을 선택하세요.", "Select an approved internal target."],
    threshold: ["과거 테스트 비교 기준에 −1 이상 1 이하의 숫자를 입력하세요.", "Enter a historical Test threshold between −1 and 1."],
    key: ["API Key를 확인하세요. 공백과 제어 문자는 사용할 수 없습니다.", "Check the API key. Spaces and control characters are invalid."],
    replace_key: ["연결 대상을 바꾸려면 새 API Key를 입력하거나 저장된 키를 삭제하세요.", "To change the endpoint, enter a new API key or remove the stored key."],
    unchanged: ["변경한 항목이 없습니다.", "No settings have changed."],
    embedding_profile_name_in_use: ["이미 사용 중인 프로필 이름입니다.", "This profile name is already in use."],
    embedding_profile_changed: ["프로필이 변경되었습니다. 최신 설정을 확인한 후 다시 시도하세요.", "The profile has changed. Review the latest settings and try again."],
    embedding_profile_not_found: ["프로필이 삭제되었거나 더 이상 존재하지 않습니다.", "The profile no longer exists."],
    embedding_profile_not_verified: ["현재 연결 설정으로 검증을 완료하세요.", "Validate the current connection settings."],
    embedding_profile_in_production: ["현재 운영에서 사용하는 프로필입니다. 다른 구성을 공식 테스트하고 운영에 반영한 뒤 변경할 수 있습니다.", "This profile is in Production. Apply a different configuration after an Official Test before changing this profile."],
    embedding_profile_in_test_defaults: ["기본 테스트 설정에서 다른 모델을 지정하거나 사용을 해제한 뒤 삭제할 수 있습니다.", "Select another model or disable evidence grouping in Default Test Configuration before deleting this profile."],
    embedding_profile_secret_update_required: ["연결 대상을 바꾸려면 새 API Key를 입력하거나 저장된 키를 삭제하세요.", "To change the endpoint, enter a new API key or remove the stored key."],
    embedding_profile_key_unavailable: ["저장된 API Key를 읽을 수 없습니다. 프로필에서 키를 다시 등록한 뒤 검증하세요.", "The stored API key could not be read. Save the key again, then validate the profile."],
    embedding_profile_storage_unavailable: ["임베딩 프로필 저장소에 접근할 수 없습니다. 잠시 후 다시 시도하세요.", "Embedding profile storage is unavailable. Try again shortly."],
    embedding_profile_response_invalid: ["콘솔 API에서 임베딩 프로필을 확인할 수 없습니다. 웹과 API의 배포 버전을 확인하세요.", "The console API did not return a usable embedding profile. Check that the web and API deployments are on the same version."],
    embedding_target_not_allowed: ["허용된 내부 연결 대상을 확인하세요.", "Check the approved internal target."],
    embedding_configuration_invalid: ["연결 주소와 입력값을 확인하세요.", "Check the connection address and settings."],
    embedding_timeout: ["임베딩 모델 응답 시간이 초과되었습니다. 모델이 실행 중인지 확인하세요.", "The embedding model timed out. Check that the model is running."],
    embedding_connection_timeout: ["임베딩 모델 응답 시간이 초과되었습니다.", "The embedding model timed out."],
    embedding_connection_unavailable: ["임베딩 서버에 연결하지 못했습니다. 내부 IP, 포트, 연결 방식과 인증서를 확인하세요.", "Could not connect to the embedding server. Check the internal IP, port, protocol and certificate."],
    embedding_call_failed: ["임베딩 서버 호출에 실패했습니다. 서버 연결, 모델 ID와 API Key를 확인하세요.", "The embedding call failed. Check the connection, model ID and API key."],
    embedding_provider_rejected: ["임베딩 서버가 요청을 처리하지 못했습니다. 모델 ID와 API Key를 확인하세요.", "The embedding server could not process the request. Check the model ID and API key."],
    embedding_response_invalid: ["임베딩 응답 형식이 맞지 않습니다. 서버가 지정한 모델 ID로 유효한 1024차원 벡터를 반환하는지 확인하세요.", "The embedding response was invalid. Check that the server returns valid 1024-dimensional vectors for the selected model ID."],
    embedding_response_model_mismatch: ["임베딩 서버가 다른 모델 ID를 반환했습니다. vLLM이 응답에 사용하는 배포 모델 이름을 프로필의 모델 ID에 입력하세요.", "The embedding server returned a different model ID. Enter the served model name returned by vLLM in the profile's Model ID."],
    embedding_upstream_auth: ["임베딩 서버가 인증을 거부했습니다. 이 서버에 등록된 API Key를 확인하세요.", "The embedding server rejected authentication. Check the API key registered on that server."],
    embedding_upstream_endpoint: ["임베딩 서버에서 모델이나 임베딩 경로를 찾지 못했습니다. 모델 ID와 /v1/embeddings 지원 여부를 확인하세요.", "The embedding server could not find the model or embedding route. Check the model ID and support for /v1/embeddings."],
    embedding_upstream_input: ["임베딩 서버가 검증 요청을 거부했습니다. 해당 모델이 /v1/embeddings를 지원하는지 확인하세요.", "The embedding server rejected the validation request. Check that the model supports /v1/embeddings."],
    embedding_upstream_rate_limit: ["임베딩 서버의 요청 한도에 도달했습니다. 잠시 후 다시 검증하세요.", "The embedding server rate limit was reached. Try validation again shortly."],
    embedding_upstream_unavailable: ["임베딩 서버에서 오류가 발생했습니다. 모델이 실행 중인지 확인하세요.", "The embedding server returned an error. Check that the model is running."],
    embedding_upstream_redirect: ["임베딩 서버가 다른 주소로 이동시키려 했습니다. 등록한 주소에서 /v1/embeddings를 직접 처리하는지 확인하세요.", "The embedding server returned a redirect. Check that the registered address serves /v1/embeddings directly."],
    embedding_comparison_busy: ["다른 임베딩 작업이 진행 중입니다. 잠시 후 다시 시도하세요.", "Another embedding request is in progress. Try again shortly."],
    embedding_profile_busy: ["임베딩 서버에 빈 호출 자리가 없습니다. 잠시 후 다시 시도하세요.", "The embedding server has no available call slots. Try again shortly."],
    authentication_required: ["로그인 세션을 확인할 수 없습니다. 다시 로그인한 뒤 시도하세요.", "Your login session could not be verified. Sign in and try again."],
    "scope_required:admin": ["임베딩 프로필을 관리하려면 관리자 권한이 필요합니다.", "Administrator access is required to manage embedding profiles."],
    csrf_origin_required: ["요청 출처를 확인할 수 없습니다. 평소 사용하는 콘솔 주소에서 다시 시도하세요.", "The request origin could not be verified. Retry from your usual console address."],
    csrf_origin_invalid: ["현재 콘솔 주소가 허용된 요청 출처와 일치하지 않습니다.", "This console address does not match the allowed request origin."],
};

const fieldLabels = {
  name: ["프로필 이름", "Profile name"], base_url: ["연결 주소", "Connection address"],
  model_name: ["모델 ID", "Model ID"], threshold: ["과거 테스트 비교 기준", "Historical Test threshold"],
  api_key: ["API Key", "API key"], expected_revision: ["프로필 변경 상태", "Profile revision"],
};

export function safeEmbeddingIssue(error) {
  const candidates = typeof error === "string" ? [error] : [error?.code, error?.message];
  const code = candidates.find(value => typeof value === "string" && Object.hasOwn(errorMessages, value)) ?? null;
  const status = Number.isInteger(error?.status) && error.status >= 400 && error.status <= 599 ? error.status : null;
  const fields = Array.isArray(error?.issues) ? error.issues.map(issue => issue?.field) : Array.isArray(error?.fields) ? error.fields : [];
  const recognizedFields = fields.filter(field => typeof field === "string").map(field => field.replace(/^(?:body|query)\./, ""));
  return { code, status, fields: [...new Set(recognizedFields.filter(field => Object.hasOwn(fieldLabels, field)))],
    connection: !status && (error?.connection === true || error?.name === "TypeError" ||
      (typeof error?.message === "string" && typeof navigator !== "undefined" && navigator.onLine === false)) };
}

function httpErrorMessage(status, w) {
  switch (status) {
    case 401: return w(...errorMessages.authentication_required);
    case 403: return w("요청이 차단되었습니다. 관리자 권한과 콘솔 접속 주소를 확인하세요.", "The request was blocked. Check administrator access and the console address.");
    case 404:
    case 405: return w("임베딩 설정 API에 접근할 수 없습니다. 웹과 API의 배포 버전을 확인하세요.", "The embedding settings API was not found. Check that the web and API deployments are on the same version.");
    case 409: return w("프로필 상태가 달라졌습니다. 목록을 새로고침한 뒤 다시 시도하세요.", "The profile state changed. Refresh the list before trying again.");
    case 422: return w("요청 형식을 확인하세요. 프로필과 연결 설정을 검토한 뒤 다시 시도하세요.", "Check the request format. Review the profile and connection settings, then try again.");
    case 429: return w("요청 한도에 도달했습니다. 잠시 후 다시 시도하세요.", "The request limit was reached. Try again shortly.");
    case 408:
    case 504: return w("콘솔 API 응답 시간이 초과되었습니다.", "The console API timed out.");
    case 502: return w("게이트웨이에서 콘솔 API 응답을 받지 못했습니다.", "The gateway did not receive a response from the console API.");
    default: return status >= 500 ? w("콘솔 서버에서 오류가 발생했습니다. 문제가 계속되면 운영 로그를 확인하세요.", "The console server returned an error. Check the server logs if it persists.") : "";
  }
}

export function embeddingProfileProblem(error, w, operation = "request") {
  const info = safeEmbeddingIssue(error);
  let message = info.code ? w(...errorMessages[info.code]) : httpErrorMessage(info.status, w);
  if (!message && info.connection) message = w("브라우저에서 콘솔 API에 연결하지 못했습니다. 네트워크와 콘솔 접속 상태를 확인하세요.", "The browser could not reach the console API. Check the network and console connection.");
  if (!message) message = operation === "verify" ? w("연결 검증 실패 원인이 기록되지 않았습니다. 다시 검증한 뒤 진단 정보를 확인하세요.", "The validation failure reason was not recorded. Validate again to check the diagnostic details.")
    : w("임베딩 프로필 요청을 처리하지 못했습니다. 새로고침한 뒤 다시 시도하세요.", "Could not complete the embedding profile request. Refresh and try again.");
  if (info.status === 422 && info.fields.length) message = `${message} ${w("확인할 항목", "Check these fields")} (${info.fields.map(field => w(...fieldLabels[field])).join(", ")})`;
  const code = info.code && !["incomplete", "model_id", "target", "threshold", "key", "replace_key", "unchanged"].includes(info.code) ? info.code : "";
  const references = [code, info.status && `HTTP ${info.status}`].filter(Boolean);
  if (!references.length && !info.code) references.push(info.connection ? "network_error" : operation === "verify" ? "embedding_verification_failed" : "embedding_profile_request_failed");
  return { message, reference: references.join(" / ") };
}

export function embeddingProfileError(code, w) {
  return embeddingProfileProblem(code, w).message;
}
