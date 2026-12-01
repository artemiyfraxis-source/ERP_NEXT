import type { ProjectAddressee, ProjectForecast } from "./api";
import { isPickup, needsTrack } from "./carriers";
import { shipmentDispatchStage } from "./dispatchStage";
import { formatDayMonth } from "./format";
import { isoDay } from "./Gantt";
import { dispatchBoard, kbKey, num, packable, permittedPack, recentShipment, round2 } from "./intakeStages";
import type { DispatchShipment, IntakeRow } from "./productionIntakeApi";
import { readyForTrack } from "./ShipmentCard";
import { readiness } from "./shippingCells";
import { shipmentGroupKey, shipmentSequence } from "./ShipmentGroupHeader";
import { shipmentSearch } from "./shipmentSearch";
import { shipmentTitle } from "./shipmentTitle";

/* Доска «Приёмка с производства» (владелец 27.11, вариант «В»): карточка — проект или отправка на своей стадии.
   Здесь — чистая логика: из КБ в работе и отправок получаются карточки колонок, каждая со строкой «кто это», одним
   следующим действием и строкой «почему нельзя дальше» (что именно не внесено и кто вносит). Без количеств и без «ОТГ». */

export type ColumnId = "production" | "accepted" | "packed" | "to_ship" | "shipped";
export const COLUMNS: ReadonlyArray<readonly [ColumnId, string]> = [
  ["production", "Производство"], ["accepted", "Принято"], ["packed", "Упаковано"], ["to_ship", "На отгрузку"], ["shipped", "Отгружено"],
];
export type ProductionGroup = "production" | "waiting";
export const GROUPS: ReadonlyArray<readonly [ProductionGroup, string]> = [["production", "В производстве"], ["waiting", "В ожидании"]];
/** Сколько карточек колонка показывает сразу и сколько добавляет «ещё N». */
export const PAGE_SIZE = 20;
const HOT_DAYS = 3;

export type ActionId = "accept" | "pack" | "permit" | "make-pl" | "make-dn" | "fill" | "enter-upd" | "enter-upd-number" | "enter-upd-file"
  | "enter-track" | "ship";
export interface CardAction { id: ActionId; label: string; disabled?: boolean; note?: string }
export interface Blocker { text: string; who: string }
/** Короткая строка карточки («нет файла УПД», «сдано цехом 12»); `title` — полная фраза и кто вносит. */
export interface CardStatus { text: string; tone: "warn" | "danger" | ""; title?: string }
/** Чип срока: красный — срок прошёл, жёлтый — осталось ≤ 3 дней; в остальных случаях чипа нет. */
export interface DueChip { text: string; tone: "danger" | "warn"; title: string }
export interface BoardRights { canManage: boolean; canWarehouse: boolean; canDispatch: boolean }

export interface BoardCard {
  id: string;
  column: ColumnId;
  group?: ProductionGroup;
  project: string;
  customer: string;
  /** КБ карточки: для проекта — строки приёмки; для отправки — пусто (строки в `shipment.lines`). */
  kbs: IntakeRow[];
  shipment?: DispatchShipment;
  /** «КБ3 Жгут для …» / «КБ1 …, КБ2 …, КБ5 … и ещё 2» — подсказка строки КБ. */
  kbLine: string;
  /** Строка КБ на карточке — только номера: «КБ1–КБ41», «КБ1, КБ3, КБ5 · 3 КБ». */
  kbShort: string;
  /** Строка под КБ — только когда чего-то нет или есть что важное; пусто — ничего не печатаем. */
  status: CardStatus[];
  /** Чип срока в шапке карточки — только горящий или прошедший срок. */
  due: DueChip | null;
  /** Отгруженная и закрытая: карточка в одну строку. */
  closed: boolean;
  /** «СДЭК · срок 02.12», «самовывоз · срок —», «СДЭК · отгружено 27.11». */
  deliveryLine: string;
  /** Код PL — с «Упаковано». */
  code: string;
  /** «отгрузка 1 из 2», только когда у проекта несколько живых отправок. */
  sequence: string;
  /** Прогноз готовности по плану цеха («Производство»); `late` — позже срока. */
  forecast: { ready: string; late: boolean } | null;
  /** Что цех сдал и ещё что важно на карточке («сдано цехом 12»). */
  note: string;
  blocker: Blocker | null;
  /** «✓ всё заполнено» / «✓ закрыта»: у карточки нечего вносить. */
  okText: string;
  action: CardAction | null;
  /** Второе, не главное действие меню «⋯». */
  extra: CardAction[];
  deadline: string | null;
  /** Данных не хватает — чип «Только с пробелами». */
  gaps: boolean;
  search: string;
  sortDay: string;
}

