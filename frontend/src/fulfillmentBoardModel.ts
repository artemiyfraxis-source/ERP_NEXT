import type { FulfillmentArrival, FulfillmentLine, FulfillmentRequest } from "./api";
import { countLabel, formatDayMonth } from "./format";
import { serverDay, shopNow } from "./serverTime";
import { matchesWords } from "./DataTable";
import { absentMark, isOffBook } from "./FulfillmentBulkLots";
import { positionKey, positionStats } from "./fulfillmentShared";
import { openLines, PICKED_STAGES, projectOf, stageLabel, TO_PICK_STAGES } from "./FulfillmentPage";

/* Доски «Запросы на комплектацию» и «Выдача со списанием»: чистая логика. Заявка создаётся на КБ; карточка доски — проект
   в одной колонке (заявки проекта, попавшие в колонку), заявка без проекта — отдельная карточка. Колонка заявки выводится
   из статуса и строк; ничего не хранится — перезагрузка списка перестраивает доску. */

export type ColumnId = "notStarted" | "picking" | "waiting" | "toIssue" | "closed";
export interface ColumnInfo { id: ColumnId; title: string; hint: string; empty: string; context?: boolean }

/** Колонки одной доски «Комплектация и выдача» (владелец 08.12.2026, макет docs/design/kitting-one-2026-12-08). */
export const COLUMNS: ColumnInfo[] = [
  { id: "notStarted", title: "Не начата", hint: "сначала — просроченные и срочные", empty: "Новых заявок, где ничего не набрано, нет." },
  { id: "picking", title: "Набирается", hint: "что-то набрано, что-то ещё нет", empty: "Заявок в наборе нет." },
  { id: "waiting", title: "Ждёт поставки", hint: "всё оставшееся отмечено «нет на складе»", empty: "Всё, что набирается, есть на складе." },
  { id: "toIssue", title: "К выдаче", hint: "собрано или выдано частично", empty: "Здесь будут укомплектованные комплекты, готовые к выдаче." },
  { id: "closed", title: "Закрыто", hint: "за 30 дней", empty: "За 30 дней закрытых заявок нет.", context: true },
];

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

/** Название КБ внутри проекта (вторая часть НАЗНАЧЕНИЯ); у заявки без проекта — КБ из назначения («614К.1 / КБ2» → «КБ2»),
 *  иначе номер заявки. */
export const kbName = (request: FulfillmentRequest) => basePurpose(request).split(" · ")[1]
  || /(?:^|[\s/,·])(КБ)\s*-?\s*(\d+)\b/i.exec(basePurpose(request))?.slice(1).join("").toUpperCase() || request.number;

/** НАЗНАЧЕНИЕ без хвоста довыдачи: «708К.2 / КБ1 · Довыдача: недобор …» → «708К.2 / КБ1». Довыдача и её комплект читаются
 *  по одному назначению (прежний ответ сервера клал причину довыдачи в «название КБ»). */
export const basePurpose = (request: Pick<FulfillmentRequest, "purpose">) => String(request.purpose ?? "").replace(/\s*·\s*Довыдача:.*$/, "");

/** «708К.2 · КБ1» — как комплект называет доска; у довыдачи — «708К.2 · КБ1 · довыдача». */
export function kitTitle(request: FulfillmentRequest) {
  const parts = basePurpose(request).split(" · ");
  const title = parts.length > 1 ? `${parts[0].trim()} · ${kbName(request)}` : purposeTitle({ ...request, purpose: basePurpose(request) });
  return request.kind === "extra" ? `${title} · довыдача` : title;
}

/** «614К.1 · КБ2» из назначения заявки без проекта («614К.1 / КБ2», «614К.1 КБ2»); иначе само назначение, без него — номер.
 *  Обход 09.12: карточка писала «REQ.26.0000001 · REQ.26.0000001», а кладовщик ищет «614К.1 КБ2». */
