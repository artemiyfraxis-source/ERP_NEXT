---
name: server-ci-account
description: Shop server hosts CI runners and stands under a fenced account; no Claude on the server
metadata:
  node_type: memory
  type: project
  originSessionId: 7f31ab91-14dd-44eb-ab82-16ba1cf98e9d
  modified: 2026-12-21T22:29:12.633Z
---

Owner 21.12.2026 (night run): «в чём проблема разбить сервер на несколько пользователей, он с большим запасом» and
«но клода на сервер бы я не ставил». Decision carried out the same night:

- The shop server (bare metal, 24 threads, 61 GB, idle at night) also runs the PR gate and stands, under a separate
  unprivileged account: no sudo, rootless containers only, capped by its systemd slice (16 threads / 32 GB, low CPU/IO
  weight so production wins), firewalled to the internet only (no shop LAN, no Tailscale peers, no production
  containers), cannot read production dumps or config. Names, key and unit files: brain [[erp-next-infra]].
- Six self-hosted GitHub Actions runners (label `erp-ci`) live there; `check.yml` switches to them by the repository
  variable `CI_RUNNER` (unset = GitHub-hosted, the instant rollback). Workflows that deploy or hold secrets stay hosted.
- The repo is public: outside contributors' workflows need approval (repo setting, set 21.12) — never loosen it while
  self-hosted runners exist.
- Production dumps were world-readable to every local account until 21.12; the backups folder is now root + the
  deploy account's group only.

**Why:** CI took ~20 min per PR in the shared GitHub queue, PostgreSQL tests could not run before CI, the laptop is
the only machine and sleeps/dies; the server has the capacity.
**How to apply:** never install Claude Code or agent sessions on the server; coordination stays on the laptop. A
worker may get SSH to the fenced account when its brief grants it (CI and stand work) — never to the deploy account.
Anything that needs root there is the coordinator's step. Related: [[erp-server]], [[repo-public-ci]],
[[use-ssh-dont-ask-owner]].
