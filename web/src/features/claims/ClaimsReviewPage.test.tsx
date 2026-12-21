import { afterAll, afterEach, beforeAll, describe, expect, it } from "vitest";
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
});
