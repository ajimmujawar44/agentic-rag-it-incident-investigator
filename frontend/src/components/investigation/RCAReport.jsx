import { AlertTriangle, CheckCircle2, Copy, Printer } from "lucide-react";
import { useState } from "react";
import EmptyState from "../common/EmptyState.jsx";
import { formatDate, humanize } from "../../utils/formatters.js";

function renderList(items, getText = (item) => typeof item === "string" ? item : item?.description || item?.statement || item?.observation || "") {
  if (!Array.isArray(items) || !items.length) return <p className="report-empty-value">None reported.</p>;
  return <ul>{items.map((item, index) => <li key={item?.gap_id || item?.observation_id || item?.finding_id || index}>{getText(item) || JSON.stringify(item)}</li>)}</ul>;
}

function ReferenceIds({ ids = [] }) {
  if (!ids.length) return null;
  return <div className="reference-ids"><span>Evidence:</span>{ids.map((id) => <code key={id}>{id}</code>)}</div>;
}

function formatConfidence(value) {
  return Number.isFinite(value) ? `${Math.round(value * 100)}% (qualitative)` : "Not assigned";
}

function hypothesisEvidence(item) {
  return [...(item.supporting_evidence_ids || []), ...(item.contradicting_evidence_ids || [])];
}

function HypothesisDetails({ hypothesis }) {
  return (
    <article className="recommendation-card hypothesis-card" key={hypothesis.hypothesis_id}>
      <div className="recommendation-card-heading">
        <div>
          <span className="recommendation-category">
            {hypothesis.basis === "service_symptom_context" ? "Generic diagnostic possibility" : "Evidence-supported hypothesis"}
          </span>
          <h4>{hypothesis.description}</h4>
        </div>
        <span className="severity-pill severity-medium">
          {hypothesis.diagnostic_priority ? `Triage ${hypothesis.diagnostic_priority}` : humanize(hypothesis.status)}
        </span>
      </div>
      <p><strong>Status:</strong> Unconfirmed · <strong>Confidence:</strong> {formatConfidence(hypothesis.confidence)}</p>
      {hypothesis.diagnostic_rationale && <div className="recommendation-detail"><strong>Why it is plausible</strong><span>{hypothesis.diagnostic_rationale}</span></div>}
      <ReferenceIds ids={hypothesisEvidence(hypothesis)} />
      {hypothesis.missing_evidence?.length > 0 && <div className="recommendation-detail"><strong>Evidence needed</strong>{renderList(hypothesis.missing_evidence)}</div>}
      {hypothesis.diagnostic_steps?.length > 0 && <div className="recommendation-detail"><strong>Diagnostic steps</strong>{renderList(hypothesis.diagnostic_steps)}</div>}
      {hypothesis.diagnostic_commands?.length > 0 && <div className="recommendation-detail"><strong>Grounded commands / queries</strong><ul>{hypothesis.diagnostic_commands.map((command) => <li key={command}><code>{command}</code></li>)}</ul></div>}
      {hypothesis.conditional_solution && <div className="recommendation-detail"><strong>Conditional solution</strong><span>{hypothesis.conditional_solution}</span></div>}
      {hypothesis.risk && <div className="recommendation-detail"><strong>Risk</strong><span>{hypothesis.risk}</span></div>}
      {hypothesis.verification_steps?.length > 0 && <div className="recommendation-detail"><strong>Verification</strong>{renderList(hypothesis.verification_steps)}</div>}
    </article>
  );
}

