# SHARED PROJECT CONTEXT - read completely before doing anything else

We are a team of three building the "Deterministic Claim-to-Code Reproducibility Mesh" ("mesh"). Each of us builds one part in parallel inside the same monorepo, and the parts are merged at the end. We build with an AI coding agent (Google Antigravity). Nobody writes code by hand, and you (the assistant reading this) do not write code either: you write prompts.

## 1. What the product is
A narrow, benchmarked, sandboxed tool that checks whether numbers reported in tables of public arXiv ML/CS papers match what the paper's public GitHub repository actually outputs when run. It is NOT an AI fact-checker and does not judge scientific truth. A plain Python assertion engine, never an LLM, decides each result.

## 2. Pipeline: three stages that talk only through versioned JSON files
- Stage 1 Claim Extractor (LLM allowed): arXiv paper (LaTeX source preferred, PDF fallback) + the repo README and file tree -> claims.json. Each claim is tied to one exact table cell, a dataset, a metric, the reported value, a tolerance and the exact command to run.
- Stage 2 Sandbox Runner + Assertion Judge (NO LLM anywhere in this code): clones the repo at a pinned commit SHA, runs the claim's command in rootless Docker with hard limits, parses the numeric output, compares it with the tolerance and emits verdicts.json.
- Stage 3 Reporter (templates + deterministic rule engine, optional LLM explainer): turns verdicts into a constructive "Reproducibility Diff" report: exact commands, environment versions, seed, reported vs measured vs delta, and likely technical causes phrased as hypotheses. It never accuses authors of anything.
- Around them: an Orchestrator (CLI, small API, job state machine, budgets) and an Evaluation Harness (seeded-error benchmark that measures our own accuracy).

## 3. The four verdicts (only these four; decided by Python code)
- MATCH_WITHIN_TOLERANCE (reason_code IN_BAND or EXACT): built and ran within budget; measured metric is inside the tolerance band.
- MISMATCH (OUTSIDE_BAND): ran successfully but every run is outside the band. Always reports the signed delta.
- BUILD_FAILED (DEP_INSTALL_FAILED, IMPORT_ERROR, MISSING_FLAG, ENTRYPOINT_NOT_FOUND, RUNTIME_ERROR): carries the exact traceback and pinned package versions.
- UNVERIFIABLE_NO_ARTIFACTS (NO_REPO, PRIVATE_DATA, GPU_REQUIRED, TIMEOUT, OOM, METRIC_NOT_FOUND): explicitly skipped, never penalised and never guessed.

## 4. Locked decisions (do not re-debate; if you think one is wrong, tell the human)
1. Python 3.11 only. uv for environments. One monorepo, package name `mesh`, source under src/mesh.
2. Tolerance: every claim carries a tolerance mode (abs or rel) and a value. Default is absolute 0.005 on a 0-1 scale, i.e. 0.5 percentage points. Effective band = the larger of the configured tolerance and half of the reported resolution (a value printed as 91.2 is only precise to 0.05 points). Units are normalised first (percent vs fraction). "Exact" comparison rounds the measurement to the reported resolution and compares for equality.
3. Two-phase sandbox: Phase A (install dependencies, prefetch declared artifacts) may reach only an allowlist (PyPI, Hugging Face, GitHub release assets). Phase B (the evaluation run) has no network at all.
4. Multi-run policy: if seeds are not fixed or determinism is not claimed, run 3 times. MATCH if at least one run is inside the band; MISMATCH only if all runs are outside it. delta = measured - reported (signed).
5. Commands are argv lists checked against an allowlist (python, python -m, repo-local scripts), never shell strings. Paper text and repo text are UNTRUSTED input (prompt-injection risk). Nothing from a repo ever executes on the host machine.
6. LLM use is allowed only in Stage 1 and Stage 3, only through the `LLMClient` interface in mesh.llm: temperature 0, on-disk cache, spend cap, and recorded responses ("cassettes") in tests so CI is offline and free. An import-linter rule forbids mesh.runner and mesh.judge from importing mesh.llm.
7. Public arXiv papers and public GitHub repos only. Anything else is rejected before any LLM call.
8. Execution is opt-in (--execute) and budgeted per job. Reports are private draft issues and are never auto-posted.

