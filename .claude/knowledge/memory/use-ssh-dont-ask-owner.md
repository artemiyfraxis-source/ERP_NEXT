---
name: use-ssh-dont-ask-owner
description: "Shop PCs: do software steps over SSH yourself, never ask the owner; print queues, warehouse agent, ОТК PC and label-queue facts"
metadata:
  type: feedback
---

Owner 23.11.2026, after I asked him to close ArinstVL on the VNA PC for a probe: «и зачем тебе моё участие, если у тебя
полный доступ по SSH».

**Why:** the shop PCs (warehouse, VNA/ОТК PC, ОБ.019, Godex ОБ.101/ОБ.102) are reachable through the erp-server jump;
asking the owner to do software actions there wastes his time. This repo is public, so no addresses or users here.
**How to apply:** for any software step on a shop PC (close or start a program, copy a script, run a read-only probe,
check a port or process) use SSH yourself — hosts, users, keys and the recipe (temp `-F` config, 8.3 key paths,
`-EncodedCommand`, scp for files > ~8 KB) are in the private brain note `erp-next-warehouse-pc-ssh` (Obsidian MCP).
GUI programs for the operator must start in session 1 via a one-shot scheduled task (`-LogonType Interactive`), never
from the SSH session. Search for the exact exe by name or uninstall key — a `*-setup*.exe` in Temp is an installer
(23.11 I launched one by mistake). When the label or scan agent misbehaves, fix it over SSH instead of sending the owner
commands (his chat mangles pasted commands). Ask the owner only for physical actions or product decisions.

**Owner 22.12.2026** («а ты можешь без меня, а то что я открой — ты никак не ограничен»): software steps on his own PC
are the session's too — close and reopen desktop apps (Obsidian), start and stop local services, install what a task
needs in a user folder. Ask him only for what a session cannot do: a physical action, a click that needs administrator
rights, a login or revocation on an outside service, money, product choices.

## Print state (owner 19.11: «ну ты мог посмотреть»)
ERP only knows `spooled` (Godex buffers); the shop PC's Windows queue shows what is left: over SSH,
`Get-PrintJob -PrinterName 'Godex EZ2350i'` (count + first job status) and the agent.log tail. Ask only about what can't
be seen remotely (crumpled or lost flags, physical defects).

## ОТК / VNA-bench PC
Since 02.12.2026 it runs under a local administrator account with autologon (account, IP, password location: brain
[[erp-next-infra]]). The owner's Microsoft account was removed at his request: never recreate a personal account.
- SSH: the local account only, key auth only. The agent token in `C:\ProgramData\FraxisPrintAgent` is DPAPI-encrypted for
  that user. Scheduled tasks «Fraxis — печать этикеток» and «FraxisCap» run as the local user (Interactive); S2VNA is in
  its startup and keeps settings in `C:\VNA\S2VNA`.
- Canon iR C3326 colour MFP is on this PC by USB (queue «Canon iR C3326 (UFR II)»); ERP passport printer = this queue with
  auto-print after a passing measurement.
- The station manifest `C:\ProgramData\FraxisPrintAgent\vna-control\commissioned.json` pins the АКМ
  `registry_fingerprint`. Any edit of the АКМ card in ERP changes `kit_fingerprint` and calibration then fails
  «определение набора в ERP не соответствует манифесту станции». Replace the fingerprint with the one from the failed
  `begin_calibration` command args (keep a backup). Do it deliberately after any АКМ card change → [[vna-measurement-setup]].

## GRN label queue
The server never prints. Jobs are queued in `warehouse_label_jobs` (migration 0141); an agent on the warehouse Windows PC
(`tools/print-agent/install.ps1 -Token …`, API token scope `labels:print`, TSC MB341 on USB) claims and prints them;
«Склад → Оборудование» shows the agent status. Presets 58×30, 58×40 (default), 100×50. TSD: `<server>/tsd`, PIN login;
device logs in `ERP_DEVICE_LOG_DIR`.

Related: [[erp-server]], [[receiving-and-upd-scan]], [[print-documents-from-laptop]].
