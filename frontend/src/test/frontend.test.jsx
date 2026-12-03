import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { AxiosError, AxiosHeaders } from "axios";
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, Outlet, Route, Routes } from "react-router-dom";
import DownloadPdfButton from "../components/investigation/DownloadPdfButton.jsx";
import EvidencePanel from "../components/investigation/EvidencePanel.jsx";
import RCAReport from "../components/investigation/RCAReport.jsx";
import HistoricalKnowledge from "../pages/HistoricalKnowledge.jsx";
import Incidents from "../pages/Incidents.jsx";
import InvestigationHistory from "../pages/InvestigationHistory.jsx";
import InvestigationResult from "../pages/InvestigationResult.jsx";
import LogExplorer from "../pages/LogExplorer.jsx";
import MCPServers from "../pages/MCPServers.jsx";
import MetricsExplorer from "../pages/MetricsExplorer.jsx";
import NewIncident from "../pages/NewIncident.jsx";
import HistoricalReports from "../pages/HistoricalReports.jsx";
import ReportDetail from "../pages/ReportDetail.jsx";
import Reports from "../pages/Reports.jsx";
import { apiClient, checkBackendHealth, createInvestigation, downloadInvestigationReportPdf, getInvestigationReport, getInvestigations } from "../services/api.js";
import { classifyEvidence } from "../utils/evidence.js";
import { toIncidentRequest, validateIncidentRequest } from "../utils/incident.js";

const originalAdapter = apiClient.defaults.adapter;
let adapterHandler;
let lastConfig;

function installAdapter(handler) {
  adapterHandler = handler;
  apiClient.defaults.adapter = async (config) => {
    lastConfig = config;
    const outcome = await adapterHandler(config);
    if (outcome.error) {
      throw new AxiosError(
        outcome.error.message || "Request failed",
        outcome.error.code || "ERR_BAD_REQUEST",
        config,
        outcome.error.request || null,
        outcome.error.response
          ? { ...outcome.error.response, config, headers: outcome.error.response.headers || {} }
          : null,
      );
    }
    return {
      data: outcome.data,
      status: outcome.status || 200,
      statusText: "OK",
      headers: outcome.headers || {},
      config,
    };
  };
}

function ContextLayout() {
  return <Outlet context={{ notify: vi.fn() }} />;
}

const reportFixture = {
  report_id: "report-test-1",
  incident_id: "incident-test-1",
  title: "Checkout latency",
  report_status: "partial",
  investigation_status: "partial",
  incident_summary: "Checkout requests became slow.",
  generated_at: "2026-01-02T03:04:05Z",
  executive_summary: {
    title: "Checkout latency",
    investigation_outcome: "Database connection saturation is the primary cause.",
    description: "Checkout requests became slow.",
  },
  incident_overview: {
    title: "Checkout latency",
    description: "Checkout requests became slow.",
    affected_services: ["checkout-api"],
    investigation_scope: "Current incident",
  },
  conclusion: { outcome: "Probable cause candidate remains unconfirmed.", root_cause_established: false },
  timeline: [{
    event_id: "event-1",
    timestamp: "2026-01-02T03:00:00Z",
    description: "Database connection pool reached capacity.",
    affected_service: "checkout-api",
    source: "service_metrics",
    evidence_classification: "current",
    evidence_ids: ["ev-current-1"],
    finding_ids: [],
  }],
  evidence_references: [
    {
      evidence_id: "ev-current-1",
      source_type: "service_metrics",
      source_classification: "current",
      source_name: "checkout metrics",
      description: "Connection pool utilization reached 100%.",
      affected_service: "checkout-api",
    },
    {
      evidence_id: "ev-history-1",
      source_type: "historical_rag",
      source_classification: "historical",
      source_name: "prior incident",
      description: "A previous deployment caused elevated latency.",
    },
  ],
  evidence_analysis: { confirmed_facts: [], missing_information: [] },
  root_cause_analysis: {
    status: "completed",
    root_cause_status: "probable",
    overall_confidence: 0.82,
    analysis_summary: "A supported primary finding was identified.",
    primary_finding: {
      finding_id: "finding-1",
      root_cause: "Database connection pool saturation",
      causal_reasoning: "Connection exhaustion aligns with the latency increase.",
      confidence_explanation: "Current metrics support this cause.",
      confidence: 0.82,
      supporting_evidence_ids: ["ev-current-1"],
      contradicting_evidence_ids: [],
    },
    alternative_hypotheses: [],
    historical_context: [],
    evidence_gaps: [],
  },
  recommendations: [{
    recommendation_id: "rec-1",
    title: "Review connection pool capacity",
    description: "Compare configured pool limits with expected peak demand.",
    category: "corrective",
    priority: "high",
    urgency: "within_24_hours",
    supporting_evidence_ids: ["ev-current-1"],
    verification_steps: ["Confirm pool utilization remains below the service limit."],
  }],
  unresolved_issues: [],
  warnings: [],
  limitations: [],
  missing_sections: [],
};

beforeEach(() => {
  apiClient.defaults.adapter = originalAdapter;
  sessionStorage.clear();
});

afterEach(() => {
  cleanup();
  apiClient.defaults.adapter = originalAdapter;
  adapterHandler = null;
  lastConfig = null;
});

