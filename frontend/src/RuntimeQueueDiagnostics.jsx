import { durationText, performanceNumber } from "./testPerformance.js";
import { runtimeQueueDiagnostics, runtimeQueueDispatch, runtimeScopeLabel } from "./runtimeQueueDiagnostics.js";
import "./runtimeQueueDiagnostics.css";

function QueueDispatch({ data, words: w }) {
  if (!data) return null;
  const observedLimit = row => row.observedLimitMin === null ? "—" : row.observedLimitMin === row.observedLimitMax
    ? performanceNumber(row.observedLimitMin) : `${performanceNumber(row.observedLimitMin)}–${performanceNumber(row.observedLimitMax)}`;
  const claimTime = value => value === null ? "—" : value < 1000 ? `${performanceNumber(value)} ms` : durationText(value, w);
  const phaseLabels = [["connection", w("DB 연결", "DB connection")], ["ready_check", w("대기 확인", "Queue ready check")],
    ["configuration", w("한도 확인/잠금", "Capacity / write lock")], ["assignment", w("배정과 저장", "Assignment / commit")]];
  const reportNote = data.workersReporting === 0
    ? w("최근 워커 보고가 없습니다. 설정 한도만 표시합니다.", "No recent worker reports. Only configured limits are shown.")
    : data.workersReporting === null
      ? w("워커 보고 수가 제공되지 않았습니다.", "The reporting worker count is unavailable.")
      : data.freshnessSeconds === null
        ? w(`최근 보고한 워커 ${performanceNumber(data.workersReporting)}개 기준입니다.`, `Based on ${performanceNumber(data.workersReporting)} recently reporting workers.`)
        : w(`최근 ${data.freshnessSeconds}초 안에 보고한 워커 ${performanceNumber(data.workersReporting)}개 기준입니다.`, `Based on ${performanceNumber(data.workersReporting)} workers reporting within the last ${data.freshnessSeconds} seconds.`);
  const coverage = data.workersActive === null ? null : data.workersReporting === null
    ? w(`최근 동작 확인 워커 ${performanceNumber(data.workersActive)}개 / 정보 보고 수 미제공`, `${performanceNumber(data.workersActive)} recently active workers / reporting count unavailable`)
    : w(`최근 동작 확인 워커 ${performanceNumber(data.workersActive)}개 / 정보 보고 ${performanceNumber(data.workersReporting)}개`, `${performanceNumber(data.workersActive)} recently active workers / ${performanceNumber(data.workersReporting)} reporting`);
  return <section className="runtime-dispatch" aria-label={w("작업 가져오기", "Analysis starts and claims")}>
    <header><h3>{w("작업 가져오기", "Analysis starts and claims")}</h3>{coverage && <p className="runtime-dispatch-coverage">{coverage}</p>}<p>{reportNote} {w("모든 API 키와 웹에서 접수된 분석을 용도별로 합산합니다. 접수 기간 필터는 적용하지 않습니다.", "Totals include all API keys and web submissions per purpose. The admission-window filter does not apply.")}</p></header>
    {data.rows.length ? <div className="runtime-dispatch-purposes">{data.rows.map(row => <section className="runtime-dispatch-purpose" key={row.purpose} aria-label={w(`${row.purpose === "test" ? "Test" : "Production"} 작업 가져오기`, `${row.purpose === "test" ? "Test" : "Production"} claims`)}>
      <h4>{row.purpose === "test" ? "Test" : "Production"}</h4>
      <dl className="runtime-dispatch-metrics">
        <div data-dispatch-metric="configured-limit"><dt>{w("설정한 분석 한도", "Configured analysis limit")}</dt><dd>{performanceNumber(row.configuredLimit)}</dd></div>
        <div data-dispatch-metric="observed-limit"><dt>{w("워커가 확인한 한도", "Worker-observed limit")}</dt><dd>{observedLimit(row)}</dd><small>{w("보고한 최솟값과 최댓값", "Minimum and maximum reported")}</small></div>
        <div data-dispatch-metric="starts"><dt>{w("분당 새 분석 시작", "New analysis starts / min")}</dt><dd>{row.startedPerMinute === null ? "—" : w(`${row.startedPerMinute.toFixed(2)}건/분`, `${row.startedPerMinute.toFixed(2)} / min`)}</dd><small>{row.started === null ? w("시작 횟수 미기록", "Start count unavailable") : w(`최근 관측 구간 ${performanceNumber(row.started)}건`, `${performanceNumber(row.started)} starts in recent observation intervals`)}</small></div>
        <div data-dispatch-metric="claim-attempts"><dt>{w("가져오기 시도", "Claim attempts")}</dt><dd>{performanceNumber(row.claimAttempts)}</dd></div>
        <div data-dispatch-metric="claim-time"><dt>{w("가져오기 시간", "Claim duration")}</dt><dd className="runtime-dispatch-duration"><span><small>{w("평균", "Mean")}</small>{claimTime(row.claimMeanMs)}</span><span><small>{w("최대", "Maximum")}</small>{claimTime(row.claimMaxMs)}</span>
          {row.claimPhaseMeanMs && <details className="runtime-dispatch-claim-phases"><summary aria-label={w(`${row.purpose === "test" ? "Test" : "Production"} 작업 가져오기 단계별 평균 시간`, `${row.purpose === "test" ? "Test" : "Production"} mean claim duration by phase`)}>{w("단계별 평균", "Phase means")}</summary>
            <dl>{phaseLabels.map(([key, label]) => <div key={key} data-claim-phase={key}><dt>{label}</dt><dd>{claimTime(row.claimPhaseMeanMs[key])}</dd></div>)}</dl>
          </details>}
        </dd></div>
        <div data-dispatch-metric="lock-retries"><dt>{w("SQLite 잠금 재시도", "SQLite lock retries")}</dt><dd>{performanceNumber(row.sqliteLockRetries)}</dd></div>
      </dl>
    </section>)}</div> : <p className="v5-context">{w("용도별 작업 가져오기 정보가 제공되지 않았습니다.", "Per-purpose claim observations are unavailable.")}</p>}
    <p className="v5-context">{w("시작은 워커가 처음 맡은 분석입니다. 다시 맡은 작업과 LLM 호출은 제외합니다. 분당 값은 워커별 짧은 최근 관측 구간을 기준으로 합니다.", "Starts count first dispatches, excluding reclaims and LLM calls. Per-minute rates use each worker's short recent observation interval.")}</p>
    <p className="v5-context">{w("가져오기 1회에서 같은 용도의 분석을 최대 4건 배정합니다. 시도 횟수와 시간은 이 DB 처리 단위 기준입니다.", "One claim transaction can assign up to 4 analyses of the same purpose. Attempt counts and durations use this transaction unit.")}</p>
    <p className="v5-context">{w("가져오기 시간에는 대기 작업 확인 후 가져오지 못한 시도와 SQLite 잠금 시간 초과도 포함합니다. 미기록 값은 —로 표시합니다.", "Claim durations include attempts that found no assignable job after checking queued work, and SQLite lock timeouts. Unrecorded values appear as —.")}</p>
    {data.rows.some(row => row.claimPhaseMeanMs) && <p className="v5-context">{w("한도 확인은 SQLite 쓰기 잠금 대기를 포함합니다. 배정과 저장은 작업 지정, 이전 시도 정리와 DB 반영/취소까지 포함합니다.", "Capacity checks include waiting for the SQLite write lock. Assignment includes selecting jobs, closing abandoned attempts, and DB commit or rollback.")}</p>}
  </section>;
}

