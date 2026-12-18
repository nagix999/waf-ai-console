import { useMemo, useState } from "react";
import ParserSourceViewer from "./ParserSourceViewer.jsx";
import { requestSections } from "./parserSourceViewer.js";

export default function ParserRequestSource({ data, highlights, jump, w }) {
  const [choice, setChoice] = useState(null);
  const raw = data.raw_payload;
  const sections = useMemo(() => requestSections(data), [data]);
  const tab = choice?.jump === jump && sections?.request ? choice.tab : "all";
  const split = Boolean(sections?.request);
  const labels = {
    all: w("전체 원문", "Full log"),
    request: w("HTTP 요청", "HTTP request"),
    metadata: w("장비 정보", "Device metadata"),
  };
  return <div className="parser-request-source">
    {split && <div className="parser-request-split">
      <div role="group" aria-label={w("원문 표시 범위", "Source view")}>
        {Object.entries(labels).map(([name, label]) => <button type="button" key={name}
          aria-pressed={tab === name} onClick={() => setChoice({ tab: name, jump })}>
          {label}{name !== "all" && <small>{sections[name].length.toLocaleString()}{w("자", " chars")}</small>}
        </button>)}
      </div>
      <small>{w(`HTTP v7은 ${(sections.start + 1).toLocaleString()}번째 문자부터 요청으로 읽습니다. 앞의 장비 정보는 분석에서 제외합니다.`,
        `HTTP v7 reads the request from character ${(sections.start + 1).toLocaleString()}. Preceding device metadata is excluded from analysis.`)}</small>
    </div>}
    {sections?.status === "ambiguous" && <p className="parser-code-empty">{w("요청 시작 줄이 여러 개여서 원문을 분리하지 않았습니다.", "Multiple request lines found. The log was kept intact.")}</p>}
    {sections?.status === "metadata_only" && <p className="parser-code-empty">{w("장비 정보만 있습니다. HTTP 요청은 확인되지 않았습니다.", "Device metadata only. No HTTP request was found.")}</p>}
    <ParserSourceViewer value={tab === "all" ? raw : sections[tab].text}
      label={tab === "all" ? w("비교한 로그 원문", "Original log") : labels[tab]}
      highlighted={tab === "all" ? highlights : []}
      excluded={split && tab === "all" ? [{ start: 0, end: sections.start }] : []}
      jumpKey={jump} resetKey={tab} searchable />
  </div>;
}
