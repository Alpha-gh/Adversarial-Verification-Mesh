import { describe, expect, it } from "vitest";
import {
  BenchmarkFixtureParseError,
  loadGoldenBenchmarkCases,
  parseBenchmarkCaseYaml,
} from "./benchmarkFixtures";
import { normalizeVerdictCode } from "@/design/verdicts";

describe("benchmarkFixtures loader", () => {
  it("loads the two committed golden fixtures as awaiting_run", () => {
    const cases = loadGoldenBenchmarkCases();
    expect(cases).toHaveLength(2);

    const valid = cases.find((c) => c.case_id === "case-valid-control-001");
    expect(valid).toBeDefined();
    expect(valid?.expected_verdict).toBe("MATCH_WITHIN_TOLERANCE");
    expect(valid?.category).toBe("valid_control");
    expect(valid?.status).toBe("awaiting_run");
    expect(valid?.actual_verdict).toBeNull();
    expect(valid?.mutation).toBeNull();

    const seeded = cases.find((c) => c.case_id === "case-seeded-error-001");
    expect(seeded).toBeDefined();
    expect(seeded?.expected_verdict).toBe("MISMATCH");
    expect(seeded?.category).toBe("seeded_error");
    expect(seeded?.mutation).toBe("altered_table_number_plus_5pp");
    expect(seeded?.status).toBe("awaiting_run");
  });

  it("maps eval verdict aliases to canonical contract names in one place", () => {
    expect(normalizeVerdictCode("BUILD_FAILURE")).toBe("BUILD_FAILED");
    expect(normalizeVerdictCode("UNVERIFIABLE")).toBe("UNVERIFIABLE_NO_ARTIFACTS");
    expect(normalizeVerdictCode("MATCH_WITHIN_TOLERANCE")).toBe("MATCH_WITHIN_TOLERANCE");
    expect(normalizeVerdictCode("NOT_A_VERDICT")).toBeNull();

    const parsed = parseBenchmarkCaseYaml(
      [
        'case_id: "alias-001"',
        'description: "Eval alias check"',
        'category: "build_error"',
        'expected_verdict: "BUILD_FAILURE"',
        'expected_reason_code: "BUILD_ERROR"',
      ].join("\n"),
      "synthetic.yaml",
    );
    expect(parsed.expected_verdict).toBe("BUILD_FAILED");
  });

  it("throws BenchmarkFixtureParseError on empty YAML", () => {
    expect(() => parseBenchmarkCaseYaml("   \n  ", "empty.yaml")).toThrow(
      BenchmarkFixtureParseError,
    );
  });

  it("throws BenchmarkFixtureParseError when a required field is missing", () => {
    expect(() =>
      parseBenchmarkCaseYaml('case_id: "incomplete-001"\ncategory: "valid_control"\n', "bad.yaml"),
    ).toThrow(/missing required field/);
  });

  it("throws BenchmarkFixtureParseError on an unknown expected_verdict", () => {
    expect(() =>
      parseBenchmarkCaseYaml(
        [
          'case_id: "unknown-001"',
          'description: "Bad verdict"',
          'category: "valid_control"',
          'expected_verdict: "TOTALLY_MADE_UP"',
          'expected_reason_code: "IN_BAND"',
        ].join("\n"),
        "bad-verdict.yaml",
      ),
    ).toThrow(/unknown expected_verdict/);
  });

  it("throws BenchmarkFixtureParseError on malformed top-level lines", () => {
    expect(() => parseBenchmarkCaseYaml("not a yaml mapping line", "corrupt.yaml")).toThrow(
      /unexpected top-level line/,
    );
  });
});
