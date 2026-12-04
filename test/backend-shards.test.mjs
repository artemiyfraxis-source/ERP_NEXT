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

test("shards split by measured time, not by size", () => {
  const seconds = { "tests/a/test_slow.py": 100, "tests/a/test_fast.py": 10, "tests/b/test_mid.py": 50 };
  const shards = planShards(files, seconds, 2);
  // test_new has no timing: estimated at the measured rate 160 s / 12000 B → 53 s. Loads 110 s / 103 s
  // (by size the big but fast file would sit alone).
  assert.deepEqual(shards, [["tests/a/test_fast.py", "tests/a/test_slow.py"], ["tests/b/test_mid.py", "tests/b/test_new.py"]]);
});

test("without a timing table the split falls back to size", () => {
  const shards = planShards(files, {}, 2);
  assert.deepEqual(shards, [["tests/a/test_fast.py"], ["tests/a/test_slow.py", "tests/b/test_mid.py", "tests/b/test_new.py"]]);
});

test("every backend test file lands in exactly one of 8 shards with the committed table", () => {
  const all = listTestFiles(join(import.meta.dirname, "..", "backend"));
  const shards = planShards(all, readTimings(), 8);
  const planned = shards.flat();
  assert.equal(planned.length, all.length);
  assert.deepEqual(new Set(planned), new Set(all.map((file) => file.path)));
  assert.ok(shards.every((shard) => shard.length > 0));
});
