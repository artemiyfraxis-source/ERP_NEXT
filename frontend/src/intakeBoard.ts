import type { ProjectAddressee } from "./api";
import { isPickup, needsTrack } from "./carriers";
import { notClosed } from "./ServerSaid";
import { projectDispatchStage, shipmentDispatchStage, stageRank } from "./dispatchStage";
import { actShares, lineGrns } from "./dispatchPositionRows";
import { formatDayMonth, formatNumber, NBSP } from "./format";
import { dispatchBoard, handedOf, kbKey, leftOf, num, packable, permittedPack, recentShipment, round2 } from "./intakeStages";
import type { DispatchShipment, IntakeRow } from "./productionIntakeApi";
import { readyForTrack } from "./ShipmentCard";
import { shipmentSearch } from "./shipmentSearch";
import { shipmentTitle } from "./shipmentTitle";
import { shopNow } from "./serverTime";

/* Доска «Приёмка с производства» (владелец 27.11, вариант «В»; 02.12 — «кто что делает»): карточка — проект или отправка
   на своей стадии. Здесь — чистая логика: из КБ в работе и отправок получаются карточки колонок со списком КБ, одним
   следующим действием роли зрителя и блоками «Менеджер» / «Склад» с тем, чего не хватает. Сроков и прогнозов на доске нет;
   роль — всегда роль («Менеджер», «Склад»), не имя человека. */

export type ColumnId = "production" | "accepted" | "packed" | "to_ship" | "shipped";
export const COLUMNS: ReadonlyArray<readonly [ColumnId, string]> = [
  ["production", "Производство"], ["accepted", "Принято"], ["packed", "Упаковано"], ["to_ship", "На отгрузку"], ["shipped", "Отгружено"],
];
/** Общий вид карточки колонки «Производство»: сдано цехом / в работе / ждёт запуска. Группы колонки — слова этапа КБ (`BoardCard.stage`). */
export type ProductionGroup = "handed" | "work" | "waiting";
/** Этапы КБ в порядке их хода, как в `ProjectStatus` (владелец 03.12: группы колонки «Производство» — наши статусы). */
const STAGE_ORDER = ["Новый", "В работе", "Готово", "ОТК", "ОТК пройден", "Принято складом", "Упаковано", "Отгружено"];
const stageOrder = (stage: string) => STAGE_ORDER.indexOf(stage);
/** «Новый» и всё, чего нет в списке этапов, свёрнуто: до «В работе» цеху ещё нечего сдавать. Группа, где есть сданное цехом и не принятое
 *  складом, открыта всегда по умолчанию — иначе приёмка спрятана. */
export const foldedByDefault = (stage: string, cards: BoardCard[] = []) => stageOrder(stage) < stageOrder("В работе") && !cards.some((card) => card.group === "handed");
/** Сколько КБ группы ждут приёмки (цех сдал, склад не принял) — для заголовка свёрнутой группы; остаток заказа сюда не входит. */
export const handedCount = (cards: BoardCard[]) => cards.reduce((sum, card) => sum + (card.group === "handed" ? card.kbRows.filter((row) => row.pill?.text === WAITING_PILL.text).length : 0), 0);
/** Карточка, открытая в окне, пропала после перезагрузки (КБ ушли на другой этап, id другой): тот же проект с теми же КБ, иначе тот же проект. */
export function refindCard(cards: BoardCard[], previous: BoardCard): BoardCard | null {
  if (previous.shipment || !previous.id.startsWith("p:")) return null;
  const same = cards.filter((card) => !card.shipment && card.project === previous.project);
  const had = new Set(previous.kbs.map((kb) => kb.item_index));
  return same.find((card) => card.kbs.some((kb) => had.has(kb.item_index))) ?? same.find((card) => card.column === previous.column) ?? same[0] ?? null;
}
/** Группы колонки «Производство»: по этапу, ближние к складу первыми (ОТК пройден, ОТК, Готово, В работе, Новый), неизвестные слова — в конце. */
export function productionGroups(cards: BoardCard[]): Array<{ stage: string; cards: BoardCard[] }> {
  const byStage = new Map<string, BoardCard[]>();
  for (const card of cards) if (card.column === "production") byStage.set(card.stage, [...(byStage.get(card.stage) ?? []), card]);
  return [...byStage].map(([stage, list]) => ({ stage, cards: list })).sort((a, b) => stageOrder(b.stage) - stageOrder(a.stage) || a.stage.localeCompare(b.stage, "ru"));
}
/** Сколько карточек колонка показывает сразу и сколько добавляет «ещё N». */
export const PAGE_SIZE = 20;

export type ActionId = "accept" | "pack" | "permit" | "make-pl" | "make-dn" | "fill" | "enter-upd" | "enter-upd-number" | "enter-upd-file"
  | "enter-track" | "ship";
