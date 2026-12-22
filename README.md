# Adversarial Verification Mesh

Mesh checks whether numeric results reported in tables of public arXiv papers agree with what the paper's public GitHub repository outputs when executed in an isolated sandbox. It extracts claims, runs a pinned revision of the repository in a two-phase container, evaluates the measured numbers deterministically, and generates a structured verdict report.

**Stage 2 · Sandbox Runner and Deterministic Judge**  
[Arnab Patra (@arnabbyte)](https://github.com/arnabbyte) is the primary contributor for Stage 2. He built the sandbox that runs each experiment and the judge that compares its results with the paper’s claims. [Explore his code and tests](AUTHORS.md#stage-2)

[Team and commit history](CONTRIBUTORS.md) · [Stage 2 contribution record](docs/contributions/arnab-patra.md) · [Stage 2 verification ledger](docs/verification/stage2-member-b.md) · [Stage 2 guide](docs/stage2.md) · [Project responsibilities](AGENTS.md)

> Developed as a three-member collaborative project with AI-assisted engineering workflows under human architectural design, code review, and verification (see [`project_context.md`](project_context.md)).

## Team

| Member | Contributor | Project Responsibility |
| --- | --- | --- |
| Member A | Rishow Kunwar | Stage 1: Extraction and ingestion. |
| Member B | [Arnab Patra (@arnabbyte)](https://github.com/arnabbyte) | Stage 2 lead for sandbox execution, deterministic judging, dependency caching and verification. |
| Member C | [Arghyadeep Ghosh (@Alpha-gh)](https://github.com/Alpha-gh) | Platform, Contracts, Reporting, Evaluation and Integration. |

## How a Claim Becomes a Verdict

1. **Extract (Stage 1).** Stage 1 records a metric, its reported value, tolerance, and target command in `claims.json`.
2. **Run and Judge (Stage 2).** Stage 2 clones the pinned revision safely, installs dependencies through an egress allowlist proxy or restores a SHA-256-verified immutable cache, executes the command in an offline read-only rootless container, and applies deterministic Python rules (no LLMs) to write `verdicts.json`.
3. **Report (Stage 3).** Stage 3 combines `claims.json` and `verdicts.json` into a constructive Reproducibility Diff report.

For example, a reported accuracy of **91.2%** and a measured fraction of **0.912** match after exact decimal unit normalization. If execution fails because an environment dependency or CLI option is missing, the deterministic classifier reports `BUILD_FAILED` (`IMPORT_ERROR`, `MISSING_FLAG`, etc.) rather than misclassifying it as a numerical mismatch.

## Stage 2 · Sandbox Runner, Judge, Cache, and Verification

**Primary contributor for Stage 2** — [Arnab Patra (@arnabbyte)](https://github.com/arnabbyte) · [arnabbyte/mesh-b](https://github.com/arnabbyte/mesh-b) (private)

Stage 2 covers (`src/mesh/runner`, `src/mesh/judge`, `docker/`, `tests/stage2`, `tests/security`, `benchmark/mutations`, `fixtures/repos`) within the shared repository.

| Review Area | Primary Entry Points |
| --- | --- |
| Safe checkout, env detection, cache, container execution | [`checkout.py`](src/mesh/runner/checkout.py) · [`envdetect.py`](src/mesh/runner/envdetect.py) · [`cache.py`](src/mesh/runner/cache.py) · [`sandbox.py`](src/mesh/runner/sandbox.py) · [`claim_runner.py`](src/mesh/runner/claim_runner.py) |
| Metric parsers, unit normalization, tolerance, classifier | [`parsers.py`](src/mesh/judge/parsers.py) · [`units.py`](src/mesh/judge/units.py) · [`tolerance.py`](src/mesh/judge/tolerance.py) · [`classifier.py`](src/mesh/judge/classifier.py) |
| Container images, allowlist proxy, VM automation | [`docker/`](docker) · [`mesh-vm.sh`](docker/vm/mesh-vm.sh) · [`test-dry-run.sh`](docker/vm/test-dry-run.sh) |
| Security containment, mutations, Stage 2 tests | [`tests/stage2/`](tests/stage2) · [`tests/security/`](tests/security) · [`benchmark/mutations/`](benchmark/mutations) · [`fixtures/repos/`](fixtures/repos) |
| Detailed contribution & verification records | [Stage 2 contribution record](docs/contributions/arnab-patra.md) · [Verification ledger](docs/verification/stage2-member-b.md) · [Stage 2 guide](docs/stage2.md) |
