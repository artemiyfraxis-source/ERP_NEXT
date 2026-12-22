---
name: erp-server
description: "Production server — own Ubuntu PC in the shop, Docker deploy, LAN + Tailscale, backups, gotchas"
metadata:
  type: project
---

- Host: the owner's own PC in the shop (not VPS/Timeweb — never raise it again). Ubuntu Server 24.04, hostname
  `erp-server`, `/opt/erp` (account, IPs: brain [[erp-next-infra]]). Fallback: WSL2.
- Deploy: Dockerfile + `deploy/` compose — postgres16, api with the site, worker, caddy, backup loop
  (`deploy/backup-loop.sh`: nightly 03:00, 7 daily, no weekly/monthly; every 3 h 9–21, 15 kept). Off-server copy: the
  owner's PC pulls the newest dump daily over Tailscale and checks SHA-256 (`deploy/pull-backup.ps1`, into
  `~\Documents\ERP-backups`). Docs `deploy/README.md`, plan `docs/launch/CUTOVER.md`. From anywhere:
  https://erp-server.tail811f20.ts.net (Tailscale Funnel).
- Release procedure: `.claude/team/RULES.md`; authority and batching: [[owner-working-rules]].
- From the owner's PC use Tailscale (node `erp-server`): the PC is not on the shop LAN, and its Windows Firewall blocks
  outbound by default (rule «ERP: исходящие в Tailscale»). SSH address, user, key and client quirks: brain
  [[erp-next-infra]]; compose only via `sudo -n /opt/erp/app/deploy/erp.sh ps|logs|cli …`; deployed commit = last line of
  `/opt/erp/status/update-last.log`.
- SSH «Connection closed by remote host» while the site answers: Tailscale on the PC is logged out. Check
  `tailscale status` first; the owner logs it back in.
- Git Bash `/usr/bin/ssh` mangles the Cyrillic home path and fails with «Host key verification failed»: the server key did
  NOT change. Use Windows OpenSSH (recipe: brain [[erp-next-infra]]). **Never bypass host-key checking.**
- The server penalises a source address after failed logins (locked out ~1 min, 28.10): test new accounts one connection
  at a time.
- A shared ERP devbox exists (owner 04.12): ERP_NEXT will move there later. Until then it is NOT our runtime (no night
  runs, releases or prod). Access and limits: brain [[erp-next-infra]] «Devbox».
- PostgreSQL: all FKs are DEFERRABLE INITIALLY DEFERRED (`migrations/env.py`) — no ORM relationships, insert order not
  guaranteed; SQLite tests don't check FKs.
- Real data on the server: `deploy/load-real-data.sh base | projects | stock [--yes]`.
- `prepare-host.sh` pins a STATIC netplan (path: brain): a router with another subnet or gateway takes the server offline;
  fix on the console — move that file away, `netplan apply`, then reserve the IP on the router.
- `erp.sh cli …` (docker compose run) reads stdin: inside `ssh … 'bash -s' <<EOF` it swallows the rest of the script (an
  `--apply` import «printed nothing» and wrote nothing). One ssh call per `erp.sh cli`, or `< /dev/null`; long runs →
  `nohup … > /tmp/x.log 2>&1 &`.
- Read-only DB access for non-developers exists (layout and users: brain). The PG role is `erp_ro`: a new table with
  secrets → REVOKE it from `erp_ro`. Never give non-developers the deploy account's key.
Related: [[google-wiring]], [[erp-local-demo]], [[staff-and-sites]], [[prod-screen-check]].
