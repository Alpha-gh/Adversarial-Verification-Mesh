import { useQuery } from "@tanstack/react-query";
import { FileCode2, ShieldAlert } from "lucide-react";
import { apiFetchJson } from "@/api/client";
import type { RepoFilePreviewResponse } from "@/api/jobs";

export function extractEntryScriptPath(argv: string[]): string {
  for (let i = 0; i < argv.length; i++) {
    const token = argv[i];
    if (!token) {
      continue;
    }
    if (i === 0 && (token === "python" || token === "python3" || token.endsWith("/python"))) {
      continue;
    }
    if (token === "-m") {
      return argv[i + 1] ?? "module";
    }
    if (!token.startsWith("-")) {
      return token;
    }
  }
  return argv[0] ?? "eval.py";
}

export function RepoFilePreview({ jobId, argv }: { jobId: string; argv: string[] }) {
  const scriptPath = extractEntryScriptPath(argv);
  const query = useQuery({
    queryKey: ["repo-file", jobId, scriptPath],
    queryFn: () =>
      apiFetchJson<RepoFilePreviewResponse>(
        `/jobs/${jobId}/repo/file?path=${encodeURIComponent(scriptPath)}`,
      ),
    retry: false,
  });

  return (
    <div className="flex flex-col gap-2">
      <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
        <span className="inline-flex items-center gap-1.5 font-medium text-[var(--ink-primary)]">
          <FileCode2 className="h-3.5 w-3.5 text-[var(--accent)]" aria-hidden="true" />
          Repo file · <code className="font-mono-tabular">{scriptPath}</code>
        </span>
        <span className="inline-flex items-center gap-1 font-mono-tabular text-[11px] text-[var(--ink-secondary)]">
          <ShieldAlert className="h-3 w-3" aria-hidden="true" />
          Read-only untrusted preview
        </span>
      </div>

      {query.isLoading ? (
        <p className="rounded-[var(--radius-sm)] border border-[var(--border-hairline)] bg-[var(--bg-canvas)] px-3 py-4 text-xs text-[var(--ink-secondary)]">
          Loading repository file…
        </p>
      ) : query.isError || !query.data ? (
        <p className="rounded-[var(--radius-sm)] border border-[var(--border-hairline)] bg-[var(--bg-canvas)] px-3 py-4 text-xs text-[var(--ink-secondary)]">
          Repository file preview unavailable.
        </p>
      ) : (
        <div className="overflow-auto rounded-[var(--radius-sm)] border border-[var(--border-hairline)] bg-[var(--bg-canvas)]">
          <div className="flex items-center justify-between border-b border-[var(--border-hairline)] bg-[var(--bg-subtle)] px-3 py-1.5 font-mono-tabular text-[10px] text-[var(--ink-secondary)]">
            <span>{query.data.path}</span>
            <span>@{query.data.commit.slice(0, 8)}</span>
          </div>
          <pre className="m-0 overflow-x-auto p-3 font-mono-tabular text-[11px] leading-relaxed text-[var(--ink-primary)]">
            <code>{query.data.content}</code>
          </pre>
        </div>
      )}
    </div>
  );
}
