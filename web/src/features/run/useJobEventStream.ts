import { useEffect, useRef, useState } from "react";
import { apiFetchJson } from "@/api/client";
import { getApiBaseUrl } from "@/api/mode";
import type { RunEventRecord } from "@/api/runs";

const NAMED_SSE_EVENTS = [
  "phase_started",
  "claim_started",
  "resource_sample",
  "log_line",
  "verdict_ready",
  "job_failed",
] as const;

export type StreamConnectionState = "connecting" | "live" | "reconnecting" | "polling" | "error";

export interface UseJobEventStreamResult {
  events: RunEventRecord[];
  connectionState: StreamConnectionState;
  lastError: string | null;
  retry: () => void;
}

const POLL_INTERVAL_MS = 2000;

function mergeEvents(prev: RunEventRecord[], incoming: RunEventRecord[]): RunEventRecord[] {
  if (incoming.length === 0) {
    return prev;
  }
  const bySeq = new Map<number, RunEventRecord>();
  for (const e of prev) {
    bySeq.set(e.seq, e);
  }
  for (const e of incoming) {
    bySeq.set(e.seq, e);
  }
  return Array.from(bySeq.values()).sort((a, b) => a.seq - b.seq);
}

export function useJobEventStream(jobId: string, refreshKey = 0): UseJobEventStreamResult {
  const [events, setEvents] = useState<RunEventRecord[]>([]);
  const [connectionState, setConnectionState] = useState<StreamConnectionState>("connecting");
  const [lastError, setLastError] = useState<string | null>(null);
  const [manualTick, setManualTick] = useState(0);
  const lastSeqRef = useRef<number>(-1);

  useEffect(() => {
    let cancelled = false;
    let pollTimer: number | null = null;
    let es: EventSource | null = null;

    setEvents([]);
    setLastError(null);
    setConnectionState("connecting");
    lastSeqRef.current = -1;

    const startPolling = async (initialState: StreamConnectionState) => {
      if (cancelled) {
        return;
      }
      setConnectionState(initialState);
      const pollOnce = async () => {
        if (cancelled) {
          return;
        }
        try {
          const qs = lastSeqRef.current >= 0 ? `?since_seq=${lastSeqRef.current}` : "";
          const data = await apiFetchJson<{ events: RunEventRecord[] }>(
            `/jobs/${jobId}/events${qs}`,
          );
          if (cancelled) {
            return;
          }
          if (data.events.length > 0) {
            lastSeqRef.current = Math.max(
              lastSeqRef.current,
              ...data.events.map((e) => e.seq),
            );
            setEvents((prev) => mergeEvents(prev, data.events));
          }
          setLastError(null);
          setConnectionState("polling");
        } catch (err) {
          if (!cancelled) {
            setLastError(err instanceof Error ? err.message : "Could not reach event stream.");
            setConnectionState("error");
          }
        }
        if (!cancelled) {
          pollTimer = window.setTimeout(() => void pollOnce(), POLL_INTERVAL_MS);
        }
      };
      await pollOnce();
    };

    // First do a full history replay via REST so reload always rebuilds full state cleanly.
    const bootstrap = async () => {
      try {
        const data = await apiFetchJson<{ events: RunEventRecord[] }>(`/jobs/${jobId}/events`);
        if (cancelled) {
          return;
        }
        if (data.events.length > 0) {
          lastSeqRef.current = Math.max(...data.events.map((e) => e.seq));
          setEvents(mergeEvents([], data.events));
        }
        setLastError(null);
      } catch (err) {
        if (!cancelled) {
          setLastError(err instanceof Error ? err.message : "Could not load run events.");
          setConnectionState("reconnecting");
        }
      }

      if (cancelled) {
        return;
      }

      // Upgrade to Server-Sent Events when available; fall back to 2 s polling on error.
      if (typeof window !== "undefined" && typeof window.EventSource === "function") {
        try {
          es = new window.EventSource(`${getApiBaseUrl()}/jobs/${jobId}/events/stream?follow=true`);
          const handleFrame = (msg: MessageEvent<string>) => {
            if (cancelled) {
              return;
            }
            try {
              const parsed = JSON.parse(msg.data) as unknown;
              if (
                parsed !== null &&
                typeof parsed === "object" &&
                !Array.isArray(parsed) &&
                typeof (parsed as RunEventRecord).seq === "number" &&
                Number.isFinite((parsed as RunEventRecord).seq)
              ) {
                const record = parsed as RunEventRecord;
                lastSeqRef.current = Math.max(lastSeqRef.current, record.seq);
                setEvents((prev) => mergeEvents(prev, [record]));
              }
            } catch {
              // Ignore malformed event frames safely.
            }
          };
          es.onopen = () => {
            if (!cancelled) {
              setConnectionState("live");
              setLastError(null);
            }
          };
          es.onmessage = handleFrame;
          for (const eventName of NAMED_SSE_EVENTS) {
            es.addEventListener(eventName, handleFrame as EventListener);
          }
          es.onerror = () => {
            if (cancelled) {
              return;
            }
            es?.close();
            es = null;
            void startPolling("reconnecting");
          };
          return;
        } catch {
          es = null;
        }
      }

      void startPolling("polling");
    };

    void bootstrap();

    return () => {
      cancelled = true;
      es?.close();
      if (pollTimer !== null) {
        window.clearTimeout(pollTimer);
      }
    };
  }, [jobId, refreshKey, manualTick]);

  return {
    events,
    connectionState,
    lastError,
    retry: () => setManualTick((n) => n + 1),
  };
}
