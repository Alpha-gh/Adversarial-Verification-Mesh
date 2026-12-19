---
trigger: always_on
description: Protect frozen v0.1 JSON contracts and Stage 2 no-LLM boundary
---

- Treat `src/mesh/contracts/` and `contracts/schema/` as frozen v0.1 interfaces. Do not invent, rename, or remove fields without all-member approval and a `schema_version` bump.
- Never edit `contracts/schema/*.schema.json` by hand; regenerate with `uv run python -m mesh.contracts.export_schema`.
- Never import `mesh.llm` (directly or indirectly) from `mesh.runner` or `mesh.judge`.