## 5. Interface contracts v0.1 (owned by Member C; frozen; changes need the agreement of all three)
All are Pydantic v2 models in mesh.contracts, exported as JSON Schema, each with a schema_version field ("1.0").
- ClaimsFile (Stage 1 output): paper {arxiv_id including version, title}; repo {url, commit} or null when the paper has no repo; claims[]; skipped[] (each {hint, reason_code}, for things Stage 1 found but cannot hand to Stage 2, e.g. NO_REPO or PRIVATE_DATA - the orchestrator turns these into UNVERIFIABLE verdicts); extraction_trace {model, prompt_hash, tokens, cost}.
- Claim: claim_id (stable string such as "arxiv:2401.01234v2#tab2.r3.c2"); paper_ref {table, row_label, column_label, cell_text, cell_unit}; dataset; metric; reported (float, normalised); reported_resolution (float); tolerance {mode: abs|rel, value}; entry {argv (list of strings), cwd, timeout_s, seed or null, deterministic (bool), output {kind: regex|jsonpath|csv_cell, pattern}}; needs {gpu (bool), artifacts (list of URIs)}; provenance {model, prompt_hash, confidence}.
- Verdict (Stage 2 output): claim_id; verdict; reason_code; reported; measured_runs[]; measured_agg; delta; tolerance_applied; commands_run (list of argv lists); runs[] {exit_code, wall_s, peak_mem_mb, log_uri}; env {image_digest, python, packages (map), commit}; seed; traceback or null; judge_version. A VerdictsFile wraps a list of verdicts plus job metadata.
- Stage interfaces (typing Protocols in mesh.contracts): ClaimExtractor.extract(arxiv_url) -> ClaimsFile; ClaimRunner.run(claim, run_config) -> Verdict; Reporter.render(claims_file, verdicts_file) -> report artifacts. RunConfig holds timeouts, number of runs, cache directory, resource caps and network policy.
- BenchmarkCase (used by the evaluation harness): case_id, description, category (seeded_error or valid_control), repo (fixture path, or url + commit), claim (a Claim or a path to one), mutation (name or null), expected_verdict, expected_reason_code. Case files live in benchmark/cases/*.yaml.
- Golden fixtures (hand-written valid example files for every model) live in fixtures/ and every model must validate them in a contract test.

## 6. Repository layout and ownership
- Member A = Stage 1 (Extraction and LLM): src/mesh/llm, src/mesh/ingest, src/mesh/extractor, tests/stage1, benchmark/gold_claims.
- Member B = Stage 2 (Sandbox and Judge): src/mesh/runner, src/mesh/judge, docker/, tests/stage2, tests/security, benchmark/mutations, fixtures/repos.
- Member C = Platform, Reporting, Evaluation, Integration: src/mesh/contracts, src/mesh/reporter, src/mesh/orchestrator, src/mesh/eval, src/mesh/cli.py, src/mesh/api, tests/integration, and the root files (pyproject.toml, uv.lock, CI workflows, CODEOWNERS, AGENTS.md, .agents/).
- Shared: benchmark/cases, fixtures/ (other than fixtures/repos), docs/.

## 7. Team rules
- Edit only the directories you own. If you need a change in a foreign or root file, describe it to the human instead of editing it.
- Branch names start with your letter (a/..., b/..., c/...). Small commits with Conventional Commit messages. Tests must pass before every commit.
- Never change a contract on your own. Consume it as written. Until Member C publishes the repo skeleton, work only on parts that do not need the contracts, or code against the written description above.
- No secrets in code or logs. API keys come from environment variables.
