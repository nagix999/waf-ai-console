import { useEffect, useRef, useState } from "react";
import { api } from "./api.js";
import { useConsolePreferences } from "./consolePreferences.jsx";
import { SettingsSummary } from "./SettingsWorkspace.jsx";
import Dialog from "./Dialog.jsx";
import { feedbackCategories, feedbackCategoryLabel } from "./feedbackView.js";
import "./retention.css";

const number = value => (value || 0).toLocaleString();
const stamp = (value, locale) => value ? new Date(value).toLocaleString(locale === "en" ? "en-GB" : "ko-KR", {
  timeZone: "Asia/Seoul", year: "numeric", month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit", hour12: false,
}) : "—";
const time = minutes => [Math.floor(minutes / 60), minutes % 60].map(v => String(v).padStart(2, "0")).join(":");
const duration = ms => Number.isFinite(ms) ? (ms / 1000).toFixed(2) + " s" : "—";

export function RetentionHistory({ runs, locale }) {
  const w = (ko, en) => locale === "en" ? en : ko;
  const statuses = { completed: w("완료", "Completed"), running: w("진행 중", "Running"),
    stopped: w("중지", "Stopped"), failed: w("실패", "Failed") };
  return <section className="panel"><h2>{w("최근 실행 기록", "Recent runs")}</h2>
    {!runs.length ? <p className="muted">{w("아직 자동 삭제를 실행하지 않았습니다.", "No automatic deletion has run yet.")}</p> :
      <div className="retention-table"><table><thead><tr>{[w("시작 시각", "Started") + " (KST)", w("상태", "Status"), w("삭제한 분석", "Removed"),
        w("보류", "Deferred"), w("보존한 사본", "Copies kept"), w("소요 시간", "Duration")].map(title => <th key={title}>{title}</th>)}</tr></thead>
        <tbody>{runs.map(run => <tr key={run.id}><td>{stamp(run.started_at, locale)}</td><td>
          <span className={run.status === "failed" ? "error" : "status"}>{statuses[run.status]}</span></td>
          <td>{number(run.removed)}</td><td>{run.status === "completed" ? number(run.blocked) : "—"}</td><td>{number(run.copies)}</td>
          <td>{run.finished_at ? duration(new Date(run.finished_at) - new Date(run.started_at)) : "—"}</td></tr>)}</tbody></table></div>}
    {runs[0]?.blocked > 0 && <p className="muted">{w("진행 중이거나 다른 작업에서 참조하는 분석은 다음 실행 때 다시 확인합니다.", "Active or referenced analyses will be checked again on the next run.")}</p>}
    {runs[0]?.status === "failed" && <p role="alert" className="error">{w("마지막 묶음의 변경을 취소했습니다. 워커와 DB 상태를 확인하세요. 다음 예약 시각에 다시 시도합니다.", "The last batch was rolled back. Check the worker and database. Processing will resume at the next scheduled time.")}</p>}
  </section>;
}

function Archive({ days, locale }) {
  const w = (ko, en) => locale === "en" ? en : ko;
  const [filters, setFilters] = useState(() => ({ date_from: new Date(Date.now() - (days - 1) * 86400000).toISOString().slice(0, 10),
    date_to: new Date().toISOString().slice(0, 10) }));
  const [data, setData] = useState(null);
  const [status, setStatus] = useState("loading");
  const patch = (key, value) => setFilters(prev => ({ ...prev, [key]: value }));
  const invalid = !filters.date_from || !filters.date_to || filters.date_to < filters.date_from ||
    (new Date(filters.date_to) - new Date(filters.date_from)) / 86400000 >= 3650;
  useEffect(() => {
    if (invalid) return;
    const controller = new AbortController();
    setStatus("loading");
    api.retentionStatistics(Object.fromEntries(Object.entries(filters).filter(([, val]) => val)), { signal: controller.signal })
      .then(result => { if (!controller.signal.aborted) { setData(result); setStatus("loaded"); } })
      .catch(() => { if (!controller.signal.aborted) setStatus("error"); });
    return () => controller.abort();
  }, [filters, invalid]);
  return <section className="panel">
    <h2>{w("삭제 후 남은 운영 통계", "Archived Production statistics")}</h2>
    <p className="muted">{w("자동 삭제된 분석을 접수 시각 기준으로 매일 오전 9시부터 다음 날 오전 9시 전까지 집계합니다(KST). 재실행은 접수 건수에서 제외합니다. 피드백은 재실행에 등록된 항목도 포함합니다.", "Only automatically deleted analyses, grouped by admission time from 09:00 KST to 09:00 the next day. Admissions exclude retries. Feedback includes retries.")}</p>
    <div className="retention-fields">
      <label>{w("접수 시작일", "From")}<input type="date" required value={filters.date_from} onChange={e => patch("date_from", e.target.value)} /></label>
      <label>{w("접수 종료일", "To")}<input type="date" required value={filters.date_to} onChange={e => patch("date_to", e.target.value)} /></label>
      {["key_id", "configuration_id"].map((key, index) => <label key={key}>{index ? w("운영 버전", "Production version") : w("API 키", "API key")}
        <select value={filters[key] || ""} onChange={e => patch(key, e.target.value)}><option value="">{w("전체", "All")}</option>
          {data?.[index ? "versions" : "keys"]?.map(item => <option key={item.id} value={item.id}>{item.name}</option>)}</select></label>)}
    </div>
    {invalid ? <p role="alert">{w("시작일과 종료일을 확인하세요. 최대 3,650일입니다.", "Check the date range. Select up to 3,650 days.")}</p> :
      status === "loading" ? <p role="status">{w("통계 조회 중", "Loading statistics")}</p> :
      status === "error" ? <p role="alert">{w("통계를 불러오지 못했습니다.", "Unable to load statistics.")}</p> :
      <ArchiveResult data={data} locale={locale} />}
  </section>;
}

