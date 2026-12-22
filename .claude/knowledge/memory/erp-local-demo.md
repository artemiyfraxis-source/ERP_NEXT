---
name: erp-local-demo
description: "Running ERP locally to show or screenshot it — preview vs seeded demo, ports, seeding via API"
metadata:
  type: project
---

- Production is the shop server ([[erp-server]]).
- Local runs: `.claude/launch.json` preview (`erp-api` 8021 over `backend/preview.db`, `erp-web` 5176) or the seeded demo
  `scripts/demo/run-demo.ps1` / `run-demo.sh` over `backend/demo.db` (demo staff Demo-2026!). Both default to 8021/5176:
  a second instance (demo next to the preview, parallel workers) gets its own `-ApiPort/-WebPort`
  (→ `ERP_API_PORT` / `ERP_WEB_PORT`).
- `seed_demo.py` fills every section via the HTTP API (needs `x-csrf-token` from cookie `erp_csrf` and `Idempotency-Key`;
  outbox via `python -m app.outbox_worker --once`).
- Remote Control sessions start in Auto mode even with `defaultMode: bypassPermissions`; DB swaps and key work are run by
  the owner in PowerShell.
- `scripts/auto-update-local.ps1` / `update-local.ps1` still exist; their pitfalls are in the script headers.
