import { useState } from "react";
import { Activity, ArrowRight, KeyRound, ShieldCheck } from "lucide-react";
import { getErrorMessage } from "../../services/api.js";

export default function LoginScreen({ onLogin }) {
  const [accessCode, setAccessCode] = useState("");
  const [errorMessage, setErrorMessage] = useState("");
  const [submitting, setSubmitting] = useState(false);

  async function submit(event) {
    event.preventDefault();
    if (submitting || accessCode.length === 0) return;

    setErrorMessage("");
    setSubmitting(true);
    try {
      await onLogin(accessCode);
      setAccessCode("");
    } catch (error) {
      if (error?.status === 401) {
        setErrorMessage("The access code was not accepted. Please check it and try again.");
      } else if (error?.status === 429) {
        setErrorMessage("Too many sign-in attempts. Please wait before trying again.");
      } else {
        setErrorMessage(getErrorMessage(error));
      }
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <main className="auth-screen">
      <div className="auth-glow auth-glow-one" aria-hidden="true" />
      <div className="auth-glow auth-glow-two" aria-hidden="true" />
      <section className="auth-card" aria-labelledby="auth-title">
        <div className="auth-intro">
          <div className="auth-brand">
            <span className="auth-brand-mark"><Activity size={20} strokeWidth={2.2} /></span>
            <span><strong>sentinel</strong><small>INCIDENT INTELLIGENCE</small></span>
          </div>
          <div className="auth-intro-copy">
            <span className="auth-eyebrow"><i /> SECURE DEMO WORKSPACE</span>
            <h1>Clarity when systems are under pressure.</h1>
            <p>Investigate incidents, connect operational signals, and review evidence in one focused workspace.</p>
          </div>
          <div className="auth-assurance">
            <ShieldCheck size={16} />
            <span>Protected access for this demonstration</span>
          </div>
        </div>

        <div className="auth-form-panel">
          <div className="auth-form-heading">
            <span className="auth-form-icon"><KeyRound size={17} /></span>
            <span className="auth-eyebrow">WELCOME BACK</span>
            <h2 id="auth-title">Sign in to continue</h2>
            <p>Enter the demo access code to open the incident workspace.</p>
          </div>
          <form className="auth-form" onSubmit={submit}>
            <label htmlFor="demo-access-code">Demo access code</label>
            <div className="auth-input-wrap">
              <KeyRound size={16} aria-hidden="true" />
              <input
                autoComplete="current-password"
                autoFocus
                id="demo-access-code"
                name="access_code"
                onChange={(event) => setAccessCode(event.target.value)}
                placeholder="Enter your access code"
                required
                type="password"
                value={accessCode}
              />
            </div>
            {errorMessage && <p className="auth-error" role="alert">{errorMessage}</p>}
            <button className="button button-primary auth-submit" disabled={submitting || !accessCode} type="submit">
              {submitting ? "Verifying access…" : "Continue to workspace"}
              {!submitting && <ArrowRight size={15} />}
            </button>
            <p className="auth-form-note">Your sign-in token stays in memory and expires automatically.</p>
          </form>
        </div>
      </section>
      <p className="auth-footer">Agentic RAG IT Incident Investigator</p>
    </main>
  );
}
