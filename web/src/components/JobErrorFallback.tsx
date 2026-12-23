import { Link, isRouteErrorResponse, useRouteError } from "react-router-dom";
import { AlertTriangle, RotateCcw } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";

export function JobErrorFallback() {
  const error = useRouteError();
  const detail = isRouteErrorResponse(error)
    ? `${error.status} ${error.statusText}`.trim()
    : error instanceof Error
      ? error.message
      : "An unexpected error occurred while rendering this job page.";

  return (
    <Card className="mx-auto my-8 max-w-xl" role="alert" data-testid="job-error-fallback">
      <CardHeader>
        <CardTitle className="flex items-center gap-2 text-lg">
          <AlertTriangle
            className="h-5 w-5 shrink-0 text-[var(--verdict-build-fg)]"
            aria-hidden="true"
          />
          Could not display this job view
        </CardTitle>
      </CardHeader>
      <CardContent className="flex flex-col gap-4 text-sm text-[var(--ink-secondary)]">
        <p>
          An unexpected error interrupted this page. Your job records and artifacts remain safe on
          the server.
        </p>
        <pre className="m-0 overflow-x-auto whitespace-pre-wrap break-all rounded-[var(--radius-sm)] border border-[var(--border-hairline)] bg-[var(--bg-canvas)] px-3 py-2 font-mono-tabular text-xs text-[var(--ink-primary)]">
          <code>{detail}</code>
        </pre>
        <div className="flex flex-wrap gap-2">
          <Button
            type="button"
            variant="default"
            size="sm"
            className="gap-1.5"
            onClick={() => window.location.reload()}
          >
            <RotateCcw className="h-3.5 w-3.5" aria-hidden="true" />
            Reload page
          </Button>
          <Button asChild variant="outline" size="sm">
            <Link to="/jobs">Back to job history</Link>
          </Button>
        </div>
      </CardContent>
    </Card>
  );
}
