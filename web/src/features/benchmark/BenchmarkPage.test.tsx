import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { afterAll, afterEach, beforeAll, describe, expect, it } from "vitest";
import { BenchmarkPage } from "./BenchmarkPage";
import { server } from "@/mocks/server";

beforeAll(() => server.listen({ onUnhandledRequest: "error" }));
afterEach(() => server.resetHandlers());
afterAll(() => server.close());

function renderBenchmark() {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  return render(
    <QueryClientProvider client={client}>
      <BenchmarkPage />
    </QueryClientProvider>,
  );
}

describe("BenchmarkPage", () => {
  it("shows honest empty state, n/a metrics, canonical contract names, and two golden cases awaiting run", async () => {
    renderBenchmark();

    expect(await screen.findByText("No benchmark run recorded yet")).toBeInTheDocument();
    expect(screen.getAllByText("n/a").length).toBeGreaterThanOrEqual(4);

    // Confusion matrix uses canonical contract names, never BUILD_FAILURE
    const matrixHeading = screen.getByRole("heading", { name: "Confusion matrix" });
    const matrixCard = matrixHeading.closest("div")?.parentElement;
    expect(matrixCard).toBeTruthy();
    expect(within(matrixCard!).getAllByText("BUILD_FAILED").length).toBeGreaterThanOrEqual(1);
    expect(
      within(matrixCard!).getAllByText("UNVERIFIABLE_NO_ARTIFACTS").length,
    ).toBeGreaterThanOrEqual(1);
    expect(screen.queryByText("BUILD_FAILURE")).not.toBeInTheDocument();

    // Two golden fixtures listed as Awaiting run
    expect(screen.getByText("case-valid-control-001")).toBeInTheDocument();
    expect(screen.getByText("case-seeded-error-001")).toBeInTheDocument();
    expect(screen.getAllByText("Awaiting run")).toHaveLength(2);
  });

  it("filters per-case definitions by category and expected verdict", async () => {
    const user = userEvent.setup();
    renderBenchmark();

    await screen.findByText("case-valid-control-001");

    const categorySelect = screen.getByLabelText("Category");
    await user.selectOptions(categorySelect, "seeded_error");

    expect(screen.queryByText("case-valid-control-001")).not.toBeInTheDocument();
    expect(screen.getByText("case-seeded-error-001")).toBeInTheDocument();

    const verdictSelect = screen.getByLabelText("Expected verdict");
    await user.selectOptions(verdictSelect, "MATCH_WITHIN_TOLERANCE");
    expect(screen.getByText("No benchmark cases match the current filters.")).toBeInTheDocument();
  });

  it("shows a clear error alert when benchmark fixtures fail to parse", async () => {
    server.use(
      http.get("/benchmark", () =>
        HttpResponse.json(
          {
            code: "FIXTURE_PARSE_ERROR",
            detail: 'Failed to parse benchmark fixture "broken.yaml": missing required field "case_id".',
          },
          { status: 500 },
        ),
      ),
    );

    renderBenchmark();

    const alert = await screen.findByRole("alert");
    expect(within(alert).getByText("Benchmark data could not be loaded")).toBeInTheDocument();
    expect(within(alert).getByText(/FIXTURE_PARSE_ERROR/)).toBeInTheDocument();
  });
});
