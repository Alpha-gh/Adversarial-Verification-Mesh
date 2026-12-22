import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterAll, afterEach, beforeAll, describe, expect, it } from "vitest";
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
    expect(screen.getByTestId("sandbox-status")).toHaveTextContent(/Offline/i);
    expect(await screen.findByText("Mismatch (91.2 vs 86.4)")).toBeInTheDocument();

    const user = userEvent.setup();
    await user.click(screen.getByRole("button", { name: /Switch to dark theme/i }));
    expect(document.documentElement.getAttribute("data-theme")).toBe("dark");
  });

  it("renders 404 route cleanly", () => {
    renderAt("/does-not-exist");
    expect(screen.getByText("Page not found")).toBeInTheDocument();
  });
});
