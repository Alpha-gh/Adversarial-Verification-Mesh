import type { Tolerance, Verdict } from "@/api/generated";
import { VERDICT_META } from "@/design/verdicts";
import { formatPercent, formatSignedDeltaPp, formatUnitValue } from "@/lib/format";

export interface ToleranceNumberLineProps {
  reported: number;
  measuredRuns: number[];
  measuredAgg: number | null;
  tolerance: Tolerance;
  verdict: Verdict["verdict"];
  unit?: "percent" | "unit";
  label?: string;
}

export function ToleranceNumberLine({
  reported,
  measuredRuns,
  measuredAgg,
  tolerance,
  verdict,
  unit = "percent",
  label = "Tolerance band comparison",
}: ToleranceNumberLineProps) {
  const halfBand =
    tolerance.mode === "abs" ? tolerance.value : Math.abs(reported) * tolerance.value;
  const bandLow = reported - halfBand;
  const bandHigh = reported + halfBand;

  const allPoints = [reported, bandLow, bandHigh, ...measuredRuns];
  if (measuredAgg !== null) {
    allPoints.push(measuredAgg);
  }
  const rawMin = Math.min(...allPoints);
  const rawMax = Math.max(...allPoints);
  const span = Math.max(rawMax - rawMin, halfBand * 4, 0.01);
  const pad = span * 0.24;
  const domainMin = rawMin - pad;
  const domainMax = rawMax + pad;

  const width = 520;
  const trackLeft = 24;
  const trackRight = width - 24;
  const trackY = 44;

  const toX = (val: number) =>
    trackLeft + ((val - domainMin) / (domainMax - domainMin)) * (trackRight - trackLeft);

  const fmt = (val: number) =>
    unit === "percent" ? formatPercent(val, 1) : formatUnitValue(val, 3);
  const fmtRaw = (val: number) => formatUnitValue(val, 3);

  const delta = measuredAgg !== null ? measuredAgg - reported : null;
  const deltaDisplay =
    delta !== null
      ? unit === "percent"
        ? formatSignedDeltaPp(delta, 1)
        : `${delta >= 0 ? "+" : ""}${delta.toFixed(3)}`
      : "—";

  const meta = VERDICT_META[verdict];
  const ariaSummary = `${label}: reported ${fmt(reported)} (${fmtRaw(reported)}), tolerance band ${fmt(bandLow)} to ${fmt(bandHigh)}, ${measuredRuns.length} measured run(s)${measuredAgg !== null ? `, aggregate ${fmt(measuredAgg)} (${fmtRaw(measuredAgg)}), delta ${deltaDisplay}` : ""}.`;

  return (
    <figure
      className="flex flex-col gap-2 rounded-[var(--radius-sm)] border border-[var(--border-hairline)] bg-[var(--bg-canvas)] p-3"
      aria-label={ariaSummary}
    >
      <div className="flex flex-wrap items-baseline justify-between gap-2 text-xs">
        <span className="font-medium text-[var(--ink-primary)]">{label}</span>
        <span className="font-mono-tabular flex flex-wrap gap-x-3 gap-y-0.5 text-[var(--ink-secondary)]">
          <span title={`Normalized 0–1 value: ${fmtRaw(reported)}`}>
            Reported <strong className="text-[var(--ink-primary)]">{fmt(reported)}</strong>
          </span>
          {measuredAgg !== null && (
            <span title={`Normalized 0–1 value: ${fmtRaw(measuredAgg)}`}>
              Measured <strong className="text-[var(--ink-primary)]">{fmt(measuredAgg)}</strong>
            </span>
          )}
          <span title={delta !== null ? `Normalized delta: ${delta >= 0 ? "+" : ""}${fmtRaw(delta)}` : undefined}>
            Δ <strong style={{ color: meta.fgVar }}>{deltaDisplay}</strong>
          </span>
        </span>
      </div>

      <svg
        viewBox={`0 0 ${width} 76`}
        className="h-[76px] w-full overflow-visible"
        role="img"
        aria-label={ariaSummary}
      >
        {/* Base axis */}
        <line
          x1={trackLeft}
          y1={trackY}
          x2={trackRight}
          y2={trackY}
          stroke="var(--border-strong)"
          strokeWidth={1.5}
        />

        {/* Tolerance band */}
        <rect
          x={toX(bandLow)}
          y={trackY - 12}
          width={Math.max(4, toX(bandHigh) - toX(bandLow))}
          height={24}
          rx={3}
          fill="var(--accent-subtle)"
          stroke="var(--accent)"
          strokeWidth={1.25}
        >
          <title>
            {`Effective band: ${fmt(bandLow)}–${fmt(bandHigh)} (${fmtRaw(bandLow)}–${fmtRaw(bandHigh)})`}
          </title>
        </rect>

        {/* Reported marker (vertical pin) */}
        <line
          x1={toX(reported)}
          y1={trackY - 18}
          x2={toX(reported)}
          y2={trackY + 18}
          stroke="var(--ink-primary)"
          strokeWidth={2}
        >
          <title>{`Reported: ${fmt(reported)} (${fmtRaw(reported)})`}</title>
        </line>
        <text
          x={toX(reported)}
          y={16}
          textAnchor="middle"
          fill="var(--ink-primary)"
          fontSize={11}
          fontFamily="var(--font-mono)"
        >
          {fmt(reported)}
        </text>

        {/* Every individual measured run */}
        {measuredRuns.map((runVal, idx) => (
          <circle
            key={`${idx}-${runVal}`}
            cx={toX(runVal)}
            cy={trackY}
            r={4.5}
            fill="var(--bg-surface)"
            stroke={meta.fgVar}
            strokeWidth={2}
          >
            <title>
              {`Run ${idx + 1}: ${fmt(runVal)} (normalized ${fmtRaw(runVal)})`}
            </title>
          </circle>
        ))}

        {/* Aggregate marker (filled diamond) */}
        {measuredAgg !== null && (
          <g transform={`translate(${toX(measuredAgg)}, ${trackY})`}>
            <polygon
              points="0,-8 8,0 0,8 -8,0"
              fill={meta.fgVar}
              stroke="var(--bg-surface)"
              strokeWidth={1.5}
            >
              <title>
                {`Aggregate: ${fmt(measuredAgg)} (normalized ${fmtRaw(measuredAgg)})`}
              </title>
            </polygon>
            <text
              y={24}
              textAnchor="middle"
              fill={meta.fgVar}
              fontSize={11}
              fontWeight={500}
              fontFamily="var(--font-mono)"
            >
              {fmt(measuredAgg)}
            </text>
          </g>
        )}

        {/* Domain edge labels */}
        <text
          x={trackLeft}
          y={trackY + 24}
          textAnchor="start"
          fill="var(--ink-secondary)"
          fontSize={10}
          fontFamily="var(--font-mono)"
        >
          {fmt(domainMin)}
        </text>
        <text
          x={trackRight}
          y={trackY + 24}
          textAnchor="end"
          fill="var(--ink-secondary)"
          fontSize={10}
          fontFamily="var(--font-mono)"
        >
          {fmt(domainMax)}
        </text>
      </svg>

      <figcaption className="flex flex-wrap items-center justify-between gap-2 text-[11px] text-[var(--ink-secondary)]">
        <span className="font-mono-tabular">
          Band: {fmt(bandLow)} – {fmt(bandHigh)} (±{unit === "percent" ? `${(halfBand * 100).toFixed(2)} pp` : fmtRaw(halfBand)})
        </span>
        <span className="font-mono-tabular">
          {measuredRuns.length > 0
            ? `Runs (${measuredRuns.length}): ${measuredRuns.map(fmt).join(", ")}`
            : "No completed runs"}
        </span>
      </figcaption>
    </figure>
  );
}
