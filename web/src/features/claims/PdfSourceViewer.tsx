import { useEffect, useRef, useState } from "react";
import * as pdfjsLib from "pdfjs-dist";
import pdfWorkerUrl from "pdfjs-dist/build/pdf.worker.min.mjs?url";
import { AlertCircle, FileText, MapPin } from "lucide-react";
import { getApiBaseUrl } from "@/api/mode";
import type { PdfCellHint } from "@/api/jobs";
import { LatexTablePreview } from "./LatexTablePreview";

pdfjsLib.GlobalWorkerOptions.workerSrc = pdfWorkerUrl;

interface HighlightRect {
  x: number;
  y: number;
  w: number;
  h: number;
  approximate: boolean;
}

export interface PdfSourceViewerProps {
  jobId: string;
  hint: PdfCellHint;
}

export default function PdfSourceViewer({ jobId, hint }: PdfSourceViewerProps) {
  const canvasRef = useRef<HTMLCanvasElement | null>(null);
  const [status, setStatus] = useState<"loading" | "ready" | "error">("loading");
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [highlight, setHighlight] = useState<HighlightRect | null>(null);
  const [usedFallback, setUsedFallback] = useState<boolean>(!hint.bbox);
  const [pageInfo, setPageInfo] = useState<{ current: number; total: number }>({
    current: hint.page_number || 1,
    total: 1,
  });

  useEffect(() => {
    let cancelled = false;
    let renderTask: { cancel?: () => void } | null = null;
    let loadingTask: pdfjsLib.PDFDocumentLoadingTask | null = null;

    async function loadAndRender() {
      setStatus("loading");
      setErrorMsg(null);
      setHighlight(null);
      setUsedFallback(!hint.bbox);

      try {
        const res = await fetch(`${getApiBaseUrl()}/jobs/${jobId}/source/pdf`, {
          headers: { Accept: "application/pdf" },
        });
        if (!res.ok) {
          throw new Error(
            res.status === 404
              ? "PDF preview unavailable for this job (no stored PDF returned by API)."
              : `PDF preview unavailable (HTTP ${res.status}).`,
          );
        }
        const buffer = await res.arrayBuffer();
        if (cancelled) {
          return;
        }

        loadingTask = pdfjsLib.getDocument({ data: buffer });
        const doc = await loadingTask.promise;
        if (cancelled) {
          return;
        }

        const safePageNum = Math.max(1, Math.min(hint.page_number || 1, doc.numPages));
        setPageInfo({ current: safePageNum, total: doc.numPages });

        const page = await doc.getPage(safePageNum);
        const baseViewport = page.getViewport({ scale: 1 });
        const targetWidth = 520;
        const scale = Math.min(1.6, targetWidth / Math.max(1, baseViewport.width));
        const viewport = page.getViewport({ scale });

        const canvas = canvasRef.current;
        if (!canvas || cancelled) {
          return;
        }
        canvas.width = Math.ceil(viewport.width);
        canvas.height = Math.ceil(viewport.height);
        const ctx = canvas.getContext("2d");
        if (!ctx) {
          throw new Error("Canvas 2D context unavailable.");
        }

        renderTask = page.render({ canvasContext: ctx, viewport, canvas });
        await (renderTask as { promise: Promise<void> }).promise;
        if (cancelled) {
          return;
        }

        if (hint.bbox && hint.bbox.length === 4) {
          // Exact bounding box provided by API: map PDF user-space points to canvas px.
          const [bx0, by0, bx1, by1] = hint.bbox;
          const p0 = viewport.convertToViewportPoint(bx0, by0);
          const p1 = viewport.convertToViewportPoint(bx1, by1);
          const vx0 = p0[0] ?? 0;
          const vy0 = p0[1] ?? 0;
          const vx1 = p1[0] ?? 0;
          const vy1 = p1[1] ?? 0;
          const x = Math.min(vx0, vx1);
          const y = Math.min(vy0, vy1);
          setHighlight({
            x,
            y,
            w: Math.max(12, Math.abs(vx1 - vx0)),
            h: Math.max(12, Math.abs(vy1 - vy0)),
            approximate: false,
          });
          setUsedFallback(false);
        } else {
          // Fallback: match text token inside the PDF text layer and mark approximate.
          setUsedFallback(true);
          const textContent = await page.getTextContent();
          const needle = hint.match_text.trim();
          let foundRect: HighlightRect | null = null;
          if (needle) {
            for (const item of textContent.items) {
              if (!("str" in item) || !item.str.includes(needle)) {
                continue;
              }
              const tx = pdfjsLib.Util.transform(viewport.transform, item.transform);
              const x = tx[4] ?? 0;
              const y = (tx[5] ?? 0) - Math.max(10, item.height * scale);
              foundRect = {
                x: Math.max(0, x - 3),
                y: Math.max(0, y - 2),
                w: Math.max(24, item.width * scale + 6),
                h: Math.max(16, item.height * scale + 6),
                approximate: true,
              };
              break;
            }
          }
          setHighlight(foundRect);
        }

        setStatus("ready");
      } catch (err) {
        if (!cancelled) {
          setStatus("error");
          setErrorMsg(err instanceof Error ? err.message : "Failed to render PDF page.");
        }
      }
    }

    void loadAndRender();

    return () => {
      cancelled = true;
      renderTask?.cancel?.();
      if (loadingTask) {
        void loadingTask.destroy();
      }
    };
  }, [jobId, hint]);

  return (
    <div className="flex flex-col gap-2">
      <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
        <span className="inline-flex items-center gap-1.5 font-medium text-[var(--ink-primary)]">
          <FileText className="h-3.5 w-3.5 text-[var(--accent)]" aria-hidden="true" />
          PDF source · Page {pageInfo.current} of {pageInfo.total}
        </span>
        {usedFallback && (
          <span className="inline-flex items-center gap-1 rounded-[var(--radius-sm)] bg-[var(--verdict-mismatch-bg)] px-2 py-0.5 text-[11px] font-medium text-[var(--verdict-mismatch-fg)]">
            <AlertCircle className="h-3 w-3" aria-hidden="true" />
            highlight position is approximate
          </span>
        )}
        {!usedFallback && highlight && (
          <span className="inline-flex items-center gap-1 rounded-[var(--radius-sm)] bg-[var(--accent-subtle)] px-2 py-0.5 text-[11px] font-medium text-[var(--accent)]">
            <MapPin className="h-3 w-3" aria-hidden="true" />
            Exact cell bounding box
          </span>
        )}
      </div>

      {status === "error" ? (
        <div className="flex flex-col gap-3">
          <div
            role="status"
            data-testid="pdf-preview-unavailable"
            className="rounded-[var(--radius-sm)] border border-[var(--border-hairline)] bg-[var(--bg-subtle)] px-3 py-2.5 text-xs text-[var(--ink-secondary)]"
          >
            {errorMsg ?? "PDF preview unavailable."}
          </div>
          <LatexTablePreview jobId={jobId} claimId={hint.claim_id} tableLabel="" />
        </div>
      ) : (
        <div className="relative overflow-auto rounded-[var(--radius-sm)] border border-[var(--border-hairline)] bg-[var(--bg-canvas)] p-2">
          {status === "loading" && (
            <p className="py-6 text-center text-xs text-[var(--ink-secondary)]">
              Loading PDF page via pdf.js…
            </p>
          )}
          <div className={status === "loading" ? "hidden" : "relative inline-block max-w-full"}>
            <canvas
              ref={canvasRef}
              aria-label={`Rendered PDF page ${pageInfo.current} showing source cell ${hint.match_text}`}
              className="block max-w-full h-auto"
            />
            {highlight && (
              <div
                data-testid="pdf-cell-highlight"
                data-approximate={highlight.approximate ? "true" : "false"}
                aria-label={
                  highlight.approximate
                    ? `Approximate highlight for ${hint.match_text}`
                    : `Exact highlight for ${hint.match_text}`
                }
                style={{
                  position: "absolute",
                  left: highlight.x,
                  top: highlight.y,
                  width: highlight.w,
                  height: highlight.h,
                  border: "2px solid var(--accent)",
                  backgroundColor: "rgba(24, 88, 107, 0.2)",
                  borderRadius: "2px",
                  pointerEvents: "none",
                }}
              />
            )}
          </div>
          {status === "ready" && usedFallback && !highlight && (
            <p className="mt-2 text-xs text-[var(--ink-secondary)]">
              Could not find literal text <code className="font-mono-tabular">{hint.match_text}</code>{" "}
              on page {pageInfo.current} — highlight position is approximate.
            </p>
          )}
        </div>
      )}
    </div>
  );
}
