export const meta = {
  name: 'env-cleanup-audit',
  description: 'Read-only audit of the ERP_NEXT working environment (rules, memory, brain, settings, repo garbage), a skeptic check of every removal, one ordered cleanup plan',
  phases: [
    { title: 'Audit', detail: 'five independent read-only auditors, one per area' },
    { title: 'Verify', detail: 'a skeptic per area tries to refute each removal or rewrite', model: 'opus' },
    { title: 'Plan', detail: 'one ordered cleanup plan and an owner summary written to the scratchpad', model: 'opus' },
  ],
}

// Read-only audit of the working environment (first run 08.12.2026; its plan drove PR «один координатор, без Codex»).
// Five auditors (rules, memory, brain, context, garbage), a skeptic per area, one ordered plan in <scratch>/PLAN.md
// plus an owner summary <scratch>/ИТОГ.md. The DECISIONS block holds the owner's standing decisions of 08.12 —
// update it before a new run. Run it when the start cost of a session or the rule files have grown again.
// args:
//   repo    (required) absolute path of the main checkout, forward slashes
//   home    (required) absolute path of the user config folder (~/.claude), forward slashes
//   scratch (required) the only folder the auditors may write to
const S = args.scratch
const REPO = args.repo
const HOME = args.home
if (!REPO || !HOME || !S) throw new Error('env-cleanup-audit needs args.repo, args.home and args.scratch')

const DECISIONS = [
  'D1. Codex is gone (owner 08.12.2026: «кодекса больше не будет»). Every Codex role, routing rule, wrapper skill, AGENTS.md pointer, "codex exec" recipe and memory about Codex is removed or rewritten for Claude-only work.',
  'D2. Operating model: ONE coordinator session (skill erp-coordinator) plus background Agent workers in their own worktrees; the owner talks only to the coordinator. Any other owner-opened session announces itself to the coordinator at start (the owner will not relay: «ты должен сам это узнавать»); the coordinator also discovers sessions with ListAgents.',
  'D3. Primary metric is tokens: (a) what every session pays before the first user word (injected CLAUDE.md files, the MEMORY.md index, skill descriptions, MCP tool names and server instruction blocks, hook output); (b) what rules make every session read at start (brain board, TASKS.md, indexes); (c) recurring waste (boilerplate repeated in worker briefs, duplicated rules, stale state that has to be re-verified). Second metric: no garbage, one home per fact, a structure the owner can follow.',
  'D4. CI "check" on the exact head SHA is the gate. Russian for chat, PRs and UI; English for agent-facing rule, skill and memory bodies.',
  'D5. Never propose touching: the second developer\'s "vitya/*" branches and ".claude/team/vitya/"; production data; the protections of the safety hooks (guard-danger, guard-migrations) and of the live-data protocol — their text may get shorter, never weaker. ".claude/team/RULES.md" is a contract shared with the second developer: propose edits only where it contradicts the owner\'s CLAUDE.md, and keep them valid for both.',
].join('\n')

const LIMITS = [
  'Hard limits: READ-ONLY. No edits, deletions, git state changes (no checkout, pull, commit, push, branch or worktree changes), no config changes, no production access, no delegation to other agents.',
  'The only place you may write is the scratch folder ' + S + ' (Windows path written with forward slashes; create your own subfolder there).',
  'Never print or copy secret values (tokens, passwords, keys, private addresses): name the key only.',
  'Paths (Windows, forward slashes): repo main checkout ' + REPO + ' (read origin/main yourself; it may also hold uncommitted memory notes); user config ' + HOME + '.',
  'The owner\'s «brain» vault is reachable ONLY through the Obsidian MCP tools (mcp__obsidian__vault_list, vault_read, vault_get_document_map, search_simple — load them with ToolSearch; vault-relative paths). A hook blocks built-in file tools and the shell on the vault.',
].join('\n')

const COMMON = [
  'You are one of five independent READ-ONLY auditors of the working environment of the ERP_NEXT project on the owner\'s Windows PC.',
  'The owner\'s order (08.12.2026): tidy the whole working environment — rules, skills, memory, the «brain» vault, settings, the repo and its worktrees — «чтобы не было мусора лишнего, структурно, и главное чтобы лимит не горел». Your audit feeds one cleanup plan. A second agent will try to refute each of your recommendations, so give checkable evidence.',
  '',
  'Decisions already made by the owner — build on them, do not re-open:',
  DECISIONS,
  '',
  LIMITS,
  '',
  'Output. Findings, each with: a stable id (AREA-NN); the exact target (file, folder, setting key, note, branch); ONE action; «what» — the exact change; «why» — evidence (file:line, byte counts, command output); «saves» — tokens per session (about bytes/3 for mixed Russian and English text) or "garbage only"; «risk» — what could break and how to check it; needs_owner=true only for what nobody but the owner can decide or do. Add brief "keep" findings for things you checked and found right. When a change is a rewrite of a whole text (a new CLAUDE.md, a new index, a new board, a new agent card), write the full proposed text into your scratch subfolder and give the file path in «what». Also return metrics for your area (name and value): counts and byte sizes today and the expected values after your recommendations.',
  '',
].join('\n')

