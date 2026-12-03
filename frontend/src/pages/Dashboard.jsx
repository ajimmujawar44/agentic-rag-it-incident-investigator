import { useEffect, useState } from "react";
import { Activity, AlertTriangle, ArrowRight, CheckCircle2, RadioTower, ShieldCheck } from "lucide-react";
import { Link, useOutletContext } from "react-router-dom";
import PageHeader from "../components/common/PageHeader.jsx";
import DataUnavailable from "../components/common/DataUnavailable.jsx";
import StatusBadge from "../components/common/StatusBadge.jsx";
import StatCard from "../components/dashboard/StatCard.jsx";
import { getDashboardData, getErrorMessage } from "../services/api.js";
import { formatDate } from "../utils/formatters.js";

function valueOrDash(value) {
  return value === undefined || value === null || value === "" ? "—" : value;
}

export default function Dashboard() {
  const { health } = useOutletContext();
  const connected = health.status === "connected";
  const [history, setHistory] = useState(null);
  const [historyError, setHistoryError] = useState("");

  useEffect(() => {
    let active = true;
    getDashboardData()
      .then((data) => {
        if (active) {
          setHistory(data);
          setHistoryError("");
        }
      })
      .catch((error) => {
        if (active) setHistoryError(getErrorMessage(error));
      });
    return () => { active = false; };
  }, []);

  const cards = [
    {
      label: "API health",
      value: health.status === "checking" ? "Checking" : connected ? "Healthy" : health.status === "degraded" ? "Degraded" : "Unavailable",
      detail: health.health?.application || "GET /api/v1/health",
      icon: RadioTower,
      tone: connected ? "teal" : "orange",
    },
    {
      label: "Readiness",
      value: health.readiness?.status === "ready" ? "Ready" : health.status === "checking" ? "Checking" : "Unavailable",
      detail: health.readiness?.external_dependencies === "not_checked" ? "External dependencies are not checked" : "GET /api/v1/ready",
      icon: ShieldCheck,
      tone: "purple",
    },
    {
      label: "Investigation history",
      value: history ? history.stats.total : historyError ? "Unavailable" : "Loading",
      detail: history ? "Saved investigation records" : historyError || "Loading saved history",
      icon: Activity,
      tone: "blue",
    },
  ];

  return (
    <main className="page-content dashboard-page">
      <PageHeader
        eyebrow="INCIDENT INTELLIGENCE"
        title="Operations overview"
        description="A live view of the configured investigation API. Incident history and metrics are shown only when the backend provides them."
        actions={<Link className="button button-primary" to="/investigations/new"><Activity size={15} /> New investigation</Link>}
      />

      <section className="kpi-grid dashboard-status-grid" aria-label="Backend status">
        {cards.map(({ label, value, detail, icon, tone }) => (
          <StatCard key={label} label={label} value={value} detail={detail} icon={icon} tone={tone} />
        ))}
      </section>

      {health.error && (
        <div className="inline-notice notice-warning" role="status">
          <AlertTriangle size={17} />
          <div><strong>Backend status check is incomplete</strong><span>{health.error}</span></div>
        </div>
      )}

      <section className="dashboard-overview-grid">
        <article className="panel dashboard-welcome">
          <div className={`dashboard-health-icon ${connected ? "health-good" : ""}`}>
            {connected ? <CheckCircle2 size={21} /> : <RadioTower size={21} />}
          </div>
          <div className="eyebrow">INVESTIGATION WORKFLOW</div>
          <h2>{connected ? "Ready to investigate" : "Connect to the investigation API"}</h2>
          <p>
            {connected
              ? "Submit an incident to run the backend workflow and open its structured report."
              : health.error || "The API health and readiness endpoints have not confirmed a connection yet."}
          </p>
          <Link className="button button-secondary" to="/investigations/new">Open incident intake <ArrowRight size={14} /></Link>
        </article>
        <article className="panel dashboard-endpoints">
          <div className="panel-heading"><div><h2>Connected API contract</h2><p>Endpoints implemented by the backend</p></div></div>
          <ul>
            <li><span className="endpoint-method">GET</span><code>/api/v1/health</code><span>Service health</span></li>
            <li><span className="endpoint-method">GET</span><code>/api/v1/ready</code><span>Readiness</span></li>
            <li><span className="endpoint-method endpoint-post">POST</span><code>/api/v1/investigations</code><span>Run and save investigation</span></li>
            <li><span className="endpoint-method">GET</span><code>/api/v1/investigations</code><span>Saved history</span></li>
            <li><span className="endpoint-method">GET</span><code>/api/v1/investigations/stats</code><span>History statistics</span></li>
          </ul>
          <p className="dashboard-api-version">
            {health.health
              ? `${valueOrDash(health.health.application)} · v${valueOrDash(health.health.version)}`
              : "Backend version unavailable"}
            {health.requestId && <span> · Request {health.requestId}</span>}
          </p>
        </article>
      </section>

      <section className="dashboard-overview-grid">
        <article className="panel dashboard-history-note">
          <div className="panel-heading">
            <div><h2>Recent investigations</h2><p>Latest records saved to persistent history</p></div>
            <Link className="text-link" to="/investigations">View all →</Link>
          </div>
          {historyError ? <DataUnavailable message={historyError} /> : history?.investigations?.items?.length ? (
            <div className="dashboard-recent-list">
              {history.investigations.items.map((item) => (
                <Link className="dashboard-recent-item" key={item.id} to={`/investigations/${encodeURIComponent(item.id)}`}>
                  <span><strong>{item.incident_title || item.incident_id || "Untitled investigation"}</strong><small>{item.service_name || "Service not provided"} · {formatDate(item.created_at)}</small></span>
                  <StatusBadge status={item.status || "unavailable"} />
                </Link>
              ))}
            </div>
          ) : (
            <p className="dashboard-history-empty">{history ? "No investigations have been saved yet." : "Loading saved investigations…"}</p>
          )}
        </article>
        <article className="panel dashboard-history-note">
          <div className="panel-heading"><div><h2>Investigation outcomes</h2><p>Saved status counts</p></div></div>
          {history ? Object.entries(history.stats.by_status || {}).length ? (
            <div className="dashboard-status-list">
              {Object.entries(history.stats.by_status).map(([status, count]) => <div key={status}><StatusBadge status={status} /><strong>{count}</strong></div>)}
            </div>
          ) : <p className="dashboard-history-empty">No saved outcomes yet.</p> : <p className="dashboard-history-empty">Statistics unavailable until the database responds.</p>}
        </article>
      </section>
    </main>
  );
}
