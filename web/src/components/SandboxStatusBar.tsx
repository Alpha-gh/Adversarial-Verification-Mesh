import { ShieldCheck, WifiOff } from "lucide-react";

export type SandboxMode = "offline" | "phase_a_allowlist" | "phase_b_offline";

export function SandboxStatusBar({ mode = "offline" }: { mode?: SandboxMode }) {
  const isAllowlist = mode === "phase_a_allowlist";
  const desktopLabel =
    mode === "phase_a_allowlist"
      ? "Phase A · Allowlist only"
      : mode === "phase_b_offline"
        ? "Phase B · Offline sandbox"
        : "Sandbox · Offline (Demo)";
  const mobileLabel =
    mode === "phase_a_allowlist"
      ? "Phase A"
      : mode === "phase_b_offline"
        ? "Phase B"
        : "Offline Demo";

  return (
    <span
      className="inline-flex shrink-0 items-center gap-1.5 whitespace-nowrap rounded-[var(--radius-pill)] border px-2.5 py-1 font-mono-tabular text-[11px] font-medium"
      style={{
        color: isAllowlist ? "var(--sandbox-allowlist-fg)" : "var(--sandbox-offline-fg)",
        backgroundColor: isAllowlist
          ? "var(--sandbox-allowlist-bg)"
          : "var(--sandbox-offline-bg)",
        borderColor: isAllowlist
          ? "var(--accent)"
          : "var(--verdict-match-border)",
      }}
      data-testid="sandbox-status"
    >
      {isAllowlist ? (
        <ShieldCheck className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
      ) : (
        <WifiOff className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
      )}
      <span className="hidden sm:inline">{desktopLabel}</span>
      <span className="sm:hidden">{mobileLabel}</span>
    </span>
  );
}