export interface CardAction { id: ActionId; label: string; disabled?: boolean; note?: string; /** «permit»: КБ, ради которых открывают разрешения. */ items?: string[] }
export interface Blocker { text: string; who: string }
export interface BoardRights { canManage: boolean; canWarehouse: boolean; canDispatch: boolean }
export type Role = "manager" | "warehouse";
/** Чего не хватает карточке и чья это работа: чипы вида «адрес», «сформировать DN». */
export interface Todo { manager: string[]; warehouse: string[] }
export interface Pill { text: string; tone: "ok" | "warn" | "info" | "wait" }
/** Строка списка КБ на карточке: «КБ1 | 500 шт | ГРН | можно упаковать». */
export interface KbRow { index: string; name: string; qty: string; grns: string[]; pill: Pill | null; /** «недобор 994»: заявка просит больше, чем набрано. */ short?: string }

export interface BoardCard {
  id: string;
  column: ColumnId;
  group?: ProductionGroup;
  /** Этап КБ карточки производства («Готово», «В работе»…): по нему группы колонки; у остальных карточек пусто. */
  stage: string;
  /** КБ карточки производства, до которых цех дошёл (в работе или сдано): только их можно принять, в том числе досрочно. */
  started: IntakeRow[];
  project: string;
  customer: string;
  /** КБ карточки: для проекта — строки приёмки; для отправки — пусто (строки в `shipment.lines`). */
  kbs: IntakeRow[];
  shipment?: DispatchShipment;
  /** «КБ3 Жгут для …» / «КБ1 …, КБ2 …, КБ5 … и ещё 2» — подсказка строки КБ. */
  kbLine: string;
  /** Строка КБ на карточке — только номера: «КБ1–КБ41», «КБ1, КБ3, КБ5 · 3 КБ». */
  kbShort: string;
  /** Сколько КБ на карточке (для счётчиков колонки и групп). */
  kbCount: number;
  /** Список КБ с количеством, ГРН и состоянием — карточки «Цех сдал», «Принято», «Упаковано», «На отгрузку». */
  kbRows: KbRow[];
  /** Приглушённая строка под списком: «ещё 39 КБ в работе, цех их пока не сдавал». */
  more: string;
  /** «На отгрузку» — чем и с каким УПД уезжает («СДЭК · УПД № 635»); «Отгружено» — «отгружено 25.12». */
  brief: string;
  /** Отгружена, до закрытия нет только файла УПД: на доске такие — одной свёрнутой группой. */
  waitsFile?: boolean;
  todo: Todo;
  /** «На отгрузку»: данные есть, склад отгружает — зелёный блок. */
  shipReady: boolean;
  /** Отгруженная и закрытая: карточка в одну строку. */
  closed: boolean;
  /** Код PL — с «Упаковано». */
  code: string;
  blocker: Blocker | null;
  action: CardAction | null;
  /** Второе, не главное действие меню «⋯». */
  extra: CardAction[];
  /** Только для порядка карточек в колонке; на доске не показывается. */
  deadline: string | null;
  /** Данных не хватает — чип «Только с пробелами». */
  gaps: boolean;
  search: string;
  sortDay: string;
}

const norm = (text: string) => text.trim().toUpperCase();
const SHORT = 24;
/** Сколько строк КБ показывает карточка, где цех ещё ничего не сдал; остальные — «ещё N КБ». */
const KB_ROWS = 3;
const short = (name: string, limit = SHORT) => name.length > limit ? `${name.slice(0, limit - 1).trimEnd()}…` : name;

/** Все КБ с полными именами — подсказка строки КБ у отправок: «КБ1 Жгут…, КБ2 Кабель…». */
export function kbFull(items: Array<{ item_index: string; name: string }>): string {
  return [...new Map(items.map((item) => [item.item_index, item])).values()].map((item) => `${item.item_index} ${item.name}`.trim()).join(", ");
}

/** Имя КБ на карточке — целиком (владелец 02.12), двумя частями: общее начало имён карточки («Кабельная сборка АБВГ.002.») и
 *  своё («203.00») — оно и выделено. Общее кончается на пробеле, точке или дефисе; одно имя и одинаковые имена — без деления. */
export function nameParts(names: string[]): Array<{ same: string; own: string }> {
  const texts = names.map((name) => name.trim().replace(/\s+/g, " "));
  const whole = texts.map((own) => ({ same: "", own }));
  if (new Set(texts).size < 2) return whole;
  let at = 0;
  while (texts.every((text) => at < text.length && text[at] === texts[0][at])) at += 1;
  const cut = Math.max(...[" ", ".", "-"].map((mark) => at > 0 ? texts[0].lastIndexOf(mark, at - 1) : -1)) + 1;
  return cut && texts.every((text) => text.length > cut) ? texts.map((text) => ({ same: text.slice(0, cut), own: text.slice(cut) })) : whole;
}

/** Строка КБ: одна — с полным коротким именем, до трёх — «КБ1 Имя, КБ2 Имя», остальные — «и ещё N». */
export function kbSummary(items: Array<{ item_index: string; name: string }>): string {
  const unique = [...new Map(items.map((item) => [item.item_index, item])).values()];
  const shown = unique.slice(0, 3).map((item) => `${item.item_index} ${short(item.name, unique.length === 1 ? 44 : 20)}`.trim());
  return shown.join(", ") + (unique.length > 3 ? ` и ещё ${unique.length - 3}` : "");
}

/** КБ карточки без имён: подряд идущие номера — диапазоном «КБ1–КБ41», иначе до трёх через запятую; число КБ — когда
 *  список не говорит его сам («КБ1, КБ3, КБ5 · 3 КБ», «КБ1–КБ4, КБ7, КБ9… · 12 КБ»). */
