import { useEffect, useMemo, useRef, useState } from "react";
import { Link, useParams } from "react-router-dom";
import {
  ArrowRight,
  Clock,
  Lock,
  Radio,
  RefreshCw,
  ShieldCheck,
  WifiOff,
} from "lucide-react";
import { apiFetchJson } from "@/api/client";
import type { JobRecordView } from "@/api/jobs";
import { isDemoModeEnabled } from "@/api/mode";
import { BackendDownState } from "@/components/BackendDownState";
import { DataModeBanner } from "@/components/DataModeBanner";
import { RunnerProvenanceBanner } from "@/components/RunnerProvenanceBanner";
import { VerdictBadge } from "@/components/VerdictBadge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { setBackendDownSimulated } from "@/mocks/handlers";
import type { Verdict } from "@/api/generated";
import type { RunEventRecord } from "@/api/runs";
import { Sparkline } from "./Sparkline";
import { useJobEventStream } from "./useJobEventStream";
import { VirtualLogViewer, type LogLineEntry } from "./VirtualLogViewer";

interface JobFailureState {
  seq: number;
  errorCode: string;
  detail: string;
  timestamp: string;
}

interface ClaimLaneState {
  claimId: string;
  phase: "pending" | "A_install" | "B_run" | "done";
  network: "none" | "allowlist" | "pending";
  phaseANetwork: "none" | "allowlist" | "pending";
  phaseACacheHit: boolean;
  argv: string[];
  cpuSamples: number[];
  memSamples: number[];
  elapsedS: number | null;
  elapsedFromTimestamps: boolean;
  firstEventMs: number | null;
  lastEventMs: number | null;
  timeoutS: number | null;
  logs: LogLineEntry[];
  verdict: Verdict["verdict"] | null;
  reasonCode: Verdict["reason_code"] | null;
}

function asPayloadObject(raw: unknown): Record<string, unknown> {
  if (raw !== null && typeof raw === "object" && !Array.isArray(raw)) {
    return raw as Record<string, unknown>;
  }
  return {};
}

function asFiniteNumber(raw: unknown): number | null {
  if (typeof raw === "number" && Number.isFinite(raw)) {
    return raw;
  }
  return null;
}

