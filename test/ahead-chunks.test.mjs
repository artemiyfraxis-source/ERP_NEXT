// frontend/scripts/check-ahead-chunks.mjs: сборка не проходит, если куска, который качается вперёд, в ней нет под этим именем.
import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import { mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import path from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";

const root = fileURLToPath(new URL("..", import.meta.url));
const names = Object.keys(JSON.parse(readFileSync(path.join(root, "frontend/src/aheadChunks.json"), "utf8")));
const whole = () => names.flatMap((name) => [{ name, file: `assets/${name}-aaaaaaaa.js` }, { name, file: `assets/${name}-legacy-bbbbbbbb.js` }]);

function check(chunks) {
  const dist = mkdtempSync(path.join(tmpdir(), "ahead-chunks-"));
  try {
    mkdirSync(path.join(dist, ".vite"));
    writeFileSync(path.join(dist, ".vite/manifest.json"), JSON.stringify(Object.fromEntries(chunks.map((chunk) => [chunk.file, chunk]))));
    return spawnSync(process.execPath, [path.join(root, "frontend/scripts/check-ahead-chunks.mjs"), dist], { encoding: "utf8" });
  } finally { rmSync(dist, { recursive: true, force: true }); }
}

test("every name once in both builds — passes", () => {
  const run = check(whole());
  assert.equal(run.status, 0, run.stderr);
});

test("a renamed or merged chunk, a build without it, or two of one name — fails and says which", () => {
  const [first] = names;
  for (const [chunks, said] of [
    [whole().filter((chunk) => chunk.name !== first), new RegExp(`«${first}».*современной сборке кусков с этим именем — 0`)],
    [whole().filter((chunk) => chunk.file !== `assets/${first}-legacy-bbbbbbbb.js`), new RegExp(`«${first}».*старой \\(-legacy\\) сборке кусков с этим именем — 0`)],
    [[...whole(), { name: first, file: `assets/${first}-cccccccc.js` }], new RegExp(`«${first}».*современной сборке кусков с этим именем — 2`)],
  ]) {
    const run = check(chunks);
    assert.equal(run.status, 1);
    assert.match(run.stderr, said);
  }
});
