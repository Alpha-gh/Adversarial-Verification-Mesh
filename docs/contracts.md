# Interface Contracts (`mesh.contracts`)

All stages of `mesh` communicate exclusively through versioned Pydantic v2 contracts exported as JSON Schema under `contracts/schema/`.

## Regex Output Pattern Rules (`OutputSpec`)

When `Claim.entry.output.kind` is `"regex"`:

- `pattern` is compiled with Python `re.compile()` and **must contain exactly one capturing group** (`compiled.groups == 1`). Non-capturing groups (`(?:...)`) are allowed for grouping without adding a capture group.
- The capturing group **wraps only the numeric value** (for example: `r"Test acc:\s*([0-9.]+)"`, not `r"(Test acc: [0-9.]+)"`).
- Optional field `occurrence` selects which match is used when scanning command output (allowed values: `"only"`, `"first"`, `"last"`; **default: `"only"`**):
  - **Zero matches** -> `UNVERIFIABLE_NO_ARTIFACTS` with `reason_code = METRIC_NOT_FOUND`.
  - **More than one match with `occurrence = "only"`** -> `UNVERIFIABLE_NO_ARTIFACTS` with `reason_code = METRIC_NOT_FOUND` (detail: **ambiguous match**).
  - **`occurrence = "first"`** -> selects the first match in output order.
  - **`occurrence = "last"`** -> selects the last match in output order (useful for per-epoch logs where the final epoch reports the target score).
- When a single command logs multiple distinct metrics (for example clean accuracy and adversarial accuracy), emit **separate claims** with distinct anchored label patterns:
  - Clean accuracy: `r"Clean acc:\s*([0-9.]+)"`
  - Adversarial accuracy: `r"Adversarial acc:\s*([0-9.]+)"`

Non-regex kinds (`"jsonpath"`, `"csv_cell"`) are not regex-validated and keep their existing behavior unchanged.

## Backward Compatibility

- `OutputSpec.occurrence` is optional and defaults to `"only"`, so existing `schema_version: "1.0"` and `"1.1"` claims and fixtures continue to validate unchanged.
- `uv run python -m mesh.contracts.export_schema` regenerates the committed JSON Schemas under `contracts/schema/`.