const norm = (text: string) => text.trim().toUpperCase();
const SHORT = 24;
const short = (name: string, limit = SHORT) => name.length > limit ? `${name.slice(0, limit - 1).trimEnd()}…` : name;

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

/** Слово пробела → короткое «нет …» на карточке (полные слова — в подсказке и в окне). */
const GAP_SHORT: Record<string, string> = {
  "тип УПД": "УПД", "№ УПД": "№ УПД", "файл УПД": "файла УПД", "трек-номер": "трека", "дата отгрузки": "даты отгрузки",
  "адрес доставки": "адреса", "адрес": "адреса", "условия доставки": "способа доставки", "способ доставки": "способа доставки",
  "организация": "организации", "телефон получателя": "телефона", "телефон": "телефона", "перевозчик": "ТК",
  "разрешение на отгрузку без УПД": "разрешения без УПД",
};
export function missingText(gaps: string[]): string {
  const words = [...new Set(gaps.map((gap) => GAP_SHORT[gap] ?? gap))];
  // Нет самого УПД — «№» и «файл» к нему не добавляем.
  const shown = words.includes("УПД") ? words.filter((word) => word !== "№ УПД" && word !== "файла УПД") : words;
  return `нет ${shown.join(", ")}`;
}

/** Срок, который стоит показать на карточке: прошёл — красным, через ≤ 3 дня — жёлтым; иначе ничего. */
export function dueChip(deadline: string | null | undefined, now = new Date()): DueChip | null {
  if (!deadline) return null;
  const day = deadline.slice(0, 10);
  const limit = new Date(now); limit.setDate(limit.getDate() + HOT_DAYS);
  if (day < isoDay(now)) return { text: `срок ${formatDayMonth(day)}`, tone: "danger", title: "Срок прошёл" };
  if (day <= isoDay(limit)) return { text: `срок ${formatDayMonth(day)}`, tone: "warn", title: `До срока ${HOT_DAYS} дня или меньше` };
  return null;
}

function deliveryText(source: { terms?: string | null; carrier?: string | null } | undefined): string {
  if (!source) return "доставка не выбрана";
  if (isPickup(source.carrier ?? "") || source.terms === "САМОВЫВОЗ") return "самовывоз";
  return source.carrier?.trim() || (source.terms === "ДОСТАВКА ТК" ? "ТК не выбрана" : "доставка не выбрана");
}
const dueText = (deadline: string | null | undefined) => `срок ${deadline ? formatDayMonth(deadline) : "—"}`;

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
/** Поле первого пробела отправки, которое можно заполнить прямо в окне. */
export function firstGapField(shipment: DispatchShipment): string | null {
  for (const gap of shipmentGaps(shipment)) if (GAP_FIELD[gap]) return GAP_FIELD[gap];
  return null;
}

