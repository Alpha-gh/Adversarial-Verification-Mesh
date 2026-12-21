/* eslint-disable */
/**
 * AUTO-GENERATED from contracts/schema/*.schema.json via json-schema-to-typescript.
 * DO NOT EDIT BY HAND. Re-run: pnpm run generate:types
 */

export type AllowlistHosts = string[];
export type CacheDir = string;
export type MaxCpus = number;
export type MaxMemMb = number;
export type NRuns = number;
export type OfflinePhaseB = boolean;
export type PidsLimit = number;
export type TimeoutS = number;

/**
 * Runtime limits, caching, and network policy passed to ClaimRunner.
 */
export interface RunConfig {
  allowlist_hosts: AllowlistHosts;
  cache_dir: CacheDir;
  max_cpus: MaxCpus;
  max_mem_mb: MaxMemMb;
  n_runs: NRuns;
  offline_phase_b?: OfflinePhaseB;
  pids_limit: PidsLimit;
  timeout_s: TimeoutS;
}
