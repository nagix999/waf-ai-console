// Read-only presentation of already audited admin records. A repair plan is
// historical context, never the current error or proof of a completed check.
const object = value => value !== null && typeof value === "object" && !Array.isArray(value);
function canonical(value) {
  if (Array.isArray(value)) return value.map(canonical);
  return object(value) ? Object.fromEntries(Object.keys(value).sort().map(key => [key, canonical(value[key])])) : value;
}
function sameRule(left, right) {
  if (!object(left) || !object(right)) return false;
  try { return JSON.stringify(canonical(left)) === JSON.stringify(canonical(right)); }
  catch { return false; }
}
const row = (record, index) => ({ record_index: index + 1, record });
const GENERATION_PROFILES = new Set(["regex", "json_or_raw"]);
const generatedModelOriginal = attempt => object(attempt?.model_proposal)
  && attempt.model_proposal.schema_version === "parser-rule-generation-v1"
  && object(attempt.generation_schema)
  && attempt.generation_schema?.version === "parser-regex-generation-v1"
  && GENERATION_PROFILES.has(attempt.generation_schema.profile);

export function parserGenerationRecords(session, groupId, displayedRule) {
  const group = session?.groups?.find(item => item.group_id === groupId);
  const record = session?.group_attempts?.find(item => item.group_id === groupId);
  const attempts = Array.isArray(record?.attempts) ? record.attempts : [];
  const indexed = attempts.map(row), latest = indexed.at(-1) || null;
  const lastProposal = [...indexed].reverse().find(item => object(item.record?.proposal)) || null;
  const inspected = [...indexed].reverse().find(item => item.record?.stage === "authoring" && object(item.record.proposal)) || null;
  const proposal = displayedRule === undefined ? group?.rule || lastProposal?.record.proposal || null : displayedRule;
  const source = sameRule(proposal, group?.rule) ? "group_draft"
    : sameRule(proposal, lastProposal?.record.proposal) ? "generation_record" : proposal ? "displayed_draft" : "none";
  const plans = {}, state = {};
  for (const [key, value] of Object.entries(record || {})) {
    if (key === "attempts") continue;
    (key.startsWith("_") || key.endsWith("_pending") ? plans : state)[key] = value;
  }
  const modelOriginals = attempts.filter(item => object(item?.model_proposal));
  const generatedOriginals = modelOriginals.filter(generatedModelOriginal);
  const legacyOriginals = modelOriginals.filter(item => item.generation_schema == null
    && item.model_proposal.schema_version !== "parser-rule-generation-v1");
  return {
    latest, inspected, proposal, source,
    proposalRecordIndex: source === "generation_record" ? lastProposal.record_index : null,
    displayedMatchesInspection: !!inspected && sameRule(proposal, inspected.record.proposal),
    latestWasInspected: !!latest && latest.record_index === inspected?.record_index,
    previousCount: Math.max(0, attempts.length - 1),
    hasModelOriginal: modelOriginals.length > 0,
    hasGeneratedModelOriginal: generatedOriginals.length > 0,
    hasLegacyModelOriginal: legacyOriginals.length > 0,
    hasUnknownModelOriginal: modelOriginals.length > generatedOriginals.length + legacyOriginals.length,
    technical: {
      proposed_rule: proposal,
      last_log_inspection: inspected ? { record_index: inspected.record_index,
        stage: inspected.record.stage, code: inspected.record.code,
        proposal_pointer: inspected.record_index === latest?.record_index
          ? "/latest_generation_attempt/record/proposal"
          : `/previous_generation_attempts/${inspected.record_index - 1}/record/proposal` } : null,
      latest_generation_attempt: latest,
      previous_generation_attempts: indexed.slice(0, -1),
      repair_and_recovery_records: plans,
      group_record_state: state,
    },
  };
}

