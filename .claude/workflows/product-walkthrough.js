export const meta = {
  name: 'product-walkthrough',
  description: 'Walk every block of the ERP on isolated demo stands (functional pass with writes, production read-only look), re-check each finding, write per-block reports and fix-lane briefs',
  phases: [
    { title: 'Stands', detail: 'wait until the demo stands are up', model: 'sonnet' },
    { title: 'Walk', detail: 'one auditor per block on its own stand', model: 'opus' },
    { title: 'Check', detail: 'a second agent reproduces each finding and writes the block report', model: 'opus' },
    { title: 'Lanes', detail: 'confirmed findings grouped into non-overlapping fix lanes with ready briefs', model: 'opus' },
  ],
}

// Whole-product walkthrough on isolated demo stands (first run 08.12.2026). Another agent builds the stands first and
// lists them in <scratch>/stands/STANDS.md (with stand.sh and flow-template.mjs next to it); this script waits for
// them, walks one block per stand (writes allowed on the stand; production only read-only through shoot.mjs with
// ~/.claude/secrets/erp-server.env), re-checks every finding and writes per-block reports and fix-lane briefs.
// Mind the account limit: args.lanes caps concurrent auditors (about 8 agents in total across the fleet).
// args:
//   repo    (required) absolute path of the main checkout, forward slashes
//   scratch (required) scratch folder for stands, walk notes, reports and lane briefs
//   wave    optional unit wave to walk (default 1; see UNITS)
//   lanes   optional number of stands used at a time (default: all ready stands)
//   active  optional text naming the lanes in flight (files/screens), so findings there get verdict in_flight
// The UNITS hints are leads as of 08.12.2026: refresh them before a new run.
const S = args.scratch
const WAVE = args.wave || 1
const REPO = args.repo
if (!REPO || !S) throw new Error('product-walkthrough needs args.repo and args.scratch')

const ACTIVE = args.active || 'none named'

