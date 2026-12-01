import { useEffect, useRef } from "react";
import { useConsolePreferences } from "./consolePreferences.jsx";
import { PARSER_AUTO_REGROUP_LIMITS } from "./parserAuthoringProgress.js";

export default function ParserModelSetup({ kind, profiles, profileId, onProfileChange, consent, onConsentChange,
  autoRegroup, onAutoRegroupChange, useCodeFirst, groupCount = 0, busy, disabled, onSubmit, onCancel }) {
  const { locale } = useConsolePreferences(), w = (ko, en) => locale === "en" ? en : ko;
  const heading = useRef(null), discovering = kind === "discover";
  useEffect(() => { heading.current?.focus({ preventScroll: true }); }, [kind]);
  return <section className="pw-model-setup" aria-label={w("실행 설정", "Run settings")}>
    <div className="pw-inline-heading"><div><h3 ref={heading} tabIndex={-1}>{discovering ? w("로그 묶기", "Group logs") : w("파서 만들기", "Create parser")}</h3>
      <p>{useCodeFirst && !discovering
        ? w("먼저 코드로 처리합니다. 처리하지 못한 그룹의 생성용 원문과 Cookie 전체를 선택한 내부 모델로 보냅니다.", "Code runs first. All authoring inputs and cookies in unsupported groups are sent to the selected internal model.")
        : discovering ? w("생성용 원문과 Cookie를 선택한 내부 모델로 보내 비슷한 로그를 묶습니다.", "Authoring inputs and cookies are sent to the selected internal model to group similar logs.")
          : w("생성용 원문과 Cookie를 선택한 내부 모델로 보내 파서 초안을 만듭니다.", "Authoring inputs and cookies are sent to the selected internal model to draft a parser.")}</p></div>
      <button type="button" className="text-button" disabled={busy} onClick={onCancel}>{w("취소", "Cancel")}</button></div>
    <div className="pw-model-setup-fields"><label>{w("내부 모델", "Internal model")}<select value={profileId} disabled={busy} onChange={event => onProfileChange(event.target.value)}>
      <option value="">{w("모델 선택", "Select model")}</option>{profiles.map(profile => <option key={profile.id} value={profile.id}>{profile.name}</option>)}
    </select></label>
      <div className="pw-model-consent"><label className="checkbox-row"><input type="checkbox" checked={consent} disabled={busy || !profileId} onChange={event => onConsentChange(event.target.checked)} />
        {w("이 내부 모델로 원문을 보내는 것을 확인했습니다.", "I confirm sending raw input to this internal model.")}</label>
        <small>{w("별도 검증용 로그와 참고 판정은 보내지 않습니다. 모델을 사용하면 GPU와 처리 시간이 소요됩니다.", "Held-out logs and reference verdicts are excluded. Model calls use GPU resources and processing time.")}</small></div>
      <button type="button" className="primary" disabled={busy || disabled || !consent || !profiles.some(profile => profile.id === profileId)} onClick={onSubmit}>{busy ? w("접수 중…", "Submitting…") : discovering ? w("로그 묶기", "Group logs") : w("파서 만들기", "Create parser")}</button>
    </div>
    {useCodeFirst && !discovering && groupCount > 0 && <small className="pw-model-total-limit">{w(`이번 작업: ${groupCount}개 그룹 / 전체 모델 호출 최대 ${groupCount + 2 + (autoRegroup ? PARSER_AUTO_REGROUP_LIMITS.additionalCalls : 0)}회. 코드로 처리한 그룹에는 모델을 호출하지 않을 수 있습니다.`, `This job: ${groupCount} groups / at most ${groupCount + 2 + (autoRegroup ? PARSER_AUTO_REGROUP_LIMITS.additionalCalls : 0)} model calls. Groups handled by code may need no model call.`)}</small>}
    {useCodeFirst && !discovering && <details className="pw-inline-details pw-model-options"><summary>{autoRegroup
      ? w(`자동 보완 켜짐 / 추가 호출 최대 ${PARSER_AUTO_REGROUP_LIMITS.additionalCalls}회`, `Automatic repair on / up to ${PARSER_AUTO_REGROUP_LIMITS.additionalCalls} extra calls`)
      : w("자동 보완 꺼짐 / 추가 분리 호출 없음", "Automatic repair off / no extra regrouping calls")}</summary>
      <label className="checkbox-row"><input type="checkbox" checked={autoRegroup} disabled={busy} onChange={event => onAutoRegroupChange(event.target.checked)} />{w("실패한 로그 자동 분리 후 다시 생성", "Automatically regroup failed logs and generate again")}</label>
      <p>{w(`실패한 로그를 벤더별로 모아 최대 ${PARSER_AUTO_REGROUP_LIMITS.rounds}회 다시 묶습니다. 회차마다 새 그룹은 최대 ${PARSER_AUTO_REGROUP_LIMITS.newGroups}개이며 추가 모델 호출은 전체 최대 ${PARSER_AUTO_REGROUP_LIMITS.additionalCalls}회입니다. 성공한 파서는 보존하고 수집 방식 확인과 운영 승인은 자동으로 처리하지 않습니다.`, `Regroup failed logs by vendor for up to ${PARSER_AUTO_REGROUP_LIMITS.rounds} rounds, with at most ${PARSER_AUTO_REGROUP_LIMITS.newGroups} new groups per round and ${PARSER_AUTO_REGROUP_LIMITS.additionalCalls} extra model calls overall. Successful parsers are preserved. Collection review and Production approval remain manual.`)}</p>
    </details>}
  </section>;
}
