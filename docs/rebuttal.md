# Author Overlay & Rebuttal Workflow

Authors can submit a YAML overlay to request a re-run of an extracted claim without modifying earlier verdicts or re-reading the original paper input.

## Overlay YAML Format
```yaml
claim_id: "arxiv:2401.01234v2#tab2.r3.c2"
extra_flags:
  - "--device"
  - "cpu"
dependency_pins:
  - "torch==2.3.1"
env:
  CUBLAS_WORKSPACE_CONFIG: ":4096:8"
note: "CPU evaluation fallback."
```

Strict validation rejects:
- Any `dockerfile` / `dockerfile_patch` key or unknown top-level key.
- Shell operators or control characters (`;`, `|`, `&`, `` ` ``, `$`, `>`, `<`, `(`, `)`, `{`, `}`, newlines, NUL).
- Absolute paths (`/etc/passwd`, `C:\...`, `\\...`) and `..` parent traversal.
- Any dependency pin not matching exact `name==version` syntax.

**Current v0.1 limitation**: `Claim` has no fields for `dependency_pins` or `env` overrides, so only `extra_flags` are appended to a derived copy of `Claim.entry.argv`. Pins and redacted env vars are recorded in `status_log.jsonl` and noted in the report `History` section. See `docs/decisions.md` for the proposed contract extension.

## Lifecycle & Append-Only Log
States: `SUBMITTED -> AWAITING_APPROVAL -> (APPROVED -> RERUN_DONE | RERUN_FAILED) | REJECTED`.

Every event appends one immutable line to `runs/<job_id>/status_log.jsonl` containing `timestamp`, `event`, `overlay_id`, `overlay_hash`, `actor`, `claim_id`, `from_state`, `to_state`, `input_source` (arXiv URL or `pdf:sha256:<digest>`, never a local path), `original_verdict_ref`, `new_verdict_ref`, `recorded_pins`, redacted `recorded_env`, and `detail`.

Original `verdicts.json` and any uploaded PDF under `runs/<job_id>/input/` remain untouched. Each approved re-run writes its verdict to `runs/<job_id>/overlays/<overlay_id>/verdict.json`.

## CLI
- `mesh rerun --overlay overlay.yaml --job <job_id> [--actor <name>]`
- `mesh approve <overlay_id> [--actor <name>]`
- `mesh reject <overlay_id> [--actor <name>] [--reason <text>]`

## FastAPI (YAML-only)
Overlay endpoints accept only `application/yaml`, `text/yaml`, or `application/x-yaml` (multipart file uploads and JSON are rejected with HTTP `415`), mounted under `/api`:
- `POST /api/jobs/{job_id}/overlays`
- `GET /api/jobs/{job_id}/overlays`
- `POST /api/overlays/{overlay_id}/approve`
- `POST /api/overlays/{overlay_id}/reject`
