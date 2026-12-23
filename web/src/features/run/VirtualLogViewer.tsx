import { useEffect, useId, useMemo, useRef, useState } from "react";
import { Check, Copy, Pause, Play, Search } from "lucide-react";
import { Button } from "@/components/ui/button";

export interface LogLineEntry {
  seq: number;
  timestamp?: string | null;
  stream?: string | null;
  line?: string | null;
}

function formatLogTime(raw: string | null | undefined): string {
  if (typeof raw !== "string") {
    return "—";
  }
  const trimmed = raw.trim();
  if (trimmed.length >= 19 && (trimmed[10] === "T" || trimmed[10] === " ")) {
    return trimmed.slice(11, 19);
  }
  return trimmed.length > 0 ? trimmed : "—";
}

const ROW_HEIGHT = 22;
const VIEWPORT_HEIGHT = 264;
const OVERSCAN = 8;

export function VirtualLogViewer({
  lines,
  label = "Sandbox log output",
}: {
  lines: LogLineEntry[];
  label?: string;
}) {
  const searchId = useId();
  const scrollRef = useRef<HTMLDivElement | null>(null);
  const [paused, setPaused] = useState(false);
  const [query, setQuery] = useState("");
  const [copied, setCopied] = useState(false);
  const [scrollTop, setScrollTop] = useState(0);

  const trimmedQuery = query.trim().toLowerCase();
  const filtered = useMemo(() => {
    if (!trimmedQuery) {
      return lines;
    }
    return lines.filter((item) =>
      (typeof item.line === "string" ? item.line : "").toLowerCase().includes(trimmedQuery),
    );
  }, [lines, trimmedQuery]);

  // Auto-scroll to newest line unless paused by the user.
  useEffect(() => {
    if (paused || !scrollRef.current) {
      return;
    }
    const el = scrollRef.current;
    el.scrollTop = el.scrollHeight;
    setScrollTop(el.scrollTop);
  }, [filtered.length, paused]);

  const totalHeight = filtered.length * ROW_HEIGHT;
  const startIndex = Math.max(0, Math.floor(scrollTop / ROW_HEIGHT) - OVERSCAN);
  const visibleCount = Math.ceil(VIEWPORT_HEIGHT / ROW_HEIGHT) + OVERSCAN * 2;
  const endIndex = Math.min(filtered.length, startIndex + visibleCount);
  const visibleLines = filtered.slice(startIndex, endIndex);

  const handleCopy = async () => {
    const text = filtered
      .map(
        (l) =>
          `[${typeof l.timestamp === "string" && l.timestamp ? l.timestamp : "—"}] [${typeof l.stream === "string" && l.stream ? l.stream : "stdout"}] ${typeof l.line === "string" ? l.line : ""}`,
      )
      .join("\n");
    try {
      await navigator.clipboard.writeText(text);
      setCopied(true);
      window.setTimeout(() => setCopied(false), 1800);
    } catch {
      // Clipboard may be unavailable in restricted contexts.
    }
  };

  return (
    <div className="flex flex-col gap-2">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="relative flex min-w-[200px] flex-1 items-center sm:max-w-xs">
          <Search
            className="pointer-events-none absolute left-2.5 h-3.5 w-3.5 text-[var(--ink-secondary)]"
            aria-hidden="true"
          />
          <label htmlFor={searchId} className="sr-only">
            Search log lines
          </label>
          <input
            id={searchId}
            type="search"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder="Search logs…"
            className="h-8 w-full rounded-[var(--radius-sm)] border border-[var(--border-strong)] bg-[var(--bg-canvas)] pl-8 pr-2.5 font-mono-tabular text-xs text-[var(--ink-primary)] placeholder:text-[var(--ink-secondary)] focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[var(--accent)]"
          />
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <span className="font-mono-tabular text-[11px] text-[var(--ink-secondary)]">
            {trimmedQuery
              ? `${filtered.length} match${filtered.length === 1 ? "" : "es"}`
              : `${lines.length} line${lines.length === 1 ? "" : "s"}`}
          </span>
          <Button
            type="button"
            variant="outline"
            size="sm"
            onClick={() => setPaused((p) => !p)}
            aria-pressed={paused}
            className="h-8 gap-1.5 text-xs"
          >
            {paused ? (
              <>
                <Play className="h-3 w-3" aria-hidden="true" />
                Resume auto-scroll
              </>
            ) : (
              <>
                <Pause className="h-3 w-3" aria-hidden="true" />
                Pause auto-scroll
              </>
            )}
          </Button>
          <Button
            type="button"
            variant="outline"
            size="sm"
            onClick={() => void handleCopy()}
            className="h-8 gap-1.5 text-xs"
          >
            {copied ? (
              <>
                <Check className="h-3 w-3" aria-hidden="true" />
                Copied
              </>
            ) : (
              <>
                <Copy className="h-3 w-3" aria-hidden="true" />
                Copy logs
              </>
            )}
          </Button>
        </div>
      </div>

      {/* Windowed scroll container — renders strictly plain escaped text nodes */}
      <div
        ref={scrollRef}
        role="log"
        aria-label={label}
        tabIndex={0}
        onScroll={(e) => setScrollTop(e.currentTarget.scrollTop)}
        className="relative overflow-auto rounded-[var(--radius-sm)] border border-[var(--border-hairline)] bg-[var(--bg-canvas)] font-mono-tabular text-[11px] text-[var(--ink-primary)] focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[var(--accent)]"
        style={{ height: VIEWPORT_HEIGHT }}
      >
        {filtered.length === 0 ? (
          <p className="px-3 py-6 text-center text-xs text-[var(--ink-secondary)]">
            {lines.length === 0 ? "No log lines recorded yet." : "No log lines match your search."}
          </p>
        ) : (
          <div style={{ height: totalHeight, position: "relative", minWidth: "100%" }}>
            {visibleLines.map((item, offset) => {
              const rowIndex = startIndex + offset;
              const isStderr = item.stream === "stderr";
              const safeLine = typeof item.line === "string" ? item.line : "";
              return (
                <div
                  key={`${item.seq}-${rowIndex}`}
                  data-testid="log-line-row"
                  style={{
                    position: "absolute",
                    top: rowIndex * ROW_HEIGHT,
                    left: 0,
                    right: 0,
                    height: ROW_HEIGHT,
                  }}
                  className={`flex items-center gap-2 whitespace-nowrap px-3 leading-[22px] ${
                    isStderr
                      ? "bg-[var(--verdict-build-bg)] text-[var(--verdict-build-fg)]"
                      : "text-[var(--ink-primary)]"
                  }`}
                >
                  <span className="w-8 shrink-0 text-right text-[var(--ink-secondary)]">
                    {item.seq}
                  </span>
                  <span className="shrink-0 text-[var(--ink-secondary)]">
                    {formatLogTime(item.timestamp)}
                  </span>
                  <span>{safeLine}</span>
                </div>
              );
            })}
          </div>
        )}
      </div>
    </div>
  );
}
