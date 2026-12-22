---
name: gate-red-without-failures
description: "CI `check` on the head SHA is the gate; known local-only false reds"
metadata:
  type: project
---

- THE gate is CI `check` on the exact PR head SHA (every job SUCCESS). The local full `npm run check` is only for
  reproducing a CI failure.
- Exit 1 with all tests green on Windows: check `backend/tests/conftest.py` first (per-process `--basetemp`, `gc.collect()`
  before deleting it).
- `npm run check` is one `&&` chain: it stops at the first red stage; run the stages separately for real counts.
- Local-only red: `tests/test_safe_logging.py::test_uvicorn_requests_do_not_persist_public_signature` fails with
  `UnicodeDecodeError` when pytest runs from Git Bash (cp1251 path in the traceback); passes from PowerShell and on CI.
- Local-only red: `tests/production/test_resource_infrastructure.py::test_busy_production_answers_503_with_retry_after`
  gives 404 when a local `frontend/dist` exists (StaticFiles mounted on «/»).
- `npx tsc --noEmit -p .` in `frontend/` checks NOTHING (only project references) — use `-p tsconfig.app.json` or `tsc -b`.

**Why:** a false red costs a debugging round. **How to apply:** cite this note plus a green CI `check`, don't debug again.
