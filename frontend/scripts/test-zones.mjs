// Second, cheap pass of the time helpers' tests with the test process in other zones (UTC, America/New_York): the
// screens show the shop's time (serverTime.ts, Europe/Berlin) on any PC, so these files must pass in any zone.
// The main run (`vitest run`, CI shards) uses the shop zone (vite.config.ts); this pass proves zone independence.
//   node scripts/test-zones.mjs            — both zones
//   ERP_TEST_ZONES=UTC node scripts/test-zones.mjs
import { spawnSync } from "node:child_process";
import { existsSync } from "node:fs";
import { fileURLToPath } from "node:url";

const ZONES = (process.env.ERP_TEST_ZONES ?? "UTC,America/New_York").split(",").map((zone) => zone.trim()).filter(Boolean);
const FILES = [
  "src/serverTime.test.ts",
  "src/masterBoardModel.test.ts",
  "src/Gantt.test.ts",
  "src/GanttNow.test.tsx",
  "src/HomeToday.test.ts",
  "src/etkOpHead.test.ts",
  "src/etkCardSource.test.tsx",
  "src/RfqLetters.test.tsx",
  "src/noMoscowTime.test.ts",
  "src/timeGuard.test.ts",
];
const extra = process.argv.slice(2);

// A pass that checks nothing must not be green: no zones, or a listed file renamed away (vitest would just skip it).
const root = fileURLToPath(new URL("..", import.meta.url));
const missing = FILES.filter((file) => !existsSync(`${root}/${file}`));
if (!ZONES.length || missing.length) {
  console.error(!ZONES.length ? "ERP_TEST_ZONES is empty: no zone to test in" : `Listed test files are missing: ${missing.join(", ")}`);
  process.exit(1);
}

let failed = false;
for (const zone of ZONES) {
  console.log(`\n── time helpers in ${zone}`);
  const result = spawnSync("npx", ["vitest", "run", ...FILES, ...extra], {
    cwd: root, stdio: "inherit", shell: process.platform === "win32", env: { ...process.env, ERP_TEST_TZ: zone },
  });
  if (result.status !== 0) failed = true;
}
process.exit(failed ? 1 : 0);
