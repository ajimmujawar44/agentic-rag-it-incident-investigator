import { Clock3, FileSearch, GitBranch, Radio } from "lucide-react";
import { formatDate, humanize } from "../../utils/formatters.js";

const sourceIcons = {
  historical_rag: GitBranch,
  application_logs: FileSearch,
  service_metrics: Radio,
  prometheus: Radio,
  grafana: Radio,
};

export default function AgentTimeline({ events = [] }) {
  const timeline = Array.isArray(events) ? events : [];
  if (!timeline.length) {
    return <p className="timeline-empty">No timeline events were included in this report.</p>;
  }

  return (
    <ol className="agent-timeline report-timeline">
      {timeline.map((event) => {
        const Icon = sourceIcons[event.source] || Clock3;
        return (
          <li className="agent-step" key={event.event_id}>
            <div className="agent-step-icon"><Icon size={16} /></div>
            <div className="agent-step-content">
              <div className="agent-step-head">
                <strong>{event.description}</strong>
                <span className="agent-status-text">{formatDate(event.timestamp)}</span>
              </div>
              <div className="agent-step-meta">
                <span>{humanize(event.source)}</span>
                <span className={`evidence-classification classification-${event.evidence_classification}`}>{humanize(event.evidence_classification)}</span>
                {event.affected_service && <span>{event.affected_service}</span>}
                <span>{event.evidence_ids?.length || 0} evidence references</span>
              </div>
            </div>
            <div className="agent-step-rail" />
          </li>
        );
      })}
    </ol>
  );
}
