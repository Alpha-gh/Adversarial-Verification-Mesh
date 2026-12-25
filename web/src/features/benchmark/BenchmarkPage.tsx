import { useMemo, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { AlertCircle, FlaskConical, Info } from "lucide-react";
import { fetchBenchmark, type BenchmarkCaseView } from "@/api/benchmark";
import { ApiError } from "@/api/client";
import { BackendDownState } from "@/components/BackendDownState";
import { DataModeBanner } from "@/components/DataModeBanner";
import { VerdictBadge } from "@/components/VerdictBadge";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { VERDICT_META, VERDICT_ORDER, type VerdictKindValue } from "@/design/verdicts";

function formatMetric(value: number | string | null | undefined, suffix = ""): string {
  if (value === null || value === undefined || value === "n/a") {
    return "n/a";
  }
  if (typeof value === "number") {
    return `${(value * (suffix === "%" ? 100 : 1)).toFixed(suffix === "%" ? 1 : 2)}${suffix}`;
  }
  return value;
}

export function BenchmarkPage() {
  const [categoryFilter, setCategoryFilter] = useState<string>("all");
  const [verdictFilter, setVerdictFilter] = useState<VerdictKindValue | "all">("all");

  const query = useQuery({
    queryKey: ["benchmark"],
    queryFn: fetchBenchmark,
    retry: false,
  });

  const categories = useMemo(() => {
    const set = new Set<string>();
    for (const c of query.data?.cases ?? []) {
      set.add(c.category);
    }
    return Array.from(set).sort();
  }, [query.data?.cases]);

  const filteredCases = useMemo<BenchmarkCaseView[]>(() => {
    const rows = query.data?.cases ?? [];
    return rows.filter((c) => {
      if (categoryFilter !== "all" && c.category !== categoryFilter) {
        return false;
      }
      if (verdictFilter !== "all" && c.expected_verdict !== verdictFilter) {
        return false;
      }
      return true;
    });
  }, [query.data?.cases, categoryFilter, verdictFilter]);

  if (query.isLoading) {
    return (
      <div className="space-y-6" aria-busy="true" aria-live="polite">
        <header className="border-b border-[var(--border-hairline)] pb-4">
          <p className="font-mono-tabular text-[11px] font-medium uppercase tracking-[0.14em] text-[var(--ink-secondary)]">
            Evaluation · /benchmark
          </p>
          <h1 className="mt-1 font-[var(--font-serif)] text-2xl font-medium text-[var(--ink-primary)] sm:text-3xl">
            Seeded-error benchmark
          </h1>
          <p className="mt-2 text-sm text-[var(--ink-secondary)]">
            Loading benchmark fixture definitions…
          </p>
        </header>
        <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-4">
          {[0, 1, 2, 3].map((i) => (
            <div
              key={i}
              className="h-24 animate-pulse rounded-[var(--radius-md)] border border-[var(--border-hairline)] bg-[var(--bg-surface)]"
            />
          ))}
        </div>
      </div>
    );
  }

  if (query.isError) {
    const err = query.error;
    if (err instanceof ApiError && err.code === "BACKEND_DOWN") {
      return <BackendDownState onRetry={() => void query.refetch()} />;
    }
    return (
      <div className="space-y-4">
        <header className="border-b border-[var(--border-hairline)] pb-4">
          <p className="font-mono-tabular text-[11px] font-medium uppercase tracking-[0.14em] text-[var(--ink-secondary)]">
            Evaluation · /benchmark
          </p>
          <h1 className="mt-1 font-[var(--font-serif)] text-2xl font-medium text-[var(--ink-primary)] sm:text-3xl">
            Seeded-error benchmark
          </h1>
        </header>
        <div
          role="alert"
          className="flex items-start gap-3 rounded-[var(--radius-md)] border border-[var(--verdict-build-border)] bg-[var(--verdict-build-bg)] p-4 text-sm text-[var(--verdict-build-fg)]"
        >
          <AlertCircle className="mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />
          <div>
            <p className="font-medium">Benchmark data could not be loaded</p>
            <p className="mt-1 font-mono-tabular text-xs">
              {err instanceof ApiError && err.code ? `${err.code}: ` : ""}
              {err instanceof Error ? err.message : "Unknown error while reading benchmark fixtures."}
            </p>
          </div>
        </div>
      </div>
    );
  }

  const data = query.data!;
  const hasRun = data.metrics !== null;

  const metricCards = [
    {
      label: "True mismatch recall",
      code: "TMR",
      value: formatMetric(data.metrics?.true_mismatch_recall, "%"),
      target: "Target ≥ 80%",
    },
    {
      label: "False alarm rate",
      code: "FAR",
      value: formatMetric(data.metrics?.false_alarm_rate, "%"),
      target: "Target ≤ 5%",
    },
    {
      label: "Build recovery rate",
      code: "BRR",
      value: formatMetric(data.metrics?.build_recovery_rate, "%"),
      target: "Target ≥ 60%",
    },
    {
      label: "Mean cost & runtime",
      code: "COST / TIME",
      value: hasRun
        ? `${formatMetric(data.metrics?.mean_cost_usd, "$")} · ${formatMetric(data.metrics?.mean_runtime_s, "s")}`
        : "n/a",
      target: "Reported per run",
    },
  ];

  return (
    <div className="space-y-6">
      <header className="border-b border-[var(--border-hairline)] pb-4">
        <p className="font-mono-tabular text-[11px] font-medium uppercase tracking-[0.14em] text-[var(--ink-secondary)]">
          Evaluation · /benchmark
        </p>
        <h1 className="mt-1 font-[var(--font-serif)] text-2xl font-medium text-[var(--ink-primary)] sm:text-3xl">
          Seeded-error benchmark
        </h1>
        <p className="mt-2 max-w-2xl text-sm text-[var(--ink-secondary)]">
          Measures whether the deterministic judge catches seeded table discrepancies without raising
          false alarms on valid controls.
        </p>
      </header>

      <DataModeBanner context="benchmark results" />

      {!hasRun && (
        <div
          role="status"
          className="flex items-start gap-3 rounded-[var(--radius-md)] border border-[var(--border-strong)] bg-[var(--bg-surface)] p-4 text-sm text-[var(--ink-primary)]"
        >
          <Info className="mt-0.5 h-4 w-4 shrink-0 text-[var(--accent)]" aria-hidden="true" />
          <div className="space-y-1">
            <p className="font-medium">No benchmark run recorded yet</p>
            <p className="text-xs leading-relaxed text-[var(--ink-secondary)]">
              Headline metrics stay <span className="font-mono-tabular font-medium">n/a</span> until
              a harness run writes results to the API. The table below lists the committed golden
              fixture definitions awaiting execution.
            </p>
          </div>
        </div>
      )}

      <section aria-labelledby="benchmark-metrics-heading">
        <h2 id="benchmark-metrics-heading" className="sr-only">
          Headline benchmark metrics
        </h2>
        <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-4">
          {metricCards.map((card) => (
            <Card key={card.code}>
              <CardHeader className="pb-2">
                <p className="font-mono-tabular text-[11px] uppercase tracking-[0.12em] text-[var(--ink-secondary)]">
                  {card.code}
                </p>
                <CardTitle className="text-sm font-medium">{card.label}</CardTitle>
              </CardHeader>
              <CardContent className="space-y-1">
                <p className="font-mono-tabular text-2xl font-medium text-[var(--ink-primary)]">
                  {card.value}
                </p>
                <p className="text-xs text-[var(--ink-secondary)]">{card.target}</p>
              </CardContent>
            </Card>
          ))}
        </div>
      </section>

      <section aria-labelledby="confusion-matrix-heading">
        <Card>
          <CardHeader className="pb-3">
            <CardTitle id="confusion-matrix-heading" className="text-base font-medium">
              Confusion matrix
            </CardTitle>
            <p className="text-xs text-[var(--ink-secondary)]">
              Rows show expected verdicts; columns show judge verdicts using canonical contract
              names.
            </p>
          </CardHeader>
          <CardContent className="overflow-x-auto">
            <table className="w-full min-w-[640px] border-collapse text-left text-xs">
              <thead>
                <tr className="border-b border-[var(--border-hairline)]">
                  <th
                    scope="col"
                    className="py-2 pr-3 font-medium text-[var(--ink-secondary)]"
                  >
                    Expected ↓ / Actual →
                  </th>
                  {VERDICT_ORDER.map((col) => (
                    <th
                      key={col}
                      scope="col"
                      className="px-2 py-2 font-mono-tabular text-[11px] font-medium text-[var(--ink-secondary)]"
                    >
                      <span className="block">{VERDICT_META[col].shortLabel}</span>
                      <span className="block font-normal opacity-80">{col}</span>
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {VERDICT_ORDER.map((row) => (
                  <tr key={row} className="border-b border-[var(--border-hairline)] last:border-b-0">
                    <th
                      scope="row"
                      className="py-2.5 pr-3 font-mono-tabular text-[11px] font-medium text-[var(--ink-primary)]"
                    >
                      <span className="block font-sans text-xs">{VERDICT_META[row].shortLabel}</span>
                      <span className="block font-normal text-[var(--ink-secondary)]">{row}</span>
                    </th>
                    {VERDICT_ORDER.map((col) => {
                      const cell = data.confusion_matrix?.[row]?.[col];
                      return (
                        <td
                          key={col}
                          className="px-2 py-2.5 font-mono-tabular text-sm text-[var(--ink-secondary)]"
                        >
                          {cell !== undefined ? cell : "—"}
                        </td>
                      );
                    })}
                  </tr>
                ))}
              </tbody>
            </table>
          </CardContent>
        </Card>
      </section>

      <section aria-labelledby="benchmark-cases-heading" className="space-y-3">
        <div className="flex flex-col gap-3 sm:flex-row sm:items-end sm:justify-between">
          <div>
            <h2
              id="benchmark-cases-heading"
              className="flex items-center gap-2 font-[var(--font-serif)] text-lg font-medium text-[var(--ink-primary)]"
            >
              <FlaskConical className="h-4 w-4 text-[var(--ink-secondary)]" aria-hidden="true" />
              Per-case definitions
            </h2>
            <p className="text-xs text-[var(--ink-secondary)]">
              Loaded directly from committed golden fixtures in <code className="font-mono-tabular">fixtures/</code>.
            </p>
          </div>

          <div className="flex flex-wrap gap-3">
            <label className="flex flex-col gap-1 text-xs text-[var(--ink-secondary)]">
              Category
              <select
                value={categoryFilter}
                onChange={(e) => setCategoryFilter(e.target.value)}
                className="rounded-[var(--radius-sm)] border border-[var(--border-hairline)] bg-[var(--bg-canvas)] px-2.5 py-1.5 text-xs text-[var(--ink-primary)]"
              >
                <option value="all">All categories</option>
                {categories.map((cat) => (
                  <option key={cat} value={cat}>
                    {cat}
                  </option>
                ))}
              </select>
            </label>

            <label className="flex flex-col gap-1 text-xs text-[var(--ink-secondary)]">
              Expected verdict
              <select
                value={verdictFilter}
                onChange={(e) => setVerdictFilter(e.target.value as VerdictKindValue | "all")}
                className="rounded-[var(--radius-sm)] border border-[var(--border-hairline)] bg-[var(--bg-canvas)] px-2.5 py-1.5 text-xs text-[var(--ink-primary)]"
              >
                <option value="all">All verdicts</option>
                {VERDICT_ORDER.map((v) => (
                  <option key={v} value={v}>
                    {v}
                  </option>
                ))}
              </select>
            </label>
          </div>
        </div>

        <Card>
          <CardContent className="overflow-x-auto p-0">
            {filteredCases.length === 0 ? (
              <div className="p-6 text-center text-sm text-[var(--ink-secondary)]">
                No benchmark cases match the current filters.
              </div>
            ) : (
              <table className="w-full min-w-[720px] border-collapse text-left text-xs">
                <thead>
                  <tr className="border-b border-[var(--border-hairline)] bg-[var(--bg-subtle)]">
                    <th scope="col" className="px-4 py-2.5 font-medium text-[var(--ink-secondary)]">
                      Case ID
                    </th>
                    <th scope="col" className="px-3 py-2.5 font-medium text-[var(--ink-secondary)]">
                      Category
                    </th>
                    <th scope="col" className="px-3 py-2.5 font-medium text-[var(--ink-secondary)]">
                      Expected verdict
                    </th>
                    <th scope="col" className="px-3 py-2.5 font-medium text-[var(--ink-secondary)]">
                      Mutation
                    </th>
                    <th scope="col" className="px-4 py-2.5 font-medium text-[var(--ink-secondary)]">
                      Status
                    </th>
                  </tr>
                </thead>
                <tbody>
                  {filteredCases.map((c) => (
                    <tr
                      key={c.case_id}
                      className="border-b border-[var(--border-hairline)] last:border-b-0"
                    >
                      <td className="px-4 py-3 align-top">
                        <p className="font-mono-tabular font-medium text-[var(--ink-primary)]">
                          {c.case_id}
                        </p>
                        <p className="mt-1 max-w-xs text-[var(--ink-secondary)]">{c.description}</p>
                        <p className="mt-1 font-mono-tabular text-[11px] text-[var(--ink-muted)]">
                          {c.source_file}
                        </p>
                      </td>
                      <td className="px-3 py-3 align-top font-mono-tabular text-[var(--ink-primary)] whitespace-nowrap">
                        {c.category}
                      </td>
                      <td className="px-3 py-3 align-top whitespace-nowrap">
                        <VerdictBadge verdict={c.expected_verdict} compact />
                      </td>
                      <td className="px-3 py-3 align-top font-mono-tabular text-[var(--ink-secondary)]">
                        {c.mutation ?? "—"}
                      </td>
                      <td className="px-4 py-3 align-top whitespace-nowrap">
                        {c.status === "awaiting_run" ? (
                          <span className="inline-flex items-center rounded-[var(--radius-sm)] border border-[var(--border-hairline)] bg-[var(--bg-subtle)] px-2 py-0.5 text-[11px] font-medium text-[var(--ink-secondary)]">
                            Awaiting run
                          </span>
                        ) : (
                          <span className="font-mono-tabular text-[var(--ink-primary)]">
                            {c.actual_verdict ?? "—"}
                          </span>
                        )}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
          </CardContent>
        </Card>
      </section>
    </div>
  );
}
