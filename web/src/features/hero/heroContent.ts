export interface HeroNavItem {
  label: string;
  to: string;
}

export interface VerdictDefinitionItem {
  term: string;
  code: string;
  description: string;
}

export const HERO_CONTENT = {
  brand: "Mesh",
  demoTag: "Demo mode",
  navLinks: [
    { label: "Check a paper", to: "/check" },
    { label: "Benchmark", to: "/benchmark" },
    { label: "Methodology", to: "/methodology" },
    { label: "History", to: "/jobs" },
  ] as readonly HeroNavItem[],
  eyebrow: "REPRODUCIBILITY MESH",
  headline: ["Paper numbers,", "checked by code."] as const,
  sub: [
    "Drop an arXiv link or PDF. Mesh runs the public repo in an isolated",
    "sandbox and lets a plain Python judge compare the numbers.",
  ] as const,
  primaryCta: {
    label: "Check a paper",
    to: "/check",
  },
  shatterLink: "How verdicts work →",
  footerLeft: "Public papers and public repos only",
  footerRight: "Deterministic judge, no LLM",
  backLabel: "← Back",
  definitionsTitle: "Four verdicts, in plain terms.",
  definitions: [
    {
      term: "Match within tolerance",
      code: "MATCH_WITHIN_TOLERANCE",
      description:
        "The repository ran cleanly inside the sandbox budget and at least one measured run landed inside the effective tolerance band.",
    },
    {
      term: "Mismatch",
      code: "MISMATCH",
      description:
        "Every completed run landed outside the tolerance band. Mesh reports the signed delta, exact commands, and environment snapshot so differences can be reviewed constructively.",
    },
    {
      term: "Build or runtime failed",
      code: "BUILD_FAILED",
      description:
        "Dependency installation or the evaluation script exited with an error. Mesh attaches the traceback and pinned package versions rather than guessing a result.",
    },
    {
      term: "Unverifiable (skipped)",
      code: "UNVERIFIABLE_NO_ARTIFACTS",
      description:
        "No public repo, private data, GPU-only run, timeout, or missing metric prevented execution. Skipped items are never penalised as mismatches.",
    },
    {
      term: "Effective tolerance",
      code: "IN_BAND / EXACT",
      description:
        "Calculated as the larger of the configured tolerance (default 0.5 percentage points) and half the reported decimal resolution. A plain Python program decides every outcome.",
    },
  ] as readonly VerdictDefinitionItem[],
} as const;
