---
name: coax-vswr-acceptance
description: "VSWR norms: assembly limit from its connectors, rounding to 0,05, СИ applicability from the item's own norm, concessions, adapter resource"
metadata:
  type: feedback
---

- Assembly: the limit comes from the components, never a generic «≤1,3» (owner 22.10). Γ = (КСВ−1)/(КСВ+1) per connector
  spec; Γmax = Γ1 + Γ2·10^(−2A/20) (A = cable loss one way, dB); КСВmax = (1+Γmax)/(1−Γmax). Below it = годная, whatever
  the ripple. A customer/КД norm overrides only when stated. Look up each connector's spec first.
- Rounding (owner 01.12): a norm computed «по комплектующим» is rounded to the NEAREST 0,05 (1,44 → 1,45; 1,96 → 1,95;
  1,425 → 1,45); a customer/КД norm stays as written. ETK, VNA bench and passport use the rounded value (СТО ФРАК-002 §13.2).
- СИ applicability: «Пригоден до X ГГц» = highest frequency within the item's OWN norm — maker spec → MIL-PRF-55339 sheet →
  else «норма не установлена». Never a shop threshold; 1.30 was never the owner's (18.11). Never attribute to the owner a
  number he did not say. The passport stays short, no sources printed.
- Concessions: «Допущен с отклонением» is built (role-restricted, reason, journal, bound over the norm;
  `instrument_concessions_api`). The verdict stays as measured; the concession is the owner's explicit act.
- СИ.034 (S-322, no maker spec): owner 18.11 «можно считать годным до 12 ГГц», the same evening preferred a proper
  re-measurement so the passport says «соответствует». If a concession is used it prints «Допущен к применению до 12 ГГц
  решением владельца 18.11.2026», never folded into the norm.
- Open: re-measure СИ.034 by СТО ФРАК-002 (3 connections, 120°).
- Adapter resource (owner 04.12, «оставь 500» 08.12): no-name SMA/N/TNC/BNC = series norm 500 matings («норма серии»), not
  maker typicals; periodic control 12 months or 100 matings; ADP1A −60…+85 °C. F, RP-SMA, тип III: no norm → empty.
  Values and sources: `docs/data/coax-series-resource-temp-2026-12-04.md`.
Related: [[vna-measurement-setup]], [[coax-data-sources]], [[fakra-708k]] (708К. never measured).