export function parserGenerationRecordText(view, english = false) {
  const w = (ko, en) => english ? en : ko;
  const numbered = index => w(`기록 ${index}`, `Record ${index}`);
  const latest = view.latest?.record;
  const stage = latest?.stage;
  const outcome = latest?.code === "ok" ? w("완료", "Completed")
    : stage === "rule_validation" ? w("규칙 검사에서 거절", "Rejected during rule checks")
      : stage === "authoring" ? w("로그 검사 실패", "Log checks failed")
        : stage === "input_budget" ? w("모델 호출 전 입력 검사 실패", "Input checks failed before a model call")
          : ["response", "json", "schema"].includes(stage) ? w("모델 응답 처리 실패", "Model response processing failed")
            : w("기록에서 단계 확인 필요", "Inspect the recorded stage");
  const modelSources = [];
  if (view.hasGeneratedModelOriginal) modelSources.push(w(
    "generation_schema가 확인된 기록에서 model_proposal은 생성용 모델 출력, assembled_proposal은 서버의 V3 변환본, proposal은 최종 검사 후보입니다. 보존 항목은 server_preserved_fields에 남습니다.",
    "For records with the recognized generation_schema, model_proposal is the model's generation output; assembled_proposal is the server's V3 conversion; proposal is the final check candidate. server_preserved_fields lists retained fields."));
  if (view.hasLegacyModelOriginal) modelSources.push(`${view.hasGeneratedModelOriginal || view.hasUnknownModelOriginal
    ? w("generation_schema가 없는 이전 기록에서는 ", "In earlier records without generation_schema, ") : ""}${w(
    "model_proposal은 모델이 반환한 규칙, proposal은 서버가 검사 대상으로 삼은 규칙입니다. 서버가 보존한 필드는 server_preserved_fields에 남습니다.",
    "model_proposal is the rule returned by the model; proposal is the rule submitted to server checks. server_preserved_fields identifies fields retained by the server.")}`);
  if (view.hasUnknownModelOriginal) modelSources.push(w(
    "생성 형식을 확인할 수 없는 기록의 model_proposal은 모델 원본으로만 표시합니다. V3 변환 여부는 단정하지 않습니다.",
    "For records with an unrecognized generation format, model_proposal is shown only as the model original. A V3 conversion is not assumed."));
  return {
    modelSource: modelSources.length ? modelSources.join(" ") : null,
    draft: view.source === "group_draft" ? w("그룹에 저장된 현재 초안", "Current draft saved with the group")
      : view.source === "generation_record" ? w(`${numbered(view.proposalRecordIndex)}의 초안`, `Draft from ${numbered(view.proposalRecordIndex)}`)
        : view.source === "displayed_draft" ? w("화면에 표시된 초안 / 생성 기록과의 연결 미확인", "Displayed draft / generation-record linkage not confirmed")
          : w("초안 없음", "No draft"),
    inspected: view.inspected ? `${numbered(view.inspected.record_index)} / ${view.displayedMatchesInspection
      ? w("표시된 초안과 동일", "Matches the displayed draft") : w("표시된 초안과 다름", "Differs from the displayed draft")}`
      : w("검사에 사용한 규칙을 확인할 기록이 없습니다.", "There is no record identifying the rule used for log checks."),
    latest: view.latest ? `${numbered(view.latest.record_index)} / ${outcome}` : w("생성 기록 없음", "No generation record"),
    notInspected: view.latest && !view.latestWasInspected
      ? w("마지막 생성 기록을 마지막 로그 검사와 구분해 표시합니다. 그 기록만으로 새 로그 검사가 수행됐다고 보지 않습니다.", "The latest generation record is separate from the last log check. It does not establish that new log checks ran.") : null,
  };
}

export function parserJobGenerationRecords(diagnostics) {
  const { attempts, ...state } = diagnostics;
  const indexed = (Array.isArray(attempts) ? attempts : []).map(row);
  return { job_record_state: state, latest_generation_attempt: indexed.at(-1) || null,
    previous_generation_attempts: indexed.slice(0, -1) };
}
