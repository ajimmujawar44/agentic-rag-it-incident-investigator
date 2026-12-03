import { useEffect, useMemo, useState } from "react";
import { Search, SlidersHorizontal } from "lucide-react";
import { Link, useLocation } from "react-router-dom";
import PageHeader from "../components/common/PageHeader.jsx";
import DataUnavailable from "../components/common/DataUnavailable.jsx";
import { getErrorMessage, getIncidents } from "../services/api.js";
import { formatDate } from "../utils/formatters.js";
import { severityClass } from "../utils/constants.js";

const PAGE_SIZE = 25;

export default function Incidents() {
  const location = useLocation();
  const initialQuery = new URLSearchParams(location.search).get("search") || "";
  const [query, setQuery] = useState(initialQuery);
  const [severity, setSeverity] = useState("all");
  const [status, setStatus] = useState("all");
  const [items, setItems] = useState([]);
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(true);
  const [page, setPage] = useState(0);

  async function load() {
    setLoading(true);
    try {
      const response = await getIncidents();
      setItems((Array.isArray(response) ? response : Array.isArray(response?.incidents) ? response.incidents : []).filter(Boolean));
      setError("");
    } catch (requestError) {
      setItems([]);
      setError(getErrorMessage(requestError));
    } finally {
      setLoading(false);
    }
  }

  useEffect(() => {
    const searchTerm = new URLSearchParams(location.search).get("search") || "";
    setQuery(searchTerm);
    load();
  }, [location.search]);
  const visible = useMemo(() => items.filter((item) =>
    (!query || `${item.title || ""} ${item.company || ""} ${(item.service_stack || []).join(" ")} ${item.incident_id || ""}`.toLowerCase().includes(query.toLowerCase()))
    && (severity === "all" || item.severity === severity)
    && (status === "all" || String(item.status).toLowerCase() === status),
  ), [items, query, severity, status]);
  const pageCount = Math.ceil(visible.length / PAGE_SIZE);
  const pageItems = visible.slice(page * PAGE_SIZE, (page + 1) * PAGE_SIZE);
  const severities = [...new Set(items.map((item) => item.severity).filter(Boolean))].sort();
  const statuses = [...new Set(items.map((item) => item.status).filter(Boolean))].sort();

  useEffect(() => { setPage(0); }, [query, severity, status]);

  return (
    <main className="page-content">
      <PageHeader eyebrow="INCIDENT MANAGEMENT" title="Incidents" description="Review historical incidents from the backend source dataset." actions={<Link className="button button-primary" to="/investigations/new">New investigation</Link>} />
      <section className="panel list-panel">
        <form className="list-toolbar" onSubmit={(event) => { event.preventDefault(); load(); }}>
          <label className="search-field"><Search size={16} /><input value={query} onChange={(event) => setQuery(event.target.value)} placeholder="Search by incident, service, or ID" /></label>
          <label className="filter-select"><SlidersHorizontal size={14} /><select value={severity} onChange={(event) => setSeverity(event.target.value)}><option value="all">All severities</option>{severities.map((value) => <option key={value}>{value}</option>)}</select></label>
          <label className="filter-select"><select value={status} onChange={(event) => setStatus(event.target.value)}><option value="all">All statuses</option>{statuses.map((value) => <option key={value}>{value}</option>)}</select></label>
          <button type="submit" className="button button-secondary" disabled={loading}>{loading ? "Loading…" : "Apply"}</button>
        </form>
        {error ? <DataUnavailable message={error} onRetry={load} /> : (
          <div className="table-scroll">
            <table className="data-table">
              <thead><tr><th>Incident</th><th>Company / service stack</th><th>Severity</th><th>Status</th><th>Incident date</th><th>Source record</th></tr></thead>
              <tbody>{pageItems.map((item) => <tr key={item.incident_id}>
                <td><strong>{item.title}</strong><span className="muted-cell">{item.incident_id}</span></td>
                <td>{[item.company, ...(item.service_stack || [])].filter(Boolean).join(" · ") || "—"}</td>
                <td><span className={`severity-pill severity-${severityClass[item.severity] || "unknown"}`}>{item.severity || "—"}</span></td>
                <td>{item.status || "—"}</td><td>{formatDate(item.date)}</td>
                <td><Link className="text-link" to={`/investigations/${encodeURIComponent(item.incident_id)}/report`}>Open postmortem →</Link></td>
              </tr>)}</tbody>
            </table>
            {!loading && !visible.length && <div className="empty-table">{items.length ? "No incidents match the selected filters." : "No incident records were found in the backend dataset."}</div>}
            {visible.length > PAGE_SIZE && <div className="list-toolbar" aria-label="Incident pages"><span>Showing {page * PAGE_SIZE + 1}–{Math.min((page + 1) * PAGE_SIZE, visible.length)} of {visible.length}</span><div><button type="button" className="button button-secondary" onClick={() => setPage((current) => Math.max(0, current - 1))} disabled={page === 0}>Previous</button><button type="button" className="button button-secondary" onClick={() => setPage((current) => Math.min(pageCount - 1, current + 1))} disabled={page >= pageCount - 1}>Next</button></div></div>}
          </div>
        )}
      </section>
    </main>
  );
}
