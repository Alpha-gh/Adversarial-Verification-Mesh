import { http, HttpResponse } from "msw";
import samplePdfUrl from "@fixtures/sample_arxiv_paper.pdf?url";
import type { JobRecordView, JobTraceEntry } from "@/api/jobs";
import {
  DEMO_STORIES,
  getStoryBaseTrace,
  getStoryBudget,
  getStoryClaims,
  getStoryEvents,
  getStoryRepoFileContent,
  getStorySourceTables,
  getStoryVerdicts,
  type DemoStoryId,
} from "./stories";

const STORAGE_STORY_KEY = "mesh-demo-story";
const STORAGE_DOWN_KEY = "mesh-demo-backend-down";
const STORAGE_OVERRIDES_KEY = "mesh-demo-job-overrides";

interface JobStateOverride {
  state: string;
  approved: boolean;
  approved_at: string | null;
  approved_by: string | null;
  selected_claim_ids: string[];
  cancelled: boolean;
  trace: JobTraceEntry[];
  updated_at: string;
}

export function getActiveStory(): DemoStoryId {
  if (typeof window === "undefined") {
    return "mismatch";
  }
  const raw = window.localStorage.getItem(STORAGE_STORY_KEY);
  const valid = DEMO_STORIES.some((s) => s.id === raw);
  return valid ? (raw as DemoStoryId) : "mismatch";
}

export function setActiveStory(story: DemoStoryId): void {
  if (typeof window !== "undefined") {
    window.localStorage.setItem(STORAGE_STORY_KEY, story);
  }
}

export function isBackendDownSimulated(): boolean {
  if (typeof window === "undefined") {
    return false;
  }
  return window.localStorage.getItem(STORAGE_DOWN_KEY) === "true";
}

export function setBackendDownSimulated(down: boolean): void {
  if (typeof window !== "undefined") {
    window.localStorage.setItem(STORAGE_DOWN_KEY, String(down));
  }
}

function readOverrides(): Record<string, JobStateOverride> {
  if (typeof window === "undefined") {
    return {};
  }
  try {
    const raw = window.localStorage.getItem(STORAGE_OVERRIDES_KEY);
    if (!raw) {
      return {};
    }
    return JSON.parse(raw) as Record<string, JobStateOverride>;
  } catch {
    return {};
  }
}

function writeOverride(jobId: string, override: JobStateOverride): void {
  if (typeof window === "undefined") {
    return;
  }
  const current = readOverrides();
  current[jobId] = override;
  window.localStorage.setItem(STORAGE_OVERRIDES_KEY, JSON.stringify(current));
}

export function resetDemoJobOverrides(): void {
  if (typeof window !== "undefined") {
    window.localStorage.removeItem(STORAGE_OVERRIDES_KEY);
  }
}

function resolveStoryByJobId(jobId: string): DemoStoryId {
  const byJob = DEMO_STORIES.find((s) => s.jobId === jobId);
  return byJob ? byJob.id : getActiveStory();
}

function buildJobRecord(jobId: string): JobRecordView {
  const story = resolveStoryByJobId(jobId);
  const meta = DEMO_STORIES.find((s) => s.id === story) ?? DEMO_STORIES[0]!;
  const claims = getStoryClaims(story);
  const override = readOverrides()[jobId];

  const baseState = meta.state;
  const state = override?.state ?? baseState;
  const approved = override?.approved ?? baseState === "REPORTED";
  const cancelled = override?.cancelled ?? false;
  const trace = override?.trace ?? getStoryBaseTrace(story);

  return {
    job_id: jobId,
    title: meta.label,
    arxiv_url:
      meta.sourceKind === "arxiv" ? "https://arxiv.org/abs/2401.01234v2" : "pdf:upload",
    arxiv_id: meta.sourceKind === "arxiv" ? (claims.paper.arxiv_id ?? "2401.01234v2") : "",
    file_name: meta.fileName,
    source_kind: meta.sourceKind,
    repo: claims.repo,
    state,
    failure_reason: story === "pdf-scanned" ? "NO_TEXT_LAYER" : null,
    approved,
    approved_at:
      override?.approved_at ?? (baseState === "REPORTED" ? "2026-12-20T12:00:05Z" : null),
    approved_by: override?.approved_by ?? (baseState === "REPORTED" ? "demo-reviewer" : null),
    selected_claim_ids:
      override?.selected_claim_ids ??
      (baseState === "REPORTED" ? claims.claims.map((c) => c.claim_id) : []),
    cancelled,
    dropped_claims: 0,
    primary_verdict: meta.primaryVerdict,
    created_at: "2026-12-20T12:00:00Z",
    updated_at: override?.updated_at ?? "2026-12-20T12:01:08Z",
    artifact_dir: `runs/${jobId}`,
    budget: getStoryBudget(story),
    trace,
    story_id: meta.id,
  };
}

