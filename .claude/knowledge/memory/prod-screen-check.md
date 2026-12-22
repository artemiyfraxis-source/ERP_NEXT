---
name: prod-screen-check
description: "The agent has the owner's web login to prod; look at released screens on prod itself, read-only"
metadata:
  type: feedback
---

The agent has the owner's web login to https://erp-server.tail811f20.ts.net — `~/.claude/secrets/erp-server.env`
(`ERP_SERVER_URL`, `ERP_SERVER_LOGIN`, `ERP_SERVER_PASSWORD`; outside git, never echo it). Owner 20.10: «у тебя есть
вход … есть пароль мой поищи»; «зачем каждый раз новую вкладку локальную, если есть доступ и инет».

**Why:** I reported «экран на проде не смотрел — нужен ваш вход» although the login was saved.
**How to apply:** after `update-server.yml`, look at the changed screen on prod yourself: `set -a; .
~/.claude/secrets/erp-server.env; set +a`, then `ERP_URL=$ERP_SERVER_URL ERP_LOGIN=$ERP_SERVER_LOGIN
ERP_PASSWORD=$ERP_SERVER_PASSWORD node scripts/demo/shoot.mjs …` (or a headless Playwright script via
`POST /api/auth/login`). Read-only: no clicks that write. A local preview or demo is only for unmerged changes.
