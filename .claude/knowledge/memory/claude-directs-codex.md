---
name: claude-directs-codex
description: "Claude directs; Codex CLI 0.174.0 is luna-only on the ChatGPT login (plan $100 now, $200 planned next month) — lookups and mechanical edits; real work on Claude subagents"
metadata:
  node_type: memory
  type: user
  originSessionId: 3299b8a4-260f-413b-822c-c78a05c76e54
  modified: 2026-12-04T09:00:00.000Z
---

**Current state (04.12.2026):** Codex CLI 0.174.0; on the ChatGPT login only `gpt-6-luna` works (sol/terra/astra are refused —
the plan tier, not the CLI). Owner's Codex plan: $100 now, $200 planned next month → recheck sol/astra then. Until then Codex does
luna lookups, log/test digests, small mechanical edits and research; real work and reviews run on Claude subagents
(`orchestrate` «Without Codex»). Claude is the orchestrator either way: decisions, briefs, reading diffs, commits, releases.

History: 11.11.2026 the owner set Claude ($20, tight quota) as orchestrator and Codex ($200 then) as the workhorse: «Ты будешь управлять им».
Quota outages: 17.11 (until 22.11), 23.11 (until 30.11) — each time Claude subagents covered; probe with one cheap read-only luna call first.

- Codex CLI installed globally via npm (`codex` on PATH), logged in with ChatGPT; shares `~/.codex` with the Codex desktop app
  (its default gpt-5.6-sol/high is rejected on this login — pass the model explicitly). Owner 11.11: «свой подход к каждой задаче» —
  every `codex exec` picks model+effort from the per-task table in `orchestrate` «Budget routing»; with luna-only, that table collapses to luna.
- Launch `codex exec` from Claude's **PowerShell** tool only: from Git Bash every sandboxed shell fails with Windows
  error 740 («требует повышения») in every model and sandbox mode, while the model still claims success via
  apply_patch — a «worked» smoke test from Bash was false. Verified 11.11.2026.
- `-s read-only` limits only shell commands: account connectors (gmail, drive, github), plugins, sub-agents and
  config MCP servers stay callable unless disabled per call (`--disable apps/plugins/multi_agent/...`,
  `-c mcp_servers.<name>.enabled=false`). `--ignore-user-config` does NOT help: the connectors come from the account and the shell breaks.
- `workspace-write` denies writes outside the workdir but allows `%TEMP%`. Pass the brief by path
  («Read the task brief at … and follow it»), `$null |` as stdin. Codex never commits — main reviews and commits.
- PC load (12.11.2026 owner screenshot «чет пипец»): 4 parallel Codex workers each ran `npm run test:backend`
  (`scripts/run-backend-tests.mjs` uses pytest `-n auto` → 42 python processes per run) → 95 % CPU, ~27 GB of 31 GB.
  No worker cap now (owner 04.12.2026 «у меня нет предела на ПК»; was 5); workers run affected tests only with `-n 4`; one full gate at a
  time, only in the verifier (CI `check` on the head SHA is the gate). Model time dominates; parallel full suites were not faster.

- 04.12.2026: `codex exec` refused `gpt-6-astra` and `gpt-5.6-sol` («not supported when using Codex with a ChatGPT
  account»); `~/.codex/models_cache.json` listed only gpt-reserve, gpt-6-luna, gpt-5.6-terra, gpt-5.6-luna. Treated as
  Codex off for heavy work (Claude opus worker took slice #1200). Re-check the cache before routing; ask the owner if the plan changed.

**Why:** Claude tokens are the scarce resource; spending them on file reading and code writing burns the 5-hour window.
**How to apply:** follow `orchestrate` «Budget routing» and `cross-review`; while Codex is luna-only, Claude subagents take real work.
See [[owner-working-rules]] (token cost) and [[parallel-sessions-worktrees]].
