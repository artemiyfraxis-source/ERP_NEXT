// Refresh scripts/backend-test-timings.json (per-file backend test run time for the CI shard split) from the junit
// reports that every CI `check` run uploads as artifacts `backend-junit-<shard>`.
//   node scripts/refresh-backend-timings.mjs            — the latest successful `check` run on main (needs `gh`)
//   node scripts/refresh-backend-timings.mjs <run-id>   — that run
//   node scripts/refresh-backend-timings.mjs <dir>      — junit *.xml files already on disk
// Commit the rewritten table in its own PR; files missing from it are estimated by size until the next refresh.
import { execFileSync } from "node:child_process";
import { existsSync, mkdtempSync, readdirSync, readFileSync, rmSync, statSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { TIMINGS_FILE } from "./backend-shards.mjs";

const root = join(import.meta.dirname, "..");
const backend = join(root, "backend");
const gh = (...args) => execFileSync("gh", args, { cwd: root, encoding: "utf8" }).trim();

const xmlFiles = (dir) => readdirSync(dir, { withFileTypes: true }).flatMap((entry) =>
  entry.isDirectory() ? xmlFiles(join(dir, entry.name)) : entry.name.endsWith(".xml") ? [join(dir, entry.name)] : []);

const attribute = (tag, name) => new RegExp(`\\s${name}="([^"]*)"`).exec(tag)?.[1];

// junit classname "tests.production.test_x" or "tests.production.test_x.TestClass" → "tests/production/test_x.py".
const fileCache = new Map();
function testFile(classname) {
  if (fileCache.has(classname)) return fileCache.get(classname);
  const parts = classname.split(".");
  let found = null;
  for (let length = parts.length; length > 0 && !found; length -= 1) {
    const path = `${parts.slice(0, length).join("/")}.py`;
    if (existsSync(join(backend, path))) found = path;
  }
  fileCache.set(classname, found);
  return found;
}

function fileSeconds(xmlTexts) {
  const seconds = {};
  for (const text of xmlTexts) {
    for (const [tag] of text.matchAll(/<testcase\b[^>]*>/g)) {
      const file = testFile(attribute(tag, "classname") ?? "");
      const time = Number(attribute(tag, "time"));
      if (file && Number.isFinite(time)) seconds[file] = (seconds[file] ?? 0) + time;
    }
  }
  return Object.fromEntries(Object.keys(seconds).sort().map((file) => [file, Math.round(seconds[file] * 10) / 10]));
}

const argument = process.argv[2];
let source;
let dir;
let cleanup = false;
if (argument && existsSync(argument) && statSync(argument).isDirectory()) {
  dir = argument;
  source = { dir: argument };
} else {
  const run = argument ?? gh("run", "list", "--workflow", "check.yml", "--branch", "main", "--status", "success", "--limit", "1",
    "--json", "databaseId", "--jq", ".[0].databaseId");
  dir = mkdtempSync(join(tmpdir(), "erp-junit-"));
  cleanup = true;
  gh("run", "download", run, "--pattern", "backend-junit-*", "--dir", dir);
  source = { run: Number(run), sha: gh("run", "view", run, "--json", "headSha", "--jq", ".headSha") };
}
try {
  const files = xmlFiles(dir);
  if (files.length === 0) throw new Error(`no junit reports in ${dir}`);
  const seconds = fileSeconds(files.map((file) => readFileSync(file, "utf8")));
  const total = Object.values(seconds).reduce((sum, value) => sum + value, 0);
  writeFileSync(TIMINGS_FILE, `${JSON.stringify({ source, seconds }, null, 1)}\n`);
  console.log(`${Object.keys(seconds).length} files, ${Math.round(total)} s from ${files.length} reports → ${TIMINGS_FILE}`);
} finally {
  if (cleanup) rmSync(dir, { recursive: true, force: true });
}