export const handlers = [
  http.get("/jobs", () => {
    if (isBackendDownSimulated()) {
      return HttpResponse.error();
    }
    return HttpResponse.json({
      jobs: DEMO_STORIES.map((story) => buildJobRecord(story.jobId)),
    });
  }),

  http.post("/jobs", () => {
    if (isBackendDownSimulated()) {
      return HttpResponse.error();
    }
    const story = getActiveStory();
    const meta = DEMO_STORIES.find((s) => s.id === story) ?? DEMO_STORIES[0]!;
    return HttpResponse.json(buildJobRecord(meta.jobId), { status: 201 });
  }),

  http.post("/jobs/upload", () => {
    if (isBackendDownSimulated()) {
      return HttpResponse.error();
    }
    const story = getActiveStory();
    if (story === "pdf-scanned") {
      return HttpResponse.json(
        {
          code: "NO_TEXT_LAYER",
          detail: "Uploaded PDF has no selectable text layer (likely scanned). OCR is out of scope.",
        },
        { status: 400 },
      );
    }
    const meta =
      DEMO_STORIES.find((s) => s.id === (story === "pdf-no-repo" ? "pdf-no-repo" : "pdf-ok")) ??
      DEMO_STORIES[4]!;
    return HttpResponse.json(buildJobRecord(meta.jobId), { status: 201 });
  }),

  http.get("/jobs/:jobId", ({ params }) => {
    if (isBackendDownSimulated()) {
      return HttpResponse.error();
    }
    return HttpResponse.json(buildJobRecord(String(params.jobId)));
  }),

  http.post("/jobs/:jobId/approve", async ({ params, request }) => {
    if (isBackendDownSimulated()) {
      return HttpResponse.error();
    }
    const jobId = String(params.jobId);
    const body = (await request.json().catch(() => ({}))) as { selected_claim_ids?: string[] };
    const selected = Array.isArray(body.selected_claim_ids)
      ? body.selected_claim_ids.filter((id) => typeof id === "string" && id.trim().length > 0)
      : [];

    if (selected.length === 0) {
      return HttpResponse.json(
        {
          code: "NO_CLAIMS_SELECTED",
          detail: "Select at least one claim before approving sandbox execution.",
        },
        { status: 400 },
      );
    }

    const current = buildJobRecord(jobId);
    if (current.approved) {
      return HttpResponse.json(current);
    }
    const now = new Date().toISOString();
    const override: JobStateOverride = {
      state: "APPROVED",
      approved: true,
      approved_at: now,
      approved_by: "reviewer",
      selected_claim_ids: selected,
      cancelled: false,
      updated_at: now,
      trace: [
        ...current.trace,
        {
          timestamp: now,
          from: current.state,
          to: "APPROVED",
          detail: `Approved ${selected.length} claim(s) for isolated offline execution.`,
        },
      ],
    };
    writeOverride(jobId, override);
    return HttpResponse.json(buildJobRecord(jobId));
  }),

  http.post("/jobs/:jobId/cancel", ({ params }) => {
    if (isBackendDownSimulated()) {
      return HttpResponse.error();
    }
    const jobId = String(params.jobId);
    const current = buildJobRecord(jobId);
    const now = new Date().toISOString();
    const override: JobStateOverride = {
      state: "CANCELLED",
      approved: current.approved,
      approved_at: current.approved_at,
      approved_by: current.approved_by,
      selected_claim_ids: current.selected_claim_ids,
      cancelled: true,
      updated_at: now,
      trace: [
        ...current.trace,
        {
          timestamp: now,
          from: current.state,
          to: "CANCELLED",
          detail: "Job cancelled by user.",
        },
      ],
    };
    writeOverride(jobId, override);
    return HttpResponse.json(buildJobRecord(jobId));
  }),

  http.get("/jobs/:jobId/events", ({ params }) => {
    if (isBackendDownSimulated()) {
      return HttpResponse.error();
    }
    const jobId = String(params.jobId);
    const story = resolveStoryByJobId(jobId);
    return HttpResponse.json({
      job_id: jobId,
      since_seq: null,
      events: getStoryEvents(story),
    });
  }),

  http.get("/jobs/:jobId/claims", ({ params }) => {
    if (isBackendDownSimulated()) {
      return HttpResponse.error();
    }
    const story = resolveStoryByJobId(String(params.jobId));
    return HttpResponse.json(getStoryClaims(story));
  }),

  http.get("/jobs/:jobId/verdicts", ({ params }) => {
    if (isBackendDownSimulated()) {
      return HttpResponse.error();
    }
    const story = resolveStoryByJobId(String(params.jobId));
    return HttpResponse.json(getStoryVerdicts(story));
  }),

  http.get("/jobs/:jobId/source/tables", ({ params }) => {
    if (isBackendDownSimulated()) {
      return HttpResponse.error();
    }
    const jobId = String(params.jobId);
    const story = resolveStoryByJobId(jobId);
    return HttpResponse.json({
      job_id: jobId,
      tables: getStorySourceTables(story),
    });
  }),

  http.get("/jobs/:jobId/source/pdf", async () => {
    if (isBackendDownSimulated()) {
      return HttpResponse.error();
    }
    const res = await fetch(samplePdfUrl);
    const bytes = await res.arrayBuffer();
    return new HttpResponse(bytes, {
      status: 200,
      headers: {
        "Content-Type": "application/pdf",
      },
    });
  }),

  http.get("/jobs/:jobId/repo/file", ({ params, request }) => {
    if (isBackendDownSimulated()) {
      return HttpResponse.error();
    }
    const jobId = String(params.jobId);
    const story = resolveStoryByJobId(jobId);
    const url = new URL(request.url);
    const filePath = url.searchParams.get("path") ?? "eval.py";
    const claims = getStoryClaims(story);
    return HttpResponse.json({
      job_id: jobId,
      path: filePath,
      commit: claims.repo?.commit ?? "",
      repo_url: claims.repo?.url ?? "",
      content: getStoryRepoFileContent(story, filePath),
      truncated: false,
    });
  }),
];
