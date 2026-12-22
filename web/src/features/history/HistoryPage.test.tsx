import { afterAll, afterEach, beforeAll, describe, expect, it } from "vitest";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter } from "react-router-dom";
import { server } from "@/mocks/server";
import { resetDemoJobOverrides, setBackendDownSimulated } from "@/mocks/handlers";
import { HistoryPage } from "./HistoryPage";

beforeAll(() => server.listen({ onUnhandledRequest: "error" }));
afterEach(() => {
  server.resetHandlers();
  resetDemoJobOverrides();
  setBackendDownSimulated(false);
  window.localStorage.clear();
});
afterAll(() => server.close());

function renderHistory() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <MemoryRouter>
        <HistoryPage />
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

describe("HistoryPage", () => {
  it("loads jobs and filters by source, state, and verdict with empty-state reset", async () => {
    const user = userEvent.setup();
    renderHistory();

    expect(await screen.findByText("PDF low-confidence review (demo)")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Match within tolerance" })).toBeInTheDocument();

    // Filter to PDF uploads only
    await user.selectOptions(screen.getByLabelText("Source type"), "pdf_upload");
    expect(screen.queryByText("Mismatch (91.2 vs 86.4)")).not.toBeInTheDocument();
    expect(screen.getByText("Successful PDF upload")).toBeInTheDocument();

    // Combine with MISMATCH verdict -> empty state
    await user.selectOptions(screen.getByLabelText("Verdict"), "MISMATCH");
    expect(screen.getByText("No jobs match the active filters")).toBeInTheDocument();

    // Clear filters restores jobs
    await user.click(screen.getAllByRole("button", { name: "Clear filters" })[0]!);
    expect(screen.getByText("Mismatch (91.2 vs 86.4)")).toBeInTheDocument();
  });

  it("shows BackendDownState when API fails", async () => {
    setBackendDownSimulated(true);
    renderHistory();

    await waitFor(() => {
      expect(screen.getByText(/Backend API unreachable/i)).toBeInTheDocument();
    });
  });
});
