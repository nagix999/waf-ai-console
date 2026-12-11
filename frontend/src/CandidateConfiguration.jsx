import NavigationAction from "./NavigationAction.jsx";
import { useEffect, useId, useRef, useState } from "react";
import { api } from "./api.js";
import { candidateEmbeddingDraft, candidateIssue, candidateUsesExternal, candidatePrefill, candidateParserLabel, candidatePayload, evidenceEmbeddingIssue, productionCandidate } from "./candidateConfiguration.js";
import { useConsolePreferences } from "./consolePreferences.jsx";
import { BASELINE_PARSER_ID, parserCatalogVersions } from "./parserManagement.js";
import "./candidateConfiguration.css";

const noop = () => {};

export function EvidenceEmbeddingFields({ profiles, value, busy, onChange, words: w }) {
  const helpId = useId();
  const profileId = value.evidence_embedding_profile_id || "";
  const issue = evidenceEmbeddingIssue(profiles, value);
  return <fieldset className="candidate-embedding" disabled={busy}>
    <legend>{w("근거 정리", "Evidence grouping")}</legend>
    <div className="candidate-embedding-grid">
      <label>{w("임베딩 모델", "Embedding model")}<select value={profileId} aria-label={w("임베딩 모델", "Embedding model")} aria-invalid={issue === "profile" || undefined} onChange={event => onChange("evidence_embedding_profile_id", event.target.value || null)}>
        <option value="">{w("사용 안 함", "Disabled")}</option>
        {profileId && !profiles?.some(profile => profile.id === profileId) && <option value={profileId} disabled>{w("지정한 모델을 사용할 수 없음", "Selected model unavailable")}</option>}
        {(profiles || []).map(profile => <option key={profile.id} value={profile.id} disabled={profile.verification_status !== "verified"}>
          {profile.name}{profile.verification_status === "verified" ? "" : w(" (검증 필요)", " (validation required)")}
        </option>)}
      </select></label>
      {profileId && <label>{w("유사도 기준", "Similarity threshold")}<input type="number" min="0" max="1" step="any" inputMode="decimal" aria-describedby={helpId} aria-invalid={issue === "threshold" || undefined} value={value.evidence_embedding_threshold} onChange={event => onChange("evidence_embedding_threshold", event.target.value)} /></label>}
    </div>
    <p id={helpId} className="ux-muted">{w("같은 원문을 인용한 설명은 기준 이상이면 유사도가 높은 순서로 묶습니다. 기본값은 0.85입니다.", "Groups explanations that cite the same source, starting with the highest scores at or above the threshold. The default is 0.85.")}</p>
    {issue === "threshold" && <small className="error" role="alert">{w("유사도 기준에 0 이상 1 이하의 숫자를 입력하세요.", "Enter a similarity threshold from 0 to 1.")}</small>}
    {issue === "profile" && <small className="error" role="alert">{w("연결 검증을 통과한 임베딩 모델을 선택하세요.", "Select a validated embedding model.")}</small>}
    {profiles === null && <small className="ux-muted">{w("임베딩 모델 목록을 불러오지 못했습니다.", "Could not load the embedding models.")}</small>}
    {!profiles?.some(profile => profile.verification_status === "verified") && <NavigationAction href="#configure/llm-profiles/embeddings">{w("임베딩 모델 설정", "Embedding model settings")}</NavigationAction>}
  </fieldset>;
}

