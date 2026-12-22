export const meta = {
  name: 'review-pr',
  description: 'Independent review of one ERP_NEXT pull request by dimension; serious findings are de-duplicated and adversarially checked',
  phases: [
    { title: 'Review', detail: 'one reviewer per requested dimension reads the diff at the PR head (bugs and domain on opus, rules and tests on sonnet)' },
    { title: 'Verify', detail: 'a skeptic tries to refute each serious finding (nits are passed through)', model: 'opus' },
  ],
}

// Coordinator's PR review for RISKY PRs (erp-coordinator skill «Review»): all four dimensions (default) for machine
//   control, stock/money quantities, migrations, status machines, deletions. Ordinary PRs go to the erp-reviewer agent
//   (sonnet · medium); a one-file fix — no review agent, the coordinator reads the diff itself.
// Models match the coordinator's table: dimension reviewers — bugs and domain on opus, rules and tests on sonnet;
//   verifiers on opus.
// Findings of all dimensions are de-duplicated; only serious ones (not nits) go to an opus skeptic.
// args:
//   repo   (required) absolute path of the main checkout, forward slashes, e.g. 'C:/…/ERP_NEXT'
//   pr     (required) PR number
//   branch (required) PR head branch name
//   dims   optional subset of exactly ['bugs','domain','rules','tests'] — any other name fails the run
//   note   optional one-line intent of the change, appended to every reviewer prompt
const PR = args.pr
const BRANCH = args.branch
const NOTE = args.note || ''
const REPO = args.repo
if (!REPO || !PR || !BRANCH) throw new Error('review-pr needs args.repo, args.pr and args.branch')

const READ = [
  'How to read (all read-only): gh pr view ' + PR + ' --json title,body,files,headRefOid,baseRefName ; gh pr diff ' + PR + ' ; git -C "' + REPO + '" fetch origin ' + BRANCH + ' ; a full file at the PR head: git -C "' + REPO + '" show origin/' + BRANCH + ':<path> ; the base branch is baseRefName from gh pr view (usually main): git -C "' + REPO + '" fetch origin <baseRefName> ; the base version: git -C "' + REPO + '" show origin/<baseRefName>:<path> ; the change itself: git -C "' + REPO + '" diff origin/<baseRefName>...origin/' + BRANCH + ' — a stacked PR (base is not main) is reviewed only on that diff, never on the base PR\'s changes ; search at the head: git -C "' + REPO + '" grep -n <pattern> origin/' + BRANCH + ' -- <paths>.',
  'Hard limits: READ-ONLY. No edits, no checkout, no commits, no pushes, no PR comments or reviews on GitHub, no production access, no test suites, no delegation to other agents. Be economical: read what the change touches, not the whole repository.',
  'Project memory notes: ' + REPO + '/.claude/knowledge/memory (index MEMORY.md) — open only the notes the change touches.',
].join('\n')

const BASE = [
  'You review pull request #' + PR + ' (branch ' + BRANCH + ') of the ERP_NEXT project — a production ERP of a cable-assembly shop — for its coordinator, who merges and releases it. ' + NOTE,
  READ,
  'Report a finding only when you can state the concrete failure: which input or state leads to which wrong output, crash, lost data or broken rule. Severity: important — a defect this PR adds or makes worse; pre_existing — a real bug that was there before in code this PR touches; nit — minor. No style opinions without a project rule behind them. An empty list is a valid answer. Keep the summary under 600 characters.',
  '',
].join('\n')

const DIMENSIONS = [
  { key: 'bugs', model: 'opus', prompt: 'Your dimension — correctness: logic errors; edge cases (empty, zero, None, duplicates, double submit, concurrency, time zones, the Russian decimal comma); error handling; state machines; the contract between backend and frontend; PowerShell agent logic where present (loops, backoff, timeouts, the version and self-update path).' },
  { key: 'domain', model: 'opus', prompt: 'Your dimension — domain invariants and data safety: stock and quantities are conserved; statuses cannot reach impossible states; constraints instead of rollbacks (CHECK, UNIQUE, FK, version checks); migrations (never edit a merged one, a single head, NOT VALID for legacy rows, a symmetrical downgrade, an honest DESTRUCTIVE flag); nothing writes to production or to live Google data; the measurement and acceptance rules of the СТО standards and of the memory notes where the change touches them (coax-vswr-acceptance, vswr-norm-rounding, si-applicability-limit, vna-measurement-setup, flexible-stages-while-testing, portion-issue-1to1); a measured value is never invented. For code that commands shop machines: what is written to the machine, in which unit and order, what happens on a lost link, a repeated click, a stale screen, a second operator.' },
  { key: 'rules', model: 'sonnet', prompt: 'Your dimension — project rules: interface text in Russian with no raw type codes or English identifiers; the screens rules when .tsx or .css changed (load the erp-screens skill, and erp-machine-hmi for machine cards: cards and forms as modal windows, a visible date on anything that plans, dense tables, one value per column, before/after screenshots committed); line endings — the repository is byte-exact («* -text») and LF is the standard: flag any changed text file whose line endings changed or became mixed; commit and PR texts in Russian with no Co-Authored-By and no «Generated with»; the PR body says what changed, the module, migration yes or no, how to verify; one coherent slice; no secrets and no private addresses (the repository is public); module boundaries per ARCHITECTURE.md and docs/architecture/<module>.md; nothing of the second developer touched (vitya/*, .claude/team/vitya/).' },
  { key: 'tests', model: 'sonnet', prompt: 'Your dimension — tests and CI: does every new behaviour and every fixed bug have a test that would fail without the change; assertions weakened or deleted; flakiness (timers, focus, unawaited promises, order dependence, real time or dates); for PowerShell agent code — Pester coverage. Also read CI on the head SHA (gh pr view ' + PR + ' --json statusCheckRollup,headRefOid): name every job that is not SUCCESS and, from its log, the failing test.' },
]

