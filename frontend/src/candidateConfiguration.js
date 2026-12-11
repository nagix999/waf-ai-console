export const DEFAULT_EVIDENCE_EMBEDDING_THRESHOLD = 0.85;

export function evidenceGroupingDisplay(snapshot, names, w) {
  if (!snapshot) return "—";
  const editor = snapshot.evidence_editor;
  if (!editor?.enabled) return w("사용 안 함", "Disabled");
  const name = names?.[editor.profile_id] || editor.profile_name || w("프로필 정보 없음", "Profile unavailable");
  if (editor.method === "embedding" && Number.isFinite(editor.threshold)) return `${name} / ${w("유사도 기준", "Threshold")} ${editor.threshold}`;
  return `${name} (LLM)`;
}

export function candidatePrefill(source, saved) {
  const empty = { primary_profile_id: "", verifier_profile_id: null, evidence_editor_enabled: false,
    evidence_editor_profile_id: null, prompt_policy_version_id: "", input_schema_version_id: "" };
  return { ...(source === undefined ? saved || empty : source || empty) };
}

export function candidateEmbeddingDraft(prefill) {
  const { evidence_editor_enabled, evidence_editor_profile_id, ...configuration } = prefill;
  return { ...configuration, evidence_embedding_profile_id: configuration.evidence_embedding_profile_id || null,
    evidence_embedding_threshold: String(configuration.evidence_embedding_threshold ?? DEFAULT_EVIDENCE_EMBEDDING_THRESHOLD) };
}

export function productionCandidate(snapshot) {
  if (!snapshot?.primary?.profile_id) return undefined;
  const editor = snapshot.evidence_editor;
  return { primary_profile_id: snapshot.primary.profile_id, verifier_profile_id: snapshot.verifier?.profile_id || null,
    prompt_policy_version_id: snapshot.prompt?.policy_version_id || "", input_schema_version_id: snapshot.input_schema?.version_id || "",
    parser_version_id: snapshot.parser?.version_id || null, signature_explanation_version_id: snapshot.signature_explanations?.version_id || null,
    evidence_embedding_profile_id: editor?.method === "embedding" ? editor.profile_id : null,
    evidence_embedding_threshold: editor?.method === "embedding" ? editor.threshold : null };
}

export function candidatePayload(value) {
  if (!value) return null;
  return { ...value, evidence_embedding_threshold: value.evidence_embedding_profile_id ? Number(value.evidence_embedding_threshold) : null };
}

export function evidenceEmbeddingIssue(profiles, value) {
  if (!value?.evidence_embedding_profile_id) return "";
  if (!profiles?.some(item => item.id === value.evidence_embedding_profile_id && item.verification_status === "verified")) return "profile";
  const threshold = value.evidence_embedding_threshold;
  if (threshold === undefined || threshold === null || !String(threshold).trim()
      || !Number.isFinite(Number(threshold)) || Number(threshold) < 0 || Number(threshold) > 1) return "threshold";
  return "";
}

export function defaultCandidate(agents, prompts, schemas) {
  const roles = agents?.assignments?.test;
  if (!roles || !Array.isArray(agents.profiles) || !Array.isArray(prompts?.items) || !Array.isArray(schemas?.items)) throw new Error("invalid_candidate_catalog");
  return { primary_profile_id: roles.primary_profile_id || "", verifier_profile_id: roles.verifier_profile_id || null,
    evidence_editor_enabled: roles.evidence_editor_enabled === true,
    evidence_editor_profile_id: roles.evidence_editor_enabled ? roles.evidence_editor_profile_id || null : null,
    prompt_policy_version_id: prompts.active_version_id || "", input_schema_version_id: schemas.active_version_id || "" };
}

export function candidateParserLabel(version) {
  const name = version.name || version.engine_version;
  const httpVersion = /^generic-http-(v[0-9]+)$/.exec(version.engine_version)?.[1];
  const label = httpVersion ? `HTTP ${httpVersion}` : "";
  return label && !name.toLowerCase().includes(label.toLowerCase()) ? `${name} (${label})` : name;
}

export function candidateIssue(catalog, value) {
  if (!catalog || !value) return "실행 구성을 불러오는 중입니다.";
  const profiles = catalog.agents.profiles;
  if (!value.primary_profile_id) return "주 분석 모델을 선택하세요.";
  const ids = [value.primary_profile_id, value.verifier_profile_id || value.primary_profile_id,
    ...(value.evidence_editor_enabled ? [value.evidence_editor_profile_id || value.primary_profile_id] : [])];
  if (ids.some(id => !profiles.some(profile => profile.id === id && profile.can_assign === true))) return "현재 설정으로 전체 검증을 통과한 모델을 선택하세요.";
  if (!catalog.prompts.items.some(item => item.id === value.prompt_policy_version_id)
      || !catalog.schemas.items.some(item => item.id === value.input_schema_version_id)) return "저장된 지침과 입력 스키마 버전을 선택하세요.";
  if (catalog.parsers && !catalog.parsers.items.some(item => item.id === (value.parser_version_id || "generic-http-v3"))) return "저장된 파서 버전을 선택하세요.";
  if (value.signature_explanation_version_id && !catalog.signatureExplanations?.items.some(item => item.id === value.signature_explanation_version_id)) return "저장된 시그니처 설명집을 선택하세요.";
  const embeddingIssue = evidenceEmbeddingIssue(catalog.embeddingProfiles, value);
  if (embeddingIssue === "profile") return "연결 검증을 통과한 임베딩 모델을 선택하세요.";
  if (embeddingIssue === "threshold") return "유사도 기준에 0 이상 1 이하의 숫자를 입력하세요.";
  return "";
}

export function candidateUsesExternal(catalog, value) {
  const ids = [value?.primary_profile_id, value?.verifier_profile_id, value?.evidence_editor_enabled ? value?.evidence_editor_profile_id : null];
  return catalog?.agents.profiles.some(profile => ids.includes(profile.id) && profile.provider === "openai") === true;
}

export function officialComparisonAllowed(data) {
  if (data?.comparable === false) return false;
  if (![data?.baseline, data?.candidate].some(run => run?.evaluation_mode === "ground_truth")) return true;
  const [left, right] = [data.baseline, data.candidate];
  if (left?.ground_truth?.published || right?.ground_truth?.published) {
    return left?.evaluation_mode === "ground_truth" && right?.evaluation_mode === "ground_truth"
      && left.ground_truth?.published === true && right.ground_truth?.published === true
      && Boolean(left.ground_truth.comparison_key) && left.ground_truth.comparison_key === right.ground_truth.comparison_key;
  }
  return left?.evaluation_mode === "ground_truth" && right?.evaluation_mode === "ground_truth"
    && Boolean(left.dataset_version_id) && left.dataset_version_id === right.dataset_version_id
    && Boolean(left.ground_truth?.membership_hash) && left.ground_truth.membership_hash === right.ground_truth?.membership_hash
    && Boolean(left.ground_truth?.metrics_version) && left.ground_truth.metrics_version === right.ground_truth?.metrics_version;
}