const AREAS = [
  {
    key: 'RULES', model: 'opus',
    prompt: [
      'AREA RULES — project instructions and agent machinery inside the repo.',
      'Inventory with byte sizes: CLAUDE.md, .claude/team/RULES.md, AGENTS.md, .agents/**, every .claude/skills/*/SKILL.md (and the length of each frontmatter "description" — descriptions are injected into EVERY session), .claude/agents/*.md, .claude/commands/**, the hooks referenced by .claude/settings.json (and what each prints into the context), .claude/settings.json, .claude/settings.local.json (key names only), .claude/launch.json, .claude/plans/**, .claude/team/** (not vitya/), and the rule-like documents they point to (ARCHITECTURE.md and docs/architecture/, module-map.json, README.md and docs/development.md, docs/migration/BACKLOG.md and RUNLOG.md with the /migrate-next and /migrate-cloud conveyor — is it still alive?).',
      'Find: every Codex reference (D1) with the exact rewrite; rules stated in two or more places (pick one home); contradictions (known leads: RULES.md «Locally first: npm run check» against CLAUDE.md «the gate is CI»; the CLAUDE.md tag-team section against D1; the agent card erp-worker «never pushes» against the coordinator skill, which needs workers that push a branch and open a draft PR); stale statements (dates, PR numbers, «status unknown»); skills that duplicate plugin or built-in skills, or that nothing triggers; long skill descriptions; rule text that belongs in a skill loaded on demand instead of the always-loaded CLAUDE.md.',
      'Leads observed today by the coordinator (verify them): eight worker briefs each repeated about 60% identical boilerplate — worktree discipline, explicit "git add" paths, Russian commits without co-author lines, PR body from a unique scratch file through Bash, affected tests only with pytest -n 4, never the full local check, an early draft PR, never merge or release, the report format. Design ONE worker card (.claude/agents/erp-worker.md) that carries all of it, so a brief is only goal + files + decisions. The coordinator skill lacks: discovering sessions itself; the workaround for the broken Agent worktree isolation (spawn without isolation and point the agent at a worktree created by hand); an hourly fallback heartbeat instead of 20–30 minutes, because events already wake the coordinator; committing memory at the end of a batch (workers in worktrees do not see uncommitted notes); delegating first-pass PR review so the coordinator\'s own context stays small.',
      'Deliver proposed full texts in your scratch subfolder: a new CLAUDE.md (clearly shorter than today, Codex-free, the D2 operating model, the session-start duty «tell the coordinator your task in one line»), a new erp-worker.md, the edited erp-coordinator/SKILL.md, the fate of the orchestrate and cross-review skills (rewrite Claude-only, fold into erp-coordinator, or delete), and the minimal RULES.md edits.',
    ].join('\n'),
  },
  {
    key: 'MEMORY', model: 'opus',
    prompt: [
      'AREA MEMORY — the project memory folder .claude/knowledge/memory/ (read it from the MAIN checkout: six modified and five new notes are uncommitted there) and its index MEMORY.md, which is injected into every session and every subagent.',
      'For EVERY note (list them all): bytes, type, last change (git log or mtime), and one verdict: keep as is / shorten / merge into <note> / move into <skill, CLAUDE.md or docs> / delete (obsolete, duplicate, or the repo already says it — name where) / verify-then-decide. Resolve «status unknown» and «later status unknown» notes yourself where the repo or "gh" can answer (merged PRs, code, data mirrors); only what needs production or the owner stays open. Flag notes that contradict each other or D1/D2 (leads: claude-directs-codex; owner-request-queue against owner-tasks-into-queue; multi-session-board against the brain note of the same subject), notes that are one-off task logs rather than durable facts, and anything that must not sit in a public repository (private addresses, credentials — name the note and the key only).',
      'Design the target: groups by module, one home per fact, and a new MEMORY.md index of at most about 60 lines of at most 90 characters, whose hooks let a session decide relevance without opening the note. Write the proposed new index and a per-note action table (old note, action, target) into your scratch subfolder. Count bytes before and after for the index and for the whole folder.',
    ].join('\n'),
  },
  {
    key: 'BRAIN', model: 'opus',
    prompt: [
      'AREA BRAIN — the owner\'s Obsidian vault «brain» (a cross-project second brain), ONLY through the Obsidian MCP tools.',
      'Inventory the whole vault (vault_list recursively; vault_get_document_map and vault_read for sizes and content): root notes (INDEX.md, TASKS.md, SYNC.md, erp-next-board.md, multi-session-coordination.md and the rest), _global/ (CLAUDE.md — the source of the global rules injected into every session of every project; settings.example.json with the "hooks" key; hooks/*; apply-global.ps1; sync.ps1), projects/** (is projects/erp_next/ a copy of the repo memory? how does it get there, and is the duplication needed?), and everything else.',
      'Find: Codex references (D1) with exact rewrites; what the global CLAUDE.md makes every session read or run at start and whether that is still needed; stale or duplicated notes; notes nothing links to; the hooks — what each does on SessionStart, PostToolUse and SessionEnd, what it prints into the session, its failure modes; the board erp-next-board.md (21 KB that every ERP session is told to read at start: a stale coordinator line, «prod at 0238», a week of handoff logs, an Inbox that duplicates the project TASKS.md) — design the minimal board (coordinator, a pointer to the release state, migration numbers, zone claims; at most 40 lines) and say where every other paragraph goes (delete as history, or move to the project queue — list the still-open Inbox items verbatim so nothing is lost).',
      'Deliver in your scratch subfolder: the proposed new _global/CLAUDE.md (Codex-free, shorter, the D2 model, the same safety content), the new board, the edited multi-session-coordination.md, and a per-note action table for the vault. Editing the vault is NOT your job.',
    ].join('\n'),
  },
  {
    key: 'CONTEXT', model: 'opus',
    prompt: [
      'AREA CONTEXT — what an ERP_NEXT session loads before the owner\'s first word, and the settings behind it.',
      'Measure and attribute (bytes and approximate tokens): the global ' + HOME + '/CLAUDE.md; the project CLAUDE.md plus the imported RULES.md; MEMORY.md; the skills list (count, total description bytes, the source of each: project .claude/skills, user skills folder, plugins such as frontend-design, claude-code-setup, anthropic-skills:*); MCP servers and connectors with their tool counts and instruction blocks — today\'s session shows stealthsurf (about 150 tools of a VPN service, irrelevant to ERP), chrome-devtools, github, obsidian, claude-artifacts and «claude.ai Claude Docs» (the owner cannot open artifacts: memory note owner-cant-open-artifacts); each pays its tool names in every session and three of them long instruction blocks; custom agent types; hook output on SessionStart.',
      'Find where each is switched on: the user settings.json, the user .claude.json (per-project mcpServers and enable/disable lists), a project .mcp.json, .claude/settings.json, .claude/settings.local.json, enabled plugins, claude.ai connectors, the VS Code extension settings. For each item say whether ERP work needs it and the exact, documented way to switch it off for this project or globally (setting key and file, or the UI path). Verify setting names against the official Claude Code documentation (WebFetch or WebSearch on code.claude.com/docs or docs.claude.com); mark anything you could not confirm as UNVERIFIED instead of guessing. The "hooks" key of the global settings is owned by the brain (_global/settings.example.json applied by apply-global.ps1), so hook changes are proposed there, not in the live file.',
      'Also investigate: (1) Agent isolation "worktree" is refused on this PC with «git resolves its working tree to C:/… (a core.worktree redirect, or a checkout discovered above it)» while the session cwd is «c:\\Users\\…» with a lower-case drive letter; each refusal still leaves a locked worktree under .claude/worktrees/agent-*. Find the cause (drive-letter case coming from the VS Code workspace? the "worktree" settings? leftover agent worktrees with a core.worktree redirect?) and a fix, or the cleanest standing workaround. (2) Default model and effort against the owner\'s wish not to burn the limit — what the defaults should be for an ordinary session, a coordinator and a worker. (3) Permission allow-lists: size and dead entries. Return a before → after table of the fixed context in tokens.',
    ].join('\n'),
  },
  {
    key: 'GARBAGE', model: 'sonnet',
    prompt: [
      'AREA GARBAGE — the repo, branches, worktrees and leftovers on disk.',
      'Inventory, with evidence of safety for each removal candidate:',
      '- git worktrees ("git worktree list --porcelain"): branch, is the head merged into origin/main ("git merge-base --is-ancestor"), dirty or clean, locked (is the locking process alive?), which live lane owns it. Active today and NOT candidates: agent-ac8e5511c47feee8f, agent-a6ebd379dfc6ff6ff, agent-a877bbc93c39b01cf, agent-ad09d7dff87f2088a, agent-aa1ad6125e5de0e0f, ../erp-vna-open-1208, ../erp-lots-review-1208, ../erp-misreceipt-gp-1208, ../erp-read-uow-1208, ../erp-ob019-*, ../erp-refs-ter-1208 and any ../erp-refs-* or ../erp-kitting-* with unmerged or dirty work (sessions erp-next-25, 33 and 19 own them). Directories under .claude/worktrees/ that git does not list (orphans). For every directory report reparse points (junctions or symlinks to the main frontend/node_modules and backend/.venv — deleting through them wipes the main copies; memory note worktree-symlink-removal).',
      '- local and remote branches: merged into origin/main; unmerged with unique commits (list them; never candidates without a reason); never "vitya/*". Open PRs that look abandoned (the draft #1086 from 01.12).',
      '- the main checkout: untracked and ignored files at the root and in docs ("git status --short --ignored"; leads: demo.db, scratch-api.log, vnaBenchApi.ts, TASKS.archive-2026-12-03.md, untracked docs/design/*/after/), stale .claude/plans/*, caches.',
      '- tracked clutter: one-off scripts, duplicate or superseded docs, large binaries, Codex artifacts (AGENTS.md, .agents/, .codex*, scripts or docs with "codex exec"), remnants of retired tooling.',
      '- line endings: .gitattributes is «* -text» (byte-exact). Today a test file with mixed CRLF/LF was found on main (backend/tests/production/test_instrument_passport.py). List tracked text files containing CR by extension (py, ts, tsx, css, md, json, yml, mjs; .ps1, .cmd and .bat may legitimately be CRLF) and propose a guard (an architecture test in the existing gate) plus a one-time normalisation PR.',
      '- .gitignore gaps that let junk show up in "git status".',
      '- temp scratchpads of old sessions under %TEMP%/claude — total size only; other sessions may still reference files there.',
      'Deletion is NOT your job. For each candidate give the exact safe removal command sequence.',
    ].join('\n'),
  },
]

