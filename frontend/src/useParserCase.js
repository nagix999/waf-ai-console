import { useEffect, useState } from "react";
import { useConsolePreferences } from "./consolePreferences.jsx";
import { parserWorkbenchError } from "./parserWorkbench.js";

export function useParserCase(session, currentCase, readCase) {
  const { locale } = useConsolePreferences();
  const [loaded, setLoaded] = useState(null);
  const [retryCount, setRetryCount] = useState(0);
  const workbenchId = session?.id;
  const revision = session?.revision;
  const caseId = currentCase?.case_id;
  const hidden = currentCase?.heldout_hidden || currentCase?.role === "holdout" && !session?.rules_locked;
  const hasOriginal = typeof currentCase?.raw_payload === "string";
  const needsOriginal = Boolean(readCase && workbenchId && caseId && !hidden && !hasOriginal);
  const key = needsOriginal ? `${workbenchId}:${revision}:${caseId}:${retryCount}` : null;

  useEffect(() => {
    if (!key) {
      setLoaded(null);
      return;
    }
    const controller = new AbortController();
    readCase({ workbenchId, caseId, revision, signal: controller.signal }).then(value => {
      if (controller.signal.aborted) return;
      if (value.revision !== revision || value.case?.case_id !== caseId) throw new Error("parser_workbench_revision_conflict");
      setLoaded({ key, item: value.case, expectation: value.expectation });
    }).catch(error => {
      if (!controller.signal.aborted) setLoaded({ key, error });
    });
    return () => controller.abort();
  }, [key, workbenchId, caseId, revision, readCase]);

  const current = key && loaded?.key === key ? loaded : null;
  return {
    item: current?.item || currentCase,
    expectation: current?.expectation,
    loading: needsOriginal && !current,
    error: current?.error ? parserWorkbenchError(current.error, locale === "en") : "",
    retry: () => setRetryCount(count => count + 1),
  };
}