describe("incident request validation", () => {
  it("requires a nonblank description and rejects an inverted time range", () => {
    expect(validateIncidentRequest({ description: "  " })).toEqual({
      description: "Describe the incident symptoms.",
    });
    expect(validateIncidentRequest({
      description: "Latency increased",
      start_time: "2026-01-02T10:00",
      end_time: "2026-01-02T09:00",
    })).toHaveProperty("end_time");
  });

  it("maps only IncidentRequest fields and nests notes as additional context", () => {
    const { errors, payload } = toIncidentRequest({
      description: "  Checkout requests are slow  ",
      affected_service: " checkout-api ",
      environment: " production ",
      severity: "SEV-2",
      start_time: "2026-01-02T09:00",
      end_time: "",
      additional_context: "deploy 42",
    });
    expect(errors).toEqual({});
    expect(payload).toEqual({
      description: "Checkout requests are slow",
      affected_service: "checkout-api",
      environment: "production",
      severity: "SEV-2",
      start_time: new Date("2026-01-02T09:00").toISOString(),
      additional_context: { notes: "deploy 42" },
    });
    expect(payload).not.toHaveProperty("title");
  });
});

describe("FastAPI integration", () => {
  it("posts the schema payload and reads the response correlation ID", async () => {
    installAdapter((config) => ({
      data: reportFixture,
      headers: new AxiosHeaders({
        "x-request-id": "server-request-123",
        "x-investigation-id": "5e8b3c18-cd69-4f4b-8eac-0c89344da182",
      }),
    }));
    const result = await createInvestigation({ description: "Checkout is slow" });
    expect(result.data).toEqual(reportFixture);
    expect(result.requestId).toBe("server-request-123");
    expect(result.investigationId).toBe("5e8b3c18-cd69-4f4b-8eac-0c89344da182");
    expect(lastConfig.url).toBe("/api/v1/investigations");
    expect(lastConfig.headers["X-Request-ID"]).toBeTruthy();
    expect(JSON.parse(lastConfig.data)).toEqual({ description: "Checkout is slow" });
  });

  it("downloads a saved report PDF using the server-provided filename", async () => {
    const pdfBlob = new Blob(["%PDF-1.4 test"], { type: "application/pdf" });
    installAdapter((config) => ({
      data: pdfBlob,
      headers: new AxiosHeaders({
        "content-disposition": 'attachment; filename="incident_report_checkout_20260102.pdf"',
      }),
    }));

    const result = await downloadInvestigationReportPdf("5e8b3c18-cd69-4f4b-8eac-0c89344da182");

    expect(result).toEqual({
      blob: pdfBlob,
      filename: "incident_report_checkout_20260102.pdf",
    });
    expect(lastConfig.url).toBe(
      "/api/v1/investigations/5e8b3c18-cd69-4f4b-8eac-0c89344da182/report/pdf",
    );
    expect(lastConfig.responseType).toBe("blob");
  });

  it.each([
    [422, "Request validation failed."],
    [500, "An internal server error occurred."],
    [504, "The investigation workflow timed out."],
  ])("exposes HTTP %s errors and their correlation IDs", async (status, detail) => {
    const requestId = `request-${status}`;
    installAdapter(() => ({
      error: {
        response: {
          status,
          data: { detail, request_id: requestId },
          headers: { "x-request-id": requestId },
        },
      },
    }));
    await expect(createInvestigation({ description: "A valid description" })).rejects.toMatchObject({
      status,
      requestId,
      message: detail,
    });
  });

  it("reports backend unavailability and checks both health endpoints", async () => {
    installAdapter((config) => {
      if (config.url.endsWith("/api/v1/health")) {
        return { data: { status: "ok", application: "Incident API", version: "1.0" } };
      }
      if (config.url.endsWith("/api/v1/ready")) {
        return { data: { status: "ready", application: "Incident API", version: "1.0", external_dependencies: "not_checked" } };
      }
      return { error: { message: "Network Error", code: "ERR_NETWORK", request: {} } };
    });
    await expect(createInvestigation({ description: "A valid description" })).rejects.toMatchObject({
      message: expect.stringContaining("Could not reach the backend"),
    });
    const result = await checkBackendHealth();
    expect(result.status).toBe("connected");
    expect(result.health.status).toBe("ok");
    expect(result.readiness.status).toBe("ready");
  });
});

describe("saved report PDF download control", () => {
  it("creates a browser download and reports loading completion", async () => {
    const user = userEvent.setup();
    const originalCreateDescriptor = Object.getOwnPropertyDescriptor(URL, "createObjectURL");
    const originalRevokeDescriptor = Object.getOwnPropertyDescriptor(URL, "revokeObjectURL");
    const createObjectURL = vi.fn(() => "blob:incident-report");
    const revokeObjectURL = vi.fn();
    Object.defineProperty(URL, "createObjectURL", { configurable: true, value: createObjectURL });
    Object.defineProperty(URL, "revokeObjectURL", { configurable: true, value: revokeObjectURL });
    const click = vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => {});
    installAdapter(() => ({
      data: new Blob(["%PDF-1.4 test"], { type: "application/pdf" }),
      headers: new AxiosHeaders({
        "content-disposition": 'attachment; filename="incident_report_saved.pdf"',
      }),
    }));

    try {
      render(<DownloadPdfButton investigationId="5e8b3c18-cd69-4f4b-8eac-0c89344da182" />);
      await user.click(screen.getByRole("button", { name: "Download PDF Report" }));

      await waitFor(() => {
        expect(click).toHaveBeenCalledOnce();
        expect(revokeObjectURL).toHaveBeenCalledWith("blob:incident-report");
      }, { timeout: 3000 });
      expect(createObjectURL).toHaveBeenCalledOnce();
    } finally {
      click.mockRestore();
      if (originalCreateDescriptor) {
        Object.defineProperty(URL, "createObjectURL", originalCreateDescriptor);
      } else {
        delete URL.createObjectURL;
      }
      if (originalRevokeDescriptor) {
        Object.defineProperty(URL, "revokeObjectURL", originalRevokeDescriptor);
      } else {
        delete URL.revokeObjectURL;
      }
    }
  });
});