export function purposeTitle(request: FulfillmentRequest) {
  const purpose = String(request.purpose ?? "").trim();
  const match = /^(.+?)\s*(?:\/|·|,)?\s*(КБ\s*-?\s*\d+)\b/i.exec(purpose);
  if (match && match[1].trim()) return `${match[1].trim()} · ${match[2].replace(/\s|-/g, "").toUpperCase()}`;
  // Одна КБ без проекта («КБ1») — номер заявки нужен, чтобы отличить карточки.
  if (/^КБ\s*-?\s*\d+$/i.test(purpose)) return `${request.number} · ${purpose.replace(/\s|-/g, "").toUpperCase()}`;
  return purpose || request.number;
}

/** Когда цех начинает по проекту: самый ранний плановый старт заданий его КБ («2026-12-08…»); без даты — пусто. */
export const workshopStartOf = (requests: FulfillmentRequest[]) =>
  requests.map((request) => request.workshop_start?.planned_start ?? "").filter(Boolean).sort()[0] ?? "";

// ---- дни ----------------------------------------------------------------------------------------------------------------

const DAY = /^(\d{4})-(\d{2})-(\d{2})/;
/** «2026-12-07T…» → «2026-12-07»; не дата — пусто. */
export const dayOf = (value?: string | null) => DAY.exec(value ?? "")?.[0] ?? "";
/** Сегодня по календарю цеха: сроки заявок — даты цеха, а не часов ПК. */
export const todayOf = (now: Date) => serverDay(now);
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

export const isOverdue = (request: FulfillmentRequest, now: Date) => !HANDED.includes(request.status) && dueTone(request.deadline, now) === "late";

// ---- колонки ------------------------------------------------------------------------------------------------------------

/** Колонка заявки на доске; `null` — на доске её нет (архив, отменена, старше 30 дней). */
export function columnOf(request: FulfillmentRequest, now: Date): { column: ColumnId } | null {
  const status = request.status;
  if (TO_PICK_STAGES.includes(status)) {
    if (waitingForSupply(request)) return { column: "waiting" };
    return { column: status === "Новая" && !touched(request) ? "notStarted" : "picking" };
  }
  if (PICKED_STAGES.includes(status)) return { column: "toIssue" };
  if (status === PARTLY) return { column: "toIssue" };
  // Старые строки до массового закрытия: выданы целиком, но ещё «КБ Выдана» / «КБ Возвращена» — в «Закрыто» без срока в 30 дней.
  // «КБ Выдана» уйдут в «Готово» при массовом закрытии (владелец 08.12.2026); до того по ним ещё возможен прежний возврат.
  if (status === "КБ Выдана" || status === "КБ Возвращена") return { column: "closed" };
  if (status === "Готово") {
    const closed = dayOf(request.at_closed ?? request.at_issued); // как подпись карточки: без даты закрытия — по дате выдачи
    return closed && daysBetween(closed, todayOf(now)) <= CLOSED_DAYS ? { column: "closed" } : null;
  }
  return null;
}

/** Статусы, которые человек видит как «Закрыто»: выдана целиком (владелец 08.12: полная выдача = закрыта) и старые строки
 *  «КБ Выдана» / «КБ Возвращена» до массового закрытия. */
export const CLOSED_STATUSES = ["Готово", "КБ Выдана", "КБ Возвращена"];

/** Одно слово состояния заявки везде — колонка доски, значок окна, архив, тексты окон (обход склада 09.12.2026):
 *  Не начата → Набирается → Ждёт поставки → К выдаче → Закрыто; отменённая — «Отменена». Хранимый статус не меняется. */
export function stateWord(request: FulfillmentRequest, now: Date = shopNow()): string {
  const place = columnOf(request, now);
  if (place) return COLUMNS.find((info) => info.id === place.column)?.title ?? request.status;
  if (CLOSED_STATUSES.includes(request.status)) return "Закрыто";
  if (request.status === "Отменена") return "Отменена";
  return stageLabel(request.status);
}

export interface BoardCard {
  id: string;
  column: ColumnId;
  /** Название проекта; пусто — заявка без проекта. */
  project: string;
  /** Заголовок «проект · КБ» (у заявки без проекта — из назначения); у довыдачи — «… · довыдача». */
  title: string;
  requests: FulfillmentRequest[];
  /** Самый ранний срок заявок карточки («ГГГГ-ММ-ДД»), пусто — срока нет. */
  deadline: string;
}

