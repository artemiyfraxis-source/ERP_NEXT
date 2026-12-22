---
name: live-data-protocol
description: "Prod-copy rehearsal recipe: update.sh/rehearse.sh mechanics, own compose project, PR evidence"
metadata:
  type: feedback
---

The binding rule is `.claude/team/RULES.md` «Live-data protocol»; this note records mechanics only. Why it exists (05.10):
real stock, orders and reserves live in production and automatic updates apply merged migrations with nobody watching.

- `deploy/update.sh` takes a pre-update dump; `deploy/rehearse.sh` restores it into the throwaway compose project
  `erp-rehearsal`, snapshots row counts and invariants (`app.db_integrity`), upgrades, compares and probes the API. A red
  rehearsal stops the production update. Migrations run in the update script, never on container start;
  `DESTRUCTIVE = True` also needs the approved revision id in «Обновить сервер».
- **No manual rehearsal while the server update runs, and no server update while a manual rehearsal runs.**
  `deploy/rehearse.sh` as-is, or anything named `erp-rehearsal`, never while an `update-server.yml` run is active (check
  `gh run list --workflow update-server.yml` and `ps aux | grep update.sh` on the server): update.sh rehearses in that
  project, and on 07.12.2026 a branch rehearsal killed two production releases' pg_restore.
- Only rehearsals under their own `-p erp-reh<PR>` compose project run in parallel with each other (scripts in the
  private `erp-tools/reh/` folder next to the repo); only a release and a prod data write are exclusive.
- Never touch the `erp` project.

Pre-merge branch rehearsal (recipe 26.11):
- Dump: the newest `/opt/erp/backups/pre-update/*.dump`, verify its `.sha256`. Never `erp.sh backup-now` (evicts daily copies).
- Image: free disk ≥ 10 GB; source into a temp dir; `docker build -t erp-next:reh-<branch> -f Dockerfile .`. Get the source
  ON the server (`curl -fsSL https://codeload.github.com/artemiyfraxis-source/ERP_NEXT/tar.gz/<sha>`, `gzip -t`,
  `tar -xz --strip-components=1`): scp from the owner's PC breaks over Tailscale, and `tar … && rm` under `set -e` does not
  stop on that failure.
- Templates of earlier runs: `/tmp/reh<PR>` on the server (HEAD/DOWN vars); pre-upgrade the copy to DOWN when the dump is
  older. They may have been cleaned — rebuild from these steps.
- `sudo` drops env vars — a run silently used the LIVE image and «passed». Use `sudo -n env ERP_CANDIDATE_IMAGE=… bash …`
  (or `--preserve-env`); before restoring, verify the container runs the branch image and `alembic heads` names its head.
- Trap-remove the image, temp dir, the rehearsal project, its volumes and network.
- PR body: dump name + sha, upgrade → `app.db_integrity` compare, changed tables before/after, orphan FK count,
  `/api/health?db=1` naming the head, downgrade to the previous head (state equals before) and re-upgrade (same result).
- `guard-danger.mjs` DENIES `alembic downgrade` for the owner's identity outside an `erp-reh*` rehearsal (it asks other
  identities). Since #1160 a downgrade is exempt only when EVERY downgrading segment names `-p erp-reh*` or
  `COMPOSE_PROJECT_NAME=erp-reh*`; anything touching the live `erp` project is never exempt.
Related: [[erp-server]], [[prod-reference-write]].
