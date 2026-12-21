# Gold Claims (`benchmark/gold_claims`)

This folder holds per-paper hand-annotated gold claim files used by `python -m mesh.extractor.score` to measure Stage 1 Claim Extractor precision, recall over runnable claims, and ungrounded-claim rate.

> [!NOTE]
> The three `sample_*.json` files currently in this folder are **SAMPLE fixtures** derived from `tests/stage1/data/` solely to verify the schema and scoring CLI. They carry `"sample": true`, are **excluded by default** by the scorer (pass `--include-samples` to inspect them), and **do NOT demonstrate the 85% recall target**.

## File Format

One JSON file per paper (e.g., `2401.01234v2.json`):

```json
{
  "arxiv_id": "2401.01234v2",
  "sample": false,
  "notes": "Hand-annotated from paper LaTeX source and pinned GitHub repo.",
  "claims": [
    {
      "runnable": true,
      "note": "Grounded percentage cell with CPU eval script.",
      "claim": { "...": "valid frozen Claim v1.0 object (src/mesh/contracts/models.py)" }
    }
  ]
}
```

### Fields
- `arxiv_id` (`string`, required): Versioned arXiv ID matching `ClaimsFile.paper.arxiv_id`.
- `sample` (`boolean`, optional, default `false`): Marks fixture/sample files. Excluded from `score` runs unless `--include-samples` is passed so samples can never inflate recall.
- `notes` (`string`, optional): Free-text annotation notes.
- `claims` (`array`, required): List of gold claim entries:
  - `runnable` (`boolean`, required): `true` if the claim is reproducible within the public-repo sandbox (included in the recall denominator); `false` if known unrunnable (e.g., private data, missing script, GPU-only).
  - `note` (`string`, optional): Annotator explanation.
  - `claim` (`object`, required): Must validate strictly against frozen `mesh.contracts.models.Claim` (`schema_version: "1.0"` for arXiv papers) and `contracts/schema/claim.schema.json`.

## Scoring Usage

```bash
# Score real gold papers only (default: skips "sample": true)
uv run python -m mesh.extractor.score <claims_dir> benchmark/gold_claims

# Include the 3 sample fixtures for a smoke test
uv run python -m mesh.extractor.score <claims_dir> benchmark/gold_claims --include-samples

# Fail non-zero if any ungrounded claim is detected
uv run python -m mesh.extractor.score <claims_dir> benchmark/gold_claims --strict-ungrounded
```