export default function CandidateConfiguration({ agentMode, busy, onChange = noop, initialConfiguration, initialParserVersionId, useProduction = false, editDefaults = false, onSaved, compact = false }) {
  const { locale, t } = useConsolePreferences(), w = (ko, en) => locale === "en" ? en : ko;
  const [catalog, setCatalog] = useState(null), [value, setValue] = useState(null), [defaults, setDefaults] = useState(null);
  const [loading, setLoading] = useState(true), [error, setError] = useState(""), [reload, setReload] = useState(0), [saving, setSaving] = useState(false);
  const savePending = useRef(false);
  useEffect(() => {
    const controller = new AbortController(); setLoading(true); setError("");
    const options = { signal: controller.signal };
    Promise.all([api.agentSettings(options), api.promptPolicies(options), api.inputSchemas(options), api.testDefaults(options), api.bundledParserCandidates(options), api.signatureExplanations({ limit: 100 }, options), api.embeddingProfiles(options).catch(() => null), useProduction ? api.productionConfiguration(options) : null]).then(async ([agents, prompts, schemas, saved, parsers, signatureExplanations, embeddingProfiles, production]) => {
      if (controller.signal.aborted) return;
      // undefined means a new Test. null means the source Test has no snapshot:
      // never silently replace a missing source configuration with today's defaults.
      const fromProduction = useProduction ? productionCandidate(production?.snapshot) : undefined;
      const prefill = candidateEmbeddingDraft(candidatePrefill(useProduction ? fromProduction : initialConfiguration, saved.candidate_configuration));
      const parserId = initialParserVersionId || prefill.parser_version_id || BASELINE_PARSER_ID, items = parserCatalogVersions(parsers);
      // Recent-version limits must not make a pinned historical Test unusable.
      if (!items.some(version => version.id === parserId)) items.push(await api.parser(parserId, { signal: controller.signal }));
      const explanationId = prefill.signature_explanation_version_id || null;
      const explanationItems = [...signatureExplanations.items];
      if (explanationId && !explanationItems.some(version => version.id === explanationId)) explanationItems.push(await api.signatureExplanation(explanationId, { signal: controller.signal }));
      if (controller.signal.aborted) return;
      setCatalog({ agents, prompts, schemas, parsers: { ...parsers, items }, signatureExplanations: { ...signatureExplanations, items: explanationItems }, embeddingProfiles: embeddingProfiles?.items || null, fromProduction: Boolean(fromProduction) }); setDefaults(saved);
      setValue({ ...prefill, parser_version_id: parserId, signature_explanation_version_id: explanationId }); setLoading(false);
    }).catch(() => { if (!controller.signal.aborted) { setError("load"); setLoading(false); } });
    return () => controller.abort();
  }, [reload, initialConfiguration, initialParserVersionId, useProduction]);
  const issue = candidateIssue(catalog, value);
  useEffect(() => { onChange({ configuration: candidatePayload(value), blocked: loading || error ? "configuration_unavailable" : agentMode === "stub" ? "candidate_requires_llm_test" : issue, external: candidateUsesExternal(catalog, value) }); }, [catalog, value, loading, error, issue, onChange, agentMode]);
  function change(key, next) { setValue(old => ({ ...old, [key]: next })); }
  async function save() {
    if (savePending.current || busy || issue || !defaults) return;
    savePending.current = true;
    setSaving(true); setError("");
    try { const result = await api.saveTestDefaults({ expected_revision: defaults.revision, candidate_configuration: candidatePayload(value) }); setDefaults(result); onSaved?.(); }
    catch (err) { setError(["embedding_profile_not_found", "embedding_profile_not_verified", "embedding_target_not_allowed"].includes(err.message) ? "embedding" : err.status === 409 ? "stale" : "save"); }
    finally { savePending.current = false; setSaving(false); }
  }
  const profiles = catalog?.agents.profiles || [];
  const model = (key, label, optional) => <label>{label}<select disabled={busy || saving} value={value?.[key] || ""} onChange={e => change(key, e.target.value || null)}><option value="">{optional ? w("주 분석 모델과 동일", "Same as Primary") : w("모델 선택", "Select model")}</option>{value?.[key] && !profiles.some(p => p.id === value[key]) && <option value={value[key]} disabled>{w("이전 모델을 사용할 수 없음", "Source model unavailable")}</option>}{profiles.map(p => <option key={p.id} value={p.id} disabled={!p.can_assign}>{p.name} · {p.provider}{p.can_assign ? "" : w(" · 검증 필요", " · Validation required")}</option>)}</select></label>;
  const parserField = catalog && value && <label>{w("파서 버전", "Parser version")}
    <select disabled={busy || saving} value={value.parser_version_id || BASELINE_PARSER_ID} onChange={event => change("parser_version_id", event.target.value)}>
      {value.parser_version_id && !catalog.parsers.items.some(version => version.id === value.parser_version_id) && <option value={value.parser_version_id} disabled>{w("이전 파서 버전을 사용할 수 없음", "Source parser unavailable")}</option>}
      {catalog.parsers.items.map(version => <option key={version.id} value={version.id}>{candidateParserLabel(version)}</option>)}
    </select>
  </label>;
  const processingFields = catalog && value && <>
    {[["prompt_policy_version_id", "instructions", catalog.prompts], ["input_schema_version_id", "schema", catalog.schemas]].map(([key, label, versions]) => <label key={key}>{t(label)}<select disabled={busy || saving} value={value[key] || ""} onChange={e => change(key, e.target.value)}><option value="">{w("버전 선택", "Select version")}</option>{value[key] && !versions.items.some(v => v.id === value[key]) && <option value={value[key]} disabled>{w("이전 버전을 사용할 수 없음", "Source version unavailable")}</option>}{versions.items.map(v => <option key={v.id} value={v.id}>v{v.version_number} · {v.name}</option>)}</select></label>)}
    <label>{t("signatureExplanations")}<select disabled={busy || saving} value={value.signature_explanation_version_id || ""} onChange={event => change("signature_explanation_version_id", event.target.value || null)}><option value="">{w("사용 안 함", "Disabled")}</option>{catalog.signatureExplanations.items.map(version => <option key={version.id} value={version.id}>v{version.version_no} · {version.name}</option>)}</select><small className="ux-muted">{w("일치하는 벤더와 시그니처의 설명만 참고 정보로 전달합니다.", "Only matching vendor and signature explanations are supplied as context.")}</small></label>
  </>;
  const help = editDefaults ? w("새 테스트와 새 Test API 세션에 적용할 설정입니다.", "Settings for new Tests and new Test API sessions.")
    : useProduction ? catalog?.fromProduction ? w("현재 운영 설정에서 불러왔습니다. 변경 후 공식 테스트를 실행하세요.", "Loaded from current Production. Make your changes and run an Official Test.")
      : w("운영 설정이 없는 경우 기본 테스트 설정을 불러옵니다.", "If Production is unconfigured, Test defaults are used.")
    : initialParserVersionId ? w("파서 관리에서 저장한 버전을 선택했습니다.", "The version saved in Parser Management is selected.")
    : initialConfiguration !== undefined ? w("이전 테스트 설정에서 불러옴", "Loaded from the source Test") : w("기본 테스트 설정에서 불러옴", "Loaded from Default Test Configuration");
  return <section className={`panel candidate-configuration${compact ? " candidate-configuration-compact" : ""}`} aria-busy={loading}>
    <div className="panel-head"><div>{!editDefaults && <h2>{compact ? w("테스트 설정", "Test Configuration") : w("2. 테스트 설정", "2. Test Configuration")}</h2>}<p className="ux-muted">{help}</p></div></div>
    {loading ? <p role="status">{t("loading")}</p> : catalog && value && <div className="data-form r5-configuration-form">
      {model("primary_profile_id", t("primary"))}{model("verifier_profile_id", t("verifier"), true)}
      <EvidenceEmbeddingFields profiles={catalog.embeddingProfiles} value={value} busy={busy || saving} onChange={change} words={w} />
      {parserField}
      {compact ? <details className="candidate-processing-settings"><summary>{w("분석 지침과 입력 처리 설정", "Instructions and input processing")}</summary><div className="data-form">{processingFields}</div></details> : processingFields}
    </div>}
    {issue && !loading && !evidenceEmbeddingIssue(catalog?.embeddingProfiles, value) && <p className="notice">{w("모델 검증 상태와 지침, 입력 스키마, 파서 및 설명집 선택을 확인하세요.", "Check model validation and select instructions, input schema, parser and explanations.")}</p>}
    {error && <p role="alert" className="error">{error === "stale" ? w("기본 설정이 변경됐습니다. 다시 불러와 확인하세요.", "Defaults changed. Reload and review.") : error === "embedding" ? w("임베딩 모델의 연결과 검증 상태를 확인한 뒤 설정을 다시 불러오세요.", "Check the embedding model connection and validation, then reload the configuration.") : w("설정을 읽거나 저장하지 못했습니다.", "Could not read or save the configuration.")}</p>}
    {candidateUsesExternal(catalog, value) && <p className="notice">{w("OpenAI 사용 시 HTTP 원문, Cookie와 선택한 시그니처 설명이 외부로 전송되며 비용이 발생할 수 있습니다.", "OpenAI sends raw HTTP, cookies and selected signature explanations externally and may incur charges.")}</p>}
    <div className="action-row"><button type="button" className="text-button" disabled={loading || busy || saving} onClick={() => setReload(n => n + 1)}>{t("retry")}</button><NavigationAction href="#configure/instructions">{t("instructions")}</NavigationAction><NavigationAction href="#configure/input-schema">{t("schema")}</NavigationAction><NavigationAction href="#configure/parsers">{t("parsers")}</NavigationAction><NavigationAction href="#configure/signature-explanations">{t("signatureExplanations")}</NavigationAction>{editDefaults && <button type="button" className="primary" disabled={loading || saving || Boolean(issue)} onClick={save}>{saving ? w("저장 중…", "Saving…") : w("기본 설정 저장", "Save defaults")}</button>}</div>
  </section>;
}
