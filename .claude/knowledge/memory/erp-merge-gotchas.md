---
name: erp-merge-gotchas
description: Merging ERP_NEXT branches — CRLF whole-file conflicts, conflict-marker checks, Python 3.12, coordinator-only merges
metadata:
  type: reference
---

- `.gitattributes` has `* -text`; some files (earlier the old one-file ARCHITECTURE.md, api.ts, App.tsx) were CRLF and agents save LF → whole-file conflict. Take main's version, strip CR, apply `git diff --ignore-cr-at-eol base..theirs -- file` via `patch -p1`, restore CR if main had it.
- `backend/.venv` must be Python 3.12 (3.11 fails collecting tests on f-strings): `uv venv -p /usr/bin/python3.12 backend/.venv`.
- Only the coordinator session merges (workers stop at «PR ready» → [[multi-session-board]]): pull main, renumber your migration after the head, `alembic heads` = 1, CI `check` green on the exact head SHA (the local full `npm run check` only to reproduce a CI failure), merge with `expectedHeadSha` → [[owner-working-rules]].
- After a conflicted merge, list every unmerged file (`git diff --name-only --diff-filter=U`) and `git grep -nE '^(<<<<<<<|=======|>>>>>>>)( |$)'` before `git add -A`: `npm run check` does not read `deploy/*.sh` or `.ps1`, so markers there ship green (#118 broke `deploy/load-real-data.sh`, #120 fixed it). `bash -n deploy/*.sh` catches it.
- `WarehousePage.test.tsx` «warns instead of printing when nothing is waiting to be put away» can miss its `role="alert"` under full-gate load (2026-09-30, passed alone and on a rerun of `npm test`); rerun before chasing it.
Hub: [[erp-next-hub]].
- Worktree cleanup: [[worktree-symlink-removal]].
