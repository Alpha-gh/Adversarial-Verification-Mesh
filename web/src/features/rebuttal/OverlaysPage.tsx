import { useState } from "react";
import { useParams } from "react-router-dom";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { AlertCircle, Clock, History } from "lucide-react";
import { apiFetchJson } from "@/api/client";
import { isDemoModeEnabled } from "@/api/mode";
import type { JobOverlaysView, OverlayRecordView } from "@/api/runs";
import { BackendDownState } from "@/components/BackendDownState";
import { DataModeBanner } from "@/components/DataModeBanner";
import { runnerLabel } from "@/components/RunnerProvenanceBanner";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";

export function OverlaysPage() {
  const { jobId = "demo-mismatch-002" } = useParams();
  const queryClient = useQueryClient();
  const [decisionError, setDecisionError] = useState<string | null>(null);

  const overlaysQuery = useQuery({
    queryKey: ["overlays", jobId],
    queryFn: () => apiFetchJson<JobOverlaysView>(`/jobs/${jobId}/overlays`),
    retry: false,
  });

  const approveMutation = useMutation({
    mutationFn: (overlayId: string) =>
      apiFetchJson<OverlayRecordView>(`/overlays/${overlayId}/approve`, {
        method: "POST",
        headers: { "Content-Type": "application/yaml" },
        body: "actor: maintainer\n",
      }),
    onSuccess: () => {
      setDecisionError(null);
      void queryClient.invalidateQueries({ queryKey: ["overlays", jobId] });
      void queryClient.invalidateQueries({ queryKey: ["verdicts", jobId] });
      void queryClient.invalidateQueries({ queryKey: ["report", jobId] });
    },
    onError: (err) => {
      setDecisionError(err instanceof Error ? err.message : "Could not approve overlay.");
    },
  });

  const rejectMutation = useMutation({
    mutationFn: (overlayId: string) =>
      apiFetchJson<OverlayRecordView>(`/overlays/${overlayId}/reject`, {
        method: "POST",
        headers: { "Content-Type": "application/yaml" },
        body: "actor: maintainer\n",
      }),
    onSuccess: () => {
      setDecisionError(null);
      void queryClient.invalidateQueries({ queryKey: ["overlays", jobId] });
    },
    onError: (err) => {
      setDecisionError(err instanceof Error ? err.message : "Could not reject overlay.");
    },
  });

  if (overlaysQuery.isError) {
    return <BackendDownState onRetry={() => void overlaysQuery.refetch()} />;
  }

  const overlays = overlaysQuery.data?.overlays ?? [];
  const statusLog = overlaysQuery.data?.status_log ?? [];

  return (
    <div className="flex flex-col gap-5">
      <div>
        <h2 className="font-[var(--font-serif)] text-xl font-medium text-[var(--ink-primary)]">
          Author replies &amp; overlays
        </h2>
        <p className="mt-0.5 text-xs text-[var(--ink-secondary)]">
          Append-only overlay submissions and maintainer decisions. Earlier verdicts are never
          overwritten.
        </p>
      </div>

      <DataModeBanner context="overlays" />

      <div
        role="note"
        className="flex items-start gap-2 rounded-[var(--radius-sm)] border border-[var(--verdict-mismatch-border)] bg-[var(--verdict-mismatch-bg)] px-3.5 py-2.5 text-xs text-[var(--verdict-mismatch-fg)]"
      >
        <AlertCircle className="mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />
        <span>
          <strong className="font-medium">Contract limitation:</strong> dependency pins and
          environment variable overrides submitted in overlays are recorded for provenance only and
          are <strong>not applied</strong> during re-runs. Only validated extra CLI flags are
          appended to the command.
        </span>
      </div>

      {decisionError && (
        <p
          role="alert"
          className="rounded-[var(--radius-sm)] bg-[var(--verdict-mismatch-bg)] px-3.5 py-2.5 text-xs text-[var(--verdict-mismatch-fg)]"
        >
          {decisionError}
        </p>
      )}

      <Card>
        <CardHeader>
          <CardTitle className="text-sm font-medium">Submitted overlays</CardTitle>
        </CardHeader>
        <CardContent>
          {overlaysQuery.isLoading ? (
            <p className="py-4 text-sm text-[var(--ink-secondary)]">Loading overlays…</p>
          ) : overlays.length === 0 ? (
            <p className="py-4 text-sm text-[var(--ink-secondary)]">
              No author overlays have been submitted for this job yet. Submit one from the Results
              tab.
            </p>
          ) : (
            <ul className="flex flex-col gap-3">
              {overlays.map((ovl) => {
                const awaiting =
                  ovl.state === "AWAITING_APPROVAL" || ovl.state === "PENDING_APPROVAL";
                return (
                  <li
                    key={ovl.overlay_id}
                    className="flex flex-col gap-2.5 rounded-[var(--radius-sm)] border border-[var(--border-hairline)] bg-[var(--bg-canvas)] p-3.5 text-xs"
                  >
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <span className="font-mono-tabular font-medium text-[var(--ink-primary)]">
                        {ovl.overlay_id} · {ovl.claim_id}
                      </span>
                      <div className="flex flex-wrap items-center gap-1.5">
                        {(ovl.state === "RERUN_DONE" || ovl.state === "RERUN_FAILED") && (
                          <span className="rounded-[var(--radius-sm)] border border-[var(--border-hairline)] bg-[var(--bg-surface)] px-2 py-0.5 font-mono-tabular text-[10px] text-[var(--ink-secondary)]">
                            {runnerLabel(ovl.runner_kind)}
                          </span>
                        )}
                        <span className="rounded-[var(--radius-sm)] bg-[var(--bg-subtle)] px-2 py-0.5 font-mono-tabular text-[10px] font-medium text-[var(--ink-primary)]">
                          {ovl.state}
                        </span>
                      </div>
                    </div>

                    <div className="grid gap-2 font-mono-tabular text-[11px] sm:grid-cols-3">
                      <div>
                        <p className="text-[var(--ink-secondary)]">Extra flags (applied)</p>
                        <p className="mt-0.5 break-all text-[var(--ink-primary)]">
                          {ovl.extra_flags.length > 0 ? ovl.extra_flags.join(" ") : "—"}
                        </p>
                      </div>
                      <div>
                        <p className="text-[var(--ink-secondary)]">Dependency pins (recorded only)</p>
                        <p className="mt-0.5 break-all text-[var(--ink-primary)]">
                          {ovl.dep_pins.length > 0 ? ovl.dep_pins.join(", ") : "—"}
                        </p>
                      </div>
                      <div>
                        <p className="text-[var(--ink-secondary)]">Env overrides (recorded only)</p>
                        <p className="mt-0.5 break-all text-[var(--ink-primary)]">
                          {Object.keys(ovl.env_vars).length > 0
                            ? Object.entries(ovl.env_vars)
                                .map(([k, v]) => `${k}=${v}`)
                                .join(", ")
                            : "—"}
                        </p>
                      </div>
                    </div>

                    {awaiting && (
                      <div className="flex flex-wrap gap-2">
                        <Button
                          type="button"
                          size="sm"
                          variant="outline"
                          disabled={approveMutation.isPending || rejectMutation.isPending}
                          onClick={() => approveMutation.mutate(ovl.overlay_id)}
                        >
                          {isDemoModeEnabled() ? "Approve & queue re-run (demo)" : "Approve & re-run"}
                        </Button>
                        <Button
                          type="button"
                          size="sm"
                          variant="ghost"
                          disabled={approveMutation.isPending || rejectMutation.isPending}
                          onClick={() => rejectMutation.mutate(ovl.overlay_id)}
                        >
                          Reject
                        </Button>
                      </div>
                    )}
                  </li>
                );
              })}
            </ul>
          )}
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <CardTitle className="flex items-center gap-1.5 text-sm font-medium">
            <History className="h-4 w-4 text-[var(--accent)]" aria-hidden="true" />
            Append-only status log
          </CardTitle>
        </CardHeader>
        <CardContent>
          {statusLog.length === 0 ? (
            <p className="text-xs text-[var(--ink-secondary)]">No status events recorded yet.</p>
          ) : (
            <ol className="flex flex-col gap-2">
              {statusLog.map((entry, idx) => (
                <li
                  key={`${entry.timestamp}-${idx}`}
                  className="flex flex-col gap-0.5 rounded-[var(--radius-sm)] border border-[var(--border-hairline)] bg-[var(--bg-canvas)] px-3 py-2 text-xs"
                >
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <span className="inline-flex items-center gap-1.5 font-mono-tabular font-medium text-[var(--ink-primary)]">
                      <Clock className="h-3 w-3 text-[var(--accent)]" aria-hidden="true" />
                      {entry.event}
                    </span>
                    <span className="font-mono-tabular text-[10px] text-[var(--ink-secondary)]">
                      {entry.actor} · {entry.timestamp.slice(0, 19).replace("T", " ")}
                    </span>
                  </div>
                  <p className="text-[var(--ink-secondary)]">{entry.detail}</p>
                </li>
              ))}
            </ol>
          )}
        </CardContent>
      </Card>
    </div>
  );
}
