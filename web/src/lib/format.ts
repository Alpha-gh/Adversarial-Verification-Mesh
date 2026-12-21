export function formatPercent(value: number, decimals = 1): string {
  return `${(value * 100).toFixed(decimals)}%`;
}

export function formatSignedDeltaPp(deltaNormalized: number, decimals = 1): string {
  const pp = deltaNormalized * 100;
  const sign = pp > 0 ? "+" : "";
  return `${sign}${pp.toFixed(decimals)} pp`;
}

export function formatUnitValue(value: number, decimals = 3): string {
  return value.toFixed(decimals);
}
