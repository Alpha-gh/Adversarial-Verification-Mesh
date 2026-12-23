import type { PaperInfo, RepoRef, Verdict } from "@/api/generated";

type PaperSourceKind = NonNullable<PaperInfo["source_kind"]>;
type VerdictKind = Verdict["verdict"];

/**
 * UI-layer API envelope types for endpoints not yet exported in contracts/openapi.json.
 * Every gap is documented in docs/ui/api_requests.md for Member C.
 */

export interface JobTraceEntry {
  timestamp: string;
  from: string;
  to: string;
  detail: string;
}

export interface JobBudget {
  llm_tokens_used: number;
  llm_tokens_cap: number;
  llm_cost_usd: number;
  llm_cost_cap_usd: number;
  wall_time_cap_s: number;
}

export interface JobRecordView {
  job_id: string;
  title: string;
  arxiv_url: string;
  arxiv_id: string;
  file_name: string | null;
  source_kind: PaperSourceKind;
  repo: RepoRef | null;
  state: string;
  failure_reason: string | null;
  approved: boolean;
  approved_at: string | null;
  approved_by: string | null;
  selected_claim_ids: string[];
  cancelled: boolean;
  dropped_claims: number;
  primary_verdict: VerdictKind | null;
  runner_kind?: string;
  created_at: string;
  updated_at: string;
  artifact_dir: string;
  budget: JobBudget;
  trace: JobTraceEntry[];
  story_id?: string;
}

export interface SourceTableCell {
  row: number;
  col: number;
  text: string;
  is_bold?: boolean;
  claim_id?: string;
}

export interface SourceTableGrid {
  table_id: string;
  label: string;
  caption: string;
  column_headers: string[];
  row_headers: string[];
  cells: SourceTableCell[];
}

export interface SourceTablesResponse {
  job_id: string;
  tables: SourceTableGrid[];
}

export interface RepoFilePreviewResponse {
  job_id: string;
  path: string;
  commit: string;
  repo_url: string;
  content: string;
  truncated: boolean;
}

export interface ApiConfigView {
  execute_enabled: boolean;
  upload_enabled: boolean;
  max_upload_mb: number;
  retention_days: number;
  version: string;
  runner_kind?: string;
  runner_available?: boolean;
  runner_detail?: string | null;
}

export interface PdfCellHint {
  claim_id: string;
  page_number: number;
  /** Exact PDF coordinates [x0, y0, x1, y1] in PDF user-space points when supplied by backend. */
  bbox?: [number, number, number, number] | null;
  match_text: string;
}