const FINDINGS = {
  type: 'object',
  properties: {
    summary: { type: 'string' },
    findings: {
      type: 'array',
      items: {
        type: 'object',
        properties: {
          file: { type: 'string' },
          line: { type: 'number' },
          severity: { type: 'string', enum: ['important', 'pre_existing', 'nit'] },
          summary: { type: 'string' },
          failure_scenario: { type: 'string' },
        },
        required: ['file', 'severity', 'summary', 'failure_scenario'],
      },
    },
  },
  required: ['summary', 'findings'],
}

const VERDICT = {
  type: 'object',
  properties: {
    real: { type: 'boolean' },
    severity: { type: 'string', enum: ['important', 'pre_existing', 'nit'] },
    note: { type: 'string' },
    fix: { type: 'string' },
  },
  required: ['real', 'note'],
}

function cut(s, n) { const t = String(s || ''); return t.length > n ? t.slice(0, n) + '…' : t }

function verifyPrompt(f) {
  return [
    'A reviewer of pull request #' + PR + ' (branch ' + BRANCH + ') of the ERP_NEXT project claims the defect below. Try to REFUTE it by reading the code at the PR head.',
    READ,
    'Answer real=true only when you can state the concrete failing scenario yourself and it is caused or made worse by this PR (or it is a real earlier bug in code the PR touches — then severity pre_existing). When you are not sure, real=false. For a real one give the minimal fix: the file and what to change. Keep the note under 500 characters and the fix under 400.',
    '',
    'Claim (JSON): ' + JSON.stringify(f),
  ].join('\n')
}

const want = args.dims && args.dims.length ? args.dims : DIMENSIONS.map(d => d.key)
const unknown = want.filter(k => !DIMENSIONS.some(d => d.key === k))
if (unknown.length) throw new Error('review-pr: unknown dims ' + unknown.join(', ') + ' (use bugs, domain, rules, tests)')
const run = DIMENSIONS.filter(d => want.includes(d.key))

// Barrier on purpose: findings of all dimensions are de-duplicated before the expensive verification.
const reviews = (await parallel(run.map(d => () =>
  agent(BASE + d.prompt, { label: 'review:' + d.key, phase: 'Review', schema: FINDINGS, model: d.model, effort: 'high' })
    .then(r => ({ key: d.key, review: r }))
))).filter(Boolean)

const lost = run.filter(d => !reviews.some(r => r.key === d.key && r.review)).map(d => d.key)
if (lost.length) log('dimensions NOT reviewed: ' + lost.join(', '))

const raw = reviews.filter(r => r.review).flatMap(r => r.review.findings.map(f => ({ file: f.file, line: f.line || 0, severity: f.severity, summary: f.summary, failure_scenario: f.failure_scenario, dimension: r.key })))
// Serious findings first, so a nit can never win a bucket over a real defect; and a finding is dropped as a duplicate
// only when a DIFFERENT dimension already reported the same place (two findings of one reviewer are both kept).
const rank = { important: 0, pre_existing: 1, nit: 2 }
raw.sort((a, b) => rank[a.severity] - rank[b.severity])
const seen = new Map()
const unique = []
for (const f of raw) {
  const k = f.file + ':' + (f.line ? Math.floor(f.line / 8) : cut(f.summary, 30))
  const dims = seen.get(k)
  if (dims && !dims.has(f.dimension)) { dims.add(f.dimension); continue }
  if (!dims) seen.set(k, new Set([f.dimension]))
  unique.push(f)
}
const serious = unique.filter(f => f.severity !== 'nit')
const nits = unique.filter(f => f.severity === 'nit')
log(raw.length + ' findings raised, ' + unique.length + ' after de-duplication, ' + serious.length + ' serious go to verification, ' + nits.length + ' nits pass through unverified')

// Results are matched to findings by index: parallel() hands back copies, so object identity (c.f === f) never holds
// and every checked finding used to be listed as unverified too.
const checked = (await parallel(serious.map((f, i) => () =>
  agent(verifyPrompt(f), { label: 'verify:' + f.dimension + ':' + f.file, phase: 'Verify', schema: VERDICT, model: 'opus', effort: 'high' })
    .then(v => ({ i, f, v }))
))).filter(Boolean)

const short = (f, v) => ({ file: f.file, line: f.line, severity: v && v.severity ? v.severity : f.severity, dimension: f.dimension, summary: cut(f.summary, 500), failure_scenario: cut(f.failure_scenario, 700), note: v ? cut(v.note, 500) : '', fix: v ? cut(v.fix, 400) : '' })

return {
  pr: PR,
  branch: BRANCH,
  dimensions: reviews.map(r => ({ key: r.key, raised: r.review ? r.review.findings.length : 0, summary: cut(r.review ? r.review.summary : '', 600) })),
  not_reviewed: lost,
  confirmed: checked.filter(c => c.v && c.v.real).map(c => short(c.f, c.v)),
  unverified: serious.filter((f, i) => !checked.some(c => c.i === i && c.v)).map(f => short(f, null)),
  refuted: checked.filter(c => c.v && !c.v.real).length,
  nits: nits.map(f => ({ file: f.file, line: f.line, summary: cut(f.summary, 300) })),
}