export function ArchiveResult({ data, locale }) {
  const w = (ko, en) => locale === "en" ? en : ko;
  const c = data.counts, matrix = data.evaluation.confusion_matrix;
  const verdicts = [w("정탐", "True positive"), w("오탐", "False positive"), w("보류", "Inconclusive")];
  const rate = n => c.total ? (100 * (n || 0) / c.total).toFixed(1) + "%" : "—";
  if (!c.total && !c.retry_executions) return <p className="muted">{w("이 기간에 보관된 통계가 없습니다.", "No archived statistics for this period.")}</p>;
  return <>
    <dl className="retention-values">{[[w("접수", "Admitted"), number(c.total)], [w("완료", "Completed"), number(c.completed)],
      [w("실패", "Failed"), number(c.failed)], [verdicts[0], number(c.true_positive)], [verdicts[1], number(c.false_positive)], [verdicts[2], number(c.inconclusive)],
      [w("추가 검증률", "Verification rate"), rate(c.verified)], [w("모델 재시도율", "Model retry rate"), rate(c.model_retried)]]
      .map(([k, v]) => <div key={k}><dt>{k}</dt><dd>{v}</dd></div>)}</dl>
    <div className="retention-pair">
      <div><h3>{w("참고 판정과 심층 판정", "Reference vs. analysis")}</h3>
        <div className="retention-table"><table><thead><tr><th>{w("참고 ↓ / 심층 →", "Ref. ↓ / AI →")}</th>{verdicts.map(v => <th key={v}>{v}</th>)}</tr></thead>
          <tbody>{[["tp", "fn", "abstained_positive"], ["fp", "tn", "abstained_negative"], ["expected_hold_positive", "expected_hold_negative", "expected_hold_match"]]
            .map((keys, i) => <tr key={i}><th>{verdicts[i]}</th>{keys.map((key, j) => <td key={key} className={i === j ? "retention-match" : ""}>{number(matrix[key])}</td>)}</tr>)}</tbody>
        </table></div>
        <p className="muted">{w("정탐과 오탐을 비교할 수 있는 건의 정확도", "Accuracy for comparable positive and negative decisions")}{" "}
          {Number.isFinite(data.evaluation.metrics?.accuracy) ? (data.evaluation.metrics.accuracy * 100).toFixed(1) + "%" : "—"}</p>
      </div>
      <div><h3>{w("처리 시간", "Processing time")}</h3>
        <div className="retention-table"><table><thead><tr><th>{w("구간", "Stage")}</th><th>{w("평균", "Mean")}</th><th>P50</th><th>P95</th><th>P99</th></tr></thead>
          <tbody>{[["queue", w("초기 대기", "Queue")], ["processing", w("분석 처리", "Analysis")], ["ready", w("결과 준비까지", "Until ready")]].map(([key, name]) =>
            <tr key={key}><th>{name}</th>{["mean_ms","p50_ms","p95_ms","p99_ms"].map(metric => <td key={metric}>{duration(data.timings[key][metric])}</td>)}</tr>)}</tbody>
        </table></div><p className="muted">{w("완료 건 기준입니다. 백분위는 시간 구간의 상한으로 표시합니다.", "Completed analyses only. Percentiles use histogram upper bounds.")}</p></div>
    </div>
    <h3>{w("피드백", "Feedback")} ({number(data.feedback_count)})</h3>
    <div className="retention-tags">{feedbackCategories.map(([key]) => <span key={key}>{feedbackCategoryLabel(key, locale)} <b>{number(data.categories[key])}</b></span>)}</div>
    {[["severity", w("심각도", "Severity")], ["errors", w("실패 유형", "Errors")]].map(([key, label]) => Object.keys(data[key]).length > 0 &&
      <div key={key}><h3>{label}</h3><div className="retention-tags">{Object.entries(data[key]).map(([name, value]) =>
        <span key={name}>{name === "other" ? w("기타", "Other") : name} <b>{number(value)}</b></span>)}</div></div>)}
  </>;
}

