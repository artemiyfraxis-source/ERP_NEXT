import type { FulfillmentLine, FulfillmentRequest } from "./api";
import { matchesWords } from "./DataTable";
import { absentMark, isOffBook } from "./FulfillmentBulkLots";
import { openLines, partlyIssuable, PICKED_STAGES, projectOf, stageLabel, TO_PICK_STAGES } from "./FulfillmentPage";

/* Доски «Запросы на комплектацию» и «Выдача со списанием»: чистая логика. Заявка создаётся на КБ; карточка доски — проект
   в одной колонке (заявки проекта, попавшие в колонку), заявка без проекта — отдельная карточка. Колонка заявки выводится
   из статуса и строк; ничего не хранится — перезагрузка списка перестраивает доску. */

export type BoardMode = "pick" | "give";
export type ColumnId = "notStarted" | "picking" | "waiting" | "picked" | "toIssue" | "inShop" | "returned" | "closed";
export interface ColumnInfo { id: ColumnId; title: string; hint: string; empty: string; context?: boolean }

export const COLUMNS: Record<BoardMode, ColumnInfo[]> = {
  pick: [
    { id: "notStarted", title: "Не начата", hint: "сначала — кому раньше в цех", empty: "Новых заявок, где ничего не набрано, нет." },
    { id: "picking", title: "Набирается", hint: "что-то набрано, что-то ещё нет", empty: "Заявок в наборе нет." },
    { id: "waiting", title: "Ждёт поставки", hint: "набрано всё, что есть на складе", empty: "Здесь будут заявки, где всё оставшееся отмечено «нет на складе»." },
    { id: "picked", title: "Укомплектован", hint: "набрано полностью — на выдачу", empty: "Укомплектованных заявок нет." },
  ],
  give: [
    { id: "picking", title: "Набирается", hint: "ещё не готово к выдаче", empty: "Заявок в наборе нет.", context: true },
    { id: "toIssue", title: "К выдаче", hint: "укомплектованные комплекты", empty: "Здесь будут укомплектованные комплекты, готовые к выдаче." },
    { id: "inShop", title: "В цехе", hint: "выдано, возврат не оформлен", empty: "Здесь будут выданные в цех комплекты." },
    { id: "returned", title: "Возвращено", hint: "остатки ждут разноски на склад", empty: "Здесь будут возвраты из цеха, которые надо разнести." },
    { id: "closed", title: "Закрыто", hint: "за 30 дней", empty: "За 30 дней закрытых заявок нет.", context: true },
  ],
};

export const PAGE_SIZE = 20;
const CLOSED_DAYS = 30;
const AT_HANDOUT = "Готов к выдаче";
export const PARTLY = "Выдана частично";
/** Статусы, после которых срок заявки уже не горит. */
const HANDED = ["КБ Выдана", "КБ Возвращена", "Готово", "Отменена"];
/** Статусы, из которых сервер выдаёт «на N шт» (PORTION_FROM). */
const PORTION_STAGES = ["Новая", "Недоукомплектован", "Укомплектован", AT_HANDOUT, PARTLY];

/** Что-то набрано: строка закрыта партией или отметкой «есть, не заведено». */
export const touchedLine = (line: FulfillmentLine) => Boolean(line.lot) || isOffBook(line);
export const touched = (request: FulfillmentRequest) => (request.lines ?? []).some(touchedLine);

/** «Ждёт поставки»: идёт набор, остались открытые строки и все они отмечены «нет на складе». */
export function waitingForSupply(request: FulfillmentRequest) {
  if (!TO_PICK_STAGES.includes(request.status)) return false;
  const open = openLines(request);
  return open.length > 0 && open.every((line) => absentMark(line) !== null);
}

/** Название КБ внутри проекта (вторая часть НАЗНАЧЕНИЯ), иначе номер заявки. */
export const kbName = (request: FulfillmentRequest) => String(request.purpose ?? "").split(" · ")[1] || request.number;

/** Когда цех начинает по проекту: самый ранний плановый старт заданий его КБ («2026-12-08…»); без даты — пусто. */
export const workshopStartOf = (requests: FulfillmentRequest[]) =>
  requests.map((request) => request.workshop_start?.planned_start ?? "").filter(Boolean).sort()[0] ?? "";

// ---- дни ----------------------------------------------------------------------------------------------------------------

const DAY = /^(\d{4})-(\d{2})-(\d{2})/;
/** «2026-12-07T…» → «2026-12-07»; не дата — пусто. */
export const dayOf = (value?: string | null) => DAY.exec(value ?? "")?.[0] ?? "";
/** Сегодня по часам зрителя, «ГГГГ-ММ-ДД». */
export const todayOf = (now: Date) => `${now.getFullYear()}-${String(now.getMonth() + 1).padStart(2, "0")}-${String(now.getDate()).padStart(2, "0")}`;
/** Целых дней от `from` до `to` («ГГГГ-ММ-ДД»); положительное — `to` позже. */
export function daysBetween(from: string, to: string) {
  const parse = (value: string) => { const [y, m, d] = value.split("-").map(Number); return Date.UTC(y, m - 1, d); };
  return Math.round((parse(to) - parse(from)) / 86_400_000);
}

