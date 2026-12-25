import { afterAll, afterEach, beforeAll, describe, expect, it, vi } from "vitest";
import { http, HttpResponse } from "msw";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { server } from "@/mocks/server";
import { resetDemoJobOverrides, setBackendDownSimulated } from "@/mocks/handlers";
import { ClaimsReviewPage } from "./ClaimsReviewPage";
import { extractEntryScriptPath } from "./RepoFilePreview";

beforeAll(() => server.listen({ onUnhandledRequest: "error" }));
afterEach(() => {
  vi.unstubAllEnvs();
  server.resetHandlers();
  resetDemoJobOverrides();
  setBackendDownSimulated(false);
  window.localStorage.clear();
});
afterAll(() => server.close());

function renderReview(jobId: string) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <MemoryRouter initialEntries={[`/jobs/${jobId}/review`]}>
        <Routes>
          <Route path="/jobs/:jobId/review" element={<ClaimsReviewPage />} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

describe("extractEntryScriptPath", () => {
  it("extracts script path or -m module from allowlisted argv", () => {
    expect(extractEntryScriptPath(["python", "eval.py", "--ckpt", "x.pt"])).toBe("eval.py");
    expect(extractEntryScriptPath(["python", "-m", "pkg.eval"])).toBe("pkg.eval");
  });
});

