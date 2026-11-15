#!/usr/bin/env node
// M1.11.2's contract drift test: export the current OpenAPI schema,
// regenerate the TypeScript types, and fail if either differs from
// what's actually committed — i.e. a backend change shipped without
// running `pnpm api:generate` afterward. Writes to a temp location
// and only *compares* against the committed files (never overwrites
// them), matching M1.11.2's own step 1 ("export ... to temporary
// file") rather than mutating the working tree as a side effect of
// running a check.

import { execSync } from "node:child_process";
import { mkdtempSync, readFileSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const REPO_ROOT = dirname(dirname(fileURLToPath(import.meta.url)));
const COMMITTED_SCHEMA_JSON = join(REPO_ROOT, "packages", "contracts", "openapi.json");
const COMMITTED_SCHEMA_TS = join(REPO_ROOT, "apps", "web", "src", "api", "schema.d.ts");
const GENERATED_HEADER = "// GENERATED FILE — DO NOT EDIT MANUALLY\n";

function run(command, args, cwd) {
  const quoted = args.map((arg) => `"${arg.replace(/"/g, '\\"')}"`);
  execSync([command, ...quoted].join(" "), { cwd, stdio: "inherit" });
}

function readOrEmpty(path) {
  try {
    return readFileSync(path, "utf8");
  } catch {
    return null;
  }
}

const tempDir = mkdtempSync(join(tmpdir(), "agici-api-contract-drift-"));
let exitCode = 0;

try {
  const tempSchemaJson = join(tempDir, "openapi.json");
  const tempSchemaTs = join(tempDir, "schema.d.ts");

  run(
    "uv",
    ["run", "trading-platform", "export-openapi", tempSchemaJson],
    join(REPO_ROOT, "apps", "api"),
  );
  run(
    "pnpm",
    ["exec", "openapi-typescript", tempSchemaJson, "-o", tempSchemaTs],
    join(REPO_ROOT, "apps", "web"),
  );

  const freshJson = readFileSync(tempSchemaJson, "utf8");
  const freshTs = GENERATED_HEADER + readFileSync(tempSchemaTs, "utf8");

  const committedJson = readOrEmpty(COMMITTED_SCHEMA_JSON);
  const committedTs = readOrEmpty(COMMITTED_SCHEMA_TS);

  if (committedJson !== freshJson) {
    console.error(`FAIL: ${COMMITTED_SCHEMA_JSON} is stale — run \`pnpm api:generate\`.`);
    exitCode = 1;
  }
  if (committedTs !== freshTs) {
    console.error(`FAIL: ${COMMITTED_SCHEMA_TS} is stale — run \`pnpm api:generate\`.`);
    exitCode = 1;
  }

  if (exitCode === 0) {
    console.log("PASS: committed OpenAPI contract files are up to date.");
  }
} finally {
  rmSync(tempDir, { recursive: true, force: true });
}

process.exit(exitCode);
