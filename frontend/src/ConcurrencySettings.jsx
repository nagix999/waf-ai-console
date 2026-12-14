import { useEffect, useRef, useState } from "react";
import { api } from "./api.js";
import Dialog from "./Dialog.jsx";
import { useConsolePreferences } from "./consolePreferences.jsx";
import { concurrencyDraft, concurrencyIssue, concurrencyMessage, createConcurrencyController, emptyConcurrencyState, MAX_ANALYSIS_CONCURRENCY, MAX_SERVER_CALLS } from "./concurrencySettings.js";

export default function ConcurrencySettings() {
  const { locale } = useConsolePreferences();
  const w = (ko, en) => locale === "en" ? en : ko;
  const [state, setState] = useState(emptyConcurrencyState), [confirm, setConfirm] = useState(false);
  const controller = useRef(null);
  useEffect(() => {
    const instance = createConcurrencyController({ api, onChange: setState });
    controller.current = instance; void instance.refresh();
    return () => { instance.dispose(); controller.current = null; };
  }, []);
  const { catalog, draft } = state;
  const disabled = state.loading || state.busy || state.needsRefresh;
  const issue = concurrencyIssue(draft, w);
  const changed = catalog && JSON.stringify(concurrencyDraft(catalog)) !== JSON.stringify(draft);
  const change = (field, event, key) => controller.current?.change(field, event.target.value === "" ? "" : Number(event.target.value), key);
  return <section className="panel agent-settings-panel">
    <div className="panel-head"><div><h2>{w("동시 처리", "Concurrency")}</h2><p className="ux-muted">{w("worker와 vLLM 서버를 추가로 띄우지 않고 여러 분석을 함께 처리합니다. 같은 DB의 모든 worker에 적용됩니다.", "Process multiple analyses using the existing workers and model servers. These limits apply to all workers sharing the database.")}</p></div>
      <button className="secondary" disabled={state.busy || state.loading} onClick={() => { setConfirm(false); void controller.current?.refresh(); }}>{w("새로고침", "Refresh")}</button></div>
    {state.error && <p className="error" role="alert">{concurrencyMessage(state.error, w)}</p>}{state.notice && <p className="notice" role="status">{concurrencyMessage(state.notice, w)}</p>}
    {!draft ? <p role="status">{state.loading ? w("설정을 확인하는 중…", "Loading settings…") : w("설정을 다시 조회해 주세요.", "Please reload the settings.")}</p> : <>
      <h3>{w("동시 분석 수", "Concurrent analyses")}</h3><div className="agent-role-grid">{[["production", w("프로덕션", "Production")], ["test", w("테스트", "Test")]].map(([key, label]) => <fieldset key={key} disabled={disabled}><legend>{label}</legend>
        <label>{w("최대 분석 수", "Maximum analyses")}<input type="number" min="1" max={MAX_ANALYSIS_CONCURRENCY} step="1" value={draft[key]} onChange={event => change(key, event)} /></label>
        {Number.isInteger(catalog.active?.[key]) && <small className="ux-muted">{w(`조회 시 처리 중 ${catalog.active[key]}건, LLM 호출 대기 포함`, `${catalog.active[key]} processing at refresh, including waits for model calls`)}</small>}
      </fieldset>)}</div>
      <p className="ux-muted">{w("단건과 배치 분석에 용도별 1~512건을 적용합니다. 초과한 작업은 대기하며 모델 검증의 문항 처리 순서는 그대로입니다.", "Each purpose allows 1–512 concurrent single or batch analyses. Additional work waits; model-validation case ordering is unchanged.")}</p>
      <p className="ux-muted">{w("실제 LLM 호출 수는 서버별 제한을 따릅니다. 분석 수를 높이면 Console 서버의 CPU와 메모리 부하가 늘 수 있습니다.", "Actual model calls follow each server's limit. Higher analysis concurrency can increase Console CPU and memory usage.")}</p>
      <h3>{w("서버별 동시 호출 수", "Concurrent calls per server")}</h3><p className="ux-muted">{w("같은 주소와 포트의 프로필은 상한을 공유합니다. Production, Test와 모델 검증 등 관리 작업의 호출을 합산합니다.", "Profiles at the same address and port share a limit across Production, Test and administrative work such as model validation.")}</p>
      {!draft.servers.length ? <p>{w("LLM 프로필을 등록하면 서버가 표시됩니다.", "Servers appear after model profiles are registered.")}</p> : <div className="agent-role-grid">{draft.servers.map(row => <fieldset key={row.server_key} disabled={disabled}>
        <legend>{row.server_key}</legend><p className="ux-muted">{catalog.servers.find(server => server.server_key === row.server_key)?.profiles.map(profile => profile.name).join(", ")}</p>
        <label>{w("최대 호출 수", "Maximum calls")}<input aria-label={w(`${row.server_key} 최대 호출 수`, `${row.server_key} maximum calls`)} type="number" min="1" max={MAX_SERVER_CALLS} step="1" value={row.max_calls} onChange={event => change("server", event, row.server_key)} /></label>
        <label>{w("Production 예약 호출 수", "Calls reserved for Production")}<input aria-label={w(`${row.server_key} Production 예약 호출 수`, `${row.server_key} calls reserved for Production`)} type="number" min="0" max={Number.isInteger(row.max_calls) && row.max_calls >= 1 ? row.max_calls - 1 : MAX_SERVER_CALLS - 1} step="1" value={row.production_reserved} onChange={event => change("production_reserved", event, row.server_key)} /></label>
        <small className="ux-muted">{concurrencyIssue({ production: 1, test: 1, servers: [row] }) ? w("호출 수와 예약 범위를 확인하세요.", "Check the call limit and reservation range.") : w(`Test와 관리 작업이 함께 사용할 상한: ${row.max_calls - row.production_reserved}회`, `Shared limit for Test and administrative work: ${row.max_calls - row.production_reserved} ${row.max_calls - row.production_reserved === 1 ? "call" : "calls"}`)}</small>
      </fieldset>)}</div>}
      <p className="ux-muted">{w("예약 기본값은 0입니다. Test와 관리 작업은 예약분을 제외한 나머지 상한을 공유하며 Production은 빈 호출 자리를 모두 사용할 수 있습니다.", "Reservations default to 0. Test and administrative work share the remaining capacity; Production can use any free call capacity.")}</p>
      <p className="ux-muted">{w("값을 낮춰도 진행 중인 작업은 중단하지 않습니다. 완료되어 여유가 생기면 다음 작업을 시작합니다. 전체 모델 검증의 동시 요청 수는 Test와 관리 작업의 상한 이하여야 합니다.", "Reducing a limit does not interrupt in-flight work. New calls wait for capacity to become available. Full model-validation concurrency must fit within the Test and administrative call limit.")}</p>
      {issue && <p className="notice" role="alert">{issue}</p>}<button className="primary" disabled={disabled || Boolean(issue) || !changed} onClick={() => setConfirm(true)}>{w("설정 저장", "Save settings")}</button>
    </>}
    <Dialog open={confirm} title={w("동시 처리 변경", "Change concurrency")} onClose={() => { if (!state.busy) setConfirm(false); }}>
      {draft && <><p>{w(`동시 분석: 프로덕션 ${draft.production}건, 테스트 ${draft.test}건`, `Concurrent analyses: Production ${draft.production}, Test ${draft.test}`)}</p><ul>{draft.servers.map(row => <li key={row.server_key}>{w(`${row.server_key}: 최대 ${row.max_calls}회, Production 예약 ${row.production_reserved}회`, `${row.server_key}: maximum ${row.max_calls} ${row.max_calls === 1 ? "call" : "calls"}, ${row.production_reserved} reserved for Production`)}</li>)}</ul>
        <p>{w("대기 중인 분석에도 적용되며 진행 중인 호출은 완료까지 유지합니다. 동시 분석 수는 Console 서버의 CPU와 메모리에, 서버별 호출 수는 LLM 서버 부하에 영향을 줍니다. 수를 높여도 반드시 빨라지지는 않으며, OpenAI 비용이 더 빠르게 발생할 수 있습니다.", "Applies to waiting analyses while in-flight calls finish. Analysis concurrency affects Console CPU and memory; call limits affect model-server load. Higher limits do not guarantee faster processing and may increase the rate of OpenAI spending.")}</p>
        {state.error && <p className="error" role="alert">{concurrencyMessage(state.error, w)}</p>}<div className="action-row"><button className="secondary" disabled={state.busy} onClick={() => setConfirm(false)}>{w("취소", "Cancel")}</button>
          <button className="primary" disabled={disabled || Boolean(issue)} onClick={async () => { if (await controller.current?.save()) setConfirm(false); }}>{state.busy ? w("저장 중…", "Saving…") : w("적용", "Apply")}</button></div></>}
    </Dialog>
  </section>;
}