const UNITS = [
  { wave: 1, key: 'projects', sections: 'projects', title: 'Проекты: проекты, состав, спецификация, генератор', hint: 'The legacy Projects registry and «Расчёт и КП» are an external block of another programmer (see CLAUDE.md and module-map.json): audit what the ERP shows and does with it, and mark findings that sit in that external block.' },
  { wave: 1, key: 'techcards', sections: 'techcards', title: 'Техкарты проектов: карточки изделий, сборка и выдача ЭТК', hint: 'The ETK block order is fixed (erp-screens skill); one ETK per semi-finished item (memory note module-techcards); automatic revisions (etk-auto-revisions).' },
  { wave: 1, key: 'production', sections: 'production', title: 'Ресурсное планирование: назначение операторов, автоплан, загрузка', hint: 'Planning screens must show a visible date or period.' },
  { wave: 1, key: 'myops', sections: 'myops', title: 'Задания: мои операции — рабочее место оператора на планшете', hint: 'Walk it as an operator on the tablet viewport: start, report a quantity, finish, report a defect, hand over to ОТК. Memory notes portion-issue-1to1 and flexible-stages-while-testing: stage and quantity mismatches warn, they do not block.' },
  { wave: 1, key: 'stock', sections: 'stock', title: 'Склад: остатки, внести, переместить, оборудование склада', hint: 'Lot cards, identity edits, moves, write-offs and inventory are yours.' },
  { wave: 1, key: 'intake', sections: 'intake', title: 'Приёмка с производства: принять, упаковать, отгрузить', hint: 'Known lead: on seed data the ship step answers 422 «не хватает — № УПД, трек-номер» — find out whether that is a seed gap or a product defect. Memory note module-shipping.' },
  { wave: 1, key: 'receiving', sections: 'receiving', title: 'Приёмка: входной контроль и оприходование', hint: 'Scanners and the document recognizer are devices and external services: test the manual path and the screens around the scan, never call device agents. Memory note receiving-and-upd-scan.' },
  { wave: 1, key: 'requests', sections: 'newrequest, myrequests, requests', title: 'Заявки: оформить заявку (вручную, из Excel, из расчёта), мои заявки, проверка заявок', hint: '' },
  { wave: 1, key: 'procurement', sections: 'procurement', title: 'Снабжение: сегодня, заявки, запросы КП, счета и поставки', hint: 'Part of purchasing is the second developer\'s work: audit and report, and set second_dev on findings in his files.' },
  { wave: 1, key: 'registry', sections: 'registry', title: 'Реестр изделий: заводские номера, КСВН, решения ОТК', hint: 'Search by factory number and by project, the paged КБ card, archive-only items.' },
  { wave: 1, key: 'prodplan', sections: 'prodplan', title: 'Производственный план: все проекты, блокеры, комплектация', hint: '' },
  { wave: 1, key: 'tctemplates', sections: 'tctemplates', title: 'Шаблоны техкарт: карточки операций, шаги и оснастка', hint: 'Known lead: Latin operation codes shown to operators (TcTemplateSheets.tsx, RouteDiagram.tsx).' },
  { wave: 1, key: 'primarydocs', sections: 'primarydocs', title: 'Первичная документация: УПД, счета, цепочка документов', hint: '' },
  { wave: 1, key: 'purchasingrefs', sections: 'purchasingrefs', title: 'Справочник «Закупка»: поставщики, номенклатура, каталог закупок', hint: 'Memory note module-reference-db (one article per row).' },
  { wave: 1, key: 'admin', sections: 'staff, access, operations', title: 'Администрирование: сотрудники, доступы, системный журнал', hint: 'Create staff of different levels on the stand and prove that access rules really hide and really forbid, in the UI and through the API. Memory note staff-and-sites (PIN, sites).' },
  { wave: 1, key: 'shell', sections: 'cabinet, card, notifications', title: 'Главная, личная карточка, уведомления и общий каркас: вход, меню, поиск Ctrl+K, выход, истёкшая сессия, планшет', hint: 'Also the frame around every section: navigation, deep links with ?section=…, the browser back button, reload on any screen, two tabs at once.' },
  { wave: 2, key: 'quality', sections: 'quality', title: 'ОТК: очередь на проверку, брак, методики, приборы и принадлежности, стенд ВАЦ', hint: 'The instrument (VNA) itself is absent on a stand: test everything up to the instrument.' },
  { wave: 2, key: 'machines', sections: 'machines, equipmentsetup', title: 'Оборудование и наладка: станки цеха, приборы, рецепты, пробные измерения', hint: 'Machines are absent on a stand: test queues, cards, set-up records and what the card says when the machine is offline. Load the erp-machine-hmi skill too.' },
  { wave: 2, key: 'kitting', sections: 'kitting', title: 'Комплектация и выдача', hint: 'Memory note portion-issue-1to1.' },
  { wave: 2, key: 'references', sections: 'references', title: 'База данных: справочники', hint: 'Memory note module-reference-db (own table per tab, one list layout, junk columns); big lists stay windowed (erp-screens skill).' },
]

const LIMITS = 'Limits: no code changes, no commits, no test suites, no label printing, no device agents, nothing outside your stand and your scratch folder, never another stand, no delegation to other agents. Production is touched ONLY through scripts/demo/shoot.mjs as described — never your own scripts, clicks or API requests there, and never print the credentials.'

const PROD = 'run from the main checkout ' + REPO + ' in Bash: set -a; . ~/.claude/secrets/erp-server.env; set +a; ERP_URL="$ERP_SERVER_URL" ERP_LOGIN="$ERP_SERVER_LOGIN" ERP_PASSWORD="$ERP_SERVER_PASSWORD" SHOTS_DIR=<your shots folder>/prod node scripts/demo/shoot.mjs <section id or name=?query>'

