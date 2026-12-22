# ERP_NEXT memory — open a note only when its hook matches the task
Procedure lives in erp-coordinator, the erp-worker card and erp-screens, not here.

## Sessions, owner
- [Session board](multi-session-board.md) — One coordinator; report to it
- [Owner rules](owner-working-rules.md) — What to decide without asking; batch releases
- [Owner time](owner-time-berlin.md) — Berlin everywhere; never MSK
- [Owner docs](owner-cant-open-artifacts.md) — Repo Markdown, GitHub links
- [Public repo](repo-public-ci.md) — What stays out of git

## Ops
- [Server](erp-server.md) — ssh refused, erp.sh eats stdin, netplan, erp_ro
- [Server CI](server-ci-account.md) — Fenced account; no Claude on server
- [Live data](live-data-protocol.md) — Rehearsal; never during a server update
- [Prod look](prod-screen-check.md) — Saved web login, read-only
- [Shop PCs](use-ssh-dont-ask-owner.md) — SSH yourself; PCs, printers, labels
- [Printing](print-documents-from-laptop.md) — ERP print, duplex, A4
- [False reds](gate-red-without-failures.md) — Local-only red tests
- [Merges](erp-merge-gotchas.md) — CRLF conflicts; markers in .sh/.ps1
- [Worktree removal](worktree-symlink-removal.md) — Links wipe main; recipe
- [Local demo](erp-local-demo.md) — Preview vs seeded demo, ports
- [Power loss](power-loss-recovery.md) — Battery; repair after power-off
- [Cloud threads](cloud-threads-setup.md) — claude.ai cwd, manual hook
- [Retention](records-retention.md) — УПД 3 y, ТД 5 y; backups 7 daily
- [Витя](vitya-work.md) — Verify requests; no stage flags
- [Ported code](ported-code-permission.md) — TECHMAP-GRAPHER, attribution
- [Staff](staff-and-sites.md) — Roles, ЦАР/ЖУК, PIN; names in brain

## Projects, techcards, production
- [Projects](module-projects.md) — Calc link, Drive КД, rename_project
- [Partner bridge](partner-bridge-duplicates.md) — Mistyped № → duplicate
- [TC](module-techcards.md) — ПФ documents, КВТ default, crimp norm +10 %, bulk commands
- [TC by project](techcards-project-by-project.md) — One project per pass
- [ETK revisions](etk-auto-revisions.md) — Auto revisions; dry-run first
- [Cut](cut-and-marking.md) — +10 per lug end, tubes, FRX serial, grouped cutting
- [Mark covers](marking-cover-rule.md) — Label + 10 мм; off by default
- [708К.](fakra-708k.md) — Owner decisions; never VSWR; КБ41 no ETK
- [713К.4](713k4-accepted-deviations.md) — Two agreed warnings
- [Production](module-production.md) — Resource board, operation shares
- [Soft stages](flexible-stages-while-testing.md) — Warn, don't refuse
- [Machines](shop-machines.md) — ОБ.019 control, BZW; write rules
- [Deferred](deferred-by-owner.md) — Traceability, document chain
- [Google](google-wiring.md) — Calc reader; КД on Drive

## Warehouse, procurement, shipping
- [Warehouse](module-warehouse.md) — Stock first, full lot names, FIFO
- [Intake & УПД](receiving-and-upd-scan.md) — Поставка now; scan, model
- [Procurement](module-procurement.md) — Requests, POs, receipt stages
- [Fulfillment](module-fulfillment.md) — Requests, lot pick, write-off
- [Portions](portion-issue-1to1.md) — N pieces 1:1; over-report warns
- [Shipping](module-shipping.md) — Warehouse edits inline, auto-close, sent vs shipped
- [Legacy diffs](supplymap-parity.md) — Deliberate differences, box ranges

## Reference DB
- [DB](module-reference-db.md) — Own table per tab, article = row, junk columns, naming
- [Prod DB fills](prod-reference-write.md) — Natural keys, maker first
- [Coax](coax-data-sources.md) — Suppliers, U.FL ≠ MHF, pin/shield type, cable standard
- [Contact depth](coax-contact-depth.md) — Face → contact; MIL first
- [Terms](terminals-and-applicators.md) — Crimp import; M/A/S; agents write no applicators
- [Wire suppliers](hookup-wire-suppliers.md) — Row per colour
- [Maker docs](maker-docs-from-russia.md) — Geo-blocked sites, mirrors

## Quality, VNA, standards
- [VSWR](coax-vswr-acceptance.md) — Γ1+Γ2, round to 0,05, СИ limits, adapter resource 500
- [VNA](vna-measurement-setup.md) — Permanent port adapters, АКМ only, S2VNA COM traps
- [СТО & ТД](sto-and-td.md) — ГОСТ facts, 72182, no metrology service
