import { CircleHelp, ShieldCheck, WifiOff } from "lucide-react";

export type SandboxMode = "offline" | "live_unknown" | "phase_a_allowlist" | "phase_b_offline";

export function SandboxStatusBar({ mode = "offline" }: { mode?: SandboxMode }) {
  const isAllowlist = mode === "phase_a_allowlist";
  const isLiveUnknown = mode === "live_unknown";
  const desktopLabel =
    mode === "phase_a_allowlist"
      ? "Phase A · Allowlist only"
      : mode === "phase_b_offline"
        ? "Phase B · Offline sandbox"
        : mode === "live_unknown"
          ? "Sandbox · Status not reported"
          : "Sandbox · Offline (Demo)";
  const mobileLabel =
    mode === "phase_a_allowlist"
      ? "Phase A"
      : mode === "phase_b_offline"
        ? "Phase B"
        : mode === "live_unknown"
          ? "Status unknown"
          : "Offline Demo";

  return (
    <span
      className="inline-flex shrink-0 items-center gap-1.5 whitespace-nowrap rounded-[var(--radius-pill)] border px-2.5 py-1 font-mono-tabular text-[11px] font-medium"
      style={{
        color: isAllowlist
          ? "var(--sandbox-allowlist-fg)"
          : isLiveUnknown
            ? "var(--ink-secondary)"
            : "var(--sandbox-offline-fg)",
        backgroundColor: isAllowlist
          ? "var(--sandbox-allowlist-bg)"
          : isLiveUnknown
            ? "var(--bg-subtle)"
            : "var(--sandbox-offline-bg)",
        borderColor: isAllowlist
          ? "var(--accent)"
          : isLiveUnknown
            ? "var(--border-hairline)"
            : "var(--verdict-match-border)",
      }}
      data-testid="sandbox-status"
    >
      {isAllowlist ? (
        <ShieldCheck className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
      ) : isLiveUnknown ? (
        <CircleHelp className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
      ) : (
        <WifiOff className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
      )}
      <span className="hidden sm:inline">{desktopLabel}</span>
      <span className="sm:hidden">{mobileLabel}</span>
    </span>
  );
}