const GATE = {
  type: 'object',
  properties: {
    ready: { type: 'boolean' },
    stands: { type: 'array', items: { type: 'object', properties: { n: { type: 'number' }, url: { type: 'string' }, path: { type: 'string' } }, required: ['n', 'url', 'path'] } },
    doc: { type: 'string' },
    sh: { type: 'string' },
    template: { type: 'string' },
    missing: { type: 'string' },
  },
  required: ['ready'],
}

const WALK = {
  type: 'object',
  properties: {
    coverage: { type: 'array', items: { type: 'object', properties: { path: { type: 'string' }, result: { type: 'string', enum: ['pass', 'fail', 'not_covered'] }, note: { type: 'string' } }, required: ['path', 'result'] } },
    findings: {
      type: 'array',
      items: {
        type: 'object',
        properties: {
          id: { type: 'string' },
          severity: { type: 'string', enum: ['broken', 'wrong', 'confusing', 'ugly', 'slow', 'data'] },
          where: { type: 'string' },
          steps: { type: 'string' },
          expected: { type: 'string' },
          actual: { type: 'string' },
          evidence: { type: 'string' },
          cause: { type: 'string' },
          fix: { type: 'string' },
          redesign: { type: 'boolean' },
          size: { type: 'string', enum: ['S', 'M', 'L'] },
          files: { type: 'string' },
          second_dev: { type: 'boolean' },
        },
        required: ['id', 'severity', 'where', 'steps', 'expected', 'actual', 'evidence', 'fix', 'size'],
      },
    },
    notes: { type: 'string' },
  },
  required: ['coverage', 'findings'],
}

const CHECK = {
  type: 'object',
  properties: {
    verdicts: {
      type: 'array',
      items: {
        type: 'object',
        properties: {
          id: { type: 'string' },
          verdict: { type: 'string', enum: ['confirmed', 'modified', 'not_reproduced', 'in_flight', 'by_design', 'duplicate'] },
          note: { type: 'string' },
          cause: { type: 'string' },
          fix: { type: 'string' },
          files: { type: 'string' },
        },
        required: ['id', 'verdict', 'note'],
      },
    },
    missed: { type: 'array', items: { type: 'object', properties: { severity: { type: 'string' }, where: { type: 'string' }, what: { type: 'string' }, steps: { type: 'string' }, files: { type: 'string' } }, required: ['where', 'what'] } },
    report_path: { type: 'string' },
  },
  required: ['verdicts'],
}

const LANES = {
  type: 'object',
  properties: {
    index_path: { type: 'string' },
    lanes: {
      type: 'array',
      items: {
        type: 'object',
        properties: {
          id: { type: 'string' },
          title: { type: 'string' },
          brief_path: { type: 'string' },
          files: { type: 'string' },
          findings: { type: 'number' },
          worst: { type: 'string' },
          size: { type: 'string' },
          redesign: { type: 'boolean' },
          owner: { type: 'string' },
        },
        required: ['id', 'title', 'brief_path', 'findings', 'size'],
      },
    },
    summary: { type: 'string' },
  },
  required: ['lanes', 'summary'],
}

function standLine(s, g) {
  return 'Stand (yours alone for this task): ' + s.url + ', login preview / Preview-2026! (administrator). Its code is the worktree ' + s.path + ' — read code THERE, it is exactly what the stand runs. Stand commands and notes on the seeded data: ' + g.doc + '. Reset the stand before you start and whenever your data gets messy: bash "' + g.sh + '" ' + s.n + ' reset. Playwright starter with login and helpers: ' + g.template + ' (copy it into your scratch folder and extend it).'
}