const byKb = (a: FulfillmentRequest, b: FulfillmentRequest) => kbName(a).localeCompare(kbName(b), "ru", { numeric: true }) || a.number.localeCompare(b.number, "ru", { numeric: true });

/** Доска: карточки по колонкам экрана; в колонке — срок раньше выше, без срока — внизу. */
export function buildBoard(requests: FulfillmentRequest[], now: Date): Record<ColumnId, BoardCard[]> {
  const out = {} as Record<ColumnId, BoardCard[]>;
  for (const info of COLUMNS) out[info.id] = [];
  const cards = new Map<string, BoardCard>();
  for (const request of requests) {
    const place = columnOf(request, now);
    if (!place) continue;
    const project = projectOf(request);
    // «Довыдача» на одном экране — отдельная карточка «<проект> · <КБ> · довыдача», даже в одной колонке с комплектом.
    const extra = request.kind === "extra";
    const id = `${place.column}:${extra ? `x:${request.id}` : project ? `p:${project}` : `r:${request.id}`}`;
    let card = cards.get(id);
    if (!card) {
      card = { id, column: place.column, project, title: extra ? kitTitle(request) : project || purposeTitle(request), requests: [], deadline: "" };
      cards.set(id, card);
      out[place.column].push(card);
    }
    card.requests.push(request);
    const day = dayOf(request.deadline);
    if (day && (!card.deadline || day < card.deadline)) card.deadline = day;
  }
  for (const list of Object.values(out)) {
    for (const card of list) {
      card.requests.sort(byKb);
      // «проект · КБ» (обход 09.12): КБ карточки в заголовке, длинный список — числом.
      if (card.project && !card.title.endsWith(" · довыдача")) card.title = `${card.project} · ${kbList(card.requests.map(kbName))}`;
    }
    list.sort((a, b) => (a.deadline || "9999").localeCompare(b.deadline || "9999") || a.title.localeCompare(b.title, "ru", { numeric: true }));
  }
  return out;
}

// ---- поиск и производные карточки ---------------------------------------------------------------------------------------

