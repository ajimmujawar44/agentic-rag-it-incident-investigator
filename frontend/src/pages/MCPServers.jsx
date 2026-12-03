import { useEffect, useState } from "react";
import { ChevronRight, Radio, RefreshCw, Server, Wrench } from "lucide-react";
import PageHeader from "../components/common/PageHeader.jsx";
import DataUnavailable from "../components/common/DataUnavailable.jsx";
import StatusBadge from "../components/common/StatusBadge.jsx";
import {
  getErrorMessage,
  getMCPServers,
  getMCPServerStatus,
} from "../services/api.js";

export default function MCPServers() {
  const [servers, setServers] = useState([]);
  const [error, setError] = useState("");
  const [selected, setSelected] = useState(null);
  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const [refreshKey, setRefreshKey] = useState(0);

  useEffect(() => {
    const controller = new AbortController();
    let active = true;
    const forceRefresh = refreshKey > 0;

    async function load() {
      setLoading(!forceRefresh);
      setRefreshing(forceRefresh);
      try {
        const configured = await getMCPServers({
          signal: controller.signal,
        });
        if (!active) return;

        const initialServers = configured.servers.map((server) => ({
          ...server,
          status: "checking",
          tools: [],
          resource_count: null,
          error: null,
          resource_error: null,
          checked_at: null,
          cached: false,
        }));
        setServers(initialServers);
        setError("");

        await Promise.all(initialServers.map(async (server) => {
          try {
            const result = await getMCPServerStatus(server.name, {
              signal: controller.signal,
              refresh: forceRefresh,
            });
            if (active) {
              setServers((current) => current.map((item) => (
                item.name === server.name ? result : item
              )));
            }
          } catch (requestError) {
            if (active) {
              setServers((current) => current.map((item) => (
                item.name === server.name
                  ? {
                    ...item,
                    status: "unavailable",
                    error: getErrorMessage(requestError),
                  }
                  : item
              )));
            }
          }
        }));
      } catch (requestError) {
        if (active) {
          setError(getErrorMessage(requestError));
        }
      } finally {
        if (active) {
          setLoading(false);
          setRefreshing(false);
        }
      }
    }

    load();
    return () => {
      active = false;
      controller.abort();
    };
  }, [refreshKey]);

  const selectedServer = servers.find((server) => server.name === selected?.serverName);
  const actualTool = selectedServer?.tools?.find((tool) => tool.name === selected?.toolName);
  const refresh = () => setRefreshKey((current) => current + 1);

  return (
    <main className="page-content">
      <PageHeader
        eyebrow="TOOLING PLANE"
        title="MCP servers"
        description="Inspect backend-managed MCP connections and the tools exposed to the investigation workflow."
        actions={(
          <button
            type="button"
            className="button button-secondary"
            onClick={refresh}
            disabled={refreshing}
          >
            <RefreshCw size={14} className={refreshing ? "spin" : ""} />
            {refreshing ? "Refreshing…" : "Refresh"}
          </button>
        )}
      />
      {error && <DataUnavailable message={error} onRetry={refresh} />}
      <section className="mcp-server-grid">
        {loading && !servers.length && <div className="tool-select-empty">Loading configured MCP servers…</div>}
        {!loading && servers.length === 0 && !error && <div className="tool-select-empty">No MCP servers are configured by the backend.</div>}
        {servers.map((server) => {
          const actualTools = Array.isArray(server.tools) ? server.tools : [];
          return <article className="panel mcp-server-card" key={server.name}>
            <div className="mcp-card-top"><div className={`mcp-server-icon mcp-${server.name}`}><Server size={18} /></div><StatusBadge status={server.status || "unavailable"} label={server.status ? String(server.status).replaceAll("_", " ") : "Status unavailable"} /></div>
            <h2>{server.name} MCP Server</h2><p>Live status and capabilities discovered from the backend-managed MCP process.</p>
            <div className="mcp-detail-list"><div><span>Transport</span><strong>{server.transport || "Unavailable"}</strong></div><div><span>Discovered tools</span><strong>{actualTools.length}</strong></div><div><span>Resources</span><strong>{server.resource_count ?? "—"}</strong></div></div>
            {server.error && <p className="mcp-server-error">{server.error}</p>}
            {server.resource_error && <p className="mcp-server-error">{server.resource_error}</p>}
            <div className="mcp-tool-list"><div className="tool-list-title"><span>Discovered tools</span><small>Backend reported</small></div>
              {actualTools.length ? actualTools.map((tool) => <button key={tool.name} className={`mcp-tool-row ${selected?.serverName === server.name && selected?.toolName === tool.name ? "selected" : ""}`} onClick={() => setSelected({ serverName: server.name, toolName: tool.name })}><Wrench size={13} /><code>{tool.name}</code><ChevronRight size={14} /></button>) : <div className="tool-select-empty">{server.status === "checking" ? "Checking available tools…" : server.error ? "Tool discovery is unavailable." : "No tools were discovered for this server."}</div>}
              {server.checked_at && <small className="muted-cell">{server.cached ? "Cached status · " : "Checked "}{new Date(server.checked_at).toLocaleTimeString()}</small>}
            </div>
          </article>;
        })}
      </section>
      <section className="panel tool-explorer">
        <div className="panel-heading"><div><h2>Tool explorer</h2><p>Select a discovered tool to inspect its backend-provided input schema.</p></div><span className="tool-explorer-icon"><Radio size={16} /></span></div>
        {actualTool ? <div className="tool-detail-grid"><div><span className="detail-label">Server</span><code>{selected.serverName}</code><span className="detail-label">Tool</span><code>{actualTool.name}</code><span className="detail-label">Description</span><p>{actualTool.description || "No description was returned by the MCP server."}</p></div><div><span className="detail-label">Input schema</span><pre>{JSON.stringify(actualTool.input_schema, null, 2)}</pre><span className="detail-label">Execution</span><p>This status check discovers tools but does not execute them.</p></div></div> : <div className="tool-select-empty">Choose a discovered tool above to inspect its backend schema.</div>}
      </section>
      <div className="page-footnote"><span><Radio size={13} /> Browser is not connected directly to MCP.</span><span>Status snapshots are cached briefly; Refresh forces independent backend probes and closes probe sessions afterward.</span></div>
    </main>
  );
}
