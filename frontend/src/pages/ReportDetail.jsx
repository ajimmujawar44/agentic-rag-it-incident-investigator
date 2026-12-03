import { useEffect, useState } from "react";
import { ArrowLeft } from "lucide-react";
import { Link, useLocation, useParams } from "react-router-dom";
import PageHeader from "../components/common/PageHeader.jsx";
import DataUnavailable from "../components/common/DataUnavailable.jsx";
import DownloadPdfButton from "../components/investigation/DownloadPdfButton.jsx";
import RCAReport from "../components/investigation/RCAReport.jsx";
import { formatDate } from "../utils/formatters.js";
import { getErrorMessage, getInvestigationReport, getReport } from "../services/api.js";
import { getCachedInvestigationReport } from "../services/investigationReportCache.js";

function HistoricalPostmortem({ report }) {
  return (
    <article className="panel rca-report">
      <header className="report-header">
        <div>
          <div className="eyebrow">SOURCE HISTORICAL POSTMORTEM</div>
          <h2>{report.title}</h2>
          <p>{report.incident_id} · Incident date {formatDate(report.date)}</p>
        </div>
        {report.source_url && <a className="button button-secondary" href={report.source_url} target="_blank" rel="noreferrer">Open source</a>}
      </header>
      <div className="report-facts">
        <section><span>Company</span><strong>{report.company}</strong></section>
        <section><span>Severity</span><strong>{report.severity}</strong></section>
        <section><span>Incident status</span><strong>{report.status || "Not provided by source"}</strong></section>
        <section><span>Services</span><strong>{report.service_stack?.join(", ") || "Not provided by source"}</strong></section>
      </div>
      <div className="report-sections">
        <section className="report-section">
          <h3>Source incident updates</h3>
          <p style={{ whiteSpace: "pre-wrap" }}>{report.symptom_logs || "No incident updates were included in the source record."}</p>
        </section>
        <section className="report-section">
          <h3>Source root-cause analysis</h3>
          <p style={{ whiteSpace: "pre-wrap" }}>{report.root_cause_analysis || "No root-cause analysis was included in the source record."}</p>
        </section>
        <section className="report-section">
          <h3>Source remediation</h3>
          <p style={{ whiteSpace: "pre-wrap" }}>{report.remediation_patch || "No remediation details were included in the source record."}</p>
        </section>
        <section className="report-section">
          <h3>Source prevention checklist</h3>
          {report.prevention_checklist?.length
            ? <ul>{report.prevention_checklist.map((item, index) => <li key={`${report.incident_id}-${index}`}>{item}</li>)}</ul>
            : <p>No prevention checklist was included in the source record.</p>}
        </section>
      </div>
    </article>
  );
}

export default function ReportDetail() {
  const { id } = useParams();
  const location = useLocation();
  const initialReport = location.state?.report || null;
  const [report, setReport] = useState(
    () => initialReport || getCachedInvestigationReport(id)?.report || null,
  );
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(
    () => !initialReport && !getCachedInvestigationReport(id),
  );
  const [reload, setReload] = useState(0);

  useEffect(() => {
    let active = true;
    const cachedReport = initialReport || getCachedInvestigationReport(id)?.report;
    if (cachedReport) {
      setReport(cachedReport);
      setError("");
      setLoading(false);
      return () => { active = false; };
    }

    setReport(null);
    setError("");
    setLoading(true);
    const request = /^[0-9a-f]{8}-[0-9a-f]{4}-[1-8][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/i.test(id)
      ? getInvestigationReport(id)
      : getReport(id);
    request
      .then((response) => {
        if (active) setReport(response);
      })
      .catch((requestError) => {
        if (active) setError(getErrorMessage(requestError));
      })
      .finally(() => {
        if (active) setLoading(false);
      });

    return () => { active = false; };
  }, [id, initialReport, reload]);

  const isHistorical = report?.record_type === "historical_incident";
  const isPersistedInvestigation = /^[0-9a-f]{8}-[0-9a-f]{4}-[1-8][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/i.test(id);
  const title = report?.executive_summary?.title
    || report?.incident_overview?.title
    || report?.title
    || "Structured investigation report";

  return (
    <main className="page-content">
      <PageHeader
        eyebrow={isHistorical ? "HISTORICAL SOURCE REPORT" : "STRUCTURED REPORT"}
        title={title}
        description={report?.report_id || report?.incident_id || "Report details"}
        actions={(
          <>
            {!isHistorical && report && isPersistedInvestigation && <DownloadPdfButton investigationId={id} />}
            <Link className="button button-secondary" to={isHistorical ? "/reports" : `/investigations/${encodeURIComponent(id)}`} state={location.state}><ArrowLeft size={14} />{isHistorical ? "Back to reports" : "Investigation result"}</Link>
          </>
        )}
      />
      {error && <DataUnavailable message={error} onRetry={() => setReload((count) => count + 1)} />}
      {loading ? <section className="panel">Loading report from the backend…</section> : report
        ? (isHistorical ? <HistoricalPostmortem report={report} /> : <RCAReport report={report} />)
        : !error && <DataUnavailable title="Report is not available" message="No matching source report was returned by the backend." action={<Link className="button button-primary" to="/reports">Browse reports</Link>} />}
    </main>
  );
}
