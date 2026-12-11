---
name: live-data-protocol
description: "Why production rehearsal exists and how update.sh/rehearse.sh validate a restored copy"
metadata:
  node_type: memory
  type: feedback
  originSessionId: 6b98e0d2-15aa-4b5d-9f38-40d68dd980c1
  modified: 2026-11-12T12:00:00.000Z
---

Why (05.10): real stock, orders and reserves already lived in production; automatic updates could apply a merged migration without a person watching. An empty-table migration exposed the missing rehearsal gate.

The binding rule is `.claude/team/RULES.md` «Live-data protocol»; this note records mechanics only.
- `deploy/update.sh` takes a pre-update dump; `deploy/rehearse.sh` restores it into throwaway compose project `erp-rehearsal`, snapshots row counts/invariants via `app.db_integrity`, upgrades, compares and probes the API. A red rehearsal stops the production update.
- Migrations run in the update script, not on container startup. `DESTRUCTIVE = True` additionally needs the approved revision id in «Обновить сервер».
- Keep restored-copy, upgrade and reconciliation evidence with migration PRs per RULES.md.
Pre-merge branch rehearsal (coordinator recipe, 26.11; no script exists):
- Dump: newest existing `/opt/erp/backups/pre-update/*.dump`, verify its `.sha256`. Never `erp.sh backup-now` (it evicts the daily copies).
- Image: free disk ≥ 10 GB; source into a temp dir; `docker build -t erp-next:reh-<branch> -f Dockerfile .`.
  Get the source ON the server: `curl -fsSL https://codeload.github.com/artemiyfraxis-source/ERP_NEXT/tar.gz/<sha>`,
  `gzip -t`, `tar -xz --strip-components=1` (public repo). scp of the ~130 MB archive from the owner's PC breaks over
  Tailscale (27.11: «Broken pipe», a half tar) — and `tar … && rm` under `set -e` does not stop on that failure.
- Template: previous rehearsal scripts under `/tmp/reh<PR>` on erp-server (HEAD/DOWN vars; pre-upgrade the copy to DOWN when the dump is older); they may have been cleaned — then rebuild from the steps here.
- `sudo` drops env vars — a GRN run silently used the LIVE image and «passed». Use `sudo -n env ERP_CANDIDATE_IMAGE=… bash deploy/rehearse.sh <dump> <head>`
  (or `--preserve-env`); before restoring, verify the container runs the branch image and `alembic heads` names the branch head.
- Never run it while any `update-server.yml` release runs (check `gh run list --workflow update-server.yml` and
  `ps aux | grep update.sh` on the server): update.sh rehearses in the same compose project `erp-rehearsal`, and on
  07.12.2026 a branch rehearsal killed two production releases' pg_restore. Other sessions may be releasing — ask the board/coordinator.
- Trap-remove the image, temp dir, any leftover `erp-rehearsal` project, volumes, network. Never touch the `erp` project.
- PR body: dump name + sha, upgrade → `app.db_integrity` compare, changed tables before/after, orphan FK count, `/api/health?db=1`
  naming the head, downgrade to the previous head (state equals before) and re-upgrade (same result). Examples: reh1022, reh1031.
- `guard-danger.mjs` normally asks before `alembic downgrade`; since #1160 it exempts a downgrade when EVERY downgrading segment names `-p erp-reh*` or `COMPOSE_PROJECT_NAME=erp-reh*` (the rehearsal project). Anything touching the live `erp` project still asks.
Related: [[erp-server]], [[prod-reference-write]].
