---
name: vna-measurement-setup
description: "Owner's VNA kit: Planar S50180 + АКМ, СИ registry numbers, ACM-only calibration, stand layout, S2VNA COM facts"
metadata:
  type: project
---

Inventory prefixes (owner 12.11): instruments, tools and VNA accessories «СИ.NNN», equipment «ОБ.NNN», applicators = their
M/A/S code.

Registry (Качество → Средства измерения): СИ.001 Arinst VNA-DL (own app, no automation → «Снять с ВАЦ» takes the newest
saved .s1p); СИ.002 Planar S50180 (ports N female, 100 kHz–18 GHz, type approval 82102-21); СИ.003 kit 6650F27 (passport
coefficients = S2VNA built-in kit #28); СИ.004 SMA-MF06; СИ.005 N kit; СИ.006–009 ADP1A 35M-35F ×2, 35F-35F ×2 (СИ.009 the
better); СИ.010–013 placeholders; СИ.014–097 cheap adapters; СИ.098–103 Planar test cables (C50NMIIIM.2, C50SMNM.2,
C50NMNM.2, two each); СИ.104 АКМ ACM2520-111 (ports 3.5 mm female). Serial numbers: the prod registry.
Of the cheap adapters, B-311 / F-311 / F-322 are 75 Ω: never in a 50 Ω chain.

## Calibration and stand
- ACM only (owner 26–27.11): no confidence test, no port LOAD, no cable flex check; measuring starts right after the ACM
  calibration. SMA-MF06 standards are characterized on that same calibration and stored per standard.
- Stand (owner 03.12): СИ.006 (port 1) and СИ.007 (port 2) stay on the port cables permanently, INSIDE the calibration
  (plane = their outer 3,5 мм male end). A plain SMA DUT goes through СИ.008/009 + a cheap SMA m–m / m–f adapter (wear lands
  on it, both corrected by ERP); SMA f–f adapters are not used. Other series: split a back-to-back pair (2x-thru) for now.
  No «from 10 МГц» floor; points over VNA capacity → VNA maximum, no block (#1113).
- The permanent port adapters are never de-embedded.
- No N/BNC/TNC/MCX loads yet; the owner buys them later one by one.
- `docs/vna/bench-protocol-v2.md` and СТО ФРАК-002 may still describe the old confidence-test / LOAD / flex steps: the
  26–27.11 decision wins.
- All accessories are shared between instruments, none bound to one VNA (owner 16.11). Open: bind each port adapter to its
  cable card rather than to the VNA.

## S2VNA on the ОТК PC
- COM `S2VNA.Application` works without setup; not in the ROT → readiness = process + USB VID_2226; SCPI socket off.
  АКМ calibration `ECAL.SOLT2` (~21 s); a fresh sweep needs BUS trigger + `TRIG:SING` + `*OPC?`.
- The non-elevated agent can't attach to an elevated S2VNA (server says «не в сети»): start S2VNA via `explorer.exe <path>`
  and restart the agent task. Claude's shell is elevated → run COM scripts via `explorer.exe <file>.cmd`.
- Don't leave the operator's selected calibration kit changed. Details: `docs/vna/s2vna-commissioning-2026-11-14.md`.
- ArinstVL there has its update check patched out on the owner's request (recipe: brain [[erp-next-infra]]); an update
  overwrites the patch.
- A new СИ «not needing verification» usually has a primary one in ФГИС «Аршин» (fgis.gost.ru) — look there before asking.
Related: [[coax-vswr-acceptance]], [[use-ssh-dont-ask-owner]].
