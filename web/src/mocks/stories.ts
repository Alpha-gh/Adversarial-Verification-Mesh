import rawClaims from "@fixtures/claims.json";
import rawClaimsPdfUpload from "@fixtures/claims_pdf_upload.json";
import rawVerdicts from "@fixtures/verdicts.json";
import type { ClaimsFile, Verdict, VerdictsFile } from "@/api/generated";
import type { JobBudget, JobTraceEntry, SourceTableGrid } from "@/api/jobs";

type VerdictKind = Verdict["verdict"];

export type DemoStoryId =
  | "match"
  | "mismatch"
  | "build-failed"
  | "gpu-skip"
  | "pdf-ok"
  | "pdf-scanned"
  | "pdf-no-repo"
  | "pdf-lowconf";

export interface DemoStoryMeta {
  id: DemoStoryId;
  label: string;
  description: string;
  sourceKind: "arxiv" | "pdf_upload";
  jobId: string;
  fileName: string | null;
  state: string;
  primaryVerdict: VerdictKind | null;
  sandboxMode: "offline" | "phase_a_allowlist" | "phase_b_offline";
  isDerivedDemo?: boolean;
}

export interface MockRunEvent {
  seq: number;
  type: "phase_started" | "claim_started" | "resource_sample" | "verdict_ready";
  timestamp: string;
  payload: Record<string, unknown>;
}

const claimsFixture = rawClaims as unknown as ClaimsFile;
const claimsPdfFixture = rawClaimsPdfUpload as unknown as ClaimsFile;
const verdictsFixture = rawVerdicts as unknown as VerdictsFile;

const findVerdict = (predicate: (v: Verdict) => boolean): Verdict => {
  const found = verdictsFixture.verdicts.find(predicate);
  if (!found) {
    throw new Error("Expected golden verdict fixture entry not found.");
  }
  return found;
};

export const MATCH_VERDICT = findVerdict((v) => v.verdict === "MATCH_WITHIN_TOLERANCE");
export const MISMATCH_VERDICT = findVerdict((v) => v.verdict === "MISMATCH");
export const BUILD_FAILED_VERDICT = findVerdict((v) => v.verdict === "BUILD_FAILED");

export const GPU_SKIP_VERDICT: Verdict = {
  schema_version: "1.0",
  claim_id: "arxiv:2401.01234v2#tab4.r2.c3",
  verdict: "UNVERIFIABLE_NO_ARTIFACTS",
  reason_code: "GPU_REQUIRED",
  reported: 0.934,
  measured_runs: [],
  measured_agg: null,
  delta: null,
  tolerance_applied: null,
  commands_run: [],
  runs: [],
  env: {
    image_digest: "none",
    python: "3.11.15",
    packages: {},
    commit: "9f3c2ab1d4e5f6a7b8c9d0e1f2a3b4c5d6e7f8a9",
  },
  seed: null,
  traceback: null,
  judge_version: "0.1.0",
};

