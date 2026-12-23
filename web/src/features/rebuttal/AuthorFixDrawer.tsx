import { useEffect, useId, useMemo, useRef, useState, type FormEvent } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { AlertCircle, CheckCircle2, Clock, History, Send, X } from "lucide-react";
import { apiFetchJson } from "@/api/client";
import type { Verdict } from "@/api/generated";
import { isDemoModeEnabled } from "@/api/mode";
import type { JobOverlaysView, OverlayRecordView } from "@/api/runs";
import { runnerLabel } from "@/components/RunnerProvenanceBanner";
import { VerdictBadge } from "@/components/VerdictBadge";
import { Button } from "@/components/ui/button";
import { validateAndBuildOverlay } from "./overlayValidation";

export interface AuthorFixDrawerProps {
  open: boolean;
  onClose: () => void;
  jobId: string;
  verdict: Verdict | null;
}

export function AuthorFixDrawer({ open, onClose, jobId, verdict }: AuthorFixDrawerProps) {
  const queryClient = useQueryClient();
  const titleId = useId();
  const flagsId = useId();
  const pinsId = useId();
  const envId = useId();
  const closeBtnRef = useRef<HTMLButtonElement | null>(null);

  const [extraFlagsText, setExtraFlagsText] = useState("");
  const [depPinsText, setDepPinsText] = useState("");
  const [envVarsText, setEnvVarsText] = useState("");
  const [submitError, setSubmitError] = useState<string | null>(null);
  const [submitSuccess, setSubmitSuccess] = useState<string | null>(null);
  const [decisionError, setDecisionError] = useState<string | null>(null);

  const overlaysQuery = useQuery({
    queryKey: ["overlays", jobId],
    queryFn: () => apiFetchJson<JobOverlaysView>(`/jobs/${jobId}/overlays`),
    enabled: open,
    retry: false,
  });

  const baseCommand = useMemo(
    () =>
      verdict?.commands_run && verdict.commands_run.length > 0
        ? (verdict.commands_run[verdict.commands_run.length - 1] ?? ["python", "eval.py"])
        : ["python", "eval.py"],
    [verdict],
  );

  const validation = useMemo(
    () =>
      validateAndBuildOverlay({
        claimId: verdict?.claim_id ?? "unknown",
        baseCommand,
        extraFlagsText,
        depPinsText,
        envVarsText,
      }),
    [baseCommand, depPinsText, envVarsText, extraFlagsText, verdict?.claim_id],
  );

  const submitMutation = useMutation({
    mutationFn: (yamlBody: string) =>
      apiFetchJson<OverlayRecordView>(`/jobs/${jobId}/overlays`, {
        method: "POST",
        headers: { "Content-Type": "application/yaml" },
        body: yamlBody,
      }),
    onSuccess: (created) => {
      setSubmitError(null);
      setSubmitSuccess(
        `Submitted overlay ${created.overlay_id} (pending approval). Earlier verdict remains visible.`,
      );
      setExtraFlagsText("");
      setDepPinsText("");
      setEnvVarsText("");
      void queryClient.invalidateQueries({ queryKey: ["overlays", jobId] });
    },
    onError: (err) => {
      setSubmitSuccess(null);
      setSubmitError(err instanceof Error ? err.message : "Could not submit overlay.");
    },
  });

  const approveOverlayMutation = useMutation({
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

  const rejectOverlayMutation = useMutation({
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

  useEffect(() => {
    if (!open) {
      return;
    }
    const frame = requestAnimationFrame(() => closeBtnRef.current?.focus());
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        e.preventDefault();
        onClose();
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => {
      cancelAnimationFrame(frame);
      window.removeEventListener("keydown", onKeyDown);
    };
  }, [onClose, open]);

  if (!open || !verdict) {
    return null;
  }

  const hasAnyInput =
    validation.flags.length > 0 ||
    validation.pins.length > 0 ||
    Object.keys(validation.envVars).length > 0;

  const handleSubmit = (e: FormEvent<HTMLFormElement>) => {
    e.preventDefault();
    setSubmitError(null);
    setSubmitSuccess(null);
    if (!validation.valid) {
      return;
    }
    if (!hasAnyInput) {
      setSubmitError("Add at least one flag, dependency pin, or environment variable.");
      return;
    }
    submitMutation.mutate(validation.yaml);
  };

  const overlays = overlaysQuery.data?.overlays ?? [];
  const statusLog = overlaysQuery.data?.status_log ?? [];

  return (
    <div
      className="fixed inset-0 z-50 flex justify-end bg-black/45"
      role="presentation"
      onClick={(e) => {
        if (e.target === e.currentTarget) {
          onClose();
        }
      }}
    >
      <div
        role="dialog"
        aria-modal="true"
        aria-labelledby={titleId}
        className="flex h-full w-full max-w-xl flex-col border-l border-[var(--border-strong)] bg-[var(--bg-surface)] text-[var(--ink-primary)] shadow-[var(--shadow-sm)]"
      >
        <div className="flex items-start justify-between gap-3 border-b border-[var(--border-hairline)] px-5 py-4">
          <div className="min-w-0">
            <p className="font-mono-tabular text-[11px] uppercase tracking-[0.12em] text-[var(--ink-secondary)]">
              Author overlay · append-only
            </p>
            <h2 id={titleId} className="mt-1 font-[var(--font-serif)] text-xl font-medium">
              Authors: submit a fix
            </h2>
            <p className="mt-1 font-mono-tabular text-xs text-[var(--ink-secondary)] break-all">
              {verdict.claim_id}
            </p>
          </div>
          <Button
            ref={closeBtnRef}
            type="button"
            variant="ghost"
            size="icon"
            aria-label="Close author fix drawer"
            onClick={onClose}
          >
            <X className="h-4 w-4" aria-hidden="true" />
          </Button>
        </div>

        <div className="flex-1 overflow-y-auto px-5 py-4">
          {/* Earlier verdict always stays visible */}
          <div className="mb-5 rounded-[var(--radius-sm)] border border-[var(--border-hairline)] bg-[var(--bg-canvas)] p-3">
            <p className="mb-2 text-[11px] font-medium uppercase tracking-wider text-[var(--ink-secondary)]">
              Earlier verdict (preserved)
            </p>
            <VerdictBadge verdict={verdict.verdict} reasonCode={verdict.reason_code} compact />
          </div>

          <form onSubmit={handleSubmit} noValidate className="flex flex-col gap-4">
            {/* Extra flags */}
            <div className="flex flex-col gap-1">
              <label htmlFor={flagsId} className="text-xs font-medium text-[var(--ink-primary)]">
                Extra CLI flags
              </label>
              <input
                id={flagsId}
                type="text"
                value={extraFlagsText}
                onChange={(e) => setExtraFlagsText(e.target.value)}
                placeholder="--seed 42 --eval-batch-size 64"
                aria-invalid={Boolean(validation.errors.flags)}
                className="h-9 rounded-[var(--radius-sm)] border border-[var(--border-strong)] bg-[var(--bg-canvas)] px-3 font-mono-tabular text-xs text-[var(--ink-primary)] focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[var(--accent)]"
              />
              {validation.errors.flags && (
                <p
                  role="alert"
                  className="flex items-start gap-1.5 text-xs text-[var(--verdict-mismatch-fg)]"
                >
                  <AlertCircle className="mt-0.5 h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                  <span>{validation.errors.flags}</span>
                </p>
              )}
            </div>

            {/* Dependency pins */}
            <div className="flex flex-col gap-1">
              <label htmlFor={pinsId} className="text-xs font-medium text-[var(--ink-primary)]">
                Dependency pins <span className="font-normal text-[var(--ink-secondary)]">(one per line, name==version)</span>
              </label>
              <textarea
                id={pinsId}
                rows={2}
                value={depPinsText}
                onChange={(e) => setDepPinsText(e.target.value)}
                placeholder="timm==0.9.16"
                aria-invalid={Boolean(validation.errors.pins)}
                className="rounded-[var(--radius-sm)] border border-[var(--border-strong)] bg-[var(--bg-canvas)] px-3 py-2 font-mono-tabular text-xs text-[var(--ink-primary)] focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[var(--accent)]"
              />
              <p className="text-[11px] text-[var(--ink-secondary)]">
                Dependency pins and environment overrides are recorded only and are not applied
                during re-runs (frozen Claim contract).
              </p>
              {validation.errors.pins && (
                <p
                  role="alert"
                  className="flex items-start gap-1.5 text-xs text-[var(--verdict-mismatch-fg)]"
                >
                  <AlertCircle className="mt-0.5 h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                  <span>{validation.errors.pins}</span>
                </p>
              )}
            </div>

            {/* Environment variables */}
            <div className="flex flex-col gap-1">
              <label htmlFor={envId} className="text-xs font-medium text-[var(--ink-primary)]">
                Environment variables{" "}
                <span className="font-normal text-[var(--ink-secondary)]">(KEY=VALUE, one per line)</span>
              </label>
              <textarea
                id={envId}
                rows={2}
                value={envVarsText}
                onChange={(e) => setEnvVarsText(e.target.value)}
                placeholder="CUBLAS_WORKSPACE_CONFIG=:4096:8"
                aria-invalid={Boolean(validation.errors.env)}
                className="rounded-[var(--radius-sm)] border border-[var(--border-strong)] bg-[var(--bg-canvas)] px-3 py-2 font-mono-tabular text-xs text-[var(--ink-primary)] focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[var(--accent)]"
              />
              {validation.errors.env && (
                <p
                  role="alert"
                  className="flex items-start gap-1.5 text-xs text-[var(--verdict-mismatch-fg)]"
                >
                  <AlertCircle className="mt-0.5 h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                  <span>{validation.errors.env}</span>
                </p>
              )}
            </div>

            {/* Live command preview (plain escaped text) */}
            <div className="rounded-[var(--radius-sm)] border border-[var(--border-hairline)] bg-[var(--bg-canvas)] p-3">
              <p className="text-[11px] font-medium uppercase tracking-wider text-[var(--ink-secondary)]">
                Preview of what will run
              </p>
              <pre className="m-0 mt-1.5 overflow-x-auto whitespace-pre-wrap break-all font-mono-tabular text-xs text-[var(--ink-primary)]">
                <code>{validation.previewCommand}</code>
              </pre>
            </div>

            {submitError && (
              <p
                role="alert"
                className="rounded-[var(--radius-sm)] bg-[var(--verdict-mismatch-bg)] px-3 py-2 text-xs text-[var(--verdict-mismatch-fg)]"
              >
                {submitError}
              </p>
            )}

            {submitSuccess && (
              <p
                role="status"
                className="flex items-center gap-1.5 rounded-[var(--radius-sm)] bg-[var(--verdict-match-bg)] px-3 py-2 text-xs text-[var(--verdict-match-fg)]"
              >
                <CheckCircle2 className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                <span>{submitSuccess}</span>
              </p>
            )}

            <Button
              type="submit"
              disabled={!validation.valid || submitMutation.isPending}
              className="gap-2 self-start"
            >
              <Send className="h-3.5 w-3.5" aria-hidden="true" />
              {submitMutation.isPending ? "Submitting…" : "Submit fix for approval"}
            </Button>
          </form>

          {/* Submitted overlays pending approval */}
          {overlays.length > 0 && (
            <section aria-label="Submitted overlays" className="mt-6 border-t border-[var(--border-hairline)] pt-4">
              <h3 className="text-xs font-medium uppercase tracking-wider text-[var(--ink-secondary)]">
                Submitted overlays
              </h3>
              {decisionError && (
                <p
                  role="alert"
                  className="mt-2 rounded-[var(--radius-sm)] bg-[var(--verdict-mismatch-bg)] px-3 py-2 text-xs text-[var(--verdict-mismatch-fg)]"
                >
                  {decisionError}
                </p>
              )}
              <ul className="mt-2.5 flex flex-col gap-2">
                {overlays.map((ovl) => {
                  const awaiting =
                    ovl.state === "AWAITING_APPROVAL" || ovl.state === "PENDING_APPROVAL";
                  const yamlPreview =
                    ovl.raw_yaml ??
                    JSON.stringify(
                      {
                        claim_id: ovl.claim_id,
                        extra_flags: ovl.extra_flags,
                        dependency_pins: ovl.dep_pins,
                        env: ovl.env_vars,
                      },
                      null,
                      2,
                    );
                  return (
                    <li
                      key={ovl.overlay_id}
                      className="flex flex-col gap-2 rounded-[var(--radius-sm)] border border-[var(--border-hairline)] bg-[var(--bg-canvas)] p-3 text-xs"
                    >
                      <div className="flex flex-wrap items-center justify-between gap-2">
                        <span className="font-mono-tabular font-medium text-[var(--ink-primary)]">
                          {ovl.overlay_id}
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
                      <pre className="m-0 overflow-x-auto whitespace-pre-wrap break-all font-mono-tabular text-[11px] text-[var(--ink-secondary)]">
                        <code>{yamlPreview}</code>
                      </pre>
                      {awaiting && (
                        <div className="flex flex-wrap gap-2">
                          <Button
                            type="button"
                            variant="outline"
                            size="sm"
                            className="self-start text-xs"
                            disabled={
                              approveOverlayMutation.isPending || rejectOverlayMutation.isPending
                            }
                            onClick={() => approveOverlayMutation.mutate(ovl.overlay_id)}
                          >
                            {isDemoModeEnabled()
                              ? "Approve & queue re-run (demo)"
                              : "Approve & re-run"}
                          </Button>
                          <Button
                            type="button"
                            variant="ghost"
                            size="sm"
                            className="self-start text-xs"
                            disabled={
                              approveOverlayMutation.isPending || rejectOverlayMutation.isPending
                            }
                            onClick={() => rejectOverlayMutation.mutate(ovl.overlay_id)}
                          >
                            Reject
                          </Button>
                        </div>
                      )}
                    </li>
                  );
                })}
              </ul>
            </section>
          )}

          {/* Append-only status timeline */}
          <section
            aria-label="Append-only status timeline"
            className="mt-6 border-t border-[var(--border-hairline)] pt-4"
          >
            <h3 className="flex items-center gap-1.5 text-xs font-medium uppercase tracking-wider text-[var(--ink-secondary)]">
              <History className="h-3.5 w-3.5" aria-hidden="true" />
              Append-only status timeline
            </h3>
            <p className="mt-1 text-[11px] text-[var(--ink-secondary)]">
              Earlier verdicts stay permanently recorded. Demo mode stores this log in browser
              localStorage; the real API enforces it server-side.
            </p>
            <ol className="mt-3 flex flex-col gap-2">
              {statusLog.map((entry, idx) => (
                <li
                  key={`${entry.timestamp}-${idx}`}
                  data-testid="timeline-entry"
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
          </section>
        </div>
      </div>
    </div>
  );
}
