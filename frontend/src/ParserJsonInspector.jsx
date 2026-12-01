import { useMemo } from "react";
import TextInspector from "./TextInspector.jsx";
import { useConsolePreferences } from "./consolePreferences.jsx";
import { recordText } from "./inspection.js";
import "./parserJsonInspector.css";

// Presentation only. Serialized history is passed through exactly; objects
// already decoded by the API are explicitly identified as a JSON rendering.
// Payload source highlighting remains in ParserSourceViewer.
export default function ParserJsonInspector({ value, label, empty }) {
  const { locale } = useConsolePreferences(), english = locale === "en";
  const object = value !== null && typeof value === "object";
  const text = useMemo(() => {
    if (!object) return value;
    try { return JSON.stringify(value); }
    catch { return recordText(value); }
  }, [value, object]);
  return <div className="parser-json-inspector"><TextInspector jsonText value={text} label={label}
    empty={empty} sourceNotice={object ? english
      ? "This JSON represents the returned data. Copy copies this JSON."
      : "전달받은 데이터를 JSON으로 표시합니다. 전체 복사는 이 JSON을 복사합니다." : undefined} /></div>;
}
