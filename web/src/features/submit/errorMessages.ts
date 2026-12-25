/**
 * Maps BOTH the repo's observed FastAPI error codes AND the agreed upload contract
 * error codes to calm, constructive user-facing sentences.
 *
 * Differences between the two sets are recorded in docs/ui/api_requests.md.
 */

export const ERROR_MESSAGES: Record<string, string> = {
  // Agreed upload & intake contract codes
  NOT_PDF:
    "This file does not appear to be a valid PDF (%PDF header missing). Choose an uncorrupted PDF document.",
  FILE_TOO_LARGE:
    "This PDF exceeds the 20 MB upload limit. Try a smaller file or link the paper's arXiv URL instead.",
  NO_TEXT_LAYER:
    "This PDF has no selectable text layer (it looks scanned). Optical character recognition is not supported yet — try the paper's arXiv URL or a text-based PDF.",
  PDF_PARSE_FAILED:
    "Mesh could not safely read this PDF's structure or pages. Confirm the file opens cleanly in a PDF viewer and try again.",
  UPLOAD_DISABLED:
    "PDF uploads are currently disabled on this server instance. Use a public arXiv link instead.",
  CONSENT_REQUIRED:
    "Please confirm that this paper and linked repository are public before submitting.",
  INVALID_URL:
    "Enter a valid public URL (arxiv.org/abs/..., arxiv.org/pdf/..., bare arXiv ID, or github.com/owner/repo).",
  NOT_ARXIV:
    "Only public arxiv.org links and bare arXiv IDs are accepted on the arXiv tab. To check another paper, switch to Upload PDF.",
  BUDGET_EXCEEDED:
    "This run reached the configured job token or wall-time budget. Adjust limits or wait before starting another job.",
  EXECUTE_DISABLED:
    "Sandbox execution is disabled on this server. You can still inspect extracted claims and review evidence in offline mode.",

  // Additional repo / Stage 1 codes observed in src/mesh/ingest & src/mesh/api
  INVALID_PDF:
    "This file is not a valid readable PDF. Check that it is uncorrupted and starts with %PDF.",
  PDF_TOO_LARGE:
    "This PDF exceeds the maximum allowed file size (20 MB). Try a smaller file.",
  PDF_ENCRYPTED:
    "Encrypted or password-protected PDFs cannot be processed. Upload an unencrypted copy.",
  PDF_PAGE_LIMIT:
    "This PDF exceeds the 200-page safety limit. Try linking the paper's arXiv URL instead.",
  HASH_MISMATCH:
    "The file's SHA-256 digest did not match the expected hash. Re-select the file and retry.",
  NO_REPO:
    "No public GitHub repository was found for this paper. Add a public github.com/owner/repo URL if the paper provides one.",
  PUBLIC_CONFIRMATION_REQUIRED:
    "Confirm the public-paper consent checkbox before sending this document for claim extraction.",
  PRIVATE_REPO:
    "Only public github.com repositories can be verified. Make sure the repository is publicly accessible.",
  RATE_LIMITED:
    "An upstream API rate limit was reached (HTTP 403/429). Wait a moment and retry, or configure a token on the backend.",
  BACKEND_DOWN:
    "Mesh could not reach the backend API. Retry the connection or switch back to offline demo mode.",
};

export const GENERIC_ERROR_MESSAGE =
  "Something went wrong while processing this request. Check your inputs and try again, or switch to offline demo mode.";

export function getHelpfulErrorMessage(code?: string | null, fallbackDetail?: string): string {
  const cleanDetail =
    fallbackDetail && fallbackDetail.trim().length > 0 && fallbackDetail.length < 180
      ? fallbackDetail.trim()
      : null;
  if (code) {
    const normalized = code.trim().toUpperCase();
    const mapped = ERROR_MESSAGES[normalized];
    if (mapped) {
      if (normalized === "PDF_PARSE_FAILED" && cleanDetail) {
        return `${mapped} (${cleanDetail})`;
      }
      return mapped;
    }
  }
  if (cleanDetail) {
    return cleanDetail;
  }
  return GENERIC_ERROR_MESSAGE;
}
