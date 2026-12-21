import fs from "node:fs/promises";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { compileFromFile } from "json-schema-to-typescript";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const schemaDir = path.resolve(__dirname, "../../contracts/schema");
const outDir = path.resolve(__dirname, "../src/api/generated");

const SCHEMAS = [
  { file: "claim.schema.json", out: "claim.ts" },
  { file: "claims_file.schema.json", out: "claims_file.ts" },
  { file: "verdict.schema.json", out: "verdict.ts" },
  { file: "verdicts_file.schema.json", out: "verdicts_file.ts" },
  { file: "benchmark_case.schema.json", out: "benchmark_case.ts" },
  { file: "run_config.schema.json", out: "run_config.ts" },
];

const BANNER = `/* eslint-disable */\n/**\n * AUTO-GENERATED from contracts/schema/*.schema.json via json-schema-to-typescript.\n * DO NOT EDIT BY HAND. Re-run: pnpm run generate:types\n */\n`;

async function main() {
  await fs.mkdir(outDir, { recursive: true });
  const exports = [];

  for (const entry of SCHEMAS) {
    const inputPath = path.join(schemaDir, entry.file);
    const ts = await compileFromFile(inputPath, {
      bannerComment: BANNER,
      additionalProperties: false,
      strictIndexSignatures: true,
    });
    const outPath = path.join(outDir, entry.out);
    await fs.writeFile(outPath, ts, "utf-8");
    const stem = entry.out.replace(/\.ts$/, "");
    exports.push(`export type * from "./${stem}";`);
  }

  // Barrel re-exporting core contract names without colliding duplicate $defs.
  const indexContent = `${BANNER}
export type { Claim, EntrySpec, NeedsSpec, OutputSpec, PaperRef, Provenance, Tolerance } from "./claim";
export type { ClaimsFile, ExtractionTrace, PaperInfo, RepoRef, SkippedItem } from "./claims_file";
export type { EnvSnapshot, RunRecord, Verdict } from "./verdict";
export type { VerdictsFile } from "./verdicts_file";
export type { BenchmarkCase } from "./benchmark_case";
export type { RunConfig } from "./run_config";
`;
  await fs.writeFile(path.join(outDir, "index.ts"), indexContent, "utf-8");
  console.log(`Generated ${SCHEMAS.length} schema type modules into ${outDir}`);
}

main().catch((err) => {
  console.error(err);
  process.exit(1);
});
