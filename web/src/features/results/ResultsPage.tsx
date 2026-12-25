import { useEffect, useState } from "react";
import { useParams } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import { ArrowLeftRight, CheckCircle2, CircleSlash, Terminal } from "lucide-react";
import { apiFetchJson } from "@/api/client";
import { isDemoModeEnabled } from "@/api/mode";
import type { Verdict, VerdictsFile } from "@/api/generated";
import { AddedDepsBanner } from "@/components/AddedDepsBanner";
import { BackendDownState } from "@/components/BackendDownState";
import { DataModeBanner } from "@/components/DataModeBanner";
import { RunnerProvenanceBanner } from "@/components/RunnerProvenanceBanner";
import { AuthorFixDrawer } from "@/features/rebuttal";
import { setBackendDownSimulated } from "@/mocks/handlers";
import { VerdictCard } from "./VerdictCard";

export function ResultsPage() {
  const { jobId = "demo-mismatch-002" } = useParams();
  const [refreshTick, setRefreshTick] = useState(0);
  const [drawerVerdict, setDrawerVerdict] = useState<Verdict | null>(null);

  useEffect(() => {
    const handler = () => setRefreshTick((n) => n + 1);
    window.addEventListener("mesh:demo-state-change", handler);
    return () => window.removeEventListener("mesh:demo-state-change", handler);
  }, []);

  const query = useQuery({
    queryKey: ["verdicts", jobId, refreshTick],
    queryFn: () =>
      apiFetchJson<
        VerdictsFile & {
          runner_kind?: string;
          install_missing_deps?: boolean;
          added_dependencies?: string[];
          added_versions?: Record<string, string>;
        }
      >(`/jobs/${jobId}/verdicts`),
    retry: false,
  });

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

  const verdicts = query.data?.verdicts ?? [];
  const counts = {
    MATCH_WITHIN_TOLERANCE: verdicts.filter((v) => v.verdict === "MATCH_WITHIN_TOLERANCE").length,
    MISMATCH: verdicts.filter((v) => v.verdict === "MISMATCH").length,
    BUILD_FAILED: verdicts.filter((v) => v.verdict === "BUILD_FAILED").length,
    UNVERIFIABLE_NO_ARTIFACTS: verdicts.filter((v) => v.verdict === "UNVERIFIABLE_NO_ARTIFACTS")
      .length,
  };

  const summaryItems = [
    {
      key: "MATCH_WITHIN_TOLERANCE",
      label: "Match within tolerance",
      count: counts.MATCH_WITHIN_TOLERANCE,
      icon: CheckCircle2,
      fg: "var(--verdict-match-fg)",
      bg: "var(--verdict-match-bg)",
      border: "var(--verdict-match-border)",
    },
    {
      key: "MISMATCH",
      label: "Mismatch",
      count: counts.MISMATCH,
      icon: ArrowLeftRight,
      fg: "var(--verdict-mismatch-fg)",
      bg: "var(--verdict-mismatch-bg)",
      border: "var(--verdict-mismatch-border)",
    },
    {
      key: "BUILD_FAILED",
      label: "Build failed",
      count: counts.BUILD_FAILED,
      icon: Terminal,
      fg: "var(--verdict-build-fg)",
      bg: "var(--verdict-build-bg)",
      border: "var(--verdict-build-border)",
    },
    {
      key: "UNVERIFIABLE_NO_ARTIFACTS",
      label: "Unverifiable",
      count: counts.UNVERIFIABLE_NO_ARTIFACTS,
      icon: CircleSlash,
      fg: "var(--verdict-unverifiable-fg)",
      bg: "var(--verdict-unverifiable-bg)",
      border: "var(--verdict-unverifiable-border)",
    },
  ];

  return (
    <div className="flex flex-col gap-5">
      <div>
        <h2 className="font-[var(--font-serif)] text-xl font-medium text-[var(--ink-primary)]">
          Deterministic verdicts
        </h2>
        <p className="mt-0.5 text-xs text-[var(--ink-secondary)]">
          Every verdict is decided by plain deterministic Python code — never an LLM.
        </p>
      </div>

      <DataModeBanner context="verdicts" />

      {!isDemoModeEnabled() && query.data && (
        <RunnerProvenanceBanner runnerKind={query.data.runner_kind} contextLabel="verdicts" />
      )}

      {query.data && (
        <AddedDepsBanner
          installMissingDeps={query.data.install_missing_deps}
          addedDependencies={query.data.added_dependencies}
          addedVersions={query.data.added_versions}
        />
      )}

      {/* Verdict count summary strip */}
      <section aria-label="Verdict summary counts" className="grid grid-cols-2 gap-2.5 lg:grid-cols-4">
        {summaryItems.map(({ key, label, count, icon: Icon, fg, bg, border }) => (
          <div
            key={key}
            className="flex items-center justify-between gap-2 rounded-[var(--radius-sm)] border px-3 py-2.5"
            style={{ color: fg, backgroundColor: bg, borderColor: border }}
          >
            <span className="inline-flex items-center gap-1.5 text-xs font-medium">
              <Icon className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
              {label}
            </span>
            <span className="font-mono-tabular text-sm font-semibold">{count}</span>
          </div>
        ))}
      </section>

      {query.isLoading ? (
        <p className="py-8 text-sm text-[var(--ink-secondary)]">Loading verdicts…</p>
      ) : verdicts.length === 0 ? (
        <p className="rounded-[var(--radius-md)] border border-[var(--border-hairline)] bg-[var(--bg-surface)] px-5 py-8 text-center text-sm text-[var(--ink-secondary)]">
          No verdicts recorded for this job yet.
        </p>
      ) : (
        <div className="flex flex-col gap-4">
          {verdicts.map((v) => (
            <VerdictCard
              key={v.claim_id}
              jobId={jobId}
              verdict={v}
              allVerdicts={verdicts}
              onOpenAuthorFix={(target) => setDrawerVerdict(target)}
            />
          ))}
        </div>
      )}

      <AuthorFixDrawer
        open={drawerVerdict !== null}
        onClose={() => setDrawerVerdict(null)}
        jobId={jobId}
        verdict={drawerVerdict}
      />
    </div>
  );
}
