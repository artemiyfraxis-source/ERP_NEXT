// Second, cheap pass of the time helpers' tests with the test process in other zones (UTC, America/New_York): the
// screens show the shop's time (serverTime.ts, Europe/Berlin) on any PC, so these files must pass in any zone.
// The main run (`vitest run`, CI shards) uses the shop zone (vite.config.ts); this pass proves zone independence.
//   node scripts/test-zones.mjs            — both zones
//   ERP_TEST_ZONES=UTC node scripts/test-zones.mjs
import { spawnSync } from "node:child_process";

const ZONES = (process.env.ERP_TEST_ZONES ?? "UTC,America/New_York").split(",").map((zone) => zone.trim()).filter(Boolean);
const FILES = [
  "src/serverTime.test.ts",
  "src/masterBoardModel.test.ts",
  "src/Gantt.test.ts",
  "src/GanttNow.test.tsx",
  "src/HomeToday.test.ts",
  "src/etkOpHead.test.ts",
  "src/RfqLetters.test.tsx",
  "src/noMoscowTime.test.ts",
  "src/timeGuard.test.ts",
];
const extra = process.argv.slice(2);

let failed = false;
for (const zone of ZONES) {
  console.log(`\n── time helpers in ${zone}`);
  const result = spawnSync("npx", ["vitest", "run", ...FILES, ...extra], {
    stdio: "inherit", shell: process.platform === "win32", env: { ...process.env, ERP_TEST_TZ: zone },
  });
  if (result.status !== 0) failed = true;
}
process.exit(failed ? 1 : 0);
