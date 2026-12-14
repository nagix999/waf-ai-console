export const emptyConcurrencyState = () => ({ catalog: null, draft: null, loading: true, busy: false, needsRefresh: false, error: "", notice: "" });
export const MAX_ANALYSIS_CONCURRENCY = 512;
export const MAX_SERVER_CALLS = 512;
const integer = (value, maximum) => Number.isInteger(value) && value >= 1 && value <= maximum;
const reservation = row => row.production_reserved === undefined ? 0 : row.production_reserved;
const validReservation = row => Number.isInteger(reservation(row)) && reservation(row) >= 0 && reservation(row) < row.max_calls;
export function validConcurrencyCatalog(value) {
  return Boolean(value && /^[a-f0-9]{64}$/.test(value.state_token) && integer(value.production, MAX_ANALYSIS_CONCURRENCY) && integer(value.test, MAX_ANALYSIS_CONCURRENCY)
    && Array.isArray(value.servers) && new Set(value.servers.map(row => row?.server_key)).size === value.servers.length
    && value.servers.every(row => typeof row.server_key === "string" && row.server_key && integer(row.max_calls, MAX_SERVER_CALLS) && validReservation(row)
      && Array.isArray(row.profiles) && row.profiles.every(profile => typeof profile.name === "string")));
}
export function concurrencyDraft(catalog) {
  return { production: catalog.production, test: catalog.test,
    servers: catalog.servers.map(({ server_key, max_calls, production_reserved = 0 }) => ({ server_key, max_calls, production_reserved })) };
}
export function concurrencyIssue(draft, words = ko => ko) {
  if (!draft) return words("설정을 먼저 조회하세요.", "Load the settings first.");
  if (!integer(draft.production, MAX_ANALYSIS_CONCURRENCY) || !integer(draft.test, MAX_ANALYSIS_CONCURRENCY)) return words("동시 분석 수는 1~512건으로 입력하세요.", "Concurrent analysis limits must be whole numbers from 1 to 512.");
  if (!draft.servers.every(row => integer(row.max_calls, MAX_SERVER_CALLS))) return words(`서버별 동시 호출 수는 1~${MAX_SERVER_CALLS}회로 입력하세요.`, `Server call limits must be whole numbers from 1 to ${MAX_SERVER_CALLS}.`);
  if (!draft.servers.every(validReservation)) return words("Production 예약 호출 수는 0 이상이며 서버 최대 호출 수보다 작은 정수로 입력하세요.", "Production reservations must be whole numbers from 0 to one less than the server call limit.");
  return "";
}

const messages = {
  "동시 처리 설정을 불러오지 못했습니다. 새로고침해 주세요.": "Could not load concurrency settings. Please refresh.",
  "저장했습니다. 다음 작업 선점과 호출부터 적용됩니다.": "Saved. Applies to subsequent work claims and calls.",
  "설정이나 서버 목록이 바뀌었습니다. 새로고침 후 다시 확인하세요.": "The settings or server list changed. Refresh and review them again.",
  "저장 결과를 확인하지 못했습니다. 자동 재요청하지 않습니다. 새로고침으로 적용 여부를 확인하세요.": "The save result could not be confirmed. It will not be retried automatically. Refresh to check whether it was applied.",
};
export const concurrencyMessage = (message, words = ko => ko) => words(message, messages[message] || message);
export function createConcurrencyController({ api, onChange }) {
  let state = emptyConcurrencyState(), sequence = 0, disposed = false;
  const publish = patch => { if (!disposed) { state = { ...state, ...patch }; onChange(state); } };
  async function refresh() {
    if (disposed || state.busy) return;
    const ticket = ++sequence;
    publish({ loading: true, error: "", notice: "" });
    try {
      const catalog = await api.concurrencySettings();
      if (disposed || ticket !== sequence) return;
      if (!validConcurrencyCatalog(catalog)) throw new Error("invalid_concurrency_settings");
      publish({ catalog, draft: concurrencyDraft(catalog), loading: false, needsRefresh: false });
    } catch { if (ticket === sequence) publish({ loading: false, needsRefresh: true, error: "동시 처리 설정을 불러오지 못했습니다. 새로고침해 주세요." }); }
  }
  return { refresh, getState: () => state, dispose() { disposed = true; sequence++; },
    change(field, value, serverKey) {
      if (disposed || state.busy || state.loading || state.needsRefresh || !state.draft) return;
      if (["server", "production_reserved"].includes(field) && state.draft.servers.some(row => row.server_key === serverKey)) {
        const property = field === "server" ? "max_calls" : "production_reserved";
        publish({ draft: { ...state.draft, servers: state.draft.servers.map(row => row.server_key === serverKey ? { ...row, [property]: value } : row) }, notice: "" });
      } else if (["production", "test"].includes(field)) publish({ draft: { ...state.draft, [field]: value }, notice: "" });
    },
    async save() {
      if (disposed || state.busy || state.loading || state.needsRefresh || concurrencyIssue(state.draft)) return false;
      publish({ busy: true, error: "", notice: "" });
      try {
        const catalog = await api.updateConcurrencySettings({ expected_state_token: state.catalog.state_token, ...state.draft });
        if (disposed) return false;
        if (!validConcurrencyCatalog(catalog)) throw new Error("invalid_concurrency_settings");
        publish({ catalog, draft: concurrencyDraft(catalog), busy: false, notice: "저장했습니다. 다음 작업 선점과 호출부터 적용됩니다." });
        return true;
      } catch (error) {
        publish({ busy: false, needsRefresh: true, error: error.message === "concurrency_configuration_changed"
          ? "설정이나 서버 목록이 바뀌었습니다. 새로고침 후 다시 확인하세요."
          : "저장 결과를 확인하지 못했습니다. 자동 재요청하지 않습니다. 새로고침으로 적용 여부를 확인하세요." });
        return false;
      }
    } };
}
