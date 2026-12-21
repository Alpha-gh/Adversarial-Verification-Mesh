import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { MethodologyPage } from "./MethodologyPage";

describe("MethodologyPage", () => {
  it("renders the four canonical verdict badges, tolerance rule, diagram text alternative, and fairness commitments", () => {
    const { container } = render(<MethodologyPage />);

    // Canonical contract verdict codes only
    expect(screen.getAllByText("MATCH_WITHIN_TOLERANCE").length).toBeGreaterThanOrEqual(1);
    expect(screen.getAllByText("MISMATCH").length).toBeGreaterThanOrEqual(1);
    expect(screen.getAllByText("BUILD_FAILED").length).toBeGreaterThanOrEqual(1);
    expect(screen.getAllByText("UNVERIFIABLE_NO_ARTIFACTS").length).toBeGreaterThanOrEqual(1);
    expect(screen.queryByText("BUILD_FAILURE")).not.toBeInTheDocument();

    // Tolerance rule & worked example from case_valid_control.yaml
    expect(
      screen.getByText(/effective_band = max\(abs_tolerance, 0\.5 × reported_resolution\)/),
    ).toBeInTheDocument();
    expect(screen.getByText(/case_valid_control\.yaml/)).toBeInTheDocument();

    // SVG diagram + text alternative
    expect(
      screen.getByRole("img", {
        name: /Two-phase isolated sandbox execution/i,
      }),
    ).toBeInTheDocument();
    expect(screen.getByText(/Text alternative:/)).toBeInTheDocument();
    expect(screen.getAllByText(/network: allowlist/).length).toBeGreaterThanOrEqual(2);
    expect(screen.getAllByText(/network: none/).length).toBeGreaterThanOrEqual(2);

    // Retention & fairness commitments
    expect(screen.getByText(/Retention policy:/)).toBeInTheDocument();
    expect(screen.getByText(/Fairness commitments/)).toBeInTheDocument();

    // Constructive language check
    expect(container.textContent).not.toMatch(/\b(fraud|fake|wrong|lie|lies|lying)\b/i);
  });
});
