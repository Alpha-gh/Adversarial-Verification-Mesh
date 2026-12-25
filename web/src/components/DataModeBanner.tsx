import { FlaskConical, Radio } from "lucide-react";
import { getApiBaseUrl, isDemoModeEnabled } from "@/api/mode";

export function DataModeBanner({ context = "results" }: { context?: string }) {
  const demoMode = isDemoModeEnabled();

  if (demoMode) {
    return (
      <div
        role="note"
        data-testid="data-mode-banner"
        data-mode="demo"
        className="flex flex-wrap items-center gap-2 rounded-[var(--radius-sm)] border border-[var(--verdict-mismatch-border)] bg-[var(--verdict-mismatch-bg)] px-3.5 py-2 text-xs text-[var(--verdict-mismatch-fg)]"
      >
        <FlaskConical className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
        <span>
          <strong className="font-medium">Demo / Mock data:</strong> these {context} come from
          offline fixtures, not a real run.
        </span>
      </div>
    );
  }

  const baseUrl = getApiBaseUrl();
  return (
    <div
      role="note"
      data-testid="data-mode-banner"
      data-mode="live"
      className="flex flex-wrap items-center gap-2 rounded-[var(--radius-sm)] border border-[var(--border-hairline)] bg-[var(--bg-subtle)] px-3.5 py-2 text-xs text-[var(--ink-secondary)]"
    >
      <Radio className="h-3.5 w-3.5 shrink-0 text-[var(--accent)]" aria-hidden="true" />
      <span>
        <strong className="font-medium text-[var(--ink-primary)]">Live API mode:</strong>{" "}
        {context} loaded from{" "}
        <span className="font-mono-tabular text-[var(--ink-primary)]">
          {baseUrl || "same-origin /api"}
        </span>
        .
      </span>
    </div>
  );
}