/** Что мешает закрыть отгруженную отправку — правила закрытия (`Shipment.close`): № УПД, файл УПД, трек, дата отгрузки. */
export function closingGaps(shipment: DispatchShipment): string[] {
  const gaps: string[] = [];
  if (!shipment.upd_number.trim()) gaps.push("№ УПД");
  if (!shipment.upd_url) gaps.push("файл УПД");
  if (needsTrack(shipment) && !shipment.track_number.trim()) gaps.push("трек-номер");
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

export interface BuildInput {
  rows: IntakeRow[];
  shipments: DispatchShipment[];
  addressees: Array<Pick<ProjectAddressee, "project" | "terms" | "carrier">>;
  /** Прогноз цеха по проектам (`/api/shipping/forecast`); без него карточки «Производства» остаются без строки прогноза. */
  forecasts?: Record<string, ProjectForecast>;
  rights: BoardRights;
  now?: Date;
}

/** Все карточки доски. Порядок внутри колонки: по сроку (просроченные выше), «Отгружено» — по дате отгрузки, новые сверху. */
export function buildBoard({ rows, shipments, addressees, forecasts = {}, rights, now = new Date() }: BuildInput): BoardCard[] {
  const board = dispatchBoard(rows, shipments, now);
  const cardOf = new Map(addressees.map((card) => [norm(card.project), card]));
  const cards: BoardCard[] = [];
  const live = shipments.filter((shipment) => ["Новая", "Собрана", "Упакована"].includes(shipment.status));
  const sequences = shipmentSequence(live.flatMap((shipment) => shipment.lines.map((line) => ({ project: line.project, shipment }))));
  const nextDeadline = (list: IntakeRow[]) => list.map((kb) => kb.deadline).filter((day): day is string => Boolean(day)).sort()[0] ?? null;
  const byProject = new Map<string, IntakeRow[]>();
  for (const row of board.rows) byProject.set(row.project, [...(byProject.get(row.project) ?? []), row]);
  const projectSearch = (kbs: IntakeRow[]) => kbs.flatMap((kb) => [kb.project, kb.customer, kb.item_index, kb.name, kb.grn ?? "", ...(kb.acts ?? []).map((act) => act.grn),
    ...kb.tasks.map((task) => task.number)]).join(" ");

  // Производство и «Принято»: одна карточка на проект и стадию.
  for (const [project, kbs] of byProject) {
    const customer = kbs[0].customer;
    const piecesOf = (kb: IntakeRow) => board.pieces.get(kbKey(kb))!;
    const delivery = deliveryText(cardOf.get(norm(project)));
    const base = { project, customer, code: "", sequence: "", gaps: false, sortDay: "", forecast: null, closed: false };
    for (const [group] of [["production"], ["waiting"]] as const) {
      const here = kbs.filter((kb) => group === "production" ? piecesOf(kb).production > 0 || piecesOf(kb).ready > 0 : piecesOf(kb).waiting > 0);
      if (!here.length) continue;
      const handed = round2(here.reduce((sum, kb) => sum + Math.max(num(kb.delivered) - num(kb.accepted), 0), 0));
      const acceptable = here.filter((kb) => piecesOf(kb).ready > 0 || (group === "production" && num(kb.remaining) > 0));
      const forecast = readiness([project], forecasts, nextDeadline(here));
      const status: CardStatus[] = [];
      if (group === "production" && handed > 0) status.push({ text: `сдано цехом ${handed}`, tone: "" });
      if (forecast?.late) status.push({ text: `прогноз ${formatDayMonth(forecast.ready)} — позже срока`, tone: "danger", title: "По плану цеха проект будет готов позже срока" });
      // Принять сданное — следующий шаг склада; досрочная приёмка (цех ещё ничего не сдал) — в «⋯» и в окне.
      const accept: CardAction = { id: "accept", label: "Принять на склад…" };
      const canAccept = group === "production" && rights.canWarehouse && acceptable.length > 0;
      const handedNow = acceptable.some((kb) => piecesOf(kb).ready > 0);
      cards.push({ ...base, id: `p:${project}:${group}`, column: "production", group, kbs: here, kbLine: kbSummary(here), kbShort: kbCompact(here),
        deliveryLine: `${delivery} · ${dueText(nextDeadline(here))}`, note: group === "waiting" ? "ждёт запуска в цех" : handed > 0 ? `сдано цехом ${handed}` : "цех пока ничего не сдал",
        blocker: null, okText: "", deadline: nextDeadline(here), due: dueChip(nextDeadline(here), now), status, search: projectSearch(here), forecast,
        action: canAccept && handedNow ? accept : null, extra: canAccept && !handedNow ? [{ id: "accept", label: "Принять досрочно…" }] : [] });
    }
    const stock = kbs.filter((kb) => packable(kb) > 0);
    if (stock.length) {
      const packNow = stock.filter((kb) => permittedPack(kb) > 0 && kb.good_id);
      const blocked = stock.filter((kb) => !(permittedPack(kb) > 0 && kb.good_id) && !(kb as IntakeRow & { pack_auto_allowed?: boolean }).pack_auto_allowed);
      const permit: CardAction = { id: "permit", label: "Разрешить упаковку…" };
      const blocker: Blocker | null = blocked.length ? { text: `${blocked.map((kb) => kb.item_index).slice(0, 4).join(", ")}: нет разрешения упаковки`, who: "даёт менеджер или склад" } : null;
      cards.push({ ...base, id: `p:${project}:accepted`, column: "accepted", kbs: stock, kbLine: kbSummary(stock), kbShort: kbCompact(stock), deliveryLine: `${delivery} · ${dueText(nextDeadline(stock))}`,
        note: "", okText: "", deadline: nextDeadline(stock), due: dueChip(nextDeadline(stock), now), search: projectSearch(stock), blocker,
        status: blocker ? [{ text: `нет разрешения упаковки: ${kbCompact(blocked)}`, tone: "warn", title: `${blocker.text} — ${blocker.who}` }] : [],
        action: rights.canDispatch && packNow.length ? { id: "pack", label: `Упаковать ${packNow.map((kb) => kb.item_index).slice(0, 3).join(", ")}${packNow.length > 3 ? " и др." : ""}…` }
          : rights.canDispatch && blocked.length ? permit : null,
        extra: rights.canDispatch && blocked.length && packNow.length ? [permit] : [] });
    }
  }

  // Отправки: стадия — по статусу и готовности; «Отгружено» — за 30 дней.
  for (const shipment of shipments) {
    const stage = shipment.status === "Собрана" && shipment.ready_to_ship ? "to_ship" : shipmentDispatchStage(shipment, "Принято складом");
    if (!stage || stage === "waiting" || stage === "production" || stage === "ready") continue;
    if (stage === "shipped" && !recentShipment(shipment, now)) continue;
    const projects = [...new Set(shipment.lines.map((line) => line.project))];
    const first = projects[0] ?? "";
    const kbs = shipment.lines.filter((line) => num(line.picked) > 0 || shipment.lines.every((other) => !(num(other.picked) > 0)));
    const column: ColumnId = stage === "accepted" ? "accepted" : stage;
    const closed = shipment.status === "Закрыта";
    const trackWord = shipment.track_number.trim() ? ` · трек ${shipment.track_number.trim()}` : "";
    const delivery = deliveryText(shipment);
    let blocker: Blocker | null = null; let action: CardAction | null = null; const extra: CardAction[] = []; let okText = "";
    let statusText = "";
    if (column === "accepted") {
      const picked = shipment.lines.some((line) => num(line.picked) > 0);
      if (!picked) {
        // «Новая» заявка, в которую ничего не набрано: PL сервер не выдаст — сначала набрать (окно упаковки).
        blocker = { text: "ничего не набрано", who: "набирает склад или менеджер в окне упаковки" };
        statusText = "ничего не набрано";
        if (rights.canDispatch) action = { id: "pack", label: "Открыть упаковку…" };
      } else {
        blocker = { text: "нет: PL — не сформирован", who: "формирует склад или менеджер" };
        statusText = "нет PL";
        if (rights.canDispatch) action = { id: "make-pl", label: "Сформировать PL" };
      }
    } else if (column === "packed") {
      blocker = shipmentBlocker(shipment);
      const { docs, gaps } = shipmentMissing(shipment);
      if (blocker) statusText = missingText([...docs, ...gaps]);
      const upd = updGapAction(shipment);
      if (rights.canDispatch) {
        if (!shipment.pl_number) action = { id: "make-pl", label: "Сформировать PL" };
        else if (!shipment.dn_number) action = { id: "make-dn", label: "Сформировать DN" };
        else if (upd) action = upd;
        else if (needsTrack(shipment) && !shipment.track_number.trim() && readyForTrack(shipment)) action = { id: "enter-track", label: "Вписать трек…" };
        else if (firstGapField(shipment)) action = { id: "fill", label: "Заполнить данные…" };
      }
    } else if (column === "to_ship") {
      okText = "всё заполнено — можно отгружать";
      if (rights.canWarehouse) action = { id: "ship", label: "Отгрузить" };
      else if (rights.canManage) action = { id: "ship", label: "Отгрузить", disabled: true, note: "отгружает склад" };
    } else {
      if (closed) okText = "закрыта";
      else {
        blocker = closingBlocker(shipment);
        if (!blocker) okText = "закроется сама";
        const missing = closingGaps(shipment);
        if (missing.length) statusText = missingText(missing);
        if (rights.canDispatch) {
          if (missing.includes("№ УПД")) action = !shipment.upd_type || shipment.upd_type === "БЕЗ УПД" ? { id: "enter-upd", label: "Внести УПД…" } : { id: "enter-upd-number", label: "Вписать № УПД…" };
          else if (missing.includes("файл УПД")) action = { id: "enter-upd-file", label: "Загрузить УПД…" };
          else if (missing.includes("трек-номер")) action = { id: "enter-track", label: "Вписать трек…" };
        }
      }
    }
    const sequence = sequences.get(shipmentGroupKey({ project: first, shipment })) ?? "";
    const live = ["Новая", "Собрана", "Упакована"].includes(shipment.status);
    const [position, total] = sequence.split(" из ");
    cards.push({
      id: `s:${shipment.id}`, column, project: projects.join(" + "), customer: shipment.customer, kbs: [], shipment,
      kbLine: kbSummary(kbs), kbShort: kbCompact(kbs), closed, due: stage === "shipped" ? null : dueChip(shipment.deadline, now),
      status: statusText && blocker ? [{ text: statusText, tone: "warn", title: `${blocker.text} — ${blocker.who}` }] : [],
      deliveryLine: stage === "shipped" ? `${delivery} · отгружено ${shipment.shipped_at ? formatDayMonth(shipment.shipped_at) : "—"}`
        : `${delivery}${trackWord} · ${dueText(shipment.deadline)}`,
      code: column === "accepted" ? "" : shipment.pl_number, sequence: live && Number(total) > 1 ? `отгрузка ${position} из ${total}` : "",
      note: "", forecast: null, blocker, okText, action, extra, deadline: shipment.deadline, gaps: Boolean(blocker),
      search: [shipmentSearch(shipment).join(" "), shipment.customer, shipmentTitle(shipment)].join(" "),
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

export interface BoardFilter { query: string; mine: boolean; gaps: boolean; hot: boolean; customer: string }
export const NO_FILTER: BoardFilter = { query: "", mine: false, gaps: false, hot: false, customer: "" };

export function isHot(card: BoardCard, now = new Date()): boolean {
  if (!card.deadline || card.column === "shipped") return false;
  const limit = new Date(now); limit.setDate(limit.getDate() + HOT_DAYS);
  return card.deadline.slice(0, 10) <= isoDay(limit);
}

export function matchesFilter(card: BoardCard, filter: BoardFilter, now = new Date()): boolean {
  if (filter.mine && !(card.action && !card.action.disabled)) return false;
  if (filter.gaps && !card.gaps && !card.blocker) return false;
  if (filter.hot && !isHot(card, now)) return false;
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
  return ready.length ? ready : card.kbs.filter((kb) => num(kb.remaining) > 0);
}
