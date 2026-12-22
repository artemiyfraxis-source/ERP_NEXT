---
name: maker-docs-from-russia
description: "te.com, molex.com, mouser, digikey and others block Russian IPs; what works for crimp specs and drawings"
metadata:
  type: reference
---

From this machine te.com, molex.com, mouser, farnell, rs-online, digikey and octopart answer 403 even in a real browser —
a geo block, not bot protection (17.10.2026).

What works:
- Web Archive **from the browser** (chrome-devtools MCP); curl gets 429. TE: archived `te.com/en/product-<PN>.datasheet.pdf`
  → drawing number → CDX search `DocNm=<number>&` → `id_` PDF link.
- jst.com/resources/application-tooling-guide/crimp-style/ (browser only).
- Mirrors: datasheets.ibselectronics.com (browser), static.chipdip.ru (curl with Referer chipdip.ru), cdn.eicom.ru.
- Pin-1 checks: KiCad footprints + EasyEDA/LCSC footprints, calibrated on families with a maker drawing.
- **GitHub runner fetcher:** branches `tools-fetch-*` hold only `.github/workflows/fetch-docs.yml` + `urls.txt`
  (`name<TAB>url`); push → the runner curls each URL → artifact `docs-<sha>`. web.archive.org and mouser/jae answer there;
  te.com and amphenolrf direct still 403, molex.com hangs. Never merge those branches.
- The geo block comes from the PC's VPN exit being inside Russia; exit server, token and routing: brain note
  `stealthsurf-provider`.

Doesn't work: r.jina.ai, Google Translate proxy, device.report, alldatasheet.
Journal: docs/data «БД.ТЕР — где брать спецификации без регистрации 17.10.md». URL shapes per maker: brain note
`datasheet-url-patterns`. Related: [[terminals-and-applicators]], [[prod-reference-write]], [[coax-data-sources]].
