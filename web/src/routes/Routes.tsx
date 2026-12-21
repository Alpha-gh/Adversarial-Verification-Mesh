import { useEffect, useState } from "react";
import { Link, useParams } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import { apiFetchJson } from "@/api/client";
import type { ClaimsFile, VerdictsFile } from "@/api/generated";
import { BackendDownState } from "@/components/BackendDownState";
import { ToleranceNumberLine } from "@/components/ToleranceNumberLine";
import { VerdictBadge } from "@/components/VerdictBadge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { useTheme } from "@/design/theme";
import {
  getActiveStory,
  setActiveStory,
  setBackendDownSimulated,
} from "@/mocks/handlers";
import { ALL_DEMO_VERDICTS, DEMO_STORIES, type DemoStoryId } from "@/mocks/stories";

function PageHeader({
  title,
  eyebrow,
  description,
}: {
  title: string;
  eyebrow: string;
  description: string;
}) {
  return (
    <header className="mb-6 border-b border-[var(--border-hairline)] pb-4">
      <p className="font-mono-tabular text-[11px] font-medium uppercase tracking-[0.14em] text-[var(--ink-secondary)]">
        {eyebrow}
      </p>
      <h1 className="mt-1 font-[var(--font-serif)] text-2xl font-medium text-[var(--ink-primary)] sm:text-3xl">
        {title}
      </h1>
      <p className="mt-2 max-w-2xl text-sm text-[var(--ink-secondary)]">{description}</p>
    </header>
  );
}

/**
 * "/" sits OUTSIDE AppShell (no sidebar, no topbar) so Prompt 2 can mount the
 * full-screen Facet-style smoked-glass WebGL hero directly here.
 */
export function LandingPlaceholderRoute() {
  return (
    <main className="flex min-h-screen flex-col items-center justify-center bg-[#050507] px-6 text-center text-[#eae6df]">
      <p className="font-mono-tabular text-[11px] uppercase tracking-[0.2em] text-[#a0a9b5]">
        Landing Hero Placeholder (Prompt 2)
      </p>
      <h1 className="mt-3 font-[var(--font-serif)] text-4xl font-medium tracking-tight">
        Mesh
      </h1>
      <p className="mt-3 max-w-md text-sm text-[#adb6c2]">
        Deterministic claim-to-code reproducibility verification for public research papers.
      </p>
      <div className="mt-6 flex flex-wrap justify-center gap-3">
        <Button asChild>
          <Link to="/check">Check a paper</Link>
        </Button>
        <Button asChild variant="outline" className="border-[#687689] bg-[#161c23] text-[#eae6df] hover:bg-[#1e2630]">
          <Link to="/jobs/demo-mismatch-002/results">Inspect sample results</Link>
        </Button>
      </div>
    </main>
  );
}

export function SubmitRoute() {
  return (
    <div>
      <PageHeader
        eyebrow="Submit · /check"
        title="Check a paper"
        description="Placeholder for dual input: public arXiv URL/ID or uploaded PDF with explicit public confirmation and optional GitHub repository URL."
      />
      <div className="grid gap-4 md:grid-cols-2">
        <Card>
          <CardHeader>
            <CardTitle>arXiv URL or ID</CardTitle>
          </CardHeader>
          <CardContent className="text-sm text-[var(--ink-secondary)]">
            Accepts public <code className="font-mono-tabular">arxiv.org/abs/…</code>,{" "}
            <code className="font-mono-tabular">/pdf/…</code>, or bare IDs.
          </CardContent>
        </Card>
        <Card>
          <CardHeader>
            <CardTitle>Upload PDF</CardTitle>
          </CardHeader>
          <CardContent className="text-sm text-[var(--ink-secondary)]">
            Validates <code className="font-mono-tabular">%PDF</code> bytes, SHA-256, and text
            layer before any LLM call (schema v1.1).
          </CardContent>
        </Card>
      </div>
    </div>
  );
}

interface JobListRow {
  job_id: string;
  title: string;
  source_kind: string;
  state: string;
  story_id: DemoStoryId;
}

