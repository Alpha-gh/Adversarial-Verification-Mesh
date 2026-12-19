# Pre-Merge Checklist — Branch `c/eval`

Verified against base branch `main` (`a1b7b82`).

| Check | Command | Result | Status |
| --- | --- | --- | --- |
| Full test suite | `uv run --no-sync pytest -q` | `68 passed, 1 warning in 4.93s` (1 existing `StarletteDeprecationWarning` from `fastapi.testclient`) | PASS |
| Contract & golden-fixture validation | `uv run --no-sync pytest tests/integration/test_contracts.py -q` (included in full suite) | All golden fixtures (`claims.json`, `verdicts.json`, `case_*.yaml`) validate against Pydantic models & committed JSON Schemas | PASS |
| Schema drift check | `uv run --no-sync python -m mesh.contracts.export_schema --check` | Exited 0, no drift detected | PASS |
| Ruff lint | `uv run --no-sync ruff check .` | `All checks passed!` | PASS |
| Ruff format | `uv run --no-sync ruff format --check .` | `59 files already formatted` | PASS |
| Mypy (strict on contracts) | `uv run --no-sync mypy src/mesh/contracts` | `Success: no issues found in 5 source files` | PASS |
| Mypy (full package) | `uv run --no-sync mypy src/mesh` | `Success: no issues found in 36 source files` | PASS |
| Import-linter boundary | `uv run --no-sync lint-imports` | `Analyzed 36 files, 59 dependencies.` — `Stage 2 (runner and judge) must not import mesh.llm KEPT` (`1 kept, 0 broken`) | PASS |
| `mesh eval` CLI self-test | `uv run --no-sync mesh eval --output-dir runs/eval` | Printed all metrics (`TMR 100.0% (1/1)`, `FAR 0.0% (0/2)`, `BRR 66.7% (4/6)`, `mean cost 0.0100`, `mean runtime 18.4833`) with self-test disclaimer and wrote `eval_report.json` + `eval_report.md` | PASS |
| Ownership scope check | `git diff --stat main` & `git status --short` | Only Member C / shared allowed paths touched: `src/mesh/eval/`, `src/mesh/cli.py`, `tests/integration/`, `docs/`, `.github/workflows/nightly-eval.yml`, `benchmark/cases/` | PASS |
| PDF intake tests green (Addendum) | `uv run --no-sync pytest tests/integration/test_pdf_intake.py -q` | `9 passed, 1 warning in 1.68s` | PASS |
| No change to contracts or `fixtures/repos` (Addendum) | `git diff --name-only main -- src/mesh/contracts contracts fixtures/repos` | Empty output (zero changes) | PASS |

## Integration Readiness Notes
- All `mesh.eval` code consumes `BenchmarkCase` files directly with zero PDF/URL intake logic.
- `tests/integration/test_eval.py::test_pdf_and_url_jobs_produce_identical_verdicts_on_stubs` verifies that `mesh all --pdf fixtures/sample_arxiv_paper.pdf --execute` and `mesh all https://arxiv.org/abs/2401.01234v2 --execute` emit identical verdicts on stubs.
- Remaining integration dependency: Member A (`src/mesh/ingest`, `src/mesh/extractor`, `src/mesh/llm`) and Member B (`src/mesh/runner`, `src/mesh/judge`, `docker/`, `fixtures/repos`) implementations can now plug in via `[stages]` / `MESH_*` configuration without changing contracts or orchestrator code.
