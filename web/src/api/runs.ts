export interface RunEventRecord {
  seq: number;
  type:
    | "phase_started"
    | "claim_started"
    | "resource_sample"
    | "log_line"
    | "verdict_ready"
    | "job_failed"
    | (string & {});
  ts?: string;
  timestamp?: string;
  claim_id?: string | null;
  payload?: Record<string, unknown> | null;
}

export interface OverlayRecordView {
  overlay_id: string;
  job_id: string;
  claim_id: string;
  overlay_hash: string;
  state:
    | "SUBMITTED"
    | "AWAITING_APPROVAL"
    | "PENDING_APPROVAL"
    | "APPROVED"
    | "RERUN_QUEUED"
    | "RERUN_DONE"
    | "RERUN_FAILED"
    | "REJECTED";
  runner_kind?: string;
  extra_flags: string[];
  dep_pins: string[];
  env_vars: Record<string, string>;
  raw_yaml?: string;
  submitted_by: string;
  decided_by: string | null;
  decision_reason: string | null;
  created_at: string;
  updated_at: string;
}

export interface OverlayStatusLogEntry {
  timestamp: string;
  overlay_id?: string;
  claim_id?: string;
  event: string;
  detail: string;
  actor: string;
}

export interface JobOverlaysView {
  job_id: string;
  overlays: OverlayRecordView[];
  status_log: OverlayStatusLogEntry[];
}
