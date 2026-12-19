# Stage 3 Reporter

`mesh.reporter` is a deterministic, offline Stage 3 reporter powered by Jinja2 templates and a data-driven likely-cause rule engine. It uses no LLM and makes no network requests.

## Components
- **Templates** (`src/mesh/reporter/templates/`):
  - `report.md.j2`: deterministic Markdown Reproducibility Diff (no timestamps, sorted package keys).
  - `report.html.j2`: static self-contained HTML (`autoescape=True`, inline CSS, no external assets).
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
