# Backend API contract

The frontend uses `VITE_API_BASE_URL` (default `http://127.0.0.1:8000`). These endpoints are read-only except for running an investigation and searching the RAG collection.

| Method | Path | Purpose |
|---|---|---|
| `GET` | `/api/v1/health` | Lightweight application health. |
| `GET` | `/api/v1/ready` | Application readiness; external dependencies are not checked. |
| `GET` | `/api/v1/incidents` | Historical incident records from the source dataset. |
| `GET` | `/api/v1/reports` | Source postmortems from the historical incident dataset. |
| `GET` | `/api/v1/reports/{incident_id}` | One source postmortem by its actual incident ID. |
| `GET` | `/api/v1/rag/status` | Counts and sample records from the persistent Chroma collection. |
| `POST` | `/api/v1/rag/search` | Hybrid retrieval against the existing incident collection. |
| `GET` | `/api/v1/metrics?service_name={service}&limit={limit}` | Read-only operational metrics for one service. |
| `GET` | `/api/v1/metrics/metadata` | Provenance, service coverage, and time range of the local metrics dataset. |
| `GET` | `/api/v1/logs` | Filter processed payment API and Apache application logs by service, level, search text, and time range. |
| `GET` | `/api/v1/mcp/status` | Probe configured stdio MCP servers and return their live status and discovered tools. |
| `POST` | `/api/v1/investigations` | Run an investigation, save its outputs, and return its structured report. |
| `GET` | `/api/v1/investigations` | Search and paginate saved investigation history. |
| `GET` | `/api/v1/investigations/stats` | Read saved investigation counts by severity, status, and service. |
| `GET` | `/api/v1/investigations/{investigation_id}` | Retrieve saved investigation details. |
| `GET` | `/api/v1/investigations/{investigation_id}/report` | Retrieve the structured saved report. |
| `GET` | `/api/v1/investigations/{investigation_id}/evidence` | Retrieve paginated evidence records. |
| `GET` | `/api/v1/investigations/{investigation_id}/agents` | Retrieve recorded agent execution metadata. |
| `GET` | `/api/v1/database/health` | Check whether the configured PostgreSQL database is reachable. |

## Incidents and source postmortems

Incident and report records are read from `backend/data/historical_incidents/raw/incidentdb.jsonl`. The endpoints return source incident IDs, dates, titles, severity, status, services, source URLs, and the original postmortem fields. They do not generate IDs, infer missing status, or synthesize report content. The report list contains historical source postmortems; it is not a persisted history of `POST /investigations` responses.

`GET /api/v1/incidents` and `GET /api/v1/reports` accept optional `search`, `severity`, and `status` filters as applicable, and `limit` (default `500`, range `1`–`500`). `GET /api/v1/reports/{incident_id}` uses the source incident ID and returns `404` when it does not exist.

## Historical knowledge

`GET /api/v1/rag/status` reads the existing `historical_incidents` Chroma collection and reports distinct indexed incidents, chunk count, embedding model, and up to 20 actual indexed source records.

`POST /api/v1/rag/search` accepts `{"query": "...", "top_k": 5}` (`top_k` range `1`–`20`). Results come from the backend hybrid retriever and include the actual source chunk, incident metadata, source URL, and reciprocal-rank-fusion score.

## Metrics

`GET /api/v1/metrics` reads `backend/data/metrics/processed/service_metrics.csv`; it is a static scenario-labeled dataset, not a live monitoring feed. The current source has 500 rows across four services, dated 2026-11-02 10:00 through 12:04 UTC. `GET /api/v1/metrics/metadata` returns the source path, record counts by service, timestamp coverage, and whether evaluation labels exist in the source. It does not expose those labels or their values.

`service_name` is required. `limit` is optional, defaults to `500`, and must be from `1` to `500`. The response is an array of samples ordered oldest to newest. Each sample contains the source `timestamp`, `service_name`, and available numeric fields: `cpu_usage_percent`, `memory_usage_percent`, `request_count`, `error_count`, `avg_latency_ms`, `active_connections`, `db_connections`, and `disk_usage_percent`. These values should not be interpreted as current production telemetry.

## Logs

`GET /api/v1/logs` searches the processed payment API and Apache log CSV files. Optional filters are `service`, `level`, `search`, `from`, and `to`; `limit` defaults to `500` and must be from `1` to `500`. Results are sorted newest first and contain normalized timestamp, level, source-derived service, message, and source filename fields. `WARN` is normalized to `WARNING`; source levels such as Apache `NOTICE` remain available. No log records are fabricated.

The endpoint uses the same filtered dataset reader as the metrics MCP tools. Evaluation-only fields such as `scenario_label` and `is_anomaly` are not returned. Timestamps retain the source dataset's string representation and timezone information, if any.

## MCP servers

`GET /api/v1/mcp/status` creates temporary backend-managed stdio sessions for each configured MCP server, discovers tools and resources, returns each server's connection/discovery status and tool input schema, then closes the sessions. It does not execute tools or report a fabricated last-successful-call timestamp. A server connection or discovery failure is returned for that server while other server results remain available.

## Investigations

The `POST /api/v1/investigations` request follows the backend `IncidentRequest` schema: required `description`, with optional `incident_id`, `affected_service`, `environment`, `severity`, `start_time`, `end_time`, and `additional_context`. The response body remains the structured `InvestigationReport`. Requests and responses use `X-Request-ID` for correlation; the backend returns a generated ID when none is supplied. Successful responses also include a UUID `X-Investigation-ID` header for the persisted record.

Investigation requests, the validated report, aggregated evidence, and available agent execution metadata are stored transactionally in PostgreSQL. Configure the backend with `DATABASE_URL` or all of `POSTGRES_HOST`, `POSTGRES_PORT`, `POSTGRES_DB`, `POSTGRES_USER`, and `POSTGRES_PASSWORD`. Apply schema migrations from the `backend` directory with `py -3.11 -m alembic upgrade head`; check connectivity with `GET /api/v1/database/health`. When PostgreSQL is not configured, history endpoints return a service-unavailable response and investigation requests fail explicitly rather than appearing saved.

`GET /api/v1/investigations` accepts `page` (1-based), `page_size` (1–100), `search`, `service_name`, `severity`, `status`, `date_from`, `date_to`, and `has_report`. `GET /api/v1/investigations/stats` accepts the optional date range. Evidence is paginated with `page` and `page_size`; agent runs return their recorded status, duration, and available safe metadata. The frontend's `sessionStorage` cache is only a same-tab fallback; persisted history and reports are restored from PostgreSQL.

Historical source postmortems remain separate from generated investigation reports. Use `/reports/source` in the frontend to browse those source records.
