import { useState } from "react";
import { useParams } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import { FileCode2, FileText } from "lucide-react";
import { apiFetchJson } from "@/api/client";
import type { JobRecordView } from "@/api/jobs";
import { getApiBaseUrl, isDemoModeEnabled } from "@/api/mode";
import { AddedDepsBanner } from "@/components/AddedDepsBanner";
import { BackendDownState } from "@/components/BackendDownState";
import { DataModeBanner } from "@/components/DataModeBanner";
import { RunnerProvenanceBanner } from "@/components/RunnerProvenanceBanner";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";

async function fetchReportText(jobId: string, format: "md" | "html"): Promise<string> {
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
  const [format, setFormat] = useState<"md" | "html">("md");

  const jobQuery = useQuery({
    queryKey: ["job", jobId],
    queryFn: () => apiFetchJson<JobRecordView>(`/jobs/${jobId}`),
    retry: false,
  });

  const reportQuery = useQuery({
    queryKey: ["report", jobId, format],
    queryFn: () => fetchReportText(jobId, format),
    retry: false,
  });

  const status = (reportQuery.error as (Error & { status?: number }) | null)?.status;
  const isPendingReport = reportQuery.isError && (status === 404 || status === 409);

  if (reportQuery.isError && !isPendingReport) {
    return <BackendDownState onRetry={() => void reportQuery.refetch()} />;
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

        <div className="inline-flex items-center gap-1.5" role="group" aria-label="Report format">
          <Button
            type="button"
            size="sm"
            variant={format === "md" ? "default" : "outline"}
            onClick={() => setFormat("md")}
          >
            <FileText className="h-3.5 w-3.5" aria-hidden="true" />
            Markdown
          </Button>
          <Button
            type="button"
            size="sm"
            variant={format === "html" ? "default" : "outline"}
            onClick={() => setFormat("html")}
          >
            <FileCode2 className="h-3.5 w-3.5" aria-hidden="true" />
            HTML
          </Button>
        </div>
      </div>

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
            {format === "md" ? "report.md" : "report.html"}
          </CardTitle>
        </CardHeader>
        <CardContent>
          {reportQuery.isLoading ? (
            <p className="py-6 text-sm text-[var(--ink-secondary)]">Loading report…</p>
          ) : isPendingReport ? (
            <p className="py-6 text-sm text-[var(--ink-secondary)]">
              Report is not available yet. Reports are generated only after a job reaches JUDGED.
            </p>
          ) : format === "md" ? (
            <pre className="m-0 max-h-[70vh] overflow-auto whitespace-pre-wrap break-words rounded-[var(--radius-sm)] border border-[var(--border-hairline)] bg-[var(--bg-canvas)] p-4 font-mono-tabular text-xs text-[var(--ink-primary)]">
              <code>{reportQuery.data}</code>
            </pre>
          ) : (
            <iframe
              title={`HTML reproducibility report for ${jobId}`}
              sandbox=""
              srcDoc={reportQuery.data ?? ""}
              className="h-[70vh] w-full rounded-[var(--radius-sm)] border border-[var(--border-hairline)] bg-white"
            />
          )}
        </CardContent>
      </Card>
    </div>
  );
}
