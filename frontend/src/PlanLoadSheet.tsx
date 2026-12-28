import { useEffect, useLayoutEffect, useMemo, useRef, useState, type CSSProperties, type KeyboardEvent as ReactKeyboardEvent, type MouseEvent, type ReactNode, type RefObject } from "react";
import { createPortal } from "react-dom";
import type { ProductionPlanEvent, ProductionPlanRow, ProductionPlanSheetCell, ProductionPlanSheetField, ProjectStatusAction } from "./api";
import { AutoTextarea } from "./AutoTextarea";
import { matchesWords } from "./DataTable";
import { formatDate, formatDayMonth, formatMoment } from "./format";
import { PROJECT_TERMINALS, ProjectStatus, planStatusApi, type ProjectStatusApi } from "./ProjectStatus";
import { STAGE_AUTO } from "./StageChangeDialog";
import { statusLabel, statusTone, type Tone } from "./statusTone";
import { ColumnChooserMenu } from "./WarehouseColumns";
import { loadPersonalViews, savePersonalView } from "./personalViews";
import { LoadSkeleton } from "./PlanLoadStates";
import { projectColor } from "./projectColor";
import { cellSource, hasCard, lateWords, overdueWork } from "./planSheetApi";
import { isOpenRow, mainIssue, matchesException, rowIssues, type ExceptionKind, type Forecast, type IssueAction } from "./planExceptions";
import { shortOrgName } from "./orgName";
import { UNSAVED_QUESTION } from "./ProjectWindow";
import { addDays, serverDay, shopNow, weekdayOf } from "./serverTime";
export { projectColor } from "./projectColor";

/* Лист цеха «ЗАГРУЗ» в ERP (владелец 04.10: «тут вот такое представление я хочу»): строка — проект, слева
   закреплённые колонки листа, справа календарь по дням (или по неделям) с полосой плановых работ. Значения считает
   ERP, ручная отметка («Отметка плана») ставится поверх и видна уголком в ячейке. */

/** Группа листа — один этап из `stages` плана (порядок сервера) или «Закрытые» (статус проекта конечный). */
export const CLOSED_GROUP = "Закрытые";
export interface SheetGroupData { key: string; label: string; closed: boolean; rows: ProductionPlanRow[] }

export type SheetMark = { project: string; field: string; value?: string; text?: string };
/** Масштаб календаря: день — колонка, или неделя — колонка (взгляд на 2–3 месяца). */
export type SheetScale = "day" | "week";

const WEEKDAYS = ["вс", "пн", "вт", "ср", "чт", "пт", "сб"];
const MONTHS = ["январь", "февраль", "март", "апрель", "май", "июнь", "июль", "август", "сентябрь", "октябрь", "ноябрь", "декабрь"];
const MONTHS_OF = ["января", "февраля", "марта", "апреля", "мая", "июня", "июля", "августа", "сентября", "октября", "ноября", "декабря"];


/** Период словами: «5–18 октября 2026», «3 октября – 9 декабря 2026», через год — год у обеих дат. */
export function periodWords(from: string, to: string) {
  const [fy, fm, fd] = from.split("-").map(Number);
  const [ty, tm, td] = to.split("-").map(Number);
  if (!fy || !ty) return "";
  if (fy !== ty) return `${fd} ${MONTHS_OF[fm - 1]} ${fy} – ${td} ${MONTHS_OF[tm - 1]} ${ty}`;
  if (fm === tm) return `${fd}–${td} ${MONTHS_OF[tm - 1]} ${ty}`;
  return `${fd} ${MONTHS_OF[fm - 1]} – ${td} ${MONTHS_OF[tm - 1]} ${ty}`;
}

export interface SheetDay { iso: string; label: string; day: number; weekday: string; off: boolean; monthStart: boolean }

/** Дни календаря листа от `from` до `to` включительно; выходные и праздники цеха — серые. */
export function sheetDays(from: string, to: string, holidays: string[] = []): SheetDay[] {
  const off = new Set(holidays);
  const days: SheetDay[] = [];
  // Календарные дни строкой (serverTime): от пояса ПК и перевода часов не зависят.
  if (!/^\d{4}-\d{2}-\d{2}$/.test(from) || !/^\d{4}-\d{2}-\d{2}$/.test(to)) return days;
  for (let iso = from; iso <= to; iso = addDays(iso, 1)) {
    const weekday = weekdayOf(iso), date = Number(iso.slice(8, 10));
    days.push({
      iso, label: `${iso.slice(8, 10)}.${iso.slice(5, 7)}`, day: date, weekday: WEEKDAYS[weekday],
      off: weekday === 0 || weekday === 6 || off.has(iso), monthStart: date === 1,
    });
  }
  return days;
}

/** Строка месяцев над днями: «сентябрь 2026», «октябрь»… — год у первого месяца и при смене года. */
export function sheetMonths(days: Pick<SheetDay, "iso">[]): Array<{ key: string; label: string; span: number }> {
  const months: Array<{ key: string; label: string; span: number }> = [];
  for (const day of days) {
    const key = day.iso.slice(0, 7);
    const last = months[months.length - 1];
    if (last?.key === key) { last.span += 1; continue; }
    const [year, month] = key.split("-").map(Number);
    const withYear = !last || last.key.slice(0, 4) !== key.slice(0, 4);
    months.push({ key, label: `${MONTHS[month - 1]}${withYear ? ` ${year}` : ""}`, span: 1 });
  }
  return months;
}

/** Неделя листа (пн–вс) внутри его периода; `days` — только дни, попавшие в период. */
export interface SheetWeek { iso: string; days: SheetDay[]; from: string; to: string }

/** Полоса «срок» строки: от более раннего из сегодня и первого рабочего дня до дедлайна включительно;
 *  просрочка (дедлайн раньше сегодня) — от дедлайна до сегодня, `late`. Без дедлайна — null. */
export function deadlineSpan(row: Pick<ProductionPlanRow, "deadline" | "calendar">, today: string): { from: string; to: string; late: boolean } | null {
  const deadline = row.deadline;
  if (!deadline) return null;
  if (deadline < today) return { from: deadline, to: today, late: true };
  const first = [...(row.calendar?.work ?? [])].sort()[0];
  return { from: first && first < today ? first : today, to: deadline, late: false };
}

/** Номер дня недели с понедельника: пн — 0 … вс — 6. */
function weekIndex(iso: string) {
  return (weekdayOf(iso) + 6) % 7;
}

/** Дни листа по неделям с понедельника; первая и последняя неделя могут быть неполными. */
export function sheetWeeks(days: SheetDay[]): SheetWeek[] {
  const weeks: SheetWeek[] = [];
  for (const day of days) {
    const last = weeks[weeks.length - 1];
    if (last && weekIndex(day.iso) !== 0) { last.days.push(day); last.to = day.iso; continue; }
    weeks.push({ iso: day.iso, days: [day], from: day.iso, to: day.iso });
  }
  return weeks;
}

/** Сдвиг календаря при открытии: сегодня — третьей колонкой слева (две до него видны), если сегодня в листе. */
export function todayScrollLeft(days: Pick<SheetDay, "iso">[], today: string, dayWidth: number, lead = 2) {
  const index = days.findIndex((day) => day.iso === today);
  return index < 0 || dayWidth <= 0 ? 0 : Math.max(0, (index - lead) * dayWidth);
}

/** Строки по этапам в порядке `stages`, закрытые проекты — последней группой. Пустые группы не возвращаются.
 *  Внутри группы: просроченные и горящие первыми (days_left по возрастанию, без срока — в конце), затем номер проекта
 *  с числовым сравнением («КБ9» раньше «КБ10»). Блокер строку из этапа не уводит. Этап вне списка — после известных. */
export function groupSheetRows(rows: ProductionPlanRow[], stages: string[], query = ""): SheetGroupData[] {
  const byKey = new Map<string, ProductionPlanRow[]>();
  const extra: string[] = [];
  const closed: ProductionPlanRow[] = [];
  for (const row of rows) {
    if (!matchesWords([row.project, row.customer], query)) continue;
    if (row.terminal) { closed.push(row); continue; }
    if (!stages.includes(row.stage) && !extra.includes(row.stage)) extra.push(row.stage);
    byKey.set(row.stage, [...(byKey.get(row.stage) ?? []), row]);
  }
  const days = (row: ProductionPlanRow & Reordered) => row.days_left ?? row.days_before ?? 1e9;
  const order = (a: ProductionPlanRow, b: ProductionPlanRow) =>
    days(a) - days(b) || a.project.localeCompare(b.project, "ru", { numeric: true });
  const result: SheetGroupData[] = [...stages, ...extra]
    .map((stage) => ({ key: stage, label: stage || "Без этапа", closed: false, rows: (byKey.get(stage) ?? []).sort(order) }))
    .filter((group) => group.rows.length > 0);
  if (closed.length) result.push({ key: CLOSED_GROUP, label: CLOSED_GROUP, closed: true, rows: closed.sort(order) });
  return result;
}

const MARK_LABELS: Record<string, string> = {
  comment: "Комментарий", status: "Статус", ready: "Готовность", in_plan: "В плане", customer_supplied: "Давальческое",
  kit_checked: "Комплект проверен", kit_present: "Комплект на складе", zkp: "Закуплено", kit_arrival: "Приход комплектующих",
  tc_ready: "Техкарта выдана", test_sb: "Тестовая сборка", kit_picked: "Комплект набран",
};

/** Текст записи «Отметка плана» в истории проекта: «Статус: СТОП», «Отметка 06.10: П», «В плане: расчёт ERP». */
export function markText(event: { field?: string; value: string; text: string }) {
  const field = event.field ?? "";
  const label = field.startsWith("day:") ? `Отметка ${formatDate(field.slice(4))}` : MARK_LABELS[field] ?? field;
  const value = field === "comment" ? event.text : event.value;
  if (!value || value === "авто") return `${label}: ${field === "comment" || field.startsWith("day:") ? "очищено" : "расчёт ERP"}`;
  return `${label}: ${/^\d{4}-\d{2}-\d{2}$/.test(value) ? formatDate(value) : field === "status" ? statusList(value).map(statusLabel).join(", ") : value}`;
}

/** Что записали в журнал — столько, сколько нужно, чтобы показать это в строке без перечитывания плана. */
export interface SheetWrite { project: string; kind: string; field?: string; value?: string; text?: string; blocker?: string; deadline?: string | null }

/** Запись из меню статуса в тех же словах, что и запись журнала. */
export function statusWrite(project: string, action: ProjectStatusAction): SheetWrite {
  if (action.action === "marker") return { project, kind: "mark", field: action.field, value: action.value };
  if (action.action === "block") return { project, kind: "block", blocker: action.value, text: action.text };
  if (action.action === "unblock") return { project, kind: "unblock" };
  return { project, kind: PROJECT_TERMINALS.includes(action.value) ? "status" : "stage", value: action.value };
}

/** Всё, что меняет меню статуса: после неперечитанной записи из него эти ячейки помечены, а само меню закрыто. */
export function statusKeys(project: string) {
  return ["status", "blocker", "tc_ready", "kit_picked"].map((field) => `${project}|${field}`);
}

/** Неперечитанная запись не переставляет строку: `days_before` держит место в группе, пока сервер не посчитал дни до
 *  нового дедлайна; `shown_stage` — записанное «Отменён», хотя в «Закрытые» строка уйдёт только после перечитывания. */
type Reordered = { days_before?: number | null; shown_stage?: string };

/** Ячейки, записанные, но не перечитанные: ключи «проект|колонка» (дни — «day:ГГГГ-ММ-ДД»). */
export function writtenKeys(write: SheetWrite) {
  const fields = write.kind === "deadline" ? ["deadline", "days_left"] : write.field ? [write.field] : [];
  return fields.map((field) => `${write.project}|${field}`);
}

/** Запись прошла, а план не перечитан: строка показывает записанное (расчёт ERP остаётся прежним). `event` — запись
 *  журнала из ответа сервера: по ней окно отметки говорит, кто и когда. */
export function withWritten(rows: ProductionPlanRow[], write: SheetWrite, event?: ProductionPlanEvent): ProductionPlanRow[] {
  return rows.map((row) => {
    if (row.project !== write.project) return row;
    if (write.kind === "deadline") {
      const { deadline_fallback: fallback } = row as ProductionPlanRow & DeadlineFrom;
      // Дни до срока считает сервер: старое число рядом с новой датой врало бы, поэтому пусто.
      return { ...row, deadline: write.deadline ?? fallback?.date ?? null, days_left: null, work_days_left: null, days_before: row.days_left ?? (row as Reordered).days_before };
    }
    if (write.kind === "block" || write.kind === "unblock" || write.kind === "stage" || write.kind === "status") return withStatus(row, write);
    const field = write.field ?? "";
    if (!field) return row;
    if (field.startsWith("day:")) {
      const calendar = row.calendar ?? { work: [], starts: {}, notes: {} };
      const notes = { ...calendar.notes };
      if (write.value) notes[field.slice(4)] = write.value;
      else delete notes[field.slice(4)];
      return { ...row, calendar: { ...calendar, notes } };
    }
    const auto = row.sheet?.[field as ProductionPlanSheetField]?.auto ?? "";
    const given = (field === "comment" ? write.text : write.value) ?? "";
    const manual = given !== "" && given !== "авто";
    const events = event?.kind === "Отметка плана" && event.field === field ? [event, ...(row.events ?? [])] : row.events;
    const next = { ...row, events, sheet: { ...row.sheet, [field]: { value: manual ? given : auto, auto, manual } } };
    // Отметки «ТК» / «КБ» читают ещё меню статуса и знаки у этапа — они показывают то же, что ячейка.
    const marked = manual ? given as "да" | "нет" : null;
    if (field === "tc_ready") return { ...next, tc_manual: marked, tc_ready: (manual ? given : auto) === "да" };
    if (field === "kit_picked") return { ...next, kit_manual: marked, kit_picked: (manual ? given : auto) === "да" };
    return next;
  });
}

/** Этап, блокер или отмена из меню статуса. «Авто» и «Вернуть в работу» — этап по фактам знает только сервер. */
function withStatus(row: ProductionPlanRow, write: SheetWrite): ProductionPlanRow {
  const staged = write.kind === "stage" && write.value !== STAGE_AUTO;
  const stage = staged ? write.value ?? row.stage : row.stage;
  const blocker = write.kind === "block" ? { type: write.blocker ?? "", text: write.text ?? "", since: shopNow().toISOString(), who: "" }
    : write.kind === "unblock" ? null : row.blocker;
  const closed = write.kind === "status" ? write.value : undefined;
  const status = [blocker?.type, closed ?? stage].filter(Boolean).join(", ");
  return { ...row, ...(closed ? { shown_stage: closed } : {}), stage, stage_manual: staged || row.stage_manual, blocker,
    sheet: { ...row.sheet, status: { value: status, auto: status, manual: false } } };
}

const UNREAD_TITLE = "не перечитано";

export function statusList(value: string) {
  return value.split(",").map((item) => item.trim()).filter(Boolean);
}

// Главный статус строки — самый тревожный: стоп и ожидание раньше «в работе», «готово» и «новый».
const TONE_ORDER: Record<Tone, number> = { danger: 0, warning: 1, info: 2, success: 3, neutral: 4 };

/** Статусы ячейки по тревожности (стоп, ожидание, в работе, готово, новое); равные — в порядке листа. */
export function orderStatuses(value: string) {
  return statusList(value)
    .map((word, index) => ({ word, index, rank: TONE_ORDER[statusTone(word)] }))
    .sort((a, b) => a.rank - b.rank || a.index - b.index)
    .map((item) => item.word);
}

// Ширина подписи чипа (12 px, полужирный): заглавные шире строчных; оценка с запасом, чтобы слово не резалось.
function chipTextWidth(text: string) {
  let width = 0;
  for (const char of text) {
    if (char === " ") width += 3.6;
    else if (/\d/.test(char)) width += 7.2;
    else if (char !== char.toLowerCase()) width += 9.2;
    else if (char !== char.toUpperCase()) width += 7.2;
    else width += 5;
  }
  return width;
}

export const STATUS_WIDTH = { min: 84, max: 400, caret: 14 };