function walkPrompt(u, s, g) {
  return [
    'You are a product auditor — a QA engineer and an interface critic in one — of the Fraxis ERP (project ERP_NEXT, a production ERP of a cable-assembly shop). The owner asked for a pass over EVERY block of the product: what breaks, what works wrong, what looks bad or is hard to use. Fix workers act on your findings and a second agent will try to reproduce each one, so every finding needs exact steps and evidence.',
    'Your unit: ' + u.title + ' (section ids: ' + u.sections + ').' + (u.hint ? ' ' + u.hint : ''),
    '',
    standLine(s, g),
    'Your scratch folder: ' + S + '/walk/' + u.key + '/ (scripts and notes; screenshots under shots/).',
    '',
    'The owner asked for usability, not only defects (09.12: «вообще что бы ты везде тыкал и проверял функционал и предлагал на редизайн окна и принцип»): every control pressed and checked, the steps counted for each job of each role, a judgement of button placement, and redesign proposals with mockups.',
    '',
    'Method:',
    '1. Map the unit from the code: screens, tabs, windows, actions, API routes. The list of windows is a census of the CODE: every dialog with its variants by stage and by role. Write the checklist of user paths: create / edit / delete / every status transition / print / export / filters / search / sort / empty state / error state / access by role.',
    '2. Walk EVERY path on the stand with Playwright — real clicks and typing. Do the action, then check the result on the screen, through the API and after a reload. Try wrong input, a double submit, Esc and back, keyboard only (Tab, Enter, Esc), four widths: 2560 (the owner\'s monitor), 1366, 1024 (shop tablets and PCs, with touch) and 390 (phone) — EVERY screen and window, not a chosen subset; warehouse ТСД screens also in the ТСД\'s old browser; compare sibling windows for the same structure; long values, zero and huge quantities, the Russian decimal comma. Record console errors, failed requests and anything slower than 1 s. When the seeded data lacks something, create it through the UI or the API and go on.',
    '3. Look at the same sections on PRODUCTION with real data, strictly read-only: ' + PROD + '. Real data shows what the demo hides: overflow, junk values, empty columns, slow lists.',
    '4. Judge the screens by the project\'s own rules: load the skills erp-screens and erp-dense-ui with the Skill tool (ui-guidelines-audit for a code-level pass, design-critique on the two worst screens). Make an inventory of the patterns each window uses and propose one common working principle. The main rules: Russian labels only, no raw codes or English identifiers; a visible date or period on anything that plans; dense readable tables; cards and forms open as modal windows; one value per column.',
    '',
    'A finding is one of: broken (an error, a crash, a dead button, lost data); wrong (a wrong number or status, a domain rule violated, stale data after an action); confusing (the operator cannot tell what to do or what happened); ugly (the layout breaks, overflow, unreadable text, inconsistent with the rest of the product); slow; data (junk or contradictory values on production). NOT findings: taste with no rule behind it, and anything in the work already in flight: ' + ACTIVE + '.',
    'For each finding give: the exact steps on a freshly reset stand; expected against actual; evidence (the screenshot path, the console or network line, the code file:line you believe is the cause); a fix sketch; redesign=true when the screen needs a new layout through a mockup instead of a direct fix (attach the proposal mockup, under your scratch folder); size S, M or L; the files likely touched; second_dev=true when the code belongs to the second developer (the purchasing hybrid: GitHub h4styq, branch vitya/hybrid, PR #628) or to the external «Расчёт и КП» block.',
    'Coverage: return the whole checklist with pass / fail / not_covered per path. Only devices and external services are a valid reason for not_covered.',
    '',
    LIMITS,
  ].join('\n')
}