const FINDINGS = {
  type: 'object',
  properties: {
    summary: { type: 'string' },
    metrics: { type: 'array', items: { type: 'object', properties: { name: { type: 'string' }, value: { type: 'string' } }, required: ['name', 'value'] } },
    findings: {
      type: 'array',
      items: {
        type: 'object',
        properties: {
          id: { type: 'string' },
          target: { type: 'string' },
          action: { type: 'string', enum: ['delete', 'shorten', 'merge', 'rewrite', 'move', 'disable', 'fix', 'add', 'keep'] },
          what: { type: 'string' },
          why: { type: 'string' },
          saves: { type: 'string' },
          risk: { type: 'string' },
          needs_owner: { type: 'boolean' },
        },
        required: ['id', 'target', 'action', 'what', 'why', 'risk'],
      },
    },
  },
  required: ['summary', 'findings'],
}

const VERDICTS = {
  type: 'object',
  properties: {
    verdicts: {
      type: 'array',
      items: {
        type: 'object',
        properties: {
          id: { type: 'string' },
          verdict: { type: 'string', enum: ['confirmed', 'modified', 'refuted'] },
          note: { type: 'string' },
        },
        required: ['id', 'verdict', 'note'],
      },
    },
    missed: { type: 'array', items: { type: 'object', properties: { target: { type: 'string' }, what: { type: 'string' }, why: { type: 'string' } }, required: ['target', 'what', 'why'] } },
  },
  required: ['verdicts'],
}

