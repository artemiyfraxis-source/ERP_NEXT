---
name: adapter-resource-series-norm
description: No-name brass RF adapters get the series-norm mating resource (500), not maker typicals; control stays 12 months / 100 matings
metadata:
  type: project
---

Owner 04.12.2026 («да давай так»): mating resource on no-name adapters (S-322, B-311, SN-321 …) = the series norm — 500
for SMA/N/TNC (MIL-PRF-55339/39012) and BNC (IEC 61169-8 табл. 9), marked as «норма серии», not Amphenol's 100 for
brass. Periodic control stays «12 месяцев или 100 сочленений» (owner: «если по нормам — оставляем»; Planar ADP1A
РЭ п. 3.2 and Keysight both say 100). ADP1A temperature is −60…+85 °C (РЭ табл. 2.5–2.7), never +110.

**Why:** cards said «Ресурс не указан»; owner wants every adapter filled from norms.
**How to apply:** values and sources in `docs/data/coax-series-resource-temp-2026-12-04.md`; F (75 Ω), RP-SMA, тип III
have no norm — leave empty rather than invent. Related: [[coax-data-sources]], [[maker-docs-over-shop-values]].
