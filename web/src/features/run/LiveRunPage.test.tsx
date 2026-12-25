import { afterAll, afterEach, beforeAll, describe, expect, it, vi } from "vitest";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { createMemoryRouter, MemoryRouter, Route, RouterProvider, Routes } from "react-router-dom";
import { http, HttpResponse } from "msw";
import { JobErrorFallback } from "@/components/JobErrorFallback";
import { server } from "@/mocks/server";
import { LiveRunPage } from "./LiveRunPage";
import { VirtualLogViewer } from "./VirtualLogViewer";

beforeAll(() => server.listen({ onUnhandledRequest: "error" }));
afterEach(() => {
  vi.unstubAllEnvs();
  server.resetHandlers();
  window.localStorage.clear();
});
afterAll(() => server.close());

function renderRun(jobId: string) {
  return render(
    <MemoryRouter initialEntries={[`/jobs/${jobId}/run`]}>
      <Routes>
        <Route path="/jobs/:jobId/run" element={<LiveRunPage />} />
      </Routes>
    </MemoryRouter>,
  );
}

describe("LiveRunPage", () => {
  it("replays mismatch run with Phase A/B, network: none, sparklines, and log pause/search", async () => {
    const user = userEvent.setup();
    renderRun("demo-mismatch-002");

    expect(await screen.findByText(/arxiv:2401\.01234v2#tab2\.r3\.c2/i)).toBeInTheDocument();
    expect(screen.getByTestId("global-network-none")).toHaveTextContent("network: none");
    expect(screen.getByText(/Phase A · install \(network: allowlist\)/i)).toBeInTheDocument();
    expect(screen.getByText(/Phase B · run \(network: none\)/i)).toBeInTheDocument();
    expect(screen.getByRole("img", { name: /CPU usage/i })).toBeInTheDocument();
    expect(screen.getByRole("img", { name: /Memory usage/i })).toBeInTheDocument();

    const pauseBtn = screen.getByRole("button", { name: /Pause auto-scroll/i });
    await user.click(pauseBtn);
    expect(screen.getByRole("button", { name: /Resume auto-scroll/i })).toHaveAttribute(
      "aria-pressed",
      "true",
    );

    await user.type(screen.getByLabelText("Search log lines"), "Run 1 Test acc");
    expect(screen.getByText("1 match")).toBeInTheDocument();
    expect(screen.getByText(/Run 1 Test acc: 0\.864/)).toBeInTheDocument();
  });

  it("replays build-failed and gpu-skip stories cleanly", async () => {
    const first = renderRun("demo-build-003");
    expect(await screen.findByText(/BUILD_FAILED/i)).toBeInTheDocument();
    first.unmount();

    renderRun("demo-gpu-004");
    expect(await screen.findByText(/GPU_REQUIRED/i)).toBeInTheDocument();
  });
});

describe("VirtualLogViewer plain-text escaping", () => {
  it("renders hostile HTML/script log lines as plain escaped text only", () => {
    const hostile = `<script>alert("xss")</script><img src=x onerror="alert(2)">`;
    const { container } = render(
      <VirtualLogViewer
        lines={[
          {
            seq: 1,
            timestamp: "2026-12-20T12:00:00Z",
            stream: "stdout",
            line: hostile,
          },
        ]}
      />,
    );

    expect(screen.getByText(hostile)).toBeInTheDocument();
    expect(container.querySelector("script")).toBeNull();
    expect(container.querySelector("img")).toBeNull();
  });

  it("handles missing or non-ISO timestamps and missing lines without crashing", () => {
    render(
      <VirtualLogViewer
        lines={[
          { seq: 1, timestamp: undefined, stream: undefined, line: "[phase_a] cache hit" },
          { seq: 2, timestamp: "2026-12-23T13:15:42Z", stream: "stderr", line: undefined },
          { seq: 3, timestamp: "short", stream: "stdout", line: "ok" },
        ]}
      />,
    );

    expect(screen.getByText("[phase_a] cache hit")).toBeInTheDocument();
    expect(screen.getByText("—")).toBeInTheDocument();
    expect(screen.getByText("13:15:42")).toBeInTheDocument();
    expect(screen.getByText("short")).toBeInTheDocument();
    expect(screen.getByText("ok")).toBeInTheDocument();
  });
});

describe("LiveRunPage real sandbox event shape", () => {
  it("renders ts-only log_line, Phase A cache-hit network:none, claim_started argv, job_failed, and missing/zero metrics", async () => {
    vi.stubEnv("VITE_DEMO_MODE", "false");
    server.use(
      http.get("/jobs/real-job-1", () =>
        HttpResponse.json({
          job_id: "real-job-1",
          title: "Real Run",
          arxiv_url: "https://arxiv.org/abs/1902.07153",
          arxiv_id: "1902.07153",
          file_name: null,
          source_kind: "arxiv",
          repo: null,
          state: "FAILED",
          failure_reason: "RUNNER_ERROR",
          approved: true,
          approved_at: null,
          approved_by: "maintainer",
          selected_claim_ids: ["arxiv:1902.07153#tab2.r1.c1"],
          cancelled: false,
          dropped_claims: 0,
          primary_verdict: null,
          runner_kind: "sandbox",
          created_at: "2026-12-23T12:00:00Z",
          updated_at: "2026-12-23T12:00:10Z",
          artifact_dir: "/runs/real-job-1",
          budget: {
            llm_tokens_used: 0,
            llm_tokens_cap: 100000,
            llm_cost_usd: 0,
            llm_cost_cap_usd: 1,
            wall_time_cap_s: 600,
          },
          trace: [],
        }),
      ),
      http.get("/jobs/real-job-1/events", () =>
        HttpResponse.json({
          job_id: "real-job-1",
          since_seq: null,
          events: [
            {
              seq: 1,
              ts: "2026-12-23T12:00:01.123456+00:00",
              type: "claim_started",
              claim_id: "arxiv:1902.07153#tab2.r1.c1",
              payload: { argv: ["python", "citation.py", "--tuned"] },
            },
            {
              seq: 2,
              ts: "2026-12-23T12:00:02.000000+00:00",
              type: "phase_started",
              claim_id: "arxiv:1902.07153#tab2.r1.c1",
              payload: { phase: "A_install", network: "none" },
            },
            {
              seq: 3,
              ts: "2026-12-23T12:00:02.500000+00:00",
              type: "log_line",
              claim_id: "arxiv:1902.07153#tab2.r1.c1",
              payload: {
                stream: "stdout",
                line: "[phase_a] cache hit abc123; skipped proxy install/prefetch",
              },
            },
            {
              seq: 4,
              ts: "2026-12-23T12:00:03.000000+00:00",
              type: "resource_sample",
              claim_id: "arxiv:1902.07153#tab2.r1.c1",
              payload: { cpu_pct: 0.0, mem_mb: null, elapsed_s: 1.5 },
            },
            {
              seq: 5,
              ts: "2026-12-23T12:00:04.000000+00:00",
              type: "log_line",
              claim_id: "arxiv:1902.07153#tab2.r1.c1",
              payload: { truncated: true, original_bytes: 5000, preview: "{...}" },
            },
            {
              seq: 6,
              ts: "2026-12-23T12:00:05.000000+00:00",
              type: "job_failed",
              claim_id: null,
              payload: { error_code: "RUNNER_NOT_CONFIGURED", detail: "Missing repo config." },
            },
          ],
        }),
      ),
    );

    renderRun("real-job-1");

    expect(
      await screen.findByText("[phase_a] cache hit abc123; skipped proxy install/prefetch"),
    ).toBeInTheDocument();
    expect(screen.getByText("12:00:02")).toBeInTheDocument();
    expect(screen.getByText(/Phase A · cached \(network: none\)/i)).toBeInTheDocument();
    expect(screen.getByTestId("claim-started-argv")).toHaveTextContent(
      "$ python citation.py --tuned",
    );
    expect(screen.getByTestId("job-failed-banner")).toHaveTextContent(
      "RUNNER_NOT_CONFIGURED: Missing repo config.",
    );
    // Real emitted 0.0 cpu_pct displays truthfully; missing mem_mb shows not recorded.
    expect(screen.getByRole("img", { name: /CPU usage: latest 0\.0 %/i })).toBeInTheDocument();
    expect(
      screen.getByRole("group", { name: /Memory usage: not recorded for this run/i }),
    ).toBeInTheDocument();
    // Missing timeout_s does not invent 600 s.
    expect(screen.getByText("1.5 s / —")).toBeInTheDocument();
    expect(screen.getByTestId("data-mode-banner")).toHaveAttribute("data-mode", "live");
  });

  it("never crashes when an event has a null payload or missing ts", async () => {
    vi.stubEnv("VITE_DEMO_MODE", "false");
    server.use(
      http.get("/jobs/real-job-2", () =>
        HttpResponse.json({
          job_id: "real-job-2",
          title: "Partial Event",
          arxiv_url: "https://arxiv.org/abs/1902.07153",
          arxiv_id: "1902.07153",
          file_name: null,
          source_kind: "arxiv",
          repo: null,
          state: "RUNNING",
          failure_reason: null,
          approved: true,
          approved_at: null,
          approved_by: "maintainer",
          selected_claim_ids: ["c1"],
          cancelled: false,
          dropped_claims: 0,
          primary_verdict: null,
          runner_kind: "sandbox",
          created_at: "2026-12-23T12:00:00Z",
          updated_at: "2026-12-23T12:00:01Z",
          artifact_dir: "/runs/real-job-2",
          budget: {
            llm_tokens_used: 0,
            llm_tokens_cap: 100000,
            llm_cost_usd: 0,
            llm_cost_cap_usd: 1,
            wall_time_cap_s: 600,
          },
          trace: [],
        }),
      ),
      http.get("/jobs/real-job-2/events", () =>
        HttpResponse.json({
          job_id: "real-job-2",
          since_seq: null,
          events: [
            { seq: 1, type: "phase_started", claim_id: "c1", payload: null },
            { seq: 2, type: "log_line", claim_id: "c1", payload: { line: "hello" } },
          ],
        }),
      ),
    );

    renderRun("real-job-2");
    expect(await screen.findByText("hello")).toBeInTheDocument();
    expect(screen.getByText("—")).toBeInTheDocument();
    expect(screen.getByText(/Phase A · install \(network: pending\)/i)).toBeInTheDocument();
    expect(screen.getByTestId("resource-samples-empty")).toHaveTextContent(
      /not recorded for this run/i,
    );
    expect(screen.getByText("not recorded / —")).toBeInTheDocument();
  });

  it("computes elapsed time from event timestamps when elapsed_s is absent and shows Demo banner in mock mode", async () => {
    vi.stubEnv("VITE_DEMO_MODE", "false");
    server.use(
      http.get("/jobs/real-job-ts", () =>
        HttpResponse.json({
          job_id: "real-job-ts",
          title: "Timestamp Elapsed",
          arxiv_url: "https://arxiv.org/abs/1902.07153",
          arxiv_id: "1902.07153",
          file_name: null,
          source_kind: "arxiv",
          repo: null,
          state: "REPORTED",
          failure_reason: null,
          approved: true,
          approved_at: null,
          approved_by: "maintainer",
          selected_claim_ids: ["c1"],
          cancelled: false,
          dropped_claims: 0,
          primary_verdict: "MATCH_WITHIN_TOLERANCE",
          runner_kind: "sandbox",
          created_at: "2026-12-25T10:00:00Z",
          updated_at: "2026-12-25T10:00:12Z",
          artifact_dir: "/runs/real-job-ts",
          budget: {
            llm_tokens_used: 0,
            llm_tokens_cap: 100000,
            llm_cost_usd: 0,
            llm_cost_cap_usd: 1,
            wall_time_cap_s: 600,
          },
          trace: [],
        }),
      ),
      http.get("/jobs/real-job-ts/events", () =>
        HttpResponse.json({
          job_id: "real-job-ts",
          since_seq: null,
          events: [
            {
              seq: 1,
              ts: "2026-12-25T10:00:00Z",
              type: "phase_started",
              claim_id: "c1",
              payload: { phase: "A_install", network: "allowlist" },
            },
            {
              seq: 2,
              ts: "2026-12-25T10:00:12Z",
              type: "verdict_ready",
              claim_id: "c1",
              payload: { verdict: "MATCH_WITHIN_TOLERANCE", reason_code: "IN_BAND" },
            },
          ],
        }),
      ),
    );

    const first = renderRun("real-job-ts");
    expect(await screen.findByText("12.0 s (from timestamps) / —")).toBeInTheDocument();
    expect(screen.getByTestId("resource-samples-empty")).toHaveTextContent(
      /not recorded for this run/i,
    );
    expect(screen.getByTestId("data-mode-banner")).toHaveAttribute("data-mode", "live");
    first.unmount();

    vi.stubEnv("VITE_DEMO_MODE", "true");
    renderRun("demo-mismatch-002");
    expect(await screen.findByTestId("data-mode-banner")).toHaveAttribute("data-mode", "demo");
    expect(screen.getByTestId("data-mode-banner")).toHaveTextContent(/Demo \/ Mock data/i);
  });

  it("shows nothing-was-run message with no phase cards or timers for REPORTED runner_kind none", async () => {
    vi.stubEnv("VITE_DEMO_MODE", "false");
    server.use(
      http.get("/jobs/no-repo-reported", () =>
        HttpResponse.json({
          job_id: "no-repo-reported",
          title: "No Repo Reported Job",
          arxiv_url: "pdf:abcdef123456",
          arxiv_id: null,
          source_kind: "pdf_upload",
          state: "REPORTED",
          runner_kind: "none",
          approved: false,
          cancelled: false,
          selected_claim_ids: [],
          dropped_claims: 0,
          verdict_counts: {
            MATCH_WITHIN_TOLERANCE: 0,
            MISMATCH: 0,
            BUILD_FAILED: 0,
            UNVERIFIABLE_NO_ARTIFACTS: 2,
          },
          created_at: "2026-12-25T10:00:00Z",
          updated_at: "2026-12-25T10:00:01Z",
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
      http.get("/jobs/no-repo-reported/events", () =>
        HttpResponse.json({ job_id: "no-repo-reported", since_seq: null, events: [] }),
      ),
    );

    renderRun("no-repo-reported");
    expect(
      await screen.findByText("Nothing was run: no public repository was linked."),
    ).toBeInTheDocument();
    expect(screen.queryByText(/Phase A/i)).not.toBeInTheDocument();
    expect(screen.queryByText(/Phase B/i)).not.toBeInTheDocument();
    expect(screen.queryByText(/Elapsed vs timeout/i)).not.toBeInTheDocument();
    expect(screen.queryByText(/network: none/i)).not.toBeInTheDocument();
    expect(screen.queryByText(/Sandbox execution/i)).not.toBeInTheDocument();
    expect(screen.getByRole("link", { name: "View report" })).toHaveAttribute(
      "href",
      "/jobs/no-repo-reported/report",
    );
  });
});

describe("JobErrorFallback", () => {
  it("catches thrown render errors on /jobs/:jobId/* child routes", async () => {
    const spy = vi.spyOn(console, "error").mockImplementation(() => {});
    function Boom() {
      throw new Error("Simulated render crash");
      return null;
    }
    const router = createMemoryRouter(
      [
        {
          path: "/jobs/:jobId",
          errorElement: <JobErrorFallback />,
          children: [{ path: "run", element: <Boom /> }],
        },
      ],
      { initialEntries: ["/jobs/job-boom/run"] },
    );
    try {
      render(<RouterProvider router={router} />);
      expect(await screen.findByTestId("job-error-fallback")).toBeInTheDocument();
      expect(screen.getByText("Simulated render crash")).toBeInTheDocument();
      expect(screen.getByRole("link", { name: "Back to job history" })).toHaveAttribute(
        "href",
        "/jobs",
      );
    } finally {
      spy.mockRestore();
    }
  });
});
