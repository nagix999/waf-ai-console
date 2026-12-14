const record = value => value && typeof value === "object" && !Array.isArray(value) ? value : null;
const number = value => typeof value === "number" && Number.isFinite(value) && value >= 0 ? value : null;
const count = value => Number.isSafeInteger(value) && value >= 0 ? value : null;
const positiveCount = value => count(value) !== null && value > 0 ? value : null;

export function runtimeQueueDispatch(summary, purpose = "all") {
  const source = record(summary);
  const dispatch = record(source?.queue_dispatch);
  if (dispatch?.basis !== "worker_dispatch_heartbeat") return null;
  if (dispatch.scope !== undefined && dispatch.scope !== "all_api_keys_by_purpose") return null;
  const workersActive = count(dispatch.workers_active);
  const workersReporting = count(dispatch.workers_reporting);
  const reporting = workersReporting !== null && workersReporting > 0;
  const selected = source?.purpose || purpose;
  const purposes = record(dispatch.purposes);
  const rows = ["production", "test"].filter(key => (selected === "all" || selected === key) && record(purposes?.[key])).map(key => {
    const value = purposes[key];
    const minimum = reporting ? positiveCount(value.observed_limit_min) : null;
    const maximum = reporting ? positiveCount(value.observed_limit_max) : null;
    const validRange = minimum !== null && maximum !== null && minimum <= maximum;
    const phases = record(value.claim_phase_mean_ms);
    return {
      purpose: key,
      configuredLimit: positiveCount(value.configured_limit),
      observedLimitMin: validRange ? minimum : null,
      observedLimitMax: validRange ? maximum : null,
      startedPerMinute: reporting ? number(value.started_per_minute) : null,
      started: reporting ? count(value.started) : null,
      claimAttempts: reporting ? count(value.claim_attempts) : null,
      claimMeanMs: reporting ? number(value.claim_mean_ms) : null,
      claimMaxMs: reporting ? number(value.claim_max_ms) : null,
      claimPhaseMeanMs: phases ? Object.fromEntries(["connection", "ready_check", "configuration", "assignment"]
        .map(phase => [phase, reporting ? number(phases[phase]) : null])) : null,
      sqliteLockRetries: reporting ? count(value.sqlite_lock_retries) : null,
    };
  });
  return { freshnessSeconds: positiveCount(dispatch.freshness_seconds), workersActive, workersReporting, rows };
}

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