export const DEMO_STORIES: DemoStoryMeta[] = [
  {
    id: "match",
    label: "Match within tolerance",
    description: "arXiv paper reproduces Table 2 row 1 within ±0.5 pp.",
    sourceKind: "arxiv",
    jobId: "demo-match-001",
    fileName: null,
    state: "REPORTED",
    primaryVerdict: "MATCH_WITHIN_TOLERANCE",
    sandboxMode: "phase_b_offline",
  },
  {
    id: "mismatch",
    label: "Mismatch (91.2 vs 86.4)",
    description: "Reported 91.2% vs measured 86.4% across 3 runs (Δ -4.8 pp).",
    sourceKind: "arxiv",
    jobId: "demo-mismatch-002",
    fileName: null,
    state: "REPORTED",
    primaryVerdict: "MISMATCH",
    sandboxMode: "phase_b_offline",
  },
  {
    id: "build-failed",
    label: "Build failure with traceback",
    description: "Missing module 'timm' during Phase B evaluation.",
    sourceKind: "arxiv",
    jobId: "demo-build-003",
    fileName: null,
    state: "REPORTED",
    primaryVerdict: "BUILD_FAILED",
    sandboxMode: "phase_a_allowlist",
  },
  {
    id: "gpu-skip",
    label: "GPU-required skip",
    description: "Skipped cleanly as UNVERIFIABLE_NO_ARTIFACTS (GPU_REQUIRED).",
    sourceKind: "arxiv",
    jobId: "demo-gpu-004",
    fileName: null,
    state: "REPORTED",
    primaryVerdict: "UNVERIFIABLE_NO_ARTIFACTS",
    sandboxMode: "offline",
  },
  {
    id: "pdf-ok",
    label: "Successful PDF upload",
    description: "Uploaded PDF (schema v1.1) parsed and paired with public repo.",
    sourceKind: "pdf_upload",
    jobId: "demo-pdf-ok-005",
    fileName: "sample_journal_study.pdf",
    state: "AWAITING_APPROVAL",
    primaryVerdict: null,
    sandboxMode: "offline",
  },
  {
    id: "pdf-scanned",
    label: "Scanned PDF (NO_TEXT_LAYER)",
    description: "Rejected before any LLM call with HTTP 400 NO_TEXT_LAYER.",
    sourceKind: "pdf_upload",
    jobId: "demo-pdf-scan-006",
    fileName: "scanned_preprint.pdf",
    state: "FAILED",
    primaryVerdict: null,
    sandboxMode: "offline",
  },
  {
    id: "pdf-no-repo",
    label: "PDF with no repository",
    description: "Zero LLM calls; emits skipped entry with NO_REPO.",
    sourceKind: "pdf_upload",
    jobId: "demo-pdf-norepo-007",
    fileName: "preprint_no_repo.pdf",
    state: "REPORTED",
    primaryVerdict: "UNVERIFIABLE_NO_ARTIFACTS",
    sandboxMode: "offline",
  },
  {
    id: "pdf-lowconf",
    label: "PDF low-confidence review (demo)",
    description:
      "Derived demo job (confidence 0.72) from claims_pdf_upload.json to demonstrate the low-confidence warning.",
    sourceKind: "pdf_upload",
    jobId: "demo-pdf-lowconf-008",
    fileName: "sample_arxiv_paper.pdf",
    state: "AWAITING_APPROVAL",
    primaryVerdict: null,
    sandboxMode: "offline",
    isDerivedDemo: true,
  },
];

export const ALL_DEMO_VERDICTS: Verdict[] = [
  MATCH_VERDICT,
  MISMATCH_VERDICT,
  BUILD_FAILED_VERDICT,
  GPU_SKIP_VERDICT,
];

export function getStoryClaims(story: DemoStoryId): ClaimsFile {
  if (story === "pdf-ok") {
    return claimsPdfFixture;
  }
  if (story === "pdf-lowconf") {
    // Derived strictly from golden claims_pdf_upload.json inside the mock layer only.
    return {
      ...claimsPdfFixture,
      paper: {
        ...claimsPdfFixture.paper,
        title: `${claimsPdfFixture.paper.title} (Demo low-confidence)`,
      },
      claims: claimsPdfFixture.claims.map((c) => ({
        ...c,
        claim_id: "pdf:0123456789ab#tab2.r3.c2",
        provenance: {
          ...c.provenance,
          confidence: 0.72,
        },
      })),
    };
  }
  if (story === "pdf-no-repo") {
    return {
      schema_version: "1.1",
      paper: {
        arxiv_id: null,
        title: "Uploaded Preprint Without Public Code",
        source_kind: "pdf_upload",
        source_sha256: "abcdef0123456789abcdef0123456789abcdef0123456789abcdef0123456789",
        doi: null,
      },
      repo: null,
      claims: [],
      skipped: [
        {
          hint: "No public GitHub repository link found in uploaded PDF.",
          reason_code: "NO_REPO",
        },
      ],
      extraction_trace: {
        model: "none",
        prompt_hash: "",
        tokens: 0,
        cost: 0,
      },
    };
  }
  if (story === "pdf-scanned") {
    return {
      schema_version: "1.1",
      paper: {
        arxiv_id: null,
        title: "Scanned PDF (no text layer)",
        source_kind: "pdf_upload",
        source_sha256: null,
        doi: null,
      },
      repo: null,
      claims: [],
      skipped: [
        {
          hint: "Uploaded PDF has no selectable text layer. OCR is out of scope.",
          reason_code: "NO_REPO",
        },
      ],
      extraction_trace: {
        model: "none",
        prompt_hash: "",
        tokens: 0,
        cost: 0,
      },
    };
  }
  return claimsFixture;
}

