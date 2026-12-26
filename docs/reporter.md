# Stage 3 Reporter

`mesh.reporter` is a deterministic, offline Stage 3 reporter powered by Jinja2 templates and a data-driven likely-cause rule engine. It uses no LLM and makes no network requests.

## Components
- **Templates** (`src/mesh/reporter/templates/`):
  - `report.md.j2`: deterministic Markdown Reproducibility Diff (no timestamps, sorted package keys).
  - `report.html.j2`: static self-contained HTML (`autoescape=True`, inline CSS, no external assets).
  - `text_statements.md.j2` / `text_statements.html.j2`: always-rendered **"What the paper claims (stated in text, not checked)"** section listing verbatim quotes from `runs/<job_id>/text_statements.json` (or explicit empty reason + diagnostic line).
- **Special rendering rules**:
  - **No-code-run reports** (`no_code_run`): when `repo` is missing and all verdicts are `UNVERIFIABLE_NO_ARTIFACTS`, renders `"Reproducibility report: no code was run"`, `Tables found (not checked)`, `Why nothing was checked`, and omits per-item execution fields. Next-step wording adapts when `0` numeric values are found.
  - **Unmeasured claims** (`BUILD_FAILED`, `UNVERIFIABLE_*`, `TIMEOUT`, or null measured/delta): prints `Reported: <value>. Not measured: <short reason> (<CODE>).` instead of `measured n/a | delta n/a`.
  - **Shared hypotheses**: hypotheses shared across multiple claims in one report print once under `Likely causes (apply to all failed claims above)` (or `Shared likely causes (apply to multiple claims above)` for subsets).
  - **Paper header**: uses `paper.title` when known and keeps the ID in the `Source:` line.
- **Rule engine** (`src/mesh/reporter/rules.py`):
  - Data-driven `SIGNATURE_RULES` table mapping `(verdict, reason_code)` (and small-delta non-deterministic runs) to constructive hypotheses phrased as possibilities (`may`, `one possible explanation`).
- **GitHub-issue draft formatter** (`src/mesh/reporter/issue_formatter.py`):
  - `format_github_issue_draft()` returns plain Markdown text labeled as a private draft. It never posts or calls GitHub.
- **Tone lint** (`src/mesh/reporter/tone.py`):
  - `lint_reporter_assets()` scans all `*.j2` templates and rule engine strings for banned accusatory words.
- **Default registration**:
  - `DEFAULT_REPORTER_SPEC` in `src/mesh/orchestrator/settings.py` points to `mesh.reporter:MeshReporter`.
  - `MeshReporter.render(claims_file, verdicts_file)` stays pure and independent of how a job started.
  - The orchestrator injects a single `Source:` header line (URL or `uploaded PDF (sha256 ...), identified as arXiv <id>`) without ever printing local file paths.

## Regenerating Golden Reports
Expected per-verdict reports live under `tests/integration/golden/`:
- `match_within_tolerance.md`
- `mismatch.md`
- `build_failed.md`
- `unverifiable_no_artifacts.md`

After an intentional template or rule wording change, regenerate and review the diff:

```text
$env:MESH_UPDATE_GOLDENS = "1"; uv run pytest tests/integration/test_reporter.py -q
```

(On POSIX shells: `MESH_UPDATE_GOLDENS=1 uv run pytest tests/integration/test_reporter.py -q`.)
