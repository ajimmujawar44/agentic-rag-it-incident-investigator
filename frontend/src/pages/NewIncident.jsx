import { useState } from "react";
import { AlertTriangle, ArrowLeft, ArrowRight, Check, Clock3, FileText, LoaderCircle } from "lucide-react";
import { Link, useNavigate, useOutletContext } from "react-router-dom";
import PageHeader from "../components/common/PageHeader.jsx";
import { createInvestigation, getErrorMessage } from "../services/api.js";
import { toIncidentRequest } from "../utils/incident.js";
import { severityOptions } from "../utils/constants.js";

const initialForm = {
  affected_service: "",
  environment: "",
  severity: "",
  description: "",
  start_time: "",
  end_time: "",
  additional_context: "",
};

export default function NewIncident() {
  const [form, setForm] = useState(initialForm);
  const [errors, setErrors] = useState({});
  const [apiError, setApiError] = useState(null);
  const [submitting, setSubmitting] = useState(false);
  const navigate = useNavigate();
  const { notify } = useOutletContext();

  function update(field, value) {
    setForm((current) => ({ ...current, [field]: value }));
    setErrors((current) => ({ ...current, [field]: "" }));
    setApiError(null);
  }

  async function submit(event) {
    event.preventDefault();
    const { errors: validationErrors, payload } = toIncidentRequest(form);
    setErrors(validationErrors);
    if (!payload) return;

    setSubmitting(true);
    setApiError(null);
    try {
      const { data: report, requestId, investigationId } = await createInvestigation(payload);
      if (!report || typeof report !== "object" || Array.isArray(report)) {
        throw new Error("The backend returned an empty or invalid investigation report.");
      }
      const routeId = investigationId || report.report_id || report.incident_id || "result";
      navigate(`/investigations/${encodeURIComponent(routeId)}`, {
        state: { report, requestId, investigationId },
      });
    } catch (error) {
      const message = getErrorMessage(error);
      setApiError({
        message,
        status: error.status ?? null,
        requestId: error.requestId ?? null,
      });
      notify?.({ type: "error", message });
    } finally {
      setSubmitting(false);
    }
  }

  function clearForm() {
    setForm(initialForm);
    setErrors({});
    setApiError(null);
  }

  return (
    <main className="page-content form-page">
      <PageHeader
        eyebrow="INCIDENT INTAKE"
        title="New investigation"
        description="Provide incident details using the backend IncidentRequest contract. The completed report is saved and can be reopened from investigation history."
        actions={<Link className="button button-secondary" to="/incidents"><ArrowLeft size={15} /> Incidents</Link>}
      />
      <div className="form-layout">
        <form className="panel investigation-form" onSubmit={submit} noValidate>
          <div className="form-section-title"><span className="section-index">01</span><div><h2>Incident details</h2><p>Only fields defined by the backend request schema are submitted.</p></div></div>
          <div className="form-grid">
            <label className="field">
              <span>Affected service <em>Optional</em></span>
              <input value={form.affected_service} onChange={(event) => update("affected_service", event.target.value)} placeholder="e.g. payments-api" maxLength={200} />
            </label>
            <label className="field">
              <span>Severity <em>Optional</em></span>
              <select value={form.severity} onChange={(event) => update("severity", event.target.value)}>
                <option value="">Not specified</option>
                {severityOptions.map((option) => <option key={option.value} value={option.value}>{option.label}</option>)}
              </select>
            </label>
            <label className="field field-wide">
              <span>Incident description <i>*</i></span>
              <textarea
                value={form.description}
                onChange={(event) => update("description", event.target.value)}
                placeholder="Describe the symptoms, impact, and relevant changes..."
                rows={5}
                aria-invalid={Boolean(errors.description)}
                aria-describedby={errors.description ? "description-error" : undefined}
                required
              />
              {errors.description && <small id="description-error" className="field-error">{errors.description}</small>}
            </label>
            <label className="field">
              <span>Environment <em>Optional</em></span>
              <input value={form.environment} onChange={(event) => update("environment", event.target.value)} placeholder="e.g. production" maxLength={100} />
            </label>
            <label className="field">
              <span>Start time <em>Optional</em></span>
              <span className="input-icon-wrap"><Clock3 size={15} /><input type="datetime-local" value={form.start_time} onChange={(event) => update("start_time", event.target.value)} aria-invalid={Boolean(errors.start_time)} /></span>
              {errors.start_time && <small className="field-error">{errors.start_time}</small>}
            </label>
            <label className="field">
              <span>End time <em>Optional</em></span>
              <span className="input-icon-wrap"><Clock3 size={15} /><input type="datetime-local" value={form.end_time} onChange={(event) => update("end_time", event.target.value)} aria-invalid={Boolean(errors.end_time)} /></span>
              {errors.end_time && <small className="field-error">{errors.end_time}</small>}
            </label>
            <label className="field field-wide">
              <span>Additional context <em>Optional</em></span>
              <span className="input-icon-wrap"><FileText size={15} /><input value={form.additional_context} onChange={(event) => update("additional_context", event.target.value)} placeholder="Runbook, change, or ticket reference" maxLength={500} /></span>
              <small className="field-help">Sent as an additional_context.notes value.</small>
            </label>
          </div>
          {apiError && (
            <div className="inline-notice notice-error" role="alert">
              <AlertTriangle size={17} />
              <div>
                <strong>{apiError.status ? `Request failed (HTTP ${apiError.status})` : "Investigation request failed"}</strong>
                <span>{apiError.message}</span>
                {apiError.requestId && <span>Request ID: {apiError.requestId}</span>}
              </div>
            </div>
          )}
          <div className="form-actions">
            <button type="button" className="button button-ghost" onClick={clearForm} disabled={submitting}>Clear form</button>
            <button type="submit" className="button button-primary" disabled={submitting}>
              {submitting ? <><LoaderCircle size={15} className="spin" /> Running investigation</> : <><span>Submit investigation</span><ArrowRight size={15} /></>}
            </button>
          </div>
        </form>
        <aside className="form-aside">
          <section className="panel intake-note">
            <div className="note-icon"><Check size={17} /></div>
            <h3>One coordinated workflow</h3>
            <p>The backend runs its investigation and returns the structured report, evidence, timeline, RCA, and recommendations in one response.</p>
            <div className="note-flow"><span>Incident intake</span><i /><span>Investigation</span><i /><span>Report</span></div>
          </section>
          <section className="panel schema-note">
            <div className="schema-note-header"><Check size={15} /><span>Backend contract connected</span></div>
            <p>POST /api/v1/investigations · Payload follows IncidentRequest. Request correlation ID is shown with the result.</p>
            <Link to="/settings">View integration settings <ArrowRight size={13} /></Link>
          </section>
        </aside>
      </div>
    </main>
  );
}
