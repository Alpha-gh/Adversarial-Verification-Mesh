import { afterAll, afterEach, beforeAll, describe, expect, it, vi } from "vitest";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { http, HttpResponse } from "msw";
import { server } from "@/mocks/server";
import { MISMATCH_VERDICT } from "@/mocks/stories";
import { AuthorFixDrawer } from "./AuthorFixDrawer";
import { OverlaysPage } from "./OverlaysPage";
import { validateAndBuildOverlay } from "./overlayValidation";

beforeAll(() => server.listen({ onUnhandledRequest: "error" }));
afterEach(() => {
  vi.unstubAllEnvs();
  server.resetHandlers();
});
afterAll(() => server.close());

function renderOverlays(jobId: string) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <MemoryRouter initialEntries={[`/jobs/${jobId}/overlays`]}>
        <Routes>
          <Route path="/jobs/:jobId/overlays" element={<OverlaysPage />} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

describe("validateAndBuildOverlay contract compatibility", () => {
  it("emits dependency_pins and env keys with empty collections instead of null comments", () => {
    const empty = validateAndBuildOverlay({
      claimId: "c1",
      baseCommand: ["python", "eval.py"],
      extraFlagsText: "--seed 7",
      depPinsText: "",
      envVarsText: "",
    });
    expect(empty.valid).toBe(true);
    expect(empty.yaml).toContain("extra_flags:");
    expect(empty.yaml).toContain('  - "--seed"');
    expect(empty.yaml).toContain('  - "7"');
    expect(empty.yaml).toContain("dependency_pins: []");
    expect(empty.yaml).toContain("env: {}");
    expect(empty.yaml).not.toContain("# none");
    expect(empty.yaml).not.toContain("dep_pins");
    expect(empty.yaml).not.toContain("env_vars");

    const populated = validateAndBuildOverlay({
      claimId: "c1",
      baseCommand: ["python", "eval.py"],
      extraFlagsText: "",
      depPinsText: "timm==0.9.16",
      envVarsText: "CUBLAS_WORKSPACE_CONFIG=:4096:8",
    });
    expect(populated.valid).toBe(true);
    expect(populated.yaml).toContain("extra_flags: []");
    expect(populated.yaml).toContain("dependency_pins:");
    expect(populated.yaml).toContain('  - "timm==0.9.16"');
    expect(populated.yaml).toContain("env:");
    expect(populated.yaml).toContain('  CUBLAS_WORKSPACE_CONFIG: ":4096:8"');
  });

  it("rejects non-exact version specifiers like >= to match backend _PIN_RE", () => {
    const bad = validateAndBuildOverlay({
      claimId: "c1",
      baseCommand: ["python", "eval.py"],
      extraFlagsText: "",
      depPinsText: "timm>=0.9.16",
      envVarsText: "",
    });
    expect(bad.valid).toBe(false);
    expect(bad.errors.pins).toMatch(/package==version/i);
  });
});

describe("AuthorFixDrawer backend shape", () => {
  it("shows recorded-only pin notice, handles AWAITING_APPROVAL without raw_yaml, and labels runner provenance", async () => {
    vi.stubEnv("VITE_DEMO_MODE", "false");
    server.use(
      http.get("/jobs/job-live-1/overlays", () =>
        HttpResponse.json({
          job_id: "job-live-1",
          overlays: [
            {
              overlay_id: "ovl-await",
              job_id: "job-live-1",
              claim_id: "c1",
              overlay_hash: "deadbeef",
              state: "AWAITING_APPROVAL",
              extra_flags: ["--seed", "99"],
              dep_pins: ["timm==0.9.16"],
              env_vars: {},
              submitted_by: "author",
              decided_by: null,
              decision_reason: null,
              created_at: "2026-12-23T00:00:00Z",
              updated_at: "2026-12-23T00:00:00Z",
            },
            {
              overlay_id: "ovl-done",
              job_id: "job-live-1",
              claim_id: "c1",
              overlay_hash: "cafebabe",
              state: "RERUN_DONE",
              runner_kind: "stub",
              extra_flags: ["--seed", "42"],
              dep_pins: [],
              env_vars: {},
              submitted_by: "author",
              decided_by: "maintainer",
              decision_reason: null,
              created_at: "2026-12-23T00:01:00Z",
              updated_at: "2026-12-23T00:02:00Z",
            },
          ],
          status_log: [],
        }),
      ),
    );

    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(
      <QueryClientProvider client={qc}>
        <AuthorFixDrawer
          open
          onClose={() => {}}
          jobId="job-live-1"
          verdict={MISMATCH_VERDICT}
        />
      </QueryClientProvider>,
    );

    expect(
      screen.getByText(/recorded only and are not applied during re-runs/i),
    ).toBeInTheDocument();
    expect(await screen.findByText("ovl-await")).toBeInTheDocument();
    expect(screen.getByText("AWAITING_APPROVAL")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Approve & re-run" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Reject" })).toBeInTheDocument();
    expect(screen.getByText("ovl-done")).toBeInTheDocument();
    expect(screen.getByText("Stub runner (not real)")).toBeInTheDocument();
  });
});

