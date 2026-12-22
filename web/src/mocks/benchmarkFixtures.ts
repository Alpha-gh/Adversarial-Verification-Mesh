import caseValidControlRaw from "@fixtures/case_valid_control.yaml?raw";
import caseSeededErrorRaw from "@fixtures/case_seeded_error.yaml?raw";
import { normalizeVerdictCode, type VerdictKindValue } from "@/design/verdicts";

export interface GoldenBenchmarkCase {
  case_id: string;
  description: string;
  category: string;
  expected_verdict: VerdictKindValue;
  expected_reason_code: string;
  mutation: string | null;
  source_file: string;
  actual_verdict: VerdictKindValue | null;
  status: "awaiting_run" | "completed";
}

export class BenchmarkFixtureParseError extends Error {
  readonly sourceFile: string;

  constructor(sourceFile: string, reason: string) {
    super(`Failed to parse benchmark fixture "${sourceFile}": ${reason}`);
    this.name = "BenchmarkFixtureParseError";
    this.sourceFile = sourceFile;
  }
}

function unquoteYamlScalar(value: string): string {
  const trimmed = value.trim();
  if (
    (trimmed.startsWith('"') && trimmed.endsWith('"')) ||
    (trimmed.startsWith("'") && trimmed.endsWith("'"))
  ) {
    return trimmed.slice(1, -1);
  }
  return trimmed;
}

/**
 * Focused zero-dependency loader for top-level scalar fields in committed
 * benchmark YAML fixtures. Throws loudly on malformed or incomplete input
 * so the UI never displays silently wrong data.
 */
export function parseBenchmarkCaseYaml(
  raw: string,
  sourceFile: string,
): GoldenBenchmarkCase {
  if (!raw || !raw.trim()) {
    throw new BenchmarkFixtureParseError(sourceFile, "file is empty.");
  }

  const fields = new Map<string, string>();
  const lines = raw.split(/\r?\n/);

  for (const line of lines) {
    // Only inspect top-level key: value entries (no leading indentation).
    if (!line.trim() || line.trimStart().startsWith("#")) {
      continue;
    }
    if (/^\s/.test(line)) {
      continue;
    }
    const colonIdx = line.indexOf(":");
    if (colonIdx <= 0) {
      throw new BenchmarkFixtureParseError(
        sourceFile,
        `unexpected top-level line "${line.trim()}".`,
      );
    }
    const key = line.slice(0, colonIdx).trim();
    const rawVal = line.slice(colonIdx + 1).trim();
    fields.set(key, rawVal);
  }

  const requiredKeys = [
    "case_id",
    "description",
    "category",
    "expected_verdict",
    "expected_reason_code",
  ] as const;

  for (const key of requiredKeys) {
    const val = fields.get(key);
    if (!val || unquoteYamlScalar(val).length === 0) {
      throw new BenchmarkFixtureParseError(
        sourceFile,
        `missing required field "${key}".`,
      );
    }
  }

  const rawExpected = unquoteYamlScalar(fields.get("expected_verdict")!);
  const normalizedVerdict = normalizeVerdictCode(rawExpected);
  if (!normalizedVerdict) {
    throw new BenchmarkFixtureParseError(
      sourceFile,
      `unknown expected_verdict "${rawExpected}".`,
    );
  }

  const rawMutation = fields.get("mutation");
  const mutation =
    rawMutation && rawMutation !== "null" && rawMutation !== "~"
      ? unquoteYamlScalar(rawMutation)
      : null;

  return {
    case_id: unquoteYamlScalar(fields.get("case_id")!),
    description: unquoteYamlScalar(fields.get("description")!),
    category: unquoteYamlScalar(fields.get("category")!),
    expected_verdict: normalizedVerdict,
    expected_reason_code: unquoteYamlScalar(fields.get("expected_reason_code")!),
    mutation,
    source_file: sourceFile,
    actual_verdict: null,
    status: "awaiting_run",
  };
}

export function loadGoldenBenchmarkCases(): GoldenBenchmarkCase[] {
  return [
    parseBenchmarkCaseYaml(caseValidControlRaw, "fixtures/case_valid_control.yaml"),
    parseBenchmarkCaseYaml(caseSeededErrorRaw, "fixtures/case_seeded_error.yaml"),
  ];
}
