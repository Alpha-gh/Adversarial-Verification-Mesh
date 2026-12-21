import { afterAll, afterEach, beforeAll, describe, expect, it } from "vitest";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { server } from "@/mocks/server";
import { resetDemoJobOverrides } from "@/mocks/handlers";
import { MISMATCH_VERDICT } from "@/mocks/stories";
import { AuthorFixDrawer } from "./AuthorFixDrawer";
import { validateAndBuildOverlay } from "./overlayValidation";

beforeAll(() => server.listen({ onUnhandledRequest: "error" }));
afterEach(() => {
  server.resetHandlers();
  resetDemoJobOverrides();
  window.localStorage.clear();
});
afterAll(() => server.close());

describe("validateAndBuildOverlay", () => {
  it("blocks shell operators, traversal, bad pins, and secret env keys", () => {
    const bad = validateAndBuildOverlay({
      claimId: "c1",
      baseCommand: ["python", "eval.py"],
      extraFlagsText: "--foo; rm -rf /",
      depPinsText: "not_a_pin",
      envVarsText: "GEMINI_API_KEY=secret",
    });
    expect(bad.valid).toBe(false);
    expect(bad.errors.flags).toBeTruthy();
    expect(bad.errors.pins).toBeTruthy();
    expect(bad.errors.env).toBeTruthy();

    const traversal = validateAndBuildOverlay({
      claimId: "c1",
      baseCommand: ["python", "eval.py"],
      extraFlagsText: "--ckpt ../../etc/passwd",
      depPinsText: "",
      envVarsText: "",
    });
    expect(traversal.errors.flags).toMatch(/traversal/i);
  });
});

describe("AuthorFixDrawer", () => {
  it("submits valid overlay to PENDING_APPROVAL, preserves earlier verdict, and escapes text", async () => {
    const user = userEvent.setup();
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });

    const { container } = render(
      <QueryClientProvider client={qc}>
        <AuthorFixDrawer
          open
          onClose={() => {}}
          jobId="demo-mismatch-002"
          verdict={MISMATCH_VERDICT}
        />
      </QueryClientProvider>,
    );

    expect(await screen.findByText(/Earlier verdict preserved/i)).toBeInTheDocument();

    await user.type(screen.getByLabelText("Extra CLI flags"), "--seed 123");
    await user.type(screen.getByLabelText(/Dependency pins/i), "timm==0.9.16");
    await user.type(
      screen.getByLabelText(/Environment variables/i),
      "CUBLAS_WORKSPACE_CONFIG=:4096:8",
    );

    expect(
      screen.getByText(/python eval\.py --ckpt resnet20\.pt --seed 123/i),
    ).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: /Submit fix for approval/i }));
    expect(await screen.findByText(/PENDING_APPROVAL/i)).toBeInTheDocument();
    expect(screen.getByText(/OVERLAY_SUBMITTED/i)).toBeInTheDocument();
    expect(screen.getByText(/INITIAL_VERDICT/i)).toBeInTheDocument();

    // Hostile HTML in input is rejected by validation AND rendered strictly as plain text.
    const hostile = `<img src=x onerror=alert(1)>`;
    await user.type(screen.getByLabelText("Extra CLI flags"), hostile);
    expect(screen.getByText(/Shell operators/i)).toBeInTheDocument();
    expect(container.querySelector("img")).toBeNull();
  });
});
