import { afterAll, afterEach, beforeAll, describe, expect, it, vi } from "vitest";
import { render, screen } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { http, HttpResponse } from "msw";
import { server } from "@/mocks/server";
import PdfSourceViewer from "./PdfSourceViewer";

beforeAll(() => server.listen({ onUnhandledRequest: "error" }));
afterEach(() => {
  vi.unstubAllEnvs();
  server.resetHandlers();
});
afterAll(() => server.close());

describe("PdfSourceViewer", () => {
  it("prepends VITE_API_BASE_URL and falls back to parsed table grid on 404", async () => {
    vi.stubEnv("VITE_API_BASE_URL", "http://api.example.test/api");
    let requestedUrl = "";

    server.use(
      http.get("http://api.example.test/api/jobs/job-404/source/pdf", ({ request }) => {
        requestedUrl = request.url;
        return HttpResponse.json(
          { code: "NOT_FOUND", detail: "No stored PDF available for job job-404." },
          { status: 404 },
        );
      }),
      http.get("http://api.example.test/api/jobs/job-404/source/tables", () =>
        HttpResponse.json({
          job_id: "job-404",
          tables: [
            {
              table_id: "tab1",
              label: "Table 1",
              caption: "Fallback table caption",
              column_headers: ["Model", "Acc"],
              row_headers: ["SGC"],
              cells: [
                { row: 0, col: 0, text: "SGC" },
                { row: 0, col: 1, text: "81.0%", claim_id: "claim-1" },
              ],
            },
          ],
        }),
      ),
    );

    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(
      <QueryClientProvider client={qc}>
        <PdfSourceViewer
          jobId="job-404"
          hint={{ claim_id: "claim-1", page_number: 1, match_text: "81.0%" }}
        />
      </QueryClientProvider>,
    );

    expect(await screen.findByTestId("pdf-preview-unavailable")).toHaveTextContent(
      /PDF preview unavailable/i,
    );
    expect(requestedUrl).toBe("http://api.example.test/api/jobs/job-404/source/pdf");
    expect(await screen.findByTestId("latex-cell-highlight")).toHaveTextContent("81.0%");
  });
});