export type DueTone = "late" | "soon" | "";
/** Чип срока: красный — срок прошёл, янтарный — не позже чем через 2 дня. */
export function dueTone(deadline: string | null | undefined, now: Date): DueTone {
  const day = dayOf(deadline);
  if (!day) return "";
  const diff = daysBetween(todayOf(now), day);
  return diff < 0 ? "late" : diff <= 2 ? "soon" : "";
}

export type DeadlineGroup = "overdue" | "near" | "later";
export const DEADLINE_GROUPS: Array<{ id: DeadlineGroup; title: string }> = [
  { id: "overdue", title: "Просрочено" }, { id: "near", title: "Ближайшие 3 дня" }, { id: "later", title: "Позже" },
];
/** Группа колонки «Не начата»: просрочено, ближайшие 3 дня (включая сегодня), позже; без срока — «Позже». */
export function deadlineGroup(deadline: string | null | undefined, now: Date): DeadlineGroup {
  const day = dayOf(deadline);
  if (!day) return "later";
  const diff = daysBetween(todayOf(now), day);
  return diff < 0 ? "overdue" : diff <= 3 ? "near" : "later";
}

export const isOverdue = (request: FulfillmentRequest, now: Date) => !HANDED.includes(request.status) && dueTone(request.deadline, now) === "late";

// ---- колонки ------------------------------------------------------------------------------------------------------------

/** Подгруппа внутри колонки: заявки разных подгрупп одного проекта — разные карточки. */
export type Bucket = "" | "handout" | "part" | "soon" | "idle";

/** Колонка и подгруппа заявки на доске; `null` — на доске этого экрана её нет (архив, отменена, старше 30 дней). */
export function columnOf(mode: BoardMode, request: FulfillmentRequest, now: Date): { column: ColumnId; bucket: Bucket } | null {
  const status = request.status;
  if (mode === "pick") {
    // «Выдана частично»: часть штук в цехе, остальное добирается — на экране набора она в наборе.
    if (status === PARTLY) return { column: "picking", bucket: "" };
    if (TO_PICK_STAGES.includes(status)) {
      if (waitingForSupply(request)) return { column: "waiting", bucket: "" };
      return { column: status === "Новая" && !touched(request) ? "notStarted" : "picking", bucket: "" };
    }
    if (PICKED_STAGES.includes(status)) return { column: "picked", bucket: status === AT_HANDOUT ? "handout" : "" };
    return null;
  }
  if (TO_PICK_STAGES.includes(status)) {
    if (partlyIssuable(request)) return { column: "picking", bucket: "part" };
    return { column: "picking", bucket: status === "Новая" && !touched(request) ? "idle" : "soon" };
  }
  if (PICKED_STAGES.includes(status)) return { column: "toIssue", bucket: "" };
  if (status === "КБ Выдана" || status === PARTLY) return { column: "inShop", bucket: "" };
  if (status === "КБ Возвращена") return { column: "returned", bucket: "" };
  if (status === "Готово") {
    const closed = dayOf(request.at_closed);
    return closed && daysBetween(closed, todayOf(now)) <= CLOSED_DAYS ? { column: "closed", bucket: "" } : null;
  }
  return null;
}

export interface BoardCard {
  id: string;
  column: ColumnId;
  bucket: Bucket;
  /** Название проекта; пусто — заявка без проекта. */
  project: string;
  /** Заголовок: проект или номер заявки. */
  title: string;
  requests: FulfillmentRequest[];
  /** Самый ранний срок заявок карточки («ГГГГ-ММ-ДД»), пусто — срока нет. */
  deadline: string;
}

const byKb = (a: FulfillmentRequest, b: FulfillmentRequest) => kbName(a).localeCompare(kbName(b), "ru", { numeric: true }) || a.number.localeCompare(b.number, "ru", { numeric: true });

/** Доска: карточки по колонкам экрана; в колонке — срок раньше выше, без срока — внизу. */
export function buildBoard(mode: BoardMode, requests: FulfillmentRequest[], now: Date): Record<ColumnId, BoardCard[]> {
  const out = {} as Record<ColumnId, BoardCard[]>;
  for (const info of COLUMNS[mode]) out[info.id] = [];
  const cards = new Map<string, BoardCard>();
  for (const request of requests) {
    const place = columnOf(mode, request, now);
    if (!place) continue;
    const project = projectOf(request);
    const id = `${place.column}:${place.bucket}:${project ? `p:${project}` : `r:${request.id}`}`;
    let card = cards.get(id);
    if (!card) {
      card = { id, column: place.column, bucket: place.bucket, project, title: project || request.number, requests: [], deadline: "" };
      cards.set(id, card);
      out[place.column].push(card);
    }
    card.requests.push(request);
    const day = dayOf(request.deadline);
    if (day && (!card.deadline || day < card.deadline)) card.deadline = day;
  }
  for (const list of Object.values(out)) {
    for (const card of list) card.requests.sort(byKb);
    list.sort((a, b) => (a.deadline || "9999").localeCompare(b.deadline || "9999") || a.title.localeCompare(b.title, "ru", { numeric: true }));
  }
  return out;
}

