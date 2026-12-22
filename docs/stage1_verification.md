# Stage 1 Verification Record (`a/stage1`)

**Date:** 2026-12-22  
**Branch:** `a/stage1`  
**Member A:** Rishow Kunwar ([`@kunwarrishow35`](https://github.com/kunwarrishow35))  
**Note:** Offline commands below were run with `uv run --no-sync` inside the sandboxed environment because plain `uv run` / `uv sync --frozen` attempts to rebuild the editable `mesh` package against PyPI (`hatchling>=1.25.0`), which has no network access in the sandbox. On a machine with network access (or cached build backend), run `uv sync --frozen` first and omit `--no-sync`.

---

## 1. Automated Check Results (Fresh Run, 2026-12-22)

| Command | Exit | Result |
|---|---:|---|
| `uv run --no-sync pytest tests/stage1 --collect-only -q` | 0 | **`191 tests collected in 1.37s`** |
| `uv run --no-sync pytest -q` | 1 | **`1 failed, 288 passed, 1 warning in 22.89s`** — sole failure: `tests/stage1/test_fetcher.py::test_fetch_latex_caches_and_rate_limits` (Windows CRLF vs. LF line-ending normalization; see Known Limitations). |
| `uv run --no-sync ruff check .` | 0 | **`All checks passed!`** |
| `uv run --no-sync mypy src` | 0 | **`Success: no issues found in 60 source files`** *(note: unused section `module = ['jsonpath_ng', 'jsonpath_ng.*']` in `pyproject.toml`)* |
| `uv run --no-sync lint-imports` | 0 | **`Contracts: 1 kept, 0 broken.`** (`Stage 2 (runner and judge) must not import mesh.llm KEPT`; 60 files, 136 dependencies) |
| `uv run --no-sync python -m mesh.contracts.export_schema --check` | 0 | **Passed** (no output, exit code 0) |

### Standard Reproduction Commands (Online / Developer Machine)

```text
uv sync --frozen
uv run ruff check .
uv run mypy src
uv run lint-imports
uv run python -m mesh.contracts.export_schema --check
uv run pytest tests/stage1 --collect-only -q
uv run pytest -q
```

---

## 2. Live End-to-End Test Log (`arXiv:1704.04960v1`)

No cassettes, caches, sample PDFs, or API keys are copied into the repository. Outputs from the live run were written outside the repo under `samples/run1/` and verified manually on 2026-12-21.

- **Paper:** *Adversarial and Clean Data Are Not Twins* (`arXiv:1704.04960v1`)
- **Repository (pinned):** `https://github.com/gongzhitaao/adversarial-classifier` @ `ded40b5b319fe13e8eb40147113e9fced53433ed`
- **Model recorded in `extraction_trace`:** `gemini-3.5-flash-lite` (`tokens: 2746`, `cost: 0.0`)
- **Extracted claims:** 3 claims from `tbl:accuracy-summary` (MNIST `0.9914`, CIFAR10 `0.8279`, SVHN `0.9378`, column `"(X_test)"`, `cell_unit: "ratio"`, `confidence: 0.9`); `skipped: []`; `dropped.json: []`.

| Claim ID | Reported | Grounded in LaTeX? | Script Exists at Pinned Commit? | Notes |
|---|---:|:-:|:-:|:---|
| `arxiv:1704.04960v1#tbl_accuracy_summary.r2.c2` | `0.9914` | Yes (MNIST, `f_1` / `X_test`) | Yes (`src/table_1_mnist.py`) | `argv: ["python", "src/table_1_mnist.py"]`; circular `output.pattern: "0.9914"`. |
| `arxiv:1704.04960v1#tbl_accuracy_summary.r3.c2` | `0.8279` | Yes (CIFAR10, `f_1` / `X_test`) | Yes (`src/table_1_cifar10.py`) | `argv: ["python", "src/table_1_cifar10.py"]`; circular `output.pattern: "0.8279"`. |
| `arxiv:1704.04960v1#tbl_accuracy_summary.r4.c2` | `0.9378` | Yes (SVHN, `f_1` / `X_test`) | Yes (`src/table_1_svhn.py`) | `argv: ["python", "src/table_1_svhn.py"]`; circular `output.pattern: "0.9378"`. |

**Manual verification summary:**
- All 3 `reported` values match the exact `f_1` clean `X_test` cells in `tbl:accuracy-summary` (`adv-clean-not-twins.tex` lines 328–343), and all 3 scripts exist at the pinned commit.
- `README.md` returned HTTP 404 at the pinned commit.
- All 3 scripts print `loss: {0:.4f} acc: {1:.4f}` four times each (`model0` clean/adv, `model1` clean/adv), skip loading saved models (`if False:`), and use legacy TF 1.x / Keras 1.x APIs.
- **Defects identified:**
  1. *(Critical)* `entry.output.pattern` equals the reported number itself (`"0.9914"`, `"0.8279"`, `"0.9378"`) — no capture group, unescaped `.`, cannot detect a `MISMATCH`.
  2. *(High)* Repeated `loss: ... acc: ...` lines make a label-less regex ambiguous.
  3. *(Medium)* Parent `\multicolumn` header `f_1` was dropped from `column_label` (`"(X_test)"`).
  4. *(Medium)* `paper.source_kind` is `null` instead of `"arxiv"`.
  5. *(Low)* `dropped.json` is empty (`[]`) even though 15 of 18 numeric cells in `tbl:accuracy-summary` were omitted under `max_claims=3`.

---

## 3. Known Limitations

1. **85% recall target not measured:** The 85% Stage 1 recall target has **not** been measured yet.
2. **Real gold claims not yet annotated:** Only 3 synthetic fixture files (`"sample": true`) exist under `benchmark/gold_claims/`; they verify format and scorer CLI plumbing only and are excluded from scoring by default.
3. **Windows CRLF/LF test failure (fresh run, 2026-12-22):** `tests/stage1/test_fetcher.py::test_fetch_latex_caches_and_rate_limits` fails on Windows (`1 failed, 288 passed`) because `sample_paper.tex` is read with `\r\n` from the git working tree while reading back from the disk cache normalizes line endings to `\n`.
4. **Live-run extractor defects awaiting follow-up fix:** Circular `output.pattern` acceptance in `validate_output_spec()`, multi-print ambiguity in script stdout, missing `\multicolumn` parent header in `column_label`, and `paper.source_kind=null` for arXiv papers (detailed in Section 2).
5. **Open items carried from `docs/stage1.md`:**
   - All GitHub HTTP 403 and 429 responses currently raise `GitHubRateLimitError` (non-rate-limit 403s such as org SAML restrictions are not yet distinguished).
   - Real-paper Gemini cassettes and the 15–20 hand-annotated gold claim files are still pending.
   - Scanned PDFs (no selectable text layer) are rejected with `PdfScannedError`; OCR is out of scope.
   - On Windows hosts where nested Job Object assignment is disallowed, child-process memory cannot be OS-capped; timeout, size, and page caps remain active.
   - Confirm `pdfplumber>=0.11.0` is present in `pyproject.toml` on `main`.

---

## 4. Evidence (Verifier Commands)

Run from the repository root on branch `a/stage1`:

```text
git branch --show-current
git log --no-merges --author="Rishow Kunwar" --oneline a/stage1
git shortlog -sne --no-merges a/stage1
uv run pytest tests/stage1 --collect-only -q
uv run pytest -q
uv run ruff check .
uv run mypy src
uv run lint-imports
uv run python -m mesh.contracts.export_schema --check
```

See [stage1_contribution.md](stage1_contribution.md) for commit hashes, per-directory line counts, module map, and security design.
