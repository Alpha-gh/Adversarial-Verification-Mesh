import { ServerOff } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";

export function BackendDownState({
  onRetry,
  onUseDemo,
}: {
  onRetry?: () => void;
  onUseDemo?: () => void;
}) {
  return (
    <Card className="mx-auto max-w-xl" role="alert">
      <CardHeader>
        <CardTitle className="flex items-center gap-2 text-lg">
          <ServerOff className="h-5 w-5 text-[var(--ink-secondary)]" aria-hidden="true" />
          Backend API unreachable
        </CardTitle>
      </CardHeader>
      <CardContent className="flex flex-col gap-4 text-sm text-[var(--ink-secondary)]">
        <p>
          {onUseDemo
            ? "Mesh could not reach the local orchestrator API. You can retry the connection or switch back to the offline demo dataset to inspect sample verdicts."
            : "Mesh could not reach the configured orchestrator API. Verify the server is running and retry the connection."}
        </p>
        <div className="flex flex-wrap gap-2">
          {onRetry && (
            <Button variant="default" size="sm" onClick={onRetry}>
              Retry connection
            </Button>
          )}
          {onUseDemo && (
            <Button variant="outline" size="sm" onClick={onUseDemo}>
              Return to offline demo
            </Button>
          )}
        </div>
      </CardContent>
    </Card>
  );
}