function checkPrompt(u, s, g, walk) {
  return [
    'You are the second pair of eyes on a product audit of the Fraxis ERP (project ERP_NEXT). Unit: ' + u.title + ' (section ids: ' + u.sections + ').',
    'An auditor walked this unit and returned the findings below. Keep only what is real, sharpen it, and write the unit report for the owner.',
    '',
    standLine(s, g),
    'Scratch folder of the unit (the auditor\'s scripts and screenshots are there): ' + S + '/walk/' + u.key + '/.',
    '',
    'For every finding:',
    '- broken / wrong / slow: reset the stand and reproduce it yourself by the steps. If it does not reproduce after an honest attempt the verdict is not_reproduced.',
    '- confusing / ugly: look at the screen yourself (the stand and the auditor\'s production screenshots) and hold it against the rules of the erp-screens and erp-dense-ui skills and the memory notes in ' + REPO + '/.claude/knowledge/memory (index MEMORY.md). Keep it only when a rule or a plain usability failure backs it. When the screen follows a recorded owner decision on purpose the verdict is by_design — name the note.',
    '- data: confirm it on a production screenshot (' + PROD + ').',
    '- Check each finding against work in flight (gh pr list --state open --json number,title,files; and these lanes: ' + ACTIVE + ') — verdict in_flight; and against the open list in ' + REPO + '/TASKS.md — verdict duplicate.',
    '- confirmed: refine the cause (file:line) and the fix sketch and name the files. modified: the finding is real but described wrongly — put the corrected statement into the note.',
    'Then list at most six things the auditor MISSED that you ran into.',
    '',
    'Finally write the report for the owner in Russian to ' + S + '/walk/reports/' + u.key + '.md and return its path: first a short table of what was checked (the paths, how many passed); then the confirmed findings grouped as «Сломано», «Работает не так», «Непонятно», «Выглядит плохо», «Медленно», «Данные» — each with a one-line description, the steps and a screenshot (copy every screenshot you cite into ' + S + '/walk/reports/shots/' + u.key + '/ and link it as shots/' + u.key + '/<file>). Plain Russian for a shop owner: no internal ids and no code paths in the text; put file paths only into a last technical section «Для исправления».',
    '',
    LIMITS,
    '',
    'Coverage reported by the auditor (JSON): ' + JSON.stringify(walk.coverage),
    'Findings (JSON): ' + JSON.stringify(walk.findings),
  ].join('\n')
}

phase('Stands')
const g = await agent([
  'You are a gate for a larger workflow. Another agent is building demo stands of an ERP on this Windows PC right now. Wait until ALL of this is true, checking about once a minute for at most 50 minutes:',
  '- the file ' + S + '/stands/STANDS.md exists, and next to it stand.sh and flow-template.mjs;',
  '- every stand listed in STANDS.md (on 127.0.0.1) answers GET <url>/api/health successfully.',
  'Wait with until-loops in Bash (sleep between checks inside the loop; one Bash call may run up to 9 minutes, so repeat calls). Do NOT start, stop, reset or change anything, and do not write files.',
  'When everything is ready, read STANDS.md and return ready=true, the table of stands (n, url, the absolute worktree path with forward slashes) and the three file paths (doc, sh, template). If time runs out return ready=false and say in "missing" what is not there.',
].join('\n'), { label: 'wait for stands', phase: 'Stands', schema: GATE, model: 'sonnet', effort: 'low' })

if (!g || !g.ready || !g.stands || !g.stands.length) {
  return { error: 'demo stands are not ready', missing: g ? g.missing : 'the gate agent returned nothing' }
}
log(g.stands.length + ' stands ready')

const todo = UNITS.filter(u => u.wave === WAVE)
const standLanes = g.stands.slice(0, args.lanes || g.stands.length)
log('walking on ' + standLanes.length + ' of ' + g.stands.length + ' stands at a time (account limit pacing)')
const queues = standLanes.map(() => [])
todo.forEach((u, i) => queues[i % queues.length].push(u))

const perStand = await parallel(queues.map((queue, i) => async () => {
  const s = standLanes[i]
  const out = []
  for (const u of queue) {
    const walk = await agent(walkPrompt(u, s, g), { label: 'walk:' + u.key, phase: 'Walk', schema: WALK, model: 'opus', effort: 'high' })
    if (!walk) {
      log('unit ' + u.key + ': the auditor returned nothing — this block is NOT covered')
      out.push({ unit: u.key, title: u.title, failed: true })
      continue
    }
    let check = null
    if (walk.findings.length) {
      check = await agent(checkPrompt(u, s, g, walk), { label: 'check:' + u.key, phase: 'Check', schema: CHECK, model: 'opus', effort: 'high' })
      if (!check) log('unit ' + u.key + ': the checker returned nothing — its findings are UNVERIFIED and are left out of the lanes')
    }
    out.push({ unit: u.key, title: u.title, walk, check })
    log('unit ' + u.key + ': ' + walk.findings.length + ' findings, ' + (check ? check.verdicts.filter(v => v.verdict === 'confirmed' || v.verdict === 'modified').length : 0) + ' confirmed')
  }
  return out
}))

