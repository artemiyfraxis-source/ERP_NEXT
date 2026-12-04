import assert from "node:assert/strict";
import { join } from "node:path";
import test from "node:test";

import { listTestFiles, planShards, readTimings } from "../scripts/backend-shards.mjs";

const files = [
  { path: "tests/a/test_slow.py", size: 1000 },
  { path: "tests/a/test_fast.py", size: 9000 },
  { path: "tests/b/test_mid.py", size: 2000 },
  { path: "tests/b/test_new.py", size: 4000 },
];
const sorted = (shards) => shards.map((shard) => [...shard].sort());

test("shards split by measured time, not by size", () => {
  const seconds = { "tests/a/test_slow.py": 100, "tests/a/test_fast.py": 10, "tests/b/test_mid.py": 50 };
  // One worker per shard: wall = summed time. test_new has no timing: 160 s / 12000 B × 4000 B → 53 s.
  // By size the big but fast file would sit alone.
  assert.deepEqual(sorted(planShards(files, seconds, 2, 1)),
    [["tests/a/test_fast.py", "tests/a/test_slow.py"], ["tests/b/test_mid.py", "tests/b/test_new.py"]]);
});

test("without a timing table the split falls back to size", () => {
  assert.deepEqual(sorted(planShards(files, {}, 2, 1)),
    [["tests/a/test_fast.py"], ["tests/a/test_slow.py", "tests/b/test_mid.py", "tests/b/test_new.py"]]);
});

test("a heavy file is the floor of its shard: short files go where they don't stretch the wall time", () => {
  const many = [{ path: "tests/test_heavy.py", size: 1 }, ...Array.from({ length: 8 }, (_, i) => ({ path: `tests/test_s${i}.py`, size: 1 }))];
  const seconds = { "tests/test_heavy.py": 100, ...Object.fromEntries(many.slice(1).map((file) => [file.path, 20])) };
  // 4 workers: the heavy shard takes up to three 20 s files for free (max(160/4, 100) = 100); the rest go to the other.
  const [first, second] = planShards(many, seconds, 2, 4);
  assert.ok(first.includes("tests/test_heavy.py"));
  assert.equal(first.length + second.length, 9);
  const wall = (shard) => Math.max(shard.reduce((sum, path) => sum + seconds[path], 0) / 4, ...shard.map((path) => seconds[path]));
  assert.equal(Math.max(wall(first), wall(second)), 100);
});

test("files go to pytest in path order, so a directory's conftest fixtures reach all its files", () => {
  // Heaviest-first interleaved directories, and pytest 9 dropped tests/techcards/conftest.py's autouse login (#1180).
  const seconds = { "tests/a/test_slow.py": 100, "tests/a/test_fast.py": 10, "tests/b/test_mid.py": 50, "tests/b/test_new.py": 1 };
  assert.deepEqual(planShards(files, seconds, 1)[0], ["tests/a/test_fast.py", "tests/a/test_slow.py", "tests/b/test_mid.py", "tests/b/test_new.py"]);
});

test("every backend test file lands in exactly one of 8 shards with the committed table", () => {
  const all = listTestFiles(join(import.meta.dirname, "..", "backend"));
  const shards = planShards(all, readTimings(), 8);
  const planned = shards.flat();
  assert.equal(planned.length, all.length);
  assert.deepEqual(new Set(planned), new Set(all.map((file) => file.path)));
  assert.ok(shards.every((shard) => shard.length > 0));
});
