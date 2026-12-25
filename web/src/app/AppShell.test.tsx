import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterAll, afterEach, beforeAll, describe, expect, it, vi } from "vitest";
import { http, HttpResponse } from "msw";
import { createMemoryRouter, RouterProvider } from "react-router-dom";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { ThemeProvider } from "@/design/theme";
import { AppShell } from "./AppShell";
import { server } from "@/mocks/server";
import { setBackendDownSimulated } from "@/mocks/handlers";
import {
  HistoryRoute,
  LandingPlaceholderRoute,
  NotFoundRoute,
  ResultsRoute,
} from "@/routes/Routes";

beforeAll(() => server.listen({ onUnhandledRequest: "error" }));
afterEach(() => {
  vi.unstubAllEnvs();
  server.resetHandlers();
  setBackendDownSimulated(false);
  window.localStorage.clear();
});
afterAll(() => server.close());

function renderAt(path: string) {
  const router = createMemoryRouter(
    [
      { path: "/", element: <LandingPlaceholderRoute /> },
      {
        path: "/jobs",
        element: (
          <AppShell>
            <HistoryRoute />
          </AppShell>
        ),
      },
      {
        path: "/jobs/:jobId/results",
        element: (
          <AppShell>
            <ResultsRoute />
          </AppShell>
        ),
      },
      {
        path: "*",
        element: (
          <AppShell>
            <NotFoundRoute />
          </AppShell>
        ),
      },
    ],
    { initialEntries: [path] },
  );
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <ThemeProvider>
      <QueryClientProvider client={qc}>
        <RouterProvider router={router} />
      </QueryClientProvider>
    </ThemeProvider>,
  );
}

describe("AppShell & Routes", () => {
  it(
    "renders / outside AppShell with no sidebar or demo banner",
    async () => {
      renderAt("/");
      expect(
        await screen.findByRole(
          "heading",
          { name: /Paper numbers,/i },
          { timeout: 10_000 },
        ),
      ).toBeInTheDocument();
      expect(screen.queryByText("Loading Mesh…")).not.toBeInTheDocument();
      expect(screen.queryByTestId("sandbox-status")).not.toBeInTheDocument();
    },
    15_000,
  );

  it("shows demo banner, sandbox status, theme toggle, and MSW jobs list", async () => {
    renderAt("/jobs");
    expect(screen.getByText("Demo Mode")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Simulate backend down/i })).toBeInTheDocument();
    expect(screen.getByTestId("sandbox-status")).toHaveTextContent("Sandbox · Offline (Demo)");
    expect(await screen.findByText("Mismatch (91.2 vs 86.4)")).toBeInTheDocument();

    const user = userEvent.setup();
    await user.click(screen.getByRole("button", { name: /Switch to dark theme/i }));
    expect(document.documentElement.getAttribute("data-theme")).toBe("dark");
  });

  it("switches banner, hides mock toggle, and shows neutral sandbox state in live mode", () => {
    vi.stubEnv("VITE_DEMO_MODE", "false");
    vi.stubEnv("VITE_API_BASE_URL", "http://127.0.0.1:8000");
    server.use(
      http.get("http://127.0.0.1:8000/jobs", () => HttpResponse.json({ jobs: [] })),
      http.get("http://127.0.0.1:8000/config", () =>
        HttpResponse.json({
          execute_enabled: true,
          upload_enabled: true,
          max_upload_mb: 20,
          retention_days: 30,
          version: "0.1.0",
        }),
      ),
    );

    renderAt("/jobs");
    expect(screen.queryByText("Demo Mode")).not.toBeInTheDocument();
    expect(screen.queryByText(/No live backend/i)).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Simulate backend down/i })).not.toBeInTheDocument();

    const banner = within(screen.getByRole("region", { name: "API mode status" }));
    expect(banner.getByText("Live API")).toBeInTheDocument();
    expect(banner.getByText(/http:\/\/127\.0\.0\.1:8000/)).toBeInTheDocument();
    expect(screen.getByTestId("data-mode-banner")).toHaveAttribute("data-mode", "live");

    const status = screen.getByTestId("sandbox-status");
    expect(status).toHaveTextContent("Sandbox · Status not reported");
    expect(status).not.toHaveTextContent(/Offline/i);
    expect(status).not.toHaveTextContent(/Demo/i);
  });

  it("shows stub runner status from /config in live mode", async () => {
    vi.stubEnv("VITE_DEMO_MODE", "false");
    vi.stubEnv("VITE_API_BASE_URL", "http://127.0.0.1:8000");
    server.use(
      http.get("http://127.0.0.1:8000/jobs", () => HttpResponse.json({ jobs: [] })),
      http.get("http://127.0.0.1:8000/config", () =>
        HttpResponse.json({
          execute_enabled: true,
          upload_enabled: true,
          max_upload_mb: 20,
          retention_days: 30,
          version: "0.1.0",
          runner_kind: "stub",
          runner_available: true,
          runner_detail: null,
        }),
      ),
    );

    renderAt("/jobs");
    expect(await screen.findByText("Runner · Stub (not real)")).toBeInTheDocument();
  });

  it("renders same-origin /api label in live mode when VITE_API_BASE_URL is empty", () => {
    vi.stubEnv("VITE_DEMO_MODE", "false");
    vi.stubEnv("VITE_API_BASE_URL", "");
    server.use(
      http.get("/config", () =>
        HttpResponse.json({
          execute_enabled: true,
          upload_enabled: true,
          max_upload_mb: 20,
          retention_days: 30,
          version: "0.1.0",
        }),
      ),
    );

    renderAt("/jobs");
    const banner = within(screen.getByRole("region", { name: "API mode status" }));
    expect(banner.getByText("Live API")).toBeInTheDocument();
    expect(banner.getByText(/same-origin \/api/i)).toBeInTheDocument();
    expect(screen.getByTestId("data-mode-banner")).toHaveAttribute("data-mode", "live");
  });

  it("renders 404 route cleanly", () => {
    renderAt("/does-not-exist");
    expect(screen.getByText("Page not found")).toBeInTheDocument();
  });
});
