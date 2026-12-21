import { http, HttpResponse } from "msw";
import {
  DEMO_STORIES,
  getStoryClaims,
  getStoryEvents,
  getStoryVerdicts,
  type DemoStoryId,
} from "./stories";

const STORAGE_STORY_KEY = "mesh-demo-story";
const STORAGE_DOWN_KEY = "mesh-demo-backend-down";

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

function resolveStoryByJobId(jobId: string): DemoStoryId {
  const byJob = DEMO_STORIES.find((s) => s.jobId === jobId);
  return byJob ? byJob.id : getActiveStory();
}

export const handlers = [
  http.get("/jobs", () => {
    if (isBackendDownSimulated()) {
      return HttpResponse.error();
    }
    return HttpResponse.json({
      jobs: DEMO_STORIES.map((story) => ({
        job_id: story.jobId,
        arxiv_url:
          story.sourceKind === "arxiv" ? "https://arxiv.org/abs/2401.01234v2" : "pdf:upload",
        arxiv_id: story.sourceKind === "arxiv" ? "2401.01234v2" : "",
        source_kind: story.sourceKind,
        title: story.label,
        state: story.state,
        approved: story.state === "REPORTED",
        created_at: "2026-12-20T12:00:00Z",
        updated_at: "2026-12-20T12:01:08Z",
        story_id: story.id,
      })),
    });
  }),

  http.post("/jobs", () => {
    if (isBackendDownSimulated()) {
      return HttpResponse.error();
    }
    const story = getActiveStory();
    const meta = DEMO_STORIES.find((s) => s.id === story) ?? DEMO_STORIES[0]!;
    return HttpResponse.json(
      {
        job_id: meta.jobId,
        arxiv_url: "https://arxiv.org/abs/2401.01234v2",
        arxiv_id: "2401.01234v2",
        state: "AWAITING_APPROVAL",
        failure_reason: null,
        approved: false,
        approved_at: null,
        approved_by: null,
        dropped_claims: 1,
        created_at: "2026-12-20T12:00:00Z",
        updated_at: "2026-12-20T12:00:02Z",
        artifact_dir: `runs/${meta.jobId}`,
        trace: [
          {
            timestamp: "2026-12-20T12:00:00Z",
            from: "QUEUED",
            to: "EXTRACTING",
            detail: "Demo arXiv extraction started.",
          },
          {
            timestamp: "2026-12-20T12:00:02Z",
            from: "EXTRACTING",
            to: "AWAITING_APPROVAL",
            detail: "Claims extracted (demo fixture).",
          },
        ],
      },
      { status: 201 },
    );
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
    return HttpResponse.json(
      {
        job_id: meta.jobId,
        arxiv_url: "pdf:0123456789ab",
        arxiv_id: "",
        state: meta.state,
        failure_reason: null,
        approved: false,
        approved_at: null,
        approved_by: null,
        dropped_claims: 0,
        created_at: "2026-12-20T12:00:00Z",
        updated_at: "2026-12-20T12:00:02Z",
        artifact_dir: `runs/${meta.jobId}`,
        trace: [
          {
            timestamp: "2026-12-20T12:00:00Z",
            from: "QUEUED",
            to: "EXTRACTING",
            detail: "Demo PDF upload validated.",
          },
        ],
      },
      { status: 201 },
    );
  }),

  http.get("/jobs/:jobId", ({ params }) => {
    if (isBackendDownSimulated()) {
      return HttpResponse.error();
    }
    const jobId = String(params.jobId);
    const story = resolveStoryByJobId(jobId);
    const meta = DEMO_STORIES.find((s) => s.id === story) ?? DEMO_STORIES[0]!;
    return HttpResponse.json({
      job_id: jobId,
      arxiv_url: meta.sourceKind === "arxiv" ? "https://arxiv.org/abs/2401.01234v2" : "pdf:upload",
      arxiv_id: meta.sourceKind === "arxiv" ? "2401.01234v2" : "",
      state: meta.state,
      failure_reason: story === "pdf-scanned" ? "NO_TEXT_LAYER" : null,
      approved: meta.state === "REPORTED",
      approved_at: meta.state === "REPORTED" ? "2026-12-20T12:00:05Z" : null,
      approved_by: meta.state === "REPORTED" ? "demo-reviewer" : null,
      dropped_claims: 0,
      created_at: "2026-12-20T12:00:00Z",
      updated_at: "2026-12-20T12:01:08Z",
      artifact_dir: `runs/${jobId}`,
      trace: [],
    });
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
];
