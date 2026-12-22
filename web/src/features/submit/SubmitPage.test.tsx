import { describe, expect, it, vi, beforeEach, afterEach } from "vitest";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter } from "react-router-dom";
import { ERROR_MESSAGES, GENERIC_ERROR_MESSAGE, getHelpfulErrorMessage } from "./errorMessages";
import { MAX_PDF_BYTES, SubmitPage, validateArxivInput, validateOptionalRepoUrl } from "./SubmitPage";

function renderSubmitPage() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter>
        <SubmitPage />
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

describe("errorMessages", () => {
  const agreedCodes = [
    "NOT_PDF",
    "FILE_TOO_LARGE",
    "NO_TEXT_LAYER",
    "PDF_PARSE_FAILED",
    "UPLOAD_DISABLED",
    "CONSENT_REQUIRED",
    "INVALID_URL",
    "NOT_ARXIV",
    "BUDGET_EXCEEDED",
    "EXECUTE_DISABLED",
  ];
  const repoCodes = [
    "INVALID_PDF",
    "PDF_TOO_LARGE",
    "PDF_ENCRYPTED",
    "PDF_PAGE_LIMIT",
    "HASH_MISMATCH",
    "NO_REPO",
    "PUBLIC_CONFIRMATION_REQUIRED",
    "PRIVATE_REPO",
    "RATE_LIMITED",
    "BACKEND_DOWN",
  ];

  it("maps all agreed upload contract codes and observed repo codes", () => {
    for (const code of [...agreedCodes, ...repoCodes]) {
      expect(ERROR_MESSAGES[code]).toBeTruthy();
      expect(getHelpfulErrorMessage(code)).toBe(ERROR_MESSAGES[code]);
    }
  });

  it("returns a calm generic fallback for unknown codes without detail", () => {
    expect(getHelpfulErrorMessage("SOMETHING_NEW")).toBe(GENERIC_ERROR_MESSAGE);
    expect(getHelpfulErrorMessage(undefined)).toBe(GENERIC_ERROR_MESSAGE);
  });
});

describe("SubmitPage validators", () => {
  it("validates arXiv URLs and bare IDs", () => {
    expect(validateArxivInput("2401.01234")).toBeNull();
    expect(validateArxivInput("2401.01234v2")).toBeNull();
    expect(validateArxivInput("https://arxiv.org/abs/2401.01234v2")).toBeNull();
    expect(validateArxivInput("https://arxiv.org/pdf/2401.01234.pdf")).toBeNull();
    expect(validateArxivInput("https://example.com/paper")).toBe("NOT_ARXIV");
    expect(validateArxivInput("not a url")).toBe("INVALID_URL");
    expect(validateArxivInput("")).toBe("INVALID_URL");
  });

  it("validates optional GitHub repository URLs", () => {
    expect(validateOptionalRepoUrl("")).toBeNull();
    expect(validateOptionalRepoUrl("https://github.com/owner/repo")).toBeNull();
    expect(validateOptionalRepoUrl("http://github.com/owner/repo")).toBe("INVALID_URL");
    expect(validateOptionalRepoUrl("https://gitlab.com/owner/repo")).toBe("INVALID_URL");
  });
});

describe("SubmitPage UI", () => {
  beforeEach(() => {
    vi.stubGlobal(
      "fetch",
      vi.fn(() =>
        Promise.resolve({
          ok: true,
          status: 200,
          json: () => Promise.resolve({ jobs: [] }),
        } as Response),
      ),
    );
  });

  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it("supports keyboard arrow switching, Try an example, collapsed Limits, and sandbox toggle default off", async () => {
    const user = userEvent.setup();
    renderSubmitPage();

    const arxivTab = screen.getByRole("tab", { name: /arXiv link/i });
    const pdfTab = screen.getByRole("tab", { name: /Upload PDF/i });
    expect(arxivTab).toHaveAttribute("aria-selected", "true");

    arxivTab.focus();
    await user.keyboard("{ArrowRight}");
    expect(pdfTab).toHaveAttribute("aria-selected", "true");
    expect(screen.getByRole("button", { name: /Upload PDF file/i })).toBeInTheDocument();

    const sandboxSwitch = screen.getByRole("switch", {
      name: /Enable sandbox execution after extraction/i,
    });
    expect(sandboxSwitch).not.toBeChecked();

    const limitsDetails = screen.getByText(/Limits & sandbox policy/i).closest("details");
    expect(limitsDetails).not.toHaveAttribute("open");

    await user.click(screen.getByRole("button", { name: /Try an example/i }));
    expect(arxivTab).toHaveAttribute("aria-selected", "true");
    expect(screen.getByLabelText(/arXiv URL or ID/i)).toHaveValue(
      "https://arxiv.org/abs/2401.01234v2",
    );
  });

  it("blocks submit without consent and validates non-arXiv URLs", async () => {
    const user = userEvent.setup();
    renderSubmitPage();

    await user.type(screen.getByLabelText(/arXiv URL or ID/i), "https://example.org/paper");
    await user.click(screen.getByRole("button", { name: /Extract claims/i }));

    expect(screen.getByText(ERROR_MESSAGES.NOT_ARXIV!)).toBeInTheDocument();
    expect(screen.getByText(ERROR_MESSAGES.CONSENT_REQUIRED!)).toBeInTheDocument();
  });

  it("rejects non-PDF spoofed bytes and oversize files client-side", async () => {
    const user = userEvent.setup();
    const { container } = renderSubmitPage();

    await user.click(screen.getByRole("tab", { name: /Upload PDF/i }));
    const fileInput = container.querySelector('input[type="file"]') as HTMLInputElement;

    const fakePdf = new File(["NOT-A-PDF-HEADER"], "fake.pdf", { type: "application/pdf" });
    await user.upload(fileInput, fakePdf);
    await waitFor(() => {
      expect(screen.getByText(ERROR_MESSAGES.NOT_PDF!)).toBeInTheDocument();
    });

    const hugePdf = new File([new Uint8Array(4)], "huge.pdf", { type: "application/pdf" });
    Object.defineProperty(hugePdf, "size", { value: MAX_PDF_BYTES + 1024 });
    await user.upload(fileInput, hugePdf);
    await waitFor(() => {
      expect(screen.getByText(ERROR_MESSAGES.FILE_TOO_LARGE!)).toBeInTheDocument();
    });
  });
});
