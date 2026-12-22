---
name: shop-machines
description: "Shop machines from ERP: ОБ.019 HMI control (built), BZW PLC probe; write rules"
metadata:
  type: project
---

## ОБ.019 (laser cut/strip line)
- Built: `production/machine_control.py` (commands `hmi_open` / `hmi_close`, migration 0211, agent 1.5.1 on its PC).
- Bus (proven 18.11): Modbus RTU on COM8 (38400 8N1, slave 1, Dn = holding n); D32 = cut length, int32 ×0.01 mm, low word
  first. COM8 has a single master: PXS_HMI or our agent, never both. While operators run PXS_HMI never touch COM8 — watch
  only its logs (D:\TextLog, D:\AlarmLog).
- Start/reset need HMI context: D730=13, date D1087..1089 rewritten each second, D600 bit1 held 1.5 s → homing D766=102;
  start D599 bit0 held 1.5 s in Cycle mode (D20=1), D22 = T.Finish+1; D766=107 / D782=5 «Total finish» is normal. E-stop
  also powers off its PC; run bus scripts ON the PC detached from SSH (address: brain [[erp-next-infra]]).
- Owner-approved recipe ПВАМ 0,35: strip 5/5 mm (D34/D38=500), pull-off 5/5 (D36/D40=500; 0 = only scored), blade Dia 0.80
  (D42=80), back-off 0.10 (D43=10). ПВАМ 0,35 at blade 0.90 scored too shallow.
- Owner flow (18.11): through «Наладка оборудования»; the operator checks the machine state, then corrects, and ERP
  collects corrections: start = last verified recipe (machine + cable), else ETK nominal; live PLC values beside it; each
  correction journaled; «Сохранить версию» stores actual values. Corrections go through ERP, not PXS_HMI.
- **Any new bus write** beyond the built commands needs the owner present and an explicit go.

## BZW cut/strip machines (ОБ.094 and others)
- PLC-based; owner 16.11: «мы сами хотим управлять» — no vendor MES, don't ask the vendor for the register map.
- ОБ.094 has a mini-PC. Its wired port goes into the machine and carries EtherCAT (the motion fieldbus): protocol bindings
  are off, passive capture only, never transmit.
- PLC Xinje XLH-24A16, HMI TouchWin TGA63G-MT. HMI↔PLC line: Modbus RTU 115200 8N1, station 1. ERP access: Modbus TCP 502 (addresses: brain), works beside the HMI. No HMI
  source and the PLC program is protected → map by observation: read-only logger task «Fraxis OB094 logger (read-only)»
  writes C:\ProgramData\fraxis-ob094\changes.log; correlate with ERP cutting jobs, or tap the HMI↔PLC line (RX only).
  ОБ.094 logger task was created for 30 days from ~26.11; check it still runs.
- Probe (read-only, stdlib Python): `~/Downloads/BZW разбор/bzw_probe.py`.
- **Never write a machine register** before the mapping is confirmed read-only; counters into the cutting task first, jobs
  from the ETK only after the map is verified on an idle machine.
Related: [[module-production]], [[cut-and-marking]].