function EvidenceSummary({ references = [] }) {
  if (!references.length) return <p className="report-empty-value">No evidence records were available. No telemetry or timestamps are inferred.</p>;
  return (
    <div className="recommendation-list">
      {references.map((item) => {
        const timeWindow = item.observed_at
          ? item.observed_at
          : item.time_range_start || item.time_range_end
            ? `${item.time_range_start || "Start not provided"} – ${item.time_range_end || "End not provided"}`
            : "Time window not supplied";
        const limitation = item.source_classification === "historical"
          ? "Historical context only; it cannot establish current incident behavior."
          : !item.observed_at && !item.time_range_start && !item.time_range_end
            ? "No time anchor was supplied, so temporal alignment cannot be assessed; this observation alone does not establish causation."
            : "An observation is not, by itself, proof of causation.";
        return (
          <article className="recommendation-card" key={item.evidence_id}>
            <div className="recommendation-card-heading">
              <div><span className="recommendation-category">{humanize(item.source_type)} · {humanize(item.source_classification)}</span><h4>{item.source_name || item.evidence_id}</h4></div>
            </div>
            <p>{item.description}</p>
            <div className="recommendation-detail"><strong>Time window</strong><span>{timeWindow}</span></div>
            <div className="recommendation-detail"><strong>Relevance</strong><span>{item.associated_finding_ids?.length ? `Linked to ${item.associated_finding_ids.join(", ")}` : "Context for this investigation; no causal link is implied."}</span></div>
            <div className="recommendation-detail"><strong>Limitation</strong><span>{limitation}</span></div>
            <ReferenceIds ids={[item.evidence_id]} />
          </article>
        );
      })}
    </div>
  );
}

function RecommendationList({ recommendations = [] }) {
  if (!recommendations.length) return <p className="report-empty-value">No recommendations were returned.</p>;
  return (
    <div className="recommendation-list">
      {recommendations.map((item) => (
        <article className="recommendation-card" key={item.recommendation_id}>
          <div className="recommendation-card-heading">
            <div><span className="recommendation-category">{humanize(item.category)}</span><h4>{item.title || item.action || "Recommendation"}</h4></div>
            <span className={`severity-pill severity-${item.priority === "critical" ? "critical" : item.priority === "high" ? "high" : item.priority === "low" ? "low" : "medium"}`}>{item.priority_code || humanize(item.priority)}</span>
          </div>
          <p><strong>Action:</strong> {item.description || item.action || "No action details provided."}</p>
          {item.rationale && <div className="recommendation-detail"><strong>Why</strong><span>{item.rationale}</span></div>}
          {item.expected_impact && <div className="recommendation-detail"><strong>Expected impact</strong><span>{item.expected_impact}</span></div>}
          {(item.implementation_risk || item.risk_or_caution) && <div className="recommendation-detail"><strong>Risk</strong><span>{item.implementation_risk || item.risk_or_caution}</span></div>}
          {item.verification_steps?.length > 0 && <div className="recommendation-detail"><strong>Verification</strong>{renderList(item.verification_steps)}</div>}
          <div className="recommendation-card-footer">
            <span>{humanize(item.urgency)}</span>
            {item.requires_human_approval && <span>Human approval required</span>}
            <ReferenceIds ids={item.supporting_evidence_ids} />
          </div>
        </article>
      ))}
    </div>
  );
}

