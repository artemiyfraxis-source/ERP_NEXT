import { spawnSync } from "node:child_process";
import { existsSync } from "node:fs";
import { join } from "node:path";
import { shardTargets } from "./backend-shards.mjs";

const root = join(import.meta.dirname, "..");
const candidates = [
  process.env.ERP_PYTHON,
  join(root, "backend", ".venv", "Scripts", "python.exe"),
  join(root, "backend", ".venv", "bin", "python"),
  "python",
].filter(Boolean);

const python = candidates.find((candidate) =>
  candidate === "python" || existsSync(candidate),
);
// ERP_TEST_SHARD=i/N (CI matrix): run only shard i of N, split by measured file run time (scripts/backend-shards.mjs).
// ERP_TEST_JUNIT=<file> (CI): also write a junit report — the source of scripts/refresh-backend-timings.mjs.
const targets = shardTargets(process.env.ERP_TEST_SHARD, join(root, "backend"));
const junit = process.env.ERP_TEST_JUNIT ? ["--junitxml", process.env.ERP_TEST_JUNIT] : [];
// ERP_TEST_WORKERS=<n> (own CI runners, scripts/ci/prepare-runner.sh): several shards share one host, so each takes n
// workers instead of every core of the host.
const workers = process.env.ERP_TEST_WORKERS || "auto";
const result = spawnSync(
  python,
  // pytest-xdist: test files spread over all cores (a file stays on one worker — its module fixtures and files are shared).
  ["-m", "pytest", ...targets, "-q", "-n", workers, "--dist", "loadfile", ...junit],
  { cwd: join(root, "backend"), encoding: "utf8", stdio: "inherit" },
);

if (result.error) {
  console.error(`Cannot run backend tests with ${python}: ${result.error.message}`);
  process.exit(1);
}
process.exit(result.status ?? 1);
