import { useEffect, useState } from "react";
import { Search } from "lucide-react";
import { Link } from "react-router-dom";
import DataUnavailable from "../common/DataUnavailable.jsx";
import StatusBadge from "../common/StatusBadge.jsx";
import { getErrorMessage, getInvestigations } from "../../services/api.js";
import { formatDate } from "../../utils/formatters.js";
import { severityClass } from "../../utils/constants.js";

const PAGE_SIZE = 25;

function toUtcRange(value, endOfDay = false) {
  if (!value) return undefined;
  return `${value}T${endOfDay ? "23:59:59.999" : "00:00:00.000"}Z`;
}

export default function InvestigationHistoryTable({ hasReport }) {
  const [filters, setFilters] = useState({
    search: "",
    serviceName: "",
    severity: "",
    status: "",
    dateFrom: "",
    dateTo: "",
  });
  const [appliedFilters, setAppliedFilters] = useState(filters);
  const [page, setPage] = useState(1);
  const [result, setResult] = useState({ items: [], total: 0 });
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(true);
  const [reload, setReload] = useState(0);

  useEffect(() => {
    let active = true;
    async function load() {
      setLoading(true);
      setError("");
      try {
        const response = await getInvestigations({
          page,
          pageSize: PAGE_SIZE,
          ...appliedFilters,
          serviceName: appliedFilters.serviceName.trim() || undefined,
          dateFrom: toUtcRange(appliedFilters.dateFrom),
          dateTo: toUtcRange(appliedFilters.dateTo, true),
          hasReport,
        });
        if (active) {
          setResult({
            items: Array.isArray(response?.items) ? response.items : [],
            total: Number.isFinite(response?.total) ? response.total : 0,
          });
        }
      } catch (requestError) {
        if (active) {
          setResult({ items: [], total: 0 });
          setError(getErrorMessage(requestError));
        }
      } finally {
        if (active) setLoading(false);
      }
    }

    load();
    return () => { active = false; };
  }, [page, appliedFilters, hasReport, reload]);

  function applyFilters(event) {
    event.preventDefault();
    setPage(1);
    setAppliedFilters({ ...filters });
  }

  const pageCount = Math.ceil(result.total / PAGE_SIZE);

  return (
    <section className="panel list-panel">
      <form className="list-toolbar" onSubmit={applyFilters}>
        <label className="search-field">
          <Search size={16} />
          <input
            aria-label="Search investigations"
            value={filters.search}
            onChange={(event) => setFilters({ ...filters, search: event.target.value })}
            placeholder="Search title, incident ID, service"
          />
        </label>
        <input
          className="filter-select"
          aria-label="Filter by service"
          value={filters.serviceName}
          onChange={(event) => setFilters({ ...filters, serviceName: event.target.value })}
          placeholder="Service"
        />
        <select
          className="filter-select"
          aria-label="Filter by severity"
          value={filters.severity}
          onChange={(event) => setFilters({ ...filters, severity: event.target.value })}
        >
          <option value="">All severities</option>
          <option value="SEV-1">SEV-1</option>
          <option value="SEV-2">SEV-2</option>
          <option value="SEV-3">SEV-3</option>
          <option value="SEV-4">SEV-4</option>
        </select>
        <select
          className="filter-select"
          aria-label="Filter by status"
          value={filters.status}
          onChange={(event) => setFilters({ ...filters, status: event.target.value })}
        >
          <option value="">All statuses</option>
          <option value="completed">Completed</option>
          <option value="partial">Partial</option>
          <option value="failed">Failed</option>
          <option value="running">Running</option>
        </select>
        <label className="history-date-filter">From
          <input type="date" aria-label="Filter from date" value={filters.dateFrom} onChange={(event) => setFilters({ ...filters, dateFrom: event.target.value })} />
        </label>
        <label className="history-date-filter">To
          <input type="date" aria-label="Filter to date" value={filters.dateTo} onChange={(event) => setFilters({ ...filters, dateTo: event.target.value })} />
        </label>
        <button type="submit" className="button button-secondary">Apply filters</button>
      </form>

      {error ? (
        <DataUnavailable message={error} onRetry={() => setReload((count) => count + 1)} />
      ) : (
        <div className="table-scroll">
          <table className="data-table">
            <thead>
              <tr><th>Investigation</th><th>Service</th><th>Severity</th><th>Status</th><th>Started</th><th>Duration</th><th /></tr>
            </thead>
            <tbody>
              {result.items.map((item) => (
                <tr key={item.id}>
                  <td>
                    <Link className="text-link" to={`/investigations/${encodeURIComponent(item.id)}`}>
                      {item.incident_title || item.incident_id || "Untitled investigation"}
                    </Link>
                    {item.incident_id && <div className="muted-cell">{item.incident_id}</div>}
                  </td>
                  <td>{item.service_name || "—"}</td>
                  <td><span className={`severity-pill severity-${severityClass[item.severity] || severityClass[item.severity?.toUpperCase()] || "unknown"}`}>{item.severity || "—"}</span></td>
                  <td><StatusBadge status={item.status || "unavailable"} /></td>
                  <td>{formatDate(item.created_at)}</td>
                  <td>{Number.isFinite(item.duration_seconds) ? `${item.duration_seconds.toFixed(1)} s` : "—"}</td>
                  <td><Link className="text-link" to={`/investigations/${encodeURIComponent(item.id)}${hasReport ? "/report" : ""}`}>{hasReport ? "View report →" : "View details →"}</Link></td>
                </tr>
              ))}
            </tbody>
          </table>
          {!result.items.length && (
            <div className="empty-table">
              {loading ? "Loading saved investigations…" : hasReport ? "No saved reports matched these filters." : "No investigations matched these filters."}
            </div>
          )}
          {result.total > 0 && (
            <div className="list-toolbar history-pagination" aria-label="Investigation pages">
              <span>Showing {(page - 1) * PAGE_SIZE + 1}–{Math.min(page * PAGE_SIZE, result.total)} of {result.total}</span>
              <div>
                <button type="button" className="button button-secondary" onClick={() => setPage((current) => Math.max(1, current - 1))} disabled={page === 1}>Previous</button>
                <button type="button" className="button button-secondary" onClick={() => setPage((current) => Math.min(pageCount, current + 1))} disabled={page >= pageCount}>Next</button>
              </div>
            </div>
          )}
        </div>
      )}
    </section>
  );
}
