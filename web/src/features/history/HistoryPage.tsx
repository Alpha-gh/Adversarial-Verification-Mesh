import { useEffect, useId, useMemo, useState } from "react";
import { Link } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import { ArrowRight, FileText, Globe, RotateCcw } from "lucide-react";
import { apiFetchJson } from "@/api/client";
import { isDemoModeEnabled } from "@/api/mode";
import type { Verdict } from "@/api/generated";
import type { JobRecordView } from "@/api/jobs";
import { BackendDownState } from "@/components/BackendDownState";
import { DataModeBanner } from "@/components/DataModeBanner";
import { VerdictBadge } from "@/components/VerdictBadge";
import { Button } from "@/components/ui/button";
import { setBackendDownSimulated } from "@/mocks/handlers";

type VerdictFilter = "ALL" | Verdict["verdict"] | "NONE";
type StateFilter = "ALL" | "AWAITING_APPROVAL" | "APPROVED" | "RUNNING" | "REPORTED" | "FAILED" | "CANCELLED";
type SourceFilter = "ALL" | "arxiv" | "pdf_upload";

export function HistoryPage() {
  const verdictId = useId();
  const stateId = useId();
  const sourceId = useId();

  const [refreshTick, setRefreshTick] = useState(0);
  const [verdictFilter, setVerdictFilter] = useState<VerdictFilter>("ALL");
  const [stateFilter, setStateFilter] = useState<StateFilter>("ALL");
  const [sourceFilter, setSourceFilter] = useState<SourceFilter>("ALL");

  useEffect(() => {
    const handler = () => setRefreshTick((n) => n + 1);
    window.addEventListener("mesh:demo-state-change", handler);
    return () => window.removeEventListener("mesh:demo-state-change", handler);
  }, []);

  const query = useQuery({
    queryKey: ["jobs", refreshTick],
    queryFn: () => apiFetchJson<{ jobs: JobRecordView[] }>("/jobs"),
    retry: false,
  });

  const allJobs = useMemo(() => query.data?.jobs ?? [], [query.data?.jobs]);
  const filteredJobs = useMemo(() => {
    return allJobs.filter((job) => {
      if (sourceFilter !== "ALL" && job.source_kind !== sourceFilter) {
        return false;
      }
      if (stateFilter !== "ALL" && job.state !== stateFilter) {
        return false;
      }
      if (verdictFilter === "NONE" && job.primary_verdict !== null) {
        return false;
      }
      if (verdictFilter !== "ALL" && verdictFilter !== "NONE" && job.primary_verdict !== verdictFilter) {
        return false;
      }
      return true;
    });
  }, [allJobs, sourceFilter, stateFilter, verdictFilter]);

  const hasActiveFilters =
    verdictFilter !== "ALL" || stateFilter !== "ALL" || sourceFilter !== "ALL";

  const clearFilters = () => {
    setVerdictFilter("ALL");
    setStateFilter("ALL");
    setSourceFilter("ALL");
  };

  if (query.isError) {
    return (
      <BackendDownState
        onRetry={() => void query.refetch()}
        onUseDemo={
          isDemoModeEnabled()
            ? () => {
                setBackendDownSimulated(false);
                window.dispatchEvent(new CustomEvent("mesh:demo-state-change"));
              }
            : undefined
        }
      />
    );
  }

  return (
    <div className="flex flex-col gap-5">
      <header className="border-b border-[var(--border-hairline)] pb-4">
        <p className="font-mono-tabular text-[11px] font-medium uppercase tracking-[0.14em] text-[var(--ink-secondary)]">
          History · /jobs
        </p>
        <h1 className="mt-1 font-[var(--font-serif)] text-2xl font-medium text-[var(--ink-primary)] sm:text-3xl">
          Verification history
        </h1>
        <p className="mt-2 max-w-2xl text-sm text-[var(--ink-secondary)]">
          Filter past and awaiting jobs by verdict, lifecycle state, or paper source.
        </p>
      </header>

      <DataModeBanner context="jobs" />

      {/* Filter bar */}
      <section
        aria-label="Filter jobs"
        className="flex flex-wrap items-end gap-3 rounded-[var(--radius-md)] border border-[var(--border-hairline)] bg-[var(--bg-surface)] p-3.5"
      >
        <div className="flex min-w-[160px] flex-1 flex-col gap-1 sm:flex-none">
          <label htmlFor={verdictId} className="text-xs font-medium text-[var(--ink-secondary)]">
            Verdict
          </label>
          <select
            id={verdictId}
            value={verdictFilter}
            onChange={(e) => setVerdictFilter(e.target.value as VerdictFilter)}
            className="h-9 rounded-[var(--radius-sm)] border border-[var(--border-strong)] bg-[var(--bg-canvas)] px-2.5 text-sm text-[var(--ink-primary)] focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[var(--accent)]"
          >
            <option value="ALL">All verdicts</option>
            <option value="MATCH_WITHIN_TOLERANCE">Match within tolerance</option>
            <option value="MISMATCH">Mismatch</option>
            <option value="BUILD_FAILED">Build failed</option>
            <option value="UNVERIFIABLE_NO_ARTIFACTS">Unverifiable</option>
            <option value="NONE">Pending / none</option>
          </select>
        </div>

        <div className="flex min-w-[160px] flex-1 flex-col gap-1 sm:flex-none">
          <label htmlFor={stateId} className="text-xs font-medium text-[var(--ink-secondary)]">
            State
          </label>
          <select
            id={stateId}
            value={stateFilter}
            onChange={(e) => setStateFilter(e.target.value as StateFilter)}
            className="h-9 rounded-[var(--radius-sm)] border border-[var(--border-strong)] bg-[var(--bg-canvas)] px-2.5 text-sm text-[var(--ink-primary)] focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[var(--accent)]"
          >
            <option value="ALL">All states</option>
            <option value="AWAITING_APPROVAL">Awaiting approval</option>
            <option value="APPROVED">Approved</option>
            <option value="RUNNING">Running</option>
            <option value="REPORTED">Reported</option>
            <option value="FAILED">Failed</option>
            <option value="CANCELLED">Cancelled</option>
          </select>
        </div>

        <div className="flex min-w-[150px] flex-1 flex-col gap-1 sm:flex-none">
          <label htmlFor={sourceId} className="text-xs font-medium text-[var(--ink-secondary)]">
            Source type
          </label>
          <select
            id={sourceId}
            value={sourceFilter}
            onChange={(e) => setSourceFilter(e.target.value as SourceFilter)}
            className="h-9 rounded-[var(--radius-sm)] border border-[var(--border-strong)] bg-[var(--bg-canvas)] px-2.5 text-sm text-[var(--ink-primary)] focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[var(--accent)]"
          >
            <option value="ALL">All sources</option>
            <option value="arxiv">arXiv</option>
            <option value="pdf_upload">PDF upload</option>
          </select>
        </div>

        {hasActiveFilters && (
          <Button
            type="button"
            variant="outline"
            size="sm"
            onClick={clearFilters}
            className="h-9 gap-1.5"
          >
            <RotateCcw className="h-3.5 w-3.5" aria-hidden="true" />
            Clear filters
          </Button>
        )}

        <p
          aria-live="polite"
          className="ml-auto font-mono-tabular text-xs text-[var(--ink-secondary)]"
        >
          {query.isLoading ? "Loading…" : `${filteredJobs.length} of ${allJobs.length} jobs`}
        </p>
      </section>

      {/* Loading skeleton */}
      {query.isLoading ? (
        <div
          aria-busy="true"
          aria-label="Loading jobs"
          className="flex flex-col gap-2 rounded-[var(--radius-md)] border border-[var(--border-hairline)] bg-[var(--bg-surface)] p-4"
        >
          {[0, 1, 2, 3].map((i) => (
            <div
              key={i}
              className="h-10 rounded-[var(--radius-sm)] bg-[var(--bg-subtle)]"
            />
          ))}
        </div>
      ) : filteredJobs.length === 0 ? (
        <div className="flex flex-col items-center justify-center gap-3 rounded-[var(--radius-md)] border border-dashed border-[var(--border-strong)] bg-[var(--bg-surface)] px-6 py-12 text-center">
          <p className="text-sm font-medium text-[var(--ink-primary)]">
            {allJobs.length === 0 ? "No verification jobs yet" : "No jobs match the active filters"}
          </p>
          <p className="max-w-md text-xs text-[var(--ink-secondary)]">
            {allJobs.length === 0
              ? "Submit a public arXiv link or text-based PDF to extract and review claims."
              : "Adjust or clear the verdict, state, or source filters to view other jobs."}
          </p>
          {allJobs.length === 0 ? (
            <Button asChild size="sm">
              <Link to="/check">Check a paper</Link>
            </Button>
          ) : (
            <Button type="button" variant="outline" size="sm" onClick={clearFilters}>
              Clear filters
            </Button>
          )}
        </div>
      ) : (
        <div className="overflow-x-auto rounded-[var(--radius-md)] border border-[var(--border-hairline)] bg-[var(--bg-surface)]">
          <table className="w-full min-w-[720px] border-collapse text-left text-sm">
            <thead>
              <tr className="border-b border-[var(--border-hairline)] bg-[var(--bg-subtle)] text-xs text-[var(--ink-secondary)]">
                <th scope="col" className="px-4 py-2.5 font-medium">
                  Job / Paper
                </th>
                <th scope="col" className="px-4 py-2.5 font-medium">
                  Source
                </th>
                <th scope="col" className="px-4 py-2.5 font-medium">
                  State
                </th>
                <th scope="col" className="px-4 py-2.5 font-medium">
                  Verdict
                </th>
                <th scope="col" className="px-4 py-2.5 font-medium">
                  Action
                </th>
              </tr>
            </thead>
            <tbody>
              {filteredJobs.map((row) => {
                const actionTo =
                  row.state === "AWAITING_APPROVAL"
                    ? `/jobs/${row.job_id}/review`
                    : row.state === "REPORTED" && row.primary_verdict !== null
                      ? `/jobs/${row.job_id}/results`
                      : `/jobs/${row.job_id}`;
                const actionLabel =
                  row.state === "AWAITING_APPROVAL"
                    ? "Review claims"
                    : row.state === "REPORTED" && row.primary_verdict !== null
                      ? "Open results"
                      : "Open job";

                return (
                  <tr
                    key={row.job_id}
                    className="border-b border-[var(--border-hairline)] last:border-b-0"
                  >
                    <td className="px-4 py-3">
                      <Link
                        to={`/jobs/${row.job_id}`}
                        className="font-medium text-[var(--ink-primary)] no-underline hover:text-[var(--accent)] hover:underline"
                      >
                        {row.title}
                      </Link>
                      <p className="mt-0.5 font-mono-tabular text-[11px] text-[var(--ink-secondary)]">
                        {row.job_id}
                      </p>
                    </td>
                    <td className="px-4 py-3">
                      <span className="inline-flex items-center gap-1.5 whitespace-nowrap rounded-[var(--radius-sm)] border border-[var(--border-hairline)] bg-[var(--bg-canvas)] px-2 py-0.5 font-mono-tabular text-xs text-[var(--ink-secondary)]">
                        {row.source_kind === "arxiv" ? (
                          <Globe className="h-3 w-3" aria-hidden="true" />
                        ) : (
                          <FileText className="h-3 w-3" aria-hidden="true" />
                        )}
                        {row.source_kind === "arxiv" ? "arXiv" : "PDF upload"}
                      </span>
                    </td>
                    <td className="px-4 py-3 font-mono-tabular text-xs text-[var(--ink-primary)]">
                      {row.state}
                    </td>
                    <td className="px-4 py-3">
                      {row.primary_verdict ? (
                        <VerdictBadge verdict={row.primary_verdict} compact />
                      ) : (
                        <span className="font-mono-tabular text-xs text-[var(--ink-secondary)]">
                          —
                        </span>
                      )}
                    </td>
                    <td className="whitespace-nowrap px-4 py-3">
                      <Link
                        to={actionTo}
                        className="inline-flex items-center gap-1 whitespace-nowrap text-xs font-medium text-[var(--accent)] underline underline-offset-2"
                      >
                        {actionLabel}
                        <ArrowRight className="h-3 w-3" aria-hidden="true" />
                      </Link>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}
