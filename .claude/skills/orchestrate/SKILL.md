---
name: orchestrate
description: Shared Claude/Codex orchestration for ERP_NEXT — plan, assign exclusive worker worktrees, integrate and independently review and verify one coherent PR slice. Use for 3+ files, several modules or a migration in local VS Code / Desktop, or «оркестратор», «раздай задачи», «распланируй и сделай».
---

# orchestrate — plan, dispatch, integrate

Main keeps the owner's conversation, decisions and task queue. Use direct work for tiny tasks; delegate
substantial independent work only when it saves context and fits the runtime's available concurrency.
Do not create a second state store or a native agent-config framework. Global rules remain in
`~/.claude/CLAUDE.md`; brain access is through Obsidian MCP only, never a duplicate Codex brain.

## Budget routing — Claude directs, Codex does the volume (owner, 11.11.2026)
Claude runs on a $20 plan, Codex on a $200 plan. Spend Claude tokens on decisions, briefs and judging diffs;
send reading-heavy and writing-heavy work to Codex CLI (installed globally, ChatGPT login shared with Codex desktop).
- **Claude main keeps:** the owner's conversation, domain decisions, the queue, briefs, reading the integrated diff
  (always line by line for migrations, stock and money), commits, PRs, merges and releases.
- **Codex does:** wide code searches and first-pass plans (read-only), implementation and affected tests in a
  task worktree, the independent pre-ship review, long log and test-output digging.
- Claude subagents (`erp-planner`/`erp-worker`/`erp-verifier`) only when Codex is down or out of quota — say so,
  and switch to «Without Codex» below (same process, different hands).
- Pick model and effort per task from this table (owner authorized it 11.11.2026). Models come from `~/.codex/models_cache.json`:
  `gpt-6-astra` is the frontier model (272k ctx), `gpt-6.1-sol` the workhorse (500k ctx), `gpt-6.1-terra` the balanced
  model for straightforward work (500k ctx), `gpt-6-luna` the fast one for easy tasks. Older generations (`gpt-6-sol`, `gpt-5.6-*`) only
  when a current one is unavailable.

  | Task | Model | Effort | Sandbox |
  |---|---|---|---|
  | Grep-style lookup, «where is X», list usages | `gpt-6-luna` | low | read-only |
  | Log / CI output / test-failure digest, lint and format fixes | `gpt-6-luna` | medium | read-only / workspace-write |
  | Wide code reading across modules, impact map, plan draft | `gpt-6.1-sol` | medium | read-only |
  | Domain plan: status machine, new module, stock/money flow | `gpt-6-astra` | high | read-only |
  | UI copy, wiring, tests mirroring existing ones, mechanical renames | `gpt-6.1-terra` | medium | workspace-write |
  | Ordinary feature or fix in one module + its tests | `gpt-6.1-sol` | medium | workspace-write |
  | Feature across modules, refactor, screen change (with shots) | `gpt-6.1-sol` | high | workspace-write |
  | Alembic migration, stock/money quantities, generators, data importers | `gpt-6-astra` | xhigh | workspace-write |
  | Hard bug (`diagnosing-bugs`) | `gpt-6.1-sol` high → `gpt-6-astra` xhigh if it survives | | workspace-write |
  | Bug that survived astra xhigh | `gpt-6-astra` | max | workspace-write |
  | Pre-ship review, ordinary slice | `gpt-6.1-sol` | high | read-only |
  | Pre-ship review: migration, stock, money, auth | `gpt-6-astra` | high | read-only |
  | Verifier: `erp-verifier` role, reads CI `check` per job on the pushed head SHA | `gpt-6-luna` | low | read-only |

  Never `ultra`: it delegates on its own, and workers must not delegate recursively. Put the chosen model/effort
  in the dispatch record. A task spanning two rows takes the stronger one.
- Call from the **PowerShell tool** with `run_in_background` — never Git Bash: under its environment Codex's
  Windows sandbox can't start a shell (error 740, verified 11.11.2026). Brief in `<scratch>\<task>.brief.md`
  (self-contained — Codex sees none of this chat — and in English), passed by path:
  ```powershell
  $null | codex exec --disable apps --disable plugins --disable multi_agent --disable computer_use --disable browser_use --disable in_app_browser --disable image_generation -c mcp_servers.github.enabled=false -c mcp_servers.obsidian.enabled=false -c mcp_servers.node_repl.enabled=false -c mcp_servers.chrome-devtools.enabled=false -m <model> -c 'model_reasoning_effort="<effort>"' -s <sandbox> -C "<repo or worktree>" -o "<scratch>\<task>.out.md" "Read the task brief at <scratch>\<task>.brief.md and follow it." *> "<scratch>\<task>.log"
  ```
  The sandbox limits only shell commands; the `--disable`/`mcp_servers.*` flags strip account connectors,
  plugins, sub-agents and MCP servers (verified 11.11: none left but web search). The four servers named are
  the user-config ones on 11.11; plugin servers (e.g. `cua_repl`) go with `--disable plugins`. Once per session
  list the `[mcp_servers.<name>]` tables in `~/.codex/config.toml`: only those get `-c mcp_servers.<name>.enabled=false`.
  A plugin server named that way makes `codex exec` exit 1 («invalid transport»). Read only the `-o` file.
