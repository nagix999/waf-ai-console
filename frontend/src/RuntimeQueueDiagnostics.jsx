import { durationText, performanceNumber } from "./testPerformance.js";
import { runtimeQueueDiagnostics, runtimeScopeLabel } from "./runtimeQueueDiagnostics.js";
import "./runtimeQueueDiagnostics.css";

export default function RuntimeQueueDiagnostics({ summary, purpose = "all", words: w = ko => ko }) {
  if (!summary) return null;
  const data = runtimeQueueDiagnostics(summary);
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
  </section>;
}
