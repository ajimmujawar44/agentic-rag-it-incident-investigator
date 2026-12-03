import { useCallback, useEffect, useState } from "react";
import {
  cacheInvestigationReport,
  getCachedInvestigationReport,
} from "../services/investigationReportCache.js";
import {
  getErrorMessage,
  getInvestigationReport,
} from "../services/api.js";

export function useInvestigation(investigationId, initialReport, initialRequestId = null) {
  const [result, setResult] = useState(() => initialReport
    ? { report: initialReport, requestId: initialRequestId }
    : getCachedInvestigationReport(investigationId));
  const investigation = result?.report || null;
  const requestId = initialRequestId || result?.requestId || null;
  const [error, setError] = useState("");
  const [cacheWarning, setCacheWarning] = useState(null);
  const [loading, setLoading] = useState(() => !result);
  const [lastUpdated, setLastUpdated] = useState(() => result ? new Date() : null);

  useEffect(() => {
    let active = true;
    async function restore() {
      if (initialReport) {
        let warning = null;
        try {
          cacheInvestigationReport(
            investigationId,
            initialReport,
            initialRequestId,
          );
        } catch (storageError) {
          console.error("Could not cache the investigation report.", storageError);
          warning = "This report may not be available after refreshing this tab.";
        }
        if (active) {
          setResult({ report: initialReport, requestId: initialRequestId });
          setError("");
          setCacheWarning(warning);
          setLoading(false);
          setLastUpdated(new Date());
        }
        return;
      }

      const cached = getCachedInvestigationReport(investigationId);
      if (cached) {
        if (active) {
          setResult(cached);
          setError("");
          setCacheWarning(null);
          setLoading(false);
          setLastUpdated(new Date());
        }
        return;
      }

      setLoading(true);
      setError("");
      try {
        const report = await getInvestigationReport(investigationId);
        if (!active) return;
        setResult({ report, requestId: null });
        setCacheWarning(null);
        setLastUpdated(new Date());
        try {
          cacheInvestigationReport(investigationId, report, null);
        } catch (storageError) {
          console.error("Could not cache the investigation report.", storageError);
          setCacheWarning("This report may not be available after refreshing this tab.");
        }
      } catch (restoreError) {
        if (active) {
          setResult(null);
          setError(getErrorMessage(restoreError));
          setLastUpdated(null);
        }
      } finally {
        if (active) setLoading(false);
      }
    }

    restore();
    return () => { active = false; };
  }, [investigationId, initialReport, initialRequestId]);

  const refresh = useCallback(() => {
    if (!investigation) {
      setError("This backend does not expose a GET investigation endpoint. Submit a new incident to create a report.");
      return;
    }
    setLastUpdated(new Date());
  }, [investigation]);

  return {
    investigation,
    loading,
    error,
    cacheWarning,
    lastUpdated,
    requestId,
    refresh,
  };
}
