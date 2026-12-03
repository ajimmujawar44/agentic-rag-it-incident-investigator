import { useEffect, useMemo, useState } from "react";
import { Activity, AlertTriangle, RefreshCw, Server } from "lucide-react";
import PageHeader from "../components/common/PageHeader.jsx";
import DataUnavailable from "../components/common/DataUnavailable.jsx";
import ChartCard from "../components/dashboard/ChartCard.jsx";
import StatCard from "../components/dashboard/StatCard.jsx";
import { getErrorMessage, getMetrics, getMetricsMetadata } from "../services/api.js";
import { services as preferredServices } from "../utils/constants.js";

export default function MetricsExplorer() {
  const [service, setService] = useState("");
  const [metadata, setMetadata] = useState(null);
  const [metrics, setMetrics] = useState([]);
  const [metadataError, setMetadataError] = useState("");
  const [metricsError, setMetricsError] = useState("");
  const [metadataLoading, setMetadataLoading] = useState(true);
  const [loading, setLoading] = useState(false);

  async function loadMetadata() {
    setMetadataLoading(true);
    setMetadataError("");
    try {
      const source = await getMetricsMetadata();
      const availableServices = Array.isArray(source?.available_services)
        ? source.available_services
        : [];
      setMetadata(source);
      setService((current) => {
        if (availableServices.includes(current)) return current;
        return preferredServices.find((name) => availableServices.includes(name))
          || availableServices[0]
          || "";
      });
    } catch (requestError) {
      setMetadata(null);
      setService("");
      setMetadataError(getErrorMessage(requestError));
    } finally {
      setMetadataLoading(false);
    }
  }

  async function loadSamples(targetService) {
    setLoading(true);
    setMetrics([]);
    setMetricsError("");
    try {
      const response = await getMetrics({ service: targetService });
      const samples = (Array.isArray(response)
        ? response
        : Array.isArray(response?.metrics)
          ? response.metrics
          : []
      ).filter(Boolean);
      setMetrics(samples.sort((left, right) =>
        String(left.timestamp || "").localeCompare(String(right.timestamp || ""))
      ));
    } catch (requestError) {
      setMetrics([]);
      setMetricsError(getErrorMessage(requestError));
    } finally {
      setLoading(false);
    }
  }

  useEffect(() => { loadMetadata(); }, []);
  useEffect(() => {
    if (service) loadSamples(service);
  }, [service]);

  function refresh() {
    loadMetadata();
    if (service) loadSamples(service);
  }

  const latest = metrics[metrics.length - 1] || {};
  const first = metrics[0] || {};
  const errorRate = latest.request_count ? `${((latest.error_count || 0) / latest.request_count * 100).toFixed(2)}%` : "—";
  const stats = [
    ["CPU usage", latest.cpu_usage_percent, "%", Activity, "blue"],
    ["Memory usage", latest.memory_usage_percent, "%", Server, "purple"],
    ["Average latency", latest.avg_latency_ms ?? latest.api_latency_ms, " ms", Activity, "teal"],
    ["Error rate", errorRate, "", AlertTriangle, "red"],
    ["Active connections", latest.active_connections, "", Server, "orange"],
  ];
  return (
    <main className="page-content">
      <PageHeader eyebrow="OBSERVABILITY" title="Metrics explorer" description="Browse the backend's static scenario-labeled sample dataset. These values are not live monitoring telemetry." actions={<button className="button button-secondary" onClick={refresh} disabled={loading || metadataLoading}><RefreshCw size={14} className={loading || metadataLoading ? "spin" : ""} /> Refresh</button>} />
      <section className="panel service-selector"><div><strong>Selected service</strong><span>Service names come from the backend dataset metadata.</span></div><select value={service} disabled={metadataLoading || !metadata?.available_services?.length} onChange={(event) => setService(event.target.value)}>{(metadata?.available_services || []).map((name) => <option key={name}>{name}</option>)}</select></section>
      {metadata && <section className="panel metrics-provenance">
        <div className="metrics-provenance-title"><AlertTriangle size={15} /><strong>Historical sample data — not live telemetry</strong></div>
        <p>Source: <code>{metadata.source_file}</code></p>
        <p>{metadata.record_count} records across {metadata.available_services.length} services; coverage {metadata.timestamp_start || "unknown"} to {metadata.timestamp_end || "unknown"}.</p>
        {service && <p>{metadata.service_record_counts?.[service] ?? metrics.length} samples for <strong>{service}</strong>{first.timestamp && latest.timestamp ? `, from ${first.timestamp} to ${latest.timestamp}` : ""}.</p>}
        {metadata.has_evaluation_labels && <small>Scenario/anomaly evaluation labels are present in the source but intentionally excluded from metric responses.</small>}
      </section>}
      {!loading && latest.timestamp && <p className="metrics-sample-time">Latest sample timestamp: <time>{latest.timestamp}</time></p>}
      {metadataError && <DataUnavailable message={metadataError} onRetry={loadMetadata} />}
      {metricsError && <DataUnavailable message={metricsError} onRetry={() => loadSamples(service)} />}
      <section className="kpi-grid metrics-kpi-grid">{stats.map(([label, value, suffix, icon, tone]) => <StatCard key={label} label={label} value={loading || metadataLoading ? "…" : value === undefined || value === null ? "—" : `${value}${suffix}`} detail={metrics.length ? "Latest sample in dataset" : "No sample returned"} icon={icon} tone={tone} />)}</section>
      <div className="dashboard-chart-grid">
        <ChartCard title="CPU utilization" subtitle={service} data={metrics} dataKey="cpu_usage_percent" xKey="timestamp" type="area" dataLabel="STATIC SAMPLE" />
        <ChartCard title="Memory utilization" subtitle={service} data={metrics} dataKey="memory_usage_percent" xKey="timestamp" type="area" color="#9b86ff" dataLabel="STATIC SAMPLE" />
        <ChartCard title="API latency" subtitle={service} data={metrics} dataKey="avg_latency_ms" xKey="timestamp" type="line" color="#71b8ff" dataLabel="STATIC SAMPLE" />
        <ChartCard title="Error count" subtitle={service} data={metrics} dataKey="error_count" xKey="timestamp" type="bar" color="#f07e8a" dataLabel="STATIC SAMPLE" />
      </div>
      {!metrics.length && !metricsError && !metadataError && !loading && !metadataLoading && <DataUnavailable title="No metrics returned" message="No sample metric records were returned for the selected dataset service." />}
    </main>
  );
}
