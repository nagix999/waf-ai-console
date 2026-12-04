import { useState } from "react";
import { useConsolePreferences } from "./consolePreferences.jsx";
import LegacyParserManagement from "./LegacyParserManagement.jsx";
import NavigationAction from "./NavigationAction.jsx";
import ParserCodeBench from "./ParserCodeBench.jsx";
import ParserWorkbench from "./ParserWorkbench.jsx";

const workbenchList = { view: "list" };

export default function ParserManagement({ route: controlledRoute, onNavigate, onInlineEditingChange }) {
  const { locale } = useConsolePreferences();
  const [localRoute, setLocalRoute] = useState(workbenchList);
  const route = controlledRoute || localRoute;
  const navigate = onNavigate || setLocalRoute;

  if (route.view === "list") return <ParserCodeBench onReview={() => navigate({ view: "legacy" })} />;
  if (route.view === "legacy") return <div className="page-stack">
    <div><NavigationAction onClick={() => navigate(workbenchList)}>{locale === "en" ? "Parser comparison" : "파서 비교로 돌아가기"}</NavigationAction></div>
    <LegacyParserManagement codeOnly />
  </div>;
  return <ParserWorkbench route={route.view === "workbench" ? workbenchList : route.view === "legacy_archived" ? { view: "legacy" } : route}
    onNavigate={value => navigate(value.view === "list" ? { view: "workbench" } : value.view === "legacy" ? { view: "legacy_archived" } : value)}
    onInlineEditingChange={onInlineEditingChange} />;
}

export { ParserRetentionNotice, ParserVersionFacts, ParserJobResult } from "./LegacyParserManagement.jsx";