function buildRunState(events: RunEventRecord[]): {
  lanes: ClaimLaneState[];
  failures: JobFailureState[];
} {
  const lanes = new Map<string, ClaimLaneState>();
  const failures: JobFailureState[] = [];

  const ensureLane = (claimId: string) => {
    let lane = lanes.get(claimId);
    if (!lane) {
      lane = {
        claimId,
        phase: "pending",
        network: "pending",
        phaseANetwork: "pending",
        phaseACacheHit: false,
        argv: [],
        cpuSamples: [],
        memSamples: [],
        elapsedS: null,
        elapsedFromTimestamps: false,
        firstEventMs: null,
        lastEventMs: null,
        timeoutS: null,
        logs: [],
        verdict: null,
        reasonCode: null,
      };
      lanes.set(claimId, lane);
    }
    return lane;
  };

  for (const evt of events) {
    const payload = asPayloadObject(evt.payload);
    const eventTs =
      typeof evt.ts === "string"
        ? evt.ts
        : typeof evt.timestamp === "string"
          ? evt.timestamp
          : "";

    if (evt.type === "job_failed") {
      failures.push({
        seq: evt.seq,
        errorCode: typeof payload.error_code === "string" ? payload.error_code : "JOB_FAILED",
        detail: typeof payload.detail === "string" ? payload.detail : "Run failed without detail.",
        timestamp: eventTs,
      });
      continue;
    }

    const cid = typeof evt.claim_id === "string" && evt.claim_id.length > 0 ? evt.claim_id : "job";
    const lane = ensureLane(cid);

    const parsedMs = eventTs ? Date.parse(eventTs) : Number.NaN;
    if (Number.isFinite(parsedMs)) {
      lane.firstEventMs =
        lane.firstEventMs === null ? parsedMs : Math.min(lane.firstEventMs, parsedMs);
      lane.lastEventMs =
        lane.lastEventMs === null ? parsedMs : Math.max(lane.lastEventMs, parsedMs);
    }

    if (evt.type === "phase_started") {
      const phase = typeof payload.phase === "string" ? payload.phase : "";
      const net = payload.network === "none" || payload.network === "allowlist" ? payload.network : null;
      if (phase === "A_install") {
        lane.phase = "A_install";
        if (net !== null) {
          lane.network = net;
          lane.phaseANetwork = net;
        }
      } else if (phase === "B_run") {
        lane.phase = "B_run";
        if (net !== null) {
          lane.network = net;
        }
      } else if (net !== null) {
        lane.network = net;
      }
    } else if (evt.type === "claim_started") {
      if (Array.isArray(payload.argv)) {
        lane.argv = payload.argv.filter((part): part is string => typeof part === "string");
      }
    } else if (evt.type === "resource_sample") {
      const cpu = asFiniteNumber(payload.cpu_pct);
      const mem = asFiniteNumber(payload.mem_mb);
      const elapsed = asFiniteNumber(payload.elapsed_s);
      const timeout = asFiniteNumber(payload.timeout_s);
      if (cpu !== null) {
        lane.cpuSamples.push(cpu);
      }
      if (mem !== null) {
        lane.memSamples.push(mem);
      }
      if (elapsed !== null) {
        lane.elapsedS = lane.elapsedS === null ? elapsed : Math.max(lane.elapsedS, elapsed);
      }
      if (timeout !== null && timeout > 0) {
        lane.timeoutS = timeout;
      }
    } else if (evt.type === "log_line") {
      const lineText = typeof payload.line === "string" ? payload.line : "";
      if (lineText.includes("[phase_a] cache hit")) {
        lane.phaseACacheHit = true;
      }
      lane.logs.push({
        seq: evt.seq,
        timestamp: eventTs,
        stream: typeof payload.stream === "string" ? payload.stream : "stdout",
        line: lineText,
      });
    } else if (evt.type === "verdict_ready") {
      lane.phase = "done";
      if (typeof payload.verdict === "string") {
        lane.verdict = payload.verdict as Verdict["verdict"];
      }
      if (typeof payload.reason_code === "string") {
        lane.reasonCode = payload.reason_code as Verdict["reason_code"];
      }
    }
  }

  const laneList = Array.from(lanes.values());
  for (const lane of laneList) {
    if (
      lane.elapsedS === null &&
      lane.firstEventMs !== null &&
      lane.lastEventMs !== null &&
      lane.lastEventMs >= lane.firstEventMs &&
      lane.lastEventMs > lane.firstEventMs
    ) {
      lane.elapsedS = (lane.lastEventMs - lane.firstEventMs) / 1000;
      lane.elapsedFromTimestamps = true;
    }
  }

  return { lanes: laneList, failures };
}

