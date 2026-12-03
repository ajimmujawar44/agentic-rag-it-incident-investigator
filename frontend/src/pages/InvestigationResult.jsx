import { useEffect, useState } from "react";
import { AlertTriangle, FileText } from "lucide-react";
import { Link, useLocation, useParams } from "react-router-dom";
import PageHeader from "../components/common/PageHeader.jsx";
import DataUnavailable from "../components/common/DataUnavailable.jsx";
import AgentTimeline from "../components/investigation/AgentTimeline.jsx";
import DownloadPdfButton from "../components/investigation/DownloadPdfButton.jsx";
import EvidencePanel from "../components/investigation/EvidencePanel.jsx";
import RCAReport from "../components/investigation/RCAReport.jsx";
import StatusBadge from "../components/common/StatusBadge.jsx";
import { useInvestigation } from "../hooks/useInvestigation.js";
import { formatDate, humanize } from "../utils/formatters.js";
import { getErrorMessage, getInvestigation, getInvestigationAgents } from "../services/api.js";

export default function InvestigationResult() {
  const { id } = useParams();
  const location = useLocation();
  const { investigation: report, error, cacheWarning, requestId, loading } = useInvestigation(
    id,
    location.state?.report,
    location.state?.requestId,
  );
  const [savedRecord, setSavedRecord] = useState(null);
  const [agentRuns, setAgentRuns] = useState([]);
  const [recordError, setRecordError] = useState("");
  const summary = report?.executive_summary;
  const overview = report?.incident_overview;
  const reportId = report?.report_id || report?.incident_id || overview?.incident_id;
  const isPersistedInvestigation = /^[0-9a-f]{8}-[0-9a-f]{4}-[1-8][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/i.test(id);
  const hasNoSavedReport = savedRecord?.report_available === false;
  const reportUnavailableMessage = hasNoSavedReport
    ? savedRecord.status === "running"
      ? "This saved investigation is still marked in progress. No report has been saved yet."
      : "No report was saved for this investigation."
    : error;

  useEffect(() => {
    if (!/^[0-9a-f]{8}-[0-9a-f]{4}-[1-8][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/i.test(id)) {
      setSavedRecord(null);
      setAgentRuns([]);
      setRecordError("");
      return undefined;
    }

    let active = true;
    Promise.all([getInvestigation(id), getInvestigationAgents(id)])
      .then(([record, runs]) => {
        if (!active) return;
        setSavedRecord(record);
        setAgentRuns(Array.isArray(runs?.items) ? runs.items : []);
        setRecordError("");
      })
      .catch((loadError) => {
        if (active) setRecordError(getErrorMessage(loadError));
      });

    return () => { active = false; };
  }, [id]);

  return (
    <main className="page-content result-page">
      <PageHeader
        eyebrow="INVESTIGATION RESULT"
        title={summary?.title || overview?.title || report?.title || "Investigation report"}
        description={reportId ? `Report ${reportId}` : "Results returned by the investigation API"}
        actions={report && (
          <>
            {isPersistedInvestigation && <DownloadPdfButton investigationId={id} />}
            <Link className="button button-primary" to={`/investigations/${encodeURIComponent(id)}/report`} state={{ report, requestId }}><FileText size={14} /> Structured report</Link>
          </>
        )}
      />
      {error && <div className="inline-notice notice-warning" role="status"><AlertTriangle size={17} /><div><strong>{hasNoSavedReport ? "No saved report is available" : "Report cannot be restored"}</strong><span>{reportUnavailableMessage}</span></div></div>}
      {cacheWarning && <div className="inline-notice notice-warning" role="status"><AlertTriangle size={17} /><div><strong>Report cache unavailable</strong><span>{cacheWarning}</span></div></div>}
      {recordError && <div className="inline-notice notice-warning" role="status"><AlertTriangle size={17} /><div><strong>Saved investigation details unavailable</strong><span>{recordError}</span></div></div>}
      {savedRecord && (
        <section className="panel incident-overview">
          <div className="incident-overview-title">
            <div><span className="muted-cell">SAVED INVESTIGATION</span><strong>{savedRecord.incident_title || savedRecord.incident_id || "Investigation"}</strong></div>
            <StatusBadge status={savedRecord.status} />
          </div>
          <div className="incident-meta-grid">
            <div><span>Service</span><strong>{savedRecord.service_name || "Not provided"}</strong></div>
            <div><span>Environment</span><strong>{savedRecord.environment || "Not provided"}</strong></div>
            <div><span>Started</span><strong>{formatDate(savedRecord.started_at)}</strong></div>
            <div><span>Duration</span><strong>{Number.isFinite(savedRecord.duration_seconds) ? `${savedRecord.duration_seconds.toFixed(1)} s` : savedRecord.status === "running" ? "In progress" : "Not recorded"}</strong></div>
          </div>
          {savedRecord.final_summary && <p className="saved-investigation-summary">{savedRecord.final_summary}</p>}
          {savedRecord.supervisor_decision && (
            <div className="saved-supervisor-decision">
              <strong>Supervisor decision · {humanize(savedRecord.supervisor_decision.decision_status || "not available")}</strong>
              <p>{savedRecord.supervisor_decision.decision_rationale || savedRecord.supervisor_decision.evidence_summary || "No decision rationale was recorded."}</p>
            </div>
          )}
        </section>
      )}
      {report ? (
        <>
          <section className="panel incident-overview">
            <div className="incident-overview-title">
              <div><span className="muted-cell">INVESTIGATION REPORT</span><strong>{reportId || "Report ID not provided"}</strong></div>
              <StatusBadge status={report.report_status || report.investigation_status || "unavailable"} />
            </div>
            <div className="incident-meta-grid">
              <div><span>Service</span><strong>{overview?.affected_services?.join(", ") || report.affected_service || "Not provided"}</strong></div>
              <div><span>Severity</span><strong>{summary?.severity || overview?.severity || "Not provided"}</strong></div>
              <div><span>Generated</span><strong>{formatDate(report.generated_at)}</strong></div>
              <div><span>Root cause analysis</span><strong>{humanize(report.root_cause_analysis?.status || "not available")}</strong></div>
            </div>
            {requestId && <div className="updated-note">Request correlation ID: <code>{requestId}</code></div>}
          </section>

          <section className="panel report-summary-panel">
            <div className="panel-heading"><div><h2>Investigation summary</h2><p>Summary and uncertainty reported by the backend</p></div></div>
            <p>{summary?.investigation_outcome || report.incident_summary || "No summary was provided."}</p>
            {report.conclusion?.remaining_uncertainty?.length > 0 && (
              <div className="summary-uncertainty"><strong>Remaining uncertainty</strong><ul>{report.conclusion.remaining_uncertainty.map((item, index) => <li key={index}>{item}</li>)}</ul></div>
            )}
          </section>

          <section className="panel timeline-panel">
            <div className="panel-heading"><div><h2>Investigation timeline</h2><p>Events and timestamps from the returned report only</p></div><span className="evidence-count">{report.timeline?.length || 0} events</span></div>
            <AgentTimeline events={report.timeline} />
          </section>
          {!!agentRuns.length && (
            <section className="panel timeline-panel">
              <div className="panel-heading"><div><h2>Specialist agent runs</h2><p>Execution status and durations recorded by the workflow</p></div><span className="evidence-count">{agentRuns.length} agents</span></div>
              <div className="agent-run-list">
                {agentRuns.map((run) => (
                  <div className="agent-run-item" key={run.id}>
                    <strong>{humanize(run.agent_name)}</strong>
                    <StatusBadge status={run.execution_status} />
                    <span>{Number.isFinite(run.duration_ms) ? `${(run.duration_ms / 1000).toFixed(2)} s` : "Duration not available"}</span>
                    {run.error_message && <p>{run.error_message}</p>}
                  </div>
                ))}
              </div>
            </section>
          )}
          <EvidencePanel evidence={report.evidence_references} />
          <RCAReport report={report} />
        </>
      ) : loading ? (
        <section className="panel">Loading saved investigation report…</section>
      ) : (
        <DataUnavailable
          title="No report is available"
          message="The saved report could not be loaded from the backend or this tab's session cache."
          action={<Link className="button button-primary" to="/investigations/new">Start an investigation</Link>}
        />
      )}
    </main>
  );
}