type MarkRow = Partial<Pick<ProductionPlanRow, "tc_ready" | "kit_picked" | "tc_manual" | "kit_manual">>;
/** Какие колонки отметок не показаны (скрыл человек или «По ширине экрана»). */
export interface HiddenMarks { tc: boolean; kit: boolean }
/** Отметка ТК / КБ, которой нет на экране: колонка скрыта, а отметка требует внимания — не готово или поставлено вручную. */
export interface StatusMark { key: "tc_ready" | "kit_picked"; label: "ТК" | "КБ"; name: string; value: boolean; manual: boolean }

/** Отметки строки для «Статуса»: только те, чья колонка скрыта и чьё значение требует внимания (нет или вручную) —
 *  сведения не зависят от ширины экрана (ревью #1526), а готовое по фактам не шумит. */
export function statusMarks(row: MarkRow, hidden: HiddenMarks): StatusMark[] {
  const marks: StatusMark[] = [];
  const add = (key: StatusMark["key"], label: StatusMark["label"], name: string, value: boolean | undefined, manual: unknown) => {
    if (value === undefined || (value && !manual)) return;
    marks.push({ key, label, name, value, manual: Boolean(manual) });
  };
  if (hidden.tc) add("tc_ready", "ТК", "Техкарта выдана", row.tc_ready, row.tc_manual);
  if (hidden.kit) add("kit_picked", "КБ", "Комплект набран", row.kit_picked, row.kit_manual);
  return marks;
}

/** Подсказка знака отметки: «Комплект набран: да — вручную (колонка скрыта)». */
export function statusMarkTitle(mark: StatusMark) {
  return `${mark.name}: ${mark.value ? "да" : "нет"}${mark.manual ? " — вручную" : ""} (колонка скрыта)`;
}

/** Знак отметки в «Статусе»: 20 px и зазор 3 px. */
const MARK_SIGN_WIDTH = 23;

/** Ширина колонки «Статус» по самому длинному этапу (чип со стрелкой меню): слово не обрезается. В «Статусе» — один этап
 *  (проверка 17.12, PP-16): блокер стоит своей узкой колонкой, отметки ТК / КБ — в «Техкарта выдана» и «Комплект набран».
 *  `withBlocker` — колонку «Блокер» скрыли: чип блокера возвращается рядом с этапом, и колонка шире на него.
 *  `marks` — колонки отметок скрыты: рядом с этапом встают знаки «ТК» / «КБ» (`statusMarks`), колонка шире на них. */
export function statusColumnWidth(rows: Array<Pick<ProductionPlanRow, "stage" | "blocker"> & MarkRow>, withBlocker = false,
  marks: HiddenMarks = { tc: false, kit: false }) {
  let widest = 0;
  for (const row of rows) {
    const stage = chipTextWidth(statusLabel(row.stage)) + 16 + STATUS_WIDTH.caret;
    const blocker = withBlocker && row.blocker ? chipTextWidth(statusLabel(row.blocker.type)) + 16 + 6 : 0;
    const signs = statusMarks(row, marks).length * MARK_SIGN_WIDTH;
    widest = Math.max(widest, Math.ceil(stage + blocker + signs + 10));
  }
  return Math.min(STATUS_WIDTH.max, Math.max(STATUS_WIDTH.min, widest));
}

/** Значок блокера в его колонке: знак и тон по виду, полное слово и причина — в подсказке и в окошке по нажатию. */
const BLOCKER_SIGNS: Record<string, string> = { "СТОП": "■", "ОЖИД ИНФ": "?", "ОЖИД КОМПЛ": "К" };
export function blockerSign(type: string) {
  return BLOCKER_SIGNS[statusLabel(type).toUpperCase()] ?? "!";
}

/** Заказчик в узкой ячейке: без формы и кавычек («ООО «Радиоэлектронные системы»» → «Радиоэлектронные системы»), чтобы
 *  с первых букв различались компании; «Научно-производственное предприятие / объединение» — НПП / НПО. Полное имя — в подсказке. */