/** Поиск доски: слова — в номере, назначении, заявителе, стадии, артикуле и названии строки, ГРН. */
export function requestMatches(request: FulfillmentRequest, query: string) {
  if (!query.trim()) return true;
  const lines = (request.lines ?? []).flatMap((line) => [line.article, line.name, line.lot?.grn ?? ""]);
  return matchesWords([request.number, request.purpose, request.requester, request.status, stageLabel(request.status), stateWord(request), ...lines], query);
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

/** Счётчики КБ — в позициях (артикул + название + единица): деление строки по партиям позицию не умножает. */
export function kbRow(request: FulfillmentRequest): KbRow {
  const stats = positionStats(request.lines ?? []);
  return { request, kb: kbName(request), total: stats.total, done: stats.done, waiting: stats.waiting, absent: stats.absent };
}

export function progressOf(requests: FulfillmentRequest[]) {
  const rows = requests.map(kbRow);
  return { total: rows.reduce((s, r) => s + r.total, 0), done: rows.reduce((s, r) => s + r.done, 0), absent: rows.reduce((s, r) => s + r.absent, 0) };
}

/** КБ с полностью закрытыми строками (то, что можно отметить «Укомплектован»). */
export const completeRows = (rows: KbRow[]) => rows.filter((row) => row.waiting + row.absent === 0);

/** «2 позиции, 3 партии» (обход 26.12, KIT-16): позиция — одна, сколько бы партий её ни закрывало; партии — только когда их
 *  другое число. */
export function positionsText(lines: FulfillmentLine[]) {
  const positions = positionStats(lines).total;
  const lots = new Set(lines.flatMap((line) => (line.lot ? [line.lot.id] : []))).size;
  return countLabel(positions, ["позиция", "позиции", "позиций"]) + (lots > 0 && lots !== positions ? `, ${countLabel(lots, ["партия", "партии", "партий"])}` : "");
}

/** Найденное на складе — позициями КБ, а не строками: `full` — нашлись все её открытые строки, `partial` — только часть. */
export function foundPositions(requests: FulfillmentRequest[], lineIds: Iterable<string>) {
  const ids = new Set(lineIds);
  const out = { full: 0, partial: 0 };
  for (const request of requests) {
    const groups = new Map<string, FulfillmentLine[]>();
    for (const line of openLines(request)) groups.set(positionKey(line), [...(groups.get(positionKey(line)) ?? []), line]);
    for (const lines of groups.values()) {
      const hit = lines.filter((line) => ids.has(line.id)).length;
      if (hit) out[hit === lines.length ? "full" : "partial"] += 1;
    }
  }
  return out;
}

/** «Проект отменён», а заявка на доске осталась (обход 26.12, PRJ-07); прежний сервер поля не присылал — не отменён. */
export const projectCancelled = (request: FulfillmentRequest) => (request as FulfillmentRequest & { project_cancelled?: boolean | null }).project_cancelled === true;

// ---- «Выдать на N шт» ---------------------------------------------------------------------------------------------------

/** Штук, которые можно выдать сейчас: «набрано на» минус уже выданное; 0 — нечего или КБ без количества. */
export function portionMax(request: FulfillmentRequest) {
  if (request.kb_quantity == null || !PORTION_STAGES.includes(request.status)) return 0;
  return Math.max(0, (request.pieces_covered ?? 0) - (request.pieces_issued ?? 0));
}
export const portionable = (request: FulfillmentRequest) => portionMax(request) > 0;
/** «Вернуть на склад…»: заявка «Готово» или «Выдана частично» и есть строка, по которой ещё не всё выданное вернулось
 *  (годное + брак возвращён + брак не возвращён); старые «КБ Выдана» — прежним «Комплект вернулся…». */
export const returnable = (request: FulfillmentRequest) =>
  ["Готово", PARTLY].includes(request.status) && (request.lines ?? []).some((line) =>
    Number(line.issued) - Number(line.returned_good ?? 0) - Number(line.defective_returned ?? 0) - Number(line.defective_missing ?? 0) > 0.000001);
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
    // «Закрыть остаток»: шкала от исходной КБ — «выдано 5 из 20», а не «5 из 5» (обход склада 09.12).
    request, kb: kbName(request), total: request.remainder_closed?.kb_quantity ?? request.kb_quantity, issued: request.pieces_issued ?? 0,
    covered: Math.max(request.pieces_covered ?? 0, request.pieces_issued ?? 0), delivered: request.ready_pieces ?? null,
  };
}

/** «КБ1, КБ2» или «5 КБ» — перечень в одну строку. */
export function kbList(names: string[], limit = 3) {
  return names.length <= limit ? names.join(", ") : `${names.length} КБ`;
}

/** Из двух приходов — лучший: будущая дата важнее просроченной; среди будущих ожидаемая дата поставщика важнее плановой,
 *  затем ранняя; среди просроченных — тот же порядок видов, затем самая свежая. */
function betterArrival(a: FulfillmentArrival | null, b: FulfillmentArrival | null) {
  if (!a || !b) return a ?? b;
  if (Boolean(a.overdue) !== Boolean(b.overdue)) return a.overdue ? b : a;
  if (a.kind !== b.kind) return a.kind === "expected" ? a : b;
  return (b.date < a.date) === !a.overdue ? b : a;
}

/** Подпись прихода в «Ждёт поставки»: «приход ~ДД.ММ», «план ~ДД.ММ», «срок прошёл ДД.ММ» (будущих дат нет — решает
 *  сервер по дню цеха, не браузер); нет даты — «срок не известен». */