export default function RetentionSettings() {
  const { locale } = useConsolePreferences();
  const w = (ko, en) => locale === "en" ? en : ko;
  const [state, setState] = useState(null), [draft, setDraft] = useState(null);
  const [busy, setBusy] = useState(false), [preview, setPreview] = useState(null);
  const [error, setError] = useState(""), [notice, setNotice] = useState(false);
  const [reload, setReload] = useState(0), [showStats, setShowStats] = useState(false);
  const cancel = useRef(null);
  const running = state?.runs[0]?.status === "running";
  const due = state?.next_due;
  useEffect(() => {
    const controller = new AbortController();
    const refresh = async () => {
      try {
        const data = await api.retention({ signal: controller.signal });
        if (!controller.signal.aborted) { setState(data); setDraft(old => old || data.policy); setError(""); }
      } catch { if (!controller.signal.aborted) setError("load"); }
    };
    refresh();
    const timer = running && setInterval(refresh, 5000);
    const checkDue = due && !running && setTimeout(() => setReload(n => n + 1),
      Math.max(30000, new Date(due).getTime() - Date.now() + 1000));
    return () => { controller.abort(); clearInterval(timer); clearTimeout(checkDue); };
  }, [reload, running, due]);
  function patch(name, value) {
    setNotice(false); setError(""); setDraft(old => ({ ...old, [name]: value }));
  }
  async function submit(token) {
    setBusy(true); setError(""); setNotice(false);
    try {
      if (draft.enabled && !token) { setPreview(await api.previewRetention(draft)); return; }
      const data = await api.saveRetention({ policy: draft, ...(token ? { confirmation: token } : {}) });
      setState(data); setDraft(data.policy); setNotice(true); setPreview(null);
    } catch (err) {
      setPreview(null);
      setError(err.status === 409 ? "changed" : "save");
    } finally { setBusy(false); }
  }
  function refresh() { setDraft(null); setState(null); setNotice(false); setError(""); setReload(n => n + 1); }
  if (!state || !draft) return error ? <div role="alert">{w("설정을 불러오지 못했습니다.", "Unable to load settings.")} <button onClick={refresh}>{w("다시 시도", "Retry")}</button></div> : <p role="status">{w("설정 조회 중", "Loading settings")}</p>;
  const changed = Object.keys(state.policy).some(k => draft[k] !== state.policy[k]);
  const invalid = draft.detail_days > draft.stats_days;
  return <div className="retention settings-workspace page-stack">
    <SettingsSummary label={w("운영 데이터", "Production data")} items={[
      { label: w("보관 중인 운영 분석", "Stored analyses"), value: number(state.stored), icon: "database", tone: "blue" },
      { label: w("자동 삭제", "Automatic deletion"), value: state.policy.enabled ? w("사용", "On") : w("사용 안 함", "Off"), icon: "settings" },
      { label: w("다음 실행", "Next run"), value: stamp(state.next_due, locale), note: "KST", icon: "clock", tone: "teal" },
    ]} />
    <form className="panel" onSubmit={e => { e.preventDefault(); submit(); }}>
      <div className="retention-heading"><h2>{w("운영 분석 보관 정책", "Production retention policy")}</h2>
        <label className="retention-toggle"><input type="checkbox" role="switch" checked={draft.enabled} disabled={busy}
          onChange={e => patch("enabled", e.target.checked)}/>{w("자동 삭제 사용", "Enable automatic deletion")}</label></div>
      <p className="muted">{w("접수 시각부터 계산합니다. 테스트와 평가 데이터셋 사본, 감사 이력은 유지됩니다.", "Measured from admission. Tests, dataset copies and audit history are kept.")}</p>
      <fieldset className="retention-fields" disabled={busy || running}>
        {[["detail_days", w("분석 상세 보관 기간", "Analysis details")], ["stats_days", w("통계 보관 기간", "Statistics")]].map(([key, label]) =>
          <label key={key}>{label}<span><input required type="number" min="1" max="3650" value={draft[key]}
            onChange={e => patch(key, e.target.value === "" ? "" : Number(e.target.value))} />{w("일", "days")}</span></label>)}
        <label>{w("매일 실행 시각 (KST)", "Daily run (KST)")}<input required type="time" value={draft.minute_kst === "" ? "" : time(draft.minute_kst)}
          onChange={e => { const [h,m] = e.target.value.split(":"); patch("minute_kst", h ? Number(h) * 60 + Number(m) : ""); }} /></label>
      </fieldset>
      {invalid && <p role="alert" className="error">{w("통계 보관 기간을 분석 상세 보관 기간 이상으로 설정하세요.", "Keep statistics at least as long as analysis details.")}</p>}
      {running && <p role="status">{w("삭제 진행 중입니다. 자동 삭제를 끄고 저장하면 현재 묶음 처리 후 중지합니다.", "Deletion is running. Turn it off and save to stop after the current batch.")}</p>}
      <div className="retention-actions">
        {notice && <span role="status">{w("설정을 저장했습니다.", "Settings saved.")}</span>}
        <button className="secondary" type="button" disabled={busy} onClick={refresh}>{w("다시 불러오기", "Reload")}</button>
        <button className="primary" disabled={busy || invalid || (running && draft.enabled) || (!draft.enabled && !changed)}>
          {draft.enabled ? w("삭제 대상 미리보기", "Preview deletion") : w("설정 저장", "Save settings")}</button>
      </div>
      {error && <p className="error" role="alert">{error === "changed" ? w("대상 또는 설정이 변경됐습니다. 다시 불러온 후 미리보기를 확인하세요.", "Data or settings changed. Reload and preview again.") : w("설정 상태를 확인할 수 없습니다. 다시 불러오세요.", "Could not confirm settings. Reload to verify.")}</p>}
    </form>
    <RetentionHistory runs={state.runs} locale={locale} />
    <button type="button" className="secondary retention-stats-button" aria-expanded={showStats} onClick={() => setShowStats(v => !v)}>
      {showStats ? w("통계 닫기", "Hide statistics") : w("삭제 후 남은 통계 보기", "View archived statistics")}</button>
    {showStats && <Archive days={state.policy.stats_days} locale={locale} />}
    <Dialog open={!!preview} title={w("자동 삭제 대상 확인", "Review automatic deletion")} onClose={() => !busy && setPreview(null)} initialFocusRef={cancel}>
      {preview && <div className="retention-confirm">
        <p>{stamp(preview.scheduled_at, locale)} KST {w("실행 예정", "scheduled")}</p>
        <p>{w("접수 기준", "Received before")} {stamp(preview.cutoff, locale)} KST {w("이전", "")}</p>
        <strong>{w(`운영 분석 ${number(preview.analyses)}건 삭제 예정`, `${number(preview.analyses)} Production analyses eligible`)}</strong>
        <p>{w(`보류 ${number(preview.blocked)}건 / 평가 데이터셋 사본 ${number(preview.copies)}개 보존`, `${number(preview.blocked)} deferred / ${number(preview.copies)} dataset copies kept`)}</p>
        <p>{w(`통계 기한이 지난 분석 ${number(preview.outside_stats)}건과 일별 통계 ${number(preview.expired_groups)}개는 통계도 남지 않습니다.`, `${number(preview.outside_stats)} analyses and ${number(preview.expired_groups)} daily groups are beyond statistics retention.`)}</p>
        <p>{w("실행 시점에 대상을 다시 확인합니다. HTTP 원문, 판정, 실행 이력, 참고 판정과 피드백 상세를 삭제하며 되돌릴 수 없습니다.", "Eligibility is checked again at run time. HTTP data, decisions, execution logs, labels and feedback details will be permanently deleted.")}</p>
        <p>{w("삭제 후 30일간 같은 연동의 이벤트 ID 재접수를 차단합니다. 저장된 DB 백업은 별도로 관리하세요.", "The same event ID from this integration is blocked for 30 days after deletion. Manage database backups separately.")}</p>
        <div className="retention-actions"><button className="secondary" ref={cancel} type="button" disabled={busy} onClick={() => setPreview(null)}>{w("닫기", "Close")}</button>
          {changed && <button className="primary" type="button" disabled={busy} onClick={() => submit(preview.confirmation)}>{w("확인하고 자동 삭제 설정", "Confirm schedule")}</button>}</div>
      </div>}
    </Dialog>
  </div>;
}
