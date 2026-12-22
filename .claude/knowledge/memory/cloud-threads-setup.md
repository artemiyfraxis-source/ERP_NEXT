---
name: cloud-threads-setup
description: "How claude.ai project threads run ERP_NEXT — cwd above the repos, no repo hooks, run cloud-siblings by hand"
metadata:
  type: reference
---

- Threads start in `/home/claude` above the repos. ERP_NEXT `.claude/settings.json` does NOT apply (no SessionStart hooks,
  no `enabledPlugins`); `.claude/skills`, agents and `CLAUDE.md` do load.
- Run `node ERP_NEXT/.claude/hooks/cloud-siblings.mjs` by hand there (prints the owner's global rules and brain INDEX).
- Obsidian MCP works only on the owner PC; cloud threads use git instead.
- This folder is mounted in the owner's Obsidian vault as `projects/erp_next`; write notes here with wiki links
  → [[erp-next-hub]].