const PLAN = {
  type: 'object',
  properties: {
    plan_path: { type: 'string' },
    owner_summary_path: { type: 'string' },
    summary: { type: 'string' },
    before_after: { type: 'array', items: { type: 'object', properties: { metric: { type: 'string' }, before: { type: 'string' }, after: { type: 'string' } }, required: ['metric', 'before', 'after'] } },
    batches: { type: 'array', items: { type: 'object', properties: { name: { type: 'string' }, scope: { type: 'string' }, steps: { type: 'number' } }, required: ['name', 'scope', 'steps'] } },
    owner_only: { type: 'array', items: { type: 'string' } },
    dropped: { type: 'number' },
  },
  required: ['plan_path', 'summary', 'batches'],
}

function verifyPrompt(area, items) {
  return [
    'You are a skeptic checking one area (' + area.key + ') of an environment-cleanup audit of the ERP_NEXT project on the owner\'s Windows PC.',
    LIMITS,
    '',
    'For EACH recommendation below try to REFUTE it: find a live reference (a hook, a skill, an agent card, a script, CI, a rule in CLAUDE.md or RULES.md, another note, a running lane) or a fact that makes the change wrong, harmful or pointless, and check the evidence the auditor cites (open the file, run the read-only command). For deletions and «disable» default to "refuted" when you cannot positively confirm it is safe. For rewrites check that no safety rule and no still-true fact is lost: when the auditor wrote a proposed text into the scratch folder, read it against the original. Verdict per id: confirmed / modified (say exactly how the change must be altered) / refuted (say why). Then list what the auditor MISSED in this area that matters for tokens, garbage or structure (at most 8 concrete items).',
    '',
    'Owner decisions that are NOT open to refutation:',
    DECISIONS,
    '',
    'Recommendations (JSON):',
    JSON.stringify(items),
  ].join('\n')
}

