# Adversarial Verification Mesh

Mesh checks whether a paper’s reported numbers agree with the output of its public code. It extracts a claim, runs a pinned revision of the repository in a sandbox and records a verdict with evidence.

[Team and commit history](CONTRIBUTORS.md) · [Stage 2 guide](docs/stage2.md) · [Project responsibilities](AGENTS.md)

## Team

| Contributor | Project responsibility |
| --- | --- |
| Rishow Kunwar | Stage 1 · Paper ingestion and claim extraction |
| [Arnab Patra (@arnabbyte)](https://github.com/arnabbyte) | Stage 2 · Sandbox runner, judge and verification tests |
| [Arghyadeep Ghosh (@Alpha-gh)](https://github.com/Alpha-gh) | Stage 3 · Platform, reporting, evaluation and integration |

## How a claim becomes a verdict

1. **Extract.** Stage 1 records a metric, its expected value and the code needed to check it in `claims.json`.
2. **Run and judge.** Stage 2 prepares the environment and runs the experiment without network access during execution. Python rules compare the observed value with the claim and write the result to `verdicts.json`.
3. **Report.** Stage 3 combines the claim and verdict into a reproducibility report.

For example, a reported accuracy of **91.2%** and a measured fraction of **0.912** agree after unit conversion. If the program exits because a required option is missing, the judge records the failure separately. A failed launch tells us nothing about the accuracy of the model.

## Stage 2 · Sandbox runner and judge

[Arnab Patra (@arnabbyte)](https://github.com/arnabbyte) contributed the runner, deterministic judge and verification workflow as Member B.

| Review area | Where to start |
| --- | --- |
| Checkout, environment detection and container execution | [Claim runner](src/mesh/runner/claim_runner.py) · [Sandbox](src/mesh/runner/sandbox.py) |
| Metrics, units, tolerances and failure reasons | [Judge](src/mesh/judge) · [Classifier tests](tests/stage2/test_judge_classifier.py) |
| Isolation and resource limits | [Docker test cases](tests/security/test_sandbox_redteam_docker.py) · [Verification script](docker/vm/mesh-vm.sh) |

See the [Stage 2 contribution record](CONTRIBUTORS.md#stage-2-contributions) for the original commits and [verification guide](docs/stage2.md) for setup and testing.
