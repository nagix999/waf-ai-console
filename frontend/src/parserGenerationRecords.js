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
  return {
    latest, inspected, proposal, source,
    proposalRecordIndex: source === "generation_record" ? lastProposal.record_index : null,
    displayedMatchesInspection: !!inspected && sameRule(proposal, inspected.record.proposal),
    latestWasInspected: !!latest && latest.record_index === inspected?.record_index,
    previousCount: Math.max(0, attempts.length - 1),
    hasModelOriginal: attempts.some(item => object(item?.model_proposal)),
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
  return {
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
