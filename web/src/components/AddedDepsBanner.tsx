import { PackagePlus } from "lucide-react";

function normalizePkgKey(spec: string): string {
  return (spec.split("==", 1)[0] ?? spec).replace(/[-_.]+/g, "-").toLowerCase().trim();
}

export function AddedDepsBanner({
  installMissingDeps,
  addedDependencies,
  addedVersions,
}: {
  installMissingDeps?: boolean;
  addedDependencies?: string[];
  addedVersions?: Record<string, string>;
}) {
  if (!installMissingDeps || !addedDependencies || addedDependencies.length === 0) {
    return null;
  }

  const formatted = addedDependencies.map((spec) => {
    const pkgName = spec.split("==", 1)[0] ?? spec;
    const key = normalizePkgKey(spec);
    const recorded = addedVersions?.[key] ?? addedVersions?.[pkgName];
    return recorded ? `${pkgName}==${recorded}` : `${spec} (version not recorded)`;
  });

  return (
    <div
      role="note"
      data-testid="added-deps-banner"
      className="flex flex-wrap items-center gap-2 rounded-[var(--radius-sm)] border border-[var(--verdict-mismatch-border)] bg-[var(--verdict-mismatch-bg)] px-3.5 py-2.5 text-xs text-[var(--verdict-mismatch-fg)]"
    >
      <PackagePlus className="h-4 w-4 shrink-0" aria-hidden="true" />
      <span>
        <strong className="font-medium">Run with added dependencies:</strong>{" "}
        <span className="font-mono-tabular">{formatted.join(", ")}</span>
      </span>
    </div>
  );
}
