---
name: erp-screens
description: Mandatory before creating or changing ANY ERP_NEXT screen (frontend/src/*.tsx, styles.css) or on an owner screenshot with a UI complaint («шакально», «не читаемо», «кривой вид», «сделай как в гугле»).
---

# ERP_NEXT screens — rules of this production

The owner runs a cable-assembly shop. His yardstick is the legacy Google sheets he ran before: «твоя задача делать лучше, а не
хуже». **The old Google screens were a reference for behaviour and block order only**, not for the look: do not copy
Google's visuals (owner, 2026-09-30: «не тяни дизайн из гугла … придерживайся общего стиля … можно лучше»).
Visuals follow the ERP's own style (section 5) and should read better than the sheet. Every screen is judged by a
fitter, a master, a technologist or a buyer who must read it at a glance on a 27" monitor, a laptop (owner, 04.10:
«на 16 дюймах склад не читаемый»), the shop's 1024 px tablets/PCs or a phone. **One width standard: every screen and
window change is checked at 2560, 1920, 1366, 1024 and 390 px**; key columns fit 1366 px without sideways scroll.
Generic design advice
(`design-critique`) applies on top; where it conflicts, this file wins. Data-heavy screens (tables, boards, load
charts) also follow `erp-dense-ui` — the style yardstick for density, type, color and numbers. Live machine cards
and control screens follow `erp-machine-hmi` (status first, commands with their own result, setpoint vs machine,
measured-value corrections).

## 1. Words on the screen

- **Russian only.** No English identifiers, type codes or internal ids as a title or label: not `cutWireStrip`,
  `insTerm`, not «БЕЗ КОДА», not `undefined/null/NaN`.
  An operation is shown by its Russian name («Резка с разделкой», «Опрессовка терминалов»). The operation-card
  code (`CUT_COAX+2strip`) is allowed as a small grey second line under that name (ETK route list, ETK header,
  template library — owner asked for it 2026-09-30); it is forbidden only instead of the name, and an empty
  code shows nothing (never a placeholder). `shoot.mjs` flags such codes — justify them in the reply.
- Missing name → derive it (template title → category map → operation-card name), do not fall back to the
  type id. Backend source of truth: `production/launchable.py` `OPERATION_TYPE_NAMES` / `stage_name()` /
  `operation_code()` (the master screen already uses them, #128). Frontend has only partial copies
  (`tcGenLogic.ts` `OP_CATEGORY_MAP`, `TechcardsPage.tsx` `RECORD_CATEGORIES`): send the Russian name from the API
  or extend that one map — never add another copy. `workflows/techcards_all.py` still writes «БЕЗ КОДА»; treat it
  as an empty code, never display it.
- Domain words exactly as the shop uses them: КБ, ЭТК, ТК, ГРН, партия, комплектация, выдача, отгрузка, статусы
  проекта `Новый→ТК готова→КБ набрана→В работе→ОТК→Готово к отгрузке→На отгрузке→Отгружено` (12.10; the list
  comes from the API's `stages`), блокеры ХОЛД/СТОП/ОЖИД ИНФ/ОЖИД
  КОМПЛ/ПАУЗА. A button says what it does, verb first («Назначить на 01.10», «Выдать ЭТК»), and keeps the same
  word in the result message.
- No service text: no explanations of how the system works («Маршрут копируется из техкарты…»), no tech notes,
  no emoji on buttons. One short hint line only where the Google screen has one.

## 2. Anything that plans needs a date

Assigning, launching, scheduling, reserving: the user must see and choose **when** (and for how long).
Default = the nearest working day, visible in the control and in the button («Назначить на завтра, 01.10»),
changeable in one click (Сегодня / Завтра / date picker; a week or a range where the action spans days).
Lists of planned work show the date or period in the row. Never an action whose period is implicit.
There is no shared date formatter: dates are shown as `01.10` / `01.10.2026` / `01.10 14:30` (Russian), never
ISO `2026-10-01`. When adding a date display, extract a shared helper instead of a new local `formatDay`.

## 3. Density and layout (owner's corrections, PRs #47–#98)

- Content uses the full width on 27"; no narrow centred column, no empty right third. Forms: even grid,
  4 columns ≥1600 px, 2 on the tablet (`.form-grid`, `.half`, `label.wide`), no holes, no full-width inputs
  for short values.
- Tables are dense like Google Sheets: `DataTable` (≈30 px rows, zebra, sticky header, key column bold,
  column width by content, one search, «Фильтры» button with tags, «Колонки»/«Excel» on the right). Use it
  instead of a hand-made table. A clickable row is clickable as a whole (cursor + hover), not just its name.
- No browser-default look: no bare `fieldset/legend`, no default selects without the app style, no giant
  headings next to tiny text (h1 22, h2 16, body 14, table 13).
- No frame inside a frame inside a frame. No column of identical buttons as the only way to act (14 × «Назначить»):
  the action on a row sits IN that row, in the cell it belongs to («Принять» next to the place, «Печать» next to the
  label count), visible without hover (owner 10.12).
- Blocks, cards, tabs keep the order and names of the Google screen unless there is a reason, written in the PR body
  «Решено агентом — проверить». Their look is the ERP's own (tokens, cards, `DataTable`), not Google's.
- Tablet: touch targets ≥40 px (`pointer: coarse`), sidebar behind «☰», nothing scrolls sideways except a
  wide table inside its own wrapper.
- Anything that opens a record to view or edit it (cards, forms, «Правка», calendars) is a modal window
  (`PageWindow.tsx`), never a side panel or an inline block (owner 14.10). Exception: «Запросы КП» → «Внести КП»
  stays an inline list (owner 23.10). Edit windows hold just the fields and «Сохранить».
- One value per cell, every field in its own column, no grey second value line (one exception: an operation code
  under its Russian name, §3a); one row per position with its action
  in that row; no expand-to-see rows; a value shared by many rows shown once at its level (owner 17.11).

## 3a. Window principles (usability pass 09.12; owner 10.12)

- **Start**: home is «Сегодня» for the role («Мои дела», not tiles repeating the menu); a «Сейчас» strip on a work
  screen; menu by person, «Моя работа» first.
- **One object — one card** (project, item, lot, machine, request): a fact strip with **one main button for the next
  step**; first tab «Где сейчас», last tab one «История» (who, when, было → стало).
- **Window width comes from its KIND, never a pixel number in the component** (owner 10.12): confirm 30 % (440–560 px);
  form S (one field column) 30 % (560–720); form M (two) 50 % (900–1200); form L (three, or a small table) 70 %
  (1180–1600); table window ≥ 66 % (≥ 1152 px where possible) up to 96 %, spare width to text columns. No sideways
  scroll while the screen has room; past 96 % the table scrolls inside, first and action columns pinned. Height
  ≤ 92 %, header and action row pinned. Phone (≤ 640 px): full screen. On 1366 no window gets narrower than it was.
- **Window parts**: header — title, breadcrumb, right «Копировать», «⋯», ×. Decision on top, reference text below and
  collapsed. A pinned action row; ONE main button, bottom right, a verb with a number («Принять 50 шт»). Dangerous
  actions left in that row, red, confirmed. × and Esc close, asking if unsaved; no «Закрыть» button. A window over a
  window only to confirm the irreversible. Errors under each field plus one line «Не сохранено: исправьте N полей».
  Pick or scan instead of typing; the last choice is remembered.
- Audit/coordinator decisions, not owner rules (change with a reason in the PR body): «Отмена» right, next to the main
  button; a bulk button («Принять все N», «Взять отмеченные») only for 2+ rows, placed per the screen's pattern.
- **Lists**: one toolbar order — search (also scan) · filter chips with counts · «Колонки» · «Excel» · «+ Запись»
  right; filters named positively («Без техкарты»); a row click opens the record; numbers link to their source.
- **Words**: confirm only in an ERP window, verb button; a refusal says why and where to fix it. One state — one word
  everywhere; no «Готов» while the main action is impossible; quantities with a unit; nothing only by drag.
- Owner notes: a group header is one short line; an empty table lays its columns over the full width; no per-field
  «как у проекта / не менять» selects; two sections covering one flow → propose merging them in the first render; the
  operation code may be a grey second line under the Russian name; a new screen gets a prod-shaped demo-seed card.

## 4. States

Every async view has three honest states: loading (short, `.empty` «Загрузка…»), empty (says what to do next:
«Нет заданий на 01.10 — назначьте операцию слева»), error (`.error-banner` with `failureText()`; «Нет связи с
ERP» when offline). A spinner that can hang forever is a bug. No fetch on every tab open when the data is
already in the DB.
Big lists: preload the data, keep windowing for lists over a few hundred rows (rendering all froze prod for 42 s on
1529 rows, 08.12); time the screen on prod with a Playwright script before calling it fast.

## 5. Use what exists (don't invent a parallel style)

Tokens in `frontend/src/styles.css` `:root`: `--primary #00b09b`, `--foreground`, `--card`, `--border`,
`--accent`, `--muted-foreground`. Tone classes `.tone-ok/warn/danger/info/neutral` for statuses. Components:
`DataTable`, `ProjectStatus`, `Gantt`, `ToolingBySection`, `print.ts`, `.panel`, `.page-head`, `.seg-tabs`,
`.primary/.secondary/.small`, `.error-banner/.success-banner/.warning-inline`, `.plan-drawer`. `var(--danger)`
and `var(--muted)` are referenced but undefined — use the tone colours, do not add more undefined tokens.
A new colour, radius or font size is a token in `:root`, not a literal in one component.

## 6. ETK operation — fixed block order (owner, 2026-09-30)

1. **Вход** — комплектующие and полуфабрикаты from the previous operation, with quantity and unit.
2. **Оснастка** in three sections: Инструмент · Оборудование · Расходники. For soldering (пайка/лужение) the
   жало and the температурный режим are mandatory lines; if missing in data, show «не задано» in red.
3. **Ход операции** — numbered steps; КОНТРОЛЬ steps highlighted with their допуск.
4. **Типовые дефекты** — each with a «Норма | Брак» picture from the shared library `etkDefectArt.ts` (picked at
   render time by defect name + operation code, so issued ETKs need no reissue), name, cause. A defect wording
   that falls to the «!» sign gets a rule (and a scene if none fits) in that library, never a per-ETK picture.
5. **Эскиз** операции.
6. **Результат** — полуфабрикат (name, qty, unit) and расчётное время.
Parameter chips (аппликатор, высота обжима, отрыв, время) stay in the header. Print (`etkPrint.ts`) follows
the same order.
Connector pictures: 3D only on the catalog series card; ETK sketches use two flat views (top + mounting side); harness
pictures draw the real connector in top view, wire exit toward the harness, latch/slots on top — never a labelled box.
Every connector picture shows latch/slots on top; side А left with wires right, side Б right with wires left; designator
beside it.

## 7. Procedure — every screen change

0. **Renders before code (owner, 04.12.2026).** A redesign or a new screen starts with an HTML mockup on the ERP
   tokens, shot with Playwright at the five standard widths for every state, saved under `docs/design/<topic>-<date>/`.
   Never ASCII sketches in chat. The owner gets GitHub links, never local paths or artifacts: a README embedding the
   PNGs, HTML via raw.githack.com pinned to the commit SHA. Never park on approval (owner 08.12):
   run `design-critique` on the renders, decide, build; wait only where he said «жду моего да». When he names a model
   screen («как приёмка»), copy its structure (sections, one board per flow, where actions live), not only its style.
   Small fixes (one label, one column) skip this step.
1. **Reference.** The owner's screenshot or the existing ERP screen (the legacy Google system's code is never a reference).
   Take from it the behaviour and block order, not the look. Write down in 3–5 lines what it does right and
   what we do better.
2. **Demo up:** `ERP_API_PORT=<port> bash scripts/demo/run-demo.sh` → API + built frontend over `backend/demo.db`
   with seeded data (Windows: `run-demo.ps1 -ApiPort <p> -WebPort <p>`). Port 8021 (and 5176) only in the owner's
   own session; workers use the ports from their brief, never 8041–8046. After a frontend edit:
   `cd frontend && npx vite build`, the API serves the new build.
3. **Shots before:** `ERP_URL=http://127.0.0.1:<port> node scripts/demo/shoot.mjs <section>
   ["name=?section=…&project=…"]` → PNGs in
   `/tmp/erp-shots` plus a lint of visible text (English ids, raw codes, «без кода», stuck loading, sideways scroll);
   widths the script does not shoot — a Playwright viewport of that size — so every change is seen at 2560, 1920,
   1366, 1024 and 390. Commit the ones you show under `docs/screens/<topic>-<MMDD>/` (never `git add -f` under
   `.claude/plans/`).
4. **Change**, then **shots after**. LOOK at every PNG (Read tool): exit 0 proves nothing. Run the
   `design-critique` skill on the after-shots against the reference and fix every critical/moderate finding.
   Every lint finding is fixed or justified in the reply.
   Then `ui-guidelines-audit` on the changed `.tsx`/`.css` (focus, keyboard, labels, tabular numbers) — fix or justify.
   A redesign: put the built result NEXT TO the render and list the differences — on data shaped like prod (block
   counts, long texts, banners), not only demo cards; repeat on prod read-only after the release (owner 11.12: a
   standing rule, «а то часто получается нейрослоп»). Applies to figures and sheet blocks too; not done until the comparison is
   reported.
5. Push; report «PR #N ready» to the coordinator (CI `check` is the gate; it merges). A session the owner talks to
   directly replies with before/after links, 2–5 Russian lines; a worker puts them in its report.

Hub: [[erp-next-hub]].