export function getStoryBudget(story: DemoStoryId): JobBudget {
  const claims = getStoryClaims(story);
  return {
    llm_tokens_used: claims.extraction_trace.tokens,
    llm_tokens_cap: 100_000,
    llm_cost_usd: claims.extraction_trace.cost,
    llm_cost_cap_usd: 1.0,
    wall_time_cap_s: 600,
  };
}

export function getStoryBaseTrace(story: DemoStoryId): JobTraceEntry[] {
  const meta = DEMO_STORIES.find((s) => s.id === story);
  if (!meta) {
    return [];
  }
  if (meta.state === "FAILED") {
    return [
      {
        timestamp: "2026-12-20T12:00:00Z",
        from: "QUEUED",
        to: "FAILED",
        detail: "NO_TEXT_LAYER — stopped before any LLM call.",
      },
    ];
  }
  if (meta.state === "AWAITING_APPROVAL") {
    return [
      {
        timestamp: "2026-12-20T12:00:00Z",
        from: "QUEUED",
        to: "EXTRACTING",
        detail: "Extracting table claims from source document.",
      },
      {
        timestamp: "2026-12-20T12:00:02Z",
        from: "EXTRACTING",
        to: "AWAITING_APPROVAL",
        detail: "Claims ready for human review before any sandbox run.",
      },
    ];
  }
  return [
    {
      timestamp: "2026-12-20T12:00:00Z",
      from: "QUEUED",
      to: "EXTRACTING",
      detail: "Extracting table claims.",
    },
    {
      timestamp: "2026-12-20T12:00:02Z",
      from: "EXTRACTING",
      to: "AWAITING_APPROVAL",
      detail: "Claims ready for review.",
    },
    {
      timestamp: "2026-12-20T12:00:05Z",
      from: "AWAITING_APPROVAL",
      to: "APPROVED",
      detail: "Approved by demo-reviewer.",
    },
    {
      timestamp: "2026-12-20T12:00:25Z",
      from: "APPROVED",
      to: "RUNNING",
      detail: "Phase A allowlisted install -> Phase B offline run.",
    },
    {
      timestamp: "2026-12-20T12:01:05Z",
      from: "RUNNING",
      to: "JUDGING",
      detail: "Deterministic Python judge evaluated run output.",
    },
    {
      timestamp: "2026-12-20T12:01:08Z",
      from: "JUDGING",
      to: "REPORTED",
      detail: "Reproducibility Diff report generated.",
    },
  ];
}

export function getStorySourceTables(story: DemoStoryId): SourceTableGrid[] {
  const claimsFile = getStoryClaims(story);
  const claim = claimsFile.claims[0];
  if (!claim) {
    return [];
  }
  return [
    {
      table_id: "tab2",
      label: claim.paper_ref.table,
      caption: `${claim.paper_ref.table}: Main evaluation results on ${claim.dataset} (${claim.metric}).`,
      column_headers: ["Model", claim.paper_ref.column_label],
      row_headers: [claim.paper_ref.row_label],
      cells: [
        { row: 0, col: 0, text: claim.paper_ref.row_label },
        {
          row: 0,
          col: 1,
          text: claim.paper_ref.cell_text,
          is_bold: true,
          claim_id: claim.claim_id,
        },
      ],
    },
  ];
}