describe("evidence classification", () => {
  it("keeps historical and current references separate using backend classification", () => {
    const refs = [
      { evidence_id: "live", source_classification: "current" },
      { evidence_id: "past", source_classification: "historical" },
      { evidence_id: "unknown", source_type: "historical_rag" },
    ];
    expect(classifyEvidence(refs)).toEqual({
      current: [refs[0]],
      historical: [refs[1]],
    });
  });

  it("renders evidence only in the matching classification tab", async () => {
    const user = userEvent.setup();
    render(<EvidencePanel evidence={reportFixture.evidence_references} />);
    expect(screen.getByText("checkout metrics")).toBeInTheDocument();
    expect(screen.queryByText("prior incident")).not.toBeInTheDocument();
    await user.click(screen.getByRole("tab", { name: /Historical evidence/ }));
    expect(screen.getByText("prior incident")).toBeInTheDocument();
    expect(screen.queryByText("checkout metrics")).not.toBeInTheDocument();
  });
});

describe("report, RCA, and recommendations", () => {
  it("renders the structured report RCA, evidence references, and recommendation details", () => {
    render(<RCAReport report={reportFixture} />);
    expect(screen.getByText("Database connection pool saturation")).toBeInTheDocument();
    const rootCause = screen.getByText("Probable root-cause candidate (unconfirmed)", { selector: "strong" }).closest("section");
    expect(within(rootCause).getByText(/Current metrics support this cause/)).toBeInTheDocument();
    expect(screen.getAllByText("Review connection pool capacity").length).toBeGreaterThan(0);
    expect(screen.getAllByText("Confirm pool utilization remains below the service limit.").length).toBeGreaterThan(0);
    expect(screen.getByText("Business and production impact were not established from the available evidence.")).toBeInTheDocument();
    expect(screen.getAllByText("Partial", { selector: ".report-facts strong" })).toHaveLength(2);
  });

  it("renders prioritized context-only hypotheses and partial-investigation guidance without fake confidence", () => {
    const report = {
      ...reportFixture,
      evidence_references: [],
      executive_summary: {
        ...reportFixture.executive_summary,
        investigation_outcome: "No confirmed root cause was established.",
        business_impact: null,
      },
      conclusion: {
        outcome: "The root cause remains unconfirmed.",
        root_cause_established: false,
        most_important_findings: ["The service was reported slow; no current evidence was returned."],
        remaining_uncertainty: ["Current service telemetry was unavailable."],
        recommended_next_steps: ["Collect timestamped current observations."],
      },
      root_cause_analysis: {
        status: "insufficient_evidence",
        root_cause_status: "unconfirmed",
        overall_confidence: null,
        analysis_summary: "No current evidence supports a root cause.",
        hypotheses: [{
          hypothesis_id: "context-latency",
          description: "A request-path delay could contribute to the reported latency; this is not an observed cause.",
          basis: "service_symptom_context",
          status: "unresolved",
          confidence: null,
          diagnostic_priority: 1,
          diagnostic_rationale: "Generic symptom-context triage only.",
          missing_evidence: ["Time-aligned current latency observations."],
          diagnostic_steps: ["Compare current request latency with the reported interval."],
          diagnostic_commands: [],
          conditional_solution: "If measurements localize the delay, prepare a service-specific proposal for human review.",
          risk: "Do not change systems based on this unconfirmed possibility.",
          verification_steps: ["Verify with new, time-aligned current observations."],
          supporting_evidence_ids: [],
          contradicting_evidence_ids: [],
        }],
        alternative_hypotheses: [],
        historical_context: [],
        evidence_gaps: [],
      },
      recommendations: [{
        recommendation_id: "diagnostic-context",
        title: "Collect current service observations",
        description: "Collect authorized read-only timestamped observations.",
        rationale: "Current evidence is unavailable.",
        expected_impact: "May narrow the investigation; recovery is not guaranteed.",
        implementation_risk: "Do not make changes based on generic possibilities.",
        category: "diagnostic",
        priority: "medium",
        priority_code: "P2",
        urgency: "within_24_hours",
        supporting_evidence_ids: [],
        verification_steps: ["Confirm observations are current."],
      }],
    };

    render(<RCAReport report={report} />);

    expect(screen.getByText(/Prioritized diagnostic hypotheses/)).toBeInTheDocument();
    expect(screen.getAllByText(/Not assigned/).length).toBeGreaterThan(0);
    expect(screen.getAllByText("Compare current request latency with the reported interval.").length).toBeGreaterThan(0);
    expect(screen.getAllByText(/prepare a service-specific proposal for human review/).length).toBeGreaterThan(0);
    expect(screen.getAllByText("Do not change systems based on this unconfirmed possibility.").length).toBeGreaterThan(0);
    expect(screen.getAllByText("Verify with new, time-aligned current observations.").length).toBeGreaterThan(0);
    expect(screen.getByText("P2")).toBeInTheDocument();
    expect(screen.queryByText(/NaN/)).not.toBeInTheDocument();
    expect(screen.queryByText("Confirmed root cause", { selector: "strong" })).not.toBeInTheDocument();
  });

  describe("MCP server discovery", () => {
    it("renders backend-discovered servers, tools, schemas, and connection failures", async () => {
      const user = userEvent.setup();
      installAdapter((config) => {
        if (config.url === "/api/v1/mcp/servers") {
          return {
            data: {
              servers: [
                { name: "log", transport: "stdio" },
                { name: "prometheus", transport: "stdio" },
              ],
            },
          };
        }
        if (config.url === "/api/v1/mcp/status/log") {
          return {
            data: {
              name: "log",
              status: "connected",
              transport: "stdio",
              resource_count: 1,
              tools: [{
                name: "search_logs",
                description: "Search application logs.",
                input_schema: {
                  type: "object",
                  properties: { service_name: { type: "string" } },
                  required: ["service_name"],
                },
              }],
            },
          };
        }
        expect(config.url).toBe("/api/v1/mcp/status/prometheus");
        return {
          data: {
            name: "prometheus",
            status: "failed",
            transport: "stdio",
            resource_count: 0,
            tools: [],
            error: "Could not connect to prometheus MCP server (RuntimeError).",
          },
        };
      });

      render(<MCPServers />);

      expect(await screen.findByText("log MCP Server")).toBeInTheDocument();
      expect(screen.getByText("connected")).toBeInTheDocument();
      expect(screen.getByText("failed")).toBeInTheDocument();
      expect(screen.getByText(/Could not connect to prometheus/)).toBeInTheDocument();
      await user.click(screen.getByRole("button", { name: /search_logs/ }));
      expect(screen.getByText("Search application logs.")).toBeInTheDocument();
      expect(screen.getByText(/"service_name":/)).toBeInTheDocument();
      expect(screen.getByText(/does not execute them/)).toBeInTheDocument();
    });

    it("renders configured cards immediately and updates each server independently", async () => {
      const user = userEvent.setup();
      let releaseSlowServer;
      const slowResponse = new Promise((resolve) => {
        releaseSlowServer = resolve;
      });
      installAdapter((config) => {
        if (config.url === "/api/v1/mcp/servers") {
          return {
            data: {
              servers: [
                { name: "log", transport: "stdio" },
                { name: "metrics", transport: "stdio" },
              ],
            },
          };
        }
        if (config.url === "/api/v1/mcp/status/log") {
          return {
            data: {
              name: "log",
              status: "connected",
              transport: "stdio",
              resource_count: 0,
              tools: [{
                name: "search_logs",
                description: "Fast log tool result.",
                input_schema: { type: "object", properties: {} },
              }],
            },
          };
        }
        expect(config.url).toBe("/api/v1/mcp/status/metrics");
        return slowResponse;
      });

      render(<MCPServers />);

      expect(await screen.findByText("log MCP Server")).toBeInTheDocument();
      expect(screen.getByText("metrics MCP Server")).toBeInTheDocument();
      await user.click(screen.getByRole("button", { name: /search_logs/ }));
      expect(await screen.findByText("Fast log tool result.")).toBeInTheDocument();
      expect(screen.getByText("Checking available tools…")).toBeInTheDocument();

      releaseSlowServer({
        data: {
          name: "metrics",
          status: "connected",
          transport: "stdio",
          resource_count: 0,
          tools: [{
            name: "get_latest_metrics",
            description: "Slow metrics tool result.",
            input_schema: { type: "object", properties: {} },
          }],
        },
      });

      await user.click(await screen.findByRole("button", { name: /get_latest_metrics/ }));
      expect(await screen.findByText("Slow metrics tool result.")).toBeInTheDocument();
    });
  });

  it("describes partial reports with no established root cause without inventing one", () => {
    render(<RCAReport report={{
      ...reportFixture,
      root_cause_analysis: { status: "insufficient_evidence", primary_finding: null, analysis_summary: "More data is required." },
      recommendations: [],
    }} />);
    expect(screen.getByText("Root cause Insufficient Evidence")).toBeInTheDocument();
    expect(screen.getByText("More data is required.")).toBeInTheDocument();
    expect(screen.queryByRole("heading", { name: "Database connection pool saturation" })).not.toBeInTheDocument();
    expect(screen.getByText("No recommendations were returned.")).toBeInTheDocument();
  });
});

