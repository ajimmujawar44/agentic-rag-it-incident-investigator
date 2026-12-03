import axios from "axios";

const baseURL = import.meta.env.VITE_API_BASE_URL
  || "http://127.0.0.1:8000";
const healthPath = import.meta.env.VITE_API_HEALTH_PATH || "/api/v1/health";
const readinessPath = import.meta.env.VITE_API_READY_PATH || "/api/v1/ready";
const publicPaths = new Set([healthPath, readinessPath, "/api/v1/auth/token"]);
export const AUTH_SESSION_EXPIRED_EVENT = "sentinel-auth-session-expired";

let accessToken = null;

export const apiClient = axios.create({
  baseURL,
  timeout: 300000,
  headers: { "Content-Type": "application/json" },
});

export function setAccessToken(token) {
  accessToken = token;
}

export function clearAccessToken() {
  accessToken = null;
}

function isPublicRequest(config) {
  try {
    const requestUrl = new URL(config.url, config.baseURL || baseURL);
    return publicPaths.has(requestUrl.pathname);
  } catch {
    return false;
  }
}

function createRequestId() {
  return globalThis.crypto?.randomUUID?.()
    || `web-${Date.now()}-${Math.random().toString(16).slice(2)}`;
}

apiClient.interceptors.request.use((config) => {
  const requestId = createRequestId();
  config.headers["X-Request-ID"] = requestId;
  if (accessToken && !isPublicRequest(config)) {
    if (config.headers?.set) {
      config.headers.set("Authorization", `Bearer ${accessToken}`);
    } else {
      config.headers.Authorization = `Bearer ${accessToken}`;
    }
  }
  config.metadata = { ...config.metadata, requestId };
  return config;
});

apiClient.interceptors.response.use(
  (response) => response,
  (error) => {
    if (error?.response?.status === 401) {
      clearAccessToken();
      if (typeof window !== "undefined") {
        window.dispatchEvent(new Event(AUTH_SESSION_EXPIRED_EVENT));
      }
    }
    return Promise.reject(error);
  },
);

function responseRequestId(response) {
  return response?.headers?.get?.("x-request-id")
    || response?.headers?.["x-request-id"]
    || response?.data?.request_id
    || response?.config?.metadata?.requestId
    || null;
}

export class ApiError extends Error {
  constructor(message, { status = null, requestId = null, cause } = {}) {
    super(message, { cause });
    this.name = "ApiError";
    this.status = status;
    this.requestId = requestId;
  }
}

function errorDetail(data) {
  const detail = data?.detail || data?.message;
  if (typeof detail === "string") return detail;
  if (Array.isArray(detail)) {
    return detail.map((item) => item?.msg || JSON.stringify(item)).join("; ");
  }
  return null;
}

export function getErrorMessage(error) {
  if (error instanceof ApiError) return error.message;
  const status = error?.response?.status;
  const requestId = responseRequestId(error?.response);
  const detail = errorDetail(error?.response?.data);

  if (status === 422) return detail || "The incident request did not match the backend schema.";
  if (status === 429) return detail || "Too many requests. Please wait before trying again.";
  if (status === 500) return detail || "The backend encountered an internal error.";
  if (status === 504) return detail || "The backend investigation timed out.";
  if (status) return detail || `The backend returned HTTP ${status}.`;
  if (error?.code === "ECONNABORTED") return "The backend did not respond before the request timed out.";
  if (error?.message === "Network Error" || error?.request) {
    return "Could not reach the backend. Check the API URL and that the server is running.";
  }
  return error?.message || "An unexpected API error occurred.";
}

export function toApiError(error) {
  if (error instanceof ApiError) return error;
  return new ApiError(getErrorMessage(error), {
    status: error?.response?.status ?? null,
    requestId: responseRequestId(error?.response),
    cause: error,
  });
}

export async function requestAccessToken(accessCode) {
  try {
    const response = await apiClient.post("/api/v1/auth/token", {
      access_code: accessCode,
    });
    const token = response.data?.access_token;
    if (
      typeof token !== "string"
      || !token
      || typeof response.data?.token_type !== "string"
      || response.data.token_type.toLowerCase() !== "bearer"
    ) {
      throw new ApiError("The backend returned an invalid authentication response.");
    }
    return response.data;
  } catch (error) {
    throw toApiError(error);
  }
}

