import type { Verdict } from "@/api/generated";

export type VerdictKindValue = Verdict["verdict"];

export interface VerdictMeta {
  code: VerdictKindValue;
  label: string;
  shortLabel: string;
  description: string;
  fgVar: string;
  bgVar: string;
  borderVar: string;
}

export const VERDICT_ORDER: readonly VerdictKindValue[] = [
  "MATCH_WITHIN_TOLERANCE",
  "MISMATCH",
  "BUILD_FAILED",
  "UNVERIFIABLE_NO_ARTIFACTS",
];

/**
 * Single mapping place for non-contract verdict spellings seen in eval code
 * or older fixtures. UI components always display the canonical contract names.
 */
export const EVAL_VERDICT_ALIASES: Readonly<Record<string, VerdictKindValue>> = {
  BUILD_FAILURE: "BUILD_FAILED",
  UNVERIFIABLE: "UNVERIFIABLE_NO_ARTIFACTS",
};

export function normalizeVerdictCode(raw: string): VerdictKindValue | null {
  const trimmed = raw.trim();
  if (trimmed in VERDICT_META) {
    return trimmed as VerdictKindValue;
  }
  if (trimmed in EVAL_VERDICT_ALIASES) {
    return EVAL_VERDICT_ALIASES[trimmed]!;
  }
  return null;
}

export const VERDICT_META: Record<VerdictKindValue, VerdictMeta> = {
  MATCH_WITHIN_TOLERANCE: {
    code: "MATCH_WITHIN_TOLERANCE",
    label: "Match within tolerance",
    shortLabel: "Match",
    description: "Measured run falls inside the effective tolerance band.",
    fgVar: "var(--verdict-match-fg)",
    bgVar: "var(--verdict-match-bg)",
    borderVar: "var(--verdict-match-border)",
  },
  MISMATCH: {
    code: "MISMATCH",
    label: "Outside tolerance band",
    shortLabel: "Mismatch",
    description: "Every completed run fell outside the tolerance band.",
    fgVar: "var(--verdict-mismatch-fg)",
    bgVar: "var(--verdict-mismatch-bg)",
    borderVar: "var(--verdict-mismatch-border)",
  },
  BUILD_FAILED: {
    code: "BUILD_FAILED",
    label: "Build or runtime failed",
    shortLabel: "Build failed",
    description: "The repository could not complete the evaluation command.",
    fgVar: "var(--verdict-build-fg)",
    bgVar: "var(--verdict-build-bg)",
    borderVar: "var(--verdict-build-border)",
  },
  UNVERIFIABLE_NO_ARTIFACTS: {
    code: "UNVERIFIABLE_NO_ARTIFACTS",
    label: "Unverifiable (skipped)",
    shortLabel: "Unverifiable",
    description: "Skipped explicitly due to missing repo, data, GPU, or artifacts.",
    fgVar: "var(--verdict-unverifiable-fg)",
    bgVar: "var(--verdict-unverifiable-bg)",
    borderVar: "var(--verdict-unverifiable-border)",
  },
};
