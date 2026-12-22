import {
  useEffect,
  useId,
  useRef,
  useState,
  type DragEvent,
  type FormEvent,
  type KeyboardEvent,
} from "react";
import { Link, useNavigate } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import {
  AlertCircle,
  ArrowRight,
  ChevronDown,
  FileText,
  Link2,
  ShieldCheck,
  Sparkles,
  Upload,
  X,
} from "lucide-react";
import { ApiError, apiFetchJson } from "@/api/client";
import { BackendDownState } from "@/components/BackendDownState";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { setBackendDownSimulated } from "@/mocks/handlers";
import { getHelpfulErrorMessage } from "./errorMessages";

export const MAX_PDF_BYTES = 20 * 1024 * 1024;
const EXAMPLE_ARXIV_URL = "https://arxiv.org/abs/2401.01234v2";

type InputMode = "arxiv" | "pdf";

interface JobListRow {
  job_id: string;
  title: string;
  source_kind: string;
  state: string;
  created_at?: string;
}

interface JobCreateResponse {
  job_id: string;
  state: string;
}

const ARXIV_ID_RE = /^(?:\d{4}\.\d{4,5}(?:v\d+)?|[a-z-]+(?:\.[A-Z]{2})?\/\d{7}(?:v\d+)?)$/i;
const GITHUB_REPO_RE = /^https:\/\/github\.com\/[A-Za-z0-9_.-]+\/[A-Za-z0-9_.-]+(?:\.git)?\/?$/;

export function validateArxivInput(raw: string): string | null {
  const trimmed = raw.trim();
  if (!trimmed) {
    return "INVALID_URL";
  }
  if (ARXIV_ID_RE.test(trimmed)) {
    return null;
  }
  let parsed: URL;
  try {
    parsed = new URL(trimmed);
  } catch {
    return "INVALID_URL";
  }
  if (parsed.protocol !== "https:" && parsed.protocol !== "http:") {
    return "INVALID_URL";
  }
  const host = parsed.hostname.toLowerCase();
  if (host !== "arxiv.org" && host !== "www.arxiv.org") {
    return "NOT_ARXIV";
  }
  const path = parsed.pathname;
  const absMatch = /^\/abs\/(.+?)\/?$/.exec(path);
  const pdfMatch = /^\/pdf\/(.+?)(?:\.pdf)?\/?$/.exec(path);
  const candidate = absMatch?.[1] ?? pdfMatch?.[1];
  if (!candidate || !ARXIV_ID_RE.test(candidate)) {
    return "INVALID_URL";
  }
  return null;
}

export function validateOptionalRepoUrl(raw: string): string | null {
  const trimmed = raw.trim();
  if (!trimmed) {
    return null;
  }
  if (!GITHUB_REPO_RE.test(trimmed)) {
    return "INVALID_URL";
  }
  return null;
}

async function hasPdfMagicBytes(file: File): Promise<boolean> {
  if (file.size < 4) {
    return false;
  }
  const head = file.slice(0, 4);
  let buf: ArrayBuffer;
  if (typeof head.arrayBuffer === "function") {
    buf = await head.arrayBuffer();
  } else {
    buf = await new Promise<ArrayBuffer>((resolve, reject) => {
      const reader = new FileReader();
      reader.onload = () => resolve(reader.result as ArrayBuffer);
      reader.onerror = () => reject(reader.error ?? new Error("File read failed"));
      reader.readAsArrayBuffer(head);
    });
  }
  const bytes = new Uint8Array(buf);
  return bytes[0] === 0x25 && bytes[1] === 0x50 && bytes[2] === 0x44 && bytes[3] === 0x46;
}

function formatBytes(bytes: number): string {
  if (bytes < 1024) {
    return `${bytes} B`;
  }
  if (bytes < 1024 * 1024) {
    return `${(bytes / 1024).toFixed(1)} KB`;
  }
  return `${(bytes / (1024 * 1024)).toFixed(2)} MB`;
}