const results = await pipeline(
  AREAS,
  a => agent(COMMON + a.prompt, { label: 'audit:' + a.key, phase: 'Audit', schema: FINDINGS, model: a.model, effort: 'high' }),
  (res, a) => {
    if (!res) { log('audit of area ' + a.key + ' returned nothing — that area is NOT covered'); return null }
    const open = res.findings.filter(f => f.action !== 'keep')
    if (!open.length) return { area: a.key, audit: res, verdicts: [], missed: [] }
    return agent(verifyPrompt(a, open), { label: 'verify:' + a.key, phase: 'Verify', schema: VERDICTS, model: 'opus', effort: 'high' })
      .then(v => {
        if (!v) log('verification of area ' + a.key + ' returned nothing — its findings are UNVERIFIED')
        return { area: a.key, audit: res, verdicts: v ? v.verdicts : [], missed: v && v.missed ? v.missed : [], verified: Boolean(v) }
      })
  }
)

const done = results.filter(Boolean)
log(done.length + ' of ' + AREAS.length + ' areas audited')
if (!done.length) return { error: 'no area was audited' }

phase('Plan')
const plan = await agent([
  'You write the single cleanup plan for the working environment of the ERP_NEXT project from five audits and the skeptics\' verdicts on them.',
  LIMITS,
  'You may read anything the audits cite, including the proposed texts the auditors wrote under ' + S + '.',
  '',
  'Owner decisions:',
  DECISIONS,
  '',
  'Rules for the plan: drop every refuted finding (list them in an appendix with the reason); apply every modification the skeptics asked for; a finding from an area marked verified=false is kept only if it does not delete or disable anything; merge duplicates across areas; where two areas give one fact two homes, name the single home; add the skeptics\' «missed» items that are concrete. Order the steps into batches that can be applied and checked independently, highest token saving and lowest risk first:',
  'B1 always-loaded context — MCP servers, connectors, plugins, skill descriptions, settings (per-project switches first);',
  'B2 project instructions, one PR — CLAUDE.md, RULES.md, agent cards, skills, Codex removal;',
  'B3 project memory, one PR — the new index and the per-note actions;',
  'B4 brain — the global CLAUDE.md, the board, notes, hooks (applied through the Obsidian MCP, then apply-global.ps1);',
  'B5 repo garbage and guards — worktrees, branches, stray files, .gitignore, the line-ending guard;',
  'B6 what only the owner can decide or do.',
  'For every step give: the finding id(s), the target, the exact change or the scratch file holding the proposed text, how to verify afterwards, and the rollback.',
  'Write the full plan to ' + S + '/PLAN.md (Markdown, English, tables where they help) and a one-page summary for the owner in Russian to ' + S + '/ИТОГ.md: what changes for him, and the numbers before → after (fixed tokens per session, files, notes, worktrees, branches). Plain Russian, no internal ids.',
  'Return: both file paths, a summary of at most 40 lines, the before → after table, the batches with step counts, the owner-only items, and the number of dropped findings.',
  '',
  'Audits and verdicts (JSON):',
  JSON.stringify(done),
].join('\n'), { label: 'plan', phase: 'Plan', schema: PLAN, model: 'opus', effort: 'high' })

return {
  plan,
  areas: done.map(d => ({
    area: d.area,
    summary: d.audit.summary,
    metrics: d.audit.metrics || [],
    findings: d.audit.findings.length,
    verified: d.verified !== false,
    refuted: d.verdicts.filter(v => v.verdict === 'refuted').length,
    modified: d.verdicts.filter(v => v.verdict === 'modified').length,
    missed: d.missed.length,
  })),
}