export function kbCompact(items: Array<{ item_index: string }>): string {
  const unique = [...new Set(items.map((item) => item.item_index.trim()).filter(Boolean))];
  if (unique.length <= 1) return unique[0] ?? "";
  const parsed = unique.map((raw) => { const match = raw.match(/^(.*?)(\d+)$/); return { raw, prefix: match ? match[1] : raw, n: match ? Number(match[2]) : Number.NaN }; })
    .sort((a, b) => a.prefix.localeCompare(b.prefix, "ru") || (Number.isNaN(a.n) || Number.isNaN(b.n) ? a.raw.localeCompare(b.raw, "ru") : a.n - b.n));
  const parts: string[] = [];
  for (let start = 0; start < parsed.length;) {
    let end = start;
    while (end + 1 < parsed.length && !Number.isNaN(parsed[end].n) && parsed[end + 1].prefix === parsed[start].prefix && parsed[end + 1].n === parsed[end].n + 1) end += 1;
    if (end - start >= 2) parts.push(`${parsed[start].raw}–${parsed[end].raw}`);
    else for (let at = start; at <= end; at += 1) parts.push(parsed[at].raw);
    start = end + 1;
  }
  const shown = parts.length > 3 ? `${parts.slice(0, 3).join(", ")}…` : parts.join(", ");
  return parts.length === 1 || unique.length < 3 ? shown : `${shown} · ${unique.length} КБ`;
}

function deliveryText(source: { terms?: string | null; carrier?: string | null } | undefined): string {
  if (!source) return "доставка не выбрана";
  if (isPickup(source.carrier ?? "") || source.terms === "САМОВЫВОЗ") return "самовывоз";
  return source.carrier?.trim() || (source.terms === "ДОСТАВКА ТК" ? "ТК не выбрана" : "доставка не выбрана");
}

/** Слова сервера → кто вносит. Трек вписывает склад после УПД и ТК, «без УПД» разрешает уполномоченный по ПИН. */
const TRACK_GAP = "трек-номер";
const APPROVAL_GAP = "разрешение на отгрузку без УПД";
export function shipmentGaps(shipment: DispatchShipment): string[] {
  return [...new Set([...(shipment.missing_data ?? []), ...(shipment.missing_ship ?? [])])];
}
function whoFills(gaps: string[]): string {
  const others = gaps.filter((gap) => gap !== TRACK_GAP && gap !== APPROVAL_GAP);
  if (others.length) return "вносит склад или менеджер";
  if (gaps.includes(APPROVAL_GAP)) return "разрешает уполномоченный по ПИН";
  return "вписывает склад после УПД и ТК";
}

export function updGapAction(shipment: DispatchShipment): CardAction | null {
  const gaps = new Set(shipment.missing_ship ?? []);
  if (gaps.has("тип УПД")) return { id: "enter-upd", label: "Внести УПД…" };
  if (gaps.has("№ УПД")) return { id: "enter-upd-number", label: "Вписать № УПД…" };
  if (gaps.has("файл УПД")) return { id: "enter-upd-file", label: "Загрузить УПД…" };
  return null;
}

/** Слово сервера о пробеле → поле окна, где его вносят (подпись поля); пусто — поля нет (DN, PL, разрешение). */
const GAP_FIELD: Record<string, string> = {
  "условия доставки": "Способ доставки", "способ доставки": "Способ доставки", "организация": "Организация", "телефон получателя": "Телефон",
  "телефон": "Телефон", "перевозчик": "ТК", "адрес доставки": "Адрес", "адрес": "Адрес", "тип УПД": "УПД", "№ УПД": "№ УПД", "трек-номер": "Трек",
};
const UPD_WORDS = new Set(["тип УПД", "№ УПД", "файл УПД", "разрешение на отгрузку без УПД"]);
/** Когда ERP примет трек, если сейчас откажет (`_check_track`): «после УПД». Пусто — трек уже можно вписать, он есть или не нужен. */
export function trackWait(shipment: DispatchShipment): string {
  if (!needsTrack(shipment) || (shipment.track_number ?? "").trim() || !["Новая", "Собрана", "Упакована"].includes(shipment.status) || readyForTrack(shipment)) return "";
  if (shipment.status !== "Упакована") return "после упаковки";
  const others = shipmentGaps(shipment).filter((gap) => gap !== TRACK_GAP && !/^DN\b/i.test(gap));
  const upd = others.some((gap) => UPD_WORDS.has(gap)); const data = others.some((gap) => !UPD_WORDS.has(gap));
  return upd && data ? "после УПД и данных отправки" : upd ? "после УПД" : data ? "после данных отправки" : "";
}

/** Поле первого пробела отправки, которое можно заполнить прямо в окне. */
export function firstGapField(shipment: DispatchShipment): string | null {
  for (const gap of shipmentGaps(shipment)) if (GAP_FIELD[gap] && !(gap === TRACK_GAP && trackWait(shipment))) return GAP_FIELD[gap];
  return null;
}