export function SubmitPage() {
  const navigate = useNavigate();
  const arxivInputId = useId();
  const repoInputId = useId();
  const consentId = useId();
  const executeId = useId();
  const arxivTabId = useId();
  const pdfTabId = useId();
  const arxivPanelId = useId();
  const pdfPanelId = useId();

  const fileInputRef = useRef<HTMLInputElement | null>(null);
  const arxivTabRef = useRef<HTMLButtonElement | null>(null);
  const pdfTabRef = useRef<HTMLButtonElement | null>(null);

  const [mode, setMode] = useState<InputMode>("arxiv");
  const [arxivUrl, setArxivUrl] = useState("");
  const [repoUrl, setRepoUrl] = useState("");
  const [selectedFile, setSelectedFile] = useState<File | null>(null);
  const [fileChecking, setFileChecking] = useState(false);
  const [isDragging, setIsDragging] = useState(false);
  const [consentChecked, setConsentChecked] = useState(false);
  const [executeInSandbox, setExecuteInSandbox] = useState(false);

  const [fieldErrors, setFieldErrors] = useState<{
    arxiv?: string;
    file?: string;
    repo?: string;
    consent?: string;
  }>({});
  const [submitError, setSubmitError] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);
  const [uploadProgress, setUploadProgress] = useState<number>(0);
  const [refreshTick, setRefreshTick] = useState(0);

  useEffect(() => {
    const handler = () => setRefreshTick((n) => n + 1);
    window.addEventListener("mesh:demo-state-change", handler);
    return () => window.removeEventListener("mesh:demo-state-change", handler);
  }, []);

  const jobsQuery = useQuery({
    queryKey: ["jobs", "recent", refreshTick],
    queryFn: () => apiFetchJson<{ jobs: JobListRow[] }>("/jobs"),
    retry: false,
  });

  const handleTabKeyDown = (e: KeyboardEvent<HTMLButtonElement>) => {
    if (e.key === "ArrowRight" || e.key === "ArrowLeft") {
      e.preventDefault();
      const next: InputMode = mode === "arxiv" ? "pdf" : "arxiv";
      setMode(next);
      setSubmitError(null);
      if (next === "arxiv") {
        arxivTabRef.current?.focus();
      } else {
        pdfTabRef.current?.focus();
      }
    } else if (e.key === "Home") {
      e.preventDefault();
      setMode("arxiv");
      arxivTabRef.current?.focus();
    } else if (e.key === "End") {
      e.preventDefault();
      setMode("pdf");
      pdfTabRef.current?.focus();
    }
  };

  const inspectAndSetFile = async (file: File | null) => {
    setSubmitError(null);
    setUploadProgress(0);
    if (!file) {
      setSelectedFile(null);
      return;
    }
    if (file.size > MAX_PDF_BYTES) {
      setSelectedFile(null);
      setFieldErrors((prev) => ({
        ...prev,
        file: getHelpfulErrorMessage("FILE_TOO_LARGE"),
      }));
      return;
    }
    setFileChecking(true);
    try {
      const ok = await hasPdfMagicBytes(file);
      if (!ok) {
        setSelectedFile(null);
        setFieldErrors((prev) => ({
          ...prev,
          file: getHelpfulErrorMessage("NOT_PDF"),
        }));
        return;
      }
      setSelectedFile(file);
      setFieldErrors((prev) => ({ ...prev, file: undefined }));
    } finally {
      setFileChecking(false);
    }
  };

  const handleDrop = (e: DragEvent<HTMLDivElement>) => {
    e.preventDefault();
    setIsDragging(false);
    const file = e.dataTransfer.files?.[0] ?? null;
    void inspectAndSetFile(file);
  };

  const handleDropZoneKeyDown = (e: KeyboardEvent<HTMLDivElement>) => {
    if (e.key === "Enter" || e.key === " ") {
      e.preventDefault();
      fileInputRef.current?.click();
    }
  };

  const handleTryExample = () => {
    setMode("arxiv");
    setArxivUrl(EXAMPLE_ARXIV_URL);
    setRepoUrl("");
    setFieldErrors((prev) => ({ ...prev, arxiv: undefined, repo: undefined }));
    setSubmitError(null);
  };

  const handleSubmit = async (e: FormEvent<HTMLFormElement>) => {
    e.preventDefault();
    setSubmitError(null);

    const nextErrors: typeof fieldErrors = {};

    if (mode === "arxiv") {
      const arxivCode = validateArxivInput(arxivUrl);
      if (arxivCode) {
        nextErrors.arxiv = getHelpfulErrorMessage(arxivCode);
      }
    } else if (!selectedFile) {
      nextErrors.file = "Choose a PDF file starting with %PDF bytes (up to 20 MB).";
    }

    const repoCode = validateOptionalRepoUrl(repoUrl);
    if (repoCode) {
      nextErrors.repo = getHelpfulErrorMessage(repoCode);
    }

    if (!consentChecked) {
      nextErrors.consent = getHelpfulErrorMessage("CONSENT_REQUIRED");
    }

    setFieldErrors(nextErrors);
    if (Object.keys(nextErrors).length > 0) {
      return;
    }

    setSubmitting(true);
    setUploadProgress(mode === "pdf" ? 25 : 0);

    try {
      let created: JobCreateResponse;
      if (mode === "arxiv") {
        created = await apiFetchJson<JobCreateResponse>("/jobs", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            arxiv_url: arxivUrl.trim(),
            repo_url: repoUrl.trim() || undefined,
            confirm_public: true,
            execute: executeInSandbox,
          }),
        });
      } else {
        setUploadProgress(60);
        const form = new FormData();
        form.append("file", selectedFile!);
        form.append("confirm_public", "true");
        form.append("execute", String(executeInSandbox));
        if (repoUrl.trim()) {
          form.append("repo_url", repoUrl.trim());
        }
        created = await apiFetchJson<JobCreateResponse>("/jobs/upload", {
          method: "POST",
          body: form,
        });
        setUploadProgress(100);
      }

      navigate(`/jobs/${created.job_id}/review`);
    } catch (err) {
      setUploadProgress(0);
      if (err instanceof ApiError) {
        setSubmitError(getHelpfulErrorMessage(err.code, err.message));
      } else {
        setSubmitError(getHelpfulErrorMessage(null));
      }
    } finally {
      setSubmitting(false);
    }
  };

  const recentJobs = (jobsQuery.data?.jobs ?? []).slice(0, 5);

  return (
    <div className="flex flex-col gap-6">
      <header className="border-b border-[var(--border-hairline)] pb-4">
        <p className="font-mono-tabular text-[11px] font-medium uppercase tracking-[0.14em] text-[var(--ink-secondary)]">
          Submit · /check
        </p>
        <h1 className="mt-1 font-[var(--font-serif)] text-2xl font-medium text-[var(--ink-primary)] sm:text-3xl">
          Check a paper
        </h1>
        <p className="mt-2 max-w-2xl text-sm text-[var(--ink-secondary)]">
          Submit a public arXiv link or upload a text-based PDF. Mesh extracts table claims first
          and waits for your review before any optional sandbox run.
        </p>
      </header>

      <div className="grid gap-6 lg:grid-cols-[minmax(0,1fr)_320px]">
        <Card>
          <CardHeader className="flex flex-row flex-wrap items-center justify-between gap-3">
            <CardTitle>Paper source</CardTitle>
            <Button
              type="button"
              variant="outline"
              size="sm"
              onClick={handleTryExample}
              className="gap-1.5"
            >
              <Sparkles className="h-3.5 w-3.5" aria-hidden="true" />
              Try an example
            </Button>
          </CardHeader>

          <CardContent>
            <form onSubmit={(e) => void handleSubmit(e)} noValidate className="flex flex-col gap-5">
              {/* Segmented input mode selector */}
              <div
                role="tablist"
                aria-label="Paper input method"
                className="inline-grid w-full grid-cols-2 rounded-[var(--radius-sm)] border border-[var(--border-hairline)] bg-[var(--bg-subtle)] p-1 sm:w-auto sm:inline-flex"
              >
                <button
                  ref={arxivTabRef}
                  id={arxivTabId}
                  type="button"
                  role="tab"
                  aria-selected={mode === "arxiv"}
                  aria-controls={arxivPanelId}
                  tabIndex={mode === "arxiv" ? 0 : -1}
                  onClick={() => {
                    setMode("arxiv");
                    setSubmitError(null);
                  }}
                  onKeyDown={handleTabKeyDown}
                  className={`inline-flex items-center justify-center gap-2 rounded-[var(--radius-sm)] px-4 py-2 text-sm font-medium cursor-pointer focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[var(--accent)] ${
                    mode === "arxiv"
                      ? "bg-[var(--bg-surface)] text-[var(--ink-primary)] shadow-[var(--shadow-xs)]"
                      : "text-[var(--ink-secondary)] hover:text-[var(--ink-primary)]"
                  }`}
                >
                  <Link2 className="h-4 w-4" aria-hidden="true" />
                  arXiv link
                </button>
                <button
                  ref={pdfTabRef}
                  id={pdfTabId}
                  type="button"
                  role="tab"
                  aria-selected={mode === "pdf"}
                  aria-controls={pdfPanelId}
                  tabIndex={mode === "pdf" ? 0 : -1}
                  onClick={() => {
                    setMode("pdf");
                    setSubmitError(null);
                  }}
                  onKeyDown={handleTabKeyDown}
                  className={`inline-flex items-center justify-center gap-2 rounded-[var(--radius-sm)] px-4 py-2 text-sm font-medium cursor-pointer focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[var(--accent)] ${
                    mode === "pdf"
                      ? "bg-[var(--bg-surface)] text-[var(--ink-primary)] shadow-[var(--shadow-xs)]"
                      : "text-[var(--ink-secondary)] hover:text-[var(--ink-primary)]"
                  }`}
                >
                  <Upload className="h-4 w-4" aria-hidden="true" />
                  Upload PDF
                </button>
              </div>

              {/* arXiv input panel */}
              {mode === "arxiv" ? (
                <div
                  key="arxiv-panel"
                  id={arxivPanelId}
                  role="tabpanel"
                  aria-labelledby={arxivTabId}
                  className="flex flex-col gap-1.5"
                >
                  <label
                    htmlFor={arxivInputId}
                    className="text-sm font-medium text-[var(--ink-primary)]"
                  >
                    arXiv URL or ID
                  </label>
                  <input
                    id={arxivInputId}
                    name="arxiv_url"
                    type="text"
                    value={arxivUrl}
                    onChange={(e) => {
                      setArxivUrl(e.target.value);
                      if (fieldErrors.arxiv) {
                        setFieldErrors((prev) => ({ ...prev, arxiv: undefined }));
                      }
                    }}
                    placeholder="https://arxiv.org/abs/2401.01234v2 or 2401.01234"
                    aria-invalid={Boolean(fieldErrors.arxiv)}
                    aria-describedby={fieldErrors.arxiv ? `${arxivInputId}-err` : `${arxivInputId}-hint`}
                    className="h-10 w-full rounded-[var(--radius-sm)] border border-[var(--border-strong)] bg-[var(--bg-canvas)] px-3 font-mono-tabular text-sm text-[var(--ink-primary)] placeholder:text-[var(--ink-secondary)] focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[var(--accent)]"
                  />
                  <p id={`${arxivInputId}-hint`} className="text-xs text-[var(--ink-secondary)]">
                    Accepts <code className="font-mono-tabular">arxiv.org/abs/…</code>,{" "}
                    <code className="font-mono-tabular">/pdf/…</code>, or bare arXiv IDs.
                  </p>
                  {fieldErrors.arxiv && (
                    <p
                      id={`${arxivInputId}-err`}
                      role="alert"
                      className="mt-1 flex items-start gap-2 rounded-[var(--radius-sm)] border border-[var(--border-hairline)] bg-[var(--verdict-mismatch-bg)] px-3 py-2 text-xs text-[var(--verdict-mismatch-fg)]"
                    >
                      <AlertCircle className="mt-0.5 h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                      <span>{fieldErrors.arxiv}</span>
                    </p>
                  )}
                </div>
              ) : (
                <div
                  key="pdf-panel"
                  id={pdfPanelId}
                  role="tabpanel"
                  aria-labelledby={pdfTabId}
                  className="flex flex-col gap-2"
                >
                  <span className="text-sm font-medium text-[var(--ink-primary)]">
                    PDF document
                  </span>
                  <input
                    ref={fileInputRef}
                    type="file"
                    accept="application/pdf,.pdf"
                    tabIndex={-1}
                    aria-hidden="true"
                    className="sr-only"
                    onChange={(e) => {
                      const file = e.target.files?.[0] ?? null;
                      void inspectAndSetFile(file);
                      e.target.value = "";
                    }}
                  />
                  <div
                    role="button"
                    tabIndex={0}
                    aria-label="Upload PDF file. Press Enter or Space to choose a file, or drag and drop a PDF here."
                    onClick={() => fileInputRef.current?.click()}
                    onKeyDown={handleDropZoneKeyDown}
                    onDragOver={(e) => {
                      e.preventDefault();
                      setIsDragging(true);
                    }}
                    onDragLeave={() => setIsDragging(false)}
                    onDrop={handleDrop}
                    className={`flex flex-col items-center justify-center gap-2 rounded-[var(--radius-md)] border border-dashed px-6 py-8 text-center cursor-pointer focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[var(--accent)] ${
                      isDragging
                        ? "border-[var(--accent)] bg-[var(--accent-subtle)]"
                        : "border-[var(--border-strong)] bg-[var(--bg-canvas)] hover:bg-[var(--bg-subtle)]"
                    }`}
                  >
                    <Upload className="h-6 w-6 text-[var(--ink-secondary)]" aria-hidden="true" />
                    <p className="text-sm font-medium text-[var(--ink-primary)]">
                      {fileChecking
                        ? "Checking PDF signature…"
                        : "Drop a PDF here, or press Enter to browse"}
                    </p>
                    <p className="text-xs text-[var(--ink-secondary)]">
                      Validated client-side for <code className="font-mono-tabular">%PDF</code>{" "}
                      magic bytes · max 20 MB · text layer required (no OCR).
                    </p>
                  </div>

                  {selectedFile && (
                    <div className="flex items-center justify-between gap-3 rounded-[var(--radius-sm)] border border-[var(--border-hairline)] bg-[var(--bg-subtle)] px-3 py-2 text-sm">
                      <div className="flex min-w-0 items-center gap-2">
                        <FileText className="h-4 w-4 shrink-0 text-[var(--accent)]" aria-hidden="true" />
                        <span className="truncate font-medium text-[var(--ink-primary)]">
                          {selectedFile.name}
                        </span>
                        <span className="shrink-0 font-mono-tabular text-xs text-[var(--ink-secondary)]">
                          {formatBytes(selectedFile.size)}
                        </span>
                      </div>
                      <button
                        type="button"
                        onClick={() => {
                          setSelectedFile(null);
                          setUploadProgress(0);
                        }}
                        aria-label={`Remove ${selectedFile.name}`}
                        className="rounded-[var(--radius-sm)] p-1 text-[var(--ink-secondary)] hover:text-[var(--ink-primary)] cursor-pointer focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[var(--accent)]"
                      >
                        <X className="h-4 w-4" aria-hidden="true" />
                      </button>
                    </div>
                  )}

                  {uploadProgress > 0 && (
                    <div className="flex flex-col gap-1">
                      <div className="flex items-center justify-between text-xs text-[var(--ink-secondary)]">
                        <span>Upload progress</span>
                        <span className="font-mono-tabular">{uploadProgress}%</span>
                      </div>
                      <div
                        role="progressbar"
                        aria-label="PDF upload progress"
                        aria-valuemin={0}
                        aria-valuemax={100}
                        aria-valuenow={uploadProgress}
                        className="h-2 w-full overflow-hidden rounded-full bg-[var(--bg-subtle)]"
                      >
                        <div
                          className="h-full bg-[var(--accent)] transition-all"
                          style={{ width: `${uploadProgress}%` }}
                        />
                      </div>
                    </div>
                  )}

                  {fieldErrors.file && (
                    <p
                      role="alert"
                      className="flex items-start gap-2 rounded-[var(--radius-sm)] border border-[var(--border-hairline)] bg-[var(--verdict-mismatch-bg)] px-3 py-2 text-xs text-[var(--verdict-mismatch-fg)]"
                    >
                      <AlertCircle className="mt-0.5 h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                      <span>{fieldErrors.file}</span>
                    </p>
                  )}
                </div>
              )}

              {/* Optional GitHub repo URL */}
              <div className="flex flex-col gap-1.5">
                <label
                  htmlFor={repoInputId}
                  className="text-sm font-medium text-[var(--ink-primary)]"
                >
                  Public GitHub repository URL{" "}
                  <span className="font-normal text-[var(--ink-secondary)]">(optional)</span>
                </label>
                <input
                  id={repoInputId}
                  name="repo_url"
                  type="url"
                  value={repoUrl}
                  onChange={(e) => {
                    setRepoUrl(e.target.value);
                    if (fieldErrors.repo) {
                      setFieldErrors((prev) => ({ ...prev, repo: undefined }));
                    }
                  }}
                  placeholder="https://github.com/owner/repo"
                  aria-invalid={Boolean(fieldErrors.repo)}
                  aria-describedby={fieldErrors.repo ? `${repoInputId}-err` : `${repoInputId}-hint`}
                  className="h-10 w-full rounded-[var(--radius-sm)] border border-[var(--border-strong)] bg-[var(--bg-canvas)] px-3 font-mono-tabular text-sm text-[var(--ink-primary)] placeholder:text-[var(--ink-secondary)] focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[var(--accent)]"
                />
                <p id={`${repoInputId}-hint`} className="text-xs text-[var(--ink-secondary)]">
                  Leave blank to discover the repository link automatically from the paper.
                </p>
                {fieldErrors.repo && (
                  <p
                    id={`${repoInputId}-err`}
                    role="alert"
                    className="flex items-start gap-2 rounded-[var(--radius-sm)] border border-[var(--border-hairline)] bg-[var(--verdict-mismatch-bg)] px-3 py-2 text-xs text-[var(--verdict-mismatch-fg)]"
                  >
                    <AlertCircle className="mt-0.5 h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                    <span>{fieldErrors.repo}</span>
                  </p>
                )}
              </div>

              {/* Opt-in sandbox execution toggle (default OFF) */}
              <div className="flex items-start justify-between gap-4 rounded-[var(--radius-sm)] border border-[var(--border-hairline)] bg-[var(--bg-subtle)] p-3.5">
                <div className="flex flex-col gap-0.5">
                  <span
                    id={executeId}
                    className="flex items-center gap-2 text-sm font-medium text-[var(--ink-primary)]"
                  >
                    <ShieldCheck className="h-4 w-4 text-[var(--accent)]" aria-hidden="true" />
                    Enable sandbox execution after extraction
                  </span>
                  <p className="text-xs text-[var(--ink-secondary)]">
                    Default off. When disabled, Mesh stops after claim extraction so you can review
                    every command and table citation before running code.
                  </p>
                </div>
                <button
                  type="button"
                  role="switch"
                  aria-checked={executeInSandbox}
                  aria-labelledby={executeId}
                  onClick={() => setExecuteInSandbox((prev) => !prev)}
                  className={`relative mt-1 inline-flex h-6 w-11 shrink-0 items-center rounded-full border cursor-pointer focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[var(--accent)] ${
                    executeInSandbox
                      ? "border-[var(--accent)] bg-[var(--accent)]"
                      : "border-[var(--border-strong)] bg-[var(--bg-canvas)]"
                  }`}
                >
                  <span
                    aria-hidden="true"
                    className={`inline-block h-4 w-4 rounded-full transition-transform ${
                      executeInSandbox
                        ? "translate-x-5.5 bg-[var(--accent-ink)]"
                        : "translate-x-0.5 bg-[var(--ink-secondary)]"
                    }`}
                  />
                </button>
              </div>

              {/* Required public consent checkbox */}
              <div className="flex flex-col gap-1.5">
                <label
                  htmlFor={consentId}
                  className="flex items-start gap-2.5 text-sm text-[var(--ink-primary)] cursor-pointer"
                >
                  <input
                    id={consentId}
                    type="checkbox"
                    checked={consentChecked}
                    onChange={(e) => {
                      setConsentChecked(e.target.checked);
                      if (fieldErrors.consent) {
                        setFieldErrors((prev) => ({ ...prev, consent: undefined }));
                      }
                    }}
                    aria-invalid={Boolean(fieldErrors.consent)}
                    className="mt-0.5 h-4 w-4 shrink-0 accent-[var(--accent)] cursor-pointer"
                  />
                  <span>
                    I confirm this paper and any linked repository are public and permitted for
                    automated claim extraction.
                  </span>
                </label>
                {fieldErrors.consent && (
                  <p
                    role="alert"
                    className="flex items-start gap-2 rounded-[var(--radius-sm)] border border-[var(--border-hairline)] bg-[var(--verdict-mismatch-bg)] px-3 py-2 text-xs text-[var(--verdict-mismatch-fg)]"
                  >
                    <AlertCircle className="mt-0.5 h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                    <span>{fieldErrors.consent}</span>
                  </p>
                )}
              </div>

              {/* Collapsed Limits disclosure */}
              <details className="rounded-[var(--radius-sm)] border border-[var(--border-hairline)] bg-[var(--bg-canvas)] px-3.5 py-2.5">
                <summary className="flex cursor-pointer list-none items-center justify-between text-sm font-medium text-[var(--ink-primary)] focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[var(--accent)]">
                  <span>Limits & sandbox policy</span>
                  <ChevronDown className="h-4 w-4 text-[var(--ink-secondary)]" aria-hidden="true" />
                </summary>
                <dl className="mt-3 grid grid-cols-1 gap-2 border-t border-[var(--border-hairline)] pt-3 text-xs sm:grid-cols-2">
                  <div>
                    <dt className="text-[var(--ink-secondary)]">Max claims per job</dt>
                    <dd className="font-mono-tabular font-medium text-[var(--ink-primary)]">3</dd>
                  </div>
                  <div>
                    <dt className="text-[var(--ink-secondary)]">Per-claim wall-time cap</dt>
                    <dd className="font-mono-tabular font-medium text-[var(--ink-primary)]">600 s</dd>
                  </div>
                  <div>
                    <dt className="text-[var(--ink-secondary)]">Default LLM token cap</dt>
                    <dd className="font-mono-tabular font-medium text-[var(--ink-primary)]">
                      100,000 tokens
                    </dd>
                  </div>
                  <div>
                    <dt className="text-[var(--ink-secondary)]">PDF intake cap</dt>
                    <dd className="font-mono-tabular font-medium text-[var(--ink-primary)]">
                      20 MB · 200 pages
                    </dd>
                  </div>
                  <div className="sm:col-span-2">
                    <dt className="text-[var(--ink-secondary)]">Two-phase execution</dt>
                    <dd className="text-[var(--ink-primary)]">
                      Phase A installs allowlisted packages only. Phase B runs evaluation with
                      network disabled; plain Python decides every verdict.
                    </dd>
                  </div>
                </dl>
              </details>

              {submitError && (
                <div
                  role="alert"
                  className="flex items-start gap-2.5 rounded-[var(--radius-sm)] border border-[var(--border-hairline)] bg-[var(--verdict-mismatch-bg)] px-3.5 py-3 text-sm text-[var(--verdict-mismatch-fg)]"
                >
                  <AlertCircle className="mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />
                  <span>{submitError}</span>
                </div>
              )}

              <div className="flex flex-wrap items-center gap-3 pt-1">
                <Button type="submit" disabled={submitting || fileChecking} className="gap-2">
                  <span>{submitting ? "Submitting…" : "Extract claims"}</span>
                  <ArrowRight className="h-4 w-4" aria-hidden="true" />
                </Button>
                <span className="text-xs text-[var(--ink-secondary)]">
                  No tracking · no secrets sent to the browser.
                </span>
              </div>
            </form>
          </CardContent>
        </Card>

        {/* Recent jobs sidebar */}
        <aside className="flex flex-col gap-4">
          <Card>
            <CardHeader>
              <CardTitle>Recent jobs</CardTitle>
            </CardHeader>
            <CardContent className="flex flex-col gap-2.5">
              {jobsQuery.isError ? (
                <BackendDownState
                  onRetry={() => void jobsQuery.refetch()}
                  onUseDemo={() => {
                    setBackendDownSimulated(false);
                    window.dispatchEvent(new CustomEvent("mesh:demo-state-change"));
                  }}
                />
              ) : jobsQuery.isLoading ? (
                <p className="text-xs text-[var(--ink-secondary)]">Loading recent jobs…</p>
              ) : recentJobs.length === 0 ? (
                <p className="text-xs text-[var(--ink-secondary)]">No jobs recorded yet.</p>
              ) : (
                recentJobs.map((job) => (
                  <Link
                    key={job.job_id}
                    to={`/jobs/${job.job_id}/results`}
                    className="flex flex-col gap-1 rounded-[var(--radius-sm)] border border-[var(--border-hairline)] bg-[var(--bg-canvas)] px-3 py-2.5 no-underline hover:border-[var(--border-strong)] focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[var(--accent)]"
                  >
                    <span className="text-sm font-medium text-[var(--ink-primary)]">
                      {job.title}
                    </span>
                    <span className="flex items-center justify-between font-mono-tabular text-[11px] text-[var(--ink-secondary)]">
                      <span>{job.source_kind}</span>
                      <span>{job.state}</span>
                    </span>
                  </Link>
                ))
              )}
              <Link
                to="/jobs"
                className="mt-1 inline-flex items-center gap-1 text-xs font-medium text-[var(--accent)] underline underline-offset-2"
              >
                View all history
                <ArrowRight className="h-3 w-3" aria-hidden="true" />
              </Link>
            </CardContent>
          </Card>
        </aside>
      </div>
    </div>
  );
}
