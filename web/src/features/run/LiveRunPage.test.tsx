import { afterAll, afterEach, beforeAll, describe, expect, it } from "vitest";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { server } from "@/mocks/server";
import { LiveRunPage } from "./LiveRunPage";
import { VirtualLogViewer } from "./VirtualLogViewer";

beforeAll(() => server.listen({ onUnhandledRequest: "error" }));
afterEach(() => {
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
});