const done = perStand.filter(Boolean).flat()
const lost = todo.length - done.length
if (lost) log(lost + ' units were lost with their stand lane and are NOT covered')

const compact = done.filter(d => !d.failed).map(d => ({
  unit: d.unit,
  title: d.title,
  checked: Boolean(d.check),
  not_covered: d.walk.coverage.filter(c => c.result === 'not_covered'),
  findings: d.walk.findings,
  verdicts: d.check ? d.check.verdicts : [],
  missed: d.check && d.check.missed ? d.check.missed : [],
  report_path: d.check ? d.check.report_path : '',
}))

phase('Lanes')
const lanes = await agent([
  'You plan the repair work after a full product walkthrough of the Fraxis ERP (project ERP_NEXT). Input: for each unit the auditor\'s findings and the checker\'s verdicts. You are read-only for the repository; write only under ' + S + '/walk/.',
  'Build fix lanes for worker agents. Keep the findings whose verdict is confirmed or modified (use the checker\'s corrected statement, cause and files) and the concrete «missed» items; drop everything else, and drop all findings of a unit with checked=false. Group them into lanes by files so that no two lanes, and no work in flight (' + ACTIVE + '), edit the same files. One lane is one coherent PR-sized slice: split a lane that would exceed roughly 600 changed lines, merge crumbs that touch the same file. Order the lanes: broken and wrong first, then confusing, slow, ugly.',
  'Mark redesign=true for a lane where a screen needs a new layout: its worker first renders PNG mockups, critiques them against the erp-screens rules, then builds — with no approval round. Findings in the second developer\'s code or in the external «Расчёт и КП» block go into ONE note for him (owner "second developer"), never into a fix lane. Findings about production data go into ONE data lane that only prepares a proposal under the live-data protocol and never writes.',
  'For every lane write a ready brief to ' + S + '/walk/lanes/<lane id>.md (English, agent-facing, Russian interface literals quoted): the goal in two lines; the findings (steps, expected, actual, evidence path, cause file:line, fix sketch); the exclusive files; the tests to add; which screens need before/after screenshots; migration yes or no (if yes, the worker asks the coordinator for the number); what is out of scope. A lane brief never restates the worker card\'s procedure (.claude/agents/erp-worker.md) and never says «Stop at PR ready».',
  'Write ' + S + '/walk/INDEX.md in Russian for the owner: per block — what was checked, how many paths passed, how many problems of each kind, the three worst ones; then the list of repair lanes in the order they will be done; then what was not covered and why. Plain Russian, no internal ids.',
  'Return the lanes (id, title, brief path, files, number of findings, worst severity, size S/M/L, redesign, owner) and a summary of at most 30 lines.',
  '',
  'Input (JSON): ' + JSON.stringify(compact),
].join('\n'), { label: 'fix lanes', phase: 'Lanes', schema: LANES, model: 'opus', effort: 'high' })

return {
  wave: WAVE,
  lanes,
  units: done.map(d => ({
    unit: d.unit,
    failed: Boolean(d.failed),
    paths: d.walk ? d.walk.coverage.length : 0,
    paths_failed: d.walk ? d.walk.coverage.filter(c => c.result === 'fail').length : 0,
    not_covered: d.walk ? d.walk.coverage.filter(c => c.result === 'not_covered').length : 0,
    findings: d.walk ? d.walk.findings.length : 0,
    confirmed: d.check ? d.check.verdicts.filter(v => v.verdict === 'confirmed' || v.verdict === 'modified').length : 0,
    report: d.check ? d.check.report_path : '',
  })),
  lost_units: lost,
}
