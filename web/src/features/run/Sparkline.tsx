export interface SparklineProps {
  label: string;
  values: number[];
  unit: string;
  maxHint?: number;
}

export function Sparkline({ label, values, unit, maxHint }: SparklineProps) {
  const width = 180;
  const height = 42;
  const pad = 4;

  const validValues = values.filter((v) => typeof v === "number" && Number.isFinite(v));
  if (validValues.length === 0) {
    return (
      <div
        role="group"
        aria-label={`${label}: not recorded for this run`}
        className="flex flex-col justify-between gap-1 rounded-[var(--radius-sm)] border border-[var(--border-hairline)] bg-[var(--bg-canvas)] px-3 py-2.5 text-xs"
      >
        <span className="font-medium text-[var(--ink-secondary)]">{label}</span>
        <span className="font-mono-tabular text-[var(--ink-secondary)]">
          not recorded for this run
        </span>
      </div>
    );
  }

  const latest = validValues[validValues.length - 1]!;
  const peak = Math.max(...validValues);
  const maxVal = Math.max(maxHint ?? 0, peak, 1);

  const points = validValues
    .map((v, idx) => {
      const x =
        validValues.length === 1
          ? width / 2
          : pad + (idx / (validValues.length - 1)) * (width - pad * 2);
      const y = height - pad - (Math.max(0, v) / maxVal) * (height - pad * 2);
      return `${x.toFixed(1)},${y.toFixed(1)}`;
    })
    .join(" ");

  const ariaLabel = `${label}: latest ${latest.toFixed(1)} ${unit}, peak ${peak.toFixed(1)} ${unit} across ${validValues.length} sample(s).`;

  return (
    <div className="flex flex-col gap-1 rounded-[var(--radius-sm)] border border-[var(--border-hairline)] bg-[var(--bg-canvas)] p-2.5">
      <div className="flex items-center justify-between gap-2 text-xs">
        <span className="font-medium text-[var(--ink-secondary)]">{label}</span>
        <span className="font-mono-tabular text-[var(--ink-primary)]">
          {latest.toFixed(1)} {unit}
          <span className="ml-1.5 text-[10px] text-[var(--ink-secondary)]">
            peak {peak.toFixed(1)}
          </span>
        </span>
      </div>
      <svg
        viewBox={`0 0 ${width} ${height}`}
        className="h-[42px] w-full"
        role="img"
        aria-label={ariaLabel}
      >
        <line
          x1={pad}
          y1={height - pad}
          x2={width - pad}
          y2={height - pad}
          stroke="var(--border-hairline)"
          strokeWidth={1}
        />
        {validValues.length > 1 ? (
          <polyline
            fill="none"
            stroke="var(--accent)"
            strokeWidth={1.75}
            strokeLinejoin="round"
            strokeLinecap="round"
            points={points}
          />
        ) : validValues.length === 1 ? (
          <circle
            cx={width / 2}
            cy={height - pad - (Math.max(0, latest) / maxVal) * (height - pad * 2)}
            r={3}
            fill="var(--accent)"
          />
        ) : null}
      </svg>
    </div>
  );
}
