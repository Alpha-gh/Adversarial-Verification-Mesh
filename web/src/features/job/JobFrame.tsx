import { useEffect, useState } from "react";
import { Link, NavLink, Outlet, useParams } from "react-router-dom";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  Ban,
  CheckCircle2,
  Circle,
  CircleAlert,
  ExternalLink,
  FileText,
  GitCommitHorizontal,
  Globe,
  Loader2,
  XCircle,
} from "lucide-react";
import { apiFetchJson } from "@/api/client";
import type { JobRecordView } from "@/api/jobs";
import { isDemoModeEnabled } from "@/api/mode";
import { BackendDownState } from "@/components/BackendDownState";
import { runnerLabel } from "@/components/RunnerProvenanceBanner";
import { Button } from "@/components/ui/button";
import { setBackendDownSimulated } from "@/mocks/handlers";
import { cn } from "@/lib/utils";

const STEPS = [
  { key: "extract", label: "Extract" },
  { key: "review", label: "Review" },
  { key: "run", label: "Run" },
  { key: "judge", label: "Judge" },
  { key: "report", label: "Report" },
] as const;

type StepStatus = "done" | "current" | "pending" | "failed" | "cancelled";

function computeStepStatuses(job: JobRecordView): StepStatus[] {
  const s = job.state;
  const traceStates = new Set(job.trace.map((t) => t.to));

  if (s === "FAILED") {
    return ["failed", "pending", "pending", "pending", "pending"];
  }
  if (s === "CANCELLED") {
    const doneExtract = traceStates.has("AWAITING_APPROVAL") || traceStates.has("APPROVED");
    const doneReview = job.approved || traceStates.has("APPROVED");
    return [
      doneExtract ? "done" : "cancelled",
      doneReview ? "done" : "cancelled",
      "cancelled",
      "pending",
      "pending",
    ];
  }
  if (s === "QUEUED" || s === "EXTRACTING") {
    return ["current", "pending", "pending", "pending", "pending"];
  }
  if (s === "AWAITING_APPROVAL") {
    return ["done", "current", "pending", "pending", "pending"];
  }
  if (s === "APPROVED") {
    return ["done", "done", "current", "pending", "pending"];
  }
  if (s === "RUNNING") {
    return ["done", "done", "current", "pending", "pending"];
  }
  if (s === "JUDGING") {
    return ["done", "done", "done", "current", "pending"];
  }
  // REPORTED
  return ["done", "done", "done", "done", "done"];
}

function StepIcon({ status }: { status: StepStatus }) {
  switch (status) {
    case "done":
      return <CheckCircle2 className="h-4 w-4 text-[var(--verdict-match-fg)]" aria-hidden="true" />;
    case "current":
      return <Loader2 className="h-4 w-4 text-[var(--accent)]" aria-hidden="true" />;
    case "failed":
      return <CircleAlert className="h-4 w-4 text-[var(--verdict-build-fg)]" aria-hidden="true" />;
    case "cancelled":
      return <XCircle className="h-4 w-4 text-[var(--verdict-unverifiable-fg)]" aria-hidden="true" />;
    default:
      return <Circle className="h-4 w-4 text-[var(--border-strong)]" aria-hidden="true" />;
  }
}

