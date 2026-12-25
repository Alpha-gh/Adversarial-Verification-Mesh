import { afterAll, afterEach, beforeAll, describe, expect, it, vi } from "vitest";
import { http, HttpResponse } from "msw";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { server } from "@/mocks/server";
import { ALL_DEMO_VERDICTS } from "@/mocks/stories";
import {
  buildIssueDraftMarkdown,
  buildLocalFallbackReportMarkdown,
  getLikelyCauses,
  LOCAL_REPORT_LABEL,
} from "./hypotheses";
import { ResultsPage } from "./ResultsPage";
import { VerdictCard } from "./VerdictCard";

beforeAll(() => server.listen({ onUnhandledRequest: "error" }));
afterEach(() => {
  vi.unstubAllEnvs();
  server.resetHandlers();
  window.localStorage.clear();
});
afterAll(() => server.close());

const FORBIDDEN_RE = /\b(fraud|fake|wrong|lie|lies|liar)\b/i;

function renderResults(jobId: string) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <MemoryRouter initialEntries={[`/jobs/${jobId}/results`]}>
        <Routes>
          <Route path="/jobs/:jobId/results" element={<ResultsPage />} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

describe("constructive wording & local fallback label", () => {
  it("contains zero accusatory words across all 4 verdict stories", () => {
    for (const v of ALL_DEMO_VERDICTS) {
      const causes = getLikelyCauses(v).join(" ");
      const draft = buildIssueDraftMarkdown("job-1", v);
      expect(causes).not.toMatch(FORBIDDEN_RE);
      expect(draft).not.toMatch(FORBIDDEN_RE);
    }
  });

  it("labels local fallback report clearly at the top", () => {
    const md = buildLocalFallbackReportMarkdown("job-1", ALL_DEMO_VERDICTS);
    expect(md.startsWith(`> ${LOCAL_REPORT_LABEL}`)).toBe(true);
  });

  it("suggests updating the requirements file for IMPORT_ERROR and notes overlay pins are not applied", () => {
    const baseBuild = ALL_DEMO_VERDICTS.find((v) => v.verdict === "BUILD_FAILED")!;
    const importError = { ...baseBuild, reason_code: "IMPORT_ERROR" as const };
    const causes = getLikelyCauses(importError).join(" ");
    expect(causes).toMatch(/requirements file/i);
    expect(causes).toMatch(/not applied yet/i);
    expect(causes).not.toMatch(/unblock re-verification/i);
    expect(causes).not.toMatch(FORBIDDEN_RE);
  });
});

