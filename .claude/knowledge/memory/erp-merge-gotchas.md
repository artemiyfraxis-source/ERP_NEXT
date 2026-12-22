---
name: erp-merge-gotchas
description: "Merging ERP_NEXT branches — CRLF whole-file conflicts and conflict markers CI does not see"
metadata:
  type: reference
---

- `.gitattributes` has `* -text`; some files are CRLF and agents save LF → whole-file conflict. Take main's version, strip
  CR, apply `git diff --ignore-cr-at-eol base..theirs -- file` via `patch -p1`, restore CR if main had it.
- After a conflicted merge list every unmerged file (`git diff --name-only --diff-filter=U`) and run
  `git grep -nE '^(<<<<<<<|=======|>>>>>>>)( |$)'` before staging: the gate does not read `deploy/*.sh` or `.ps1`, so
  markers there ship green (#118 broke `deploy/load-real-data.sh`). `bash -n deploy/*.sh` catches it.
- `WarehousePage.test.tsx` «warns instead of printing…» is load-flaky — rerun before chasing.
Related: [[worktree-symlink-removal]].
