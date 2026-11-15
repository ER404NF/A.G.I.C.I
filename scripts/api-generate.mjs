#!/usr/bin/env node
// M1.11.1's combined generation flow (`pnpm api:generate`): backend
// OpenAPI export + frontend TypeScript generation in one command.
// Written in plain Node (not bash/PowerShell) so the single
// `api:generate` root script works identically on any OS pnpm runs
// on, unlike the platform-specific check.{sh,ps1}/export-openapi.
// {sh,ps1} pairs elsewhere in this repo.

import { execFileSync, execSync } from "node:child_process";
import { readFileSync, writeFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const REPO_ROOT = dirname(dirname(fileURLToPath(import.meta.url)));
const SCHEMA_JSON = join(REPO_ROOT, "packages", "contracts", "openapi.json");
const SCHEMA_TS = join(REPO_ROOT, "apps", "web", "src", "api", "schema.d.ts");
const GENERATED_HEADER = "// GENERATED FILE — DO NOT EDIT MANUALLY\n";

function run(command, args, cwd) {
  // On Windows, `uv`/`pnpm` are `.cmd` shims that need shell
  // resolution. `execFileSync(cmd, args, {shell:true})` is Node's own
  // documented anti-pattern for this (DEP0190: args get concatenated,
  // not escaped) — so build and quote the command string ourselves
  // and run it with `execSync` instead, which is the API Node's own
  // deprecation notice points to.
  const quoted = args.map((arg) => `"${arg.replace(/"/g, '\\"')}"`);
  const commandLine = [command, ...quoted].join(" ");
  execSync(commandLine, { cwd, stdio: "inherit" });
}

run("uv", ["run", "trading-platform", "export-openapi", SCHEMA_JSON], join(REPO_ROOT, "apps", "api"));

run(
  "pnpm",
  ["exec", "openapi-typescript", SCHEMA_JSON, "-o", SCHEMA_TS],
  join(REPO_ROOT, "apps", "web"),
);

// M1.11.2: "Generated files must include header: // GENERATED FILE —
// DO NOT EDIT MANUALLY" — prepended in addition to openapi-typescript's
// own default banner, which already warns not to hand-edit the file
// in different wording.
const existing = readFileSync(SCHEMA_TS, "utf8");
if (!existing.startsWith(GENERATED_HEADER)) {
  writeFileSync(SCHEMA_TS, GENERATED_HEADER + existing);
}

console.log(`PASS: regenerated ${SCHEMA_TS}`);