describe("metrics explorer", () => {
  it("loads operational samples and displays the newest backend timestamp", async () => {
    const metadata = {
      source_file: "data/metrics/processed/service_metrics.csv",
      data_type: "static_scenario_dataset",
      is_live: false,
      record_count: 500,
      available_services: ["payment-api", "auth-service"],
      service_record_counts: { "payment-api": 125, "auth-service": 125 },
      timestamp_start: "2026-11-02 10:00:00",
      timestamp_end: "2026-11-02 12:04:00",
      has_evaluation_labels: true,
    };
    const samples = [
      {
        timestamp: "2026-11-02 10:00:00",
        service_name: "payment-api",
        cpu_usage_percent: 24.03,
        memory_usage_percent: 37.09,
        request_count: 90,
        error_count: 1,
        avg_latency_ms: 130.21,
        active_connections: 20,
      },
      {
        timestamp: "2026-11-02 12:04:00",
        service_name: "payment-api",
        cpu_usage_percent: 96.32,
        memory_usage_percent: 82.32,
        request_count: 100,
        error_count: 12,
        avg_latency_ms: 8650.75,
        active_connections: 172,
      },
    ];
    installAdapter((config) => {
      if (config.url === "/api/v1/metrics/metadata") {
        expect(config.headers["X-Request-ID"]).toBeTruthy();
        return { data: metadata };
      }
      expect(config.url).toBe("/api/v1/metrics");
      expect(config.params).toEqual({ service_name: "payment-api", limit: 500 });
      expect(config.headers["X-Request-ID"]).toBeTruthy();
      return { data: samples };
    });

    const { container } = render(<MetricsExplorer />);

    expect(await screen.findByText("96.32%")).toBeInTheDocument();
    expect(screen.getByText("12.00%")).toBeInTheDocument();
    expect(container.querySelector(".metrics-sample-time time")).toHaveTextContent("2026-11-02 12:04:00");
    expect(screen.getByText("Historical sample data — not live telemetry")).toBeInTheDocument();
    expect(screen.getByText(/500 records across 2 services/)).toBeInTheDocument();
    expect(screen.getAllByText("STATIC SAMPLE")).toHaveLength(4);
    expect(screen.getByText(/evaluation labels are present/)).toBeInTheDocument();
    expect(screen.queryByText("Backend data unavailable")).not.toBeInTheDocument();
    expect(screen.queryByText("Anomaly reported")).not.toBeInTheDocument();
  });

  it("shows a real backend metrics error instead of empty success data", async () => {
    installAdapter(() => ({
      error: {
        response: {
          status: 503,
          data: { detail: "Metrics service unavailable", request_id: "metrics-failure" },
          headers: { "x-request-id": "metrics-failure" },
        },
      },
    }));

    render(<MetricsExplorer />);

    expect(await screen.findByText("Metrics service unavailable")).toBeInTheDocument();
  });

  it("shows an explicit empty state when the backend returns no samples", async () => {
    installAdapter((config) => config.url === "/api/v1/metrics/metadata"
      ? {
          data: {
            source_file: "data/metrics/processed/service_metrics.csv",
            data_type: "static_scenario_dataset",
            is_live: false,
            record_count: 0,
            available_services: ["payment-api"],
            service_record_counts: { "payment-api": 0 },
            timestamp_start: null,
            timestamp_end: null,
            has_evaluation_labels: true,
          },
        }
      : { data: [] });

    render(<MetricsExplorer />);

    expect(await screen.findByText("No metrics returned")).toBeInTheDocument();
    expect(screen.getByText("No sample metric records were returned for the selected dataset service.")).toBeInTheDocument();
  });
});