export function arrivalLabel(arrival: FulfillmentArrival | null | undefined) {
  const day = dayOf(arrival?.date);
  if (!arrival || !day) return { text: "срок не известен", late: false, title: "" };
  const title = arrival.source ? `Ожидаемая поставка по ${arrival.source}` : "Ожидаемая поставка";
  if (arrival.overdue) return { text: `срок прошёл ${formatDayMonth(day)}`, late: true, title: `${title}: дата уже прошла, новой нет` };
  return { text: `${arrival.kind === "planned" ? "план" : "приход"} ~${formatDayMonth(day)}`, late: false, title };
}

/** Нужное и единица для строки блока «Нет на складе». */
export function absentPositions(requests: FulfillmentRequest[]) {
  const groups = new Map<string, { name: string; qty: number; unit: string; arrival: FulfillmentArrival | null }>();
  for (const request of requests) {
    for (const line of openLines(request)) {
      if (absentMark(line) === null) continue;
      const key = `${line.article}|${line.name}|${line.unit}`;
      const item = groups.get(key) ?? { name: line.name || line.article, qty: 0, unit: line.unit, arrival: null };
      item.arrival = betterArrival(item.arrival, line.arrival ?? null);
      item.qty = Math.round((item.qty + Number(line.requirement) - (Number(line.reserved) || 0)) * 1000) / 1000;
      groups.set(key, item);
    }
  }
  return [...groups.values()];
}

/** «Выдана частично», а часть строк ещё открыта (ждёт ГРН или «нет на складе»): комплект выдан не весь и добирается. */
export const waitsAfterPortions = (request: FulfillmentRequest) => request.status === PARTLY && openLines(request).length > 0;

/** Заявки, которым есть чего ждать: «Набирается», «Ждёт поставки» и выданные частично с открытыми строками (сервер —
 *  `shortage.being_picked`, общие случаи — `fulfillmentColumn.cases.json`). */
export const countedOf = (board: Record<ColumnId, BoardCard[]>) => [
  ...[...board.picking, ...board.waiting].flatMap((card) => card.requests),
  ...board.toIssue.flatMap((card) => card.requests).filter(waitsAfterPortions)];

