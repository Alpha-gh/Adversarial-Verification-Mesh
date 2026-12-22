/* eslint-disable */
/**
 * AUTO-GENERATED from contracts/schema/*.schema.json via json-schema-to-typescript.
 * DO NOT EDIT BY HAND. Re-run: pnpm run generate:types
 */

export type ArxivId = string | null;
export type CreatedAt = string;
export type JobId = string;
export type PaperId = string | null;
export type SchemaVersion = "1.0" | "1.1";
export type ClaimId = string;
export type CommandsRun = string[][];
export type Delta = number | null;
export type Commit = string;
export type ImageDigest = string;
export type Python = string;
export type JudgeVersion = string;
export type MeasuredAgg = number | null;
export type MeasuredRuns = number[];
/**
 * Reason codes permitted within each verdict category.
 */
export type ReasonCode =
  | "IN_BAND"
  | "EXACT"
  | "OUTSIDE_BAND"
  | "DEP_INSTALL_FAILED"
  | "IMPORT_ERROR"
  | "MISSING_FLAG"
  | "ENTRYPOINT_NOT_FOUND"
  | "RUNTIME_ERROR"
  | "NO_REPO"
  | "PRIVATE_DATA"
  | "GPU_REQUIRED"
  | "TIMEOUT"
  | "OOM"
  | "METRIC_NOT_FOUND";
export type Reported = number | null;
export type ExitCode = number;
export type LogUri = string;
export type PeakMemMb = number;
export type WallS = number;
export type Runs = RunRecord[];
export type SchemaVersion1 = "1.0" | "1.1";
export type Seed = number | null;
/**
 * Supported tolerance comparison modes.
 */
export type ToleranceMode = "abs" | "rel";
export type Value = number;
export type Traceback = string | null;
/**
 * The four valid reproducibility verdicts.
 */
export type VerdictKind = "MATCH_WITHIN_TOLERANCE" | "MISMATCH" | "BUILD_FAILED" | "UNVERIFIABLE_NO_ARTIFACTS";
export type Verdicts = Verdict[];

/**
 * Wrapper around Stage 2 verdicts plus minimal job metadata.
 */
export interface VerdictsFile {
  arxiv_id?: ArxivId;
  created_at: CreatedAt;
  job_id: JobId;
  paper_id?: PaperId;
  schema_version: SchemaVersion;
  verdicts: Verdicts;
}
/**
 * Stage 2 output contract for a single claim or skipped item.
 */
export interface Verdict {
  claim_id: ClaimId;
  commands_run: CommandsRun;
  delta: Delta;
  env: EnvSnapshot;
  judge_version: JudgeVersion;
  measured_agg: MeasuredAgg;
  measured_runs: MeasuredRuns;
  reason_code: ReasonCode;
  reported: Reported;
  runs: Runs;
  schema_version: SchemaVersion1;
  seed: Seed;
  tolerance_applied: Tolerance | null;
  traceback: Traceback;
  verdict: VerdictKind;
}
/**
 * Environment snapshot captured during Stage 2 execution.
 */
export interface EnvSnapshot {
  commit: Commit;
  image_digest: ImageDigest;
  packages: Packages;
  python: Python;
}
export interface Packages {
  [k: string]: string | undefined;
}
/**
 * Execution telemetry for a single sandbox run.
 */
export interface RunRecord {
  exit_code: ExitCode;
  log_uri: LogUri;
  peak_mem_mb: PeakMemMb;
  wall_s: WallS;
}
/**
 * Tolerance mode and threshold applied when comparing measured vs reported.
 */
export interface Tolerance {
  mode: ToleranceMode;
  value: Value;
}
