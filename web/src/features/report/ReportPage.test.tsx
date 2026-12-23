import { afterAll, afterEach, beforeAll, describe, expect, it, vi } from "vitest";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { http, HttpResponse } from "msw";
import { server } from "@/mocks/server";
import { RunnerProvenanceBanner } from "@/components/RunnerProvenanceBanner";
import { ReportPage } from "./ReportPage";

beforeAll(() => server.listen({ onUnhandledRequest: "error" }));
afterEach(() => {
  vi.unstubAllEnvs();
  server.resetHandlers();
});
afterAll(() => server.close());

function renderReport(jobId: string) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <MemoryRouter initialEntries={[`/jobs/${jobId}/report`]}>
        <Routes>
          <Route path="/jobs/:jobId/report" element={<ReportPage />} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

describe("RunnerProvenanceBanner", () => {
  it("labels stub as not real and unknown without claiming real", () => {
    const { rerender } = render(<RunnerProvenanceBanner runnerKind="stub" />);
    expect(screen.getByTestId("runner-provenance-banner")).toHaveTextContent(/Stub runner — not real/i);

    rerender(<RunnerProvenanceBanner runnerKind="unknown" />);
    const unknown = screen.getByTestId("runner-provenance-banner");
    expect(unknown).toHaveTextContent(/Runner unknown/i);
    expect(unknown).not.toHaveTextContent(/real sandbox results$/i);

    rerender(<RunnerProvenanceBanner runnerKind={undefined} />);
    expect(screen.getByTestId("runner-provenance-banner")).toHaveTextContent(/Runner unknown/i);

    rerender(<RunnerProvenanceBanner runnerKind="sandbox" />);
    expect(screen.getByTestId("runner-provenance-banner")).toHaveTextContent(/Sandbox runner/i);
  });
});

describe("ReportPage", () => {
  it("renders markdown report, toggles sandboxed html iframe, and shows recorded runner banner", async () => {
    vi.stubEnv("VITE_DEMO_MODE", "false");
    server.use(
      http.get("/jobs/job-stub-1", () =>
        HttpResponse.json({
          job_id: "job-stub-1",
          title: "Test Paper",
          arxiv_url: "https://arxiv.org/abs/2401.01234",
          arxiv_id: "2401.01234",
          file_name: null,
          source_kind: "arxiv",
          repo: null,
          state: "REPORTED",
          failure_reason: null,
          approved: true,
          approved_at: null,
          approved_by: "reviewer",
          selected_claim_ids: ["c1"],
          cancelled: false,
          dropped_claims: 0,
          primary_verdict: "MISMATCH",
          runner_kind: "stub",
          created_at: "2026-12-23T00:00:00Z",
          updated_at: "2026-12-23T00:00:00Z",
          artifact_dir: "/tmp/job-stub-1",
          budget: {
            llm_tokens_used: 0,
            llm_tokens_cap: 100000,
            llm_cost_usd: 0,
            llm_cost_cap_usd: 1,
            wall_time_cap_s: 1800,
          },
          trace: [],
        }),
      ),
      http.get("/jobs/job-stub-1/report", ({ request }) => {
        const fmt = new URL(request.url).searchParams.get("format");
        if (fmt === "html") {
          return new HttpResponse("<h1>Report HTML</h1>", {
            headers: { "Content-Type": "text/html" },
          });
        }
        return new HttpResponse("# Report MD\n\nAll good.", {
          headers: { "Content-Type": "text/markdown" },
        });
      }),
    );

    const user = userEvent.setup();
    renderReport("job-stub-1");

    expect(await screen.findByText(/# Report MD/)).toBeInTheDocument();
    expect(await screen.findByTestId("runner-provenance-banner")).toHaveTextContent(
      /Stub runner — not real/i,
    );

    await user.click(screen.getByRole("button", { name: "HTML" }));
    const frame = await screen.findByTitle("HTML reproducibility report for job-stub-1");
    expect(frame).toHaveAttribute("sandbox", "");
  });

  it("shows pending message when report is not yet generated (409)", async () => {
    server.use(
      http.get("/jobs/job-pending", () =>
        HttpResponse.json(
          { code: "BAD_STATE", detail: "Report not available yet" },
          { status: 409 },
        ),
      ),
      http.get("/jobs/job-pending/report", () =>
        HttpResponse.json(
          { code: "BAD_STATE", detail: "Report not available yet" },
          { status: 409 },
        ),
      ),
    );

    renderReport("job-pending");
    expect(
      await screen.findByText(/Reports are generated only after a job reaches JUDGED/i),
    ).toBeInTheDocument();
  });
});
