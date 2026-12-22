import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { ToleranceNumberLine } from "./ToleranceNumberLine";

describe("ToleranceNumberLine", () => {
  it("plots band, reported value, all runs, and dual scale delta for mismatch", () => {
    render(
      <ToleranceNumberLine
        label="CIFAR-10 Acc (%)"
        reported={0.912}
        measuredRuns={[0.864, 0.865, 0.863]}
        measuredAgg={0.864}
        tolerance={{ mode: "abs", value: 0.005 }}
        verdict="MISMATCH"
        unit="percent"
      />,
    );

    expect(screen.getByText("CIFAR-10 Acc (%)")).toBeInTheDocument();
    expect(screen.getAllByText("91.2%").length).toBeGreaterThanOrEqual(1);
    expect(screen.getAllByText("86.4%").length).toBeGreaterThanOrEqual(1);
    expect(screen.getByText("-4.8 pp")).toBeInTheDocument();
    expect(screen.getByText(/Runs \(3\): 86\.4%, 86\.5%, 86\.3%/)).toBeInTheDocument();
    expect(screen.getByTitle("Normalized 0–1 value: 0.912")).toBeInTheDocument();
    expect(screen.getByTitle("Normalized 0–1 value: 0.864")).toBeInTheDocument();
  });
});