export function LiveRunPage() {
  const { jobId = "demo-mismatch-002" } = useParams();
  const [refreshKey, setRefreshKey] = useState(0);
  const [liveAnnouncement, setLiveAnnouncement] = useState("");
  const lastAnnounceRef = useRef<number>(0);

  useEffect(() => {
    const handler = () => setRefreshKey((n) => n + 1);
    window.addEventListener("mesh:demo-state-change", handler);
    return () => window.removeEventListener("mesh:demo-state-change", handler);
  }, []);

  const { events, connectionState, lastError, retry } = useJobEventStream(jobId, refreshKey);
  const [runnerKind, setRunnerKind] = useState<string | null>(null);
  const [jobState, setJobState] = useState<string | null>(null);
  const demoMode = isDemoModeEnabled();

  useEffect(() => {
    if (demoMode) {
      setRunnerKind(null);
      setJobState(null);
      return;
    }
    let active = true;
    void apiFetchJson<JobRecordView>(`/jobs/${jobId}`)
      .then((rec) => {
        if (active) {
          setRunnerKind(rec.runner_kind ?? "unknown");
          setJobState(rec.state ?? null);
        }
      })
      .catch(() => {
        if (active) {
          setRunnerKind("unknown");
          setJobState(null);
        }
      });
    return () => {
      active = false;
    };
  }, [demoMode, jobId, refreshKey]);

  const { lanes, failures } = useMemo(() => buildRunState(events), [events]);

  // Throttled polite live region (at most 1 announcement every 1.5s).
  useEffect(() => {
    if (lanes.length === 0) {
      return;
    }
    const now = Date.now();
    if (now - lastAnnounceRef.current < 1500) {
      return;
    }
    const active = lanes[lanes.length - 1]!;
    lastAnnounceRef.current = now;
    setLiveAnnouncement(
      `Claim ${active.claimId}: phase ${active.phase}, network ${active.network}, ${active.logs.length} log line(s)${active.verdict ? `, verdict ${active.verdict}` : ""}.`,
    );
  }, [lanes]);

  if (connectionState === "error" && events.length === 0) {
    return (
      <BackendDownState
        onRetry={retry}
        onUseDemo={
          isDemoModeEnabled()
            ? () => {
                setBackendDownSimulated(false);
                window.dispatchEvent(new CustomEvent("mesh:demo-state-change"));
              }
            : undefined
        }
      />
    );
  }

  const nothingWasRun = jobState === "REPORTED" && runnerKind === "none";
  if (nothingWasRun) {
    return (
      <div className="flex flex-col gap-5">
        <DataModeBanner context="run status" />
        <Card>
          <CardContent className="flex flex-col items-center gap-3 py-10 text-center">
            <ShieldCheck className="h-6 w-6 text-[var(--ink-secondary)]" aria-hidden="true" />
            <p className="text-sm font-medium text-[var(--ink-primary)]">
              Nothing was run: no public repository was linked.
            </p>
            <p className="max-w-md text-xs text-[var(--ink-secondary)]">
              Provide a public GitHub repository URL and submit again to run verification.
            </p>
            <div className="flex flex-wrap items-center justify-center gap-2">
              <Button asChild size="sm" variant="default">
                <Link to={`/jobs/${jobId}/report`}>View report</Link>
              </Button>
              <Button asChild size="sm" variant="outline">
                <Link to={`/jobs/${jobId}/results`}>View results</Link>
              </Button>
            </div>
          </CardContent>
        </Card>
      </div>
    );
  }

  const anyPhaseB = lanes.some((l) => l.phase === "B_run" || l.network === "none");

  return (
    <div className="flex flex-col gap-5">
      {/* Throttled polite live region for screen readers */}
      <p aria-live="polite" className="sr-only">
        {liveAnnouncement}
      </p>

      <DataModeBanner context="run events" />

      {!demoMode && runnerKind !== null && (
        <RunnerProvenanceBanner runnerKind={runnerKind} contextLabel="run events" />
      )}

      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h2 className="font-[var(--font-serif)] text-xl font-medium text-[var(--ink-primary)]">
            Sandbox execution
          </h2>
          <p className="mt-0.5 text-xs text-[var(--ink-secondary)]">
            Full state is rebuilt from replayed event history on reload. SSE upgrades automatically;
            2 s polling is the fallback.
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <span
            data-testid="connection-status"
            className="inline-flex items-center gap-1.5 rounded-[var(--radius-sm)] border border-[var(--border-hairline)] bg-[var(--bg-surface)] px-2.5 py-1 font-mono-tabular text-[11px] text-[var(--ink-secondary)]"
          >
            {connectionState === "reconnecting" ? (
              <>
                <RefreshCw className="h-3 w-3 motion-safe:animate-spin" aria-hidden="true" />
                Reconnecting (polling fallback)…
              </>
            ) : connectionState === "live" ? (
              <>
                <Radio className="h-3 w-3 text-[var(--verdict-match-fg)]" aria-hidden="true" />
                SSE live stream
              </>
            ) : connectionState === "polling" ? (
              <>
                <Clock className="h-3 w-3 text-[var(--accent)]" aria-hidden="true" />
                Polling every 2 s
              </>
            ) : (
              <>
                <Clock className="h-3 w-3" aria-hidden="true" />
                Connecting…
              </>
            )}
          </span>

          {anyPhaseB && (
            <span
              data-testid="global-network-none"
              className="inline-flex items-center gap-1.5 rounded-[var(--radius-pill)] border border-[var(--verdict-match-border)] bg-[var(--verdict-match-bg)] px-3 py-1 font-mono-tabular text-xs font-medium text-[var(--verdict-match-fg)]"
            >
              <WifiOff className="h-3.5 w-3.5" aria-hidden="true" />
              network: none
            </span>
          )}
        </div>
      </div>

      {connectionState === "reconnecting" && (
        <div
          role="status"
          className="flex flex-wrap items-center justify-between gap-2 rounded-[var(--radius-sm)] border border-[var(--verdict-mismatch-border)] bg-[var(--verdict-mismatch-bg)] px-3.5 py-2.5 text-xs text-[var(--verdict-mismatch-fg)]"
        >
          <span>
            Live stream disconnected — reconnecting and falling back to 2 s history polling.
            {lastError ? ` (${lastError})` : ""}
          </span>
          <Button type="button" variant="outline" size="sm" onClick={retry}>
            Reconnect now
          </Button>
        </div>
      )}

      {failures.length > 0 && (
        <div
          role="alert"
          data-testid="job-failed-banner"
          className="flex flex-col gap-1 rounded-[var(--radius-sm)] border border-[var(--verdict-build-border)] bg-[var(--verdict-build-bg)] px-3.5 py-2.5 text-xs text-[var(--verdict-build-fg)]"
        >
          {failures.map((failure) => (
            <p key={failure.seq} className="break-words">
              <strong className="font-mono-tabular font-medium">{failure.errorCode}:</strong>{" "}
              {failure.detail}
            </p>
          ))}
        </div>
      )}

      {lanes.length === 0 ? (
        <Card>
          <CardContent className="flex flex-col items-center gap-3 py-10 text-center">
            <ShieldCheck className="h-6 w-6 text-[var(--ink-secondary)]" aria-hidden="true" />
            <p className="text-sm font-medium text-[var(--ink-primary)]">
              No sandbox run events recorded yet
            </p>
            <p className="max-w-md text-xs text-[var(--ink-secondary)]">
              Approve claims on the Review tab first, or check Results for skipped items.
            </p>
            <Button asChild size="sm" variant="outline">
              <Link to={`/jobs/${jobId}/review`}>Go to Review</Link>
            </Button>
          </CardContent>
        </Card>
      ) : (
        lanes.map((lane) => {
          const hasTimeout = lane.timeoutS !== null && lane.timeoutS > 0;
          const hasElapsed = lane.elapsedS !== null;
          const elapsedPct =
            hasTimeout && hasElapsed
              ? Math.min(100, Math.round((lane.elapsedS! / lane.timeoutS!) * 100))
              : 0;
          const elapsedLabel = hasElapsed
            ? `${lane.elapsedS!.toFixed(1)} s${lane.elapsedFromTimestamps ? " (from timestamps)" : ""}`
            : "not recorded";
          const hasAnyMetrics = lane.cpuSamples.length > 0 || lane.memSamples.length > 0;
          const phaseANetLabel =
            lane.phaseANetwork === "none"
              ? "network: none"
              : lane.phaseANetwork === "allowlist"
                ? "network: allowlist"
                : "network: pending";
          const phaseALabel =
            lane.phaseACacheHit && lane.phaseANetwork === "none"
              ? "Phase A · cached (network: none)"
              : `Phase A · install (${phaseANetLabel})`;
          return (
            <Card key={lane.claimId} data-testid={`claim-lane-${lane.claimId}`}>
              <CardHeader className="flex flex-row flex-wrap items-start justify-between gap-3">
                <div className="min-w-0">
                  <CardTitle className="font-mono-tabular text-sm font-medium break-all">
                    {lane.claimId}
                  </CardTitle>
                  <div className="mt-2 flex flex-wrap items-center gap-2 text-xs">
                    <span
                      className={`inline-flex items-center gap-1 rounded-[var(--radius-sm)] border px-2 py-0.5 font-mono-tabular text-[11px] ${
                        lane.phase === "A_install"
                          ? "border-[var(--accent)] bg-[var(--accent-subtle)] text-[var(--accent)]"
                          : "border-[var(--border-hairline)] bg-[var(--bg-canvas)] text-[var(--ink-secondary)]"
                      }`}
                    >
                      <Lock className="h-3 w-3" aria-hidden="true" />
                      {phaseALabel}
                    </span>
                    <ArrowRight className="h-3 w-3 text-[var(--ink-secondary)]" aria-hidden="true" />
                    <span
                      className={`inline-flex items-center gap-1 rounded-[var(--radius-sm)] border px-2 py-0.5 font-mono-tabular text-[11px] font-medium ${
                        lane.phase === "B_run" || (lane.phase === "done" && lane.network === "none")
                          ? "border-[var(--verdict-match-border)] bg-[var(--verdict-match-bg)] text-[var(--verdict-match-fg)]"
                          : "border-[var(--border-hairline)] bg-[var(--bg-canvas)] text-[var(--ink-secondary)]"
                      }`}
                    >
                      <WifiOff className="h-3 w-3" aria-hidden="true" />
                      Phase B · run (network: none)
                    </span>
                  </div>
                  {lane.argv.length > 0 && (
                    <p
                      data-testid="claim-started-argv"
                      className="mt-2 break-all rounded-[var(--radius-sm)] border border-[var(--border-hairline)] bg-[var(--bg-canvas)] px-2.5 py-1.5 font-mono-tabular text-[11px] text-[var(--ink-primary)]"
                    >
                      $ {lane.argv.join(" ")}
                    </p>
                  )}
                </div>

                {lane.verdict && (
                  <VerdictBadge
                    verdict={lane.verdict}
                    reasonCode={lane.reasonCode ?? undefined}
                    compact
                  />
                )}
              </CardHeader>

              <CardContent className="flex flex-col gap-4">
                {/* Elapsed vs timeout bar */}
                <div className="flex flex-col gap-1">
                  <div className="flex items-center justify-between text-xs">
                    <span className="text-[var(--ink-secondary)]">Elapsed vs timeout</span>
                    <span className="font-mono-tabular text-[var(--ink-primary)]">
                      {elapsedLabel} / {hasTimeout ? `${lane.timeoutS} s` : "—"}
                    </span>
                  </div>
                  {hasTimeout && hasElapsed && (
                    <div
                      role="progressbar"
                      aria-label="Elapsed runtime against timeout"
                      aria-valuemin={0}
                      aria-valuemax={lane.timeoutS!}
                      aria-valuenow={Math.round(lane.elapsedS!)}
                      className="h-2 w-full overflow-hidden rounded-full bg-[var(--bg-subtle)]"
                    >
                      <div
                        className="h-full bg-[var(--accent)]"
                        style={{ width: `${Math.max(lane.elapsedS! > 0 ? 2 : 0, elapsedPct)}%` }}
                      />
                    </div>
                  )}
                </div>

                {/* CPU & Memory sparklines */}
                {hasAnyMetrics ? (
                  <div className="grid gap-3 sm:grid-cols-2">
                    <Sparkline label="CPU usage" values={lane.cpuSamples} unit="%" maxHint={100} />
                    <Sparkline label="Memory usage" values={lane.memSamples} unit="MB" />
                  </div>
                ) : (
                  <p
                    data-testid="resource-samples-empty"
                    className="rounded-[var(--radius-sm)] border border-[var(--border-hairline)] bg-[var(--bg-canvas)] px-3 py-2.5 text-xs text-[var(--ink-secondary)]"
                  >
                    CPU and memory usage: <span className="font-mono-tabular">not recorded for this run</span>.
                  </p>
                )}

                {/* Virtualised log viewer */}
                <VirtualLogViewer
                  lines={lane.logs}
                  label={`Logs for ${lane.claimId}`}
                />
              </CardContent>
            </Card>
          );
        })
      )}
    </div>
  );
}
