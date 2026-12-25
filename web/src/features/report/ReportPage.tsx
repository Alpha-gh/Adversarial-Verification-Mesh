import { useEffect, useState } from "react";
import { useParams } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import { AlertCircle, Download, Eye, FileCode2, FileText, Printer } from "lucide-react";
import { apiFetchJson } from "@/api/client";
import type { JobRecordView } from "@/api/jobs";
import { getApiBaseUrl, isDemoModeEnabled } from "@/api/mode";
import { AddedDepsBanner } from "@/components/AddedDepsBanner";
import { BackendDownState } from "@/components/BackendDownState";
import { DataModeBanner } from "@/components/DataModeBanner";
import { RunnerProvenanceBanner } from "@/components/RunnerProvenanceBanner";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";

type ReportFormat = "md" | "html";
type ReportViewMode = "formatted" | "source";

function reportDownloadFilename(jobId: string, format: ReportFormat): string {
  return `mesh-report-${jobId}.${format}`;
}

function triggerBlobDownload(filename: string, content: string, mime: string): void {
  const blob = new Blob([content], { type: mime });
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = filename;
  document.body.appendChild(link);
  link.click();
  document.body.removeChild(link);
  window.setTimeout(() => URL.revokeObjectURL(url), 0);
}

async function fetchReportText(jobId: string, format: ReportFormat): Promise<string> {
  const res = await fetch(`${getApiBaseUrl()}/jobs/${jobId}/report?format=${format}`, {
    headers: { Accept: format === "md" ? "text/markdown" : "text/html" },
  });
  if (!res.ok) {
    let detail = `Report not available (${res.status})`;
    try {
      const payload = (await res.json()) as { detail?: string };
      if (typeof payload.detail === "string") {
        detail = payload.detail;
      }
    } catch {
      // Keep default message when response is not JSON.
    }
    const err = new Error(detail) as Error & { status?: number };
    err.status = res.status;
    throw err;
  }
  return res.text();
}