describe("OverlaysPage", () => {
  it("renders overlays, pin limitation notice, supports approve/reject, and surfaces 503 RUNNER_UNAVAILABLE", async () => {
    vi.stubEnv("VITE_DEMO_MODE", "false");
    let currentState = "AWAITING_APPROVAL";
    let rejectedCalled = false;
    server.use(
      http.get("/jobs/job-ovl-1/overlays", () =>
        HttpResponse.json({
          job_id: "job-ovl-1",
          overlays: [
            {
              overlay_id: "ovl-1",
              job_id: "job-ovl-1",
              claim_id: "claim-1",
              overlay_hash: "abc12345",
              state: currentState,
              runner_kind: currentState === "RERUN_DONE" ? "unknown" : undefined,
              extra_flags: ["--batch-size", "32"],
              dep_pins: ["torch==2.1.0"],
              env_vars: { SEED: "42" },
              submitted_by: "author",
              decided_by: null,
              decision_reason: null,
              created_at: "2026-12-23T00:00:00Z",
              updated_at: "2026-12-23T00:00:00Z",
            },
          ],
          status_log: [
            {
              timestamp: "2026-12-23T00:00:00Z",
              overlay_id: "ovl-1",
              claim_id: "claim-1",
              event: "OVERLAY_SUBMITTED",
              detail: "Awaiting maintainer review.",
              actor: "author",
            },
          ],
        }),
      ),
      http.post("/overlays/ovl-1/approve", () =>
        HttpResponse.json(
          { code: "RUNNER_UNAVAILABLE", detail: "Docker daemon is not running." },
          { status: 503 },
        ),
      ),
      http.post("/overlays/ovl-1/reject", () => {
        rejectedCalled = true;
        currentState = "REJECTED";
        return HttpResponse.json({
          overlay_id: "ovl-1",
          job_id: "job-ovl-1",
          claim_id: "claim-1",
          overlay_hash: "abc12345",
          state: "REJECTED",
          extra_flags: ["--batch-size", "32"],
          dep_pins: ["torch==2.1.0"],
          env_vars: { SEED: "42" },
          submitted_by: "author",
          decided_by: "maintainer",
          decision_reason: null,
          created_at: "2026-12-23T00:00:00Z",
          updated_at: "2026-12-23T00:01:00Z",
        });
      }),
    );

    const user = userEvent.setup();
    renderOverlays("job-ovl-1");

    expect(await screen.findByText(/ovl-1 · claim-1/i)).toBeInTheDocument();
    expect(screen.getByText(/not applied/i)).toBeInTheDocument();
    expect(screen.getByText("--batch-size 32")).toBeInTheDocument();
    expect(screen.getByText("torch==2.1.0")).toBeInTheDocument();
    expect(screen.getByText("SEED=42")).toBeInTheDocument();
    expect(screen.getByText("OVERLAY_SUBMITTED")).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "Approve & re-run" }));
    expect(await screen.findByRole("alert")).toHaveTextContent(/Docker daemon is not running/i);

    await user.click(screen.getByRole("button", { name: "Reject" }));
    expect(await screen.findByText("REJECTED")).toBeInTheDocument();
    expect(rejectedCalled).toBe(true);
  });

  it("shows runner unknown badge on legacy completed overlay without runner_kind", async () => {
    vi.stubEnv("VITE_DEMO_MODE", "false");
    server.use(
      http.get("/jobs/job-ovl-legacy/overlays", () =>
        HttpResponse.json({
          job_id: "job-ovl-legacy",
          overlays: [
            {
              overlay_id: "ovl-legacy",
              job_id: "job-ovl-legacy",
              claim_id: "claim-1",
              overlay_hash: "11223344",
              state: "RERUN_DONE",
              extra_flags: [],
              dep_pins: [],
              env_vars: {},
              submitted_by: "author",
              decided_by: "maintainer",
              decision_reason: null,
              created_at: "2026-12-23T00:00:00Z",
              updated_at: "2026-12-23T00:01:00Z",
            },
          ],
          status_log: [],
        }),
      ),
    );

    renderOverlays("job-ovl-legacy");
    expect(await screen.findByText("Runner unknown")).toBeInTheDocument();
  });
});