- Editing worker: main creates the worktree from the recorded base (`git worktree add <path> -b <branch> <SHA>`,
  then `node scripts/setup-env.mjs` in it) and runs the call with `-s workspace-write -C "<worktree>"`. Writes
  outside the worktree are denied (verified), except `%TEMP%`, which stays writable.
- Codex never commits, pushes or merges — the brief says so and commits carry the owner's identity. Main reads
  the worker's diff and test evidence, then commits in the worktree.
- Main never grades its own integration: the verifier is a fresh Codex run with the `erp-verifier` card
  (`.claude/agents/erp-verifier.md`) pasted into the brief; the pre-ship review is another fresh run (`cross-review`).
- **The PC is the limit, not the Codex quota** (owner 12.11.2026: four parallel workers each ran the backend
  suite — `-n auto` = 21 pytest workers × 2 processes on 20 threads — and took 95 % CPU and ~27 GB RAM).
  At most **5 editing workers** at once (owner 17.11.2026: «комп тянет»; was 3; model time dominates; tests are short bursts). Workers run only the
  affected test files with 4 processes: `backend\.venv\Scripts\python -m pytest tests/<files> -q -n 4` (`-n 0` for
  one or two files) and `npx vitest run <files>`; every worker brief
  forbids `npm run check`, `npm run test:backend` and `-n auto`. The full gate runs in CI (section 4); a local
  full run (to reproduce a CI failure) is one at a time; read-only runs (search, review, plan) don't count.

## Without Codex — Claude subagents keep the same process
Codex is out when `codex exec` reports a usage/quota limit (429, «usage limit», «quota»), the owner says so, or the
state file says so. The process does not change — plan → exclusive worktrees → affected tests → independent review →
verifier → one PR — only the hands do. Main never collapses into «I'll just do everything myself in one context».
- **State.** Record «Codex off until <date>» in the root `TASKS.md` (and project memory `claude-directs-codex`); at
  session start read it. After the date, try one cheap read-only `gpt-6-luna` call; success → back to Codex routing.
- **Budget.** Claude is the $20 plan: every subagent spends the same quota as main. Delegate only work whose reading
  or output would cost main more than a cold start (a cold start ≈ re-reading the files it needs). Tiny fixes,
  copy edits and one-file changes: main does them directly. At most **2 editing subagents** at once (quota, not the
  PC, is the limit here); read-only ones (search, plan, review) don't count but still need a reason.
- **Mapping** (same rows as the Codex table; `model` passed to the Agent tool — authorized by the global
  delegation tiers):

  | Task | Agent | Model |
  |---|---|---|
  | Lookup, «where is X», log/CI digest | `Explore` (read-only) | haiku |
  | Wide reading, impact map, plan draft | `erp-planner` | sonnet |
  | Domain plan: status machine, stock/money flow, new module | `erp-planner` | opus |
  | Mechanical renames/copy without string literals in code | `erp-worker` | haiku — main re-checks every literal |
  | UI copy, wiring, tests mirroring existing ones, one-module feature, screen change | `erp-worker` card (see below) | sonnet |
  | Migration, stock/money quantities, generators, importers, hard bug | `erp-worker` | opus |
  | First pre-ship review of a slice (fresh, read-only, `cross-review` brief or `/code-review`) | `general-purpose` | sonnet; opus only if the diff has a migration, stock/money quantities, auth or machine register writes |
  | Re-review of a fix diff, review of a merge resolution | `general-purpose` | sonnet |
  | Merge-conflict resolution / rebase on main | `general-purpose` | sonnet; opus only when migrations conflict |
  | Verifier (CI `check` per job on the pushed head SHA) | `erp-verifier` | haiku |
- **Sonnet is the default.** Choose opus only from a row that names it. Screens (`*.tsx`, CSS), wiring, re-reviews
  and merges stay sonnet even inside an opus feature: split the worker instead of upgrading it.
- **Launching a worker.** `subagent_type: erp-worker` fails here: its `isolation: worktree` is refused («core.worktree
  redirect», verified 17.11.2026). Launch `general-purpose` with the chosen `model` and a prompt that says «read
  `.claude/agents/erp-worker.md` and follow it, then read the brief; work only in <absolute worktree>».
- **Mechanics.** Main still creates each editing worktree from the recorded SHA (`git worktree add … <SHA>`, then
  `node scripts/setup-env.mjs`) and names its absolute path in the brief; the worker works only there by absolute
  paths and first checks `git -C <path> rev-parse HEAD` equals the SHA. The brief is the same self-contained English
  file in `<scratch>\<task>.brief.md`, passed as «Read the task brief at <path> and follow it»; same forbidden list
  (`npm run check`, `npm run test:backend`, `-n auto`), same «no commit/push/merge — main commits». Launch with
  `run_in_background`, wait for the notification, never poll. The report is ≤ 30 lines: files, tests with counts,
  open issues — main reads the diff itself.
