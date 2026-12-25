import { afterAll, afterEach, beforeAll, describe, expect, it } from "vitest";
import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { http, HttpResponse } from "msw";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { server } from "@/mocks/server";
import { resetDemoJobOverrides, setBackendDownSimulated } from "@/mocks/handlers";
import { JobFrame } from "./JobFrame";

beforeAll(() => server.listen({ onUnhandledRequest: "error" }));
afterEach(() => {
  server.resetHandlers();
  resetDemoJobOverrides();
  setBackendDownSimulated(false);
  window.localStorage.clear();
});
afterAll(() => server.close());

function renderFrame(jobId: string) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <MemoryRouter initialEntries={[`/jobs/${jobId}`]}>
        <Routes>
          <Route path="/jobs/:jobId" element={<JobFrame />}>
            <Route index element={<div>Child overview</div>} />
          </Route>
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

describe("JobFrame", () => {
  it("renders title, source, repo with pinned commit, 5-step progress, and budget meters", async () => {
    renderFrame("demo-mismatch-002");

    expect(await screen.findByText("Mismatch (91.2 vs 86.4)")).toBeInTheDocument();
    expect(screen.getByText("arXiv:2401.01234v2")).toBeInTheDocument();
    expect(screen.getByText("9f3c2ab1")).toBeInTheDocument();
    const stepsList = screen.getByRole("list", { name: "Job progress steps" });
    expect(within(stepsList).getByText("Extract")).toBeInTheDocument();
    expect(within(stepsList).getByText("Review")).toBeInTheDocument();
    expect(within(stepsList).getByText("Run")).toBeInTheDocument();
    expect(within(stepsList).getByText("Judge")).toBeInTheDocument();
    expect(within(stepsList).getByText("Report")).toBeInTheDocument();
    expect(screen.getByRole("progressbar", { name: "LLM token budget used" })).toBeInTheDocument();
    expect(screen.getByRole("progressbar", { name: "LLM cost budget used" })).toBeInTheDocument();
  });

  it("supports cancelling an awaiting job and updates steps", async () => {
    const user = userEvent.setup();
    renderFrame("demo-pdf-ok-005");

    expect(await screen.findByText("Successful PDF upload")).toBeInTheDocument();
    expect(screen.getByText("sample_journal_study.pdf")).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "Cancel" }));
    await user.click(screen.getByRole("button", { name: "Confirm cancel" }));

    expect(await screen.findByText("CANCELLED")).toBeInTheDocument();
  });

  it("shows not recorded instead of zeros when tokens and cost are unrecorded", async () => {
    server.use(
      http.get("/jobs/unrecorded-001", () =>
        HttpResponse.json({
          job_id: "unrecorded-001",
          title: "Cached Gemini Job",
          arxiv_url: "https://arxiv.org/abs/1902.07153",
          arxiv_id: "1902.07153",
          source_kind: "arxiv",
          state: "AWAITING_APPROVAL",
          approved: false,
          cancelled: false,
          selected_claim_ids: [],
          dropped_claims: 0,
          verdict_counts: {
            MATCH_WITHIN_TOLERANCE: 0,
            MISMATCH: 0,
            BUILD_FAILED: 0,
            UNVERIFIABLE_NO_ARTIFACTS: 0,
          },
          created_at: "2026-12-25T10:00:00Z",
          updated_at: "2026-12-25T10:00:05Z",
          budget: {
            llm_tokens_used: 0,
            llm_tokens_cap: 100000,
            llm_cost_usd: 0,
            llm_cost_cap_usd: 1.0,
            wall_time_cap_s: 600,
            max_claims: 3,
            dropped_claims: 0,
          },
          trace: [],
        }),
      ),
    );

    renderFrame("unrecorded-001");

    expect(await screen.findByText("Cached Gemini Job")).toBeInTheDocument();
    expect(screen.getByText("not recorded (limit 100,000)")).toBeInTheDocument();
    expect(screen.getByText("not recorded (no model price configured)")).toBeInTheDocument();
    expect(screen.queryByText("0 / 100,000")).not.toBeInTheDocument();
    expect(screen.queryByText("$0.00 / $1.00")).not.toBeInTheDocument();
  });
});
