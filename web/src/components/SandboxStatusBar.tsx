import { AlertTriangle, CircleHelp, FlaskConical, ShieldCheck, WifiOff } from "lucide-react";

export type SandboxMode =
  | "offline"
  | "live_unknown"
  | "stub_runner"
  | "sandbox_ready"
  | "sandbox_unavailable"
  | "phase_a_allowlist"
  | "phase_b_offline";

export function SandboxStatusBar({
  mode = "offline",
  detail,
}: {
  mode?: SandboxMode;
  detail?: string | null;
}) {
  const isAllowlist = mode === "phase_a_allowlist";
  const isSandboxReady = mode === "sandbox_ready";
  const isStub = mode === "stub_runner";
  const isUnavailable = mode === "sandbox_unavailable";
  const isLiveUnknown = mode === "live_unknown";

  const desktopLabel =
    mode === "phase_a_allowlist"
      ? "Phase A · Allowlist only"
      : mode === "phase_b_offline"
        ? "Phase B · Offline sandbox"
        : mode === "sandbox_ready"
          ? "Runner · Sandbox ready"
          : mode === "stub_runner"
            ? "Runner · Stub (not real)"
            : mode === "sandbox_unavailable"
              ? "Runner · Sandbox unavailable"
              : mode === "live_unknown"
                ? "Sandbox · Status not reported"
                : "Sandbox · Offline (Demo)";
  const mobileLabel =
    mode === "phase_a_allowlist"
      ? "Phase A"
      : mode === "phase_b_offline"
        ? "Phase B"
        : mode === "sandbox_ready"
          ? "Sandbox"
          : mode === "stub_runner"
            ? "Stub"
            : mode === "sandbox_unavailable"
              ? "Unavailable"
              : mode === "live_unknown"
                ? "Status unknown"
                : "Offline Demo";

  const color =
    isAllowlist
      ? "var(--sandbox-allowlist-fg)"
      : isStub || isUnavailable
        ? "var(--verdict-mismatch-fg)"
        : isLiveUnknown
          ? "var(--ink-secondary)"
          : "var(--sandbox-offline-fg)";
  const backgroundColor =
    isAllowlist
      ? "var(--sandbox-allowlist-bg)"
      : isStub || isUnavailable
        ? "var(--verdict-mismatch-bg)"
        : isLiveUnknown
          ? "var(--bg-subtle)"
          : "var(--sandbox-offline-bg)";
  const borderColor =
    isAllowlist
      ? "var(--accent)"
      : isStub || isUnavailable
        ? "var(--verdict-mismatch-border)"
        : isLiveUnknown
          ? "var(--border-hairline)"
          : "var(--verdict-match-border)";

  return (
    <span
      className="inline-flex shrink-0 items-center gap-1.5 whitespace-nowrap rounded-[var(--radius-pill)] border px-2.5 py-1 font-mono-tabular text-[11px] font-medium"
      style={{ color, backgroundColor, borderColor }}
      title={detail ?? undefined}
      data-testid="sandbox-status"
    >
      {isAllowlist || isSandboxReady ? (
        <ShieldCheck className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
      ) : isStub ? (
        <FlaskConical className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
      ) : isUnavailable ? (
        <AlertTriangle className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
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