export function JobFrame() {
  const { jobId = "demo-mismatch-002" } = useParams();
  const queryClient = useQueryClient();
  const [refreshTick, setRefreshTick] = useState(0);
  const [confirmCancelOpen, setConfirmCancelOpen] = useState(false);

  useEffect(() => {
    const handler = () => setRefreshTick((n) => n + 1);
    window.addEventListener("mesh:demo-state-change", handler);
    return () => window.removeEventListener("mesh:demo-state-change", handler);
  }, []);

  const jobQuery = useQuery({
    queryKey: ["job", jobId, refreshTick],
    queryFn: () => apiFetchJson<JobRecordView>(`/jobs/${jobId}`),
    retry: false,
    refetchInterval: (q) => {
      const st = q.state.data?.state;
      return st === "RUNNING" || st === "JUDGED" ? 2000 : false;
    },
  });

  const cancelMutation = useMutation({
    mutationFn: () =>
      apiFetchJson<JobRecordView>(`/jobs/${jobId}/cancel`, {
        method: "POST",
      }),
    onSuccess: (updated) => {
      setConfirmCancelOpen(false);
      queryClient.setQueryData(["job", jobId, refreshTick], updated);
      void queryClient.invalidateQueries({ queryKey: ["jobs"] });
    },
  });

  if (jobQuery.isError) {
    return (
      <BackendDownState
        onRetry={() => void jobQuery.refetch()}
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

  const job = jobQuery.data;
  const statuses = job ? computeStepStatuses(job) : STEPS.map(() => "pending" as StepStatus);
  const canCancel = Boolean(
    job && !job.cancelled && job.state !== "REPORTED" && job.state !== "FAILED",
  );

  const tokenPct =
    job && job.budget.llm_tokens_cap > 0
      ? Math.min(100, Math.round((job.budget.llm_tokens_used / job.budget.llm_tokens_cap) * 100))
      : 0;
  const costPct =
    job && job.budget.llm_cost_cap_usd > 0
      ? Math.min(100, Math.round((job.budget.llm_cost_usd / job.budget.llm_cost_cap_usd) * 100))
      : 0;

  const tabs = [
    { to: `/jobs/${jobId}`, label: "Overview", end: true },
    { to: `/jobs/${jobId}/review`, label: "Review", end: true },
    { to: `/jobs/${jobId}/run`, label: "Run", end: true },
    { to: `/jobs/${jobId}/results`, label: "Results", end: false },
    { to: `/jobs/${jobId}/report`, label: "Report", end: true },
    { to: `/jobs/${jobId}/overlays`, label: "Replies", end: true },
  ];

  return (
    <div className="flex flex-col gap-6">
      <section
        aria-label="Job summary"
        className="rounded-[var(--radius-md)] border border-[var(--border-hairline)] bg-[var(--bg-surface)] p-4 sm:p-5"
      >
        {jobQuery.isLoading || !job ? (
          <div aria-busy="true" className="flex flex-col gap-3">
            <div className="h-4 w-40 rounded bg-[var(--bg-subtle)]" />
            <div className="h-7 w-72 rounded bg-[var(--bg-subtle)]" />
            <div className="h-10 w-full rounded bg-[var(--bg-subtle)]" />
          </div>
        ) : (
          <div className="flex flex-col gap-4">
            {/* Title, metadata & cancel */}
            <div className="flex flex-wrap items-start justify-between gap-4">
              <div className="min-w-0 flex-1">
                <div className="flex flex-wrap items-center gap-2">
                  <Link
                    to="/jobs"
                    className="font-mono-tabular text-[11px] uppercase tracking-[0.12em] text-[var(--accent)] hover:underline"
                  >
                    History
                  </Link>
                  <span className="text-[var(--ink-secondary)]" aria-hidden="true">
                    /
                  </span>
                  <span className="font-mono-tabular text-[11px] text-[var(--ink-secondary)]">
                    {job.job_id}
                  </span>
                  <span className="rounded-[var(--radius-sm)] border border-[var(--border-hairline)] bg-[var(--bg-canvas)] px-2 py-0.5 font-mono-tabular text-[11px] font-medium text-[var(--ink-primary)]">
                    {job.state}
                  </span>
                  {job.approved && !job.cancelled && (
                    <span className="inline-flex items-center gap-1 rounded-[var(--radius-sm)] bg-[var(--verdict-match-bg)] px-2 py-0.5 text-[11px] font-medium text-[var(--verdict-match-fg)]">
                      <CheckCircle2 className="h-3 w-3" aria-hidden="true" />
                      Approved
                    </span>
                  )}
                  {!isDemoModeEnabled() && (
                    <span className="rounded-[var(--radius-sm)] border border-[var(--border-hairline)] bg-[var(--bg-subtle)] px-2 py-0.5 font-mono-tabular text-[11px] text-[var(--ink-secondary)]">
                      {runnerLabel(job.runner_kind)}
                    </span>
                  )}
                </div>

                <h1 className="mt-1.5 font-[var(--font-serif)] text-xl font-medium text-[var(--ink-primary)] sm:text-2xl">
                  {job.title}
                </h1>

                <div className="mt-2 flex flex-wrap items-center gap-x-4 gap-y-1.5 text-xs text-[var(--ink-secondary)]">
                  <span className="inline-flex items-center gap-1.5 font-mono-tabular">
                    {job.source_kind === "arxiv" ? (
                      <>
                        <Globe className="h-3.5 w-3.5" aria-hidden="true" />
                        <span>arXiv:{job.arxiv_id || "unknown"}</span>
                      </>
                    ) : (
                      <>
                        <FileText className="h-3.5 w-3.5" aria-hidden="true" />
                        <span>{job.file_name ?? "Uploaded PDF"}</span>
                      </>
                    )}
                  </span>

                  {job.repo ? (
                    <span className="inline-flex flex-wrap items-center gap-1.5 font-mono-tabular">
                      <a
                        href={job.repo.url}
                        target="_blank"
                        rel="noopener noreferrer"
                        className="inline-flex items-center gap-1 text-[var(--accent)] underline underline-offset-2"
                      >
                        {job.repo.url.replace(/^https:\/\/github\.com\//, "")}
                        <ExternalLink className="h-3 w-3" aria-hidden="true" />
                      </a>
                      <span
                        title={`Pinned commit SHA: ${job.repo.commit}`}
                        className="inline-flex items-center gap-1 rounded-[var(--radius-sm)] border border-[var(--border-hairline)] bg-[var(--bg-canvas)] px-1.5 py-0.5 text-[11px] text-[var(--ink-primary)]"
                      >
                        <GitCommitHorizontal className="h-3 w-3" aria-hidden="true" />
                        {job.repo.commit.slice(0, 8)}
                      </span>
                    </span>
                  ) : (
                    <span className="font-mono-tabular">No public repository</span>
                  )}
                </div>
              </div>

              {canCancel && (
                <div className="flex items-center gap-2">
                  {confirmCancelOpen ? (
                    <>
                      <Button
                        type="button"
                        variant="outline"
                        size="sm"
                        onClick={() => setConfirmCancelOpen(false)}
                      >
                        Keep job
                      </Button>
                      <Button
                        type="button"
                        variant="default"
                        size="sm"
                        disabled={cancelMutation.isPending}
                        onClick={() => cancelMutation.mutate()}
                        className="gap-1.5"
                      >
                        <Ban className="h-3.5 w-3.5" aria-hidden="true" />
                        {cancelMutation.isPending ? "Cancelling…" : "Confirm cancel"}
                      </Button>
                    </>
                  ) : (
                    <Button
                      type="button"
                      variant="outline"
                      size="sm"
                      onClick={() => setConfirmCancelOpen(true)}
                      className="gap-1.5"
                    >
                      <Ban className="h-3.5 w-3.5" aria-hidden="true" />
                      Cancel
                    </Button>
                  )}
                </div>
              )}
            </div>

            {/* Five-step progress bar (rebuilt from API state & trace on reload) */}
            <ol
              aria-label="Job progress steps"
              className="grid grid-cols-2 gap-2 border-t border-[var(--border-hairline)] pt-3.5 sm:grid-cols-5"
            >
              {STEPS.map((step, idx) => {
                const st = statuses[idx] ?? "pending";
                const statusLabel =
                  st === "done"
                    ? "Done"
                    : st === "current"
                      ? "Current"
                      : st === "failed"
                        ? "Failed"
                        : st === "cancelled"
                          ? "Stopped"
                          : "Pending";
                return (
                  <li
                    key={step.key}
                    aria-current={st === "current" ? "step" : undefined}
                    className={cn(
                      "flex items-center gap-2 rounded-[var(--radius-sm)] border px-2.5 py-2",
                      st === "current"
                        ? "border-[var(--accent)] bg-[var(--accent-subtle)]"
                        : "border-[var(--border-hairline)] bg-[var(--bg-canvas)]",
                    )}
                  >
                    <StepIcon status={st} />
                    <span className="flex flex-col leading-tight">
                      <span className="text-xs font-medium text-[var(--ink-primary)]">
                        {step.label}
                      </span>
                      <span className="font-mono-tabular text-[10px] text-[var(--ink-secondary)]">
                        {statusLabel}
                      </span>
                    </span>
                  </li>
                );
              })}
            </ol>

            {/* Budget meters */}
            {(() => {
              const extractionFinished = job.state !== "QUEUED" && job.state !== "EXTRACTING";
              const tokensUnrecorded = extractionFinished && job.budget.llm_tokens_used === 0;
              const costUnrecorded = extractionFinished && job.budget.llm_cost_usd === 0;
              return (
                <div className="grid gap-3 border-t border-[var(--border-hairline)] pt-3.5 lg:grid-cols-3">
                  <div className="flex flex-col gap-1">
                    <div className="flex items-center justify-between text-xs">
                      <span className="text-[var(--ink-secondary)]">LLM tokens</span>
                      <span className="font-mono-tabular text-[var(--ink-primary)]">
                        {tokensUnrecorded
                          ? `not recorded (limit ${job.budget.llm_tokens_cap.toLocaleString()})`
                          : `${job.budget.llm_tokens_used.toLocaleString()} / ${job.budget.llm_tokens_cap.toLocaleString()}`}
                      </span>
                    </div>
                    <div
                      role="progressbar"
                      aria-label="LLM token budget used"
                      aria-valuemin={0}
                      aria-valuemax={job.budget.llm_tokens_cap}
                      aria-valuenow={job.budget.llm_tokens_used}
                      className="h-1.5 w-full overflow-hidden rounded-full bg-[var(--bg-subtle)]"
                    >
                      <div
                        className="h-full bg-[var(--accent)]"
                        style={{
                          width: `${tokensUnrecorded ? 0 : Math.max(job.budget.llm_tokens_used > 0 ? 2 : 0, tokenPct)}%`,
                        }}
                      />
                    </div>
                  </div>

                  <div className="flex flex-col gap-1">
                    <div className="flex items-center justify-between text-xs">
                      <span className="text-[var(--ink-secondary)]">LLM cost</span>
                      <span className="font-mono-tabular text-[var(--ink-primary)]">
                        {costUnrecorded
                          ? "not recorded (no model price configured)"
                          : `$${job.budget.llm_cost_usd.toFixed(2)} / $${job.budget.llm_cost_cap_usd.toFixed(2)}`}
                      </span>
                    </div>
                    <div
                      role="progressbar"
                      aria-label="LLM cost budget used"
                      aria-valuemin={0}
                      aria-valuemax={100}
                      aria-valuenow={costPct}
                      className="h-1.5 w-full overflow-hidden rounded-full bg-[var(--bg-subtle)]"
                    >
                      <div
                        className="h-full bg-[var(--accent)]"
                        style={{ width: `${costUnrecorded ? 0 : costPct}%` }}
                      />
                    </div>
                  </div>

                  <div className="flex flex-col gap-1">
                    <div className="flex items-center justify-between text-xs">
                      <span className="text-[var(--ink-secondary)]">Wall-time cap</span>
                      <span className="font-mono-tabular text-[var(--ink-primary)]">
                        {job.budget.wall_time_cap_s} s / claim
                      </span>
                    </div>
                    <p className="text-[11px] text-[var(--ink-secondary)]">
                      Phase B runs completely offline.
                    </p>
                  </div>
                </div>
              );
            })()}

            {/* Sub-route tabs */}
            <nav
              aria-label="Job sections"
              className="flex flex-wrap gap-1 border-t border-[var(--border-hairline)] pt-3"
            >
              {tabs.map((tab) => (
                <NavLink
                  key={tab.to}
                  to={tab.to}
                  end={tab.end}
                  className={({ isActive }) =>
                    cn(
                      "rounded-[var(--radius-sm)] px-3 py-1.5 text-xs font-medium no-underline",
                      isActive
                        ? "bg-[var(--accent-subtle)] text-[var(--accent)]"
                        : "text-[var(--ink-secondary)] hover:bg-[var(--bg-subtle)] hover:text-[var(--ink-primary)]",
                    )
                  }
                >
                  {tab.label}
                </NavLink>
              ))}
            </nav>
          </div>
        )}
      </section>

      <Outlet />
    </div>
  );
}
