import { useEffect, useState } from "react";
import { BookOpen, Database, Search, SearchCheck } from "lucide-react";
import { useOutletContext } from "react-router-dom";
import PageHeader from "../components/common/PageHeader.jsx";
import DataUnavailable from "../components/common/DataUnavailable.jsx";
import StatusBadge from "../components/common/StatusBadge.jsx";
import { getErrorMessage, getRAGStatus, searchHistoricalIncidents } from "../services/api.js";

export default function HistoricalKnowledge() {
  const [status, setStatus] = useState(null);
  const [statusError, setStatusError] = useState("");
  const [statusLoading, setStatusLoading] = useState(true);
  const [query, setQuery] = useState("");
  const [results, setResults] = useState([]);
  const [searchError, setSearchError] = useState("");
  const [searching, setSearching] = useState(false);
  const [hasSearched, setHasSearched] = useState(false);
  const { notify } = useOutletContext();

  async function loadStatus() {
    setStatusLoading(true);
    try {
      setStatus(await getRAGStatus());
      setStatusError("");
    } catch (error) {
      setStatus(null);
      setStatusError(getErrorMessage(error));
    } finally {
      setStatusLoading(false);
    }
  }
  useEffect(() => { loadStatus(); }, []);

  async function search(event) {
    event.preventDefault();
    if (!query.trim()) {
      notify({ type: "error", message: "Enter a search query before retrieving historical incidents." });
      return;
    }
    setSearching(true);
    setHasSearched(true);
    setResults([]);
    setSearchError("");
    try {
      const response = await searchHistoricalIncidents({ query: query.trim() });
      setResults((Array.isArray(response) ? response : Array.isArray(response?.results) ? response.results : Array.isArray(response?.documents) ? response.documents : []).filter(Boolean));
      setSearchError("");
    } catch (error) {
      setResults([]);
      setSearchError(getErrorMessage(error));
    } finally {
      setSearching(false);
    }
  }

  const documents = Array.isArray(status?.documents) ? status.documents : Array.isArray(status?.items) ? status.items : [];
  return (
    <main className="page-content">
      <PageHeader eyebrow="RETRIEVAL AUGMENTED GENERATION" title="Historical knowledge" description="Review indexed incident knowledge and test retrieval against the connected collection." />
      {statusError && <DataUnavailable message={statusError} onRetry={loadStatus} />}
      <section className="knowledge-status-grid">
        <article className="panel knowledge-stat"><span className="knowledge-icon"><BookOpen size={17} /></span><small>Documents indexed</small><strong>{status?.document_count ?? status?.total_documents ?? "—"}</strong>{status?.chunk_count !== undefined && <small>{status.chunk_count} indexed chunks</small>}</article>
        <article className="panel knowledge-stat"><span className="knowledge-icon purple"><BookOpen size={17} /></span><small>Embedding model</small><strong>{status?.embedding_model || "Unavailable"}</strong></article>
        <article className="panel knowledge-stat"><span className="knowledge-icon purple"><Database size={17} /></span><small>Vector database</small><strong>{status?.vector_database || status?.vector_store || "Unavailable"}</strong><StatusBadge status={status?.vector_database_status || "unavailable"} label={status?.vector_database_status || "Status unavailable"} /></article>
        <article className="panel knowledge-stat"><span className="knowledge-icon teal"><Database size={17} /></span><small>Collection</small><strong>{status?.collection_name || "Unavailable"}</strong></article>
        <article className="panel knowledge-stat"><span className="knowledge-icon orange"><BookOpen size={17} /></span><small>Ingestion status</small><StatusBadge status={status?.ingestion_status || "unavailable"} label={status?.ingestion_status || "Unavailable"} /></article>
      </section>
      <section className="panel retrieval-panel">
        <div className="panel-heading"><div><h2>Test retrieval</h2><p>Results, scores, and snippets come exclusively from the backend.</p></div><span className="retrieval-icon"><SearchCheck size={17} /></span></div>
        <form className="retrieval-form" onSubmit={search}><label className="search-field"><Search size={16} /><input value={query} onChange={(event) => setQuery(event.target.value)} placeholder="e.g. database connection timeout and high latency" /></label><button className="button button-primary" type="submit" disabled={searching}>{searching ? "Searching…" : "Search knowledge"}</button></form>
        {searchError && <DataUnavailable message={searchError} />}
        {results.length > 0 && <div className="historical-list">{results.map((doc, index) => <article className="historical-item" key={doc.chunk_id || doc.id || index}><div className="knowledge-result-header"><strong>{doc.title || doc.incident_id || "Retrieved source chunk"}</strong><span>{doc.score !== undefined ? `RRF ${Number(doc.score).toFixed(4)}` : "Score unavailable"}</span></div><small>Incident {doc.incident_id || "not provided"} · {doc.company || doc.service || "—"} · {doc.severity || "—"} · {doc.date || "Date not provided"}</small><p>{doc.snippet || doc.text || doc.content || "No matching text returned."}</p>{doc.source_url && <a className="text-link" href={doc.source_url} target="_blank" rel="noreferrer">Source</a>}</article>)}</div>}
        {!results.length && !searchError && <div className="retrieval-empty">{searching ? "Searching the connected collection…" : hasSearched ? "The backend returned no matching documents." : "Submit a query to search the connected historical collection."}</div>}
      </section>
      <section className="panel list-panel">
        <div className="panel-heading"><div><h2>Indexed documents</h2><p>Sample records from the connected Chroma collection.</p></div><span>{documents.length} of {status?.document_count ?? "—"} shown</span></div>
        {documents.length ? <div className="historical-list">{documents.map((doc, index) => <article className="historical-item" key={doc.id || index}><strong>{doc.title || doc.incident_id || "Historical incident"}</strong><p>{doc.preview || "No preview provided by the source record."}</p><small>{doc.company || doc.service || "Company not provided"} · {doc.severity || "Severity not provided"} · {doc.date || "Date not provided"}</small>{doc.source_url && <a className="text-link" href={doc.source_url} target="_blank" rel="noreferrer">Source</a>}</article>)}</div> : <div className="retrieval-empty">{statusLoading ? "Loading indexed source records…" : status ? "The connected collection contains no indexed documents." : "Document status unavailable. No indexed count is assumed."}</div>}
      </section>
    </main>
  );
}
