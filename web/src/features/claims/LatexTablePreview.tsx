import { useQuery } from "@tanstack/react-query";
import { MapPin, Table2 } from "lucide-react";
import { apiFetchJson } from "@/api/client";
import type { SourceTablesResponse } from "@/api/jobs";
import { cn } from "@/lib/utils";

export function LatexTablePreview({
  jobId,
  claimId,
  tableLabel,
}: {
  jobId: string;
  claimId: string;
  tableLabel: string;
}) {
  const query = useQuery({
    queryKey: ["source-tables", jobId],
    queryFn: () => apiFetchJson<SourceTablesResponse>(`/jobs/${jobId}/source/tables`),
    retry: false,
  });

  const table =
    query.data?.tables.find((t) => t.cells.some((c) => c.claim_id === claimId)) ??
    query.data?.tables[0];

  return (
    <div className="flex flex-col gap-2">
      <div className="flex items-center gap-1.5 text-xs font-medium text-[var(--ink-primary)]">
        <Table2 className="h-3.5 w-3.5 text-[var(--accent)]" aria-hidden="true" />
        <span>Parsed LaTeX table · {table?.label ?? tableLabel}</span>
      </div>

      {query.isLoading ? (
        <p className="rounded-[var(--radius-sm)] border border-[var(--border-hairline)] bg-[var(--bg-canvas)] px-3 py-4 text-xs text-[var(--ink-secondary)]">
          Loading parsed table grid…
        </p>
      ) : query.isError || !table ? (
        <p className="rounded-[var(--radius-sm)] border border-[var(--border-hairline)] bg-[var(--bg-canvas)] px-3 py-4 text-xs text-[var(--ink-secondary)]">
          Parsed LaTeX grid unavailable for this claim.
        </p>
      ) : (
        <div className="overflow-x-auto rounded-[var(--radius-sm)] border border-[var(--border-hairline)] bg-[var(--bg-canvas)] p-3">
          <p className="mb-2 text-xs text-[var(--ink-secondary)]">{table.caption}</p>
          <table className="w-full border-collapse text-left text-xs">
            <thead>
              <tr className="border-b border-[var(--border-hairline)] bg-[var(--bg-subtle)]">
                {table.column_headers.map((col, ci) => (
                  <th key={ci} scope="col" className="px-3 py-2 font-medium text-[var(--ink-secondary)]">
                    {col}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {table.row_headers.map((rowLabel, ri) => (
                <tr key={ri} className="border-b border-[var(--border-hairline)] last:border-b-0">
                  {table.column_headers.map((_, ci) => {
                    const cell = table.cells.find((c) => c.row === ri && c.col === ci);
                    const isTarget = cell?.claim_id === claimId;
                    return (
                      <td
                        key={ci}
                        data-testid={isTarget ? "latex-cell-highlight" : undefined}
                        aria-label={isTarget ? `Highlighted claim cell: ${cell?.text}` : undefined}
                        className={cn(
                          "px-3 py-2 font-mono-tabular",
                          cell?.is_bold ? "font-semibold" : "font-normal",
                          isTarget
                            ? "border-2 border-[var(--accent)] bg-[var(--accent-subtle)] text-[var(--ink-primary)]"
                            : "text-[var(--ink-primary)]",
                        )}
                      >
                        <span className="inline-flex items-center gap-1.5">
                          {isTarget && (
                            <MapPin className="h-3 w-3 shrink-0 text-[var(--accent)]" aria-hidden="true" />
                          )}
                          <span>{cell?.text ?? (ci === 0 ? rowLabel : "—")}</span>
                        </span>
                      </td>
                    );
                  })}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}
