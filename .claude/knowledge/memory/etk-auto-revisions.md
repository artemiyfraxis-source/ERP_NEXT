---
name: etk-auto-revisions
description: "Issued ETK cards get a new revision automatically after reference, template or builder changes"
metadata:
  type: project
---

Owner 19.10: «при 100 ТК каждый раз пересобирать — не путь»; «если изменение коснулось — сразу ставить новую ревизию».

- A reference or template write enqueues a refresh request (`before_flush` listener); the outbox worker re-derives issued
  cards from `inputs` + overrides (`etk_derive`) and issues revision N+1 (`source=auto`, `diff={changes, reason}`) only
  where the document changed. Drafts refresh in place. Launched tasks stay on their pinned revision.
- Enabled on prod by `ETK_AUTO_REVISION=1` in `/opt/erp/config/.env`.
- Manual, from `/opt/erp/app/deploy`: `sudo -n bash erp.sh cli python -m app.workflows.etk_refresh --all [--dry-run]`;
  backfill of inputs: `… app.workflows.etk_inputs_backfill [--apply]`.
- Generator (TS) rule changes are NOT re-derived: those still need «Пересобрать».
- **Release = revisions:** `deploy/update.sh` runs `etk_refresh --all` after the update, so a PR that changes ETK
  derivation re-issues cards the moment the server updates. Before merge run the new code's `--all --dry-run` against a prod
  copy and show the owner the counts and a sample card; a post-release dry run always shows 0.

**Why:** manual rebuilds don't scale and silently stale cards misled fitters.
**How to apply:** don't tell the owner to «Пересобрать» after reference or builder fixes — check the journal; a builder
change must keep `etk_derive` deterministic (golden tests). Related: [[module-techcards]], [[live-data-protocol]].