- **Independence holds.** The reviewer and the verifier are fresh subagents that did not write the code, never the
  worker continued via SendMessage. A finding is fixed by main (small) or a new worker brief (substantive).
- **Ship** exactly as in sections 3–4: PR, CI `check` on the exact SHA, merge, `update-server.yml`, prod check.

## Runtime and model policy
- Claude uses the existing role cards in `.claude/agents/` with their YAML tool/model/isolation defaults.
  Codex uses `.agents/skills/erp-orchestrate/SKILL.md` and passes the role body and the task brief as
  instructions to its available spawn tools; Claude frontmatter is not Codex configuration.
- Keep root settings and the user's selected model unchanged. Default to inheritance. Task-specific
  model/effort overrides require user authorization; use only identifiers exposed by the current runtime.
  Claude names do not imply a universal Opus-to-Astra translation or account entitlement.
- Codex model/effort per task: the table in «Budget routing» (owner-authorized). Inside a Codex-led session
  (`erp-orchestrate`) the same table applies to its spawned workers.
- An explicit override needs a self-contained brief and `fork_turns: "none"`; full-history forks inherit
  their parent model/effort. If an override is unavailable, preserve a supported selection and report it.

## 1. Plan
- Inspect checkout, branch, dirty files and open PR claims first. Preserve others' work and use an isolated
  task branch from the agreed base. Main records the exact base SHA; never let setup choose or move it.
  Follow `.claude/team/RULES.md`: claim a draft PR before substantive application edits when publishing
  is within the authorized scope; otherwise report that publishing is needed before starting those edits.
- Get a plan draft from a read-only Codex call (or `erp-planner` as fallback) with the owner's request and known constraints. Review its plan: combine tasks
  sharing files or serialize them; one migration at a time, and schema-dependent work waits.
- Tell the owner the plan in 3–6 lines (Russian), then go on without waiting. Ask only when a choice
  changes what the owner gets and neither the ERP's code nor the rules settle it.

## 2. Dispatch
- Main creates/assigns a separate task-owned worktree for each editing worker. Codex spawning alone
  creates no worktree; Claude isolation still must be checked against the assigned base and ownership.
- Brief: goal, exact base SHA, absolute cwd, branch, explicit exclusive writable files, files to read,
  decisions, dependencies, done criteria, affected tests and commit authority. No two writers own the
  same file concurrently. Workers cannot delegate recursively or widen ownership themselves.
- Dispatch only ready independent tasks, within concurrency limits. Dependent tasks start after main
  integrates their prerequisite and supplies the resulting base. Use the model policy above.
- `node scripts/setup-env.mjs` prepares environment only; it must not checkout, rebase, reset or commit.

## 3. Integrate, one branch at a time
1. Review each worker's diff, affected-test evidence and ownership, then integrate its branch into the
   task branch one at a time. Resolve small conflicts here; reassign substantive logic with a new brief.
2. A migration: its `down_revision` must be the current head. Then
   `alembic -c backend/alembic.ini heads` (from `backend/.venv`) prints exactly one head
   (`test_alembic_single_head` enforces it in the gate).
3. Clean up only this task's clean worker worktrees after preserving needed evidence and inspecting
   junction/reparse paths, including links created by configured Claude isolation hooks, without following
   their targets. Do not manually add symlinks/junctions or change isolation settings. Never use force
   removal or follow a link target during cleanup. If safe removal cannot be established, leave the
   worktree and report it. Keep others' worktrees/branches.

## 4. Gate and ship
- Workers run affected tests before any authorized worker commit. Main obtains an independent code
  review (a fresh read-only Codex run of the `cross-review` brief) and a verifier verdict (a fresh Codex run
  with the `erp-verifier` card; without Codex — the fresh Claude subagents of «Without Codex») on the final integrated
  content before claiming done or shipping.
  Every failed or unrun required gate blocks PASS, completion claims and shipping, including when an
  environment issue is established. Report its evidence and the unverified gate as a blocker; there is
  no environment or drift exemption. Verifier reports only and never fixes.
- The full gate is CI `check` on the exact PR head SHA (owner 03.12.2026): every job SUCCESS — backend shards,
  frontend shards, frontend-build, migrations-pg, restore-drill, `check`. No local full `npm run check` when CI
  ran it on that SHA; run it locally only to reproduce a CI failure or when CI is down. A new head (fix or merge
  of main) needs its own green CI. Instruction-only slices may use skill/schema/link checks plus behavioral
  review. Record the SHA, per-job results and what live data or UI checks remain unproven.
- Decisions the workers and the planner took go into `docs/migration/RUNLOG.md` («решено агентом —
  проверить»), one entry for the batch.
- Main completes `.github/pull_request_template.md` and the batch RUNLOG evidence. Owner sessions have
  standing authority to merge their own PRs after green CI `check` and deploy (memory `owner-working-rules`);
  Витя's sessions follow `.claude/team/RULES.md`. Respect the team
  release coordination contract and never message another person without authorization.
- Continue an authorized batch through integration and verification; a worker commit is not a stop
  condition. Base later tasks on integrated prerequisites; do not assume a main merge is authorized.

## Report to the owner
Russian, short: what is done (PR link), what was decided for them to check, what is left.