export function ReportPage() {
  const { jobId = "demo-mismatch-002" } = useParams();
  const [viewMode, setViewMode] = useState<ReportViewMode>("formatted");
  const [downloadingFormat, setDownloadingFormat] = useState<ReportFormat | null>(null);
  const [downloadError, setDownloadError] = useState<string | null>(null);
  const [pendingPrint, setPendingPrint] = useState(false);

  const jobQuery = useQuery({
    queryKey: ["job", jobId],
    queryFn: () => apiFetchJson<JobRecordView>(`/jobs/${jobId}`),
    retry: false,
  });

  const htmlQuery = useQuery({
    queryKey: ["report", jobId, "html"],
    queryFn: () => fetchReportText(jobId, "html"),
    retry: false,
  });

  const mdQuery = useQuery({
    queryKey: ["report", jobId, "md"],
    queryFn: () => fetchReportText(jobId, "md"),
    enabled: viewMode === "source",
    retry: false,
  });

  useEffect(() => {
    if (pendingPrint && viewMode === "formatted" && typeof htmlQuery.data === "string") {
      setPendingPrint(false);
      window.print();
    }
  }, [pendingPrint, viewMode, htmlQuery.data]);

  const activeQuery = viewMode === "formatted" ? htmlQuery : mdQuery;
  const status = (activeQuery.error as (Error & { status?: number }) | null)?.status;
  const isPendingReport = activeQuery.isError && (status === 404 || status === 409);

  const handleDownload = async (format: ReportFormat) => {
    setDownloadError(null);
    setDownloadingFormat(format);
    const mime =
      format === "md" ? "text/markdown;charset=utf-8" : "text/html;charset=utf-8";
    const filename = reportDownloadFilename(jobId, format);
    try {
      const content = await fetchReportText(jobId, format);
      triggerBlobDownload(filename, content, mime);
    } catch (err) {
      const message =
        err instanceof Error && err.message
          ? err.message
          : `Failed to download ${filename}.`;
      setDownloadError(`Could not download ${filename}: ${message}`);
    } finally {
      setDownloadingFormat(null);
    }
  };

  const handlePrint = () => {
    if (viewMode !== "formatted") {
      setViewMode("formatted");
      setPendingPrint(true);
      return;
    }
    if (typeof htmlQuery.data === "string") {
      window.print();
    } else {
      setPendingPrint(true);
    }
  };

  if (activeQuery.isError && !isPendingReport) {
    return <BackendDownState onRetry={() => void activeQuery.refetch()} />;
  }

  return (
    <div className="flex flex-col gap-5">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h2 className="font-[var(--font-serif)] text-xl font-medium text-[var(--ink-primary)]">
            Reproducibility Diff report
          </h2>
          <p className="mt-0.5 text-xs text-[var(--ink-secondary)]">
            Deterministic Stage 3 report generated from recorded claims and verdicts.
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <div className="inline-flex items-center gap-1" role="group" aria-label="Report view">
            <Button
              type="button"
              size="sm"
              variant={viewMode === "formatted" ? "default" : "outline"}
              aria-pressed={viewMode === "formatted"}
              onClick={() => setViewMode("formatted")}
            >
              <Eye className="h-3.5 w-3.5" aria-hidden="true" />
              Formatted
            </Button>
            <Button
              type="button"
              size="sm"
              variant={viewMode === "source" ? "default" : "outline"}
              aria-pressed={viewMode === "source"}
              onClick={() => setViewMode("source")}
            >
              <FileCode2 className="h-3.5 w-3.5" aria-hidden="true" />
              Source
            </Button>
          </div>

          <div
            className="inline-flex items-center gap-1.5"
            role="group"
            aria-label="Download report"
          >
            <Button
              type="button"
              size="sm"
              variant="outline"
              disabled={downloadingFormat !== null}
              onClick={() => void handleDownload("md")}
            >
              <Download className="h-3.5 w-3.5" aria-hidden="true" />
              Markdown
            </Button>
            <Button
              type="button"
              size="sm"
              variant="outline"
              disabled={downloadingFormat !== null}
              onClick={() => void handleDownload("html")}
            >
              <FileText className="h-3.5 w-3.5" aria-hidden="true" />
              HTML
            </Button>
            <Button
              type="button"
              size="sm"
              variant="outline"
              disabled={htmlQuery.isLoading || htmlQuery.isError}
              onClick={handlePrint}
            >
              <Printer className="h-3.5 w-3.5" aria-hidden="true" />
              Print / Save as PDF
            </Button>
          </div>
        </div>
      </div>

      {downloadError && (
        <div
          role="alert"
          data-testid="report-download-error"
          className="flex items-center gap-2 rounded-[var(--radius-sm)] border border-[var(--verdict-build-border)] bg-[var(--verdict-build-bg)] px-3.5 py-2.5 text-xs text-[var(--verdict-build-fg)]"
        >
          <AlertCircle className="h-4 w-4 shrink-0" aria-hidden="true" />
          <span>{downloadError}</span>
        </div>
      )}

      <DataModeBanner context="report" />

      {!isDemoModeEnabled() && jobQuery.data && (
        <RunnerProvenanceBanner runnerKind={jobQuery.data.runner_kind} contextLabel="report" />
      )}

      {jobQuery.data && (
        <AddedDepsBanner
          installMissingDeps={jobQuery.data.install_missing_deps}
          addedDependencies={jobQuery.data.added_dependencies}
          addedVersions={jobQuery.data.added_versions}
        />
      )}

      <Card>
        <CardHeader>
          <CardTitle className="text-sm font-medium">
            {viewMode === "formatted" ? "report.html" : "report.md"}
          </CardTitle>
        </CardHeader>
        <CardContent>
          {activeQuery.isLoading ? (
            <p className="py-6 text-sm text-[var(--ink-secondary)]">Loading report…</p>
          ) : isPendingReport ? (
            <p className="py-6 text-sm text-[var(--ink-secondary)]">
              Report is not available yet. Reports are generated only after a job reaches JUDGED.
            </p>
          ) : viewMode === "source" ? (
            <pre className="m-0 max-h-[70vh] overflow-auto whitespace-pre-wrap break-words rounded-[var(--radius-sm)] border border-[var(--border-hairline)] bg-[var(--bg-canvas)] p-4 font-mono-tabular text-xs text-[var(--ink-primary)]">
              <code>{mdQuery.data}</code>
            </pre>
          ) : (
            <iframe
              title={`HTML reproducibility report for ${jobId}`}
              data-testid="formatted-report-frame"
              data-print-report=""
              sandbox=""
              srcDoc={htmlQuery.data ?? ""}
              className="h-[70vh] w-full rounded-[var(--radius-sm)] border border-[var(--border-hairline)] bg-white"
            />
          )}
        </CardContent>
      </Card>
    </div>
  );
}
