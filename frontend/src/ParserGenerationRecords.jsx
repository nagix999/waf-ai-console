import { useConsolePreferences } from "./consolePreferences.jsx";
import ParserJsonInspector from "./ParserJsonInspector.jsx";
import { parserGenerationRecords, parserGenerationRecordText } from "./parserGenerationRecords.js";

export default function ParserGenerationRecords({ session, groupId, proposal, details, label }) {
  const { locale } = useConsolePreferences(), english = locale === "en", w = (ko, en) => english ? en : ko;
  const view = parserGenerationRecords(session, groupId, proposal), text = parserGenerationRecordText(view, english);
  return <>
    <p className="pw-inline-note"><strong>{w("표시된 초안", "Displayed draft")}</strong>: {text.draft}<br />
      <strong>{w("마지막 로그 검사에 사용한 규칙", "Rule used for the last log check")}</strong>: {text.inspected}<br />
      <strong>{w("최신 생성 시도", "Latest generation attempt")}</strong>: {text.latest}
      {text.notInspected && <><br />{text.notInspected}</>}
    </p>
    <p className="pw-inline-note">{w(`이전 시도 ${view.previousCount}개와 교정/복구 계획은 별도 이력입니다. 이전 오류가 남아 있어도 현재 실패를 뜻하지 않습니다.`, `${view.previousCount} earlier attempts and repair/recovery plans are historical records. Retained earlier errors do not describe the current failure.`)}
      {view.hasModelOriginal && <><br />{w("model_proposal은 모델이 반환한 규칙, proposal은 서버가 검사 대상으로 삼은 규칙입니다. 서버가 보존한 필드는 server_preserved_fields에 남습니다.", "model_proposal is the rule returned by the model; proposal is the rule submitted to server checks. server_preserved_fields identifies fields retained by the server.")}</>}
    </p>
    <ParserJsonInspector value={{ ...view.technical, ...details }} label={label} />
  </>;
}
