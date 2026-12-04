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

// pytest-xdist workers per CI shard (`-n auto` on the 4-vCPU ubuntu-latest runner).
export const WORKERS = 4;

// A shard's wall time ≈ max(summed seconds / workers, its heaviest file): a file never leaves its worker (--dist loadfile).
const wall = (sum, heaviest, workers) => Math.max(sum / workers, heaviest);

// Shard 1 of the CI matrix also runs the deploy-script and architecture tests before pytest (check.yml): ~35 s.
export const FIRST_SHARD_EXTRA = 35;

// files: [{ path, size }], seconds: { path: measured seconds } → array of `count` path lists, heaviest file first, so
// xdist starts the long files first and fills the workers with short ones — except that the files right in tests/ go
// before all others: pytest 9 drops tests/techcards/conftest.py's autouse login for a techcards file reached after a
// tests/*.py file that itself follows a techcards file (techcards/a, test_x.py, techcards/c → c gets 401, #1180).
export function planShards(files, seconds, count, workers = WORKERS, firstExtra = FIRST_SHARD_EXTRA) {
  const measured = (file) => Object.hasOwn(seconds, file.path);
  const timed = files.filter(measured);
  const timedBytes = timed.reduce((sum, file) => sum + file.size, 0);
  const rate = timedBytes > 0 ? timed.reduce((sum, file) => sum + seconds[file.path], 0) / timedBytes : 1;
  const weighted = files.map((file) => ({ path: file.path, cost: measured(file) ? seconds[file.path] : file.size * rate }));
  weighted.sort((a, b) => b.cost - a.cost || a.path.localeCompare(b.path));
  const loads = Array.from({ length: count }, (_, index) => ({ extra: index === 0 && count > 1 ? firstExtra : 0, sum: 0, heaviest: 0, files: [] }));
  for (const file of weighted) {
    const after = (load) => load.extra + wall(load.sum + file.cost, Math.max(load.heaviest, file.cost), workers);
    const best = loads.reduce((pick, load) => (after(load) < after(pick) || (after(load) === after(pick) && load.sum < pick.sum) ? load : pick));
    best.sum += file.cost;
    best.heaviest = Math.max(best.heaviest, file.cost);
    best.files.push(file.path);
  }
  const topLevel = (path) => path.split("/").length === 2;
  return loads.map((load) => [...load.files.filter(topLevel), ...load.files.filter((path) => !topLevel(path))]);
}

// spec "i/N" → the files of shard i; anything else → the whole suite.
export function shardTargets(spec, backend, seconds = readTimings()) {
  const match = /^(\d+)\/(\d+)$/.exec(spec ?? "");
  if (!match) return ["tests"];
  const [index, count] = [Number(match[1]), Number(match[2])];
  if (!(count >= 1 && index >= 1 && index <= count)) throw new Error(`bad ERP_TEST_SHARD ${spec}`);
  return planShards(listTestFiles(backend), seconds, count)[index - 1];
}
