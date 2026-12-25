import { Fragment, Suspense, lazy, useEffect, useState } from "react";
import { Link, useParams } from "react-router-dom";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  AlertTriangle,
  CheckCircle2,
  ChevronDown,
  ChevronRight,
  CircleSlash,
  Cpu,
  Package,
  ShieldCheck,
} from "lucide-react";
import { apiFetchJson } from "@/api/client";
import { isDemoModeEnabled } from "@/api/mode";
import type { Claim, ClaimsFile } from "@/api/generated";
import type { JobRecordView, MissingDepsResponse, PdfCellHint } from "@/api/jobs";
import { BackendDownState } from "@/components/BackendDownState";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { setBackendDownSimulated } from "@/mocks/handlers";
import { LatexTablePreview } from "./LatexTablePreview";
import { RepoFilePreview } from "./RepoFilePreview";

const LazyPdfSourceViewer = lazy(() => import("./PdfSourceViewer"));

const LOW_CONFIDENCE_THRESHOLD = 0.85;

function formatReported(claim: Claim): { primary: string; secondary: string } {
  const isPct = claim.paper_ref.cell_unit === "percent";
  if (isPct) {
    return {
      primary: `${(claim.reported * 100).toFixed(1)}%`,
      secondary: `${claim.reported.toFixed(3)} (0–1)`,
    };
  }
  return {
    primary: String(claim.reported),
    secondary: claim.paper_ref.cell_unit || "raw",
  };
}

function formatTolerance(claim: Claim): string {
  if (claim.tolerance.mode === "abs" && claim.paper_ref.cell_unit === "percent") {
    return `±${(claim.tolerance.value * 100).toFixed(1)} pp`;
  }
  return `${claim.tolerance.mode} ${claim.tolerance.value}`;
}

function formatPaperRefLocation(paperRef: Claim["paper_ref"]): string {
  return [paperRef.table, paperRef.row_label, paperRef.column_label]
    .map((part) => part.trim())
    .filter(Boolean)
    .join(" · ");
}

