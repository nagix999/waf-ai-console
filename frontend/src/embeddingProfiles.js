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

export function embeddingProfileError(code, w) {
  const messages = {
    incomplete: ["프로필 이름과 모델 ID를 입력하세요.", "Enter a profile name and model ID."],
    model_id: ["공백 없이 vLLM에 등록된 모델 ID를 입력하세요.", "Enter the model ID registered in vLLM, without spaces."],
    target: ["등록된 내부 연결 대상을 선택하세요.", "Select an approved internal target."],
    threshold: ["중복 후보 기준에는 −1 이상 1 이하의 숫자를 입력하세요.", "Enter a duplicate candidate threshold between −1 and 1."],
    key: ["API Key를 확인하세요. 공백과 제어 문자는 사용할 수 없습니다.", "Check the API key. Spaces and control characters are invalid."],
    replace_key: ["연결 대상을 바꾸려면 새 API Key를 입력하거나 저장된 키를 삭제하세요.", "To change the endpoint, enter a new API key or remove the stored key."],
    unchanged: ["변경한 항목이 없습니다.", "No settings have changed."],
    embedding_profile_name_in_use: ["이미 사용 중인 프로필 이름입니다.", "This profile name is already in use."],
    embedding_profile_changed: ["프로필이 변경되었습니다. 최신 설정을 확인한 후 다시 시도하세요.", "The profile has changed. Review the latest settings and try again."],
    embedding_profile_not_found: ["프로필이 삭제되었거나 더 이상 존재하지 않습니다.", "The profile no longer exists."],
    embedding_profile_not_verified: ["현재 설정으로 검증을 통과한 뒤 테스트에 사용하세요.", "Validate the current settings before using this profile in Test."],
    embedding_target_not_allowed: ["허용된 내부 연결 대상을 확인하세요.", "Check the approved internal target."],
    embedding_configuration_invalid: ["연결 주소와 입력값을 확인하세요.", "Check the connection address and settings."],
    embedding_connection_timeout: ["임베딩 모델 응답 시간이 초과되었습니다.", "The embedding model timed out."],
    embedding_provider_rejected: ["임베딩 서버가 요청을 처리하지 못했습니다. 모델 ID와 API Key를 확인하세요.", "The embedding server could not process the request. Check the model ID and API key."],
    embedding_response_invalid: ["임베딩 서버가 확인 가능한 벡터를 반환하지 않았습니다.", "The embedding server did not return valid vectors."],
    embedding_comparison_busy: ["다른 임베딩 작업이 진행 중입니다. 잠시 후 다시 시도하세요.", "Another embedding request is in progress. Try again shortly."],
  };
  const mapped = code === "embedding_profile_secret_update_required" ? "replace_key" : code;
  const message = Object.hasOwn(messages, mapped) ? messages[mapped] : null;
  return message ? w(...message) : w("임베딩 프로필 요청을 처리하지 못했습니다.", "Could not complete the embedding profile request.");
}
