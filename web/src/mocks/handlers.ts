import { http, HttpResponse } from "msw";
import samplePdfUrl from "@fixtures/sample_arxiv_paper.pdf?url";
import type { JobRecordView, JobTraceEntry } from "@/api/jobs";
import type { JobOverlaysView, OverlayRecordView, OverlayStatusLogEntry } from "@/api/runs";
import { BenchmarkFixtureParseError, loadGoldenBenchmarkCases } from "./benchmarkFixtures";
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
const STORAGE_OVERLAYS_KEY = "mesh-demo-overlays";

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
    return raw ? (JSON.parse(raw) as Record<string, JobStateOverride>) : {};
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

function readOverlaysStore(): Record<string, JobOverlaysView> {
  if (typeof window === "undefined") {
    return {};
  }
  try {
    const raw = window.localStorage.getItem(STORAGE_OVERLAYS_KEY);
    return raw ? (JSON.parse(raw) as Record<string, JobOverlaysView>) : {};
  } catch {
    return {};
  }
}

function writeOverlaysStore(store: Record<string, JobOverlaysView>): void {
  if (typeof window !== "undefined") {
    window.localStorage.setItem(STORAGE_OVERLAYS_KEY, JSON.stringify(store));
  }
}

export function resetDemoJobOverrides(): void {
  if (typeof window !== "undefined") {
    window.localStorage.removeItem(STORAGE_OVERRIDES_KEY);
    window.localStorage.removeItem(STORAGE_OVERLAYS_KEY);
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

function getOrInitJobOverlays(jobId: string): JobOverlaysView {
  const store = readOverlaysStore();
  if (store[jobId]) {
    return store[jobId]!;
  }
  const story = resolveStoryByJobId(jobId);
  const verdict = getStoryVerdicts(story).verdicts[0];
  const initialLog: OverlayStatusLogEntry[] = verdict
    ? [
        {
          timestamp: "2026-12-20T12:01:08Z",
          claim_id: verdict.claim_id,
          event: "INITIAL_VERDICT",
          detail: `Earlier verdict preserved: ${verdict.verdict} (${verdict.reason_code})`,
          actor: "mesh-judge",
        },
      ]
    : [];
  return {
    job_id: jobId,
    overlays: [],
    status_log: initialLog,
  };
}

function parseOverlayYamlSubset(raw: string): {
  claim_id: string;
  extra_flags: string[];
  dep_pins: string[];
  env_vars: Record<string, string>;
} {
  const lines = raw.split(/\r?\n/);
  let claim_id = "";
  const extra_flags: string[] = [];
  const dep_pins: string[] = [];
  const env_vars: Record<string, string> = {};
  let section: "none" | "extra_flags" | "dep_pins" | "env_vars" = "none";

  for (const rawLine of lines) {
    const line = rawLine.trim();
    if (!line || line.startsWith("#")) {
      continue;
    }
    if (line.startsWith("claim_id:")) {
      claim_id = line.slice("claim_id:".length).trim().replace(/^["']|["']$/g, "");
      section = "none";
      continue;
    }
    if (line === "extra_flags:") {
      section = "extra_flags";
      continue;
    }
    if (line === "dep_pins:") {
      section = "dep_pins";
      continue;
    }
    if (line === "env_vars:") {
      section = "env_vars";
      continue;
    }
    if (line.startsWith("- ")) {
      const val = line.slice(2).trim().replace(/^["']|["']$/g, "");
      if (section === "extra_flags" && val) {
        extra_flags.push(val);
      } else if (section === "dep_pins" && val) {
        dep_pins.push(val);
      }
      continue;
    }
    if (section === "env_vars" && line.includes(":")) {
      const idx = line.indexOf(":");
      const k = line.slice(0, idx).trim();
      const v = line.slice(idx + 1).trim().replace(/^["']|["']$/g, "");
      if (k) {
        env_vars[k] = v;
      }
    }
  }
  return { claim_id, extra_flags, dep_pins, env_vars };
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

  http.get("/jobs/:jobId/events", ({ params, request }) => {
    if (isBackendDownSimulated()) {
      return HttpResponse.error();
    }
    const jobId = String(params.jobId);
    const story = resolveStoryByJobId(jobId);
    const url = new URL(request.url);
    const sinceParam = url.searchParams.get("since_seq");
    const sinceSeq = sinceParam !== null ? Number(sinceParam) : null;
    const allEvents = getStoryEvents(story);
    const events =
      sinceSeq !== null && Number.isFinite(sinceSeq)
        ? allEvents.filter((e) => e.seq > sinceSeq)
        : allEvents;
    return HttpResponse.json({
      job_id: jobId,
      since_seq: sinceSeq,
      events,
    });
  }),

  http.get("/jobs/:jobId/events/stream", ({ params }) => {
    if (isBackendDownSimulated()) {
      return HttpResponse.error();
    }
    const jobId = String(params.jobId);
    const story = resolveStoryByJobId(jobId);
    const events = getStoryEvents(story);
    const sseBody = events.map((e) => `id: ${e.seq}\ndata: ${JSON.stringify(e)}\n\n`).join("");
    return new HttpResponse(sseBody, {
      status: 200,
      headers: {
        "Content-Type": "text/event-stream",
        "Cache-Control": "no-cache",
      },
    });
  }),

  http.get("/jobs/:jobId/claims", ({ params }) => {
    if (isBackendDownSimulated()) {
      return HttpResponse.error();
    }
    const story = resolveStoryByJobId(String(params.jobId));
    return HttpResponse.json(getStoryClaims(story));
  }),

  http.get("/jobs/:jobId/missing-deps", ({ params }) => {
    if (isBackendDownSimulated()) {
      return HttpResponse.error();
    }
    const jobId = String(params.jobId);
    const story = resolveStoryByJobId(jobId);
    const claims = getStoryClaims(story);
    if (!claims.repo) {
      return HttpResponse.json({
        job_id: jobId,
        status: "error",
        error: "No repository URL or pinned commit is attached to this job.",
        manifests_found: [],
        inspected_files: [],
        items: [],
        installable_specs: [],
        warnings: [],
      });
    }
    return HttpResponse.json({
      job_id: jobId,
      status: "ok",
      error: null,
      manifests_found: ["requirements.txt"],
      inspected_files: [],
      items: [],
      installable_specs: [],
      warnings: [],
    });
  }),

  http.get("/jobs/:jobId/verdicts", ({ params }) => {
    if (isBackendDownSimulated()) {
      return HttpResponse.error();
    }
    const story = resolveStoryByJobId(String(params.jobId));
    return HttpResponse.json(getStoryVerdicts(story));
  }),

  http.get("/jobs/:jobId/report", ({ params, request }) => {
    if (isBackendDownSimulated()) {
      return HttpResponse.error();
    }
    const jobId = String(params.jobId);
    const story = resolveStoryByJobId(jobId);
    const verdictsFile = getStoryVerdicts(story);
    const url = new URL(request.url);
    const format = url.searchParams.get("format") ?? "md";
    if (format === "html") {
      const esc = (raw: string) =>
        raw
          .replace(/&/g, "&amp;")
          .replace(/</g, "&lt;")
          .replace(/>/g, "&gt;")
          .replace(/"/g, "&quot;");
      const items = verdictsFile.verdicts
        .map((v) => {
          const metrics = [
            v.reported !== null ? `reported ${v.reported}` : "",
            v.measured_agg !== null ? `measured ${v.measured_agg}` : "",
            v.delta !== null ? `delta ${v.delta}` : "",
          ]
            .filter(Boolean)
            .join(" | ");
          return `<li><strong>${esc(v.claim_id)}</strong>: ${esc(v.verdict)} (${esc(v.reason_code)})${metrics ? ` | ${esc(metrics)}` : ""}</li>`;
        })
        .join("\n");
      const htmlDoc = [
        "<!doctype html>",
        '<html lang="en"><head><meta charset="utf-8">',
        `<title>Reproducibility Diff - ${esc(jobId)}</title></head>`,
        "<body>",
        `<h1>Reproducibility Diff &mdash; ${esc(jobId)}</h1>`,
        `<p>Schema: v${esc(verdictsFile.schema_version)}</p>`,
        `<ul>${items}</ul>`,
        "</body></html>",
      ].join("\n");
      return new HttpResponse(htmlDoc, {
        status: 200,
        headers: {
          "Content-Type": "text/html; charset=utf-8",
        },
      });
    }
    const lines = [
      `# Reproducibility Diff — ${jobId}`,
      "",
      `Schema: v${verdictsFile.schema_version}`,
      "",
      ...verdictsFile.verdicts.map(
        (v) =>
          `- **${v.claim_id}**: ${v.verdict} (${v.reason_code})` +
          (v.reported !== null ? ` | reported ${v.reported}` : "") +
          (v.measured_agg !== null ? ` | measured ${v.measured_agg}` : "") +
          (v.delta !== null ? ` | delta ${v.delta}` : ""),
      ),
    ];
    return new HttpResponse(lines.join("\n"), {
      status: 200,
      headers: {
        "Content-Type": "text/markdown; charset=utf-8",
      },
    });
  }),

  http.get("/jobs/:jobId/overlays", ({ params }) => {
    if (isBackendDownSimulated()) {
      return HttpResponse.error();
    }
    return HttpResponse.json(getOrInitJobOverlays(String(params.jobId)));
  }),

  http.post("/jobs/:jobId/overlays", async ({ params, request }) => {
    if (isBackendDownSimulated()) {
      return HttpResponse.error();
    }
    const jobId = String(params.jobId);
    const rawYaml = await request.text();
    const parsed = parseOverlayYamlSubset(rawYaml);
    const now = new Date().toISOString();
    const store = readOverlaysStore();
    const current = getOrInitJobOverlays(jobId);
    const overlayId = `ovl-${current.overlays.length + 1}-${Date.now().toString(36)}`;
    const record: OverlayRecordView = {
      overlay_id: overlayId,
      job_id: jobId,
      claim_id: parsed.claim_id || "unknown",
      overlay_hash: Math.abs(
        rawYaml.split("").reduce((h, ch) => (h * 31 + ch.charCodeAt(0)) | 0, 7),
      )
        .toString(16)
        .padStart(8, "0"),
      state: "PENDING_APPROVAL",
      extra_flags: parsed.extra_flags,
      dep_pins: parsed.dep_pins,
      env_vars: parsed.env_vars,
      raw_yaml: rawYaml,
      submitted_by: "author",
      decided_by: null,
      decision_reason: null,
      created_at: now,
      updated_at: now,
    };

    const next: JobOverlaysView = {
      job_id: jobId,
      overlays: [...current.overlays, record],
      status_log: [
        ...current.status_log,
        {
          timestamp: now,
          overlay_id: overlayId,
          claim_id: record.claim_id,
          event: "OVERLAY_SUBMITTED",
          detail: "Pending maintainer approval before re-run. Earlier verdict remains visible.",
          actor: "author",
        },
      ],
    };
    store[jobId] = next;
    writeOverlaysStore(store);
    return HttpResponse.json(record, { status: 201 });
  }),

  http.post("/overlays/:overlayId/approve", ({ params }) => {
    if (isBackendDownSimulated()) {
      return HttpResponse.error();
    }
    const overlayId = String(params.overlayId);
    const store = readOverlaysStore();
    const now = new Date().toISOString();
    for (const [jobId, view] of Object.entries(store)) {
      const idx = view.overlays.findIndex((o) => o.overlay_id === overlayId);
      if (idx === -1) {
        continue;
      }
      const existing = view.overlays[idx]!;
      const updated: OverlayRecordView = {
        ...existing,
        state: "RERUN_QUEUED",
        decided_by: "maintainer",
        decision_reason: "Approved in demo mode for isolated re-run.",
        updated_at: now,
      };
      const overlays = [...view.overlays];
      overlays[idx] = updated;
      store[jobId] = {
        ...view,
        overlays,
        status_log: [
          ...view.status_log,
          {
            timestamp: now,
            overlay_id: overlayId,
            claim_id: existing.claim_id,
            event: "OVERLAY_APPROVED_RERUN",
            detail: "Overlay approved; isolated re-run queued. Earlier verdict preserved.",
            actor: "maintainer",
          },
        ],
      };
      writeOverlaysStore(store);
      return HttpResponse.json(updated);
    }
    return HttpResponse.json({ detail: `Overlay not found: ${overlayId}` }, { status: 404 });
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

  http.get("/benchmark", () => {
    if (isBackendDownSimulated()) {
      return HttpResponse.error();
    }
    try {
      const cases = loadGoldenBenchmarkCases();
      return HttpResponse.json({
        metrics: null,
        confusion_matrix: null,
        cases,
        ran_at: null,
        is_demo: true,
      });
    } catch (err) {
      const message =
        err instanceof BenchmarkFixtureParseError
          ? err.message
          : "Unable to parse benchmark fixture definitions.";
      return HttpResponse.json(
        { code: "FIXTURE_PARSE_ERROR", detail: message },
        { status: 500 },
      );
    }
  }),
];