export function ClaimsReviewPage() {
  const { jobId = "demo-mismatch-002" } = useParams();
  const queryClient = useQueryClient();
  const [refreshTick, setRefreshTick] = useState(0);
  const [expandedId, setExpandedId] = useState<string | null>(null);
  const [selectedIds, setSelectedIds] = useState<string[]>([]);
  const [installMissingDeps, setInstallMissingDeps] = useState(false);
  const [approvalError, setApprovalError] = useState<string | null>(null);

  useEffect(() => {
    const handler = () => setRefreshTick((n) => n + 1);
    window.addEventListener("mesh:demo-state-change", handler);
    return () => window.removeEventListener("mesh:demo-state-change", handler);
  }, []);

  const jobQuery = useQuery({
    queryKey: ["job", jobId, refreshTick],
    queryFn: () => apiFetchJson<JobRecordView>(`/jobs/${jobId}`),
    retry: false,
  });

  const claimsQuery = useQuery({
    queryKey: ["claims", jobId, refreshTick],
    queryFn: () => apiFetchJson<ClaimsFile>(`/jobs/${jobId}/claims`),
    retry: false,
  });

  const missingDepsQuery = useQuery({
    queryKey: ["missing-deps", jobId, refreshTick],
    queryFn: () => apiFetchJson<MissingDepsResponse>(`/jobs/${jobId}/missing-deps`),
    enabled: claimsQuery.isSuccess && claimsQuery.data.repo !== null,
    retry: false,
  });

  const approveMutation = useMutation({
    mutationFn: (payload: { claimIds: string[]; installMissingDeps: boolean }) =>
      apiFetchJson<JobRecordView>(`/jobs/${jobId}/approve`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          selected_claim_ids: payload.claimIds,
          install_missing_deps: payload.installMissingDeps,
        }),
      }),
    onSuccess: (updated) => {
      setApprovalError(null);
      queryClient.setQueryData(["job", jobId, refreshTick], updated);
      void queryClient.invalidateQueries({ queryKey: ["job", jobId] });
      void queryClient.invalidateQueries({ queryKey: ["jobs"] });
    },
    onError: (err) => {
      setApprovalError(
        err instanceof Error ? err.message : "Could not approve selected claims.",
      );
    },
  });

  const job = jobQuery.data;
  const claimsFile = claimsQuery.data;
  const claims = claimsFile?.claims ?? [];
  const skipped = claimsFile?.skipped ?? [];
  const isPdfUpload =
    job?.source_kind === "pdf_upload" || claimsFile?.paper.source_kind === "pdf_upload";
  const isApproved = Boolean(job?.approved);
  const isCancelled = Boolean(job?.cancelled);
  const hasNoRepo = claimsFile !== undefined && claimsFile.repo === null;
  const noRepoSummary = (() => {
    if (!hasNoRepo) {
      return { tableCount: 0, zeroNumericCount: 0 };
    }
    let tableCount = 0;
    let zeroNumericCount = 0;
    for (const item of skipped) {
      if (item.hint.includes("numeric cells; not checked, no public repo")) {
        tableCount += 1;
      } else {
        const omittedMatch = item.hint.match(/^(\d+)\s+additional table\(s\) omitted/i);
        if (omittedMatch) {
          tableCount += Number(omittedMatch[1]);
        }
        const zeroMatch = item.hint.match(/^(\d+)\s+other table\(s\) had no numeric cells/i);
        if (zeroMatch) {
          zeroNumericCount += Number(zeroMatch[1]);
        }
      }
    }
    return { tableCount, zeroNumericCount };
  })();
  const noRepoTableCount = noRepoSummary.tableCount;

  // Hydrate previously approved selection on reload.
  useEffect(() => {
    if (job?.approved && job.selected_claim_ids.length > 0) {
      setSelectedIds(job.selected_claim_ids);
    }
  }, [job?.approved, job?.selected_claim_ids]);

  if (claimsQuery.isError || jobQuery.isError) {
    return (
      <BackendDownState
        onRetry={() => {
          void claimsQuery.refetch();
          void jobQuery.refetch();
        }}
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

  const toggleSelect = (claimId: string) => {
    if (isApproved || isCancelled) {
      return;
    }
    setApprovalError(null);
    setSelectedIds((prev) =>
      prev.includes(claimId) ? prev.filter((id) => id !== claimId) : [...prev, claimId],
    );
  };

  const allSelected = claims.length > 0 && claims.every((c) => selectedIds.includes(c.claim_id));
  const toggleAll = () => {
    if (isApproved || isCancelled) {
      return;
    }
    setApprovalError(null);
    setSelectedIds(allSelected ? [] : claims.map((c) => c.claim_id));
  };

  const selectedClaims = claims.filter((c) => selectedIds.includes(c.claim_id));
  const estimatedTimeMaxS = selectedClaims.reduce((sum, c) => sum + c.entry.timeout_s, 0);
  const estimatedCostUsd = claimsFile?.extraction_trace.cost ?? 0;

  const canApprove =
    selectedIds.length > 0 &&
    !isApproved &&
    !isCancelled &&
    !hasNoRepo &&
    !approveMutation.isPending;

  const missingDeps = missingDepsQuery.data;
  const missingDepsFailed = missingDepsQuery.isError || missingDeps?.status === "error";
  const missingItems = missingDeps?.status === "ok" ? missingDeps.items : [];
  const installableSpecs = missingDeps?.status === "ok" ? missingDeps.installable_specs : [];
  const canOptInMissingDeps =
    !isApproved && !isCancelled && !missingDepsFailed && installableSpecs.length > 0;

  return (
    <div className="flex flex-col gap-5 pb-6 md:pb-10">
      {/* Approved confirmation banner (persisted on reload from API state) */}
      {isApproved && (
        <div
          role="status"
          className="flex flex-wrap items-center justify-between gap-2 rounded-[var(--radius-md)] border border-[var(--verdict-match-border)] bg-[var(--verdict-match-bg)] px-4 py-3 text-sm text-[var(--verdict-match-fg)]"
        >
          <span className="inline-flex items-center gap-2 font-medium">
            <CheckCircle2 className="h-4 w-4 shrink-0" aria-hidden="true" />
            Approved for isolated offline execution
            {job?.selected_claim_ids.length
              ? ` (${job.selected_claim_ids.length} ${job.selected_claim_ids.length === 1 ? "claim" : "claims"})`
              : ""}
            .
          </span>
          {job?.approved_at && (
            <span className="font-mono-tabular text-xs">
              {job.approved_by ?? "reviewer"} · {job.approved_at.slice(0, 19).replace("T", " ")} UTC
            </span>
          )}
        </div>
      )}

      {isCancelled && (
        <div
          role="status"
          className="rounded-[var(--radius-md)] border border-[var(--verdict-unverifiable-border)] bg-[var(--verdict-unverifiable-bg)] px-4 py-3 text-sm text-[var(--verdict-unverifiable-fg)]"
        >
          This job was cancelled. Approval and execution are disabled.
        </div>
      )}

      {/* Claims review table */}
      <Card>
        <CardHeader className="flex flex-row flex-wrap items-center justify-between gap-2">
          <div>
            <CardTitle>Extracted claims</CardTitle>
            <p className="mt-1 text-xs text-[var(--ink-secondary)]">
              Expand any row to inspect the highlighted source cell alongside the repository script
              that would run.
            </p>
          </div>
          {claimsFile && (
            <span className="font-mono-tabular text-xs text-[var(--ink-secondary)]">
              Schema v{claimsFile.schema_version} · {claims.length} runnable · {skipped.length}{" "}
              skipped
            </span>
          )}
        </CardHeader>

        <CardContent className="p-0">
          {claimsQuery.isLoading ? (
            <p className="px-5 py-8 text-sm text-[var(--ink-secondary)]">Loading claims…</p>
          ) : claims.length === 0 ? (
            <div className="px-5 py-10 text-center">
              <p className="text-sm font-medium text-[var(--ink-primary)]">
                {hasNoRepo
                  ? noRepoTableCount > 0
                    ? `${noRepoTableCount} ${noRepoTableCount === 1 ? "table" : "tables"} found; values listed below, not checked because no repo is linked`
                    : "No result tables found in this paper"
                  : "No runnable claims extracted"}
              </p>
              <p className="mt-1 text-xs text-[var(--ink-secondary)]">
                {hasNoRepo
                  ? noRepoSummary.zeroNumericCount > 0
                    ? `No public GitHub repository was linked, so nothing can be approved to run. ${noRepoSummary.zeroNumericCount} other ${noRepoSummary.zeroNumericCount === 1 ? "table" : "tables"} had no numeric cells.`
                    : "No public GitHub repository was linked, so nothing can be approved to run."
                  : "See the neutral list below for why items could not be verified."}
              </p>
            </div>
          ) : (
            <div className="overflow-x-auto">
              <table className="w-full min-w-[920px] border-collapse text-left text-sm">
                <thead>
                  <tr className="border-y border-[var(--border-hairline)] bg-[var(--bg-subtle)] text-xs text-[var(--ink-secondary)]">
                    <th scope="col" className="w-10 px-3 py-2.5">
                      <input
                        type="checkbox"
                        aria-label="Select all claims"
                        checked={allSelected}
                        disabled={isApproved || isCancelled}
                        onChange={toggleAll}
                        className="h-4 w-4 accent-[var(--accent)] cursor-pointer disabled:cursor-not-allowed"
                      />
                    </th>
                    <th scope="col" className="w-10 px-2 py-2.5">
                      <span className="sr-only">Expand source</span>
                    </th>
                    <th scope="col" className="px-3 py-2.5 font-medium">
                      Dataset & Metric
                    </th>
                    <th scope="col" className="px-3 py-2.5 font-medium">
                      Reported
                    </th>
                    <th scope="col" className="px-3 py-2.5 font-medium">
                      Tolerance
                    </th>
                    <th scope="col" className="px-3 py-2.5 font-medium">
                      Command
                    </th>
                    <th scope="col" className="px-3 py-2.5 font-medium">
                      Flags
                    </th>
                    <th scope="col" className="px-3 py-2.5 font-medium">
                      Confidence
                    </th>
                  </tr>
                </thead>
                <tbody>
                  {claims.map((claim) => {
                    const isExpanded = expandedId === claim.claim_id;
                    const isSelected = selectedIds.includes(claim.claim_id);
                    const reported = formatReported(claim);
                    const lowConfPdf =
                      isPdfUpload && claim.provenance.confidence < LOW_CONFIDENCE_THRESHOLD;
                    const panelId = `source-panel-${claim.claim_id.replace(/[^a-zA-Z0-9_-]/g, "_")}`;

                    const pdfHint: PdfCellHint = {
                      claim_id: claim.claim_id,
                      page_number: 1,
                      bbox: null,
                      match_text: claim.paper_ref.cell_text,
                    };

                    const trimmedRowLabel = claim.paper_ref.row_label.trim();
                    const selectLabel = trimmedRowLabel
                      ? `Select claim ${claim.dataset} ${claim.metric} (${trimmedRowLabel})`
                      : `Select claim ${claim.dataset} ${claim.metric}`;
                    const expandTarget = [claim.paper_ref.table, claim.paper_ref.row_label]
                      .map((part) => part.trim())
                      .filter(Boolean)
                      .join(" ");

                    return (
                      <Fragment key={claim.claim_id}>
                        <tr className="border-b border-[var(--border-hairline)] align-top last:border-b-0">
                          <td className="px-3 py-3.5">
                            <input
                              type="checkbox"
                              aria-label={selectLabel}
                              checked={isSelected}
                              disabled={isApproved || isCancelled}
                              onChange={() => toggleSelect(claim.claim_id)}
                              className="h-4 w-4 accent-[var(--accent)] cursor-pointer disabled:cursor-not-allowed"
                            />
                          </td>
                          <td className="px-2 py-3">
                            <button
                              type="button"
                              aria-expanded={isExpanded}
                              aria-controls={panelId}
                              aria-label={`${isExpanded ? "Collapse" : "Expand"} source for ${expandTarget}`}
                              onClick={() =>
                                setExpandedId((prev) =>
                                  prev === claim.claim_id ? null : claim.claim_id,
                                )
                              }
                              className="inline-flex h-7 w-7 items-center justify-center rounded-[var(--radius-sm)] border border-[var(--border-hairline)] bg-[var(--bg-canvas)] text-[var(--ink-primary)] hover:bg-[var(--bg-subtle)] cursor-pointer focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[var(--accent)]"
                            >
                              {isExpanded ? (
                                <ChevronDown className="h-4 w-4" aria-hidden="true" />
                              ) : (
                                <ChevronRight className="h-4 w-4" aria-hidden="true" />
                              )}
                            </button>
                          </td>
                          <td className="px-3 py-3">
                            <p className="font-medium text-[var(--ink-primary)]">
                              {claim.dataset} · {claim.metric}
                            </p>
                            <p className="mt-0.5 text-xs text-[var(--ink-secondary)]">
                              {formatPaperRefLocation(claim.paper_ref)}
                            </p>
                          </td>
                          <td className="whitespace-nowrap px-3 py-3 font-mono-tabular">
                            <p className="font-medium text-[var(--ink-primary)]">
                              {reported.primary}
                            </p>
                            <p className="text-[11px] text-[var(--ink-secondary)]">
                              {reported.secondary}
                            </p>
                          </td>
                          <td className="whitespace-nowrap px-3 py-3 font-mono-tabular text-xs text-[var(--ink-primary)]">
                            {formatTolerance(claim)}
                          </td>
                          <td className="px-3 py-3">
                            <code className="block min-w-[180px] max-w-[280px] whitespace-normal break-words [overflow-wrap:anywhere] rounded-[var(--radius-sm)] border border-[var(--border-hairline)] bg-[var(--bg-canvas)] px-2 py-1 font-mono-tabular text-[11px] text-[var(--ink-primary)]">
                              {claim.entry.argv.join(" ")}
                            </code>
                          </td>
                          <td className="whitespace-nowrap px-3 py-3">
                            <div className="flex flex-col gap-1 text-[11px]">
                              <span className="inline-flex items-center gap-1 font-mono-tabular text-[var(--ink-secondary)]">
                                <Cpu className="h-3 w-3 shrink-0" aria-hidden="true" />
                                {claim.needs.gpu ? "GPU required" : "CPU only"}
                              </span>
                              <span className="inline-flex items-center gap-1 font-mono-tabular text-[var(--ink-secondary)]">
                                <Package className="h-3 w-3 shrink-0" aria-hidden="true" />
                                {claim.needs.artifacts.length} artifact
                                {claim.needs.artifacts.length === 1 ? "" : "s"}
                              </span>
                            </div>
                          </td>
                          <td className="px-3 py-3">
                            <span className="font-mono-tabular text-xs font-medium text-[var(--ink-primary)]">
                              {claim.provenance.confidence.toFixed(2)}
                            </span>
                            {lowConfPdf && (
                              <p className="mt-1 inline-flex items-start gap-1 rounded-[var(--radius-sm)] bg-[var(--verdict-mismatch-bg)] px-2 py-1 text-[11px] font-medium text-[var(--verdict-mismatch-fg)]">
                                <AlertTriangle className="mt-0.5 h-3 w-3 shrink-0" aria-hidden="true" />
                                <span>please check the highlighted cell</span>
                              </p>
                            )}
                          </td>
                        </tr>

                        {isExpanded && (
                          <tr
                            id={panelId}
                            className="border-b border-[var(--border-hairline)] bg-[var(--bg-surface)]"
                          >
                            <td colSpan={8} className="p-4 sm:p-5">
                              <div className="grid gap-5 lg:grid-cols-2">
                                {isPdfUpload ? (
                                  <Suspense
                                    fallback={
                                      <p className="rounded-[var(--radius-sm)] border border-[var(--border-hairline)] bg-[var(--bg-canvas)] px-3 py-6 text-xs text-[var(--ink-secondary)]">
                                        Loading PDF viewer…
                                      </p>
                                    }
                                  >
                                    <LazyPdfSourceViewer jobId={jobId} hint={pdfHint} />
                                  </Suspense>
                                ) : (
                                  <LatexTablePreview
                                    jobId={jobId}
                                    claimId={claim.claim_id}
                                    tableLabel={claim.paper_ref.table}
                                  />
                                )}
                                <RepoFilePreview jobId={jobId} argv={claim.entry.argv} />
                              </div>
                            </td>
                          </tr>
                        )}
                      </Fragment>
                    );
                  })}
                </tbody>
              </table>
            </div>
          )}
        </CardContent>
      </Card>

      {/* Undeclared imports check (static AST, never executes repo code) */}
      {!hasNoRepo && (
        <Card data-testid="missing-deps-card">
          <CardHeader>
            <CardTitle className="flex items-center gap-2">
              <Package className="h-4 w-4 text-[var(--accent)]" aria-hidden="true" />
              Missing declared dependencies
            </CardTitle>
            <p className="mt-1 text-xs text-[var(--ink-secondary)]">
              Statically inspects entry scripts and local imports at the pinned commit without
              executing repository code.
            </p>
          </CardHeader>
          <CardContent className="flex flex-col gap-3">
            {missingDepsQuery.isLoading ? (
              <p className="text-sm text-[var(--ink-secondary)]">
                Checking entry scripts for undeclared imports…
              </p>
            ) : missingDepsFailed ? (
              <div
                role="status"
                data-testid="missing-deps-error"
                className="flex items-start gap-2 rounded-[var(--radius-sm)] border border-[var(--verdict-mismatch-border)] bg-[var(--verdict-mismatch-bg)] px-3.5 py-2.5 text-xs text-[var(--verdict-mismatch-fg)]"
              >
                <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />
                <span>
                  <strong className="font-medium">Could not check missing dependencies.</strong>{" "}
                  {missingDeps?.error ??
                    "Repository lookup failed. Normal runs using declared dependencies are not blocked."}
                </span>
              </div>
            ) : missingItems.length === 0 ? (
              <p className="text-sm text-[var(--ink-secondary)]">
                No missing third-party imports detected in the inspected entry scripts.
              </p>
            ) : (
              <>
                <ul className="flex flex-col gap-2">
                  {missingItems.map((item) => (
                    <li
                      key={item.import_name}
                      className="flex flex-wrap items-start justify-between gap-2 rounded-[var(--radius-sm)] border border-[var(--border-hairline)] bg-[var(--bg-canvas)] px-3.5 py-2.5 text-xs"
                    >
                      <div className="min-w-0">
                        <p className="font-mono-tabular font-medium text-[var(--ink-primary)]">
                          {item.import_name}
                          {item.installable && item.package_spec ? (
                            <span className="ml-2 font-normal text-[var(--ink-secondary)]">
                              → {item.package_spec}
                            </span>
                          ) : null}
                        </p>
                        {item.referenced_in.length > 0 && (
                          <p className="mt-0.5 text-[11px] text-[var(--ink-secondary)]">
                            Imported in: {item.referenced_in.join(", ")}
                          </p>
                        )}
                        {!item.installable && item.reason && (
                          <p className="mt-0.5 text-[11px] text-[var(--verdict-mismatch-fg)]">
                            {item.reason}
                          </p>
                        )}
                      </div>
                      <span
                        className={`shrink-0 rounded-[var(--radius-sm)] px-2 py-0.5 font-mono-tabular text-[11px] font-medium ${
                          item.installable
                            ? "bg-[var(--accent-subtle)] text-[var(--accent)]"
                            : "bg-[var(--verdict-unverifiable-bg)] text-[var(--verdict-unverifiable-fg)]"
                        }`}
                      >
                        {item.installable ? "Allowlisted" : "Not installable"}
                      </span>
                    </li>
                  ))}
                </ul>

                {installableSpecs.length > 0 && (
                  <label className="flex cursor-pointer items-start gap-2 rounded-[var(--radius-sm)] border border-[var(--border-hairline)] bg-[var(--bg-canvas)] px-3.5 py-2.5 text-xs text-[var(--ink-primary)]">
                    <input
                      type="checkbox"
                      checked={installMissingDeps}
                      disabled={!canOptInMissingDeps}
                      onChange={(e) => setInstallMissingDeps(e.target.checked)}
                      className="mt-0.5 h-4 w-4 accent-[var(--accent)] cursor-pointer disabled:cursor-not-allowed"
                    />
                    <span>
                      Install allowlisted missing dependencies in Phase A (exact Python 3.10 pins:{" "}
                      <span className="font-mono-tabular">{installableSpecs.join(", ")}</span>).
                      Declared package versions are never modified; conflicts fail Phase A.
                    </span>
                  </label>
                )}
              </>
            )}
          </CardContent>
        </Card>
      )}

      {/* Neutral "Not verifiable, and why" list */}
      <Card>
        <CardHeader>
          <CardTitle className="flex items-center gap-2">
            <CircleSlash className="h-4 w-4 text-[var(--verdict-unverifiable-fg)]" aria-hidden="true" />
            Not verifiable, and why
          </CardTitle>
        </CardHeader>
        <CardContent>
          {skipped.length === 0 ? (
            <p className="text-sm text-[var(--ink-secondary)]">
              No skipped items recorded for this job.
            </p>
          ) : (
            <ul className="flex flex-col gap-2.5">
              {skipped.map((item, idx) => (
                <li
                  key={`${item.reason_code}-${idx}`}
                  className="flex flex-wrap items-start justify-between gap-2 rounded-[var(--radius-sm)] border border-[var(--border-hairline)] bg-[var(--bg-canvas)] px-3.5 py-2.5 text-sm"
                >
                  <span className="text-[var(--ink-primary)]">{item.hint}</span>
                  <span className="shrink-0 rounded-[var(--radius-sm)] bg-[var(--verdict-unverifiable-bg)] px-2 py-0.5 font-mono-tabular text-[11px] font-medium text-[var(--verdict-unverifiable-fg)]">
                    {item.reason_code}
                  </span>
                </li>
              ))}
            </ul>
          )}
        </CardContent>
      </Card>

      {/* Sticky bottom approval bar */}
      <div
        role="region"
        aria-label="Approval gate"
        className="z-10 flex flex-col gap-3 rounded-[var(--radius-md)] border border-[var(--border-strong)] bg-[var(--bg-surface)] px-4 py-3 shadow-[var(--shadow-sm)] sm:flex-row sm:items-center sm:justify-between sm:gap-4 sm:px-5 md:sticky md:bottom-3"
      >
        <div className="flex min-w-0 flex-1 flex-col gap-0.5">
          <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-xs">
            <span className="inline-flex items-center gap-1.5 font-medium text-[var(--ink-primary)]">
              <ShieldCheck className="h-4 w-4 text-[var(--accent)]" aria-hidden="true" />
              {selectedIds.length} selected
            </span>
            <span className="font-mono-tabular text-[var(--ink-secondary)]">
              Est. cost: ${estimatedCostUsd.toFixed(2)}
            </span>
            <span className="font-mono-tabular text-[var(--ink-secondary)]">
              Max time: {estimatedTimeMaxS} s
            </span>
          </div>
          <p className="text-xs text-[var(--ink-secondary)]">
            {hasNoRepo && claims.length === 0
              ? "Approve is disabled because no public GitHub repository is linked."
              : "Commands run in an isolated container with no network during the run."}
          </p>
          {approvalError && (
            <p role="alert" className="text-xs font-medium text-[var(--verdict-mismatch-fg)]">
              {approvalError}
            </p>
          )}
        </div>

        {job?.state === "REPORTED" && job?.runner_kind === "none" ? (
          <Button asChild size="sm" variant="default" className="shrink-0">
            <Link to={`/jobs/${jobId}/report`}>View report</Link>
          </Button>
        ) : null}

        <Button
          type="button"
          disabled={!canApprove}
          onClick={() =>
            approveMutation.mutate({
              claimIds: selectedIds,
              installMissingDeps: installMissingDeps && canOptInMissingDeps,
            })
          }
          className="shrink-0"
        >
          {isApproved
            ? "Approved"
            : approveMutation.isPending
              ? "Approving…"
              : `Approve and run ${selectedIds.length} ${selectedIds.length === 1 ? "claim" : "claims"}`}
        </Button>
      </div>
    </div>
  );
}