export function HistoryRoute() {
  const [refreshTick, setRefreshTick] = useState(0);

  useEffect(() => {
    const handler = () => setRefreshTick((n) => n + 1);
    window.addEventListener("mesh:demo-state-change", handler);
    return () => window.removeEventListener("mesh:demo-state-change", handler);
  }, []);

  const query = useQuery({
    queryKey: ["jobs", refreshTick],
    queryFn: () => apiFetchJson<{ jobs: JobListRow[] }>("/jobs"),
    retry: false,
  });

  if (query.isError) {
    return (
      <BackendDownState
        onRetry={() => void query.refetch()}
        onUseDemo={() => {
          setBackendDownSimulated(false);
          window.dispatchEvent(new CustomEvent("mesh:demo-state-change"));
        }}
      />
    );
  }

  return (
    <div>
      <PageHeader
        eyebrow="History · /jobs"
        title="Verification history"
        description="Seven scripted mock stories covering every verdict and PDF intake outcome."
      />
      <div className="overflow-x-auto rounded-[var(--radius-md)] border border-[var(--border-hairline)] bg-[var(--bg-surface)]">
        <table className="w-full min-w-[560px] border-collapse text-left text-sm">
          <thead>
            <tr className="border-b border-[var(--border-hairline)] bg-[var(--bg-subtle)] text-xs text-[var(--ink-secondary)]">
              <th className="px-4 py-2.5 font-medium">Job ID</th>
              <th className="px-4 py-2.5 font-medium">Story</th>
              <th className="px-4 py-2.5 font-medium">Source</th>
              <th className="px-4 py-2.5 font-medium">State</th>
              <th className="px-4 py-2.5 font-medium">Action</th>
            </tr>
          </thead>
          <tbody>
            {(query.data?.jobs ?? []).map((row) => (
              <tr
                key={row.job_id}
                className="border-b border-[var(--border-hairline)] last:border-b-0"
              >
                <td className="px-4 py-3 font-mono-tabular text-xs">{row.job_id}</td>
                <td className="px-4 py-3">{row.title}</td>
                <td className="px-4 py-3 font-mono-tabular text-xs text-[var(--ink-secondary)]">
                  {row.source_kind}
                </td>
                <td className="px-4 py-3 font-mono-tabular text-xs">{row.state}</td>
                <td className="px-4 py-3">
                  <Link
                    to={`/jobs/${row.job_id}/results`}
                    className="text-xs font-medium text-[var(--accent)] underline underline-offset-2"
                  >
                    Open results
                  </Link>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}

export function JobOverviewRoute() {
  const { jobId = "demo-mismatch-002" } = useParams();
  return (
    <div>
      <PageHeader
        eyebrow={`Job · ${jobId}`}
        title="Job overview"
        description="Placeholder overview for job lifecycle transitions, sandbox configuration, and pinned repository metadata."
      />
      <div className="flex flex-wrap gap-2">
        <Button asChild size="sm" variant="outline">
          <Link to={`/jobs/${jobId}/review`}>Review claims</Link>
        </Button>
        <Button asChild size="sm" variant="outline">
          <Link to={`/jobs/${jobId}/run`}>Run progress</Link>
        </Button>
        <Button asChild size="sm" variant="default">
          <Link to={`/jobs/${jobId}/results`}>View results</Link>
        </Button>
        <Button asChild size="sm" variant="outline">
          <Link to={`/jobs/${jobId}/report`}>Diff report</Link>
        </Button>
        <Button asChild size="sm" variant="outline">
          <Link to={`/jobs/${jobId}/overlays`}>Author replies</Link>
        </Button>
      </div>
    </div>
  );
}

export function ReviewRoute() {
  const { jobId = "demo-mismatch-002" } = useParams();
  const query = useQuery({
    queryKey: ["claims", jobId],
    queryFn: () => apiFetchJson<ClaimsFile>(`/jobs/${jobId}/claims`),
    retry: false,
  });

  if (query.isError) {
    return <BackendDownState onRetry={() => void query.refetch()} />;
  }

  return (
    <div>
      <PageHeader
        eyebrow={`Review · ${jobId}`}
        title="Review extracted claims"
        description="Inspect extracted table-cell references and approve opt-in sandbox execution."
      />
      <Card>
        <CardHeader>
          <CardTitle>{query.data?.paper.title ?? "Loading claims…"}</CardTitle>
        </CardHeader>
        <CardContent className="font-mono-tabular text-xs text-[var(--ink-secondary)]">
          Claims: {query.data?.claims.length ?? 0} · Skipped: {query.data?.skipped.length ?? 0} ·
          Schema v{query.data?.schema_version ?? "—"}
        </CardContent>
      </Card>
    </div>
  );
}

export function RunRoute() {
  const { jobId = "demo-mismatch-002" } = useParams();
  const query = useQuery({
    queryKey: ["events", jobId],
    queryFn: () =>
      apiFetchJson<{
        events: Array<{ seq: number; type: string; timestamp: string; payload: Record<string, unknown> }>;
      }>(`/jobs/${jobId}/events`),
    retry: false,
  });

  if (query.isError) {
    return <BackendDownState onRetry={() => void query.refetch()} />;
  }

  return (
    <div>
      <PageHeader
        eyebrow={`Run · ${jobId}`}
        title="Sandbox execution log"
        description="Phase A (allowlisted install) transitions into Phase B (completely offline evaluation)."
      />
      <div className="flex flex-col gap-2">
        {(query.data?.events ?? []).map((evt) => (
          <div
            key={evt.seq}
            className="flex flex-wrap items-center justify-between gap-2 rounded-[var(--radius-sm)] border border-[var(--border-hairline)] bg-[var(--bg-surface)] px-4 py-2.5 font-mono-tabular text-xs"
          >
            <span>
              #{evt.seq} <strong>{evt.type}</strong>
            </span>
            <span className="text-[var(--ink-secondary)]">{JSON.stringify(evt.payload)}</span>
          </div>
        ))}
      </div>
    </div>
  );
}

export function ResultsRoute() {
  const { jobId = "demo-mismatch-002" } = useParams();
  const [refreshTick, setRefreshTick] = useState(0);

  useEffect(() => {
    const handler = () => setRefreshTick((n) => n + 1);
    window.addEventListener("mesh:demo-state-change", handler);
    return () => window.removeEventListener("mesh:demo-state-change", handler);
  }, []);

  const query = useQuery({
    queryKey: ["verdicts", jobId, refreshTick],
    queryFn: () => apiFetchJson<VerdictsFile>(`/jobs/${jobId}/verdicts`),
    retry: false,
  });

  if (query.isError) {
    return (
      <BackendDownState
        onRetry={() => void query.refetch()}
        onUseDemo={() => {
          setBackendDownSimulated(false);
          window.dispatchEvent(new CustomEvent("mesh:demo-state-change"));
        }}
      />
    );
  }

  const mismatchSample = ALL_DEMO_VERDICTS.find((v) => v.verdict === "MISMATCH")!;
  const matchSample = ALL_DEMO_VERDICTS.find((v) => v.verdict === "MATCH_WITHIN_TOLERANCE")!;

  return (
    <div className="flex flex-col gap-6">
      <PageHeader
        eyebrow={`Results · ${jobId}`}
        title="Deterministic verdicts"
        description="Placeholder results view showcasing the four colour-blind-safe verdict badges and tolerance number line."
      />

      <Card>
        <CardHeader>
          <CardTitle>All four verdict states</CardTitle>
        </CardHeader>
        <CardContent className="flex flex-wrap gap-2.5">
          {ALL_DEMO_VERDICTS.map((v) => (
            <VerdictBadge key={v.claim_id} verdict={v.verdict} reasonCode={v.reason_code} />
          ))}
        </CardContent>
      </Card>

      <div className="grid gap-4 lg:grid-cols-2">
        <Card>
          <CardHeader>
            <div className="flex flex-wrap items-center justify-between gap-2">
              <CardTitle>Table 2 · Row 3 · ResNet-20</CardTitle>
              <VerdictBadge
                verdict={mismatchSample.verdict}
                reasonCode={mismatchSample.reason_code}
                compact
              />
            </div>
          </CardHeader>
          <CardContent>
            {mismatchSample.reported !== null && mismatchSample.tolerance_applied && (
              <ToleranceNumberLine
                label="CIFAR-10 Acc (%)"
                reported={mismatchSample.reported}
                measuredRuns={mismatchSample.measured_runs}
                measuredAgg={mismatchSample.measured_agg}
                tolerance={mismatchSample.tolerance_applied}
                verdict={mismatchSample.verdict}
                unit="percent"
              />
            )}
          </CardContent>
        </Card>

        <Card>
          <CardHeader>
            <div className="flex flex-wrap items-center justify-between gap-2">
              <CardTitle>Table 2 · Row 1 · Baseline</CardTitle>
              <VerdictBadge
                verdict={matchSample.verdict}
                reasonCode={matchSample.reason_code}
                compact
              />
            </div>
          </CardHeader>
          <CardContent>
            {matchSample.reported !== null && matchSample.tolerance_applied && (
              <ToleranceNumberLine
                label="CIFAR-10 Acc (%)"
                reported={matchSample.reported}
                measuredRuns={matchSample.measured_runs}
                measuredAgg={matchSample.measured_agg}
                tolerance={matchSample.tolerance_applied}
                verdict={matchSample.verdict}
                unit="percent"
              />
            )}
          </CardContent>
        </Card>
      </div>
    </div>
  );
}

export function ClaimDetailRoute() {
  const { jobId = "demo-mismatch-002", claimId = "claim" } = useParams();
  return (
    <div>
      <PageHeader
        eyebrow={`Claim Detail · ${jobId}`}
        title={claimId}
        description="Placeholder for single-claim argv, logs, environment snapshot, seed, and signed delta inspection."
      />
    </div>
  );
}

export function ReportRoute() {
  const { jobId = "demo-mismatch-002" } = useParams();
  return (
    <div>
      <PageHeader
        eyebrow={`Diff Report · ${jobId}`}
        title="Reproducibility Diff"
        description="Placeholder for constructive Markdown/HTML draft report rendered by Stage 3."
      />
    </div>
  );
}

export function OverlaysRoute() {
  const { jobId = "demo-mismatch-002" } = useParams();
  return (
    <div>
      <PageHeader
        eyebrow={`Rebuttal · ${jobId}`}
        title="Author overlays"
        description="Placeholder for YAML overlay submission, maintainer approval, and re-verification status."
      />
    </div>
  );
}

export function BenchmarkRoute() {
  return (
    <div>
      <PageHeader
        eyebrow="Evaluation · /benchmark"
        title="Seeded-error benchmark"
        description="Placeholder for Stage 2 harness accuracy metrics (TMR, FAR, BRR, mean cost, mean runtime)."
      />
    </div>
  );
}

export function MethodologyRoute() {
  return (
    <div>
      <PageHeader
        eyebrow="Method · /methodology"
        title="How Mesh verifies claims"
        description="Plain deterministic Python judges every run inside a two-phase rootless Docker sandbox. No LLM decides a verdict."
      />
    </div>
  );
}

export function SettingsRoute() {
  const { theme, setTheme } = useTheme();
  const [story, setStory] = useState<DemoStoryId>(() => getActiveStory());

  const handleStoryChange = (next: DemoStoryId) => {
    setActiveStory(next);
    setStory(next);
    window.dispatchEvent(new CustomEvent("mesh:demo-state-change"));
  };

  return (
    <div className="flex max-w-2xl flex-col gap-6">
      <PageHeader
        eyebrow="Demo Controls · /settings"
        title="Demo story & theme"
        description="Minimal offline controls for switching the active MSW story and light/dark theme."
      />
      <Card>
        <CardHeader>
          <CardTitle>Theme</CardTitle>
        </CardHeader>
        <CardContent className="flex gap-2">
          <Button
            size="sm"
            variant={theme === "light" ? "default" : "outline"}
            onClick={() => setTheme("light")}
          >
            Light (Warm Paper)
          </Button>
          <Button
            size="sm"
            variant={theme === "dark" ? "default" : "outline"}
            onClick={() => setTheme("dark")}
          >
            Dark (Deep Ink)
          </Button>
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <CardTitle>Active MSW story</CardTitle>
        </CardHeader>
        <CardContent className="flex flex-col gap-2">
          {DEMO_STORIES.map((s) => (
            <button
              key={s.id}
              type="button"
              onClick={() => handleStoryChange(s.id)}
              className={`flex flex-col rounded-[var(--radius-sm)] border px-3 py-2 text-left text-sm cursor-pointer ${
                story === s.id
                  ? "border-[var(--accent)] bg-[var(--accent-subtle)]"
                  : "border-[var(--border-hairline)] bg-[var(--bg-canvas)] hover:border-[var(--border-strong)]"
              }`}
            >
              <span className="font-medium text-[var(--ink-primary)]">{s.label}</span>
              <span className="text-xs text-[var(--ink-secondary)]">{s.description}</span>
            </button>
          ))}
        </CardContent>
      </Card>
    </div>
  );
}

export function NotFoundRoute() {
  return (
    <div className="mx-auto max-w-md py-16 text-center">
      <p className="font-mono-tabular text-xs uppercase tracking-widest text-[var(--ink-secondary)]">
        404
      </p>
      <h1 className="mt-2 font-[var(--font-serif)] text-2xl font-medium">Page not found</h1>
      <p className="mt-2 text-sm text-[var(--ink-secondary)]">
        This route does not exist in the Mesh web workspace.
      </p>
      <Button asChild size="sm" className="mt-5">
        <Link to="/jobs">Go to history</Link>
      </Button>
    </div>
  );
}
