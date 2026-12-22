---
name: repo-public-ci
description: "ERP_NEXT repo is PUBLIC since 10.10.2026 (owner's decision, for free GitHub Actions); what stays out of git"
metadata:
  type: feedback
---

On 10.10.2026 GitHub Actions stopped starting jobs (billing / spending limit). The owner made the repository public
himself to get free Actions minutes.

**Why:** owner's call — «никто не будет заходить»; he does not want warnings about publicity.
**How to apply:** commit docs, reports and data as usual, don't lecture about publicity. Out of git: real credentials
(passwords, API keys, the server SSH key, Google service-account JSON), private addresses (hosts, LAN/VPN IPs, server
account names and access layout), staff names, device serial numbers in notes and journals, production screenshots and
customer data, defence-order topics; no vulnerability write-ups. Such facts go to the private brain ([[erp-server]]).
The public Tailscale Funnel address published in RULES.md stays.

22.12.2026: staff names, private addresses, access layout and most device serials were removed from the memory notes,
skills, workflows and `docs/` text. NOT covered: `.claude/hooks/` (a hook changes only in its own owner-reviewed PR; check
it with `git grep`, not this note), images in `docs/` (~3 000, not reviewed), defence-order mentions in `docs/`, and
`scripts/`, `deploy/`, `tools/`, `backend/`, `frontend/` (addresses, PC names, staff names, serials). Git history still
holds everything. Related: [[erp-merge-gotchas]].
