import { afterAll, afterEach, beforeAll, describe, expect, it } from "vitest";
import { http, HttpResponse } from "msw";
import { render, screen } from "@testing-library/react";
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
  });
});
