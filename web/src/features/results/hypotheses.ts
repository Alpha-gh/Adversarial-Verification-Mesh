import type { Verdict } from "@/api/generated";

/**
 * Deterministic, strictly constructive hypotheses worded neutrally —
 * never accusing authors. Never contains words such as fraud, fake, wrong, or lie.
 */
export function getLikelyCauses(verdict: Verdict): string[] {
  if (verdict.verdict === "MATCH_WITHIN_TOLERANCE") {
    return ["Measured output landed inside the effective tolerance band under the pinned environment."];
  }
  if (verdict.verdict === "MISMATCH") {
    return [
      "Checkpoint or evaluation split may differ from the table configuration.",
      "Library version differences (for example PyTorch or CUDA minor releases) may shift floating-point results.",
      "Additional evaluation flags (batch size, preprocessing, or seed) may be needed to align the run.",
    ];
  }
  if (verdict.verdict === "BUILD_FAILED") {
    if (verdict.reason_code === "IMPORT_ERROR") {
      return [
        "A dependency imported by the script may be missing from the repository requirements file.",
        "The authors could add the missing dependency to the repository's requirements file; overlay dependency pins are recorded only and are not applied yet.",
      ];
    }
    return [
      "Environment installation or runtime flags may not match the repository expectations.",
      "Review the traceback and pinned package snapshot to identify the missing requirement.",
    ];
  }
  // UNVERIFIABLE_NO_ARTIFACTS
  switch (verdict.reason_code) {
    case "GPU_REQUIRED":
      return ["The claim requires GPU hardware outside the current CPU sandbox budget."];
    case "NO_REPO":
      return ["No public GitHub repository link was available for this paper."];
    case "PRIVATE_DATA":
      return ["The referenced dataset appears private or gated and cannot be fetched offline."];
    default:
      return ["Missing public inputs or budget limits prevented deterministic execution."];
  }
}

export function buildIssueDraftMarkdown(jobId: string, verdict: Verdict): string {
  const cmds =
    verdict.commands_run.length > 0
      ? verdict.commands_run.map((c) => `  ${c.join(" ")}`).join("\n")
      : "  (no commands executed)";
  const causes = getLikelyCauses(verdict)
    .map((c) => `- ${c}`)
    .join("\n");

  const lines = [
    `# Reproducibility note: ${verdict.claim_id}`,
    "",
    `Job: \`${jobId}\` | Outcome: \`${verdict.verdict}\` (\`${verdict.reason_code}\`)`,
    verdict.reported !== null ? `Reported: \`${verdict.reported}\`` : "Reported: `n/a`",
    verdict.measured_agg !== null
      ? `Measured aggregate: \`${verdict.measured_agg}\` (delta \`${verdict.delta ?? "n/a"}\`)`
      : "Measured aggregate: `n/a`",
    `Commit: \`${verdict.env.commit}\``,
    "",
    "## Commands run",
    "```bash",
    cmds,
    "```",
    ...(verdict.traceback ? ["", "## Traceback", "```text", verdict.traceback, "```"] : []),
    "",
    "## Possible causes to check",
    causes,
    "",
    "_Drafted locally from deterministic Mesh output. Review before sharing; not posted automatically._",
  ];
  return lines.join("\n");
}

export const LOCAL_REPORT_LABEL = "Local draft generated from this job's verdicts";

export function buildLocalFallbackReportMarkdown(jobId: string, verdicts: Verdict[]): string {
  return [
    `> ${LOCAL_REPORT_LABEL}`,
    "",
    `# Reproducibility Diff — ${jobId}`,
    "",
    ...verdicts.map(
      (v) =>
        `## ${v.claim_id}\n- Verdict: \`${v.verdict}\` (\`${v.reason_code}\`)\n- Reported: ${v.reported ?? "n/a"}\n- Measured: ${v.measured_agg ?? "n/a"}\n- Delta: ${v.delta ?? "n/a"}\n- Commit: \`${v.env.commit}\``,
    ),
  ].join("\n\n");
}
