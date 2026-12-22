import { apiFetchJson } from "./client";
import type { VerdictKindValue } from "@/design/verdicts";

export interface BenchmarkMetricsView {
  true_mismatch_recall: number | string;
  false_alarm_rate: number | string;
  build_recovery_rate: number | string;
  mean_cost_usd: number | string;
  mean_runtime_s: number | string;
}

export interface BenchmarkCaseView {
  case_id: string;
  description: string;
  category: string;
  expected_verdict: VerdictKindValue;
  expected_reason_code: string;
  mutation: string | null;
  source_file: string;
  actual_verdict: VerdictKindValue | null;
  status: "awaiting_run" | "completed";
}

export interface BenchmarkResponse {
  metrics: BenchmarkMetricsView | null;
  confusion_matrix: Record<VerdictKindValue, Record<VerdictKindValue, number>> | null;
  cases: BenchmarkCaseView[];
  ran_at: string | null;
  is_demo: boolean;
}

export function fetchBenchmark(): Promise<BenchmarkResponse> {
  return apiFetchJson<BenchmarkResponse>("/benchmark");
}
