import { useMemo, useState } from "react";
import { Search } from "lucide-react";
import EmptyState from "../common/EmptyState.jsx";
import { classifyEvidence } from "../../utils/evidence.js";
import { formatDate, humanize } from "../../utils/formatters.js";

const tabs = [
  { id: "current", label: "Current evidence" },
  { id: "historical", label: "Historical evidence" },
];

export default function EvidencePanel({ evidence = [] }) {
  const [active, setActive] = useState("current");
  const [query, setQuery] = useState("");
  const classified = useMemo(() => classifyEvidence(evidence), [evidence]);
  const filtered = classified[active].filter((item) => {
    const text = `${item.evidence_id} ${item.source_name} ${item.description} ${item.affected_service || ""}`.toLowerCase();
    return text.includes(query.toLowerCase());
  });
  const total = classified.current.length + classified.historical.length;

  return (
    <section className="panel evidence-panel">
      <div className="panel-heading">
        <div><h2>Evidence explorer</h2><p>Evidence is separated by the backend’s source classification.</p></div>
        <span className="evidence-count">{total} items</span>
      </div>
      <div className="evidence-tabs" role="tablist" aria-label="Evidence classification">
        {tabs.map((tab) => (
          <button
            key={tab.id}
            id={`evidence-tab-${tab.id}`}
            type="button"
            role="tab"
            aria-selected={active === tab.id}
            aria-controls={`evidence-panel-${tab.id}`}
            className={active === tab.id ? "evidence-tab active" : "evidence-tab"}
            onClick={() => setActive(tab.id)}
          >
            {tab.label} <span>({classified[tab.id].length})</span>
          </button>
        ))}
      </div>
      <div id={`evidence-panel-${active}`} role="tabpanel" aria-labelledby={`evidence-tab-${active}`} className="evidence-content">
        {classified[active].length > 0 && (
          <label className="search-field evidence-search">
            <Search size={14} />
            <input aria-label="Search evidence" value={query} onChange={(event) => setQuery(event.target.value)} placeholder="Search evidence" />
          </label>
        )}
        {filtered.length ? (
          <ul className="evidence-reference-list">
            {filtered.map((item) => (
              <li className="evidence-reference" key={item.evidence_id}>
                <div className="evidence-reference-top">
                  <strong>{item.source_name}</strong>
                  <span className={`evidence-classification classification-${item.source_classification}`}>{humanize(item.source_classification)}</span>
                </div>
                <p>{item.description}</p>
                <div className="evidence-reference-meta">
                  <code>{item.evidence_id}</code>
                  <span>{humanize(item.source_type)}</span>
                  {item.affected_service && <span>{item.affected_service}</span>}
                  {item.observed_at && <time dateTime={item.observed_at}>{formatDate(item.observed_at)}</time>}
                  {item.time_range_start && <span>From {formatDate(item.time_range_start)}</span>}
                  {item.time_range_end && <span>To {formatDate(item.time_range_end)}</span>}
                </div>
              </li>
            ))}
          </ul>
        ) : (
          <EmptyState
            compact
            icon={query ? "search" : "database"}
            title={query ? "No matching evidence" : `No ${active} evidence returned`}
            description={query ? "Try a different search term." : "No records with this classification were included in the backend report."}
          />
        )}
      </div>
    </section>
  );
}
