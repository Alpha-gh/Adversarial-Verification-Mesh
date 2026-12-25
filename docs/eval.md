# Evaluation Harness (`mesh.eval`)

The evaluation harness measures reproducibility verification accuracy on seeded-error and negative-control benchmark cases defined in `benchmark/cases/*.yaml`.

## Case Format
Each YAML file validates strictly against `mesh.contracts.BenchmarkCase` (`schema_version: "1.0"`). Claims may be embedded inline or referenced by path. The harness does **not** handle URLs or PDF uploads directly.

Six example cases ship under `benchmark/cases/` covering all four verdicts:
- `case_01_valid_control_match.yaml` (`MATCH_WITHIN_TOLERANCE` / `IN_BAND`)
- `case_02_valid_control_exact.yaml` (`MATCH_WITHIN_TOLERANCE` / `EXACT`)
- `case_03_seeded_mismatch.yaml` (`MISMATCH` / `OUTSIDE_BAND`)
- `case_04_seeded_build_failed_import.yaml` (`BUILD_FAILED` / `IMPORT_ERROR`)
- `case_05_seeded_build_failed_flag.yaml` (`BUILD_FAILED` / `MISSING_FLAG`)
- `case_06_seeded_unverifiable_timeout.yaml` (`UNVERIFIABLE_NO_ARTIFACTS` / `TIMEOUT`)

## Metrics
Any metric whose denominator is zero is reported as `"n/a"`, never `0` or `100`:
- **True Mismatch Recall**: cases expected `MISMATCH` labelled `MISMATCH` / all expected `MISMATCH`
- **False Alarm Rate**: `valid_control` cases labelled `MISMATCH` / all `valid_control`
- **Build Recovery Rate**: cases executed cleanly (not `BUILD_FAILED` and not `infra_failed`) / cases attempted
- **Mean Cost / Claim (USD)** and **Mean Runtime / Claim (s)**: when no model price is configured (for example in `registry_runner` mode), `cost_usd` is `None`, `mean_cost_usd` is `"n/a"`, and the Markdown report displays `cost not configured` alongside `total_tokens_used` and `mean_tokens_used` (when recorded) or `tokens not recorded` — never `0.0`.
- **4x4 Confusion Matrix**: expected verdict (rows) vs actual verdict (columns)
- **Optional Stage 1 hook**: `compute_stage1_precision_recall(extracted, gold)` matches claims on `(table, row_label, column_label, metric)`.

## Fixture Self-Test vs Real Stages
- `mesh eval` defaults to `--self-test`, running `FixtureSelfTestRunner` keyed by `case_id`. Both stdout and the generated reports carry an explicit disclaimer that self-test numbers verify harness wiring and are **not** a real accuracy measurement.
- Pass `--use-registry-runner` to run each case through the `ClaimRunner` registered in settings (`[stages].runner` / `MESH_RUNNER`).

## Reports & Nightly Smoke Run
- Writes `eval_report.json` and `eval_report.md` to `--output-dir` (default `runs/eval`).
- `.github/workflows/nightly-eval.yml` runs a 3-case self-test smoke benchmark daily at 03:00 UTC and uploads both report files as workflow artifacts.