export default function RuntimeQueueDiagnostics({ summary, purpose = "all", words: w = ko => ko }) {
  if (!summary) return null;
  const data = runtimeQueueDiagnostics(summary);
  const dispatch = runtimeQueueDispatch(summary, purpose);
  const scope = runtimeScopeLabel(summary, purpose, w);
  const interval = data.windowSeconds === null ? null : data.windowSeconds % 60 === 0
    ? w(`${data.windowSeconds / 60}분`, `${data.windowSeconds / 60} min`)
    : w(`${data.windowSeconds}초`, `${data.windowSeconds} s`);
  const items = [
    { key: "oldest", label: w("가장 오래된 대기", "Oldest waiting request"), value: data.pending === 0 ? w("대기 없음", "No queued requests") : durationText(data.oldestPendingAgeMs, w), note: w("가장 오래 기다린 요청의 접수 후 경과", "Time since the oldest queued request was accepted") },
    { key: "throughput", label: w("분당 분석 완료", "Analysis completions / min"), value: data.perMinute === null ? "—" : w(`${data.perMinute.toFixed(2)}건/분`, `${data.perMinute.toFixed(2)} / min`), note: interval ? w(`최근 ${interval}간 ${performanceNumber(data.completed)}건 완료`, `${performanceNumber(data.completed)} completed in the last ${interval}`) : w("집계 구간 미제공", "Window not supplied") },
    { key: "valid", label: w("유효한 작업권", "Valid leases"), value: performanceNumber(data.validLease), note: w("작업권 기한 안에 있는 요청", "Processing within the lease deadline") },
    { key: "expired", label: w("만료된 작업권", "Expired leases"), value: performanceNumber(data.expiredLease), note: w("작업권 기한이 지난 요청", "Processing beyond the lease deadline") },
    { key: "unrecorded", label: w("작업권 기한 미기록", "Unrecorded lease deadlines"), value: performanceNumber(data.unrecordedLease), note: w("처리 중인 요청에 만료 시각 기록 없음", "Processing without a recorded expiry") },
  ];
  return <section className="v5-section runtime-queue-diagnostics" aria-label={w("큐 진단", "Queue diagnostics")}>
    <header className="v5-section-head"><div><h2>{w("큐 진단", "Queue diagnostics")}</h2><p>{w(`${scope} 기준입니다. 큐는 접수 기간과 무관한 현재 상태이며 완료 속도는 아래 최근 구간을 사용합니다.`, `Scoped to ${scope}. Queue observations include all admission dates; completion rate uses the recent interval below.`)}</p></div></header>
    {data.available ? <>
      <dl className="v5-metric-strip runtime-queue-metrics">{items.map(item => <div key={item.key} data-queue-metric={item.key}><dt>{item.label}</dt><dd>{item.value}</dd><small>{item.note}</small></div>)}</dl>
      <p className="v5-context">{w("분당 분석 완료는 분석이 끝난 시각으로 집계하며 판정 보류도 포함합니다. 근거 정리를 포함한 결과 준비 시간은 아래에서 확인할 수 있습니다.", "Analysis completions use the analysis end time and include inconclusive verdicts. Result readiness including evidence organization is shown below.")}</p>
      <p className="v5-context">{w("작업권은 워커가 해당 요청을 처리할 수 있는 기한입니다. 모델 호출을 기다리는 요청도 작업권을 가질 수 있습니다.", "A lease is the deadline for a worker to process a request. Work waiting for a model slot can also hold a lease.")}</p>
    </> : <p className="v5-context">{w("큐 진단 정보가 미제공 상태입니다.", "Queue diagnostics are unavailable.")}</p>}
    <QueueDispatch data={dispatch} words={w} />
  </section>;
}