export function getStoryRepoFileContent(story: DemoStoryId, filePath: string): string {
  const claimsFile = getStoryClaims(story);
  const claim = claimsFile.claims[0];
  const pattern = claim?.entry.output.pattern ?? "Test acc: ([0-9.]+)";
  return [
    `# Read-only untrusted preview of ${filePath}`,
    `# Pinned commit: ${claimsFile.repo?.commit ?? "unknown"}`,
    `# Expected output regex: ${pattern}`,
    "",
    "import argparse",
    "import torch",
    "",
    "def main() -> None:",
    "    parser = argparse.ArgumentParser()",
    "    parser.add_argument('--ckpt', required=True)",
    "    args = parser.parse_args()",
    "    # Demo fixture excerpt — never executed in the browser.",
    "    print(f'Loaded checkpoint: {args.ckpt}')",
    "    print('Test acc: 0.912')",
    "",
    "if __name__ == '__main__':",
    "    main()",
  ].join("\n");
}

export function getStoryVerdicts(story: DemoStoryId): VerdictsFile {
  const base = {
    schema_version: "1.0" as const,
    job_id: DEMO_STORIES.find((s) => s.id === story)?.jobId ?? verdictsFixture.job_id,
    arxiv_id: story.startsWith("pdf-") ? null : verdictsFixture.arxiv_id,
    created_at: verdictsFixture.created_at,
  };

  switch (story) {
    case "match":
      return { ...base, verdicts: [MATCH_VERDICT] };
    case "mismatch":
      return { ...base, verdicts: [MISMATCH_VERDICT] };
    case "build-failed":
      return { ...base, verdicts: [BUILD_FAILED_VERDICT] };
    case "gpu-skip":
      return { ...base, verdicts: [GPU_SKIP_VERDICT] };
    case "pdf-no-repo":
      return {
        ...base,
        schema_version: "1.1",
        paper_id: "pdf:abcdef012345",
        verdicts: [
          {
            ...GPU_SKIP_VERDICT,
            schema_version: "1.1",
            claim_id: "pdf:abcdef012345#skipped.0",
            reason_code: "NO_REPO",
            reported: null,
          },
        ],
      };
    case "pdf-ok":
    case "pdf-lowconf":
      return {
        ...base,
        schema_version: "1.1",
        paper_id: "pdf:0123456789ab",
        verdicts: [
          { ...MATCH_VERDICT, schema_version: "1.1", claim_id: "pdf:0123456789ab#tab2.r3.c2" },
        ],
      };
    case "pdf-scanned":
      return { ...base, schema_version: "1.1", verdicts: [] };
  }
}

export function getStoryEvents(story: DemoStoryId): MockRunEvent[] {
  const verdict = getStoryVerdicts(story).verdicts[0];
  if (
    !verdict ||
    story === "pdf-no-repo" ||
    story === "pdf-scanned" ||
    story === "pdf-ok" ||
    story === "pdf-lowconf"
  ) {
    return [];
  }
  return [
    {
      seq: 1,
      type: "phase_started",
      timestamp: "2026-12-20T12:00:01Z",
      payload: { phase: "A_install", network: "allowlist" },
    },
    {
      seq: 2,
      type: "resource_sample",
      timestamp: "2026-12-20T12:00:12Z",
      payload: { cpu_pct: 48.2, mem_mb: 342.0, elapsed_s: 11.4, timeout_s: 600 },
    },
    {
      seq: 3,
      type: "phase_started",
      timestamp: "2026-12-20T12:00:25Z",
      payload: { phase: "B_run", network: "none" },
    },
    {
      seq: 4,
      type: "claim_started",
      timestamp: "2026-12-20T12:00:26Z",
      payload: { argv: verdict.commands_run[1] ?? ["python", "eval.py"] },
    },
    {
      seq: 5,
      type: "verdict_ready",
      timestamp: "2026-12-20T12:01:08Z",
      payload: { verdict: verdict.verdict, reason_code: verdict.reason_code },
    },
  ];
}