describe("ClaimsReviewPage", () => {
  it("expands LaTeX source grid with highlighted cell beside repo file preview", async () => {
    const user = userEvent.setup();
    renderReview("demo-mismatch-002");

    expect(await screen.findByText(/CIFAR-10 · accuracy/i)).toBeInTheDocument();
    expect(screen.getByText("91.2%")).toBeInTheDocument();
    expect(screen.getByText("±0.5 pp")).toBeInTheDocument();
    expect(screen.getByText("Not verifiable, and why")).toBeInTheDocument();
    expect(screen.getByText("NO_REPO")).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: /Expand source for Table 2 ResNet-20/i }));
    expect(await screen.findByTestId("latex-cell-highlight")).toHaveTextContent("91.2");
    expect(await screen.findByText(/Read-only untrusted preview of eval\.py/i)).toBeInTheDocument();
  });

  it("shows low-confidence warning for derived PDF demo job", async () => {
    renderReview("demo-pdf-lowconf-008");

    expect(await screen.findByText("0.72")).toBeInTheDocument();
    expect(screen.getByText("please check the highlighted cell")).toBeInTheDocument();
    expect(screen.getByText("PRIVATE_DATA")).toBeInTheDocument();
  });

  it("gates approval until >= 1 claim is selected and disables again after approval", async () => {
    const user = userEvent.setup();
    renderReview("demo-pdf-ok-005");

    const checkbox = await screen.findByRole("checkbox", {
      name: /Select claim CIFAR-10 accuracy/i,
    });
    const approveBtn = screen.getByRole("button", { name: "Approve and run 0 claims" });
    expect(approveBtn).toBeDisabled();
    expect(
      screen.getByText("Commands run in an isolated container with no network during the run."),
    ).toBeInTheDocument();

    await user.click(checkbox);
    const readyBtn = screen.getByRole("button", { name: "Approve and run 1 claim" });
    expect(readyBtn).toBeEnabled();

    await user.click(readyBtn);
    expect(await screen.findByText(/Approved for isolated offline execution/i)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Approved" })).toBeDisabled();
  });

  it("omits doubled dot on empty row_label and wraps long commands cleanly", async () => {
    const longArgv = [
      "python",
      "train.py",
      "--dataset",
      "cora",
      "--tuning",
      "--epochs",
      "150",
      "--checkpoint",
      "very_long_unbroken_checkpoint_name_without_spaces_0123456789abcdef.pt",
    ];
    server.use(
      http.get("/jobs/test-empty-row", () =>
        HttpResponse.json({
          job_id: "test-empty-row",
          arxiv_url: "https://arxiv.org/abs/1902.07153",
          arxiv_id: "1902.07153",
          source_kind: "arxiv",
          file_name: null,
          repo: { url: "https://github.com/Tiiiger/SGC", commit: "deadbeef" },
          state: "AWAITING_APPROVAL",
          failure_reason: null,
          approved: false,
          approved_at: null,
          approved_by: null,
          selected_claim_ids: [],
          cancelled: false,
          dropped_claims: 0,
          primary_verdict: null,
          verdict_counts: {},
          budget: {
            llm_tokens_used: 100,
            llm_tokens_cap: 100000,
            llm_cost_usd: 0.01,
            llm_cost_cap_usd: 1.0,
            wall_time_cap_s: 1800,
            max_claims: 3,
            dropped_claims: 0,
          },
          created_at: "2026-12-23T00:00:00Z",
          updated_at: "2026-12-23T00:00:00Z",
          artifact_dir: "/tmp/runs/test-empty-row",
          trace: [],
        }),
      ),
      http.get("/jobs/test-empty-row/claims", () =>
        HttpResponse.json({
          schema_version: "1.0",
          paper: { arxiv_id: "1902.07153", title: "SGC" },
          repo: { url: "https://github.com/Tiiiger/SGC", commit: "deadbeef" },
          claims: [
            {
              schema_version: "1.0",
              claim_id: "arxiv:1902.07153#tab2.r1.c1",
              paper_ref: {
                table: "Table 2",
                row_label: "",
                column_label: "Test Acc",
                cell_text: "81.0",
                cell_unit: "percent",
              },
              dataset: "Cora",
              metric: "accuracy",
              reported: 0.81,
              reported_resolution: 0.001,
              tolerance: { mode: "abs", value: 0.005 },
              entry: {
                argv: longArgv,
                cwd: ".",
                timeout_s: 600,
                seed: 42,
                deterministic: true,
                output: { kind: "regex", pattern: "Test Accuracy:\\s*([0-9.]+)" },
              },
              needs: { gpu: false, artifacts: [] },
              provenance: { model: "gemini", prompt_hash: "abc", confidence: 0.9 },
            },
          ],
          skipped: [],
          extraction_trace: { model: "gemini", prompt_hash: "abc", tokens: 100, cost: 0.01 },
        }),
      ),
    );

    renderReview("test-empty-row");

    expect(await screen.findByText("Table 2 · Test Acc")).toBeInTheDocument();
    expect(screen.queryByText(/·\s*·/)).not.toBeInTheDocument();
    expect(
      screen.getByRole("checkbox", { name: "Select claim Cora accuracy" }),
    ).toBeInTheDocument();
    expect(
      screen.getByRole("button", { name: "Expand source for Table 2" }),
    ).toBeInTheDocument();

    const codeEl = screen.getByText(longArgv.join(" "));
    expect(codeEl.className).toContain("whitespace-normal");
    expect(codeEl.className).toContain("[overflow-wrap:anywhere]");
    expect(codeEl.className).not.toContain("whitespace-nowrap");
  });

  it("hides demo fallback button on backend error in live mode", async () => {
    vi.stubEnv("VITE_DEMO_MODE", "false");
    server.use(
      http.get("/jobs/test-live-err", () => HttpResponse.error()),
      http.get("/jobs/test-live-err/claims", () => HttpResponse.error()),
    );

    renderReview("test-live-err");
    expect(await screen.findByText("Backend API unreachable")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Retry connection" })).toBeInTheDocument();
    expect(
      screen.queryByRole("button", { name: "Return to offline demo" }),
    ).not.toBeInTheDocument();
  });

  it("shows missing imports, marks torch/unknown not installable, keeps opt-in unticked, and sends boolean only", async () => {
    const user = userEvent.setup();
    let capturedBody: Record<string, unknown> | null = null;
    let isApproved = false;
    const makeJobResponse = () => ({
      job_id: "demo-pdf-ok-005",
      title: "PDF Demo",
      arxiv_url: "",
      arxiv_id: "",
      file_name: "paper.pdf",
      source_kind: "pdf_upload",
      repo: { url: "https://github.com/example/repo", commit: "deadbeef" },
      state: "AWAITING_APPROVAL",
      failure_reason: null,
      approved: isApproved,
      approved_at: isApproved ? "2026-12-24T00:00:00Z" : null,
      approved_by: isApproved ? "reviewer" : null,
      selected_claim_ids: (capturedBody?.selected_claim_ids as string[]) ?? [],
      cancelled: false,
      dropped_claims: 0,
      primary_verdict: null,
      install_missing_deps: Boolean(capturedBody?.install_missing_deps),
      added_dependencies: capturedBody?.install_missing_deps ? ["scipy==1.15.3"] : [],
      added_versions: {},
      created_at: "2026-12-24T00:00:00Z",
      updated_at: "2026-12-24T00:00:00Z",
      artifact_dir: "/tmp/demo-pdf-ok-005",
      budget: {
        llm_tokens_used: 0,
        llm_tokens_cap: 100000,
        llm_cost_usd: 0,
        llm_cost_cap_usd: 1,
        wall_time_cap_s: 600,
      },
      trace: [],
    });
    server.use(
      http.get("/jobs/demo-pdf-ok-005", () => HttpResponse.json(makeJobResponse())),
      http.get("/jobs/demo-pdf-ok-005/missing-deps", () =>
        HttpResponse.json({
          job_id: "demo-pdf-ok-005",
          status: "ok",
          error: null,
          manifests_found: ["requirements.txt"],
          inspected_files: ["eval.py"],
          items: [
            {
              import_name: "scipy",
              package_spec: "scipy==1.15.3",
              package_name: "scipy",
              installable: true,
              reason: null,
              referenced_in: ["eval.py"],
              claim_ids: ["c1"],
            },
            {
              import_name: "torch",
              package_spec: null,
              package_name: "torch",
              installable: false,
              reason:
                "Not installable: CPU-only torch wheels require download.pytorch.org, which is not in the sandbox allowlist.",
              referenced_in: ["eval.py"],
              claim_ids: ["c1"],
            },
            {
              import_name: "mysterypkg",
              package_spec: null,
              package_name: null,
              installable: false,
              reason: "Not in reviewed dependency allowlist.",
              referenced_in: ["eval.py"],
              claim_ids: ["c1"],
            },
          ],
          installable_specs: ["scipy==1.15.3"],
          warnings: [],
        }),
      ),
      http.post("/jobs/demo-pdf-ok-005/approve", async ({ request }) => {
        capturedBody = (await request.json()) as Record<string, unknown>;
        isApproved = true;
        return HttpResponse.json(makeJobResponse());
      }),
    );

    renderReview("demo-pdf-ok-005");
    expect(await screen.findByText(/→ scipy==1\.15\.3/)).toBeInTheDocument();
    expect(screen.getByText(/download\.pytorch\.org/)).toBeInTheDocument();
    expect(screen.getAllByText("Not installable")).toHaveLength(2);

    const optInCheckbox = screen.getByRole("checkbox", {
      name: /Install allowlisted missing dependencies/i,
    });
    expect(optInCheckbox).not.toBeChecked();

    await user.click(optInCheckbox);
    await user.click(screen.getByRole("checkbox", { name: /Select claim CIFAR-10 accuracy/i }));
    await user.click(screen.getByRole("button", { name: "Approve and run 1 claim" }));

    expect(await screen.findByText(/Approved for isolated offline execution/i)).toBeInTheDocument();
    expect(capturedBody).not.toBeNull();
    expect(capturedBody!["install_missing_deps"]).toBe(true);
    expect(Object.keys(capturedBody!).sort()).toEqual([
      "install_missing_deps",
      "selected_claim_ids",
    ]);
  });

  it("shows 'Could not check' on missing-deps error and does not block normal approval", async () => {
    const user = userEvent.setup();
    server.use(
      http.get("/jobs/demo-pdf-ok-005/missing-deps", () =>
        HttpResponse.json({
          job_id: "demo-pdf-ok-005",
          status: "error",
          error: "HTTP 429 rate limited",
          manifests_found: [],
          inspected_files: [],
          items: [],
          installable_specs: [],
          warnings: [],
        }),
      ),
    );

    renderReview("demo-pdf-ok-005");
    expect(await screen.findByTestId("missing-deps-error")).toHaveTextContent(
      /Could not check missing dependencies/i,
    );
    expect(screen.queryByText(/No missing third-party imports/i)).not.toBeInTheDocument();

    await user.click(screen.getByRole("checkbox", { name: /Select claim CIFAR-10 accuracy/i }));
    const approveBtn = screen.getByRole("button", { name: "Approve and run 1 claim" });
    expect(approveBtn).toBeEnabled();
    await user.click(approveBtn);
    expect(await screen.findByText(/Approved for isolated offline execution/i)).toBeInTheDocument();
  });

  it("distinguishes no-repo PDF with tables from no tables and escapes script text", async () => {
    server.use(
      http.get("/jobs/no-repo-tables-1", () =>
        HttpResponse.json({
          job_id: "no-repo-tables-1",
          title: "No Repo With Tables",
          arxiv_url: "pdf:abcdef123456",
          arxiv_id: null,
          source_kind: "pdf_upload",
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
      http.get("/jobs/no-repo-tables-1/claims", () =>
        HttpResponse.json({
          schema_version: "1.1",
          paper: {
            arxiv_id: null,
            title: "No Repo With Tables",
            source_kind: "pdf_upload",
            source_sha256: "a".repeat(64),
          },
          repo: null,
          claims: [],
          skipped: [
            { hint: "No public GitHub repository link found in PDF.", reason_code: "NO_REPO" },
            {
              hint: "Table 1 <script>alert(1)</script> (page 2): 3 numeric cells; not checked, no public repo. e.g. Ours | Acc: 81.0",
              reason_code: "NO_REPO",
            },
            {
              hint: "Table 2 (page 3): 2 numeric cells; not checked, no public repo. e.g. Base | F1: 72.5",
              reason_code: "NO_REPO",
            },
            {
              hint: "2 other table(s) had no numeric cells.",
              reason_code: "NO_REPO",
            },
          ],
          extraction_trace: { model: "none", prompt_hash: "", tokens: 0, cost: 0 },
        }),
      ),
    );

    const { container } = renderReview("no-repo-tables-1");
    expect(
      await screen.findByText(
        "2 tables found; values listed below, not checked because no repo is linked",
      ),
    ).toBeInTheDocument();
    expect(screen.getByText(/2 other tables had no numeric cells\./i)).toBeInTheDocument();
    expect(
      screen.getByText(/Table 1 <script>alert\(1\)<\/script> \(page 2\)/i),
    ).toBeInTheDocument();
    expect(container.querySelector("script")).toBeNull();
    expect(
      screen.getByText("Approve is disabled because no public GitHub repository is linked."),
    ).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Approve and run 0 claims/i })).toBeDisabled();
  });

  it("shows no result tables heading when a no-repo PDF has no tables", async () => {
    server.use(
      http.get("/jobs/no-repo-empty-1", () =>
        HttpResponse.json({
          job_id: "no-repo-empty-1",
          title: "No Repo No Tables",
          arxiv_url: "pdf:abcdef123456",
          arxiv_id: null,
          source_kind: "pdf_upload",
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
      http.get("/jobs/no-repo-empty-1/claims", () =>
        HttpResponse.json({
          schema_version: "1.1",
          paper: {
            arxiv_id: null,
            title: "No Repo No Tables",
            source_kind: "pdf_upload",
            source_sha256: "b".repeat(64),
          },
          repo: null,
          claims: [],
          skipped: [
            { hint: "No public GitHub repository link found in PDF.", reason_code: "NO_REPO" },
            { hint: "No parseable tables found in paper.", reason_code: "NO_REPO" },
          ],
          extraction_trace: { model: "none", prompt_hash: "", tokens: 0, cost: 0 },
        }),
      ),
    );

    renderReview("no-repo-empty-1");
    expect(await screen.findByText("No result tables found in this paper")).toBeInTheDocument();
    expect(screen.getByText("No parseable tables found in paper.")).toBeInTheDocument();
    expect(
      screen.getByText("Approve is disabled because no public GitHub repository is linked."),
    ).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Approve and run 0 claims/i })).toBeDisabled();
  });

  it("shows View report button on REPORTED runner_kind none job", async () => {
    server.use(
      http.get("/jobs/no-repo-done-1", () =>
        HttpResponse.json({
          job_id: "no-repo-done-1",
          title: "No Repo Done",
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
      http.get("/jobs/no-repo-done-1/claims", () =>
        HttpResponse.json({
          schema_version: "1.1",
          paper: {
            arxiv_id: null,
            title: "No Repo Done",
            source_kind: "pdf_upload",
            source_sha256: "c".repeat(64),
          },
          repo: null,
          claims: [],
          skipped: [
            { hint: "No public GitHub repository link found in PDF.", reason_code: "NO_REPO" },
            {
              hint: "Table 1 (page 2): 2 numeric cells; not checked, no public repo. e.g. Ours | Acc: 81.0",
              reason_code: "NO_REPO",
            },
          ],
          extraction_trace: { model: "none", prompt_hash: "", tokens: 0, cost: 0 },
        }),
      ),
    );

    renderReview("no-repo-done-1");
    expect(await screen.findByRole("link", { name: "View report" })).toHaveAttribute(
      "href",
      "/jobs/no-repo-done-1/report",
    );
    expect(screen.getByRole("button", { name: /Approve and run 0 claims/i })).toBeDisabled();
  });
});
