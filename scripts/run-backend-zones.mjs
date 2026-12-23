// Second, cheap pass of the backend's time tests with the test process in other zones. The shop's day, deadlines and
// printed dates come from ERP_SHOP_TZ (backend/app/shared/clock.py, Berlin), never from the zone of the process — so these
// files must pass wherever the process runs: UTC (containers, GitHub runners) and Moscow (the server until 22.12.2026).
// The main run (scripts/run-backend-tests.mjs) covers the whole suite in the runner's own zone.
//   node scripts/run-backend-zones.mjs                       — both zones
//   ERP_TEST_ZONES=UTC node scripts/run-backend-zones.mjs
import { spawnSync } from "node:child_process";
import { existsSync } from "node:fs";
import { join } from "node:path";

const backend = join(import.meta.dirname, "..", "backend");
// name → the offset in December and the POSIX form for Windows, whose C runtime does not know IANA names.
const KNOWN = { UTC: ["+0000", "UTC0"], "Europe/Moscow": ["+0300", "MSK-3"] };
const zones = (process.env.ERP_TEST_ZONES ?? Object.keys(KNOWN).join(",")).split(",").map((zone) => zone.trim()).filter(Boolean);
const FILES = [
  // the clock, dates stored as moments, clock-change days, durations
  "tests/shared/test_clock.py", "tests/workflows/test_shop_time_dst.py", "tests/production/test_instrument_validity.py",
  "tests/production/test_verification_day_prints.py", "tests/workflows/test_shift_zone_move.py", "tests/workflows/test_worktime.py",
  // the day of a moment: numbers, deadlines, reports, journals, digests
  "tests/operations/test_owner_alerts.py", "tests/requests/test_request_window.py", "tests/production/test_stats_since.py",
  "tests/production/test_qc_board_projects.py", "tests/production/test_instrument_passport.py", "tests/production/test_box_code.py",
  "tests/warehouse/test_journal.py", "tests/warehouse/test_writeoff_date.py", "tests/warehouse/test_stock_received.py",
  "tests/warehouse/test_grn_allocator.py", "tests/procurement/test_supplier_requests.py", "tests/purchasing/test_rfq_followups.py",
  "tests/references/test_instrument_validity_list.py", "tests/workflows/test_kit_arrival.py",
  // planning by the shift: starts sent with a zone, windows, downtime
  "tests/production/test_planned_start_zone.py", "tests/production/test_dispatch.py", "tests/production/test_downtime.py",
  "tests/production/test_workload.py", "tests/production/test_continue_work.py", "tests/workflows/test_ob099_api.py",
];

const python = [
  process.env.ERP_PYTHON, join(backend, ".venv", "Scripts", "python.exe"), join(backend, ".venv", "bin", "python"), "python",
].filter(Boolean).find((candidate) => candidate === "python" || existsSync(candidate));

function stop(message) {
  console.error(message);
  process.exit(1);
}

// A pass that checks nothing must not be green: no zones, an unknown one, a listed file renamed away.
if (!zones.length) stop("ERP_TEST_ZONES is empty: no zone to test in");
const unknown = zones.filter((zone) => !(zone in KNOWN));
if (unknown.length) stop(`Unknown zone: ${unknown.join(", ")} (known: ${Object.keys(KNOWN).join(", ")})`);
const missing = FILES.filter((file) => !existsSync(join(backend, file)));
if (missing.length) stop(`Listed test files are missing: ${missing.join(", ")}`);

let failed = false;
for (const zone of zones) {
  const [offset, posix] = KNOWN[zone];
  const env = { ...process.env, TZ: process.platform === "win32" ? posix : zone };
  const seen = spawnSync(python, ["-c", "import time; print(time.strftime('%z', time.localtime(1797897600)))"], { cwd: backend, encoding: "utf8", env });
  if (seen.stdout?.trim() !== offset) stop(`The process did not take the zone ${zone}: offset ${seen.stdout?.trim() || "unknown"}, expected ${offset}`);
  console.log(`\n── backend time tests, process zone ${zone} (${offset})`);
  const result = spawnSync(python,
    ["-m", "pytest", ...FILES, "-q", "-n", process.env.ERP_TEST_WORKERS || "auto", "--dist", "loadfile", ...process.argv.slice(2)],
    { cwd: backend, stdio: "inherit", env });
  if (result.status !== 0) failed = true;
}
process.exit(failed ? 1 : 0);
