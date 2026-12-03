# Final End-to-End Acceptance Report

**Result: PARTIAL PASS**

**Run date:** 2026-11-18
**Scope:** Read-only synthetic incident investigation through the existing React UI and FastAPI backend. No application or backend business-logic files were changed for this acceptance run.

## Executive result

The local frontend loaded, reported the API as connected, submitted a real synthetic incident, and rendered the backend's structured response. The POST returned HTTP 200 with a correlation ID. The report was partial: local log, metrics, and historical RAG evidence were returned, but Prometheus target retrieval and Grafana queries were unavailable, and model-backed supervisor review and report narration failed. The deterministic supervisor required more evidence, so no RCA or recommendations were produced. No remediation was run.

The actual response, including the submitted request, is preserved in [the sanitized live report artifact](./artifacts/live-investigation-report-d303389f4ab65767a4446f6e-20261118T105355427383Z.json). Configured secrets, sensitive identifier fields, and evaluation-label fields were checked and are not present in the artifact.

## Incident submitted

Submitted through the React incident form:

- **Incident:** Synthetic production `payment-api` incident describing intermittent HTTP 5xx responses, timeouts, and user-reported latency; the cause was explicitly left unverified.
- **Severity/environment:** `SEV-2` / `production`.
- **Context:** Synthetic, read-only acceptance test; recommendations were not to be executed.
- **Time window:** Not supplied.
- **Backend-generated incident ID:** `INV-893ee61f7c774f51a66af04cf4c27881`.
- **Report ID:** `investigation-report:d303389f4ab65767a4446f6e`.
- **Generated:** `2026-11-18T10:52:56.739201Z`.

The saved response validates as the backend `InvestigationReport` schema. The API correlation ID was present and is preserved in the artifact.

## Integration and browser verification

| Check | Result |
|---|---|
| `GET /api/v1/health` | HTTP 200; returned `status: ok`. |
| `GET /api/v1/ready` | HTTP 200; returned `status: ready`; external dependencies are explicitly not checked by this endpoint. |
| OpenAPI routes | Included `/api/v1/health`, `/api/v1/ready`, and `/api/v1/investigations`. |
| Frontend CORS preflight | HTTP 200 for `http://127.0.0.1:5173`. |
| Frontend page | Loaded in the browser; API status displayed Connected. |
| Real form submission | HTTP 200; frontend navigated to and rendered the returned report. |
| Report UI | Rendered the investigation summary, timeline, evidence explorer, RCA, recommendations, limitations, and partial/empty states. The evidence explorer displayed 97 current-source references and 5 historical references. |
| Screenshot | A browser screenshot of the rendered report was captured during this run and is attached in the task session. |

The “current” label denotes the evidence source classification; it does not establish that the underlying records are fresh.

## Actual investigation result

The workflow returned five specialist observations and 102 evidence references:

| Source | Evidence references |
|---|---:|
| Application logs | 33 |
| Service metrics | 64 |
| Historical RAG | 5 |
| Prometheus | 0 usable |
| Grafana | 0 usable |

Historical RAG retrieved five chunks. The log specialist returned 33 distinct records, and the metrics specialist returned 64 operational records. The metrics MCP server and agent exclude `scenario_label` and `is_anomaly`; neither evaluation field appeared in the tool response or saved report artifact.

The report status and investigation status were both `partial`; the supervisor decision was `needs_more_evidence`. The response contained 9 evidence gaps and 9 warnings. It had no timeline events, no RCA result, and no recommendations. The report explicitly states that a root cause was not established.

### Data and freshness limits

- The payment log dataset contains 5,000 rows dated **2026-10-01 through 2026-10-31**.
- The `payment-api` metrics dataset contains 125 rows dated **2026-11-02 10:00 through 12:04 UTC**.
- At run time, these local datasets were respectively about 18 and 16 days old. Because no incident time window was supplied, the report could not assess recency against the incident.
- The supervisor reported no relevant current service-metrics evidence and used deterministic evidence policy. Two specialist observations lacked valid evidence citations and were not treated as verified facts.

These are dataset coverage dates, not proof that the synthetic incident occurred during those periods.

### MCP and model outcomes

All four configured stdio MCP servers connected and exposed tools/resources:

| Server | Tools | Resources | Observed outcome |
|---|---:|---:|---|
| Log | 4 | 1 | Read-only recent-log smoke call succeeded; investigation returned 33 records. The dataset uses `WARN`, which the log-level filter does not accept as `WARNING`. |
| Metrics | 8 | 1 | Read-only `payment-api` metrics smoke call succeeded; evaluation-only fields were absent. |
| Prometheus | 5 | 1 | Health/build-info call succeeded. During investigation, target retrieval returned HTTP 404; no usable Prometheus evidence was produced. No active alerts alone was not treated as proof of health. |
| Grafana | 6 | 1 | Health call returned HTTP 404. Dashboard search, alert-rule, and alert-instance calls returned HTTP 503; no usable Grafana evidence was produced. |

Historical RAG returned evidence and context. Model-backed supervisor review and report narration each failed with a generic exception; the application used deterministic evidence-grounded fallbacks. The report did not disclose provider exception details.

## Test and build results

- **Frontend tests:** `npm test -- --reporter=default` — **13 passed**.
- **Frontend production build:** `npm run build` — **passed**.
- **Lint:** No lint script is configured.
- **TypeScript:** No TypeScript configuration is present.
- **Backend suite:** `python -m pytest -q` — **508 passed, 8 failed**.
  - Seven failures are in `tests/test_chunking.py`; the chunker returned no chunks after `HistoricalIncidentChunkerError`. These match the previously noted chunking failure area.
  - The remaining failure is `test_only_versioned_health_and_investigation_routes_are_registered`. It inspects `api.routes` for eager `.path` values. With FastAPI 0.162.0, included routers appear there as `_IncludedRouter` entries without `.path`; the OpenAPI paths and live HTTP routes were present and working. The test also fails when run alone.
  - The suite emitted existing pytest-asyncio, Pydantic settings, and LangChain deprecation warnings.
- **Report validation and privacy check:** `InvestigationReport` validation passed; no configured secret values, sensitive identifier keys, or evaluation-label keys were found in the saved artifact.

## Limitations and deliverables

- Monitoring API failures and stale local evidence prevented a supported RCA; no recommendations were generated. No remediation was executed.
- The API does not provide external dependency readiness or persistent investigation history. The report artifact was saved locally because the frontend displays the response but has no backend history endpoint.
- HTTP 500/504 failure injection was not performed during this live run.
- This run added only this Markdown report and the JSON artifact; it did not modify application code or backend business logic.
