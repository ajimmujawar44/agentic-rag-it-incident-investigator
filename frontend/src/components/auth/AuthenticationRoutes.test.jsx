import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { AxiosError, AxiosHeaders } from "axios";
import { cleanup, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import {
  LoginRoute,
  RequireAuthentication,
} from "./AuthenticationRoutes.jsx";
import { AuthProvider, useAuth } from "../../context/AuthContext.jsx";
import { apiClient, clearAccessToken } from "../../services/api.js";

const originalAdapter = apiClient.defaults.adapter;
let requests;
let tokenError;
let protectedError;

function response(config, data, status = 200) {
  return {
    data,
    status,
    statusText: "OK",
    headers: new AxiosHeaders(),
    config,
  };
}

function makeError(config, status, detail) {
  const errorResponse = {
    data: { detail },
    status,
    statusText: "Request failed",
    headers: new AxiosHeaders({ "retry-after": "60" }),
    config,
  };
  return new AxiosError("Request failed", "ERR_BAD_REQUEST", config, null, errorResponse);
}

function ProtectedPage() {
  const { logout } = useAuth();

  return (
    <main>
      <h1>Private workspace</h1>
      <button onClick={() => apiClient.get("/api/v1/private").catch(() => {})}>
        Load protected data
      </button>
      <button onClick={logout}>Log out</button>
    </main>
  );
}

function AuthenticationTestApp({ initialEntry = "/private" }) {
  return (
    <AuthProvider>
      <MemoryRouter
        initialEntries={[initialEntry]}
        future={{ v7_startTransition: true, v7_relativeSplatPath: true }}
      >
        <Routes>
          <Route path="/login" element={<LoginRoute />} />
          <Route element={<RequireAuthentication />}>
            <Route path="/private" element={<ProtectedPage />} />
          </Route>
        </Routes>
      </MemoryRouter>
    </AuthProvider>
  );
}

function authorizationHeader(config) {
  return config.headers?.get?.("Authorization")
    || config.headers?.Authorization
    || null;
}

beforeEach(() => {
  clearAccessToken();
  requests = [];
  tokenError = null;
  protectedError = null;
  apiClient.defaults.adapter = async (config) => {
    requests.push(config);

    if (config.url === "/api/v1/auth/token") {
      if (tokenError) throw makeError(config, tokenError.status, tokenError.detail);
      return response(config, {
        access_token: "fixture-only-token",
        token_type: "bearer",
        expires_in: 900,
      });
    }

    if (config.url === "/api/v1/private" && protectedError) {
      throw makeError(config, protectedError.status, protectedError.detail);
    }

    return response(config, { status: "ok" });
  };
});

afterEach(() => {
  cleanup();
  clearAccessToken();
  apiClient.defaults.adapter = originalAdapter;
});

describe("frontend authentication", () => {
  it("issues a token, attaches it only to protected requests, and leaves health public", async () => {
    const user = userEvent.setup();
    render(<AuthenticationTestApp />);

    await user.type(screen.getByLabelText("Demo access code"), "fixture-code");
    await user.click(screen.getByRole("button", { name: "Continue to workspace" }));
    expect(await screen.findByRole("heading", { name: "Private workspace" })).toBeInTheDocument();

    const tokenRequest = requests.find((config) => config.url === "/api/v1/auth/token");
    expect(JSON.parse(tokenRequest.data)).toEqual({ access_code: "fixture-code" });
    expect(authorizationHeader(tokenRequest)).toBeNull();

    await user.click(screen.getByRole("button", { name: "Load protected data" }));
    await waitFor(() => {
      expect(authorizationHeader(requests.find((config) => config.url === "/api/v1/private")))
        .toBe("Bearer fixture-only-token");
    });

    await apiClient.get("/api/v1/health");
    await apiClient.get("/api/v1/ready");
    await apiClient.post("/api/v1/auth/token", { access_code: "public-probe" });
    const healthRequest = requests.find((config) => config.url === "/api/v1/health");
    const publicRequests = requests.filter((config) => [
      "/api/v1/health",
      "/api/v1/ready",
      "/api/v1/auth/token",
    ].includes(config.url));
    expect(authorizationHeader(healthRequest)).toBeNull();
    expect(publicRequests.every((config) => authorizationHeader(config) === null)).toBe(true);
    expect(localStorage.getItem("access_token")).toBeNull();
    expect(sessionStorage.getItem("access_token")).toBeNull();
  });

  it("clears the in-memory token on logout and returns to the original login flow", async () => {
    const user = userEvent.setup();
    render(<AuthenticationTestApp />);

    await user.type(screen.getByLabelText("Demo access code"), "fixture-code");
    await user.click(screen.getByRole("button", { name: "Continue to workspace" }));
    await screen.findByRole("heading", { name: "Private workspace" });
    await user.click(screen.getByRole("button", { name: "Log out" }));

    expect(await screen.findByRole("heading", { name: "Sign in to continue" })).toBeInTheDocument();
    expect(localStorage.getItem("access_token")).toBeNull();
    expect(sessionStorage.getItem("access_token")).toBeNull();
  });

  it("clears the session and redirects to login after a protected request returns 401", async () => {
    const user = userEvent.setup();
    protectedError = { status: 401, detail: "Authentication failed." };
    render(<AuthenticationTestApp />);

    await user.type(screen.getByLabelText("Demo access code"), "fixture-code");
    await user.click(screen.getByRole("button", { name: "Continue to workspace" }));
    await user.click(await screen.findByRole("button", { name: "Load protected data" }));

    expect(await screen.findByRole("heading", { name: "Sign in to continue" })).toBeInTheDocument();
    expect(authorizationHeader(requests.find((config) => config.url === "/api/v1/private")))
      .toBe("Bearer fixture-only-token");
  });

  it("shows a clear rate-limit message and does not retry token issuance", async () => {
    const user = userEvent.setup();
    tokenError = { status: 429, detail: "Token request limit exceeded." };
    render(<AuthenticationTestApp />);

    await user.type(screen.getByLabelText("Demo access code"), "fixture-code");
    await user.click(screen.getByRole("button", { name: "Continue to workspace" }));

    expect(await screen.findByRole("alert")).toHaveTextContent(
      "Too many sign-in attempts. Please wait before trying again.",
    );
    expect(requests.filter((config) => config.url === "/api/v1/auth/token")).toHaveLength(1);
  });

  it("shows a generic message when the access code is rejected", async () => {
    const user = userEvent.setup();
    tokenError = { status: 401, detail: "Authentication failed." };
    render(<AuthenticationTestApp />);

    await user.type(screen.getByLabelText("Demo access code"), "wrong-code");
    await user.click(screen.getByRole("button", { name: "Continue to workspace" }));

    expect(await screen.findByRole("alert")).toHaveTextContent(
      "The access code was not accepted. Please check it and try again.",
    );
    expect(screen.queryByRole("heading", { name: "Private workspace" })).not.toBeInTheDocument();
  });
});
