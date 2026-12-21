import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { VerdictBadge } from "./VerdictBadge";

describe("VerdictBadge", () => {
  it("renders icon, human text, and contract code name for all four verdicts", () => {
    const cases = [
      { verdict: "MATCH_WITHIN_TOLERANCE" as const, reason: "IN_BAND" as const, label: /Match within tolerance/i },
      { verdict: "MISMATCH" as const, reason: "OUTSIDE_BAND" as const, label: /Outside tolerance band/i },
      { verdict: "BUILD_FAILED" as const, reason: "IMPORT_ERROR" as const, label: /Build or runtime failed/i },
      { verdict: "UNVERIFIABLE_NO_ARTIFACTS" as const, reason: "GPU_REQUIRED" as const, label: /^Unverifiable \(skipped\)$/i },
    ];

    for (const c of cases) {
      const { unmount } = render(<VerdictBadge verdict={c.verdict} reasonCode={c.reason} />);
      expect(screen.getByText(c.label)).toBeInTheDocument();
      expect(screen.getByText(`${c.verdict} · ${c.reason}`)).toBeInTheDocument();
      unmount();
    }
  });
});