describe("log explorer", () => {
  it("loads backend log records and sends service, level, search, and time filters", async () => {
    const user = userEvent.setup();
    const calls = [];
    installAdapter((config) => {
      expect(config.url).toBe("/api/v1/logs");
      calls.push(config.params);
      return {
        data: [{
          timestamp: "2026-10-01T10:00:00+00:00",
          level: "WARNING",
          service: "payment-api",
          message: "payment_timeout · Gateway timed out · HTTP 504",
          source: "payment_api_logs.csv",
        }],
      };
    });

    render(<LogExplorer />);

    expect(await screen.findByText("payment_timeout · Gateway timed out · HTTP 504")).toBeInTheDocument();
    const filterSelects = screen.getAllByRole("combobox");
    await user.selectOptions(filterSelects[0], "payment-api");
    await user.selectOptions(screen.getByDisplayValue("All levels"), "WARNING");
    await user.type(screen.getByPlaceholderText("Search message text"), "gateway");
    fireEvent.change(screen.getByLabelText("From"), { target: { value: "2026-10-01T09:30" } });
    fireEvent.change(screen.getByLabelText("To"), { target: { value: "2026-10-01T10:30" } });
    await user.click(screen.getByRole("button", { name: "Apply filters" }));

    await waitFor(() => expect(calls).toHaveLength(2));
    expect(calls[1]).toEqual({
      service: "payment-api",
      level: "WARNING",
      search: "gateway",
      from: "2026-10-01T09:30",
      to: "2026-10-01T10:30",
      limit: 500,
    });
    expect(screen.getByText("payment_api_logs.csv")).toBeInTheDocument();
    expect(screen.queryByText("Backend data unavailable")).not.toBeInTheDocument();
  });
});

