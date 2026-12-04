---
name: otk-pc-local-account
description: "ОТК/VNA PC DESKTOP-PTA57QF runs under a local account (02.12.2026); SSH key-only; Canon iR C3326 is the ОТК passport printer; names/IP in brain erp-next-infra"
metadata:
  node_type: memory
  type: project
  originSessionId: 897930ed-5259-4948-8aa2-adab81111703
  modified: 2026-12-02T13:06:34.282Z
---

Since 02.12.2026 the ОТК / VNA-bench PC (DESKTOP-PTA57QF) runs under a local administrator account with autologon
(account name, IP and password location: brain [[erp-next-infra]]). The owner's Microsoft account was removed at his
request; its leftover files are in that user's Documents.

- SSH: the `vna` alias in the scratchpad `vna/shop.cfg` must use the local account (not the removed Microsoft one); key auth only (PasswordAuthentication no,
  backup `sshd_config.bak-pw-1202`). The agent token in `C:\ProgramData\FraxisPrintAgent` is DPAPI-encrypted for that local user.
- Scheduled tasks «Fraxis — печать этикеток» and «FraxisCap» run as the local user (Interactive); S2VNA is in its startup and
  keeps its settings in `C:\VNA\S2VNA` (shared).
- Canon iR C3326 colour MFP is on this PC by USB (driver Canon Generic Plus UFR II 3.50, queue «Canon iR C3326 (UFR II)»);
  ERP passport printer = this queue with auto-print after a passing measurement.

**Why:** owner asked to drop his personal Microsoft profile from the shop PC and to print passports there.
**How to apply:** remote work on this PC goes through the local account; never recreate a personal account. Related:
[[vna-measurement-setup]], [[use-ssh-dont-ask-owner]].

- The station manifest `C:\ProgramData\FraxisPrintAgent\vna-control\commissioned.json` pins the АКМ `registry_fingerprint`.
  Any edit of the АКМ card in ERP (RF interfaces, verification, definition) changes ERP's `kit_fingerprint` and calibration
  then fails «определение набора в ERP не соответствует манифесту станции». 02.12 fixed by replacing the fingerprint with the
  one from the failed `begin_calibration` command args (backup `commissioned.json.bak-1202`). Do this deliberately after
  any АКМ card change.
