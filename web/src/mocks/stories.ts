import rawClaims from "@fixtures/claims.json";
import rawClaimsPdfUpload from "@fixtures/claims_pdf_upload.json";
import rawVerdicts from "@fixtures/verdicts.json";
import type { ClaimsFile, Verdict, VerdictsFile } from "@/api/generated";

export type DemoStoryId =
  | "match"
  | "mismatch"
  | "build-failed"
  | "gpu-skip"
  | "pdf-ok"
  | "pdf-scanned"
  | "pdf-no-repo";

export interface DemoStoryMeta {
  id: DemoStoryId;
  label: string;
  description: string;
  sourceKind: "arxiv" | "pdf_upload";
  jobId: string;
  state: string;
  sandboxMode: "offline" | "phase_a_allowlist" | "phase_b_offline";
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
    state: "REPORTED",
    sandboxMode: "phase_b_offline",
  },
  {
    id: "mismatch",
    label: "Mismatch (91.2 vs 86.4)",
    description: "Reported 91.2% vs measured 86.4% across 3 runs (Δ -4.8 pp).",
    sourceKind: "arxiv",
    jobId: "demo-mismatch-002",
    state: "REPORTED",
    sandboxMode: "phase_b_offline",
  },
  {
    id: "build-failed",
    label: "Build failure with traceback",
    description: "Missing module 'timm' during Phase B evaluation.",
    sourceKind: "arxiv",
    jobId: "demo-build-003",
    state: "REPORTED",
    sandboxMode: "phase_a_allowlist",
  },
  {
    id: "gpu-skip",
    label: "GPU-required skip",
    description: "Skipped cleanly as UNVERIFIABLE_NO_ARTIFACTS (GPU_REQUIRED).",
    sourceKind: "arxiv",
    jobId: "demo-gpu-004",
    state: "REPORTED",
    sandboxMode: "offline",
  },
  {
    id: "pdf-ok",
    label: "Successful PDF upload",
    description: "Uploaded PDF (schema v1.1) parsed and paired with public repo.",
    sourceKind: "pdf_upload",
    jobId: "demo-pdf-ok-005",
    state: "AWAITING_APPROVAL",
    sandboxMode: "offline",
  },
  {
    id: "pdf-scanned",
    label: "Scanned PDF (NO_TEXT_LAYER)",
    description: "Rejected before any LLM call with HTTP 400 NO_TEXT_LAYER.",
    sourceKind: "pdf_upload",
    jobId: "demo-pdf-scan-006",
    state: "FAILED",
    sandboxMode: "offline",
  },
  {
    id: "pdf-no-repo",
    label: "PDF with no repository",
    description: "Zero LLM calls; emits skipped entry with NO_REPO.",
    sourceKind: "pdf_upload",
    jobId: "demo-pdf-norepo-007",
    state: "REPORTED",
    sandboxMode: "offline",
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
  return claimsFixture;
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
      return {
        ...base,
        schema_version: "1.1",
        paper_id: "pdf:0123456789ab",
        verdicts: [{ ...MATCH_VERDICT, schema_version: "1.1", claim_id: "pdf:0123456789ab#tab2.r3.c2" }],
      };
    case "pdf-scanned":
      return { ...base, schema_version: "1.1", verdicts: [] };
  }
}

export function getStoryEvents(story: DemoStoryId): MockRunEvent[] {
  const verdict = getStoryVerdicts(story).verdicts[0];
  if (!verdict || story === "pdf-no-repo" || story === "pdf-scanned") {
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