describe("source-backed history pages", () => {
  const historicalIncident = {
    record_type: "historical_incident",
    incident_id: "INC-2026-GITHUB-2dpbcq5j",
    title: "Actions Job Delays",
    company: "GitHub",
    date: "2026-10-01T00:00:00Z",
    severity: "MEDIUM",
    status: "resolved",
    service_stack: ["Actions", "GitHub Actions", "Git", "REST API"],
    categories: ["QUEUE_DELAY"],
    source_url: "https://stspg.io/kdqxfjn5qg6q",
    symptom_logs: "GitHub Actions experienced degraded performance.",
    root_cause_analysis: "The source record attributes the issue to upstream throttling.",
    remediation_patch: "Drain degraded nodes and scale healthy replicas.",
    prevention_checklist: ["Review upstream rate limits."],
  };

  it("renders backend incident records and uses their actual filters and links", async () => {
    installAdapter((config) => {
      expect(config.url).toBe("/api/v1/incidents");
      expect(config.headers["X-Request-ID"]).toBeTruthy();
      return { data: [historicalIncident] };
    });

    render(<MemoryRouter future={{ v7_startTransition: true, v7_relativeSplatPath: true }}><Incidents /></MemoryRouter>);

    expect(await screen.findByText("Actions Job Delays")).toBeInTheDocument();
    expect(screen.getByText("GitHub · Actions · GitHub Actions · Git · REST API")).toBeInTheDocument();
    expect(screen.getByRole("cell", { name: "resolved" })).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Open postmortem →" })).toHaveAttribute(
      "href",
      "/investigations/INC-2026-GITHUB-2dpbcq5j/report",
    );
    expect(screen.queryByText("Backend data unavailable")).not.toBeInTheDocument();
  });

  it("renders saved reports in the reports list", async () => {
    installAdapter((config) => {
      expect(config.url).toBe("/api/v1/investigations");
      expect(config.params.has_report).toBe(true);
      return {
        data: {
          items: [{
            id: "5e8b3c18-cd69-4f4b-8eac-0c89344da182",
            incident_title: "Checkout latency",
            incident_id: "INC-CHECKOUT",
            service_name: "checkout-api",
            severity: "SEV-2",
            status: "partial",
            created_at: "2026-01-02T03:04:05Z",
            duration_seconds: 18.5,
            report_available: true,
          }],
          page: 1,
          page_size: 25,
          total: 1,
        },
      };
    });

    render(<MemoryRouter future={{ v7_startTransition: true, v7_relativeSplatPath: true }}><Reports /></MemoryRouter>);

    expect(await screen.findByText("Checkout latency")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "View report →" })).toHaveAttribute(
      "href",
      "/investigations/5e8b3c18-cd69-4f4b-8eac-0c89344da182/report",
    );
  });

  it("keeps historical source postmortems accessible separately", async () => {
    installAdapter((config) => {
      expect(config.url).toBe("/api/v1/reports");
      return { data: [historicalIncident] };
    });

    render(<MemoryRouter future={{ v7_startTransition: true, v7_relativeSplatPath: true }}><HistoricalReports /></MemoryRouter>);

    expect(await screen.findByText("Actions Job Delays")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "View source report →" })).toHaveAttribute(
      "href",
      "/investigations/INC-2026-GITHUB-2dpbcq5j/report",
    );
  });

  it("lists saved investigations with date and status filters", async () => {
    installAdapter((config) => {
      expect(config.url).toBe("/api/v1/investigations");
      return { data: { items: [], page: 1, page_size: 25, total: 0 } };
    });
    await getInvestigations({
      page: 2,
      pageSize: 10,
      serviceName: "checkout-api",
      severity: "SEV-2",
      status: "partial",
      dateFrom: "2026-01-01T00:00:00Z",
      dateTo: "2026-01-02T23:59:59.999Z",
      search: "checkout",
      hasReport: true,
    });
    expect(lastConfig.params).toEqual({
      page: 2,
      page_size: 10,
      service_name: "checkout-api",
      severity: "SEV-2",
      status: "partial",
      date_from: "2026-01-01T00:00:00Z",
      date_to: "2026-01-02T23:59:59.999Z",
      search: "checkout",
      has_report: true,
    });
  });

  it("shows saved reports in the investigation history page", async () => {
    installAdapter((config) => {
      expect(config.url).toBe("/api/v1/investigations");
      expect(config.params.has_report).toBeUndefined();
      return {
        data: {
          items: [{
            id: "00ee2d24-6e7d-44c7-8af3-e0b74963169e",
            incident_id: "INV-VERIFICATION",
            incident_title: "Synthetic persistence verification",
            service_name: "checkout-api",
            severity: "SEV-4",
            status: "partial",
            created_at: "2026-11-20T12:40:00Z",
            duration_seconds: 32.2,
            report_available: true,
          }],
          page: 1,
          page_size: 25,
          total: 1,
        },
      };
    });

    render(
      <MemoryRouter future={{ v7_startTransition: true, v7_relativeSplatPath: true }}>
        <InvestigationHistory />
      </MemoryRouter>,
    );

    expect(await screen.findByText("Synthetic persistence verification")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "View details →" })).toHaveAttribute(
      "href",
      "/investigations/00ee2d24-6e7d-44c7-8af3-e0b74963169e",
    );
  });

  it("renders actual indexed documents and RRF-ranked retrieval results", async () => {
    const user = userEvent.setup();
    installAdapter((config) => {
      if (config.url === "/api/v1/rag/status") {
        return {
          data: {
            document_count: 448,
            chunk_count: 1850,
            embedding_model: "sentence-transformers/all-MiniLM-L6-v2",
            vector_database: "ChromaDB",
            vector_database_status: "connected",
            collection_name: "historical_incidents",
            ingestion_status: "indexed",
            documents: [{
              id: historicalIncident.incident_id,
              incident_id: historicalIncident.incident_id,
              title: historicalIncident.title,
              company: historicalIncident.company,
              severity: historicalIncident.severity,
              date: "2026-10-01",
              preview: historicalIncident.symptom_logs,
              source_url: historicalIncident.source_url,
            }],
          },
        };
      }
      expect(config.url).toBe("/api/v1/rag/search");
      expect(JSON.parse(config.data)).toEqual({ query: "upstream throttling", top_k: 5 });
      return {
        data: {
          query: "upstream throttling",
          results: [{
            chunk_id: "INC-2026-GITHUB-2dpbcq5j_chunk_000",
            incident_id: historicalIncident.incident_id,
            title: historicalIncident.title,
            company: historicalIncident.company,
            severity: historicalIncident.severity,
            date: "2026-10-01",
            source_url: historicalIncident.source_url,
            snippet: historicalIncident.root_cause_analysis,
            score: 0.032,
            retrieval_method: "hybrid_rrf",
            semantic_rank: 1,
            bm25_rank: 2,
            retrieval_sources: ["semantic", "bm25"],
          }],
        },
      };
    });

    render(
      <MemoryRouter initialEntries={["/"]} future={{ v7_startTransition: true, v7_relativeSplatPath: true }}>
        <Routes>
          <Route element={<ContextLayout />}>
            <Route path="/" element={<HistoricalKnowledge />} />
          </Route>
        </Routes>
      </MemoryRouter>,
    );

    expect(await screen.findByText("1850 indexed chunks")).toBeInTheDocument();
    expect(screen.getByText("Actions Job Delays")).toBeInTheDocument();
    await user.type(screen.getByPlaceholderText(/database connection timeout/), "upstream throttling");
    await user.click(screen.getByRole("button", { name: "Search knowledge" }));
    expect(await screen.findByText("RRF 0.0320")).toBeInTheDocument();
    expect(screen.getByText(/The source record attributes the issue/)).toBeInTheDocument();
    expect(screen.queryByText("Backend data unavailable")).not.toBeInTheDocument();
  });

  it("loads an actual source postmortem by incident ID", async () => {
    installAdapter((config) => {
      expect(config.url).toBe(`/api/v1/reports/${historicalIncident.incident_id}`);
      return { data: historicalIncident };
    });

    render(
      <MemoryRouter initialEntries={[`/investigations/${historicalIncident.incident_id}/report`]} future={{ v7_startTransition: true, v7_relativeSplatPath: true }}>
        <Routes>
          <Route path="/investigations/:id/report" element={<ReportDetail />} />
        </Routes>
      </MemoryRouter>,
    );

    expect(await screen.findByText("The source record attributes the issue to upstream throttling.")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Open source" })).toHaveAttribute("href", historicalIncident.source_url);
    expect(screen.queryByRole("button", { name: "Download PDF Report" })).not.toBeInTheDocument();
  });
});

