import { useState } from "react";
import {
  Check,
  ChevronDown,
  Copy,
  Download,
  Terminal,
  Wrench,
} from "lucide-react";
import type { Verdict } from "@/api/generated";
import { getApiBaseUrl } from "@/api/mode";
import { ToleranceNumberLine } from "@/components/ToleranceNumberLine";
import { VerdictBadge } from "@/components/VerdictBadge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import {
  buildIssueDraftMarkdown,
  buildLocalFallbackReportMarkdown,
  getLikelyCauses,
  LOCAL_REPORT_LABEL,
} from "./hypotheses";

export interface VerdictCardProps {
  jobId: string;
  verdict: Verdict;
  allVerdicts: Verdict[];
  onOpenAuthorFix: (verdict: Verdict) => void;
}

function triggerDownload(filename: string, content: string, mime = "text/markdown") {
  const blob = new Blob([content], { type: mime });
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = filename;
  a.click();
  URL.revokeObjectURL(url);
}

export function VerdictCard({
  jobId,
  verdict,
  allVerdicts,
  onOpenAuthorFix,
}: VerdictCardProps) {
  const [copiedDraft, setCopiedDraft] = useState(false);
  const [reportNotice, setReportNotice] = useState<string | null>(null);

  const likelyCauses = getLikelyCauses(verdict);
  const hasRuns = verdict.measured_runs.length > 0 && verdict.reported !== null && verdict.tolerance_applied !== null;
  const pctReported = verdict.reported !== null ? `${(verdict.reported * 100).toFixed(1)}%` : "—";
  const pctMeasured =
    verdict.measured_agg !== null ? `${(verdict.measured_agg * 100).toFixed(1)}%` : "—";
  const pctDelta =
    verdict.delta !== null
      ? `${verdict.delta >= 0 ? "+" : ""}${(verdict.delta * 100).toFixed(1)} pp`
      : "—";

  const handleCopyDraft = async () => {
    const draft = buildIssueDraftMarkdown(jobId, verdict);
    try {
      await navigator.clipboard.writeText(draft);
      setCopiedDraft(true);
      window.setTimeout(() => setCopiedDraft(false), 1800);
    } catch {
      // Clipboard may be unavailable in restricted contexts.
    }
  };

  const handleDownloadReport = async () => {
    setReportNotice(null);
    try {
      const res = await fetch(`${getApiBaseUrl()}/jobs/${jobId}/report?format=md`);
      if (res.ok) {
        const text = await res.text();
        triggerDownload(`mesh-report-${jobId}.md`, text, "text/markdown");
        setReportNotice("Downloaded server report.");
        return;
      }
    } catch {
      // Fall through to clearly labelled local draft.
    }
    const localDraft = buildLocalFallbackReportMarkdown(jobId, allVerdicts);
    triggerDownload(`mesh-local-draft-${jobId}.md`, localDraft, "text/markdown");
    setReportNotice(LOCAL_REPORT_LABEL);
  };

  return (
    <Card data-testid={`verdict-card-${verdict.claim_id}`}>
      <CardHeader className="flex flex-col gap-3 lg:flex-row lg:items-start lg:justify-between">
        <div className="min-w-0">
          <VerdictBadge verdict={verdict.verdict} reasonCode={verdict.reason_code} />
          <CardTitle className="mt-2 font-mono-tabular text-sm font-medium break-all text-[var(--ink-primary)]">
            {verdict.claim_id}
          </CardTitle>
        </div>

        <div className="grid shrink-0 grid-cols-3 gap-3 rounded-[var(--radius-sm)] border border-[var(--border-hairline)] bg-[var(--bg-canvas)] px-3.5 py-2 text-xs sm:gap-4">
          <div className="whitespace-nowrap">
            <p className="text-[10px] uppercase tracking-wider text-[var(--ink-secondary)]">
              Reported
            </p>
            <p className="font-mono-tabular font-medium text-[var(--ink-primary)]">{pctReported}</p>
          </div>
          <div className="whitespace-nowrap">
            <p className="text-[10px] uppercase tracking-wider text-[var(--ink-secondary)]">
              Measured
            </p>
            <p className="font-mono-tabular font-medium text-[var(--ink-primary)]">{pctMeasured}</p>
          </div>
          <div className="whitespace-nowrap">
            <p className="text-[10px] uppercase tracking-wider text-[var(--ink-secondary)]">
              Delta
            </p>
            <p className="font-mono-tabular font-medium text-[var(--ink-primary)]">{pctDelta}</p>
          </div>
        </div>
      </CardHeader>

      <CardContent className="flex flex-col gap-4">
        {hasRuns && (
          <ToleranceNumberLine
            label="Measured runs vs effective tolerance band"
            reported={verdict.reported!}
            measuredRuns={verdict.measured_runs}
            measuredAgg={verdict.measured_agg}
            tolerance={verdict.tolerance_applied!}
            verdict={verdict.verdict}
            unit="percent"
          />
        )}

        {/* Traceback for BUILD_FAILED — rendered strictly as plain escaped text */}
        {verdict.traceback && (
          <section
            aria-label="Build failure traceback"
            className="rounded-[var(--radius-sm)] border border-[var(--verdict-build-border)] bg-[var(--verdict-build-bg)] p-3"
          >
            <p className="mb-1.5 inline-flex items-center gap-1.5 text-xs font-medium text-[var(--verdict-build-fg)]">
              <Terminal className="h-3.5 w-3.5" aria-hidden="true" />
              Traceback
            </p>
            <pre className="m-0 overflow-x-auto whitespace-pre-wrap break-all font-mono-tabular text-xs text-[var(--verdict-build-fg)]">
              <code>{verdict.traceback}</code>
            </pre>
          </section>
        )}

        {/* Likely causes worded neutrally as hypotheses */}
        <section aria-label="Likely causes">
          <h3 className="text-xs font-medium uppercase tracking-wider text-[var(--ink-secondary)]">
            Likely causes (hypotheses)
          </h3>
          <ul className="mt-1.5 flex list-disc flex-col gap-1 pl-5 text-sm text-[var(--ink-primary)]">
            {likelyCauses.map((cause, idx) => (
              <li key={idx}>{cause}</li>
            ))}
          </ul>
        </section>

        {/* Collapsible "What we ran" panel */}
        <details className="group rounded-[var(--radius-sm)] border border-[var(--border-hairline)] bg-[var(--bg-canvas)] px-3.5 py-2.5">
          <summary className="flex cursor-pointer list-none items-center justify-between text-sm font-medium text-[var(--ink-primary)] focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[var(--accent)]">
            <span>What we ran</span>
            <ChevronDown
              className="h-4 w-4 text-[var(--ink-secondary)] transition-transform group-open:rotate-180"
              aria-hidden="true"
            />
          </summary>

          <div className="mt-3 flex flex-col gap-3 border-t border-[var(--border-hairline)] pt-3 text-xs">
            <div>
              <p className="mb-1 font-medium text-[var(--ink-secondary)]">Exact commands</p>
              {verdict.commands_run.length === 0 ? (
                <p className="text-[var(--ink-secondary)]">No commands were executed.</p>
              ) : (
                <pre className="m-0 overflow-x-auto rounded-[var(--radius-sm)] border border-[var(--border-hairline)] bg-[var(--bg-surface)] p-2.5 font-mono-tabular text-[11px] text-[var(--ink-primary)]">
                  <code>{verdict.commands_run.map((c) => c.join(" ")).join("\n")}</code>
                </pre>
              )}
            </div>

            <dl className="grid grid-cols-1 gap-2 sm:grid-cols-2">
              <div>
                <dt className="text-[var(--ink-secondary)]">Python</dt>
                <dd className="font-mono-tabular text-[var(--ink-primary)]">
                  {verdict.env.python}
                </dd>
              </div>
              <div>
                <dt className="text-[var(--ink-secondary)]">Seed</dt>
                <dd className="font-mono-tabular text-[var(--ink-primary)]">
                  {verdict.seed !== null ? String(verdict.seed) : "not set"}
                </dd>
              </div>
              <div>
                <dt className="text-[var(--ink-secondary)]">Commit SHA</dt>
                <dd className="font-mono-tabular break-all text-[var(--ink-primary)]">
                  {verdict.env.commit}
                </dd>
              </div>
              <div>
                <dt className="text-[var(--ink-secondary)]">Judge version</dt>
                <dd className="font-mono-tabular text-[var(--ink-primary)]">
                  {verdict.judge_version}
                </dd>
              </div>
              <div className="sm:col-span-2">
                <dt className="text-[var(--ink-secondary)]">Image digest</dt>
                <dd className="font-mono-tabular break-all text-[var(--ink-primary)]">
                  {verdict.env.image_digest}
                </dd>
              </div>
              {Object.keys(verdict.env.packages).length > 0 && (
                <div className="sm:col-span-2">
                  <dt className="text-[var(--ink-secondary)]">Pinned packages</dt>
                  <dd className="font-mono-tabular text-[var(--ink-primary)]">
                    {Object.entries(verdict.env.packages)
                      .map(([k, v]) => `${k}==${v}`)
                      .join(", ")}
                  </dd>
                </div>
              )}
            </dl>
          </div>
        </details>

        {/* Actions */}
        <div className="flex flex-wrap items-center gap-2 border-t border-[var(--border-hairline)] pt-3">
          <Button
            type="button"
            variant="outline"
            size="sm"
            onClick={() => void handleCopyDraft()}
            className="gap-1.5"
          >
            {copiedDraft ? (
              <>
                <Check className="h-3.5 w-3.5" aria-hidden="true" />
                Copied draft
              </>
            ) : (
              <>
                <Copy className="h-3.5 w-3.5" aria-hidden="true" />
                Copy issue draft
              </>
            )}
          </Button>

          <Button
            type="button"
            variant="outline"
            size="sm"
            onClick={() => void handleDownloadReport()}
            aria-describedby={`dl-note-${verdict.claim_id.replace(/[^a-zA-Z0-9_-]/g, "_")}`}
            className="gap-1.5"
          >
            <Download className="h-3.5 w-3.5" aria-hidden="true" />
            Download report
          </Button>

          <Button
            type="button"
            variant="default"
            size="sm"
            onClick={() => onOpenAuthorFix(verdict)}
            className="gap-1.5"
          >
            <Wrench className="h-3.5 w-3.5" aria-hidden="true" />
            Authors: submit a fix
          </Button>
        </div>

        <p
          id={`dl-note-${verdict.claim_id.replace(/[^a-zA-Z0-9_-]/g, "_")}`}
          className="text-[11px] text-[var(--ink-secondary)]"
        >
          {reportNotice ??
            `Issue drafts are never posted automatically. If no server report exists, downloads as: "${LOCAL_REPORT_LABEL}".`}
        </p>
      </CardContent>
    </Card>
  );
}
