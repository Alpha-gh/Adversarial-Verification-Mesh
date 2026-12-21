/* eslint-disable */
/**
 * AUTO-GENERATED from contracts/schema/*.schema.json via json-schema-to-typescript.
 * DO NOT EDIT BY HAND. Re-run: pnpm run generate:types
 */

export type ClaimId = string;
export type Dataset = string;
export type Argv = string[];
export type Cwd = string;
export type Deterministic = boolean;
/**
 * Supported parsers for extracting measured metric values.
 */
export type OutputKind = "regex" | "jsonpath" | "csv_cell";
export type Pattern = string;
export type Seed = number | null;
export type TimeoutS = number;
export type Metric = string;
export type Artifacts = string[];
export type Gpu = boolean;
export type CellText = string;
export type CellUnit = string;
export type ColumnLabel = string;
export type RowLabel = string;
export type Table = string;
export type Confidence = number;
export type Model = string;
export type PromptHash = string;
export type Reported = number;
export type ReportedResolution = number;
export type SchemaVersion = "1.0" | "1.1";
/**
 * Supported tolerance comparison modes.
 */
export type ToleranceMode = "abs" | "rel";
export type Value = number;
export type Claims = Claim[];
export type Cost = number;
export type Model1 = string;
export type PromptHash1 = string;
export type Tokens = number;
export type ArxivId = string | null;
export type Doi = string | null;
/**
 * Origin kind of a paper submitted to the mesh pipeline.
 */
export type PaperSourceKind = "arxiv" | "pdf_upload";
export type SourceSha256 = string | null;
export type Title = string;
export type Commit = string;
export type Url = string;
export type SchemaVersion1 = "1.0" | "1.1";
export type Hint = string;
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
export type Skipped = SkippedItem[];

/**
 * Stage 1 output contract consumed by the orchestrator and Stage 2.
 */
export interface ClaimsFile {
  claims: Claims;
  extraction_trace: ExtractionTrace;
  paper: PaperInfo;
  repo: RepoRef | null;
  schema_version: SchemaVersion1;
  skipped: Skipped;
}
/**
 * Single reproducible numeric claim extracted from a paper table cell.
 */
export interface Claim {
  claim_id: ClaimId;
  dataset: Dataset;
  entry: EntrySpec;
  metric: Metric;
  needs: NeedsSpec;
  paper_ref: PaperRef;
  provenance: Provenance;
  reported: Reported;
  reported_resolution: ReportedResolution;
  schema_version: SchemaVersion;
  tolerance: Tolerance;
}
/**
 * Allowlisted command specification executed in Stage 2.
 */
export interface EntrySpec {
  argv: Argv;
  cwd: Cwd;
  deterministic: Deterministic;
  output: OutputSpec;
  seed: Seed;
  timeout_s: TimeoutS;
}
/**
 * How Stage 2 parses the target metric from command output.
 */
export interface OutputSpec {
  kind: OutputKind;
  pattern: Pattern;
}
/**
 * Hardware and external artifact requirements for running a claim.
 */
export interface NeedsSpec {
  artifacts: Artifacts;
  gpu: Gpu;
}
/**
 * Exact table cell reference inside the source paper.
 */
export interface PaperRef {
  cell_text: CellText;
  cell_unit: CellUnit;
  column_label: ColumnLabel;
  row_label: RowLabel;
  table: Table;
}
/**
 * Model provenance recorded for an extracted claim.
 */
export interface Provenance {
  confidence: Confidence;
  model: Model;
  prompt_hash: PromptHash;
}
/**
 * Tolerance mode and threshold applied when comparing measured vs reported.
 */
export interface Tolerance {
  mode: ToleranceMode;
  value: Value;
}
/**
 * Trace metadata for Stage 1 extraction.
 */
export interface ExtractionTrace {
  cost: Cost;
  model: Model1;
  prompt_hash: PromptHash1;
  tokens: Tokens;
}
/**
 * Paper-level metadata stored on ClaimsFile.
 */
export interface PaperInfo {
  arxiv_id?: ArxivId;
  doi?: Doi;
  source_kind?: PaperSourceKind | null;
  source_sha256?: SourceSha256;
  title: Title;
}
/**
 * Public GitHub repository reference pinned to a commit SHA.
 */
export interface RepoRef {
  commit: Commit;
  url: Url;
}
/**
 * Item Stage 1 found but could not hand to Stage 2.
 */
export interface SkippedItem {
  hint: Hint;
  reason_code: ReasonCode;
}