describe("incident form", () => {
  it("validates the required description before making an API request", async () => {
    render(
      <MemoryRouter initialEntries={["/"]} future={{ v7_startTransition: true, v7_relativeSplatPath: true }}>
        <Routes>
          <Route element={<ContextLayout />}>
            <Route path="/" element={<NewIncident />} />
          </Route>
        </Routes>
      </MemoryRouter>,
    );
    await userEvent.click(screen.getByRole("button", { name: /Submit investigation/ }));
    expect(await screen.findByText("Describe the incident symptoms.")).toBeInTheDocument();
  });

  it("submits a valid request and renders the report returned by the API", async () => {
    installAdapter((config) => {
      expect(config.url).toBe("/api/v1/investigations");
      expect(config.headers["X-Request-ID"]).toBeTruthy();
      expect(JSON.parse(config.data)).toEqual({ description: "Checkout requests are slow." });
      return {
        data: reportFixture,
        headers: { "x-request-id": "web-flow-123" },
      };
    });
    render(
      <MemoryRouter initialEntries={["/"]} future={{ v7_startTransition: true, v7_relativeSplatPath: true }}>
        <Routes>
          <Route element={<ContextLayout />}>
            <Route path="/" element={<NewIncident />} />
            <Route path="/investigations/:id" element={<InvestigationResult />} />
          </Route>
        </Routes>
      </MemoryRouter>,
    );
    fireEvent.change(screen.getByPlaceholderText("Describe the symptoms, impact, and relevant changes..."), {
      target: { value: "Checkout requests are slow." },
    });
    await userEvent.click(screen.getByRole("button", { name: /Submit investigation/ }));
    expect(await screen.findAllByText("Database connection saturation is the primary cause.")).toHaveLength(2);
    await waitFor(() => expect(sessionStorage.getItem("sentinel-investigation-report:report-test-1")).not.toBeNull());
    expect(JSON.parse(sessionStorage.getItem("sentinel-investigation-report:report-test-1"))).toEqual({
      investigation_id: "report-test-1",
      report: reportFixture,
      requestId: "web-flow-123",
    });
  });
});