export async function checkBackendHealth() {
  const [healthResult, readinessResult] = await Promise.allSettled([
    apiClient.get(healthPath, { timeout: 4000 }),
    apiClient.get(readinessPath, { timeout: 4000 }),
  ]);
  const health = healthResult.status === "fulfilled" ? healthResult.value.data : null;
  const readiness = readinessResult.status === "fulfilled" ? readinessResult.value.data : null;
  const status = health?.status === "ok"
    ? (readiness?.status === "ready" ? "connected" : "degraded")
    : "disconnected";
  const errors = [healthResult, readinessResult]
    .filter((result) => result.status === "rejected")
    .map((result) => getErrorMessage(result.reason));

  return {
    status,
    health,
    readiness,
    error: errors.length ? errors.join(" ") : "",
    requestId: healthResult.status === "fulfilled"
      ? responseRequestId(healthResult.value)
      : readinessResult.status === "fulfilled"
        ? responseRequestId(readinessResult.value)
        : null,
  };
}

export async function createInvestigation(requestBody) {
  try {
    const response = await apiClient.post("/api/v1/investigations", requestBody);
    return {
      data: response.data,
      requestId: responseRequestId(response),
      investigationId: response.headers?.get?.("x-investigation-id")
        || response.headers?.["x-investigation-id"]
        || null,
    };
  } catch (error) {
    throw toApiError(error);
  }
}

export const startInvestigation = createInvestigation;
export const createIncident = createInvestigation;

export async function getInvestigations({
  page = 1,
  pageSize = 25,
  serviceName,
  severity,
  status,
  dateFrom,
  dateTo,
  search,
  hasReport,
} = {}) {
  try {
    const response = await apiClient.get("/api/v1/investigations", {
      params: {
        page,
        page_size: pageSize,
        service_name: serviceName,
        severity,
        status,
        date_from: dateFrom,
        date_to: dateTo,
        search,
        has_report: hasReport,
      },
    });
    return response.data;
  } catch (error) {
    throw toApiError(error);
  }
}

export async function getInvestigation(investigationId) {
  try {
    const response = await apiClient.get(
      `/api/v1/investigations/${encodeURIComponent(investigationId)}`,
    );
    return response.data;
  } catch (error) {
    throw toApiError(error);
  }
}

export async function getInvestigationReport(investigationId) {
  try {
    const response = await apiClient.get(
      `/api/v1/investigations/${encodeURIComponent(investigationId)}/report`,
    );
    return response.data;
  } catch (error) {
    throw toApiError(error);
  }
}

