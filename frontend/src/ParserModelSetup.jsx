import { useEffect, useRef } from "react";
import { useConsolePreferences } from "./consolePreferences.jsx";
import { PARSER_AUTO_REGROUP_LIMITS } from "./parserAuthoringProgress.js";
import "./parserLogGroups.css";

export default function ParserModelSetup({ kind, profiles, profileId, onProfileChange,
  autoRegroup, onAutoRegroupChange, useCodeFirst, groupCount = 0, busy, disabled, onSubmit, onCancel }) {
  const { locale } = useConsolePreferences(), w = (ko, en) => locale === "en" ? en : ko;
  const heading = useRef(null);
  const settings = kind === "settings";
  const discovering = kind === "discover";
  const localFirst = !discovering && useCodeFirst;
  const ready = !busy && !disabled && profiles.some(profile => profile.id === profileId);
  const limit = groupCount + 2 + (autoRegroup ? PARSER_AUTO_REGROUP_LIMITS.additionalCalls : 0);
  const title = settings ? w("모델 설정", "Model settings") : discovering ? w("로그 분류", "Group logs") : w("파서 생성", "Create parsers");
  const submitLabel = settings ? w("모델 선택 저장", "Save model selection") : discovering ? w("분류 시작", "Start grouping") : w("생성 시작", "Start generation");
  useEffect(() => { heading.current?.focus({ preventScroll: true }); }, [kind]);
  return <form className="pws-model pws-panel" aria-label={settings ? title : w("실행 설정", "Run settings")}
    onSubmit={event => { event.preventDefault(); if (ready) onSubmit(); }}>
    <div className="pws-model-heading">
      <h3 ref={heading} tabIndex={-1}>{title}</h3>
      <button type="button" className="text-button" disabled={busy} onClick={onCancel}>{w("취소", "Cancel")}</button>
    </div>
    <p>{settings
      ? w("다음 로그 분류와 파서 생성에 이 모델을 사용합니다. 실행하면 모델 처리에 필요한 원문과 Cookie를 내부 vLLM으로 보냅니다.", "Grouping and parser generation use this model on the next run. Starting a run sends the raw logs and cookies that the internal vLLM needs.")
      : discovering && useCodeFirst
      ? w("비슷한 구조의 로그를 코드로 먼저 묶습니다. 구분이 어려운 로그의 원문과 Cookie만 선택한 내부 vLLM으로 보냅니다.", "Code groups logs that share a structure. Only raw logs and cookies from harder cases go to the selected internal vLLM.")
      : localFirst
      ? w("코드로 먼저 로그를 처리합니다. 모델 처리가 필요한 그룹의 원문과 Cookie는 선택한 내부 vLLM으로 보냅니다.", "Code handles logs first. If a group needs the model, its raw logs and cookies go to the selected internal vLLM.")
      : discovering
        ? w("분류를 시작하면 생성용 로그 원문과 Cookie를 선택한 내부 vLLM으로 보냅니다.", "Starting grouping sends raw authoring logs and cookies to the selected internal vLLM.")
        : w("생성을 시작하면 생성용 로그 원문과 Cookie를 선택한 내부 vLLM으로 보내 파서 초안을 만듭니다.", "Starting generation sends raw authoring logs and cookies to the selected internal vLLM to draft parsers.")}</p>
    <div className="pws-model-row">
      <label className="pws-model-profile">{w("내부 모델", "Internal model")}
        <select value={profileId} disabled={busy || disabled} onChange={event => onProfileChange(event.target.value)}>
          <option value="">{w("모델 선택", "Select a model")}</option>
          {profiles.map(profile => <option key={profile.id} value={profile.id}>{profile.name}</option>)}
        </select>
      </label>
      <button type="submit" className="primary" disabled={!ready}>{busy ? w("접수 중…", "Submitting…") : submitLabel}</button>
    </div>
    {!profiles.length && <p className="pws-model-missing" role="status">{w("먼저 검증된 내부 vLLM 프로필을 등록하세요.", "Register a validated internal vLLM profile to continue.")}</p>}
    {localFirst && <details className="pws-model-options">
      <summary>{w("실패 로그 자동 보완", "Automatic regrouping")} <span>{autoRegroup ? w("켜짐", "On") : w("꺼짐", "Off")}</span></summary>
      <label className="pws-model-option"><input type="checkbox" checked={autoRegroup} disabled={busy || disabled}
        onChange={event => onAutoRegroupChange(event.target.checked)} />
        {w("처리하지 못한 로그를 다시 묶어 파서 생성", "Regroup unprocessed logs and create parsers")}</label>
      <p>{w(`벤더별로 최대 ${PARSER_AUTO_REGROUP_LIMITS.rounds}번 다시 묶습니다. 성공한 그룹은 보존합니다.`,
        `Regroup logs by vendor up to ${PARSER_AUTO_REGROUP_LIMITS.rounds} times. Successful groups are kept.`)}
        {groupCount > 0 && w(` 이번 작업의 모델 호출은 최대 ${limit}회입니다.`, ` This job allows up to ${limit} model calls.`)}</p>
    </details>}
    <small>{w("검증용 로그와 참고 판정은 모델에 보내지 않습니다.", "Held-out logs and reference verdicts are excluded from model input.")}</small>
  </form>;
}
