import { ArrowLeftRight, CheckCircle2, CircleSlash, Terminal } from "lucide-react";
import type { Verdict } from "@/api/generated";
import { VERDICT_META, type VerdictKindValue } from "@/design/verdicts";
import { cn } from "@/lib/utils";

export interface VerdictBadgeProps {
  verdict: VerdictKindValue;
  reasonCode?: Verdict["reason_code"];
  compact?: boolean;
  className?: string;
}

function VerdictIcon({ verdict }: { verdict: VerdictKindValue }) {
  const iconProps = { className: "h-3.5 w-3.5 shrink-0", "aria-hidden": true as const };
  switch (verdict) {
    case "MATCH_WITHIN_TOLERANCE":
      return <CheckCircle2 {...iconProps} />;
    case "MISMATCH":
      return <ArrowLeftRight {...iconProps} />;
    case "BUILD_FAILED":
      return <Terminal {...iconProps} />;
    case "UNVERIFIABLE_NO_ARTIFACTS":
      return <CircleSlash {...iconProps} />;
  }
}

export function VerdictBadge({
  verdict,
  reasonCode,
  compact = false,
  className,
}: VerdictBadgeProps) {
  const meta = VERDICT_META[verdict];
  const secondaryText = reasonCode ? `${meta.code} · ${reasonCode}` : meta.code;

  return (
    <span
      className={cn(
        "inline-flex items-center gap-2 rounded-[var(--radius-sm)] border px-2.5 py-1 text-xs leading-tight",
        className,
      )}
      style={{
        color: meta.fgVar,
        backgroundColor: meta.bgVar,
        borderColor: meta.borderVar,
      }}
      data-verdict={verdict}
    >
      <VerdictIcon verdict={verdict} />
      <span className="flex flex-wrap items-baseline gap-x-2 gap-y-0.5">
        <span className="font-medium">{compact ? meta.shortLabel : meta.label}</span>
        <span className="font-mono-tabular text-[11px]">{secondaryText}</span>
      </span>
    </span>
  );
}