/** Что мешает закрыть отгруженную отправку — правила закрытия (`Shipment.close`): № УПД, файл УПД, трек, дата отгрузки. */
export function closingGaps(shipment: DispatchShipment): string[] {
  const gaps: string[] = [];
  if (!shipment.upd_number.trim()) gaps.push("№ УПД");
  if (!shipment.upd_url || notClosed(shipment).length) gaps.push("файл УПД");  // приложен, но не УПД — это знает сервер
  if (needsTrack(shipment) && !(shipment.track_number ?? "").trim()) gaps.push("трек-номер");
  if (!shipment.shipped_at) gaps.push("дата отгрузки");
  return gaps;
}

/** Отправка до отгрузки: PL → DN → УПД → трек; блокер называет, чего нет и кто вносит. */
function shipmentMissing(shipment: DispatchShipment): { docs: string[]; gaps: string[] } {
  const gaps = shipmentGaps(shipment).filter((gap) => !/^DN\b/i.test(gap));
  const docs: string[] = [];
  if (!shipment.pl_number) docs.push("PL");
  else if (!shipment.dn_number) docs.push("DN");
  return { docs, gaps };
}
export function shipmentBlocker(shipment: DispatchShipment): Blocker | null {
  const { docs, gaps } = shipmentMissing(shipment);
  const list = [...docs, ...gaps];
  if (!list.length) return null;
  return { text: `нет: ${list.join(", ")}`, who: docs.length ? "формирует склад или менеджер" + (gaps.length ? "; данные вносит склад или менеджер" : "") : whoFills(gaps) };
}

/** Отгруженная, но не закрытая: ждёт того, что требует закрытие; кто вносит — по пробелу. */
export function closingBlocker(shipment: DispatchShipment): Blocker | null {
  const gaps = closingGaps(shipment);
  if (!gaps.length) return null;
  return { text: `не закрыта — нет: ${gaps.join(", ")}`, who: "закроется сама: " + (gaps.every((gap) => gap === "трек-номер") ? "вписывает склад" : gaps.includes("дата отгрузки") && gaps.length === 1 ? "дату исправляет руководитель" : "вносит склад или менеджер") };
}

/** Слово пробела от сервера → чип на карточке. «DN не сформирован» отдельно в чипы не идёт: DN — документ склада. */
const CHIP: Record<string, string> = {
  "условия доставки": "способ доставки", "телефон получателя": "телефон", "адрес доставки": "адрес", "перевозчик": "ТК",
  "разрешение на отгрузку без УПД": "разрешение без УПД",
};
/** Работа склада: трек и дата отгрузки; всё остальное из слов сервера — данные отправки, их вносит менеджер. */
const WAREHOUSE_GAPS = new Set(["трек-номер", "дата отгрузки"]);
const uniq = (list: string[]) => [...new Set(list)];
const byNumber = (a: string, b: string) => a.localeCompare(b, "ru", { numeric: true });
/** Пробелы по ролям: склад — трек, дата отгрузки; менеджер — способ доставки, ТК, адрес, получатель, телефон, УПД (тип, №, файл, разрешение). */
export function splitGaps(gaps: string[]): Todo {
  const real = gaps.filter((gap) => !/^DN\b/i.test(gap));
  return { manager: uniq(real.filter((gap) => !WAREHOUSE_GAPS.has(gap)).map((gap) => CHIP[gap] ?? gap)), warehouse: uniq(real.filter((gap) => WAREHOUSE_GAPS.has(gap))) };
}
const NO_TODO: Todo = { manager: [], warehouse: [] };

/** Единственный источник пробелов отправки для доски и таблицы «Данные отправок»: «Упакована» (не готова к отгрузке) — слова сервера
 *  (`missing_data` + `missing_ship`, без DN и без трека, пока ERP его не примет); «Отгружена» — правила закрытия; остальные стадии пробелов не показывают. */
export function stageGapWords(shipment: DispatchShipment): string[] {
  if (shipment.status === "Отгружена") return closingGaps(shipment);
  if (shipment.status === "Упакована" && !shipment.ready_to_ship) return shipmentGaps(shipment).filter((gap) => !/^DN\b/i.test(gap) && !(gap === TRACK_GAP && trackWait(shipment)));
  return [];
}
/** Слово пробела → ключ ячейки таблицы «Данные отправок»; без ячейки (разрешение, дата отгрузки) — пусто. */
const GAP_CELL: Record<string, string> = {
  "условия доставки": "terms", "способ доставки": "terms", "организация": "receiver", "телефон получателя": "phone", "телефон": "phone",
  "перевозчик": "carrier", "адрес доставки": "shipping_point", "адрес": "shipping_point", "тип УПД": "upd_type", "№ УПД": "upd_number",
  "файл УПД": "upd_url", "трек-номер": "track_number",
};
export interface GapCell { field: string | null; role: Role; word: string }
/** Пробелы отправки по ячейкам и ролям — и доска, и таблица читают только это. */
export function shipmentGapCells(shipment: DispatchShipment): GapCell[] {
  return stageGapWords(shipment).map((word) => ({ word, field: GAP_CELL[word] ?? null, role: WAREHOUSE_GAPS.has(word) ? "warehouse" as const : "manager" as const }));
}

