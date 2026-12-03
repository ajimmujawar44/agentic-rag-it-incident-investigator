import { useEffect, useMemo, useState } from "react";
import { Search } from "lucide-react";
import { Link } from "react-router-dom";
import PageHeader from "../components/common/PageHeader.jsx";
import DataUnavailable from "../components/common/DataUnavailable.jsx";
import { getErrorMessage, getReports } from "../services/api.js";
import { formatDate } from "../utils/formatters.js";
import { severityClass } from "../utils/constants.js";

const PAGE_SIZE = 25;

export default function HistoricalReports() {
  const [reports, setReports] = useState([]);
  const [query, setQuery] = useState("");
  const [severity, setSeverity] = useState("all");
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(true);
  const [page, setPage] = useState(0);

  async function load() {
    setLoading(true);
    try {
      const response = await getReports();
      setReports((Array.isArray(response) ? response : Array.isArray(response?.reports) ? response.reports : []).filter(Boolean));
      setError("");
    } catch (requestError) {
      setReports([]);
      setError(getErrorMessage(requestError));
    } finally {
      setLoading(false);
    }
  }

  useEffect(() => { load(); }, []);
  const filtered = useMemo(() => reports.filter((report) =>
    (!query || `${report.title || ""} ${report.incident_id || ""} ${report.company || ""} ${(report.service_stack || []).join(" ")}`.toLowerCase().includes(query.toLowerCase()))
    && (severity === "all" || report.severity === severity),
  ), [reports, query, severity]);
  const pageCount = Math.ceil(filtered.length / PAGE_SIZE);
  const pageReports = filtered.slice(page * PAGE_SIZE, (page + 1) * PAGE_SIZE);
  const severities = [...new Set(reports.map((report) => report.severity).filter(Boolean))].sort();

  useEffect(() => { setPage(0); }, [query, severity]);

  return (
    <main className="page-content">
      <PageHeader
        eyebrow="SOURCE KNOWLEDGE"
        title="Historical postmortems"
        description="Browse source postmortems from the historical incident dataset. These are separate from saved investigations."
        actions={<Link className="button button-secondary" to="/reports">Saved reports</Link>}
      />
      <section className="panel list-panel">
        <div className="list-toolbar">
          <label className="search-field"><Search size={16} /><input value={query} onChange={(event) => setQuery(event.target.value)} placeholder="Search postmortems" /></label>
          <select className="filter-select" value={severity} onChange={(event) => setSeverity(event.target.value)}><option value="all">All severities</option>{severities.map((value) => <option key={value}>{value}</option>)}</select>
        </div>
        {error ? <DataUnavailable message={error} onRetry={load} /> : <div className="table-scroll"><table className="data-table"><thead><tr><th>Postmortem</th><th>Incident ID</th><th>Company / service stack</th><th>Severity</th><th>Incident status</th><th>Incident date</th><th /></tr></thead><tbody>
          {pageReports.map((report) => <tr key={report.incident_id}><td>{report.title}</td><td>{report.incident_id}</td><td>{[report.company, ...(report.service_stack || [])].filter(Boolean).join(" · ") || "—"}</td><td><span className={`severity-pill severity-${severityClass[report.severity] || "unknown"}`}>{report.severity || "—"}</span></td><td>{report.status || "—"}</td><td>{formatDate(report.date)}</td><td><Link className="text-link" to={`/investigations/${encodeURIComponent(report.incident_id)}/report`}>View source report →</Link></td></tr>)}
        </tbody></table>{!filtered.length && <div className="empty-table">{loading ? "Loading source postmortems…" : "No historical postmortems matched this filter."}</div>}{filtered.length > PAGE_SIZE && <div className="list-toolbar" aria-label="Report pages"><span>Showing {page * PAGE_SIZE + 1}–{Math.min((page + 1) * PAGE_SIZE, filtered.length)} of {filtered.length}</span><div><button type="button" className="button button-secondary" onClick={() => setPage((current) => Math.max(0, current - 1))} disabled={page === 0}>Previous</button><button type="button" className="button button-secondary" onClick={() => setPage((current) => Math.min(pageCount - 1, current + 1))} disabled={page >= pageCount - 1}>Next</button></div></div>}</div>}
      </section>
    </main>
  );
}