export default function RCAReport({ report }) {
  const [copied, setCopied] = useState(false);
  const [copyError, setCopyError] = useState("");
  const rca = report?.root_cause_analysis;
  const finding = rca?.primary_finding;
  const confirmed = rca?.root_cause_status === "confirmed" && Boolean(finding);

  async function onCopy() {
    try {
      await navigator.clipboard.writeText(JSON.stringify(report, null, 2));
      setCopied(true);
      setCopyError("");
      window.setTimeout(() => setCopied(false), 1800);
    } catch (error) {
      setCopyError(`Could not copy report: ${error.message}`);
    }
  }

  if (!report) {
    return <EmptyState title="No investigation report returned" description="A structured report is available after the backend completes an investigation." />;
  }

  const summary = report.executive_summary;
  const overview = report.incident_overview;
  const evidenceAnalysis = report.evidence_analysis;
  const conclusion = report.conclusion;
  const specialistFindings = (evidenceAnalysis?.groups || [])
    .flatMap((group) => group.observations || []);
  const supervisorDecision = report.supervisor_decision;
  const allHypotheses = [...(rca?.alternative_hypotheses || []), ...(rca?.hypotheses || [])]
    .filter((item, index, list) => list.findIndex((candidate) => candidate.hypothesis_id === item.hypothesis_id) === index);
  const evidenceHypotheses = allHypotheses
    .filter((item) => item.basis !== "service_symptom_context")
    .sort((left, right) => (right.confidence ?? -1) - (left.confidence ?? -1));
  const contextHypotheses = allHypotheses
    .filter((item) => item.basis === "service_symptom_context")
    .sort((left, right) => (left.diagnostic_priority ?? Number.MAX_SAFE_INTEGER) - (right.diagnostic_priority ?? Number.MAX_SAFE_INTEGER));
  const missingEvidence = rca?.evidence_gaps || evidenceAnalysis?.missing_information || report.evidence_gaps || [];

  return (
    <article className="panel rca-report">
      <header className="report-header">
        <div>
          <div className="eyebrow">STRUCTURED INVESTIGATION REPORT</div>
          <h2>{summary?.title || overview?.title || report.title || "Investigation report"}</h2>
          <p>{report.report_id || report.incident_id || overview?.incident_id || "Report ID unavailable"} · Generated {formatDate(report.generated_at)}</p>
        </div>
        <div className="heading-actions no-print">
          <button type="button" className="button button-secondary" onClick={onCopy}><Copy size={14} />{copied ? "Copied" : "Copy report"}</button>
          <button type="button" className="button button-secondary" onClick={() => window.print()}><Printer size={14} />Print / PDF</button>
        </div>
      </header>
      {copyError && <p className="field-error no-print">{copyError}</p>}

      <section className={`root-cause-card ${confirmed ? "root-cause-confirmed" : "root-cause-unverified"}`}>
        <div className="root-cause-heading">
          {confirmed ? <CheckCircle2 size={17} /> : <AlertTriangle size={17} />}
          <strong>{confirmed ? "Confirmed root cause" : finding ? "Probable root-cause candidate (unconfirmed)" : `Root cause ${humanize(rca?.status || "not available")}`}</strong>
        </div>
        {finding ? (
          <div className="root-cause-content">
            <h3>{finding.root_cause}</h3>
            <p>{finding.causal_reasoning}</p>
            <p>{finding.confidence_explanation} · Confidence {formatConfidence(finding.confidence)}</p>
            <ReferenceIds ids={finding.supporting_evidence_ids} />
            {finding.contradicting_evidence_ids?.length > 0 && <div className="report-subsection"><strong>Contradicting evidence</strong><ReferenceIds ids={finding.contradicting_evidence_ids} /></div>}
          </div>
        ) : (
          <p className="root-cause-content">{rca?.analysis_summary || "The backend did not establish a primary root-cause finding."}</p>
        )}
      </section>

      <div className="report-facts">
        <section><span>Report status</span><strong>{humanize(report.report_status)}</strong></section>
        <section><span>Investigation status</span><strong>{humanize(report.investigation_status)}</strong></section>
        <section><span>Incident severity</span><strong>{summary?.severity || overview?.severity || "Not provided"}</strong></section>
        <section><span>RCA confidence</span><strong>{formatConfidence(rca?.overall_confidence)}</strong></section>
      </div>

      <div className="report-sections">
        <section className="report-section">
          <h3>Executive summary</h3>
          <p>{summary?.investigation_outcome || summary?.description || report.incident_summary}</p>
        </section>
        <section className="report-section">
          <h3>Problem investigated</h3>
          <p>{overview?.description || summary?.description || report.incident_summary || "Problem statement unavailable."}</p>
          {overview?.reported_symptoms?.length > 0 && renderList(overview.reported_symptoms)}
        </section>
        <section className="report-section">
          <h3>Impact assessment</h3>
          <p>{summary?.business_impact || "Business and production impact were not established from the available evidence."}</p>
        </section>
        <section className="report-section">
          <h3>Incident overview</h3>
          <p>{overview?.description || summary?.description || report.incident_summary}</p>
          {overview?.affected_services?.length > 0 && <p><strong>Affected services:</strong> {overview.affected_services.join(", ")}</p>}
          {overview?.investigation_scope && <p><strong>Scope:</strong> {overview.investigation_scope}</p>}
        </section>
        <section className="report-section">
          <h3>Investigation conclusion</h3>
          <p>{conclusion?.outcome || summary?.investigation_outcome || "No conclusion was returned."}</p>
          {conclusion?.remaining_uncertainty?.length > 0 && renderList(conclusion.remaining_uncertainty)}
        </section>
        <section className="report-section">
          <h3>Ranked probable causes</h3>
          {finding && <p><strong>Probable, unconfirmed:</strong> {finding.summary}</p>}
          {evidenceHypotheses.length ? evidenceHypotheses.map((item) => <HypothesisDetails key={item.hypothesis_id} hypothesis={item} />) : <p className="report-empty-value">No evidence-supported alternative cause was returned.</p>}
          {contextHypotheses.length > 0 && <><h4>Prioritized diagnostic hypotheses (generic, unconfirmed; ordering is triage, not likelihood)</h4>{contextHypotheses.map((item) => <HypothesisDetails key={item.hypothesis_id} hypothesis={item} />)}</>}
        </section>
        <section className="report-section"><h3>Evidence summary</h3><EvidenceSummary references={report.evidence_references} /></section>
        <section className="report-section">
          <h3>Confirmed facts</h3>
          {renderList(evidenceAnalysis?.confirmed_facts, (item) => item.statement)}
        </section>
        <section className="report-section">
          <h3>Specialist findings</h3>
          {specialistFindings.length ? (
            <ul>{specialistFindings.map((item) => (
              <li key={item.observation_id}>
                <strong>{humanize(item.agent_name)}:</strong> {item.observation}
                <ReferenceIds ids={item.evidence_ids} />
              </li>
            ))}</ul>
          ) : <p className="report-empty-value">No specialist observations were returned.</p>}
        </section>
        <section className="report-section">
          <h3>Supervisor decision</h3>
          {supervisorDecision ? (
            <>
              <p><strong>{humanize(supervisorDecision.decision_status)}</strong> · {humanize(supervisorDecision.evidence_sufficiency)} evidence</p>
              <p>{supervisorDecision.decision_rationale}</p>
              {supervisorDecision.evidence_gaps?.length > 0 && renderList(supervisorDecision.evidence_gaps, (item) => item.description)}
            </>
          ) : <p className="report-empty-value">No supervisor decision was returned.</p>}
        </section>
        <section className="report-section">
          <h3>Historical context</h3>
          {renderList(rca?.historical_context, (item) => item.statement)}
        </section>
        <section className="report-section">
          <h3>Investigation gaps</h3>
          {renderList(missingEvidence, (item) => item.description)}
          {report.investigation_metadata?.errors?.length > 0 && <><strong>Agents or stages with errors</strong>{renderList(report.investigation_metadata.errors)}</>}
          {report.investigation_metadata?.warnings?.length > 0 && <><strong>Warnings</strong>{renderList(report.investigation_metadata.warnings)}</>}
        </section>
        <section className="report-section">
          <h3>Unresolved issues</h3>
          {renderList(report.unresolved_issues)}
        </section>
        <section className="report-section report-recommendations">
          <h3>Recommendations</h3>
          <RecommendationList recommendations={report.recommendations} />
        </section>
        <section className="report-section">
          <h3>Step-by-step troubleshooting &amp; solutions</h3>
          {allHypotheses.length ? allHypotheses.map((item) => <HypothesisDetails key={`plan-${item.hypothesis_id}`} hypothesis={item} />) : <p className="report-empty-value">No hypothesis-specific troubleshooting plan was returned. Use the recommendations and evidence gaps above.</p>}
        </section>
        <section className="report-section">
          <h3>Verification plan</h3>
          {renderList([
            ...allHypotheses.flatMap((item) => item.verification_steps || []),
            ...(report.recommendations || []).flatMap((item) => item.verification_steps || []),
          ])}
        </section>
        <section className="report-section">
          <h3>Final conclusion</h3>
          <p>{conclusion?.outcome || summary?.investigation_outcome || "The investigation did not return a conclusion."}</p>
          <strong>What we know</strong>{renderList(conclusion?.most_important_findings || evidenceAnalysis?.confirmed_facts || [])}
          <strong>What remains unknown</strong>{renderList(conclusion?.remaining_uncertainty || report.unresolved_issues)}
          <strong>Most useful next actions</strong>{renderList(conclusion?.recommended_next_steps || report.recommendations || [], (item) => typeof item === "string" ? item : item?.title || item?.action || "")}
        </section>
        <section className="report-section">
          <h3>Limitations and warnings</h3>
          {renderList([...(report.limitations || []), ...(report.warnings || []), ...(report.missing_sections || []).map((name) => `Missing section: ${name}`)])}
        </section>
      </div>

      <details className="raw-report no-print">
        <summary>View raw structured report</summary>
        <pre className="report-json">{JSON.stringify(report, null, 2)}</pre>
      </details>
    </article>
  );
}