export function sheetCustomer(name: string) {
  return shortOrgName(name)
    .replace(/^(ООО|АО|ОАО|ПАО|ЗАО|ИП)\s+(?=\S)/, "")
    .replace(/^[«"„“]([^«»"„“”]*)[»"“”]$/, "$1")
    .replace(/^([«"„“]?)научно-производственное\s+предприятие(?=\s)/i, "$1НПП")
    .replace(/^([«"„“]?)научно-производственное\s+объединение(?=\s)/i, "$1НПО");
}

/** Имена заказчиков для ячеек листа: разные компании, у которых без формы имя совпало («ООО «Ромашка»» и «АО «Ромашка»»),
 *  сохраняют короткую форму — иначе строки не различить. Ключ — полное имя. */
export function sheetCustomers(names: string[]): Map<string, string> {
  const full = new Map<string, Set<string>>();
  for (const name of new Set(names)) {
    const short = sheetCustomer(name);
    full.set(short, (full.get(short) ?? new Set()).add(name));
  }
  const result = new Map<string, string>();
  for (const [short, owners] of full) for (const name of owners) result.set(name, owners.size > 1 ? shortOrgName(name) : short);
  return result;
}

/** Количество запуска переезжает с выходного на первый рабочий день той же полосы работ: на сером его не видно. */
export function startLabels(days: SheetDay[], work: Set<string>, starts: Record<string, number>) {
  const labels: Record<string, number> = {};
  for (const [iso, quantity] of Object.entries(starts)) {
    const index = days.findIndex((day) => day.iso === iso);
    if (index < 0) continue;
    let at = index;
    while (at < days.length && days[at].off && work.has(days[at].iso)) at += 1;
    const target = at < days.length && work.has(days[at].iso) ? days[at].iso : iso;
    labels[target] = (labels[target] ?? 0) + quantity;
  }
  return labels;
}

/** Рабочих дней до дедлайна (владелец 14.10) — по графику смены и праздникам календаря цеха; без них — календарные. */
function workDays(row: ProductionPlanRow): number | null {
  return row.work_days_left ?? row.days_left;
}

function daysTone(days: number | null) {
  if (days === null) return "";
  if (days < 0) return "late";
  if (days <= 5) return "soon";
  return "ok";
}

export type ColumnKey = ProductionPlanSheetField | "project" | "customer" | "days_left" | "deadline" | "blocker" | "reason" | "launch";
/** `label` — короткая подпись в одну строку; `name` — полное название колонки (подсказка, «Колонки», доступное имя).
    `flag` — да/нет-отметка (узкая колонка с ✓ / —); `fold` — очередь скрытия на узком экране (1 — первой); `folded` —
    «По ширине экрана» её не показывает: отметка живёт в «Готовности к запуску» (критика 22.12, P7). `wide` — ширина на 27". */
interface Column { key: ColumnKey; label: string; name: string; width: number; wide?: number; left?: boolean; hint?: string; flag?: boolean; folded?: boolean; fold?: number }

// Владелец 14.10: «норм сортировку столбцов и без сокращений». Подписи — полные названия (в шапке в 2–3 строки), порядок —
// проект и его состояние, затем путь комплектующих и сборки по порядку (давальческое → закуплено → приход → на складе →
// проверен → техкарта → набран → тестовая сборка), сроки — рядом с календарём. «Комментарий» в конце закреплённых колонок и
// скрывается первым (аудит 10.10, ПП-8) — тогда комментарий виден отметкой в ячейке «Проект» с подсказкой. Все показанные
// колонки закреплены; календарь начинается сразу за ними. На узком экране реже нужные колонки скрыты, чтобы календарь
// показал пять недель; «Колонки» возвращают любую, порядок сохраняется. Ширина — по самому длинному слову подписи.
// Проверка 17.12 (PP-16): «Статус» — только этап, блокер — своя узкая колонка значком; скрыть по ширине можно любую колонку,
// кроме «Проекта», «Заказчика», «Статуса», «Блокера» и «Дедлайна» — по ним строку читают с одного взгляда.
const COLUMNS: Column[] = [
  { key: "project", label: "Проект", name: "Проект", width: 80, left: true },
  { key: "customer", label: "Заказчик", name: "Заказчик", width: 152, wide: 200, left: true, fold: 8 },
  { key: "status", label: "Статус", name: "Статус", width: 104, left: true },
  { key: "blocker", label: "Блокер", name: "Блокер", width: 48, fold: 3, hint: "■ СТОП, ? ОЖИД ИНФ, К ОЖИД КОМПЛ; причина — в подсказке к значку" },
  { key: "reason", label: "Что решить", name: "Что решить", width: 284, left: true, fold: 9, hint: "почему проект требует решения и что нажать: блокер, прошедший срок, прогноз позже срока, нет срока" },
  { key: "ready", label: "Готовность, %", name: "Готовность, %", width: 76, fold: 6, hint: "выпуск против количества задания, по норме" },
  { key: "launch", label: "Готовность к запуску", name: "Готовность к запуску", width: 324, left: true, fold: 7, hint: "Техкарта выдана, Комплект набран, Закуплено, Комплект на складе, Комплект проверен, Тестовая сборка, В плане: зелёный — да, серый — нет" },
  { key: "in_plan", label: "В плане", name: "В плане", width: 48, flag: true, folded: true, hint: "на проект назначены операции" },
  { key: "customer_supplied", label: "Давальческое", name: "Давальческое", width: 82, fold: 4, hint: "давальческие комплектующие: НЕТ, ДА или Ч/Т — частично" },
  { key: "zkp", label: "Закуплено", name: "Закуплено", width: 66, flag: true, folded: true, hint: "авто: все покупные позиции оплачены — в пути или уже пришли (давальческие не в счёт)" },
  { key: "kit_arrival", label: "Приход комплектующих", name: "Приход комплектующих", width: 96, fold: 5, hint: "когда придут комплектующие" },
  { key: "kit_present", label: "Комплект на складе", name: "Комплект на складе", width: 60, flag: true, folded: true, hint: "все комплектующие на складе" },
  { key: "kit_checked", label: "Комплект проверен", name: "Комплект проверен", width: 62, flag: true, folded: true },
  { key: "tc_ready", label: "Техкарта выдана", name: "Техкарта выдана", width: 60, flag: true, folded: true, hint: "на каждую КБ выдана ТК" },
  { key: "kit_picked", label: "Комплект набран", name: "Комплект набран", width: 60, flag: true, folded: true, hint: "каждая КБ набрана" },
  { key: "test_sb", label: "Тестовая сборка", name: "Тестовая сборка", width: 60, flag: true, folded: true },
  { key: "deadline", label: "Дедлайн", name: "Дедлайн", width: 58 },
  { key: "days_left", label: "Рабочих дней до дедлайна", name: "Рабочих дней до дедлайна", width: 72, fold: 1 },
  { key: "comment", label: "Комментарий", name: "Комментарий", width: 160, left: true, fold: 2 },
];
const FOLD_ORDER = COLUMNS.filter((column) => column.fold).sort((a, b) => a.fold! - b.fold!);
/** Сколько дней календаря должно быть видно рядом с закреплёнными колонками без прокрутки (пять недель). */
export const MIN_VISIBLE_DAYS = 35;
/** То же на планшете (касание, день шире — под палец): четыре недели. */
export const MIN_VISIBLE_DAYS_TOUCH = 28;
/** То же в масштабе «Недели». */
export const MIN_VISIBLE_WEEKS = 8;
/** Ради «Что решить» и колонок владельца на 27" календарь уступает: не меньше трёх недель (в «Неделях» — месяц). */
export const MIN_VISIBLE_REASON = { day: 21, week: 4 } as const;
/** С отбором «Просрочено» / «Стоят»… рядом с причиной хватает двух недель. */
const MIN_VISIBLE_PICKED = { day: 14, week: 4 } as const;
/** Лист 27": видны все колонки владельца (04.10) — своей колонкой или знаком в «Готовности к запуску». */
const WIDE_SHEET = 2000;
/** Телефон: «Проект» и «Что решить» вместе — ширина листа. */
const NARROW_SHEET = 600;
const PERSONAL_VIEW = "production-plan.load";
const columnsKey = (userId: string) => `erp-zg-columns:user:${userId}`;
const isFlag = (field: string) => field === "launch" || COLUMNS.some((column) => column.key === field && column.flag);
/** Знаки «Готовности к запуску» по порядку: подпись знака и отметка листа. */
const LAUNCH_SIGNS: ReadonlyArray<[ProductionPlanSheetField, string]> = [
  ["tc_ready", "ТК"], ["kit_picked", "КБ"], ["zkp", "Закуплено"], ["kit_present", "Склад"], ["kit_checked", "Проверен"], ["test_sb", "Тест"], ["in_plan", "План"]];
const LAUNCH_FIELDS = LAUNCH_SIGNS.map(([field]) => field);
/** Колонки-отметки, которые ERP не считает: значение бывает только ручным. */
const MANUAL_ONLY = new Set(["kit_checked", "test_sb"]);
/** Высота окошка выбора отметки с запасом: не помещается под ячейкой — встаёт над ней и саму ячейку не накрывает. */
const FLAG_POP_HEIGHT = 200;
const LAUNCH_POP_HEIGHT = 410;
const SCALE_KEY = "erp-zg-scale";
const COLLAPSED_KEY = "erp-zg-collapsed";

/** Ширина колонки: «Статус» — по самому длинному слову; на планшете отметки шире — под палец. `under` — «Заказчик» стоит
 *  второй строкой под номером: «Проект» шире. */
function columnWidth(column: Column, coarse: boolean, statusWidth = column.width, available = 0, under = false) {
  const narrow = available > 0 && available < NARROW_SHEET;
  if (column.key === "status") return statusWidth;
  if (column.key === "project" && under) return narrow ? 112 : 150;
  if (column.wide && available >= WIDE_SHEET) return column.wide;
  if (column.key === "reason" && narrow) return Math.max(200, Math.min(column.width, available - 114));
  return coarse && column.flag ? Math.max(column.width, 42) : column.width;
}

/** Какие колонки скрыть по умолчанию при ширине листа `available`. Отметки да/нет — всегда знаками «Готовности к запуску».
 *  На 27" остальное видно всё. Уже — колонки уходят по очереди `fold`, пока календарь не покажет `minVisible` колонок:
 *  «Блокер» — в «Что решить», «Заказчик» — второй строкой под номер; «Что решить» уходит последней и только если рядом с ней
 *  не остаётся трёх недель (с отбором, `picked`, не уходит вовсе) — тогда возвращается «Блокер». */
export function autoHiddenColumns(available: number, dayWidth: number, coarse = false, statusWidth = 104, minVisible = MIN_VISIBLE_DAYS, picked = false): ColumnKey[] {
  if (available <= 0 || dayWidth <= 0) return [];
  const hidden = new Set<ColumnKey>(COLUMNS.filter((column) => column.folded).map((column) => column.key));
  const least = Math.min(minVisible, minVisible === MIN_VISIBLE_WEEKS ? MIN_VISIBLE_REASON.week : MIN_VISIBLE_REASON.day);
  const fits = (units: number) => shownWidth(hidden, coarse, statusWidth, available) + units * dayWidth <= available;
  const folded: ColumnKey[] = [];
  for (const { key } of FOLD_ORDER) {
    if (key === "reason" && picked) break;
    if (fits(key === "reason" || available >= WIDE_SHEET ? least : minVisible)) break;
    hidden.add(key);
    folded.push(key);
    if (key === "reason") hidden.delete("blocker");
  }
  // Широкая колонка скрылась — на освободившееся место возвращаются узкие, от нужной к менее нужной.
  for (const key of [...folded].reverse()) {
    // «Блокер» рядом с «Что решить» показал бы тот же значок второй раз.
    if (key === "reason" || key === "blocker" || !hidden.has(key)) continue;
    hidden.delete(key);
    if (!fits(minVisible)) hidden.add(key);
  }
  return COLUMNS.filter((column) => hidden.has(column.key)).map((column) => column.key);
}

/** Ширина показанных колонок «По ширине экрана»: скрытый «Заказчик» стоит под номером. */
function shownWidth(hidden: ReadonlySet<ColumnKey>, coarse: boolean, statusWidth: number, available: number) {
  return COLUMNS.reduce((sum, column) => sum + (hidden.has(column.key) ? 0 : columnWidth(column, coarse, statusWidth, available, hidden.has("customer"))), 0);
}

function readStored<T>(key: string, parse: (value: unknown) => T | null): T | null {
  try {
    return parse(JSON.parse(window.localStorage.getItem(key) ?? "null") as unknown);
  } catch {
    return null;
  }
}

function writeStored(key: string, value: unknown) {
  try {
    if (value === null) window.localStorage.removeItem(key);
    else window.localStorage.setItem(key, JSON.stringify(value));
  } catch { /* хранилище недоступно — выбор живёт до перезагрузки */ }
}

interface PersonalColumns { order: ColumnKey[]; hidden: ColumnKey[]; autoFit: boolean }
const defaultColumns = (): PersonalColumns => ({ order: COLUMNS.map((column) => column.key), hidden: [], autoFit: true });
/** Колонки критики 22.12: в наборах, сохранённых раньше, их нет. */
const NEW_COLUMNS: ColumnKey[] = ["reason", "launch"];
function readColumns(saved: unknown): PersonalColumns | null {
  if (!saved || typeof saved !== "object") return null;
  const { order, hidden, autoFit } = saved as Partial<PersonalColumns>;
  if (!Array.isArray(order) || !Array.isArray(hidden) || typeof autoFit !== "boolean") return null;
  const known = (key: unknown): key is ColumnKey => COLUMNS.some((column) => column.key === key);
  const keys: ColumnKey[] = [...new Set(order.filter(known))].filter((key) => key !== "project");
  // Новая колонка, которой не было в сохранённом порядке («Блокер»), встаёт между своими соседками по умолчанию, если обе в
  // порядке есть; остальные недостающие — в конец, как раньше. Порядок сохранённых колонок не меняется.
  COLUMNS.forEach((column, index) => {
    if (column.key === "project" || keys.includes(column.key)) return;
    // Соседка сама новая и в порядке её ещё нет — смотрим через неё.
    const before = COLUMNS.slice(0, index).reverse().find((item) => !NEW_COLUMNS.includes(item.key) || keys.includes(item.key))?.key;
    const after = COLUMNS.slice(index + 1).find((item) => !NEW_COLUMNS.includes(item.key) || keys.includes(item.key))?.key;
    if (before && after && keys.includes(before) && keys.includes(after)) keys.splice(keys.indexOf(before) + 1, 0, column.key);
    else keys.push(column.key);
  });
  // Свой набор колонок человек собрал до «Что решить» и «Готовности к запуску»: они в нём скрыты, лист остаётся прежним.
  const added = autoFit ? [] : NEW_COLUMNS.filter((key) => !order.includes(key));
  return {
    order: ["project", ...keys],
    hidden: [...new Set([...hidden.filter(known), ...added])].filter((key) => key !== "project"), autoFit,
  };
}
const readCollapsed = () => readStored<string[]>(COLLAPSED_KEY, (saved) => Array.isArray(saved) ? saved.filter((item): item is string => typeof item === "string") : null) ?? [];
const readScale = () => readStored<SheetScale>(SCALE_KEY, (saved) => saved === "week" ? "week" : null) ?? "day";

function isCoarse() {
  try {
    return window.matchMedia?.("(pointer: coarse)").matches ?? false;
  } catch {
    return false;
  }
}

/** Подсказка к шапке: полное название колонки и, где нужно, что она значит. */
export function columnTitle(column: Pick<Column, "name" | "hint">) {
  return column.hint ? `${column.name} — ${column.hint}` : column.name;
}

/** Показанные колонки, их ширины и отступы слева для закрепления. */
interface Layout { columns: Column[]; widths: number[]; lefts: number[]; width: number; hidden: Set<ColumnKey>; under: boolean; frozenCount: number; frozenWidth: number }

/** Всегда закреплены: по ним строку узнают при любой прокрутке. */
const CORE_FROZEN: ColumnKey[] = ["project", "customer", "status", "blocker"];
/** Остальные закреплённые колонки занимают не больше этой доли ширины листа — иначе календарь уезжает за них. */
export const FROZEN_SHARE = 0.55;
/** Меньше стольких дней календаря рядом с закреплённой частью не оставляем: иначе закреплён один «Проект». */
export const MIN_CALENDAR_DAYS = 7;

/** Закреплена ли колонка с индексом `index`: нет — она прокручивается вместе с календарём. */
function isFrozen(layout: Pick<Layout, "frozenCount">, index: number) {
  return index < layout.frozenCount;
}

/** Показанные колонки по порядку; закрепляется начало ряда: «Проект», «Заказчик», «Статус», «Блокер» и подряд идущие колонки,
 *  пока они помещаются в долю `FROZEN_SHARE` листа шириной `available` (0 — ширина неизвестна, закреплены все). Остальные
 *  идут перед календарём и прокручиваются с ним: сохранённый выбор «все колонки» не закрывает календарь на малом экране. */
export function sheetLayout(hidden: ColumnKey[], order: ColumnKey[], coarse: boolean, statusWidth: number, available = 0, dayWidth = 0, minUnits: number = MIN_VISIBLE_REASON.day, under = false): Layout {
  const columns = order.map((key) => COLUMNS.find((column) => column.key === key)!).filter((column) => !hidden.includes(column.key));
  const lefts: number[] = [];
  const widths: number[] = [];
  let width = 0;
  for (const column of columns) {
    lefts.push(width);
    widths.push(columnWidth(column, coarse, statusWidth, available, under));
    width += widths[widths.length - 1];
  }
  let frozenCount = columns.length;
  // Все колонки и `minUnits` дней (недель) календаря помещаются рядом — закреплены все, ни одна не уезжает под соседей (P7).
  if (available > 0 && !(dayWidth > 0 && width + minUnits * dayWidth <= available)) {
    const limit = available * FROZEN_SHARE;
    let fit = 0;
    while (fit < columns.length && lefts[fit] + widths[fit] <= limit) fit += 1;
    const core = columns.reduce((last, column, index) => CORE_FROZEN.includes(column.key) ? index + 1 : last, 0);
    frozenCount = Math.max(fit, core);
    // Лист так узок, что рядом с «Проектом», «Заказчиком» и «Статусом» не уместить и недели календаря: закреплён только «Проект».
    if (available - lefts[Math.min(frozenCount, columns.length) - 1] - widths[Math.min(frozenCount, columns.length) - 1] < MIN_CALENDAR_DAYS * (dayWidth || 16)) {
      frozenCount = Math.max(1, columns.findIndex((column) => column.key === "project") + 1);
    }
  }
  return { columns, widths, lefts, width, hidden: new Set(hidden), under, frozenCount, frozenWidth: frozenCount < columns.length ? lefts[frozenCount] : width };
}

/** Сколько не закреплённых колонок целиком или частично ушло под закреплённую часть при сдвиге листа `scrollLeft`. */
export function columnsOutOfView(layout: Pick<Layout, "columns" | "lefts" | "frozenCount" | "frozenWidth">, scrollLeft: number) {
  const edge = scrollLeft + layout.frozenWidth;
  let count = 0;
  for (let index = layout.frozenCount; index < layout.columns.length; index += 1) if (layout.lefts[index] < edge - 1) count += 1;
  return count;
}

/** Где стоят метки: в полосе над листом, от края закреплённой части, но целиком в видимой ширине листа. */
export function hintsLeft(frozenWidth: number, available: number) {
  const wanted = frozenWidth + 8;
  return available > 0 ? Math.max(8, Math.min(wanted, available - HINTS_WIDTH)) : wanted;
}
const HINTS_WIDTH = 190;

/** «1 колонка», «2 колонки», «5 колонок». */
export function columnsWord(count: number) {
  const last = count % 10;
  const word = count % 100 >= 11 && count % 100 <= 14 ? "колонок" : last === 1 ? "колонка" : last >= 2 && last <= 4 ? "колонки" : "колонок";
  return `${count} ${word}`;
}

/** Отметки да/нет, скрытые от глаз: знак «ТК» / «КБ» у этапа нужен, только когда нет ни колонки, ни «Готовности к запуску». */
const marksHidden = (hidden: ColumnKey[]): HiddenMarks => ({ tc: hidden.includes("tc_ready") && hidden.includes("launch"), kit: hidden.includes("kit_picked") && hidden.includes("launch") });
/** Чип блокера возвращается к этапу, когда скрыты и «Блокер», и «Что решить». */
const blockerInStatus = (hidden: ColumnKey[]) => hidden.includes("blocker") && hidden.includes("reason");

type Editing = { project: string; field: string } & PopoverPlace;
interface PopoverPlace { top?: number; bottom?: number; left: number; maxHeight: number }

/** Окошки правки: ширина и обычная высота — по ней выбирается сторона, а не размер. */
const POP_SIZE: Record<string, [number, number]> = { launch: [490, LAUNCH_POP_HEIGHT], blocker: [290, 260] };
/** Место окна правки: под ячейкой, над ней или сбоку — но не на ней: второй щелчок по тому же месту не должен попасть в кнопку,
 *  которая пишет. Настоящая высота заранее неизвестна (причина блокера — до 5000 знаков, кнопки на планшете выше), поэтому
 *  `maxHeight` — всегда: всё свободное место с этой стороны, дальше — прокрутка внутри, а кнопки прилипают к низу. */
export function popoverPlace(rect: Pick<DOMRect, "top" | "bottom" | "left" | "right">, field: string, view = { width: window.innerWidth, height: window.innerHeight }): PopoverPlace {
  const [wanted, height] = POP_SIZE[field] ?? [290, isFlag(field) ? FLAG_POP_HEIGHT : 260];
  const width = Math.min(wanted, view.width - 16);
  const left = Math.max(8, Math.min(rect.left, view.width - width - 8));
  const below = view.height - rect.bottom - 10;
  const above = rect.top - 10;
  const under = { top: rect.bottom + 2, left, maxHeight: below };
  const over = { bottom: view.height - rect.top + 2, left, maxHeight: above };
  if (below >= height) return under;
  if (above >= height) return over;
  const top = Math.max(8, Math.min(rect.top, view.height - height - 8));
  const aside = { top, maxHeight: view.height - top - 8 };
  if (view.width - rect.right - 12 >= width) return { ...aside, left: rect.right + 4 };
  if (rect.left - 12 >= width) return { ...aside, left: rect.left - width - 4 };
  return below >= above ? under : over;
}

export function PlanLoadSheet(props: PlanLoadSheetProps) {
  return <PersonalPlanLoadSheet key={props.userId} {...props} />;
}

/** Сколько лист ждёт сохранённые колонки человека, если в этом браузере их копии нет, мс. */
export const SAVED_COLUMNS_WAIT = 500;
type ColumnsAnswer = Awaited<ReturnType<typeof loadPersonalViews>>;
/** Ответы, уже полученные на этой странице: `loadPersonalViews` держит один запрос на человека. */
const columnAnswers = new WeakMap<Promise<ColumnsAnswer>, ColumnsAnswer>();

/** Читает сохранённые колонки и запоминает ответ. Экран зовёт при открытии, вместе с планом: к показу листа ответ обычно
 *  уже есть, и лист не ждёт второй запрос после первого. */
export function readSavedColumns(userId: string) {
  const read = loadPersonalViews(userId);
  void read.then((views) => { columnAnswers.set(read, views); });
  return read;
}

/** Колонки человека: копия этого браузера — сразу; копии нет — лист ждёт ответ сервера, чтобы заголовки не сменились на
 *  глазах («Что решить» → «Блокер»). Ответа нет дольше `SAVED_COLUMNS_WAIT` или отказ — набор по умолчанию, поздний набор
 *  встаёт, когда придёт. */
function PersonalPlanLoadSheet(props: PlanLoadSheetProps) {
  const { userId } = props;
  const [columns, setColumns] = useState<PersonalColumns | null>(() => readStored(columnsKey(userId), readColumns));
  const columnEdits = useRef(0);

  // Before paint: a read already answered on this page (another tab, the way back) shows the sheet without a skeleton frame.
  useLayoutEffect(() => {
    let alive = true;
    const apply = (views: ColumnsAnswer) => {
      // A late read must not replace a choice already made here, or the next person's screen.
      const restored = columnEdits.current || !views ? null : readColumns(views[PERSONAL_VIEW]);
      setColumns((current) => restored ?? current ?? defaultColumns());
      if (restored) writeStored(columnsKey(userId), restored);
    };
    const read = readSavedColumns(userId);
    const answered = columnAnswers.get(read);
    if (answered !== undefined) {
      apply(answered);
      return;
    }
    const limit = setTimeout(() => setColumns((current) => current ?? defaultColumns()), SAVED_COLUMNS_WAIT);
    read.then((views) => {
      if (!alive) return;
      clearTimeout(limit);
      apply(views);
    });
    return () => { alive = false; clearTimeout(limit); };
  }, [userId]);

  function choose(next: PersonalColumns) {
    columnEdits.current += 1;
    setColumns(next);
    writeStored(columnsKey(userId), next);
    savePersonalView(PERSONAL_VIEW, next, undefined, userId);
  }

  return columns ? <LoadSheet {...props} columns={columns} choose={choose} /> : <LoadSkeleton rows={6} />;
}

interface PlanLoadSheetProps {
  userId: string;
  rows: ProductionPlanRow[];
  from: string;
  to: string;
  today: string;
  holidays: string[];
  /** Этапы проекта по порядку — из плана (`stages`); по ним строятся группы листа. */
  stages: string[];
  suppliedValues: string[];
  arrivalValues: string[];
  canEdit: boolean;
  /** Отмена проекта и возврат в работу — право «Проекты: правка» (меню статуса без «Закрыть проект»). По умолчанию есть. */
  canCloseProjects?: boolean;
  busy: boolean;
  /** Ячейки, записанные, но не перечитанные (`writtenKeys`): помечены «не перечитано». */
  unread?: ReadonlySet<string>;
  /** Статус проекта сменили в меню ячейки «Статус» — перечитать план; `write` — что именно записано. */
  onStatusChanged: (project: string, write?: SheetWrite) => void;
  /** Меню статуса начинает запись: возвращает «запись кончилась». Пока она идёт, другие записи не отправляются. */
  onStatusWriting?: () => () => void;
  /** `inline` — запись из окна правки: ошибка не уходит плашкой наверх страницы, а отказом обещания — окно её покажет
   *  и останется открытым. */
  onMark: (mark: SheetMark, inline?: boolean) => Promise<void>;
  /** `deadline` null — убрать дедлайн журнала. `inline` — как у `onMark`. */
  onDeadline: (project: string, deadline: string | null, inline?: boolean) => Promise<void>;
  onOpenProject?: (row: ProductionPlanRow) => void;
  onOpenJournal: (row: ProductionPlanRow) => void;
  /** Отбор полосы над листом: показать только эти проекты и причину с действием в строке. */
  picked?: ExceptionKind | null;
  /** Отбору нужен прогноз, а его ещё нет: что показать вместо строк (ожидание или отказ), но не «проектов нет». */
  waiting?: ReactNode;
  /** Прогноз загрузки по проектам и его горизонт — причина «не успевает». */
  forecast?: Forecast;
  horizon?: string;
  /** Открыть часы проекта во вкладке «Загрузка». */
  onShowHours?: (project: string) => void;
  /** Поиск листа, если его держит экран (переживает переход между вкладками). */
  search?: string;
  onSearch?: (query: string) => void;
}
const NO_FORECAST: Forecast = new Map();

function LoadSheet({ columns, choose, rows, from, to, today, holidays, stages, suppliedValues, arrivalValues, canEdit, canCloseProjects = true, busy, unread, onStatusChanged, onStatusWriting, onMark, onDeadline, onOpenProject, onOpenJournal, picked = null, waiting, forecast = NO_FORECAST, horizon = "", onShowHours, search, onSearch }: PlanLoadSheetProps & { columns: PersonalColumns; choose: (next: PersonalColumns) => void }) {
  const [ownQuery, setOwnQuery] = useState("");
  const query = search ?? ownQuery;
  const setQuery = onSearch ?? setOwnQuery;
  const [showClosed, setShowClosed] = useState(false);
  const [showShipped, setShowShipped] = useState(false);
  const [collapsed, setCollapsed] = useState<string[]>(readCollapsed);
  const [editing, setEditing] = useState<Editing | null>(null);
  const editingRef = useRef(editing);
  editingRef.current = editing;
  const [scale, setScale] = useState<SheetScale>(readScale);
  const [space, setSpace] = useState({ available: 0, day: 0 });
  const [coarse] = useState(isCoarse);
  const wrapRef = useRef<HTMLDivElement>(null);
  const days = useMemo(() => sheetDays(from, to, holidays), [from, to, holidays]);
  const weeks = useMemo(() => sheetWeeks(days), [days]);
  const months = useMemo(() => sheetMonths(scale === "week" ? weeks : days), [scale, weeks, days]);
  const lastStage = stages[stages.length - 1];
  const chosen = useMemo(() => waiting ? [] : picked ? rows.filter((item) => isOpenRow(item, lastStage) && matchesException(item, picked, today, forecast)) : rows, [rows, picked, today, forecast, lastStage, waiting]);
  const groups = useMemo(() => groupSheetRows(chosen, stages, query), [chosen, stages, query]);
  // «Статус» — по самому длинному этапу; скрытый вручную «Блокер» возвращает свой чип в «Статус». «По ширине экрана»
  // скрывает реже нужные колонки, пока календарь не покажет пять недель (на планшете — четыре).
  const minVisible = scale === "week" ? MIN_VISIBLE_WEEKS : coarse ? MIN_VISIBLE_DAYS_TOUCH : MIN_VISIBLE_DAYS;
  // Скрытая колонка отметки ТК / КБ даёт знак рядом с этапом, если отметка требует внимания: «Статус» шире на него, и
  // «По ширине экрана» пересчитывается ещё раз с этой шириной (как было до PP-16 с чипами отметок).
  const widthFor = (keys: ColumnKey[]) => statusColumnWidth(rows, blockerInStatus(keys), marksHidden(keys));
  const statusBare = statusColumnWidth(rows);
  const auto = (width: number) => autoHiddenColumns(space.available, space.day, coarse, width, minVisible, Boolean(picked));
  // С отбором «Что решить» видна и в своём наборе колонок: ради неё отбор и нажимают.
  // Что человек увидел бы без отбора: от этого набора считается правка в «Колонках», чтобы отбор не записал «Что решить» навсегда.
  const unpicked = columns.autoFit ? autoHiddenColumns(space.available, space.day, coarse, statusBare, minVisible) : columns.hidden;
  let hidden = columns.autoFit ? auto(statusBare) : picked ? columns.hidden.filter((key) => key !== "reason") : columns.hidden;
  let statusWidth = widthFor(hidden);
  if (columns.autoFit && statusWidth !== statusBare) {
    hidden = auto(statusWidth);
    statusWidth = widthFor(hidden);
  }
  const customers = useMemo(() => sheetCustomers(rows.map((row) => row.customer ?? "")), [rows]);
  const signsShown = rows.some((row) => statusMarks(row, marksHidden(hidden)).length > 0);
  // Свой набор колонок не меняем: «Заказчик» под номером — только «По ширине экрана».
  const under = columns.autoFit && hidden.includes("customer");
  const minUnits = (picked ? MIN_VISIBLE_PICKED : MIN_VISIBLE_REASON)[scale];
  // Отбор на листе, где колонки и две недели календаря рядом не помещаются (планшет, телефон): причина и действие — сразу за
  // номером, и лист открыт с начала. Иначе «Что решить» ушла бы под закреплённые колонки.
  const tight = Boolean(picked) && space.available > 0
    && COLUMNS.reduce((sum, column) => sum + (hidden.includes(column.key) ? 0 : columnWidth(column, coarse, statusWidth, space.available, under)), 0) + minUnits * space.day > space.available;
  const order = useMemo<ColumnKey[]>(() => tight ? ["project", "reason", ...columns.order.filter((key) => key !== "project" && key !== "reason")] : columns.order, [columns.order, tight]);
  const layout = useMemo(() => sheetLayout(hidden, order, coarse, statusWidth, space.available, space.day, minUnits, under), [hidden.join(","), order, coarse, statusWidth, space.available, space.day, minUnits, under]); // eslint-disable-line react-hooks/exhaustive-deps
  const units = scale === "week" ? weeks.length : days.length;

  // Ширина листа решает, какие колонки скрыть по умолчанию; меряем до отрисовки, чтобы не мигало.
  useLayoutEffect(() => {
    const wrap = wrapRef.current;
    if (!wrap) return;
    const measure = () => {
      const day = wrap.querySelector<HTMLElement>("th.zg-day-head")?.getBoundingClientRect().width ?? 0;
      setSpace((current) => current.available === wrap.clientWidth && current.day === day ? current : { available: wrap.clientWidth, day });
    };
    measure();
    if (typeof ResizeObserver === "undefined") return;
    const observer = new ResizeObserver(measure);
    observer.observe(wrap);
    return () => observer.disconnect();
  }, [scale]);

  // Сдвиг листа, при котором сегодня — третья колонка справа от закреплённых (неделя — вторая). Не закреплённые
  // колонки лежат между закреплёнными и календарём: сдвиг начинается после них.
  function todayScroll() {
    const width = wrapRef.current?.querySelector<HTMLElement>("th.zg-day-head")?.getBoundingClientRect().width ?? 0;
    return layout.width - layout.frozenWidth + (scale === "week"
      ? todayScrollLeft(weeks.map((week) => ({ iso: week.days.some((day) => day.iso === today) ? today : week.iso })), today, width, 1)
      : todayScrollLeft(days, today, width));
  }

  // Что скрыто за краем закреплённой части: колонки слева и календарь справа — метки у края напоминают, что они есть.
  const [hints, setHints] = useState({ columns: 0, calendar: false });
  const layoutRef = useRef(layout);
  layoutRef.current = layout;
  function measureHints() {
    const wrap = wrapRef.current;
    if (!wrap) return;
    const now = layoutRef.current;
    const columns = columnsOutOfView(now, wrap.scrollLeft);
    const calendar = now.frozenCount < now.columns.length && now.width + 24 > wrap.scrollLeft + wrap.clientWidth;
    setHints((current) => current.columns === columns && current.calendar === calendar ? current : { columns, calendar });
  }

  // При открытии календарь стоит на сегодня: оно третьей колонкой справа от закреплённых (неделя — второй).
  useLayoutEffect(() => {
    const wrap = wrapRef.current;
    if (!wrap) return;
    // С отбором на узком листе первым видно причину, а не сегодняшний день: календарь — по метке «календарь ›».
    wrap.scrollLeft = tight ? 0 : todayScroll();
    measureHints();
  }, [from, to, today, scale, space.available > 0, picked, tight]); // eslint-disable-line react-hooks/exhaustive-deps
  useLayoutEffect(measureHints, [layout, units]); // eslint-disable-line react-hooks/exhaustive-deps // eslint-disable-line react-hooks/exhaustive-deps

  // Ячейка, открывшая окно правки: закрыли окно (Esc, ✕, щелчок мимо, запись) — фокус возвращается на неё, а не на страницу.
  const opener = useRef<HTMLElement | null>(null);
  // Фокус ставится после отрисовки: после записи строка могла переехать в другую группу, и прежний узел уходит из DOM.
  const refocus = useRef<{ project: string; field: string; from: HTMLElement | null } | null>(null);
  // Набранное в окне правки не пропадает молча: Esc, ✕ и щелчок мимо с изменениями сначала спрашивают.
  const dirty = useRef(false);
  const [asking, setAsking] = useState(false);
  function closeEditor() {
    dirty.current = false;
    setAsking(false);
    const now = editingRef.current;
    refocus.current = now && { project: now.project, field: now.field === "blocker" ? "reason" : now.field, from: opener.current };
    opener.current = null;
    setEditing(null);
  }
  useLayoutEffect(() => {
    const target = refocus.current;
    const menu = target?.field === "status";
    // После меню статуса ждём конца перечитывания: до этого на месте его кнопки стоит чип.
    if (editing || !target || (menu && busy)) return;
    refocus.current = null;
    // Человек уже ушёл в другое место — фокус у него не отбираем.
    if (menu && document.activeElement && document.activeElement !== document.body) return;
    // Кнопка, открывшая окно, на месте — фокус на неё («Перенести срок»), иначе на ячейку этого поля.
    const kept = target.from?.isConnected && target.from.closest<HTMLElement>("tr")?.dataset.project === target.project ? target.from : null;
    const cell = kept ?? sheetCell(wrapRef.current, target.project, target.field);
    // Неперечитанный «Статус» кнопки не имеет — фокус берёт сама ячейка.
    if (cell?.tagName === "TD" && !cell.hasAttribute("tabindex")) cell.tabIndex = -1;
    cell?.focus({ preventScroll: true });
    if (cell && cell !== target.from) cell.scrollIntoView?.({ block: "nearest", inline: "nearest" });
  }, [editing, busy]);
  function statusChanged(project: string, write?: SheetWrite) {
    refocus.current = { project, field: "status", from: null };
    onStatusChanged(project, write);
  }
  const popRef = useRef<HTMLDivElement>(null);
  // «Готовность к запуску» остаётся открытой после отметки: высота окна замирает, чтобы строка с ответом или отказом не
  // сдвинула кнопки под указателем (окно над ячейкой растёт вверх).
  useLayoutEffect(() => {
    const pop = popRef.current;
    if (editing?.field === "launch" && pop && pop.offsetHeight > 0) pop.style.height = `${pop.offsetHeight}px`;
  }, [editing?.project, editing?.field]);
  /** «Вернуться» в вопросе о несохранённом: фокус — в поле окна, каретка в конце набранного. */
  function returnToEditor() {
    setAsking(false);
    const field = popRef.current?.querySelector<HTMLInputElement | HTMLTextAreaElement>("textarea, input:not([type=checkbox])");
    if (!field) return;
    field.focus();
    if (field.type !== "date") field.setSelectionRange(field.value.length, field.value.length);
  }
  function leaveEditor() {
    if (!dirty.current) { closeEditor(); return; }
    setAsking((value) => !value);
  }
  const closeRef = useRef(leaveEditor);
  closeRef.current = leaveEditor;

  useEffect(() => {
    if (!editing) return;
    const keys = (event: KeyboardEvent) => {
      if (event.key === "Escape") closeRef.current();
      if (event.key !== "Tab") return;
      // Tab и Shift+Tab ходят по кругу внутри окна: под затемнением — живые кнопки («Зафиксировать»), Enter их нажал бы.
      const pop = popRef.current;
      const items = [...(pop?.querySelectorAll<HTMLElement>("button:not(:disabled), input:not(:disabled), textarea:not(:disabled), select:not(:disabled), a[href]") ?? [])];
      if (!items.length) return;
      const edge = event.shiftKey ? items[0] : items[items.length - 1];
      if (pop!.contains(document.activeElement) && document.activeElement !== edge) return;
      event.preventDefault();
      (event.shiftKey ? items[items.length - 1] : items[0]).focus();
    };
    window.addEventListener("keydown", keys);
    return () => window.removeEventListener("keydown", keys);
  }, [editing]);

  /** Открыть окно правки у ячейки `cell` (щелчком или с клавиатуры); окно запоминает её, чтобы вернуть фокус. */
  function open(cell: HTMLElement, project: string, field: string) {
    if (!canEdit) return;
    opener.current = cell;
    dirty.current = false;
    setAsking(false);
    setEditing({ project, field, ...popoverPlace(cell.getBoundingClientRect(), field) });
  }

  /** Действие причины строки: срок и блокер — своим окном у нажатой кнопки (колонки «Дедлайн» и «Статус» могут быть скрыты),
   *  часы — вкладкой «Загрузка». */
  function solve(button: HTMLElement, project: string, action: IssueAction) {
    if (action === "hours") onShowHours?.(project);
    else open(button, project, action === "status" ? "blocker" : "deadline");
  }

  /** Снять блокер из окна: та же запись и то же перечитывание, что у меню «Статус». */
  async function unblock(project: string, text: string) {
    const action: ProjectStatusAction = { action: "unblock", text };
    await saveFromEditor(async () => {
      const release = onStatusWriting?.();
      try { await planStatusApi.setStatus(project, action); } finally { release?.(); }
      onStatusChanged(project, statusWrite(project, action));
    });
  }

  async function mark(project: string, field: string, value: string, text = "") {
    setEditing(null);
    await onMark({ project, field, value, text });
  }

  /** Запись из окна правки: окно закрывается только после успеха; отказ сервера окно показывает у себя. */
  // Ссылка, а не `busy`: второе нажатие в том же такте видит старое состояние, ссылка — уже занятую запись.
  const saving = useRef(false);
  async function saveFromEditor(write: () => Promise<void>) {
    if (busy || saving.current) throw new Error(BUSY_TEXT);
    saving.current = true;
    const mine = editingRef.current;
    try { await write(); } finally { saving.current = false; }
    // Пока шла запись, окно закрыли или открыли другое — ответ его не трогает.
    if (editingRef.current !== mine) return;
    closeEditor();
  }

  function moveColumn(key: ColumnKey, target: ColumnKey) {
    if (key === "project" || target === "project" || key === target) return;
    const order = [...columns.order];
    const from = order.indexOf(key);
    const to = order.indexOf(target);
    order.splice(from, 1);
    order.splice(to, 0, key);
    choose({ ...columns, order });
  }

  function pickScale(next: SheetScale) {
    setScale(next);
    writeStored(SCALE_KEY, next === "week" ? next : null);
  }

  const closedCount = groups.find((group) => group.closed)?.rows.length ?? 0;
  // Отгруженные не мозолят глаза (владелец 12.10): группа последнего этапа скрыта, пока не включён переключатель.
  const shippedCount = groups.find((group) => !group.closed && group.key === lastStage)?.rows.length ?? 0;
  const visible = groups.filter((group) => group.closed ? showClosed : (group.key !== lastStage || showShipped));
  const shown = visible.reduce((count, group) => count + group.rows.length, 0);

  function pickShipped(on: boolean) {
    setShowShipped(on);
    // Показанная группа отгруженных открывается свёрнутой.
    if (on && lastStage && !collapsed.includes(lastStage)) {
      const next = [...collapsed, lastStage];
      setCollapsed(next);
      writeStored(COLLAPSED_KEY, next);
    }
  }

  function toggleGroup(key: string) {
    const next = collapsed.includes(key) ? collapsed.filter((item) => item !== key) : [...collapsed, key];
    setCollapsed(next);
    writeStored(COLLAPSED_KEY, next.length ? next : null);
  }
  const row = editing ? rows.find((item) => item.project === editing.project) : undefined;
  const span = layout.columns.length + units;

  return <div className="zg">
    <div className="zg-toolbar">
      <input aria-label="Поиск проекта" placeholder="№ проекта или заказчик…" value={query} onChange={(event) => setQuery(event.target.value)} />
      {shippedCount > 0 && <label className="zg-toggle"><input type="checkbox" checked={showShipped} onChange={(event) => pickShipped(event.target.checked)} />Показать отгруженные · {shippedCount}</label>}
      {closedCount > 0 && <label className="zg-toggle"><input type="checkbox" checked={showClosed} onChange={(event) => setShowClosed(event.target.checked)} />Закрытые проекты · {closedCount}</label>}
      <div className="zg-scale" role="group" aria-label="Масштаб календаря">
        <button type="button" className={scale === "day" ? "on" : undefined} aria-pressed={scale === "day"} onClick={() => pickScale("day")}>Дни</button>
        <button type="button" className={scale === "week" ? "on" : undefined} aria-pressed={scale === "week"} onClick={() => pickScale("week")}>Недели</button>
      </div>
      <b className="zg-period" title={`Период листа ${formatDate(from)} – ${formatDate(to)}, сегодня ${WEEKDAYS[weekdayOf(today)]} ${formatDate(today)}`}>{periodWords(from, to)}</b>
      <SheetLegend>
        <span role="listitem" title="Плановые работы по проекту; цвет полосы — цвет проекта, как полоска у №. Без плановых работ проект не окрашен"><i className="zg-key-bar" />работы, цвет — проект</span>
        <span role="listitem" title="Плановые работы позже дедлайна проекта"><i className="zg-key-bar zg-key-late" />работы позже срока</span>
        <span role="listitem" title="Срок: тонкая серая линия от сегодня (или первого рабочего дня) до дедлайна; просрочка — красная, от дедлайна до сегодня"><i className="zg-key-span" />срок до дедлайна</span>
        <span role="listitem" title="Количество запуска в штуках — на первом рабочем дне полосы"><i className="zg-key-qty">12</i>запуск, шт</span>
        <span role="listitem" title="День прихода комплектующих"><i className="zg-key-arrival" />приход</span>
        <span role="listitem" title="Дедлайн проекта — красная черта в конце дня"><i className="zg-key-deadline" />дедлайн</span>
        <span role="listitem" title="Работа проекта, плановый срок которой прошёл: метка на сегодняшнем дне"><i className="zg-key-overdue">!</i>просрочено</span>
        {scale === "day" && <span role="listitem" title="Выходной или праздник цеха"><i className="zg-key-off" />выходной</span>}
        <span role="listitem" title={scale === "day" ? "Сегодняшний день" : "Текущая неделя"}><i className="zg-key-today" />{scale === "day" ? "сегодня" : "эта неделя"}</span>
        {!blockerInStatus([...layout.hidden]) && <span role="listitem" title="Блокер: ■ — СТОП, ? — ОЖИД ИНФ (ждём информацию), К — ОЖИД КОМПЛ (ждём комплектующие); причина — в подсказке к значку">
          <i className="zg-block zg-key-block" data-tone="danger">■</i><i className="zg-block zg-key-block" data-tone="warning">?</i><i className="zg-block zg-key-block" data-tone="warning">К</i>блокер</span>}
        {!layout.hidden.has("launch") && <span role="listitem" title={`«Готовность к запуску»: ${LAUNCH_FIELDS.map((field) => MARK_LABELS[field].toLowerCase()).join(", ")}`}>
          <i className="zg-mark zg-key-mark on">ТК</i><i className="zg-mark zg-key-mark">КБ</i>да / нет</span>}
        {!layout.hidden.has("launch") && LAUNCH_SIGNS.map(([field, label]) => <span key={field} role="listitem"><i className="zg-mark zg-key-mark zg-key-launch">{label}</i>{MARK_LABELS[field]}</span>)}
        {signsShown && <span role="listitem" title="Колонки «Техкарта выдана» / «Комплект набран» скрыты: знак у этапа — отметка «нет» (серый) или поставленная вручную (уголок); подробности — в подсказке к знаку">
          <i className="zg-mark zg-key-mark">ТК</i><i className="zg-mark zg-key-mark">КБ</i>нет или вручную</span>}
        <span role="listitem" title="Значение поставлено вручную поверх расчёта ERP"><i className="zg-key-manual" />вручную</span>
        {layout.hidden.has("comment") && <span role="listitem" title="У проекта есть комментарий — текст в подсказке к №"><i className="zg-key-note" />комментарий</span>}
      </SheetLegend>
      <ColumnChooserMenu keys={columns.order} hidden={hidden} requiredKey="project" fixedKey="project"
        titleOf={(key) => {
          const name = COLUMNS.find((column) => column.key === key)!.name;
          const at = layout.columns.findIndex((column) => column.key === key);
          if (key === "blocker" && !layout.hidden.has("reason") && at < 0) return `${name} · в «Что решить»`;
          if (at >= 0 && !isFrozen(layout, at)) return `${name} · не закреплена`;
          if (key === "customer" && layout.under) return `${name} · под номером проекта`;
          if (at < 0 && LAUNCH_FIELDS.includes(key as ProductionPlanSheetField) && !layout.hidden.has("launch")) return `${name} · знак «${LAUNCH_SIGNS.find(([field]) => field === key)![1]}»`;
          return key === "kit_checked" || key === "test_sb" ? `${name} · ручная отметка`
            : key === "blocker" && at < 0 ? `${name} · чип в статусе` : name;
        }}
        onToggle={(key, shown) => choose({ ...columns, autoFit: false, hidden: shown ? unpicked.filter((item) => item !== key) : [...unpicked.filter((item) => item !== key), key] })}
        onMove={(key, step) => { const target = columns.order[columns.order.indexOf(key) + step]; if (target) moveColumn(key, target); }}
        onDrop={moveColumn} onReset={() => choose(defaultColumns())} resetLabel="По ширине экрана" />
    </div>
    <div className="zg-wrap-box">
    {shown > 0 && layout.frozenCount < layout.columns.length && <div className="zg-hints-row"><div className="zg-hints" style={{ left: hintsLeft(layout.frozenWidth, space.available) }}>
      {hints.columns > 0 && <button type="button" className="zg-hint" title={`Левее скрыто: ${columnsWord(hints.columns)} листа — нажмите, чтобы показать`}
        onClick={() => { if (wrapRef.current) wrapRef.current.scrollLeft = 0; }}>‹ {columnsWord(hints.columns)}</button>}
      {hints.calendar && <button type="button" className="zg-hint" title="Календарь правее — нажмите, чтобы вернуть сегодняшний день"
        onClick={() => { if (wrapRef.current) wrapRef.current.scrollLeft = todayScroll(); }}>календарь ›</button>}
    </div></div>}
    <div ref={wrapRef} onScroll={measureHints} className={`zg-wrap${shown ? "" : " zg-wrap-empty"}`}>
      <table className={`zg-table${scale === "week" ? " zg-weeks" : ""}`} aria-label="Загрузка цеха по проектам"
        style={{ width: `calc(${layout.width}px + ${units} * var(${scale === "week" ? "--zg-week" : "--zg-day"}))`, "--zg-frozen": `${layout.frozenWidth}px` } as CSSProperties}>
        <colgroup>
          {layout.columns.map((column, index) => <col key={column.key} style={{ width: layout.widths[index] }} />)}
          {scale === "week"
            ? weeks.map((week) => <col key={week.iso} className="zg-week-col" />)
            : days.map((day) => <col key={day.iso} className="zg-day-col" />)}
        </colgroup>
        <thead>
          <tr className="zg-head-months">
            {layout.columns.map((column, index) => <th key={column.key} rowSpan={2} title={columnTitle(column)}
              {...frozen(layout, index, `zg-col-head${column.left ? " zg-left" : ""}`)}>{column.key === "project" && layout.under ? "Проект, заказчик" : column.label}</th>)}
            {months.map((month, index) => <th key={month.key} colSpan={month.span} className={`zg-month-head${index ? " zg-month" : ""}`}><span>{month.label}</span></th>)}
          </tr>
          <tr className="zg-head-days">
            {scale === "week"
              ? weeks.map((week, index) => {
                const current = week.days.some((day) => day.iso === today);
                return <th key={week.iso} className={["zg-day-head zg-week-head", current && "zg-today", weekMonthStart(weeks, index) && "zg-month"].filter(Boolean).join(" ")}
                  title={`Неделя ${formatDate(week.from)} – ${formatDate(week.to)}${current ? " · текущая" : ""}`}>
                  <b>{formatDayMonth(week.from)}</b><span>–{formatDayMonth(week.to)}</span></th>;
              })
              : days.map((day) => <th key={day.iso} className={dayClass(day, today, "zg-day-head")}
                title={`${day.weekday} ${formatDate(day.iso)}${day.iso === today ? " · сегодня" : day.off ? " · выходной" : ""}`}><b>{day.day}</b><span>{day.weekday}</span></th>)}
          </tr>
        </thead>
        <tbody>
          {visible.map((group) => <SheetGroupRows key={group.key} group={group} showSpan={!group.closed && group.key !== lastStage}
            folded={!picked && collapsed.includes(group.key)} onToggle={() => toggleGroup(group.key)}
            layout={layout} days={days} weeks={scale === "week" ? weeks : null} units={units} today={today} canEdit={canEdit} canClose={canCloseProjects} busy={busy} suppliedValues={suppliedValues} onStatusChanged={statusChanged} onStatusWriting={onStatusWriting}
            open={open} mark={mark} onOpenProject={onOpenProject} onOpenJournal={onOpenJournal} customers={customers} unread={unread} picked={picked} forecast={forecast} horizon={horizon} solve={solve} hours={Boolean(onShowHours)} />)}
          {!shown && <tr className="zg-empty-row"><td colSpan={span} className="zg-empty">
            {waiting ? <div className="zg-empty-wait">{waiting}</div> : <span className="zg-empty-text">{query ? "Под этот поиск проектов нет." : picked ? "По этому отбору проектов нет." : "Проектов в плане нет — заведите проект в «Проектах»."}</span>}
          </td></tr>}
        </tbody>
      </table>
    </div>
    </div>
    {editing && row && <>
      <div className="zg-scrim" onClick={leaveEditor} />
      <div ref={popRef} className={`zg-pop${editing.field === "launch" ? " zg-pop-launch" : ""}`} role="dialog" aria-modal="true" aria-label={`Правка: ${editing.project}`} style={{ top: editing.top, bottom: editing.bottom, left: editing.left, maxHeight: editing.maxHeight }}>
        <SheetEditor key={`${editing.project}:${editing.field}`} row={row} field={editing.field} busy={busy} today={today} arrivalValues={arrivalValues}
          save={(field, value, text = "") => saveFromEditor(() => onMark({ project: row.project, field, value, text }, true))}
          saveDeadline={(value) => saveFromEditor(() => onDeadline(row.project, value, true))}
          removeDeadline={async () => {
            if (busy || saving.current) throw new Error(BUSY_TEXT);
            saving.current = true;
            try { await onDeadline(row.project, null, true); } finally { saving.current = false; }
          }}
          saveKeep={async (field, value) => {
            if (busy || saving.current) throw new Error(BUSY_TEXT);
            saving.current = true;
            try { await onMark({ project: row.project, field, value, text: "" }, true); } finally { saving.current = false; }
          }}
          unblock={(text) => unblock(row.project, text)}
          dirty={dirty} close={leaveEditor} />
        {asking && <div className="zg-pop-ask" role="alert">
          <span>{UNSAVED_QUESTION}</span>
          <span className="zg-pop-acts">
            <button type="button" className="secondary small" autoFocus onClick={returnToEditor}>Вернуться</button>
            <button type="button" className="danger small" onClick={closeEditor}>Закрыть без сохранения</button>
          </span>
        </div>}
      </div>
    </>}
  </div>;
}

/** Ячейка проекта и колонки (или дня) там, где она стоит сейчас; у отметки — её кнопка. */
function sheetCell(wrap: HTMLElement | null, project: string, field: string): HTMLElement | null {
  const line = Array.from(wrap?.querySelectorAll<HTMLElement>("tr[data-project]") ?? []).find((item) => item.dataset.project === project);
  const cell = line?.querySelector<HTMLElement>(field.startsWith("day:") ? `td[data-day="${field.slice(4)}"]` : `td.zg-col-${field}`);
  return cell?.querySelector<HTMLElement>("button.zg-flag, button.proj-status-btn") ?? cell ?? null;
}

/** Неделя открывает новый месяц строки месяцев (месяц недели — по её первому дню в листе). */
function weekMonthStart(weeks: SheetWeek[], index: number) {
  return index > 0 && weeks[index - 1].iso.slice(0, 7) !== weeks[index].iso.slice(0, 7);
}

function frozen(layout: Layout, index: number, extra = ""): { className: string; style?: CSSProperties } {
  // Колонка, которой не хватило места слева, едет с календарём: без sticky и без отступа.
  if (!isFrozen(layout, index)) return { className: ["zg-scroll", extra].filter(Boolean).join(" ") };
  const classes = ["zg-freeze", extra];
  if (index === layout.frozenCount - 1) classes.push("zg-edge");
  return { className: classes.filter(Boolean).join(" "), style: { "--zg-left": `${layout.lefts[index]}px` } as CSSProperties };
}

function dayClass(day: SheetDay, today: string, base: string) {
  return [base, day.off && "zg-off", day.iso === today && "zg-today", day.monthStart && "zg-month"].filter(Boolean).join(" ");
}

/** Что нужно ячейке «Что решить»: отбор, прогноз и действие причины. */
interface ReasonProps {
  picked: ExceptionKind | null;
  forecast: Forecast;
  horizon: string;
  solve: (button: HTMLElement, project: string, action: IssueAction) => void;
  /** Есть куда открыть часы проекта (вкладка «Загрузка»). */
  hours: boolean;
}

function SheetGroupRows({ group, showSpan, folded, onToggle, layout, days, weeks, units, today, canEdit, canClose, busy, suppliedValues, onStatusChanged, onStatusWriting, open, mark, onOpenProject, onOpenJournal, customers, unread, ...reason }: ReasonProps & {
  onStatusWriting?: () => () => void;
  unread?: ReadonlySet<string>;
  /** Имя заказчика в ячейке по полному имени (`sheetCustomers`). */
  customers: Map<string, string>;
  group: SheetGroupData;
  /** Полоса плановых работ нужна только открытым проектам не на последнем этапе. */
  showSpan: boolean;
  folded: boolean;
  onToggle: () => void;
  layout: Layout;
  days: SheetDay[];
  weeks: SheetWeek[] | null;
  units: number;
  today: string;
  canEdit: boolean;
  canClose: boolean;
  busy: boolean;
  suppliedValues: string[];
  open: (cell: HTMLElement, project: string, field: string) => void;
  mark: (project: string, field: string, value: string, text?: string) => Promise<void>;
  onOpenProject?: (row: ProductionPlanRow) => void;
  onOpenJournal: (row: ProductionPlanRow) => void;
  onStatusChanged: (project: string, write?: SheetWrite) => void;
}) {
  const { rows } = group;
  return <>
    <tr className={`zg-group${group.closed ? " zg-group-closed" : ""}`}><td colSpan={layout.columns.length + units}>
      <button type="button" className="zg-group-label" aria-expanded={!folded} onClick={onToggle}>{group.label} · {rows.length}</button>
    </td></tr>
    {!folded && rows.map((row) => <tr key={row.project} className={`zg-row${group.closed ? " zg-row-closed" : ""}${row.calendar?.work.length ? " zg-has-work" : ""}`} data-project={row.project}
      style={{ "--zg-color": `var(--zg-c${projectColor(row.project)})` } as CSSProperties}>
      {layout.columns.map((column, index) => <SheetCellView key={column.key} column={column} index={index} layout={layout} row={row} today={today}
        canEdit={canEdit} canClose={canClose} busy={busy} suppliedValues={suppliedValues} onStatusChanged={onStatusChanged} onStatusWriting={onStatusWriting} open={open} mark={mark}
        onOpenProject={onOpenProject} onOpenJournal={onOpenJournal} customers={customers} unread={unread} live={showSpan} {...reason} />)}
      {weeks ? <WeekCells row={row} weeks={weeks} today={today} showSpan={showSpan} /> : <CalendarCells row={row} days={days} today={today} showSpan={showSpan} canEdit={canEdit} open={open} unread={unread} />}
    </tr>)}
  </>;
}

function manualTitle(cell: ProductionPlanSheetCell | undefined, shown: (value: string) => string = (value) => value, author = "") {
  if (!cell?.manual) return undefined;
  return `Отмечено вручную${author ? ` — ${author}` : ""}. Расчёт ERP: ${shown(cell.auto) || "пусто"}`;
}

/** Кто и когда поставил отметку колонки — из журнала строки (записи новыми вперёд; сервер отдаёт не больше 30, у старой
 *  отметки — пусто). */
export function markAuthor(row: Partial<Pick<ProductionPlanRow, "events">>, field: string): string {
  const event = (row.events ?? []).find((item) => item.kind === "Отметка плана" && item.field === field);
  return event ? [event.who, formatMoment(event.occurred_at)].filter(Boolean).join(", ") : "";
}

/** Подсказка ячейки-отметки: откуда значение — ручная отметка (кто и когда), другая отметка или расчёт ERP. */
function flagTitle(row: ProductionPlanRow, column: Column, cell: ProductionPlanSheetCell | undefined) {
  const author = markAuthor(row, column.key);
  if (cell?.manual && MANUAL_ONLY.has(column.key)) return `Отмечено вручную${author ? ` — ${author}` : ""}. ERP это не считает`;
  if (cell?.manual) return manualTitle(cell, undefined, author);
  if (cellSource(cell) === "mark") return `${column.name} — ${MARK_SOURCE_HINT}`;
  if (MANUAL_ONLY.has(column.key)) return `${columnTitle(column)} — только ручная отметка, ERP это не считает`;
  const note = (column.key === "kit_present" && kitSupplyNote(row)) || columnTitle(column);
  return cell ? `${note}. Расчёт ERP: ${cell.auto || "нет"}` : note;
}

function suppliedTone(value: string) {
  return value === "Ч/Т" ? "part" : value === "ДА" ? "yes" : "no";
}

const BUSY_TEXT = "Идёт предыдущая запись — повторите через секунду.";
const NO_CARD_TITLE = "Карточки проекта в ERP нет — открыть журнал";
const MARK_SOURCE_HINT = "по ручной отметке «Комплект набран»";

/** «Приход» набранного комплекта: комплектующие уже в КБ, своей даты нет; «Набран частично · ждём N» — часть в пути. */
const KIT_PICKED_WORD = "Набран";
const KIT_PARTIAL_PREFIX = "Набран частично";

/** «Набран частично · ждём 6» в ячейке — «частично · 6» в одну строку обычным размером (PP-17); полный текст — в подсказке.
 *  Число берётся из поля ответа `kit_supply.open`; без него — из текста сервера (`KIT_ARRIVAL_PARTIAL` в
 *  `backend/app/modules/production/plan_sheet.py`, формулировку сверяет тест). */
export function arrivalShort(value: string, open?: number | null) {
  if (!value.startsWith(KIT_PARTIAL_PREFIX)) return value;
  const count = open && open > 0 ? String(open) : value.match(/\d+/)?.[0];
  return count ? `частично · ${count}` : "частично";
}

function arrivalTone(value: string, late: boolean) {
  if (late) return "zg-late-text";
  if (value === "Ждем") return "zg-arrival-wait";
  if (value === "???") return "zg-arrival-unknown";
  if (value === "Склад") return "zg-arrival-stock";
  if (value === KIT_PICKED_WORD) return "zg-arrival-picked";
  if (value.startsWith(KIT_PARTIAL_PREFIX)) return "zg-arrival-wait";
  return "";
}

/** Подсказка о комплектующих (F7): набрано КБ и что ещё ждём по заявкам — у набранного это не дата в колонке. */
export function kitSupplyNote(row: Pick<ProductionPlanRow, "kit_supply" | "supply">): string {
  const kit = row.kit_supply;
  if (!kit) return "";
  const kbs = kit.kbs > 1 && kit.picked_kbs > 0 && (kit.state !== "picked" || kit.picked_kbs < kit.kbs)
    ? `набрано КБ: ${kit.picked_kbs} из ${kit.kbs}` : "";
  const open = kit.open > 0
    ? `по заявкам ещё ждём ${kit.open} поз.${kit.eta ? ` — приход ${formatDate(kit.eta)}${kit.overdue ? ", срок прошёл" : ""}` : ""}` : "";
  if (kit.state === "picked") {
    return [kit.open > 0 ? "Комплект КБ набран частично — часть позиций ещё в пути" : "Комплект КБ набран — комплектующие уже в наборе", kbs, open]
      .filter(Boolean).join("; ");
  }
  if (kit.state === "stock") return ["Все комплектующие на складе, КБ ещё не набраны", kbs].filter(Boolean).join("; ");
  if (kit.state === "waiting") {
    const stock = row.supply ? `На складе ${row.supply.stock} из ${row.supply.total} поз.` : "";
    return [stock, open, kbs].filter(Boolean).join("; ");
  }
  return "";
}

function SheetCellView({ column, index, layout, row, today, canEdit, canClose, busy, suppliedValues, onStatusChanged, onStatusWriting, open, mark, onOpenProject, onOpenJournal, customers, unread, picked, forecast, horizon, solve, hours, live }: ReasonProps & {
  /** Открытый проект: у отгруженных и закрытых «Что решить» пусто — полоса их тоже не считает. */
  live: boolean;
  onStatusWriting?: () => () => void;
  unread?: ReadonlySet<string>;
  customers: Map<string, string>;
  column: Column;
  index: number;
  layout: Layout;
  row: ProductionPlanRow;
  today: string;
  canEdit: boolean;
  canClose: boolean;
  busy: boolean;
  suppliedValues: string[];
  open: (cell: HTMLElement, project: string, field: string) => void;
  mark: (project: string, field: string, value: string, text?: string) => Promise<void>;
  onOpenProject?: (row: ProductionPlanRow) => void;
  onOpenJournal: (row: ProductionPlanRow) => void;
  onStatusChanged: (project: string, write?: SheetWrite) => void;
}) {
  // Что меню статуса только что записало: сам чип об этом не сообщает, а при неперечитанном плане строке это нужно.
  const statusWritten = useRef<SheetWrite | undefined>(undefined);
  // Своя запись идёт: меню и окно этой строки не убираются (в окне этапа — отказ и подтверждения сервера).
  const [sending, setSending] = useState(false);
  const statusApi: ProjectStatusApi = {
    stagePreview: planStatusApi.stagePreview,
    setStatus: async (project, action) => {
      const release = onStatusWriting?.();
      setSending(true);
      try {
        const card = await planStatusApi.setStatus(project, action);
        statusWritten.current = statusWrite(project, action);
        return card;
      } finally {
        release?.();
        setSending(false);
      }
    },
  };
  const key = column.key;
  const cell = key in (row.sheet ?? {}) ? row.sheet?.[key as ProductionPlanSheetField] : undefined;
  // Ячейка комплекта без своей отметки, но набранная ручной «Комплект набран»: тот же уголок «вручную».
  const fromMark = cellSource(cell) === "mark";
  const manual = (key === "status" ? row.stage_manual : cell?.manual || fromMark) ? "zg-manual" : "";
  const editable = canEdit ? "zg-edit" : "";
  const td = (content: ReactNode, extra = "", props: Record<string, unknown> = {}) => {
    const stale = Boolean(unread?.has(`${row.project}|${key}`)) || (key === "launch" && LAUNCH_FIELDS.some((field) => unread?.has(`${row.project}|${field}`)));
    const base = frozen(layout, index, [`zg-col-${key}`, manual, extra, stale && "zg-unread"].filter(Boolean).join(" "));
    // Строка только для чтения обработчиков не имеет вовсе: класс и `tabIndex` щелчка не остановят.
    // Правимая ячейка доступна с клавиатуры: Tab — к ней, Enter или пробел — правка (`edit` получает саму ячейку).
    const { edit, ...rest } = props as { edit?: (cell: HTMLElement) => void } & Record<string, unknown>;
    const keys = canEdit && edit ? {
      tabIndex: 0,
      onClick: (event: MouseEvent<HTMLElement>) => edit(event.currentTarget),
      onKeyDown: (event: ReactKeyboardEvent<HTMLElement>) => {
        if (event.key !== "Enter" && event.key !== " ") return;
        event.preventDefault();
        edit(event.currentTarget);
      },
    } : {};
    const title = stale ? [rest.title, UNREAD_TITLE].filter(Boolean).join(" · ") : rest.title;
    return <td {...base} {...rest} {...keys} title={title as string | undefined}>{content}</td>;
  };
  const dash = <span className="zg-empty-mark">—</span>;

  if (key === "project") {
    // «Комментарий» скрыт — он виден отметкой у номера, текст — в подсказке.
    const note = layout.hidden.has("comment") ? row.sheet?.comment?.value ?? "" : "";
    // «Заказчик» уступил место «Что решить» — он второй строкой под номером, та же ссылка.
    const client = layout.under ? (customers.get(row.customer ?? "") ?? sheetCustomer(row.customer ?? "")) || "" : "";
    const content = <>{row.project}{note && <i className="zg-note-mark" aria-hidden />}{client && <span className="zg-under">{client}</span>}</>;
    // Карточки проекта в ERP нет (проект только в плане) — № открывает журнал, а не «Проекта … в ERP нет».
    const card = hasCard(row);
    const title = [client && row.customer, onOpenProject && card ? "Открыть карточку проекта" : !card ? NO_CARD_TITLE : "", note && `Комментарий: ${note}`].filter(Boolean).join("\n");
    return td(!card
      ? <button className="zg-project" title={title} onClick={() => onOpenJournal(row)}>{content}</button>
      : onOpenProject
        ? <button className="zg-project" title={title} onClick={() => onOpenProject(row)}>{content}</button>
        : <span className="zg-project" title={title}>{content}</span>, `${note ? "zg-has-note" : ""}${client ? " zg-two" : ""}`);
  }
  if (key === "customer") {
    // Заказчик ведёт в карточку проекта, как и №: «чтобы я переходил в проект, а не в ресурсное планирование»
    // (владелец 27.11.2026). Журнал — только без доступа к «Проектам».
    const card = hasCard(row) && Boolean(onOpenProject);
    const where = card ? "карточка проекта" : hasCard(row) ? "журнал проекта" : NO_CARD_TITLE;
    return td(<button className="zg-link" title={row.customer && card ? `${row.customer} — ${where}` : row.customer ? `${row.customer} — ${where[0].toLowerCase()}${where.slice(1)}` : where[0].toUpperCase() + where.slice(1)}
      onClick={() => (card && onOpenProject ? onOpenProject(row) : onOpenJournal(row))}>{(customers.get(row.customer ?? "") ?? sheetCustomer(row.customer ?? "")) || "—"}</button>);
  }
  if (key === "reason") {
    if (!live) return td(dash, "", { title: "Проект отгружен или закрыт — решать нечего" });
    const issues = rowIssues(row, today, forecast, horizon);
    const issue = mainIssue(issues, picked);
    if (!issue) return td(dash, "", { title: "Решать нечего: срок не прошёл, блокера нет" });
    // Кнопка — только если нажатие что-то откроет: часы — всем, срок и блокер — тем, кто правит план.
    const { action } = issue;
    const can = !action ? false : action === "hours" ? hours : canEdit && !unread?.has(`${row.project}|${action}`) && !(action === "status" && busy);
    return td(<span className="zg-why">
      {row.blocker && layout.hidden.has("blocker") && <BlockerSign project={row.project} blocker={row.blocker} />}
      <span className="zg-why-text" data-tone={issue.tone}>{issue.text}</span>
      {can && action && <button type="button" className="secondary small" aria-label={`${issue.label} · ${row.project}`} onClick={(event) => solve(event.currentTarget, row.project, action)}>{issue.label}</button>}
    </span>, "", { title: issues.map((item) => item.text).join("\n") });
  }
  if (key === "launch") {
    if (!row.sheet) return td(dash);
    const signs = LAUNCH_SIGNS.map(([field, label]) => {
      const sign = row.sheet?.[field];
      return { field, label, name: MARK_LABELS[field], on: sign?.value === "да",
        // Уголок — и у набранного ручной «Комплект набран»: в отдельной колонке он такой же.
        manual: Boolean(sign?.manual) || cellSource(sign) === "mark", source: sign?.manual ? "вручную" : cellSource(sign) === "mark" ? MARK_SOURCE_HINT : "" };
    });
    const missing = signs.filter((sign) => !sign.on).map((sign) => sign.name.toLowerCase());
    const words = missing.length ? `нет: ${missing.join(", ")}` : "всё готово";
    return td(<button type="button" className="zg-flag zg-launch" aria-haspopup="dialog" disabled={!canEdit} aria-label={`${column.name} · ${row.project}: ${words}`}
      onClick={(event) => open(event.currentTarget, row.project, "launch")}>
      {signs.map((sign) => <i key={sign.field} className={`zg-mark${sign.on ? " on" : ""}${sign.manual ? " manual" : ""}`} aria-hidden="true" title={`${sign.name}: ${sign.on ? "да" : "нет"}${sign.source ? ` — ${sign.source}` : ""}`}>{sign.label}</i>)}</button>);
  }
  if (key === "blocker") {
    const blocker = row.blocker;
    if (!blocker) return td(dash, "zg-center", { title: "Блокера нет" });
    const words = `${statusLabel(blocker.type)}${blocker.text ? `: ${blocker.text}` : ""}`;
    return td(<BlockerSign project={row.project} blocker={blocker} />,
      "zg-center", { title: `Блокер ${words}${blocker.who ? ` · ${blocker.who}` : ""}${blocker.since ? ` · с ${formatDate(serverDay(blocker.since))}` : ""}` });
  }
  if (key === "days_left") {
    const days = workDays(row);
    const none = unread?.has(`${row.project}|${key}`) ? "Дни до нового дедлайна не посчитаны" : "Без дедлайна";
    return td(days ?? "", `zg-days ${daysTone(days)}`, { title: days === null ? none : `Рабочих дней до дедлайна: ${days}${row.days_left !== null ? ` (календарных ${row.days_left})` : ""}` });
  }
  if (key === "deadline") {
    // Колонка «Дн.» скрыта — светофор дедлайна переезжает в «Дедлайн».
    const tone = layout.hidden.has("days_left") ? `zg-days ${daysTone(workDays(row))}` : "";
    return td(row.deadline ? formatDayMonth(row.deadline) : dash, `zg-center ${tone} ${editable}`,
      { title: row.deadline ? `Дедлайн ${formatDate(row.deadline)}${workDays(row) !== null ? ` · рабочих дней до дедлайна: ${workDays(row)}` : ""}` : "Без дедлайна", edit: (target: HTMLElement) => open(target, row.project, "deadline") });
  }
  const value = cell?.value ?? "";
  if (column.flag) {
    const checked = value === "да";
    // Щелчок только открывает выбор (критика 22.12, P1): отметка поверх расчёта ERP — вторым, явным нажатием.
    return td(<button type="button" aria-haspopup="dialog" aria-label={`${column.name} · ${row.project}: ${checked ? "да" : "нет"}${unread?.has(`${row.project}|${key}`) ? `, ${UNREAD_TITLE}` : ""}`}
      className={`zg-flag ${checked ? "on" : "off"}`} disabled={!canEdit}
      onClick={(event) => open(event.currentTarget, row.project, key)}>{checked ? "✓" : "—"}</button>, "zg-center", { title: flagTitle(row, column, cell) });
  }
  if (key === "customer_supplied") {
    const shownValue = <span className={`zg-supplied s-${suppliedTone(value)}`} aria-hidden={canEdit || undefined}>{value && value !== "НЕТ" ? value : "—"}</span>;
    return td(canEdit
      ? <>{shownValue}<select aria-label={`${column.name} · ${row.project}`} className="zg-overlay"
        value={cell?.manual ? value : "авто"} disabled={busy}
        onChange={(event) => void mark(row.project, key, event.target.value === cell?.auto ? "авто" : event.target.value)}>
        <option value="авто">{cell?.auto ?? "НЕТ"}</option>
        {suppliedValues.filter((item) => item !== cell?.auto).map((item) => <option key={item} value={item}>{item}</option>)}
      </select></>
      : shownValue,
    "zg-center", { title: manualTitle(cell, undefined, markAuthor(row, key)) ?? `${columnTitle(column)}: ${value || "НЕТ"}` });
  }
  const click = { edit: (target: HTMLElement) => open(target, row.project, key) };
  if (key === "status") {
    // Тот же чип и меню, что в «Проектах»: этап, блокер, закрытие проекта; расчётные слова листа — в подсказке.
    const words = orderStatuses(value).map(statusLabel).join(", ");
    // Один этап (PP-16): отметки ТК / КБ — только в своих колонках, блокер — своей колонкой (скрыта — чип рядом с этапом).
    // Меню чипа по-прежнему ставит и снимает блокер и отметки.
    // Колонка отметки скрыта (человеком или по ширине) — отметка «нет» или ручная видна знаком «ТК» / «КБ» у этапа.
    const signs = statusMarks(row, marksHidden([...layout.hidden]));
    return td(<span className="zg-status-line"><ProjectStatus project={row.project} status={(row as Reordered).shown_stage ?? row.stage} blocker={row.blocker?.type ?? ""} canEdit={canEdit && (!busy || sending) && !unread?.has(`${row.project}|status`)} canClose={canClose}
      tcManual={row.tc_manual} kitManual={row.kit_manual} showBlocker={blockerInStatus([...layout.hidden])}
      api={statusApi} floating onChanged={() => onStatusChanged(row.project, statusWritten.current)} />
      {signs.map((sign) => <i key={sign.key} className={`zg-mark${sign.value ? " on" : ""}${sign.manual ? " manual" : ""}`} role="img"
        aria-label={statusMarkTitle(sign)} title={statusMarkTitle(sign)}>{sign.label}</i>)}</span>,
    "", { title: [words, row.stage_manual ? "Этап поставлен вручную" : "", row.blocker ? `${row.blocker.type}: ${row.blocker.text}` : ""].filter(Boolean).join(" — ") || undefined });
  }
  if (key === "ready") {
    const percent = Math.max(0, Math.min(100, Number(value) || 0));
    return td(value === "" ? <span className="zg-ready zg-center">{dash}</span> : <span className={`zg-ready${percent >= 100 ? " full" : percent === 0 ? " zero" : ""}`}>
      <b>{value}%</b><i style={{ "--zg-ready": `${percent}%` } as CSSProperties} />
    </span>, editable, {
      title: manualTitle(cell, (auto) => auto && `${auto}%`) ?? "Выпуск против количества задания, по норме", ...click,
    });
  }
  if (key === "kit_arrival") {
    const date = /^\d{4}-\d{2}-\d{2}$/.test(value);
    const late = date && row.deadline !== null && value > row.deadline;
    // Дата прихода прошла, а комплекта на складе нет — приход просрочен (ручная дата поверх факта склада — по замыслу).
    const overdue = date && value < today && row.sheet?.kit_present?.value !== "да";
    const reason = overdue ? `Приход ожидался ${formatDate(value)} — комплекта на складе нет` : late ? `Приход ${formatDate(value)} — позже дедлайна` : "";
    const manualNote = manualTitle(cell, (auto) => /^\d{4}-\d{2}-\d{2}$/.test(auto) ? formatDate(auto) : auto);
    // Набранный комплект с открытыми заявками: число позиций рядом со словом, дата и срок — в подсказке (F7).
    // Набран частично, а ожидаемый приход докупки прошёл — тон просрочки на самой ячейке, не только в подсказке.
    const partlyLate = !cell?.manual && value.startsWith(KIT_PARTIAL_PREFIX) && Boolean(row.kit_supply?.overdue);
    const supplyNote = cell?.manual ? "" : [fromMark ? `Комплект ${MARK_SOURCE_HINT}` : "", kitSupplyNote(row)].filter(Boolean).join(". ");
    const partial = value.startsWith(KIT_PARTIAL_PREFIX);
    return td(date ? formatDayMonth(value) : arrivalShort(value, cell?.manual ? null : row.kit_supply?.open) || dash,
      `zg-center ${arrivalTone(value, late || overdue || partlyLate)} ${editable}`, {
      title: [partial ? value : "", reason, supplyNote, manualNote].filter(Boolean).join(". ") || (date ? `Приход комплектующих ${formatDate(value)}` : columnTitle(column)), ...click,
    });
  }
  // comment
  return td(<span className="zg-ellipsis">{value}</span>, editable, { title: value || undefined, ...click });
}

/** Окошко у кнопки: Esc, щелчок мимо, прокрутка и смена размера окна закрывают его; после Esc фокус — на кнопке. */
function useDismiss(open: boolean, hide: () => void, button: RefObject<HTMLButtonElement | null>, pop: RefObject<HTMLDivElement | null>) {
  const hideRef = useRef(hide);
  hideRef.current = hide;
  useEffect(() => {
    if (!open) return;
    const close = (focus: boolean) => { hideRef.current(); if (focus) button.current?.focus({ preventScroll: true }); };
    const key = (event: KeyboardEvent) => { if (event.key === "Escape") { event.stopPropagation(); close(true); } };
    const outside = (event: Event) => {
      const target = event.target as Node;
      if (!pop.current?.contains(target) && !button.current?.contains(target)) close(false);
    };
    const scroll = (event: Event) => { if (!pop.current?.contains(event.target as Node)) close(false); };
    document.addEventListener("keydown", key, true);
    document.addEventListener("mousedown", outside);
    document.addEventListener("touchstart", outside);
    window.addEventListener("scroll", scroll, true);
    const resize = () => close(false);
    window.addEventListener("resize", resize);
    return () => {
      document.removeEventListener("keydown", key, true);
      document.removeEventListener("mousedown", outside);
      document.removeEventListener("touchstart", outside);
      window.removeEventListener("scroll", scroll, true);
      window.removeEventListener("resize", resize);
    };
  }, [open, button, pop]);
}

/** Обозначения листа — за кнопкой «?» (критика 22.12, P8): панель листа в одну строку, строки проектов выше. */
function SheetLegend({ children }: { children: ReactNode }) {
  const [place, setPlace] = useState<{ top: number; left: number } | null>(null);
  const button = useRef<HTMLButtonElement>(null);
  const pop = useRef<HTMLDivElement>(null);
  useDismiss(Boolean(place), () => setPlace(null), button, pop);
  function toggle() {
    if (place) { setPlace(null); return; }
    const rect = button.current?.getBoundingClientRect();
    setPlace({ top: (rect?.bottom ?? 0) + 4, left: Math.max(8, Math.min(rect?.left ?? 0, window.innerWidth - 248)) });
  }
  return <>
    <button ref={button} type="button" className="secondary small zg-legend-btn" aria-haspopup="dialog" aria-expanded={Boolean(place)}
      aria-label="Обозначения" title="Обозначения листа" onClick={toggle}>?</button>
    {place && createPortal(<div ref={pop} className="zg-block-pop zg-legend-pop" role="dialog" aria-label="Обозначения листа" style={place}>
      <span className="zg-legend" role="list" aria-label="Обозначения">{children}</span>
    </div>, document.body)}
  </>;
}

/** Значок блокера — кнопка: на планшете подсказки нет, поэтому нажатие (и Enter с клавиатуры) открывает окошко со словом,
 *  причиной, кем и с какого числа (ревью #1526). Esc, щелчок мимо или прокрутка закрывают его, фокус — обратно на значок. */
function BlockerSign({ project, blocker }: { project: string; blocker: NonNullable<ProductionPlanRow["blocker"]> }) {
  const [place, setPlace] = useState<{ top: number; left: number; maxHeight: number } | null>(null);
  const button = useRef<HTMLButtonElement>(null);
  const pop = useRef<HTMLDivElement>(null);
  const word = statusLabel(blocker.type);
  useDismiss(Boolean(place), () => setPlace(null), button, pop);
  function toggle() {
    if (place) { setPlace(null); return; }
    const rect = button.current?.getBoundingClientRect();
    const top = Math.max(8, Math.min((rect?.bottom ?? 0) + 4, window.innerHeight - 140));
    setPlace({ top, maxHeight: window.innerHeight - top - 8, left: Math.max(8, Math.min(rect?.left ?? 0, window.innerWidth - 296)) });
  }
  return <>
    <button ref={button} type="button" className="zg-block-btn" aria-haspopup="dialog" aria-expanded={Boolean(place)}
      aria-label={`Блокер ${word}${blocker.text ? `: ${blocker.text}` : ""}`} onClick={toggle}>
      <span className="zg-block" data-tone={statusTone(blocker.type)} aria-hidden="true">{blockerSign(blocker.type)}</span>
    </button>
    {/* Окошко — в body: внутри закреплённой ячейки его перекрыли бы соседние закреплённые ячейки ниже. */}
    {place && createPortal(<div ref={pop} className="zg-block-pop" role="dialog" aria-label={`Блокер проекта ${project}`} style={place}>
      <b>{word}</b>
      <span>{blocker.text || "Причина не указана"}</span>
      {(blocker.who || blocker.since) && <span className="zg-block-pop-who">
        {[blocker.who, blocker.since ? `с ${formatDate(serverDay(blocker.since))}` : ""].filter(Boolean).join(" · ")}</span>}
    </div>, document.body)}
  </>;
}

const CALENDAR_STEPS: Record<string, [number, number]> = { ArrowLeft: [0, -1], ArrowRight: [0, 1], ArrowUp: [-1, 0], ArrowDown: [1, 0] };

/** Клавиши дня календаря: стрелки — соседний день или тот же день соседнего проекта, Enter / пробел — отметка дня. */
export function calendarKey(event: ReactKeyboardEvent<HTMLElement>, edit: () => void) {
  if (event.key === "Enter" || event.key === " ") { event.preventDefault(); edit(); return; }
  const step = CALENDAR_STEPS[event.key];
  if (!step) return;
  event.preventDefault();
  const cell = event.currentTarget as HTMLTableCellElement;
  let target: Element | null | undefined = null;
  if (step[1]) target = step[1] < 0 ? cell.previousElementSibling : cell.nextElementSibling;
  else {
    let line: Element | null | undefined = cell.parentElement;
    do line = step[0] < 0 ? line?.previousElementSibling : line?.nextElementSibling;
    while (line && !line.classList.contains("zg-row"));
    target = line?.children[cell.cellIndex];
  }
  if (target instanceof HTMLElement && target.classList.contains("zg-day")) target.focus();
}

/** Подсказка просрочки: на сколько и что именно — задание, этап, плановые даты. */
export function overdueTitle(late: ReturnType<typeof overdueWork>) {
  const worst = Math.max(...late.map((item) => item.days_late));
  return [lateWords(worst), ...late.map((item) => `${item.task}${item.stage ? ` · ${item.stage}` : ""}: план ${formatDate(item.planned_start.slice(0, 10))} – ${formatDate(item.planned_finish.slice(0, 10))}, опоздание ${item.days_late} дн`)].join("; ");
}

function CalendarCells({ row, days, today, showSpan, canEdit, open, unread }: {
  unread?: ReadonlySet<string>;
  row: ProductionPlanRow;
  days: SheetDay[];
  today: string;
  showSpan: boolean;
  canEdit: boolean;
  open: (cell: HTMLElement, project: string, field: string) => void;
}) {
  const work = new Set(row.calendar?.work ?? []);
  const starts = row.calendar?.starts ?? {};
  const labels = startLabels(days, work, starts);
  const notes = row.calendar?.notes ?? {};
  const arrival = row.sheet?.kit_arrival?.value ?? "";
  const span = showSpan ? deadlineSpan(row, today) : null;
  // С клавиатуры строка календаря — одна остановка Tab (сегодня, иначе первый день), дальше стрелки; Enter — отметка дня.
  const entry = days.some((day) => day.iso === today) ? today : days[0]?.iso;
  const late = overdueWork(row);
  return <>{days.map((day, index) => {
    const inSpan = Boolean(span && day.iso >= span.from && day.iso <= span.to);
    const busy = work.has(day.iso);
    const classes = [dayClass(day, today, "zg-day")];
    if (busy) {
      classes.push("zg-work");
      if (!work.has(days[index - 1]?.iso ?? "")) classes.push("zg-work-start");
      if (!work.has(days[index + 1]?.iso ?? "")) classes.push("zg-work-end");
    }
    // Работа позже дедлайна — красным: цвет в календаре означает план или опоздание (P6).
    const afterDeadline = busy && Boolean(row.deadline && day.iso > row.deadline);
    if (afterDeadline) classes.push("zg-work-late");
    if (row.deadline === day.iso) classes.push("zg-deadline");
    if (arrival === day.iso) classes.push("zg-arrival");
    if (canEdit) classes.push("zg-edit");
    const stale = Boolean(unread?.has(`${row.project}|day:${day.iso}`));
    if (stale) classes.push("zg-unread");
    const titles = [
      `${row.project} · ${day.weekday} ${formatDate(day.iso)}${day.off ? " · выходной" : ""}`,
      inSpan && row.deadline && `срок до ${formatDayMonth(row.deadline)}${span!.late ? " · просрочен" : ""}`,
      day.iso === today && late.length > 0 && overdueTitle(late),
      busy && (afterDeadline ? "плановые работы позже дедлайна" : "плановые работы"), starts[day.iso] && `запуск ${starts[day.iso]} шт`,
      row.deadline === day.iso && "дедлайн", arrival === day.iso && "приход комплектующих", notes[day.iso], stale && UNREAD_TITLE,
    ].filter(Boolean);
    const note = notes[day.iso];
    const quantity = !note && labels[day.iso] ? String(labels[day.iso]) : "";
    return <td key={day.iso} data-day={day.iso} className={classes.join(" ")} title={titles.join(" · ")}
      {...(canEdit ? { tabIndex: day.iso === entry ? 0 : -1, "aria-label": titles.join(" · "),
        onKeyDown: (event: ReactKeyboardEvent<HTMLTableCellElement>) => calendarKey(event, () => open(event.currentTarget, row.project, `day:${day.iso}`)) } : {})}
      onClick={canEdit ? (event) => open(event.currentTarget, row.project, `day:${day.iso}`) : undefined}>
      {inSpan && <i className={`zg-span-bar${span!.late ? " zg-span-late" : ""}`} />}
      {busy && <i className="zg-bar" />}
      {day.iso === today && late.length > 0 && <i className="zg-overdue" aria-hidden>!</i>}
      {note && <span className="zg-day-text">{note}</span>}
      {quantity && <span className="zg-qty">{quantity}</span>}
    </td>;
  })}</>;
}

/** Полоса и метки недели в долях её семи дней: работы с первого по последний рабочий день, дедлайн — в конце дня. */
export function weekMarks(week: SheetWeek, row: Pick<ProductionPlanRow, "deadline" | "calendar" | "sheet">, span: ReturnType<typeof deadlineSpan> = null) {
  const work = new Set(row.calendar?.work ?? []);
  const busy = week.days.filter((day) => work.has(day.iso)).map((day) => weekIndex(day.iso));
  const starts = row.calendar?.starts ?? {};
  const quantity = week.days.reduce((sum, day) => sum + (starts[day.iso] ?? 0), 0);
  const notes = week.days.filter((day) => row.calendar?.notes[day.iso]).map((day) => `${formatDayMonth(day.iso)}: ${row.calendar!.notes[day.iso]}`);
  const arrival = row.sheet?.kit_arrival?.value ?? "";
  const inWeek = (iso: string | null) => Boolean(iso && week.days.some((day) => day.iso === iso));
  const spanDays = span ? week.days.filter((day) => day.iso >= span.from && day.iso <= span.to).map((day) => weekIndex(day.iso)) : [];
  return {
    span: spanDays.length ? { from: Math.min(...spanDays) / 7, to: (Math.max(...spanDays) + 1) / 7, late: span!.late } : null,
    bar: busy.length ? { from: Math.min(...busy) / 7, to: (Math.max(...busy) + 1) / 7 } : null,
    quantity, notes,
    deadline: inWeek(row.deadline) ? (weekIndex(row.deadline!) + 1) / 7 : null,
    arrival: inWeek(arrival) ? weekIndex(arrival) / 7 : null,
  };
}

function WeekCells({ row, weeks, today, showSpan }: { row: ProductionPlanRow; weeks: SheetWeek[]; today: string; showSpan: boolean }) {
  const span = showSpan ? deadlineSpan(row, today) : null;
  const work = new Set(row.calendar?.work ?? []);
  const late = overdueWork(row);
  const shift = (iso: string, by: number) => addDays(iso, by);
  return <>{weeks.map((week, index) => {
    const marks = weekMarks(week, row, span);
    const current = week.days.some((day) => day.iso === today);
    const firstBusy = week.days.find((day) => work.has(day.iso));
    const lastBusy = [...week.days].reverse().find((day) => work.has(day.iso));
    const classes = ["zg-day zg-week", current && "zg-today", weekMonthStart(weeks, index) && "zg-month"];
    if (marks.bar) {
      classes.push("zg-work");
      if (!work.has(shift(firstBusy!.iso, -1))) classes.push("zg-work-start");
      if (!work.has(shift(lastBusy!.iso, 1))) classes.push("zg-work-end");
      if (row.deadline && firstBusy!.iso > row.deadline) classes.push("zg-work-late");
    }
    const titles = [
      `${row.project} · неделя ${formatDayMonth(week.from)}–${formatDayMonth(week.to)}`,
      marks.span && row.deadline && `срок до ${formatDayMonth(row.deadline)}${marks.span.late ? " · просрочен" : ""}`,
      marks.bar && `плановые работы ${formatDayMonth(firstBusy!.iso)}–${formatDayMonth(lastBusy!.iso)}`,
      marks.quantity > 0 && `запуск ${marks.quantity} шт`,
      marks.deadline !== null && `дедлайн ${formatDate(row.deadline)}`,
      marks.arrival !== null && `приход комплектующих ${formatDate(row.sheet?.kit_arrival?.value)}`,
      current && late.length > 0 && overdueTitle(late),
      ...marks.notes,
    ].filter(Boolean);
    const style = {
      ...(marks.span ? { "--zg-span-from": `${marks.span.from * 100}%`, "--zg-span-to": `${(1 - marks.span.to) * 100}%` } : {}),
      ...(marks.bar ? { "--zg-from": `${marks.bar.from * 100}%`, "--zg-to": `${(1 - marks.bar.to) * 100}%` } : {}),
      ...(marks.deadline !== null ? { "--zg-deadline-at": `${marks.deadline * 100}%` } : {}),
      ...(marks.arrival !== null ? { "--zg-arrival-at": `${marks.arrival * 100}%` } : {}),
    } as CSSProperties;
    return <td key={week.iso} className={classes.filter(Boolean).join(" ")} title={titles.join(" · ")} style={style}>
      {marks.span && <i className={`zg-span-bar${marks.span.late ? " zg-span-late" : ""}`} />}
      {marks.bar && <i className="zg-bar" />}
      {marks.deadline !== null && <i className="zg-week-deadline" />}
      {marks.arrival !== null && <i className="zg-week-arrival" />}
      {current && late.length > 0 && <i className="zg-overdue" aria-hidden>!</i>}
      {marks.quantity > 0 && <span className="zg-qty">{marks.quantity}</span>}
    </td>;
  })}</>;
}

/** «Готовность, %»: целое от 0 до 100 — одна проверка для кнопки и Enter; пусто — ничего не записываем. */
export function readyError(text: string) {
  const value = text.trim();
  if (!value) return "";
  return /^\d{1,3}$/.test(value) && Number(value) <= 100 ? "" : "Готовность — целое число от 0 до 100.";
}

/** Откуда срок проекта (сервер: `deadline_source`, `deadline_fallback`) — окно «Дедлайн» говорит, что можно снять. */
type DeadlineFrom = { deadline_source?: string; deadline_fallback?: { date: string; source: string } | null };
const DEADLINE_FROM: Record<string, string> = { registry: "из реестра проектов", techcard: "из техкарты", journal: "из журнала", partner: "из ERP партнёра" };

/** Подпись под полем «Дедлайн»: откуда срок, где его менять; без источника — ничего. */
export function deadlineNote(source: string) {
  if (source === "registry") return "Срок из реестра проектов. Свой дедлайн здесь его перекроет.";
  if (source === "techcard") return "Срок — ближайший из техкарт проекта, меняется в техкарте. Свой дедлайн здесь его перекроет.";
  if (source === "partner") return "Срок из ERP партнёра: если убрать, он вернётся со следующей версией проекта партнёра.";
  return "";
}

/** Что останется после «Убрать дедлайн»: срок реестра или техкарты под дедлайном журнала, или ничего. */
export function deadlineAfterRemoval(fallback: DeadlineFrom["deadline_fallback"]) {
  if (!fallback) return "дедлайна у проекта не будет";
  const where = DEADLINE_FROM[fallback.source];
  return `останется срок${where ? ` ${where}` : ""}: ${formatDate(fallback.date)}`;
}

const DAY_NOTE_MAX = 16;

/** Откуда значение отметки — словами окна правки. */
function markFrom(field: string, cell: ProductionPlanSheetCell | undefined) {
  if (cell?.manual) return "отмечено вручную";
  if (cellSource(cell) === "mark") return MARK_SOURCE_HINT;
  if (MANUAL_ONLY.has(field)) return "ERP это не считает";
  return cell ? "расчёт ERP" : "расчёт не получен";
}

function SheetEditor({ row, field, busy, today, arrivalValues, save, saveKeep, saveDeadline, removeDeadline, unblock, dirty, close }: {
  /** Записать отметку, не закрывая окна: в «Готовности к запуску» ставят несколько подряд. */
  saveKeep: (field: string, value: string) => Promise<void>;
  /** Снять блокер проекта с причиной. */
  unblock: (text: string) => Promise<void>;
  row: ProductionPlanRow;
  field: string;
  busy: boolean;
  today: string;
  arrivalValues: string[];
  /** Запись отметки; отказ — обещание отклонено, окно остаётся открытым и показывает ошибку у себя. */
  save: (field: string, value: string, text?: string) => Promise<void>;
  /** Дедлайн (окно закрывается после записи). */
  saveDeadline: (value: string) => Promise<void>;
  /** Убрать дедлайн журнала: окно остаётся и говорит, какой срок остался. */
  removeDeadline: () => Promise<void>;
  /** Родитель спрашивает у окна, есть ли несохранённый ввод, прежде чем закрыть его. */
  dirty: { current: boolean };
  close: () => void;
}) {
  const cell = row.sheet?.[field as ProductionPlanSheetField];
  const [text, setText] = useState(() => {
    if (field === "deadline") return row.deadline ?? "";
    if (field.startsWith("day:")) return row.calendar?.notes[field.slice(4)] ?? "";
    if (field === "blocker") return "";
    if (field === "kit_arrival") return /^\d{4}-\d{2}-\d{2}$/.test(cell?.value ?? "") ? cell!.value : "";
    return cell?.value ?? "";
  });
  const start = useRef(text);
  dirty.current = text !== start.current;
  const [error, setError] = useState("");
  const [removed, setRemoved] = useState("");
  // Дедлайн в прошлом — чаще опечатка в годе: запись только после «Да, сохранить».
  const [pastAsked, setPastAsked] = useState(false);
  async function attempt(write: Promise<void>) {
    setError("");
    try { await write; }
    catch (reason) { setError(reason instanceof Error && reason.message ? reason.message : "Не записано"); }
  }
  const edit = (value: string) => { setText(value); setError(""); setPastAsked(false); setRemoved(""); };
  const mark = (value: string, note = "") => void attempt(save(field, value, note));
  // Отметка записана, окно открыто; нажатая кнопка гаснет — фокус сразу на «Готово», а не в никуда.
  const doneButton = useRef<HTMLButtonElement>(null);
  const put = (key: string, value: string) => { doneButton.current?.focus({ preventScroll: true }); void attempt(saveKeep(key, value)); };
  const autoShown = (value: string) => /^\d{4}-\d{2}-\d{2}$/.test(value) ? formatDate(value) : value;
  const auto = cell?.manual ? <button className="secondary small" disabled={busy} onClick={() => mark("авто")}>
    Вернуть расчёт ERP{cell.auto ? `: ${autoShown(cell.auto)}${field === "ready" ? "%" : ""}` : ""}
  </button> : null;
  const head = (title: string) => <div className="zg-pop-head"><strong>{title}</strong><span>{row.project}</span><button className="link-button" aria-label="Закрыть" onClick={close}>✕</button></div>;
  const failed = error ? <div className="error-banner" role="alert">{error}</div> : null;

  if (field === "blocker") {
    const blocker = row.blocker;
    if (!blocker) return <>{head("Блокер")}<div>Блокера нет.</div></>;
    return <>{head("Снять блокер")}
      <div><b>{statusLabel(blocker.type)}</b>{blocker.text ? `: ${blocker.text}` : " — причина не указана"}</div>
      {(blocker.who || blocker.since) && <div className="muted">{[blocker.who, blocker.since ? `с ${formatDate(serverDay(blocker.since))}` : ""].filter(Boolean).join(" · ")}</div>}
      <label className="zg-pop-field">Почему снимаем
        <AutoTextarea aria-label="Почему снимаем блокер" placeholder="Например: чертёж получен" value={text} maxLength={500} maxRows={4} onChange={edit} /></label>
      {failed}
      <div className="zg-pop-acts">
        <button type="button" className="primary small" disabled={busy} onClick={() => void attempt(unblock(text.trim()))}>Снять {statusLabel(blocker.type)}</button>
        <button type="button" className="secondary small zg-pop-cancel" autoFocus onClick={close}>Отмена</button>
      </div>
    </>;
  }

  // Все отметки проекта одним окошком (P7): та же запись, что в отдельных колонках, — только явным «Да» / «Нет».
  if (field === "launch") return <>{head("Готовность к запуску")}
    <ul className="zg-launch-list">{LAUNCH_FIELDS.map((key) => {
      const own = row.sheet?.[key];
      const value = own?.value === "да" ? "да" : "нет";
      const name = MARK_LABELS[key];
      return <li key={key} role="group" aria-label={`${name}: ${value}`}>
        <span><b>{name}</b><small>{markFrom(key, own)}{own?.manual && !MANUAL_ONLY.has(key) ? `, расчёт ERP: ${own.auto || "нет"}` : ""}</small></span>
        {["да", "нет"].map((option) => <button key={option} type="button" className={`secondary small${option === value ? " on" : ""}`} disabled={busy || option === value} aria-pressed={option === value}
          aria-label={`${name}: ${option}`} onClick={() => put(key, option === own?.auto ? "авто" : option)}>{option === "да" ? "Да" : "Нет"}</button>)}
        {/* Кнопки нет — её место занято всё равно: появись она после «Да», «Да» и «Нет» уехали бы влево, и второй щелчок
            по тому же месту снял бы только что поставленную отметку. */}
        <button type="button" className={`secondary small${own?.manual ? "" : " zg-launch-none"}`} disabled={busy || !own?.manual} aria-hidden={own?.manual ? undefined : true}
          aria-label={`${name}: убрать отметку`} onClick={() => put(key, "авто")}>Убрать отметку</button>
      </li>;
    })}</ul>
    <div className="zg-pop-acts">{failed}<button type="button" ref={doneButton} className="secondary small zg-pop-cancel" autoFocus onClick={close}>Готово</button></div>
  </>;

  const flag = COLUMNS.find((column) => column.key === field && column.flag);
  if (flag) {
    const value = cell?.value === "да" ? "да" : "нет";
    const manualOnly = MANUAL_ONLY.has(field);
    const from = markFrom(field, cell);
    return <>{head(flag.name)}
      <div>Сейчас <b>{value}</b> — {from}</div>
      {cell?.manual && <div className="muted">{markAuthor(row, field) || "Кто и когда — в истории проекта"}{manualOnly ? "" : ` · расчёт ERP: ${cell.auto || "нет"}`}</div>}
      {failed}
      <div className="zg-pop-acts" role="group" aria-label="Отметка">
        {["да", "нет"].map((option) => <button key={option} className="secondary small" disabled={busy || option === value} aria-pressed={option === value}
          onClick={() => mark(option === cell?.auto ? "авто" : option)}>{option === "да" ? "Да" : "Нет"}</button>)}
        {cell?.manual && <button className="secondary small" disabled={busy} onClick={() => mark("авто")}>Убрать отметку</button>}
        {/* Фокус — на «Отмена»: повторный Enter или пробел ничего не запишет. */}
        <button className="secondary small zg-pop-cancel" autoFocus onClick={close}>Отмена</button>
      </div>
    </>;
  }
  if (field === "deadline") {
    const past = Boolean(text) && text < today;
    const ready = Boolean(text) && text !== row.deadline && !busy;
    const submit = () => {
      if (!ready) return;
      if (past && !pastAsked) { setPastAsked(true); return; }
      void attempt(saveDeadline(text));
    };
    // Снять можно только дедлайн журнала (лист, карточка, ERP партнёра); срок реестра или техкарты меняется у себя.
    const { deadline_source: source = "", deadline_fallback: fallback = null } = row as ProductionPlanRow & DeadlineFrom;
    const removable = Boolean(row.deadline) && (source === "journal" || source === "partner");
    const remove = async () => {
      const after = deadlineAfterRemoval(fallback);
      setError("");
      try { await removeDeadline(); setRemoved(`Дедлайн убран — ${after}.`); setText(fallback?.date ?? ""); }
      catch (reason) { setError(reason instanceof Error && reason.message ? reason.message : "Не записано"); }
    };
    const note = removed ? "" : deadlineNote(source);
    return <>{head("Дедлайн")}
      <input type="date" aria-label="Дата дедлайна" value={text} onChange={(event) => edit(event.target.value)} autoFocus
        onKeyDown={(event) => { if (event.key === "Enter") { event.preventDefault(); submit(); } }} />
      {note && <div className="muted" role="note">{note}</div>}
      {pastAsked && <div className="warning-inline" role="alert">Срок в прошлом ({formatDate(text)}) — сохранить?</div>}
      {removed && <div className="success-banner" role="status">{removed}</div>}
      {failed}
      <div className="zg-pop-acts">
        <button className="primary small" disabled={!ready} onClick={submit}>
          {pastAsked ? `Да, сохранить ${formatDate(text)}` : text ? `Поставить дедлайн ${formatDate(text)}` : "Поставить дедлайн"}</button>
        {pastAsked && <button className="secondary small" onClick={() => setPastAsked(false)}>Исправить дату</button>}
        {removable && !pastAsked && !removed && <button className="secondary small" disabled={busy} onClick={() => void remove()}
          title={`Убрать дедлайн: ${deadlineAfterRemoval(fallback)}`}>Убрать дедлайн</button>}
      </div>
      {removable && !pastAsked && !removed && <div className="muted">После снятия {deadlineAfterRemoval(fallback)}.</div>}
    </>;
  }
  if (field.startsWith("day:")) {
    const day = field.slice(4);
    return <>{head(`Отметка дня ${formatDate(day)}`)}
      <input aria-label="Отметка дня" maxLength={DAY_NOTE_MAX} value={text} autoFocus placeholder="Например: П"
        onChange={(event) => edit(event.target.value)}
        onKeyDown={(event) => { if (event.key === "Enter" && text.trim() && !busy) mark(text.trim()); }} />
      <div className="zg-pop-hint muted"><span>Короткая метка дня. Длинный текст — в «Комментарий»</span><span className="zg-count" aria-live="polite">{text.length}/{DAY_NOTE_MAX}</span></div>
      {failed}
      <div className="zg-pop-acts">
        <button className="primary small" disabled={busy || !text.trim()} onClick={() => mark(text.trim())}>Записать</button>
        {row.calendar?.notes[day] && <button className="secondary small" disabled={busy} onClick={() => mark("")}>Убрать отметку</button>}
      </div>
    </>;
  }
  if (field === "ready") {
    const invalid = readyError(text);
    const ok = text.trim() !== "" && !invalid && !busy;
    return <>{head("% готовности")}
      <input inputMode="numeric" aria-label="Процент готовности" value={text} autoFocus aria-invalid={Boolean(invalid)}
        onChange={(event) => edit(event.target.value)}
        onKeyDown={(event) => { if (event.key === "Enter") { event.preventDefault(); if (ok) mark(text.trim()); } }} />
      {invalid && <div className="error-banner" role="alert">{invalid}</div>}
      {failed}
      <div className="zg-pop-acts"><button className="primary small" disabled={!ok} onClick={() => mark(text.trim())}>Записать {ok ? `${text.trim()}%` : ""}</button>{auto}</div>
    </>;
  }
  if (field === "kit_arrival") {
    return <>{head("Дата прихода комплектующих")}
      <div className="zg-pop-row">
        <input type="date" aria-label="Дата прихода" value={text} onChange={(event) => edit(event.target.value)} autoFocus />
        <button className="primary small" disabled={busy || !text} onClick={() => mark(text)}>{text ? `Поставить ${formatDayMonth(text)}` : "Поставить дату"}</button>
      </div>
      {failed}
      <div className="zg-pop-acts">{arrivalValues.map((value) => <button key={value} className="secondary small" disabled={busy} onClick={() => mark(value)}>{value}</button>)}{auto}</div>
    </>;
  }
  // comment
  return <>{head("Комментарий")}
    <AutoTextarea aria-label="Комментарий" value={text} autoFocus maxLength={2000} maxRows={8} onChange={edit}
      onKeyDown={(event) => {
        if (event.key !== "Enter" || event.shiftKey) return;
        event.preventDefault();
        // Текст не менялся — Enter только закрывает окно: пустую «Отметку плана» в журнал не пишем.
        if (text.trim() === (cell?.value ?? "")) { close(); return; }
        if (!busy) mark("", text.trim());
      }} />
    {failed}
    <div className="zg-pop-acts">
      <button className="primary small" disabled={busy || text.trim() === (cell?.value ?? "")} onClick={() => mark("", text.trim())}>Записать</button>
      {cell?.value && <button className="secondary small" disabled={busy} onClick={() => mark("", "")}>Очистить</button>}
    </div>
  </>;
}