describe("ResultsPage & VerdictCard", () => {
  it("renders summary strip, VerdictCard, What we ran, and constructive download hint", async () => {
    renderResults("demo-mismatch-002");

    expect(await screen.findByText("arxiv:2401.01234v2#tab2.r3.c2")).toBeInTheDocument();
    expect(screen.getAllByText("91.2%").length).toBeGreaterThanOrEqual(1);
    expect(screen.getAllByText("86.4%").length).toBeGreaterThanOrEqual(1);
    expect(screen.getAllByText("-4.8 pp").length).toBeGreaterThanOrEqual(1);
    expect(screen.getByText("What we ran")).toBeInTheDocument();
    expect(screen.getByText(new RegExp(LOCAL_REPORT_LABEL))).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Authors: submit a fix/i })).toBeInTheDocument();
  });

  it("escapes hostile traceback strings strictly as plain text", () => {
    const baseBuild = ALL_DEMO_VERDICTS.find((v) => v.verdict === "BUILD_FAILED")!;
    const hostileTraceback = `<img src=x onerror="alert(1)"><script>bad()</script>`;
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const { container } = render(
      <QueryClientProvider client={qc}>
        <VerdictCard
          jobId="job-xss"
          verdict={{ ...baseBuild, traceback: hostileTraceback }}
          allVerdicts={[baseBuild]}
          onOpenAuthorFix={() => {}}
        />
      </QueryClientProvider>,
    );

    expect(screen.getByText(hostileTraceback)).toBeInTheDocument();
    expect(container.querySelector("script")).toBeNull();
    expect(container.querySelector("img")).toBeNull();
  });

  it("displays 'Run with added dependencies' banner with recorded versions when opted in", async () => {
    server.use(
      http.get("/jobs/job-added-1/verdicts", () =>
        HttpResponse.json({
          schema_version: "1.0",
          job_id: "job-added-1",
          arxiv_id: "2401.01234v2",
          paper_id: null,
          created_at: "2026-12-24T00:00:00Z",
          runner_kind: "sandbox",
          install_missing_deps: true,
          added_dependencies: ["scipy==1.15.3"],
          added_versions: { scipy: "1.15.3" },
          verdicts: [ALL_DEMO_VERDICTS[0]],
        }),
      ),
    );

    renderResults("job-added-1");
    expect(await screen.findByTestId("added-deps-banner")).toHaveTextContent(
      /Run with added dependencies:\s*scipy==1\.15\.3/i,
    );
    expect(screen.getByTestId("data-mode-banner")).toHaveAttribute("data-mode", "demo");
  });

  it("shows Live API mode banner and downloads report using VITE_API_BASE_URL", async () => {
    vi.stubEnv("VITE_DEMO_MODE", "false");
    vi.stubEnv("VITE_API_BASE_URL", "http://api.example.test/api");
    let reportUrl = "";

    const origCreate = URL.createObjectURL;
    const origRevoke = URL.revokeObjectURL;
    Object.defineProperty(URL, "createObjectURL", {
      configurable: true,
      writable: true,
      value: vi.fn(() => "blob:test"),
    });
    Object.defineProperty(URL, "revokeObjectURL", {
      configurable: true,
      writable: true,
      value: vi.fn(),
    });
    const clickSpy = vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => {});

    server.use(
      http.get("http://api.example.test/api/jobs/job-live-dl/verdicts", () =>
        HttpResponse.json({
          schema_version: "1.0",
          job_id: "job-live-dl",
          arxiv_id: "2401.01234v2",
          paper_id: null,
          created_at: "2026-12-25T00:00:00Z",
          runner_kind: "sandbox",
          verdicts: [ALL_DEMO_VERDICTS[0]],
        }),
      ),
      http.get("http://api.example.test/api/jobs/job-live-dl/report", ({ request }) => {
        reportUrl = request.url;
        return new HttpResponse("# Server Report\n", {
          headers: { "Content-Type": "text/markdown" },
        });
      }),
    );

    try {
      const user = userEvent.setup();
      renderResults("job-live-dl");
      expect(await screen.findByTestId("data-mode-banner")).toHaveAttribute("data-mode", "live");
      await user.click(await screen.findByRole("button", { name: /Download report/i }));
      expect(await screen.findByText("Downloaded server report.")).toBeInTheDocument();
      expect(reportUrl).toBe("http://api.example.test/api/jobs/job-live-dl/report?format=md");
    } finally {
      Object.defineProperty(URL, "createObjectURL", {
        configurable: true,
        writable: true,
        value: origCreate,
      });
      Object.defineProperty(URL, "revokeObjectURL", {
        configurable: true,
        writable: true,
        value: origRevoke,
      });
      clickSpy.mockRestore();
    }
  });

  it("shows no-code-run banner without sandbox claims for runner_kind none", async () => {
    vi.stubEnv("VITE_DEMO_MODE", "false");
    vi.stubEnv("VITE_API_BASE_URL", "http://api.example.test/api");
    server.use(
      http.get("http://api.example.test/api/jobs/job-no-repo/verdicts", () =>
        HttpResponse.json({
          schema_version: "1.1",
          job_id: "job-no-repo",
          arxiv_id: null,
          paper_id: "pdf:abcdef123456",
          created_at: "2026-12-25T00:00:00Z",
          runner_kind: "none",
          verdicts: [
            {
              schema_version: "1.1",
              claim_id: "pdf:abcdef123456#skipped.0",
              verdict: "UNVERIFIABLE_NO_ARTIFACTS",
              reason_code: "NO_REPO",
              reported: null,
              measured_runs: [],
              measured_agg: null,
              delta: null,
              tolerance_applied: null,
              commands_run: [],
              runs: [],
              env: { image_digest: "none", python: "3.11", packages: {}, commit: "none" },
              seed: null,
              traceback: null,
              judge_version: "0.1.0",
            },
          ],
        }),
      ),
    );

    renderResults("job-no-repo");
    const banner = await screen.findByTestId("runner-provenance-banner");
    expect(banner).toHaveTextContent(/No code was run: no public repository was linked/i);
    expect(banner).not.toHaveTextContent(/sandbox/i);
    expect(screen.queryByText(/Runner unknown/i)).not.toBeInTheDocument();
    expect(screen.getByTestId("verdict-card-pdf:abcdef123456#skipped.0")).toBeInTheDocument();
  });
});
