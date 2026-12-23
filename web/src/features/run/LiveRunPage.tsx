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

interface ClaimLaneState {
  claimId: string;
  phase: "pending" | "A_install" | "B_run" | "done";
  network: "none" | "allowlist" | "pending";
  cpuSamples: number[];
  memSamples: number[];
  elapsedS: number;
  timeoutS: number;
  logs: LogLineEntry[];
  verdict: Verdict["verdict"] | null;
  reasonCode: Verdict["reason_code"] | null;
}

function buildClaimLanes(events: RunEventRecord[]): ClaimLaneState[] {
  const lanes = new Map<string, ClaimLaneState>();

  const ensureLane = (claimId: string) => {
    let lane = lanes.get(claimId);
    if (!lane) {
      lane = {
        claimId,
        phase: "pending",
        network: "pending",
        cpuSamples: [],
        memSamples: [],
        elapsedS: 0,
        timeoutS: 600,
        logs: [],
        verdict: null,
        reasonCode: null,
      };
      lanes.set(claimId, lane);
    }
    return lane;
  };

  for (const evt of events) {
    const cid = evt.claim_id ?? "job";
    const lane = ensureLane(cid);

    if (evt.type === "phase_started") {
      const phase = String(evt.payload.phase ?? "");
      const net = String(evt.payload.network ?? "");
      if (phase === "A_install") {
        lane.phase = "A_install";
        lane.network = "allowlist";
      } else if (phase === "B_run") {
        lane.phase = "B_run";
        lane.network = "none";
      } else if (net === "none" || net === "allowlist") {
        lane.network = net;
      }
    } else if (evt.type === "resource_sample") {
      const cpu = Number(evt.payload.cpu_pct ?? 0);
      const mem = Number(evt.payload.mem_mb ?? 0);
      const elapsed = Number(evt.payload.elapsed_s ?? lane.elapsedS);
      const timeout = Number(evt.payload.timeout_s ?? lane.timeoutS);
      lane.cpuSamples.push(cpu);
      lane.memSamples.push(mem);
      lane.elapsedS = Math.max(lane.elapsedS, elapsed);
      lane.timeoutS = timeout > 0 ? timeout : 600;
    } else if (evt.type === "log_line") {
      lane.logs.push({
        seq: evt.seq,
        timestamp: evt.timestamp,
        stream: String(evt.payload.stream ?? "stdout"),
        line: String(evt.payload.line ?? ""),
      });
    } else if (evt.type === "verdict_ready") {
      lane.phase = "done";
      if (typeof evt.payload.verdict === "string") {
        lane.verdict = evt.payload.verdict as Verdict["verdict"];
      }
      if (typeof evt.payload.reason_code === "string") {
        lane.reasonCode = evt.payload.reason_code as Verdict["reason_code"];
      }
    }
  }

  return Array.from(lanes.values());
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
  const demoMode = isDemoModeEnabled();

  useEffect(() => {
    if (demoMode) {
      setRunnerKind(null);
      return;
    }
    let active = true;
    void apiFetchJson<JobRecordView>(`/jobs/${jobId}`)
      .then((rec) => {
        if (active) {
          setRunnerKind(rec.runner_kind ?? "unknown");
        }
      })
      .catch(() => {
        if (active) {
          setRunnerKind("unknown");
        }
      });
    return () => {
      active = false;
    };
  }, [demoMode, jobId, refreshKey]);

  const lanes = useMemo(() => buildClaimLanes(events), [events]);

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

  const anyPhaseB = lanes.some((l) => l.phase === "B_run" || l.network === "none");

  return (
    <div className="flex flex-col gap-5">
      {/* Throttled polite live region for screen readers */}
      <p aria-live="polite" className="sr-only">
        {liveAnnouncement}
      </p>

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
          const elapsedPct = Math.min(
            100,
            Math.round((lane.elapsedS / Math.max(1, lane.timeoutS)) * 100),
          );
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
                      Phase A · install (network: allowlist)
                    </span>
                    <ArrowRight className="h-3 w-3 text-[var(--ink-secondary)]" aria-hidden="true" />
                    <span
                      className={`inline-flex items-center gap-1 rounded-[var(--radius-sm)] border px-2 py-0.5 font-mono-tabular text-[11px] font-medium ${
                        lane.network === "none"
                          ? "border-[var(--verdict-match-border)] bg-[var(--verdict-match-bg)] text-[var(--verdict-match-fg)]"
                          : "border-[var(--border-hairline)] bg-[var(--bg-canvas)] text-[var(--ink-secondary)]"
                      }`}
                    >
                      <WifiOff className="h-3 w-3" aria-hidden="true" />
                      Phase B · run (network: none)
                    </span>
                  </div>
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
                      {lane.elapsedS.toFixed(1)} s / {lane.timeoutS} s
                    </span>
                  </div>
                  <div
                    role="progressbar"
                    aria-label="Elapsed runtime against timeout"
                    aria-valuemin={0}
                    aria-valuemax={lane.timeoutS}
                    aria-valuenow={Math.round(lane.elapsedS)}
                    className="h-2 w-full overflow-hidden rounded-full bg-[var(--bg-subtle)]"
                  >
                    <div
                      className="h-full bg-[var(--accent)]"
                      style={{ width: `${Math.max(lane.elapsedS > 0 ? 2 : 0, elapsedPct)}%` }}
                    />
                  </div>
                </div>

                {/* CPU & Memory sparklines */}
                <div className="grid gap-3 sm:grid-cols-2">
                  <Sparkline label="CPU usage" values={lane.cpuSamples} unit="%" maxHint={100} />
                  <Sparkline label="Memory usage" values={lane.memSamples} unit="MB" />
                </div>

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