export interface TodoBlock { role: Role; title: string; items: string[] }
export interface TodoView { blocks: TodoBlock[]; waiting: string[]; ready: boolean }
const ROLE_WAITING: Record<Role, string> = { manager: "ждём менеджера", warehouse: "ждём склад" };
/** «разрешить упаковку КБ2» на карточке уже сказано пилюлей «нет разрешения» в строке КБ. */
const PERMIT_TODO = "разрешить упаковку";
/** Действие, чья кнопка называет ровно это «чего не хватает»: блок из одной такой строки повторял бы кнопку. */
const SAID_BY: Partial<Record<ActionId, string>> = {
  "make-pl": "сформировать PL", "make-dn": "сформировать DN", "enter-upd": "тип УПД", "enter-upd-number": "№ УПД",
  "enter-upd-file": "файл УПД", "enter-track": "трек-номер",
};
/** Что показать на карточке зрителю: оба права — оба блока «Менеджер» / «Склад»; одно — свой блок, чужое — одной приглушённой
 *  строкой «ждём менеджера: …» без кнопки; прав нет — обе приглушённые строки. «На отгрузку» без пробелов — зелёный блок.
 *  Карточка не повторяется: что сказано пилюлей КБ или кнопкой, блоком не говорится. */
export function todoView(card: Pick<BoardCard, "todo" | "shipReady"> & Partial<Pick<BoardCard, "action">>, rights: Pick<BoardRights, "canManage" | "canWarehouse">): TodoView {
  const blocks: TodoBlock[] = []; const waiting: string[] = [];
  const said = card.action && !card.action.disabled ? SAID_BY[card.action.id] : undefined;
  for (const role of ["manager", "warehouse"] as const) {
    if (!card.todo[role].length) continue;
    const items = card.todo[role].filter((item) => !item.startsWith(PERMIT_TODO));
    if (role === "manager" ? rights.canManage : rights.canWarehouse) {
      if (items.length && !(items.length === 1 && items[0] === said)) blocks.push({ role, title: role === "warehouse" ? "Склад" : "Менеджер · внести", items });
    } else waiting.push(items.length ? `${ROLE_WAITING[role]}: ${items.join(", ")}` : ROLE_WAITING[role]);
  }
  return { blocks, waiting, ready: card.shipReady };
}

export interface BuildInput {
  rows: IntakeRow[];
  shipments: DispatchShipment[];
  addressees: Array<Pick<ProjectAddressee, "project" | "terms" | "carrier">>;
  rights: BoardRights;
  now?: Date;
}

const qtyText = (value: number, unit: string) => `${formatNumber(value)}${NBSP}${unit}`;

/** Строка КБ, где цех сдал по заданиям, а склад ещё не принял. */
export const WAITING_PILL: Pill = { text: "ждёт приёмки", tone: "info" };
/** Остаток заказа КБ на этапе «Готово» / «ОТК» / «ОТК пройден»: цех закончил, по заданиям не сдавал — принять можно, ничего не досрочно. */
export const OPEN_PILL: Pill = { text: "можно принять", tone: "wait" };
/** Остаток заказа КБ до «Готово»: цех ещё работает и ничего не сдал — склад может принять досрочно. */
export const EARLY_PILL: Pill = { text: "можно принять досрочно", tone: "wait" };

/** Количество строки КБ колонки «Производство» — те же числа, что в окне карточки: «Сдано цехом» (сдано и не принято),
 *  «Принято» из «Заказано», «Остаток» (заказано − принято). Остаток заказа под словом «сдал» не показывается (владелец 21.12:
 *  «сдали же 80, а пишет сдал 10»). `ready` — сколько можно принять сейчас по доске: показывается, только когда ни
 *  сданного, ни остатка заказа нет (принято из запаса без заказа, сдано сверх заказа). */
export function acceptRowText(kb: Pick<IntakeRow, "needed" | "accepted" | "delivered" | "stage" | "project_stage">, ready: number): { qty: string; pill: Pill } {
  const ordered = num(kb.needed); const accepted = num(kb.accepted); const handed = handedOf(kb); const left = leftOf(kb);
  const parts: string[] = [];
  if (handed > 0) parts.push(`сдано цехом ${formatNumber(handed)}`);
  if (ordered > 0) parts.push(accepted > 0 ? `принято ${formatNumber(accepted)} из ${formatNumber(ordered)}` : `заказано ${formatNumber(ordered)}`);
  else if (accepted > 0) parts.push(`принято ${formatNumber(accepted)}`);
  // Остаток виден, когда он не равен ни сданному (тогда сдано — это и есть остаток), ни заказу (ничего не принято — «заказано N»).
  if (left > 0 && left !== handed && left !== ordered) parts.push(`осталось ${formatNumber(left)}`);
  else if (handed <= 0 && left <= 0 && ready > 0) parts.push(`можно принять ${formatNumber(round2(ready))}`);
  // Внутри части пробелы неразрывные: узкая колонка переносит строку только между частями, не «из» / «1 000».
  return { qty: parts.map((part) => part.replace(/ /g, NBSP)).join(" · "), pill: handed > 0 ? WAITING_PILL : finished(kb) ? OPEN_PILL : EARLY_PILL };
}
/** КБ на этапе «Готово» и дальше (ОТК, ОТК пройден): цех работу закончил. */
function finished(kb: Pick<IntakeRow, "stage" | "project_stage">): boolean {
  return stageRank(projectDispatchStage((kb.stage || kb.project_stage || "").trim())) >= stageRank("ready");
}

