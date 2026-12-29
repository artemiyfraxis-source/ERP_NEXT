import type { FulfillmentRequest } from "./api";
import type { ShortageLine } from "./fulfillmentShortageApi";
import { dayOf, dueTone, purposeTitle, type DueTone } from "./fulfillmentBoardModel";
import { formatDayMonth } from "./format";
import { projectOf } from "./FulfillmentPage";
import { unitKey } from "./fulfillmentShared";

/* «Ждёт поставки»: общий список того, чего не хватает набираемым КБ (владелец 29.12.2026, макет
   docs/design/kit-shortage-summary-1229). Сколько не хватает строке, решает сервер; здесь — сложить по детали и проекту. */

/** Столбцов проектов сразу; остальные — «ещё N проектов». */
export const PROJECTS_SHOWN = 6;

export interface ShortageProject { key: string; title: string; day: string; tone: DueTone }
export interface ShortageCell { quantity: number; request: FulfillmentRequest; line: ShortageLine }
export interface ShortageRow { item: string; article: string; name: string; colour: string; unit: string; total: number; cells: Map<string, ShortageCell> }
export interface ShortageTable { projects: ShortageProject[]; rows: ShortageRow[] }

const round = (value: number) => Math.round(value * 1000) / 1000;
/** Проект заявки; у заявки без проекта («708К.2 / КБ1») — начало её назначения. */
const projectTitle = (request: FulfillmentRequest) => projectOf(request) || purposeTitle(request).split(" · ")[0];

/** Строки сервера → «деталь × проект» по заявкам `requests` (тем, что сейчас на доске). Проекты — по сроку, без срока
    последними; детали — по единицам, в единице больше не хватает — выше. */
export function shortageTable(lines: readonly ShortageLine[], requests: readonly FulfillmentRequest[], now: Date): ShortageTable {
  const byId = new Map(requests.map((request) => [request.id, request]));
  const projects = new Map<string, ShortageProject>();
  const rows = new Map<string, ShortageRow>();
  for (const line of lines) {
    const request = byId.get(line.request_id);
    const quantity = Number(line.quantity);
    if (!request || !(quantity > 0)) continue;
    const title = projectTitle(request);
    const day = dayOf(request.deadline);
    const project = projects.get(title);
    if (!project) projects.set(title, { key: title, title, day, tone: dueTone(day, now) });
    else if (day && (!project.day || day < project.day)) Object.assign(project, { day, tone: dueTone(day, now) });
    let row = rows.get(line.item);
    if (!row) rows.set(line.item, row = { item: line.item, article: line.article.trim(), name: line.name.trim(), colour: line.colour, unit: line.unit, total: 0, cells: new Map() });
    row.total = round(row.total + quantity);
    // Клик по ячейке открывает первую по сроку заявку проекта: сервер отдаёт строки в этом порядке.
    const cell = row.cells.get(title);
    if (cell) cell.quantity = round(cell.quantity + quantity);
    else row.cells.set(title, { quantity, request, line });
  }
  const list = [...rows.values()];
  const inUnit = new Map<string, number>();
  for (const row of list) inUnit.set(unitKey(row.unit), (inUnit.get(unitKey(row.unit)) ?? 0) + 1);
  const unitOrder = (a: string, b: string) => (inUnit.get(b) ?? 0) - (inUnit.get(a) ?? 0) || a.localeCompare(b, "ru");
  return {
    projects: [...projects.values()].sort((a, b) => (a.day || "9999").localeCompare(b.day || "9999") || a.title.localeCompare(b.title, "ru", { numeric: true })),
    rows: list.sort((a, b) => unitOrder(unitKey(a.unit), unitKey(b.unit)) || b.total - a.total
      || (a.article || a.name).localeCompare(b.article || b.name, "ru", { numeric: true })),
  };
}

/** Сколько проекта строке не показано столбцом: «прочие». */
export const restOf = (row: ShortageRow, hidden: readonly ShortageProject[]) => round(hidden.reduce((sum, project) => sum + (row.cells.get(project.key)?.quantity ?? 0), 0));

const DIGIT = 7.4; // знак числа, 13 px
const LETTER = 6.4; // знак номера проекта в заголовке, 12 px
const PADDING = 12;
export interface ShortageFit { shown: number; item: number; total: number; column: number }
/** Что входит в блок шириной `box`: деталь — не меньше трети, «Всего», проекты; не все — последний столбец «прочие», чтобы
    строка складывалась в «Всего» на глаз и вбок ничего не уезжало. `all` — все проекты, с прокруткой целыми столбцами:
    число прижато вправо, и край блока отрезал бы ему хвост. Ширина не известна (0) — первые `PROJECTS_SHOWN`. */
export function shortageFit(box: number, { projects, rows }: ShortageTable, all: boolean): ShortageFit {
  const widest = (texts: string[], sign: number, from: number, to = 92) => Math.min(to, texts.reduce((most, text) => Math.max(most, Math.ceil(text.length * sign) + PADDING), from));
  const total = widest(rows.map((row) => `${number(row.total)} ${row.unit}`), DIGIT, 64, 120);
  const column = widest(rows.flatMap((row) => [...row.cells.values()].map((cell) => number(cell.quantity))), DIGIT, widest(projects.map((project) => project.title), LETTER, 50));
  const least = Math.max(126, Math.floor(box * 0.34));
  const cap = Math.min(projects.length, PROJECTS_SHOWN);
  if (box <= 0) return { shown: all ? projects.length : cap, item: least, total, column };
  const slots = Math.max(1, Math.floor((box - least - total) / column));
  if (all) return { shown: projects.length, item: least, total, column: projects.length > slots ? Math.floor(((box - least - total) / slots) * 100) / 100 : column };
  const shown = projects.length <= Math.min(slots, PROJECTS_SHOWN) ? projects.length : Math.min(cap, slots - 1);
  return { shown, item: box - total - column * (shown + (shown < projects.length ? 1 : 0)), total, column };
}

const number = (value: number) => String(value).replace(".", ",");
/** Перенос и табуляция в наименовании сломали бы строку таблицы. */
const plain = (text: string) => text.replace(/\s+/g, " ").trim();

/** «Копировать»: таблица через табуляцию, все проекты (и свёрнутые); чего проекту хватает — пустая ячейка. На доске включён
    отбор — первой строкой, какой: «Всего» тогда только по отобранным заявкам. */
export function shortageText({ projects, rows }: ShortageTable, filter = "") {
  const head = ["Артикул", "Наименование", "Ед.", "Всего", ...projects.map((project) => (project.day ? `${project.title} (${formatDayMonth(project.day)})` : project.title))];
  return [...(filter ? [[`Отбор: ${plain(filter)}`]] : []), head, ...rows.map((row) => [plain(row.article), plain(row.name), row.unit, number(row.total),
    ...projects.map((project) => { const cell = row.cells.get(project.key); return cell ? number(cell.quantity) : ""; })])]
    .map((cells) => cells.join("\t")).join("\n");
}