describe("investigation report restoration", () => {
  it("loads a persisted UUID report from the database API", async () => {
    const investigationId = "5e8b3c18-cd69-4f4b-8eac-0c89344da182";
    installAdapter((config) => {
      expect(config.url).toBe(`/api/v1/investigations/${investigationId}/report`);
      return { data: reportFixture };
    });

    render(
      <MemoryRouter initialEntries={[`/investigations/${investigationId}/report`]} future={{ v7_startTransition: true, v7_relativeSplatPath: true }}>
        <Routes>
          <Route path="/investigations/:id/report" element={<ReportDetail />} />
        </Routes>
      </MemoryRouter>,
    );

    expect((await screen.findAllByText("Review connection pool capacity")).length).toBeGreaterThan(0);
    expect(screen.getByRole("button", { name: "Download PDF Report" })).toBeInTheDocument();
  });

  it("explains when a persisted investigation is still running without a saved report", async () => {
    const investigationId = "00ee2d24-6e7d-44c7-8af3-e0b74963169e";
    installAdapter((config) => {
      if (config.url === `/api/v1/investigations/${investigationId}/report`) {
        return {
          error: {
            message: "Request failed",
            response: {
              status: 404,
              data: { detail: "No report is available." },
            },
          },
        };
      }
      if (config.url === `/api/v1/investigations/${investigationId}`) {
        return {
          data: {
            id: investigationId,
            incident_id: "INC-TEST",
            incident_title: "Synthetic unfinished run",
            service_name: "checkout",
            environment: "test",
            severity: "low",
            status: "running",
            started_at: "2026-01-02T03:04:05Z",
            completed_at: null,
            duration_seconds: null,
            created_at: "2026-01-02T03:04:05Z",
            updated_at: "2026-01-02T03:04:05Z",
            report_available: false,
            incident_description: "Synthetic test data.",
            supervisor_decision: null,
            final_summary: null,
          },
        };
      }
      expect(config.url).toBe(`/api/v1/investigations/${investigationId}/agents`);
      return { data: { items: [] } };
    });

    render(
      <MemoryRouter initialEntries={[`/investigations/${investigationId}`]} future={{ v7_startTransition: true, v7_relativeSplatPath: true }}>
        <Routes>
          <Route path="/investigations/:id" element={<InvestigationResult />} />
        </Routes>
      </MemoryRouter>,
    );

    expect(await screen.findByText("No saved report is available")).toBeInTheDocument();
    expect(screen.getByText(
      "This saved investigation is still marked in progress. No report has been saved yet.",
    )).toBeInTheDocument();
    expect(screen.getByText("In progress")).toBeInTheDocument();
    expect(screen.queryByText("Report cannot be restored")).not.toBeInTheDocument();
  });

  it("does not label a completed record with missing duration as in progress", async () => {
    const investigationId = "00ee2d24-6e7d-44c7-8af3-e0b74963169e";
    installAdapter((config) => {
      if (config.url === `/api/v1/investigations/${investigationId}/report`) {
        return {
          error: {
            message: "Request failed",
            response: {
              status: 404,
              data: { detail: "No report is available." },
            },
          },
        };
      }
      if (config.url === `/api/v1/investigations/${investigationId}`) {
        return {
          data: {
            id: investigationId,
            status: "completed",
            duration_seconds: null,
            report_available: false,
            started_at: "2026-01-02T03:04:05Z",
          },
        };
      }
      expect(config.url).toBe(`/api/v1/investigations/${investigationId}/agents`);
      return { data: { items: [] } };
    });

    render(
      <MemoryRouter initialEntries={[`/investigations/${investigationId}`]} future={{ v7_startTransition: true, v7_relativeSplatPath: true }}>
        <Routes>
          <Route path="/investigations/:id" element={<InvestigationResult />} />
        </Routes>
      </MemoryRouter>,
    );

    expect(await screen.findByText("Not recorded")).toBeInTheDocument();
    expect(screen.queryByText("In progress")).not.toBeInTheDocument();
  });

  it("restores a cached report when its result URL is loaded directly", async () => {
    sessionStorage.setItem("sentinel-investigation-report:report-test-1", JSON.stringify({
      report: reportFixture,
      requestId: "web-flow-123",
    }));

    render(
      <MemoryRouter initialEntries={["/investigations/report-test-1"]} future={{ v7_startTransition: true, v7_relativeSplatPath: true }}>
        <Routes>
          <Route path="/investigations/:id" element={<InvestigationResult />} />
        </Routes>
      </MemoryRouter>,
    );

    expect(await screen.findAllByText("Database connection saturation is the primary cause.")).toHaveLength(2);
    expect(screen.queryByText("Report cannot be restored")).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Download PDF Report" })).not.toBeInTheDocument();
  });

  it("restores a cached report in the structured report view without a backend GET", async () => {
    sessionStorage.setItem("sentinel-investigation-report:report-test-1", JSON.stringify({
      report: reportFixture,
      requestId: "web-flow-123",
    }));

    render(
      <MemoryRouter initialEntries={["/investigations/report-test-1/report"]} future={{ v7_startTransition: true, v7_relativeSplatPath: true }}>
        <Routes>
          <Route path="/investigations/:id/report" element={<ReportDetail />} />
        </Routes>
      </MemoryRouter>,
    );

    expect((await screen.findAllByText("Review connection pool capacity")).length).toBeGreaterThan(0);
    expect(screen.queryByText("Backend data unavailable")).not.toBeInTheDocument();
  });
});
