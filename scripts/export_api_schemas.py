"""Export FastAPI OpenAPI spec and event payload JSON Schema with drift checking."""

from __future__ import annotations

import argparse
import json
import sys
import tempfile
from pathlib import Path
from typing import Any

from mesh.api.app import create_app
from mesh.contracts.events import EVENT_PAYLOAD_MODELS
from mesh.orchestrator.settings import MeshSettings

REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_OPENAPI_PATH = REPO_ROOT / "contracts" / "openapi.json"
DEFAULT_EVENTS_SCHEMA_PATH = REPO_ROOT / "contracts" / "schema" / "events.schema.json"


def _dump_json(payload: dict[str, Any]) -> str:
    return json.dumps(payload, indent=2, sort_keys=True) + "\n"


def render_openapi_json() -> str:
    """Render the FastAPI OpenAPI document deterministically without touching repo runs/."""
    with tempfile.TemporaryDirectory() as tmp_dir:
        tmp_path = Path(tmp_dir)
        settings = MeshSettings(runs_dir=tmp_path / "runs", db_path=tmp_path / "mesh.db")
        app = create_app(settings=settings)
        try:
            return _dump_json(app.openapi())
        finally:
            engine = getattr(app.state.orchestrator.store, "_engine", None)
            if engine is not None:
                engine.dispose()


def render_events_schema_json() -> str:
    """Render a deterministic JSON Schema bundle for all typed Stage 2 runner event payloads."""
    defs: dict[str, Any] = {}
    properties: dict[str, Any] = {}

    for event_type in sorted(EVENT_PAYLOAD_MODELS):
        model = EVENT_PAYLOAD_MODELS[event_type]
        raw = model.model_json_schema(ref_template="#/$defs/{model}")
        model_defs = raw.pop("$defs", None)
        if isinstance(model_defs, dict):
            for def_name, def_schema in sorted(model_defs.items()):
                defs[def_name] = def_schema
        properties[event_type] = raw

    bundle: dict[str, Any] = {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "$defs": defs,
        "title": "MeshEventPayloads",
        "description": "Typed payload schemas for known Stage 2 runner progress events.",
        "type": "object",
        "properties": properties,
        "additionalProperties": True,
    }
    return _dump_json(bundle)


def export_api_schemas(
    *,
    openapi_path: Path = DEFAULT_OPENAPI_PATH,
    events_schema_path: Path = DEFAULT_EVENTS_SCHEMA_PATH,
    check: bool = False,
) -> list[str]:
    """Write or verify committed OpenAPI and events JSON Schema artifacts."""
    targets = (
        (openapi_path, render_openapi_json()),
        (events_schema_path, render_events_schema_json()),
    )
    mismatches: list[str] = []
    for path, expected in targets:
        if check:
            current = path.read_bytes().decode("utf-8") if path.is_file() else None
            if current != expected:
                mismatches.append(str(path))
        else:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(expected.encode("utf-8"))
    return mismatches


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Export contracts/openapi.json and contracts/schema/events.schema.json."
    )
    parser.add_argument(
        "--openapi-path",
        type=Path,
        default=DEFAULT_OPENAPI_PATH,
        help="Destination path for openapi.json.",
    )
    parser.add_argument(
        "--events-schema-path",
        type=Path,
        default=DEFAULT_EVENTS_SCHEMA_PATH,
        help="Destination path for events.schema.json.",
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="Fail with exit code 1 if committed files differ from generated output.",
    )
    args = parser.parse_args(argv)

    mismatches = export_api_schemas(
        openapi_path=args.openapi_path,
        events_schema_path=args.events_schema_path,
        check=args.check,
    )
    if args.check and mismatches:
        print(
            "API/events schema drift detected for: " + ", ".join(mismatches),
            file=sys.stderr,
        )
        print(
            "Run `uv run python scripts/export_api_schemas.py` to regenerate.",
            file=sys.stderr,
        )
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