/** Все карточки доски. Порядок внутри колонки: по сроку, «Отгружено» — по дате отгрузки, новые сверху. */
export function buildBoard({ rows, shipments, addressees, rights, now = shopNow() }: BuildInput): BoardCard[] {
  const board = dispatchBoard(rows, shipments, now);
  const cardOf = new Map(addressees.map((card) => [norm(card.project), card]));
  const cards: BoardCard[] = [];
  const nextDeadline = (list: IntakeRow[]) => list.map((kb) => kb.deadline).filter((day): day is string => Boolean(day)).sort()[0] ?? null;
  const byProject = new Map<string, IntakeRow[]>();
  for (const row of board.rows) byProject.set(row.project, [...(byProject.get(row.project) ?? []), row]);
  const projectSearch = (kbs: IntakeRow[]) => kbs.flatMap((kb) => [kb.project, kb.customer, kb.item_index, kb.name, kb.grn ?? "", ...(kb.acts ?? []).map((act) => act.grn),
    ...kb.tasks.map((task) => task.number)]).join(" ");
  const can = (role: Role) => role === "manager" ? rights.canManage : rights.canWarehouse;
  /** Первое по порядку действие, которое по праву зрителя ему доступно: чужая работа кнопки не даёт. */
  const mine = (candidates: Array<[Role, CardAction]>): CardAction | null => candidates.find(([role]) => can(role))?.[1] ?? null;

  // Производство и «Принято»: одна карточка на проект и стадию.
  for (const [project, kbs] of byProject) {
    const customer = kbs[0].customer;
    const piecesOf = (kb: IntakeRow) => board.pieces.get(kbKey(kb))!;
    const base = { stage: "", started: [] as IntakeRow[], project, customer, code: "", gaps: false, sortDay: "", closed: false, brief: "", more: "", shipReady: false, todo: NO_TODO };
    // Карточка — проект на этапе КБ: КБ проекта на разных этапах расходятся по своим группам. Приёмка — действие карточки, не группа:
    // всё, что можно принять, остаётся строкой КБ с кнопкой «Принять» на любом этапе; «ждёт приёмки» — только сданное цехом и не принятое.
    const inShop = kbs.filter((kb) => { const own = piecesOf(kb); return own.production > 0 || own.ready > 0 || own.waiting > 0; });
    const byStage = new Map<string, IntakeRow[]>();
    for (const kb of inShop) { const stage = (kb.stage || kb.project_stage || "").trim() || "Без этапа"; byStage.set(stage, [...(byStage.get(stage) ?? []), kb]); }
    for (const [stage, members] of byStage) {
      const handedKbs = members.filter((kb) => piecesOf(kb).ready > 0);
      const rest = members.filter((kb) => piecesOf(kb).ready <= 0);
      const working = members.some((kb) => piecesOf(kb).production > 0);
      const idle = (kb: IntakeRow) => piecesOf(kb).production > 0 ? "в работе" : "не начато";
      const restRow = (kb: IntakeRow): KbRow => ({ index: kb.item_index, name: kb.name, qty: idle(kb), grns: [], pill: null });
      const common = { ...base, id: `p:${project}:${stage}`, column: "production" as const, stage, started: members.filter((kb) => piecesOf(kb).production > 0 || piecesOf(kb).ready > 0), kbs: members, kbLine: kbSummary(members), kbShort: kbCompact(members), kbCount: members.length,
        blocker: null, deadline: nextDeadline(members), search: projectSearch(members) };
      if (handedKbs.length) {
        cards.push({ ...common, group: "handed",
          kbRows: handedKbs.map((kb) => ({ index: kb.item_index, name: kb.name, grns: [], ...acceptRowText(kb, piecesOf(kb).ready) })),
          more: rest.length > 0 ? `ещё ${rest.length} КБ в работе, цех их пока не сдавал` : "",
          action: rights.canWarehouse ? { id: "accept", label: `Принять ${handedKbs.length === 1 ? handedKbs[0].item_index : `${handedKbs.length} КБ`}…` } : null, extra: [] });
      } else {
        const early = rights.canWarehouse && members.some((kb) => piecesOf(kb).production > 0 && num(kb.remaining) > 0);
        cards.push({ ...common, group: working ? "work" : "waiting", kbRows: rest.slice(0, KB_ROWS).map(restRow),
          more: rest.length > KB_ROWS ? `ещё ${rest.length - KB_ROWS} КБ` : "", action: null, extra: early ? [{ id: "accept", label: "Принять досрочно…" }] : [] });
      }
    }
    const stock = kbs.filter((kb) => packable(kb) > 0);
    if (stock.length) {
      const allowed = (kb: IntakeRow) => permittedPack(kb) > 0 && Boolean(kb.good_id);
      const auto = (kb: IntakeRow) => Boolean((kb as IntakeRow & { pack_auto_allowed?: boolean }).pack_auto_allowed);
      const packNow = stock.filter(allowed);
      const blocked = stock.filter((kb) => !allowed(kb) && !auto(kb));
      const permit: CardAction = { id: "permit", label: "Разрешить упаковку…", items: blocked.map((kb) => kb.item_index) };
      const blocker: Blocker | null = blocked.length ? { text: `${blocked.map((kb) => kb.item_index).slice(0, 4).join(", ")}: нет разрешения упаковки`, who: "даёт менеджер" } : null;
      const candidates: Array<[Role, CardAction]> = [];
      if (packNow.length) candidates.push(["warehouse", { id: "pack", label: `Упаковать ${packNow.map((kb) => kb.item_index).slice(0, 3).join(", ")}${packNow.length > 3 ? " и др." : ""}…` }]);
      if (blocked.length) candidates.push(["manager", permit]);
      const action = mine(candidates);
      cards.push({ ...base, id: `p:${project}:accepted`, column: "accepted", kbs: stock, kbLine: kbSummary(stock), kbShort: kbCompact(stock), kbCount: stock.length,
        kbRows: stock.map((kb) => ({ index: kb.item_index, name: kb.name, qty: qtyText(packable(kb), kb.unit), grns: uniq(actShares(kb, shipments).map((share) => share.grn).filter(Boolean)),
          pill: blocked.includes(kb) ? { text: "нет разрешения", tone: "warn" as const } : { text: "можно упаковать", tone: "ok" as const } })),
        deadline: nextDeadline(stock), search: projectSearch(stock), blocker, action,
        todo: { manager: blocked.length ? [`разрешить упаковку ${kbCompact(blocked)}`] : [], warehouse: [] },
        // Менеджер разрешает; склад, которому кнопку не дали, всё равно может разрешить через «⋯» (владелец 27.11).
        extra: rights.canDispatch && blocked.length && action?.id !== "permit" ? [permit] : [] });
    }
  }

  // Отправки: стадия — по статусу и готовности; «Отгружено» — за 30 дней.
  for (const shipment of shipments) {
    const stage = shipment.status === "Собрана" && shipment.ready_to_ship ? "to_ship" : shipmentDispatchStage(shipment, "Принято складом");
    if (!stage || stage === "waiting" || stage === "production" || stage === "ready") continue;
    if (stage === "shipped" && !recentShipment(shipment, now)) continue;
    const projects = [...new Set(shipment.lines.map((line) => line.project))];
    // Строка с недобором остаётся на карточке, даже если в неё ничего не набрано: недобор виден, а не спрятан.
    const kbs = shipment.lines.filter((line) => num(line.picked) > 0 || num(line.shortage) > 0 || shipment.lines.every((other) => !(num(other.picked) > 0)));
    const column: ColumnId = stage === "accepted" ? "accepted" : stage;
    const closed = shipment.status === "Закрыта";
    const delivery = deliveryText(shipment);
    let blocker: Blocker | null = null; let action: CardAction | null = null; const extra: CardAction[] = [];
    let todo: Todo = NO_TODO; let shipReady = false; let brief = ""; let waitsFile = false;
    if (column === "accepted") {
      const picked = shipment.lines.some((line) => num(line.picked) > 0);
      if (!picked) {
        // «Новая» заявка, в которую ничего не набрано: PL сервер не выдаст — сначала набрать (окно упаковки).
        blocker = { text: "ничего не набрано", who: "набирает склад в окне упаковки" };
        todo = { manager: [], warehouse: ["набрать позиции"] };
        action = mine([["warehouse", { id: "pack", label: "Открыть упаковку…" }]]);
      } else {
        blocker = { text: "нет: PL — не сформирован", who: "формирует склад" };
        todo = { manager: [], warehouse: ["сформировать PL"] };
        action = mine([["warehouse", { id: "make-pl", label: "Сформировать PL" }]]);
      }
    } else if (column === "packed") {
      blocker = shipmentBlocker(shipment);
      const gaps = stageGapWords(shipment);
      const split = splitGaps(gaps);
      const docs = !shipment.pl_number ? ["сформировать PL"] : !shipment.dn_number ? ["сформировать DN"] : [];
      todo = { manager: split.manager, warehouse: [...docs, ...split.warehouse] };
      const upd = updGapAction(shipment);
      const dataGap = gaps.some((gap) => GAP_FIELD[gap] && !UPD_WORDS.has(gap) && gap !== "трек-номер");
      const candidates: Array<[Role, CardAction]> = [];
      if (!shipment.pl_number) candidates.push(["warehouse", { id: "make-pl", label: "Сформировать PL" }]);
      else if (!shipment.dn_number) candidates.push(["warehouse", { id: "make-dn", label: "Сформировать DN" }]);
      if (dataGap) candidates.push(["manager", { id: "fill", label: "Внести данные…" }]);
      else if (upd) candidates.push(["manager", upd]);
      if (needsTrack(shipment) && !(shipment.track_number ?? "").trim() && readyForTrack(shipment)) candidates.push(["warehouse", { id: "enter-track", label: "Вписать трек…" }]);
      action = mine(candidates);
    } else if (column === "to_ship") {
      shipReady = true;
      brief = [delivery, shipment.upd_number ? `УПД${NBSP}№${NBSP}${shipment.upd_number}` : ""].filter(Boolean).join(" · ");
      if (rights.canWarehouse) action = { id: "ship", label: "Отгрузить" };
      else if (rights.canManage) action = { id: "ship", label: "Отгрузить", disabled: true, note: "отгружает склад" };
    } else if (!closed) {
      blocker = closingBlocker(shipment);
      const missing = stageGapWords(shipment);
      todo = splitGaps(missing);
      waitsFile = missing.length === 1 && missing[0] === "файл УПД";
      brief = `отгружено ${shipment.shipped_at ? formatDayMonth(shipment.shipped_at) : "—"}`;
      const candidates: Array<[Role, CardAction]> = [];
      if (missing.includes("№ УПД")) candidates.push(["manager", !shipment.upd_type || shipment.upd_type === "БЕЗ УПД" ? { id: "enter-upd", label: "Внести УПД…" } : { id: "enter-upd-number", label: "Вписать № УПД…" }]);
      else if (missing.includes("файл УПД")) candidates.push(["manager", { id: "enter-upd-file", label: "Загрузить УПД…" }]);
      if (missing.includes("трек-номер")) candidates.push(["warehouse", { id: "enter-track", label: "Вписать трек…" }]);
      action = mine(candidates);
    }
    if (stage === "shipped" && !brief) brief = `отгружено ${shipment.shipped_at ? formatDayMonth(shipment.shipped_at) : "—"}`;
    const shipmentKbShort = (list: typeof kbs) => new Set(list.map((line) => `${line.project}\u0000${line.item_index}`)).size === 1 && list[0].name.trim() ? `${list[0].item_index} · ${list[0].name}` : kbCompact(list);
    // По порядку номеров: КБ ищут глазами, а строки отправки идут в порядке набора.
    const shown = column === "shipped" ? [] : [...kbs].sort((a, b) => byNumber(a.project, b.project) || byNumber(a.item_index, b.item_index));
    const kbRows: KbRow[] = shown.map((line) => ({
      index: `${projects.length > 1 ? `${line.project} ` : ""}${line.item_index}`, name: line.name, qty: qtyText(num(line.picked), line.unit), grns: lineGrns(line), pill: null,
      ...(num(line.shortage) > 0 && column !== "shipped" ? { short: `недобор ${formatNumber(num(line.shortage))}` } : {}),
    }));
    cards.push({
      id: `s:${shipment.id}`, column, project: projects.join(" + "), customer: shipment.customer, kbs: [], stage: "", started: [], shipment,
      kbLine: kbFull(kbs), kbShort: shipmentKbShort(kbs), closed, kbCount: new Set(shipment.lines.filter((line) => num(line.picked) > 0).map((line) => `${line.project}${line.item_index}`)).size,
      kbRows, more: "", brief, waitsFile, todo, shipReady, blocker, action, extra, deadline: shipment.deadline, gaps: Boolean(blocker),
      code: column === "accepted" ? "" : shipment.pl_number, search: [shipmentSearch(shipment).join(" "), shipment.customer, shipmentTitle(shipment)].join(" "),
      sortDay: shipment.shipped_at ?? "",
    });
  }

  const order = (a: BoardCard, b: BoardCard) => {
    if (a.column === "shipped") return b.sortDay.localeCompare(a.sortDay);
    if (a.deadline !== b.deadline) return !a.deadline ? 1 : !b.deadline ? -1 : a.deadline.localeCompare(b.deadline);
    return a.project.localeCompare(b.project, "ru", { numeric: true });
  };
  // Стабильно: колонка за колонкой.
  return cards.sort((a, b) => a.column === b.column ? order(a, b) : COLUMNS.findIndex(([id]) => id === a.column) - COLUMNS.findIndex(([id]) => id === b.column));
}

