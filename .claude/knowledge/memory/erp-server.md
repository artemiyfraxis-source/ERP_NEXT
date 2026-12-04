---
name: erp-server
description: "Production server — own Ubuntu PC in the shop, Docker deploy, LAN + Tailscale, backups, how to push a release"
metadata:
  node_type: memory
  type: project
  originSessionId: 19b4b321-0510-4f61-9970-d9722981d5ea
  modified: 2026-11-19T20:59:43.901Z
---

- Host: the owner's own PC in the shop (not VPS/Timeweb — never raise it again). Ubuntu Server 24.04, hostname `erp-server`, `/opt/erp` (account, IPs: see brain [[erp-next-infra]]). Fallback: WSL2.
- Deploy (PR #70, #77): Dockerfile + `deploy/` compose — postgres16, api with the site, worker, caddy, backup loop (`deploy/backup-loop.sh`: nightly 03:00 — 7 daily, no weekly/monthly since 26.10 (owner: «бекап недельной давности»); daytime every 3 h at 9–21 MSK, 15 kept, PR #272). Off-server copy: the owner's PC pulls the newest dump daily over Tailscale and checks SHA-256 (`deploy/pull-backup.ps1`, scheduled by `register-pull-backup.ps1`, into `~\Documents\ERP-backups`). Docs `deploy/README.md`, plan `docs/launch/CUTOVER.md`. Mode `lan`: http://<server LAN IP> inside the shop; from anywhere — https://erp-server.tail811f20.ts.net (Tailscale Funnel on, proxies 127.0.0.1:80; checked 05.10.2026 — public, answers 200).
- Release procedure: `.claude/team/RULES.md`; owner authority and batching: [[owner-working-rules]].
- Reaching it from the owner's PC (fixed 2026-10-04): the PC is not on the shop LAN and StealthSurf VPN owns the default route, so the LAN address gives a fake handshake + `Connection reset`. Use Tailscale: installed on the PC, node `erp-server`. Windows Firewall here has DefaultOutboundAction=Block, so an outbound allow rule «ERP: исходящие в Tailscale» was added. SSH address, user and key: brain [[erp-next-infra]]; compose only via `sudo -n /opt/erp/app/deploy/erp.sh ps|logs|cli …`; deployed commit = last line of `/opt/erp/status/update-last.log`.
- SSH «kex_exchange_identification: Connection closed by remote host» while the site answers (19.10.2026, 21:03→night): not the server — Tailscale on the PC was logged out («Tailscale is starting»), so the Tailscale address went into the StealthSurf VPN. Check `tailscale status` first; the owner logs Tailscale back in.
- Production screen access and login handling: [[prod-screen-check]].
- PostgreSQL: all FKs DEFERRABLE INITIALLY DEFERRED (`migrations/env.py`) — no ORM relationships, insert order not guaranteed; SQLite tests don't check FKs.
- Real data on server: `deploy/load-real-data.sh base | projects | stock [--yes]`.
- Owner's manual part: erp-server key on GitHub, Ubuntu from USB with Import SSH identity, BIOS Power On, sudoers + Tailscale line, send the IP.

Related: [[google-wiring]], [[erp-local-demo]], [[staff-and-sites]]. Hub: [[erp-next-hub]].
- Network (09.10.2026): shop router replaced by a Keenetic after a building outage (server offline 06.10 22:30 → 09.10). prepare-host.sh pins a STATIC netplan (dhcp4 false; file path in brain [[erp-next-infra]]) — a router with another subnet/gateway takes the server offline; fix on console: move that netplan file to /root/ + `netplan apply`, then reserve the IP on the router instead.
- SSH from Git Bash (11.10.2026): `/usr/bin/ssh` (OpenSSH 10.5, MSYS) mangles the Cyrillic home path, can't open `~/.ssh/known_hosts` and fails with «Host key verification failed» — the server key did NOT change (fingerprint: brain [[erp-next-infra]]). Use Windows OpenSSH from PowerShell: `& "C:\Windows\System32\OpenSSH\ssh.exe" -i "$HOME\.ssh\erp_server" <user>@<tailscale addr> …` (values in the brain note). Never bypass host-key checking.
- `erp.sh cli …` (docker compose run) reads stdin: inside an `ssh … 'bash -s' <<EOF` script it swallows every line after
  it — the rest of the script silently never runs (26.10: an `--apply` import "printed nothing" and wrote nothing). Give
  each `erp.sh cli` its own ssh call, or add `< /dev/null`; long runs → `nohup … > /tmp/x.log 2>&1 &` and read the log.
- Read-only DB access for non-developers (Даша/YdO since 28.10.2026, Vasily since 05.11; owner asked; never the root `erp` key): a locked-password Linux user per person, an sshd Match block with ForceCommand `sudo -n /usr/local/bin/erp-ro`, no tty/forwarding/password, and a sudoers entry for that script only. The script runs `docker exec -u postgres erp-db-1 psql -U erp_ro -c <query>`, refuses psql meta-commands (`\!` = shell in the container). PG role `erp_ro`: no password (local trust only), SELECT on all tables + default privileges for new ones from role `erp`, read-only transactions, 300 s timeout; REVOKEd on identity_credentials / identity_sessions / identity_api_tokens / identity_login_throttles and `warehouse_upd_llm_settings.api_key`. A new table with secrets → REVOKE it from `erp_ro`. They reach the server only after the owner shares the `erp-server` node to their Tailscale account. User names, conf file names, key location: brain [[erp-next-infra]]. Not in RULES.md: not developers, guard-danger doesn't apply. Extra devices of a user only need their `.pub` appended to that user's `authorized_keys`, keeping the existing key.
- OpenSSH 10 on the server penalises a source address after failed auths (PerSourcePenalties): a burst of bad-key
  attempts locked my own server ssh out for ~1 min (28.10). Test new accounts one connection at a time.
