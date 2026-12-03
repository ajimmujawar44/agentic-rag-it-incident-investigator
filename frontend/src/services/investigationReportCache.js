const STORAGE_PREFIX = "sentinel-investigation-report:";

function storageKey(reportId) {
  return `${STORAGE_PREFIX}${encodeURIComponent(reportId)}`;
}

export function cacheInvestigationReport(reportId, report, requestId) {
  window.sessionStorage.setItem(
    storageKey(reportId),
    JSON.stringify({ investigation_id: reportId, report, requestId }),
  );
}

export function getCachedInvestigationReport(reportId) {
  if (!reportId) return null;

  const key = storageKey(reportId);
  const stored = window.sessionStorage.getItem(key);
  if (!stored) return null;

  let cached;
  try {
    cached = JSON.parse(stored);
  } catch (error) {
    if (!(error instanceof SyntaxError)) throw error;
    window.sessionStorage.removeItem(key);
    return null;
  }

  const report = cached?.report;
  const cachedReportId = cached?.investigation_id
    || report?.report_id
    || report?.incident_id
    || "result";
  if (!report || typeof report !== "object" || cachedReportId !== reportId) {
    window.sessionStorage.removeItem(key);
    return null;
  }

  return cached;
}
