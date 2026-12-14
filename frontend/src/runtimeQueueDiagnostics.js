const record = value => value && typeof value === "object" && !Array.isArray(value) ? value : null;
const number = value => typeof value === "number" && Number.isFinite(value) && value >= 0 ? value : null;
const count = value => Number.isSafeInteger(value) && value >= 0 ? value : null;

export function runtimeQueueDiagnostics(summary) {
  const source = record(summary);
  const queue = record(source?.queue_observation);
  const throughput = record(source?.completion_throughput);
  const observation = queue?.basis === "current_scope_all_admission_dates" ? queue : null;
  const completion = throughput?.basis === "analysis_completed_at" ? throughput : null;
  const windowSeconds = count(completion?.window_seconds);
  return {
    available: Boolean(observation || completion),
    pending: count(observation?.pending),
    oldestPendingAgeMs: number(observation?.oldest_pending_age_ms),
    validLease: count(observation?.processing_valid_lease),
    expiredLease: count(observation?.processing_expired_lease),
    unrecordedLease: count(observation?.processing_unrecorded_lease),
    windowSeconds: windowSeconds > 0 ? windowSeconds : null,
    completed: count(completion?.completed),
    perMinute: windowSeconds > 0 ? number(completion?.per_minute) : null,
  };
}

export function runtimeScopeLabel(summary, purpose = "all", words = ko => ko) {
  const selected = summary?.purpose || purpose;
  const scope = selected === "production" ? "Production" : selected === "test" ? "Test" : words("전체 용도", "All purposes");
  return summary?.service_api_key_id ? words(`${scope}, 선택한 API 키`, `${scope}, selected API key`) : scope;
}
