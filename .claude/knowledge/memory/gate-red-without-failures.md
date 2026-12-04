---
name: gate-red-without-failures
description: "CI `check` on the head SHA is the gate; local-only false reds (red with every test passing) and which drift tests can never go red"
metadata:
  node_type: memory
  type: project
  originSessionId: b64a8917-d86d-4437-9a3c-8986b777200e
  modified: 2026-09-28T12:40:13.943Z
---

- THE gate is CI `check` on the exact PR head SHA (every job SUCCESS; owner 03.12). The local full `npm run check` is only for reproducing a CI failure; the false reds below are all local-only.
- Fixed 2026-09-28: `npm run test:backend` used to exit 1 with all tests green. The cause was not the non-ASCII
  user name. pytest's numbered temp dirs publish `pytest-current`, which Windows creates as a *file* symlink
  to a directory; `stat()` on it raises `PermissionError [WinError 5]` in session-finish cleanup.
  `backend/tests/conftest.py` now sets a per-process `--basetemp` (`%TEMP%/erp-pytest-<pid>`), so the link is
  never created. It also calls `gc.collect()` before deleting that dir, otherwise open SQLite files keep it
  locked. If exit 1 comes back with green tests, check that conftest first.
- `npm run check` is one `&&` chain — it stops at the first red stage, so backend/frontend never run after an
  architecture failure; run the stages separately to get real counts.
- SUPPLYMAP drift is no longer a thing: since 05.10.2026 the architecture tests only check module boundaries and that
  each `SOURCE.json` keeps its frozen `sourceCommit` (nothing reads `../SUPPLYMAP`); the drift hook is not wired.
  History of the old drift checks: `docs/audit/codex-port.md`.

- Known local-only red (20.11.2026): `tests/test_safe_logging.py::test_uvicorn_requests_do_not_persist_public_signature`
  fails with `UnicodeDecodeError ... byte 0xc0` when pytest runs from Git Bash (as `npm run check` does): the uvicorn
  traceback in the log holds the Cyrillic path in cp1251. Proven pre-existing on a pre-slice checkout; passes from
  PowerShell and on Linux CI. Not a slice failure — cite this note plus green CI `check`, don't debug it again.

**Why:** exit 1 with green tests wastes a debugging round. **How to apply:** check conftest first, then run the
stages one by one. Hub: [[erp-next-hub]].

- 26.11: `npx tsc --noEmit -p .` in `frontend/` checks NOTHING (tsconfig.json only has project references) and prints
  nothing — a false «clean». Type-check with `npx tsc --noEmit -p tsconfig.app.json` (the CI `check` runs the build).

- 03.12: `tests/production/test_resource_infrastructure.py::test_busy_production_answers_503_with_retry_after` gives 404
  instead of 503 when a local `frontend/dist` exists (`main.py` mounts StaticFiles on «/»). Proven: dist moved aside →
  14/14. Local-only; cite this note plus green CI, don't debug it again.