// ---- поиск и производные карточки ---------------------------------------------------------------------------------------

/** Поиск доски: слова — в номере, назначении, заявителе, стадии, артикуле и названии строки, ГРН. */
export function requestMatches(request: FulfillmentRequest, query: string) {
  if (!query.trim()) return true;
  const lines = (request.lines ?? []).flatMap((line) => [line.article, line.name, line.lot?.grn ?? ""]);
  return matchesWords([request.number, request.purpose, request.requester, request.status, stageLabel(request.status), ...lines], query);
}

export interface KbRow {
  request: FulfillmentRequest;
  kb: string;
  total: number;
  done: number;
  /** Открытые строки, ждущие ГРН (без отметки «нет на складе»). */
  waiting: number;
  absent: number;
}

export function kbRow(request: FulfillmentRequest): KbRow {
  const open = openLines(request);
  const absent = open.filter((line) => absentMark(line) !== null).length;
  const total = (request.lines ?? []).length;
  return { request, kb: kbName(request), total, done: total - open.length, waiting: open.length - absent, absent };
}

export function progressOf(requests: FulfillmentRequest[]) {
  const rows = requests.map(kbRow);
  return { total: rows.reduce((s, r) => s + r.total, 0), done: rows.reduce((s, r) => s + r.done, 0), absent: rows.reduce((s, r) => s + r.absent, 0) };
}

/** КБ с полностью закрытыми строками (то, что можно отметить «Укомплектован»). */
export const completeRows = (rows: KbRow[]) => rows.filter((row) => row.waiting + row.absent === 0);

// ---- «Выдать на N шт» ---------------------------------------------------------------------------------------------------

/** Штук, которые можно выдать сейчас: «набрано на» минус уже выданное; 0 — нечего или КБ без количества. */
export function portionMax(request: FulfillmentRequest) {
  if (request.kb_quantity == null || !PORTION_STAGES.includes(request.status)) return 0;
  return Math.max(0, (request.pieces_covered ?? 0) - (request.pieces_issued ?? 0));
}
export const portionable = (request: FulfillmentRequest) => portionMax(request) > 0;
/** «Выдать на N шт…» главная кнопка у комплекта, готового к выдаче или уже выдававшегося частями. */
export const portionPrimary = (request: FulfillmentRequest) => [...PICKED_STAGES, PARTLY].includes(request.status);
/** «Сдано больше, чем выдано» ещё без подтверждения: штук. */
export const overReportOf = (request: FulfillmentRequest) => Math.max(0, request.over_reported ?? 0);

export interface PieceRow {
  request: FulfillmentRequest;
  kb: string;
  total: number;
  issued: number;
  covered: number;
  /** Сдано цехом; null — не читалось. */
  delivered: number | null;
}
/** Строка с шкалой штук у КБ, у которой есть количество; иначе null — карточка рисует позиции. */
export function pieceRow(request: FulfillmentRequest): PieceRow | null {
  if (request.kb_quantity == null) return null;
  return {
    request, kb: kbName(request), total: request.kb_quantity, issued: request.pieces_issued ?? 0,
    covered: Math.max(request.pieces_covered ?? 0, request.pieces_issued ?? 0), delivered: request.ready_pieces ?? null,
  };
}

/** «КБ1, КБ2» или «5 КБ» — перечень в одну строку. */
export function kbList(names: string[], limit = 3) {
  return names.length <= limit ? names.join(", ") : `${names.length} КБ`;
}

/** Нужное и единица для строки блока «Нет на складе». */
export function absentPositions(requests: FulfillmentRequest[]) {
  const groups = new Map<string, { name: string; qty: number; unit: string }>();
  for (const request of requests) {
    for (const line of openLines(request)) {
      if (absentMark(line) === null) continue;
      const key = `${line.article}|${line.name}|${line.unit}`;
      const item = groups.get(key) ?? { name: line.name || line.article, qty: 0, unit: line.unit };
      item.qty = Math.round((item.qty + Number(line.requirement) - (Number(line.reserved) || 0)) * 1000) / 1000;
      groups.set(key, item);
    }
  }
  return [...groups.values()];
}

/** Последняя отметка «нет на складе» среди открытых строк. */
export function lastAbsentDay(requests: FulfillmentRequest[]) {
  let last = "";
  for (const request of requests) for (const line of openLines(request)) {
    const day = dayOf(absentMark(line)?.at);
    if (day > last) last = day;
  }
  return last;
}
