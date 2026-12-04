import { existsSync, readdirSync, readFileSync, statSync } from "node:fs";
import { join, relative } from "node:path";

// Split of the backend test files over the CI shards (ERP_TEST_SHARD=i/N).
// Greedy by measured run time (scripts/backend-test-timings.json, refreshed by scripts/refresh-backend-timings.mjs);
// a file without a timing (new since the refresh) is estimated from its size at the measured seconds-per-byte rate.
// The union of all shards is exactly the full suite; the plan is deterministic for the same files and table.

export const TIMINGS_FILE = join(import.meta.dirname, "backend-test-timings.json");

export function listTestFiles(backend) {
  const files = [];
  const walk = (dir) => {
    for (const entry of readdirSync(dir, { withFileTypes: true })) {
      const path = join(dir, entry.name);
      if (entry.isDirectory()) walk(path);
      else if (/^test_.*\.py$/.test(entry.name)) files.push({ path: relative(backend, path).replaceAll("\\", "/"), size: statSync(path).size });
    }
  };
  walk(join(backend, "tests"));
  return files;
}

export function readTimings(file = TIMINGS_FILE) {
  return existsSync(file) ? JSON.parse(readFileSync(file, "utf8")).seconds ?? {} : {};
}

// files: [{ path, size }], seconds: { path: measured seconds } → array of `count` sorted path lists.
export function planShards(files, seconds, count) {
  const measured = (file) => Object.hasOwn(seconds, file.path);
  const timed = files.filter(measured);
  const timedBytes = timed.reduce((sum, file) => sum + file.size, 0);
  const rate = timedBytes > 0 ? timed.reduce((sum, file) => sum + seconds[file.path], 0) / timedBytes : 1;
  const weighted = files.map((file) => ({ path: file.path, cost: measured(file) ? seconds[file.path] : file.size * rate }));
  weighted.sort((a, b) => b.cost - a.cost || a.path.localeCompare(b.path));
  const loads = Array.from({ length: count }, () => ({ cost: 0, files: [] }));
  for (const file of weighted) {
    const lightest = loads.reduce((best, load) => (load.cost < best.cost ? load : best));
    lightest.cost += file.cost;
    lightest.files.push(file.path);
  }
  return loads.map((load) => load.files.sort());
}

// spec "i/N" → the files of shard i; anything else → the whole suite.
export function shardTargets(spec, backend, seconds = readTimings()) {
  const match = /^(\d+)\/(\d+)$/.exec(spec ?? "");
  if (!match) return ["tests"];
  const [index, count] = [Number(match[1]), Number(match[2])];
  if (!(count >= 1 && index >= 1 && index <= count)) throw new Error(`bad ERP_TEST_SHARD ${spec}`);
  return planShards(listTestFiles(backend), seconds, count)[index - 1];
}