export interface OpenPosition { name: string; qty: number; unit: string; absent: boolean; arrival: FulfillmentArrival | null }
/** Позиции, которых КБ ещё не хватает: что осталось добрать (потребность минус резерв) и отмечено ли «нет на складе». */
export function openPositions(requests: FulfillmentRequest[]): OpenPosition[] {
  const groups = new Map<string, OpenPosition>();
  for (const request of requests) {
    for (const line of openLines(request)) {
      const key = `${line.article}|${line.name}|${line.unit}`;
      const item = groups.get(key) ?? { name: line.name || line.article, qty: 0, unit: line.unit, absent: true, arrival: null };
      item.qty = Math.round((item.qty + Number(line.requirement) - (Number(line.reserved) || 0)) * 1000) / 1000;
      if (absentMark(line) === null) item.absent = false;
      item.arrival = betterArrival(item.arrival, line.arrival ?? null);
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

// ---- «Заказчик» ----------------------------------------------------------------------------------------------------------

export const NO_CUSTOMER = "Без заказчика";
/** Заказчик проекта заявки; проекта нет в плане производства — «Без заказчика». */
export const customerOf = (request: FulfillmentRequest) => request.customer?.trim() || NO_CUSTOMER;
/** Заказчики в списке (по алфавиту, «Без заказчика» последним); выбранный остаётся в списке, даже если заявок уже нет. */
export function customerOptions(requests: FulfillmentRequest[], selected = "") {
  const names = new Set(requests.map(customerOf));
  if (selected) names.add(selected);
  const named = [...names].filter((name) => name !== NO_CUSTOMER).sort((a, b) => a.localeCompare(b, "ru"));
  return names.has(NO_CUSTOMER) ? [...named, NO_CUSTOMER] : named;
}
/** Пустой выбор — все заказчики. */
export const customerMatches = (request: FulfillmentRequest, selected: string) => !selected || customerOf(request) === selected;

// ---- «Довыдача», срок, чипы одного экрана -------------------------------------------------------------------------------

const EXTRA_DONE = ["Готово", "Отменена"];
/** Причина довыдачи: хвост НАЗНАЧЕНИЯ «… · Довыдача: <причина>». */
export const extraReason = (request: FulfillmentRequest) => /Довыдача:\s*(.*)$/.exec(String(request.purpose ?? ""))?.[1]?.trim() ?? "";
/** Одна КБ: то же назначение без хвоста довыдачи, либо тот же проект и то же имя КБ (в назначении комплекта может быть ещё «· Жгут …»). */
const sameKit = (a: FulfillmentRequest, b: FulfillmentRequest) =>
  basePurpose(a) === basePurpose(b) || (Boolean(projectOf(a)) && projectOf(a) === projectOf(b) && kbName(a) === kbName(b));
/** Открытая довыдача, добавленная к КБ `main` того же проекта (та же КБ по названию). */
export function openExtraFor(main: FulfillmentRequest, all: FulfillmentRequest[]) {
  return all.find((item) => item.kind === "extra" && item.id !== main.id && !EXTRA_DONE.includes(item.status)
    && sameKit(item, main));
}
/** Основной комплект, к которому открыта довыдача. */
export const mainOfExtra = (extra: FulfillmentRequest, all: FulfillmentRequest[]) =>
  all.find((item) => item.kind !== "extra" && sameKit(item, extra));
/** «довыдача: N поз.» — позиций в открытой довыдаче. */
export const extraPositions = (extra: FulfillmentRequest) => positionStats(extra.lines ?? []).total;

/** Цех уже должен начинать, а комплект ещё не в цехе. */
export function workshopWaits(request: FulfillmentRequest, now: Date) {
  const start = dayOf(request.workshop_start?.planned_start);
  const column = columnOf(request, now)?.column;
  return Boolean(start) && start <= todayOf(now) && (column === "notStarted" || column === "picking" || column === "waiting" || column === "toIssue");
}

export type ChipId = "late" | "workshop" | "supply" | "partly" | "extra";
export const CHIPS: Array<{ id: ChipId; label: string }> = [
  { id: "late", label: "Просрочено" }, { id: "workshop", label: "Цех ждёт" }, { id: "supply", label: "Ждут поставки" },
  { id: "partly", label: "Выдано частично" }, { id: "extra", label: "Довыдачи" },
];
/** Заявки, которые отбирает чип. */
export function chipTest(id: ChipId, now: Date): (request: FulfillmentRequest) => boolean {
  switch (id) {
    case "late": return (request) => isOverdue(request, now);
    case "workshop": return (request) => workshopWaits(request, now);
    case "supply": return (request) => columnOf(request, now)?.column === "waiting" || waitsAfterPortions(request);
    case "partly": return (request) => request.status === PARTLY;
    case "extra": return (request) => request.kind === "extra" && !EXTRA_DONE.includes(request.status);
  }
}

export type StartGroup = "overdue" | "wait" | "due" | "near" | "later" | "undated";
export const START_GROUPS: Array<{ id: StartGroup; title: string }> = [
  { id: "overdue", title: "Просрочено" }, { id: "wait", title: "Цех ждёт" }, { id: "due", title: "Срок в ближайшие 2 дня" },
  { id: "near", title: "Цех начинает в ближайшие 3 дня" }, { id: "later", title: "Позже" }, { id: "undated", title: "Дата цеха не задана" },
];
/** Группа колонок «Не начата» и «К выдаче»: срок прошёл; цех уже должен начинать; срок заявки — сегодня или через 1–2 дня
 *  (обход 26.12, KIT-20: стояла под «Позже», когда цех даты не назначил); цех начнёт в ближайшие 3 дня; позже; даты цеха нет. */
export function startGroup(card: BoardCard, now: Date): StartGroup {
  const tone = dueTone(card.deadline, now);
  if (tone === "late") return "overdue";
  const start = dayOf(workshopStartOf(card.requests));
  const diff = start ? daysBetween(todayOf(now), start) : null;
  if (diff !== null && diff <= 0) return "wait";
  if (tone === "soon") return "due";
  return diff === null ? "undated" : diff <= 3 ? "near" : "later";
}
