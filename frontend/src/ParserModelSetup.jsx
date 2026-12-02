import { useEffect, useRef } from "react";
import { useConsolePreferences } from "./consolePreferences.jsx";
import { PARSER_AUTO_REGROUP_LIMITS } from "./parserAuthoringProgress.js";
import "./parserLogGroups.css";

export default function ParserModelSetup({ kind, profiles, profileId, onProfileChange, consent, onConsentChange,
  autoRegroup, onAutoRegroupChange, useCodeFirst, groupCount = 0, busy, disabled, onSubmit, onCancel }) {
  const { locale } = useConsolePreferences(), w = (ko, en) => locale === "en" ? en : ko;
  const heading = useRef(null);
  const discovering = kind === "discover";
  const localFirst = !discovering && useCodeFirst;
  const ready = !busy && !disabled && consent && profiles.some(profile => profile.id === profileId);
  const limit = groupCount + 2 + (autoRegroup ? PARSER_AUTO_REGROUP_LIMITS.additionalCalls : 0);
  useEffect(() => { heading.current?.focus({ preventScroll: true }); }, [kind]);
  return <form className="pws-model pws-panel" aria-label={w("실행 설정", "Run settings")}
    onSubmit={event => { event.preventDefault(); if (ready) onSubmit(); }}>
    <div className="pws-model-heading">
      <h3 ref={heading} tabIndex={-1}>{discovering ? w("로그 분류", "Group logs") : w("파서 생성", "Create parsers")}</h3>
      <button type="button" className="text-button" disabled={busy} onClick={onCancel}>{w("취소", "Cancel")}</button>
    </div>
    <p>{localFirst
      ? w("코드로 먼저 로그를 처리합니다. 규칙이 필요한 그룹의 원문과 Cookie는 선택한 내부 모델에 전송합니다.", "Code handles logs first. Raw logs and cookies for groups needing a rule go to the selected internal model.")
      : discovering
        ? w("생성용 로그 원문과 Cookie를 선택한 내부 모델에 보내 비슷한 로그를 묶습니다.", "Send raw authoring logs and cookies to the selected internal model to group similar logs.")
        : w("생성용 로그 원문과 Cookie를 선택한 내부 모델에 보내 파서 초안을 만듭니다.", "Send raw authoring logs and cookies to the selected internal model to draft parsers.")}</p>
    <div className="pws-model-row">
      <label className="pws-model-profile">{w("내부 모델", "Internal model")}
        <select value={profileId} disabled={busy || disabled} onChange={event => onProfileChange(event.target.value)}>
          <option value="">{w("모델 선택", "Select a model")}</option>
          {profiles.map(profile => <option key={profile.id} value={profile.id}>{profile.name}</option>)}
        </select>
      </label>
      <label className="pws-model-consent">
        <input type="checkbox" checked={consent} disabled={busy || disabled || !profiles.some(profile => profile.id === profileId)}
          onChange={event => onConsentChange(event.target.checked)} />
        <span>{w("이 내부 모델로 원문을 보내는 것을 확인했습니다.", "I confirm sending raw logs to this internal model.")}</span>
      </label>
      <button type="submit" className="primary" disabled={!ready}>{busy ? w("접수 중…", "Submitting…")
        : discovering ? w("분류 시작", "Start grouping") : w("생성 시작", "Start generation")}</button>
    </div>
    {!profiles.length && <p className="pws-model-missing" role="status">{w("먼저 검증된 내부 vLLM 프로필을 등록하세요.", "Register a validated internal vLLM profile to continue.")}</p>}
    {localFirst && <details className="pws-model-options">
      <summary>{w("실패 로그 자동 보완", "Automatic regrouping")} <span>{autoRegroup ? w("켜짐", "On") : w("꺼짐", "Off")}</span></summary>
      <label className="pws-model-consent"><input type="checkbox" checked={autoRegroup} disabled={busy || disabled}
        onChange={event => onAutoRegroupChange(event.target.checked)} />
        {w("처리하지 못한 로그를 다시 묶어 파서 생성", "Regroup unprocessed logs and create parsers")}</label>
      <p>{w(`벤더별로 최대 ${PARSER_AUTO_REGROUP_LIMITS.rounds}번 다시 묶습니다. 성공한 그룹은 보존합니다.`,
        `Regroup logs by vendor up to ${PARSER_AUTO_REGROUP_LIMITS.rounds} times. Successful groups are kept.`)}
        {groupCount > 0 && w(` 이번 작업의 모델 호출은 최대 ${limit}회입니다.`, ` This job allows up to ${limit} model calls.`)}</p>
    </details>}
    <small>{w("검증용 로그와 참고 판정은 모델에 보내지 않습니다.", "Held-out logs and reference verdicts are excluded from model input.")}</small>
  </form>;
}