export interface BoardFilter { query: string; mine: boolean; gaps: boolean; customer: string }
export const NO_FILTER: BoardFilter = { query: "", mine: false, gaps: false, customer: "" };

export function matchesFilter(card: BoardCard, filter: BoardFilter): boolean {
  if (filter.mine && !(card.action && !card.action.disabled)) return false;
  if (filter.gaps && !card.gaps && !card.blocker) return false;
  if (filter.customer && card.customer !== filter.customer) return false;
  const words = filter.query.trim().toLowerCase().split(/\s+/).filter(Boolean);
  if (!words.length) return true;
  const text = card.search.toLowerCase();
  return words.every((word) => text.includes(word));
}

/** Окно приёмки для выбранных КБ: у сданных цехом — их штуки, у остальных поле пустое (досрочно — склад вписывает сам). */
export function acceptPlan(kbs: IntakeRow[], piecesReady: (kb: IntakeRow) => number): { rows: IntakeRow[]; quantities: Record<string, number | null>; blank: boolean } {
  const rows = kbs.filter((kb) => piecesReady(kb) > 0 || num(kb.remaining) > 0);
  return { rows, blank: false, quantities: Object.fromEntries(rows.map((kb) => [`${kb.project}\u0000${kb.item_index}`, piecesReady(kb) > 0 ? piecesReady(kb) : null])) };
}
/** КБ карточки, которые можно принять: сданные цехом, а если таких нет — все, что ещё можно принять досрочно. */
export function acceptable(card: BoardCard, piecesReady: (kb: IntakeRow) => number): IntakeRow[] {
  const ready = card.kbs.filter((kb) => piecesReady(kb) > 0);
  return ready.length ? ready : card.started.filter((kb) => num(kb.remaining) > 0);
}