function pdfFilename(response) {
  const disposition = response.headers?.get?.("content-disposition")
    || response.headers?.["content-disposition"]
    || "";
  const encoded = disposition.match(/filename\*\s*=\s*UTF-8''([^;]+)/i);
  const quoted = disposition.match(/filename\s*=\s*"([^"]+)"/i);
  const unquoted = disposition.match(/filename\s*=\s*([^;]+)/i);
  let filename = encoded?.[1] || quoted?.[1] || unquoted?.[1] || "";
  if (encoded) {
    try {
      filename = decodeURIComponent(filename);
    } catch {
      filename = "";
    }
  }
  filename = filename.trim().replace(/^["']|["']$/g, "").split(/[\\/]/).pop();
  return /^[A-Za-z0-9][A-Za-z0-9._-]{0,120}\.pdf$/i.test(filename)
    ? filename
    : "incident_report.pdf";
}

export async function downloadInvestigationReportPdf(investigationId) {
  try {
    const response = await apiClient.get(
      `/api/v1/investigations/${encodeURIComponent(investigationId)}/report/pdf`,
      { responseType: "blob" },
    );
    return { blob: response.data, filename: pdfFilename(response) };
  } catch (error) {
    throw toApiError(error);
  }
}

export async function getInvestigationEvidence(
  investigationId,
  { page = 1, pageSize = 25 } = {},
) {
  try {
    const response = await apiClient.get(
      `/api/v1/investigations/${encodeURIComponent(investigationId)}/evidence`,
      { params: { page, page_size: pageSize } },
    );
    return response.data;
  } catch (error) {
    throw toApiError(error);
  }
}

export async function getInvestigationAgents(investigationId) {
  try {
    const response = await apiClient.get(
      `/api/v1/investigations/${encodeURIComponent(investigationId)}/agents`,
    );
    return response.data;
  } catch (error) {
    throw toApiError(error);
  }
}

export async function getInvestigationStats({ dateFrom, dateTo } = {}) {
  try {
    const response = await apiClient.get("/api/v1/investigations/stats", {
      params: { date_from: dateFrom, date_to: dateTo },
    });
    return response.data;
  } catch (error) {
    throw toApiError(error);
  }
}

export async function getDashboardData() {
  const [stats, investigations] = await Promise.all([
    getInvestigationStats(),
    getInvestigations({ page: 1, pageSize: 5 }),
  ]);
  return { stats, investigations };
}

export async function getIncidents({ search, severity, status, limit = 500 } = {}) {
  try {
    const response = await apiClient.get("/api/v1/incidents", {
      params: { search, severity, status, limit },
    });
    return response.data;
  } catch (error) {
    throw toApiError(error);
  }
}

export async function getLogs({ service, level, search, from, to, limit = 500 } = {}) {
  try {
    const response = await apiClient.get("/api/v1/logs", {
      params: { service, level, search, from, to, limit },
    });
    return response.data;
  } catch (error) {
    throw toApiError(error);
  }
}

export async function getMetrics({ service, limit = 500 } = {}) {
  if (typeof service !== "string" || !service.trim()) {
    throw new ApiError("A service name is required to load metrics.");
  }
  try {
    const response = await apiClient.get("/api/v1/metrics", {
      params: { service_name: service.trim(), limit },
    });
    return response.data;
  } catch (error) {
    throw toApiError(error);
  }
}

export async function getMetricsMetadata() {
  try {
    const response = await apiClient.get("/api/v1/metrics/metadata");
    return response.data;
  } catch (error) {
    throw toApiError(error);
  }
}

export async function getMCPStatus() {
  try {
    const response = await apiClient.get("/api/v1/mcp/status");
    return response.data;
  } catch (error) {
    throw toApiError(error);
  }
}

export async function getMCPServers({ signal } = {}) {
  try {
    const response = await apiClient.get("/api/v1/mcp/servers", {
      signal,
      timeout: 5000,
    });
    return response.data;
  } catch (error) {
    throw toApiError(error);
  }
}

export async function getMCPServerStatus(
  serverName,
  { signal, refresh = false } = {},
) {
  try {
    const response = await apiClient.get(
      `/api/v1/mcp/status/${encodeURIComponent(serverName)}`,
      {
        params: refresh ? { refresh: true } : undefined,
        signal,
        timeout: 50000,
      },
    );
    return response.data;
  } catch (error) {
    throw toApiError(error);
  }
}

export async function getRAGStatus() {
  try {
    const response = await apiClient.get("/api/v1/rag/status");
    return response.data;
  } catch (error) {
    throw toApiError(error);
  }
}

export async function searchHistoricalIncidents({ query, topK = 5 } = {}) {
  try {
    const response = await apiClient.post("/api/v1/rag/search", {
      query,
      top_k: topK,
    });
    return response.data;
  } catch (error) {
    throw toApiError(error);
  }
}

export async function getReports({ search, severity, limit = 500 } = {}) {
  try {
    const response = await apiClient.get("/api/v1/reports", {
      params: { search, severity, limit },
    });
    return response.data;
  } catch (error) {
    throw toApiError(error);
  }
}

export async function getReport(incidentId) {
  try {
    const response = await apiClient.get(
      `/api/v1/reports/${encodeURIComponent(incidentId)}`,
    );
    return response.data;
  } catch (error) {
    throw toApiError(error);
  }
}
