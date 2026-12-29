import { useEffect, useLayoutEffect, useMemo, useRef, useState, type CSSProperties, type FormEvent, type ReactNode } from "react";
import { fulfillmentApi, UnknownResultError, type FulfillmentCandidate, type FulfillmentFound, type FulfillmentFoundItem, type FulfillmentFoundLot, type FulfillmentLine, type FulfillmentLot, type FulfillmentRequest, type FulfillmentScanResult, type FulfillmentTakeItem } from "./api";
import { matchesWords } from "./DataTable";
import { absentMark, bindPosition, bulkApi, BulkLotsPanel, isOffBook, OffBookQtyPopover, type BulkPosition } from "./FulfillmentBulkLots";
import { latinKeys, qty, scanLike, versionsOf } from "./FulfillmentPick";
import { formatQty, unitConflict } from "./format";
import { matchLabelText } from "./stockCandidates";
import { CorrectUnitWindow, canCorrectUnit } from "./FulfillmentUnitFix";
import { CardMenu } from "./IntakeBoardView";
import type { Tone } from "./statusTone";
import { CLOSED_STATUSES, kbName } from "./fulfillmentBoardModel";
import { closedLine, LotPicker, projectOf } from "./FulfillmentPage";
import { positionKey, positionStats } from "./fulfillmentShared";
import { printOneLabel, useCanPrintLot } from "./FulfillmentLotPrint";
import { accept, choose, codesOf, dropNotes, giveElsewhere, isOn, isPending, noticeGone, pump, undoScan, useKitSession, type KitSession } from "./kitScan";
import { focusScan, leaveButton, layerOver, useScanAnywhere } from "./scanHandoff";
import "./fulfillmentBoard.css";

/* Набор проекта одной таблицей (обход склада 09.12.2026, макет 02-nabor-proekta): строки по местам хранения — как идти
   по складу; одна кнопка «Взять отмеченные (N)» в закреплённой строке.
   Скан (обход 26.12.2026) — один на окно и на доску: где бы ни стоял фокус, коробка сразу встаёт в резерв этого заказа, в
   ответе «отменить»; этому заказу не нужна — вопрос, отдать ли её заказу, который её ждёт. Галочки ставит только человек:
   снятая остаётся снятой, что бы ни ответил склад.
   «Весь заказ» (владелец 10.12.2026): ОДНА строка на позицию по всем КБ заказа (артикул, наименование и единица те же) —
   «Нужно» и «Взято» суммой; одно «Взять» или «Выбрать…» резервирует всем КБ, которые её ждут, КБ по порядку, каждой
   своей строкой (сервер `take-items`, всё или ничего). Каждая КБ заказа — свой узкий столбец: сколько ей нужно на фоне
   цвета состояния (см. `kbCell`), раскладка словами — в подсказке ячейки. Место и позиция закреплены слева, «Берём» и
   «⋯» — справа: при 18–30 КБ вбок прокручивается только середина. Вкладки КБ остаются построчными (карточка заявки).
   Узко (критика 22.12.2026, K1: на 1366 закреплённая «Берём» закрывала «похожий артикул — проверьте»): когда таблица
   целиком не входит, порядок другой — сначала то, по чему берут («Осталось», «ГРН»), потом КБ и остальные числа, а
   предупреждение стоит в самой ячейке «Берём», под кнопкой. На широком экране — прежний порядок и столбец «Примечание». */

type Pair = { request: FulfillmentRequest; line: FulfillmentLine };

export interface KitRow {
  item: FulfillmentFoundItem;
  /** Ждущие строки позиции (КБ по порядку) и взятые — для «⋯»: «Снять резерв» по КБ и ГРН, отметки. */
  waiting: Pair[];
  picked: Pair[];
  place: string;
  /** Площадка (ЦАР / ЖУК): «2B4» без неё неоднозначно. */
  site: string;
  /** Состояние строки одним словом и его тон («найдено», «похоже — проверьте», «не хватает: КБ4 — 50 м», …). */
  state: string;
  /** Тихая вторая часть состояния — почему так: «по наименованию», «тот же артикул», «похожий артикул». */
  why: string;
  tone: Tone;
  /** Примечание в строке (не состояние — его несут цвета КБ): «похоже по наименованию — проверьте», «есть, не заведено».
      Начинается с сомнения (`check`), если оно есть. */
  note: string;
  /** Что проверить глазами до того, как взять: «похожий артикул — проверьте». Пусто — сомнений нет. */
  check: string;
  /** Остальное примечание — без `check`: «не хватает 906 шт», «отмечено «нет на складе»». */
  rest: string;
  /** «Взять» без выбора: у позиции есть точные партии (`take` > 0). */
  takeable: boolean;
  /** Порядок обхода: 0 — найдено/похоже (по месту), 1 — ждёт, 2 — набрано, 3 — всё выдано. */
  order: number;
  /** Строки КБ, которых сервер набора уже не читает: на полке выдачи и закрытые. Набрать в них нечего — только показать. */
  shelved: Pair[];
  /** «Нужно», «Взято» и «Осталось» по всем КБ окна — и выданным: «Нужно» равно сумме столбцов КБ. */
  need: number;
  taken: number;
  left: number;
  /** КБ строки по порядку окна. */
  kbs: string[];
  /** Почему взять нечего, хотя партия есть: занята, вся уже в этом заказе. Пусто — партии просто не нашлось. */
  reason: string;
  /** Что делает кнопка строки: взять · выбрать похожую · исправить единицу · «есть, не заведено» · ничего. */
  action: RowAction;
}
export type RowAction = "take" | "pick" | "unit" | "offbook" | "";

/** Набор этих заявок закончен: ни взять, ни снять резерв (сервер откажет) — только показать. Прежний ответ «найдено» их не
    содержит, новый (F06) — содержит (`kbs[]` с `closed`), и тогда сервер их уже сложил. */
const isShelved = (request: FulfillmentRequest) => request.status === "Готов к выдаче" || CLOSED_STATUSES.includes(request.status);
/** Сколько строка закрыла: целиком — вся потребность (как `taken` сервера), иначе — что выдано или в резерве. */
const lineTaken = (line: FulfillmentLine) => (closedLine(line) || lineIssued(line) ? num(line.requirement) : num(line.issued) || num(line.reserved));
/** Сколько строка ещё ждёт; в закрытой заявке (и с закрытым остатком) — ничего. */
const lineLeft = ({ request, line }: Pair) => (requestDone(request) ? 0 : num(line.requirement) - lineTaken(line));
const sumBy = <T,>(list: T[], value: (item: T) => number) => Math.round(list.reduce((sum, item) => sum + value(item), 0) * 1e6) / 1e6;

/** Фокус пришёл с клавиатуры (`:focus-visible`); там, где селектор не понимают, — нет. */
const keyboardFocus = (element: Element) => { try { return element.matches(":focus-visible"); } catch { return false; } };
const byPlace = (a: string, b: string) => (a ? 0 : 1) - (b ? 0 : 1) || a.localeCompare(b, "ru", { numeric: true });
const num = (value: string | number | null | undefined) => Number(value) || 0;
/** Ключ повтора одного нажатия «Взять». */
const newKey = () => (typeof crypto !== "undefined" && typeof crypto.randomUUID === "function"
  ? crypto.randomUUID() : `take-${Date.now()}-${Math.random().toString(36).slice(2)}`);

/** Сервер (F06) сам говорит, что взять из найденных партий нечего, и называет в `note` держателя. Прежний ответ этого
    признака не несёт — тогда судим по свободному остатку. */
const nothingToTake = (item: FulfillmentFoundItem) => (item as FulfillmentFoundItem & { nothing_to_take?: boolean }).nothing_to_take === true;

/** КБ на полке выдачи или выдана (F06); прежний ответ таких КБ не содержит и признака не несёт. */
const kbClosed = (kb: FulfillmentFoundItem["kbs"][number]) => (kb as typeof kb & { closed?: boolean }).closed === true;

/** Строки таблицы «Весь заказ» — позиции из ответа «найдено» (`items`) и их строки в заявках; позиции КБ, которые сервер
    набора уже не читает (на полке выдачи, закрытые), — по строкам самих заявок. */
export function kitRows(found: FulfillmentFound, requests: FulfillmentRequest[]): KitRow[] {
  const byLine = new Map<string, Pair>();
  for (const request of requests) for (const line of request.lines ?? []) byLine.set(line.id, { request, line });
  const pairs = (ids: string[] | undefined) => (ids ?? []).flatMap((id) => byLine.get(id) ?? []);
  const rows: KitRow[] = [];
  const read = new Set((found.items ?? []).flatMap((item) => item.kbs.map((kb) => kb.request_id)));
  const shelf = new Map<string, Pair[]>();
  for (const request of requests) {
    if (!isShelved(request) || read.has(request.id)) continue;
    for (const line of request.lines ?? []) shelf.set(positionKey(line), [...(shelf.get(positionKey(line)) ?? []), { request, line }]);
  }
  /** Партии, которые уже держат строки этого заказа. */
  const ownLots = new Set(requests.flatMap((request) => (request.lines ?? []).flatMap((line) => (line.lot ? [line.lot.id] : []))));
  const kbsOf = (all: Pair[]) => requests.filter((request) => all.some((pair) => pair.request.id === request.id)).map(kbName);
  for (const item of found.items ?? []) {
    const listed = pairs(item.line_ids);
    const waiting = listed.filter(({ request }) => !isShelved(request));
    const picked = pairs(item.picked_ids);
    const key = positionKey(item);
    const shelved = shelf.get(key) ?? [];
    if (!listed.length && !picked.length) continue;
    shelf.delete(key);
    const lot = item.lots[0];
    // «Похоже» — только пока похожее можно взять: партии без свободного остатка строке ничего не дают (их держит и этот
    // заказ — остаток той же партии), выбирать не из чего.
    const spent = nothingToTake(item);
    const similar = item.group === "similar" && !spent && item.lots.some((candidate) => num(candidate.free) > 0);
    const busy = item.group === "similar" && !similar;
    // «Ждёт поставки» — только после отметки «нет на складе»: здесь партию просто не нашли, и никто её не заказывал.
    let state = "не найдено на складе"; let why = ""; let tone: Tone = "neutral"; let order = 1;
    if (item.group === "found") { state = "найдено"; why = matchLabelText(item.match); tone = "success"; order = 0; }
    else if (item.group === "short") { state = item.note || "не хватает"; tone = "warning"; order = 0; }
    else if (similar) {
      const note = item.note || "похожий артикул";
      const own = /^(не хватает|другая единица)/.test(note);
      state = own ? note : "похоже — проверьте"; why = own ? "" : note; tone = "warning"; order = 0;
    }
    else if (item.group === "picked" && picked.length > 0 && [...picked, ...shelved].every(({ request }) => requestDone(request))) { state = "выдано"; tone = "success"; order = 3; }
    else if (item.group === "picked") { state = picked.every(({ line }) => isOffBook(line)) ? "есть, не заведено" : "взято"; tone = "info"; order = 2; }
    else if (waiting.length && waiting.every(({ line }) => absentMark(line))) { state = "нет на складе"; tone = "danger"; }
    // Партия есть, а взять нечего — причина сервера («занята: …», «вся партия уже взята в этот заказ»); или часть взята и
    // точных партий больше нет — сервер называет КБ и сколько им не хватает.
    else if (item.note || busy) { state = item.note || "свободного нет"; tone = "warning"; }
    let reason = "";
    if (waiting.length && !similar && item.group !== "found" && item.group !== "short" && ((spent || busy) && !/^не хватает[^.;·]*$/.test(item.note))) {
      // Сервер (до F06) пишет «в резерве у других заявок» и о партии, которую держит этот же заказ.
      const mine = /у других заявок/.test(item.note) ? item.lots.filter((candidate) => ownLots.has(candidate.lot_id)) : [];
      reason = mine.length ? `свободного нет: ${mine.map((candidate) => candidate.grn).join(", ")} в резерве, в том числе у этого заказа` : item.note || "свободного нет";
      if (tone !== "danger") state = reason;
    }
    const bound = picked.find(({ line }) => line.lot)?.line.lot;
    // Примечание строки — только то, что кладовщику надо сделать или знать сверх цвета КБ.
    // Не хватает (часть найдена или взята, партий на всё нет) — сколько, коротко; по КБ — в подсказках жёлтых ячеек.
    // Считаются только КБ, которые ещё набирают: взятое выданной КБ — не «часть взята» у той, что ждёт.
    const picking = item.kbs.filter((kb) => !kbClosed(kb));
    const missing = sumBy(picking, (kb) => Math.max(num(kb.waiting) - num(kb.take), 0));
    const partTaken = (picking.length < item.kbs.length ? sumBy(picking, (kb) => num(kb.taken)) : num(item.taken)) > 0;
    const short = missing > 0 && (item.group === "short" || partTaken) && !/не хватает/.test(reason) ? `не хватает ${qty(missing)} ${item.unit}` : "";
    let check = "";
    const facts: string[] = [];
    if (reason) facts.push(reason);
    else if (similar) {
      if (state === "похоже — проверьте") check = /проверьте$/.test(why) ? why : `${why || "похоже"} — проверьте`;
      else {
        // Сервер назвал недостачу или единицу, а партия всё равно только похожая: сомнение не теряется за числами.
        if (!String(item.match).startsWith("exact") && item.match) check = `${matchLabelText(item.match)} — проверьте`;
        if (!/^не хватает/.test(state) || !short) facts.push(state);
      }
    }
    else if ((item.group === "found" || item.group === "short") && why && why !== "тот же артикул") check = `найдено ${why} — проверьте`;
    else if (picked.some(({ line }) => isOffBook(line))) facts.push("есть, не заведено");
    if (waiting.some(({ line }) => absentMark(line)) && item.group !== "picked") facts.push("отмечено «нет на складе»");
    const rest = [short, ...facts].filter(Boolean).join(" · ");
    const note = [check, rest].filter(Boolean).join(" · ");
    const takeable = (item.group === "found" || item.group === "short") && num(item.take) > 0;
    const unitOff = similar && /^другая единица/.test(item.note) && waiting.some((pair) => canCorrectUnit(pair.line));
    const all = [...listed, ...picked, ...shelved];
    rows.push({
      item, waiting, picked, state, why, tone, order, note, check, rest, shelved, takeable, reason,
      need: sumBy([num(item.need), ...shelved.map(({ line }) => num(line.requirement))], (value) => value),
      taken: sumBy([num(item.taken), ...shelved.map(({ line }) => lineTaken(line))], (value) => value),
      left: sumBy([num(item.waiting), ...shelved.map(lineLeft)], (value) => value),
      kbs: kbsOf(all),
      action: takeable ? "take" : unitOff ? "unit" : similar && waiting.length ? "pick" : waiting.length ? "offbook" : "",
      place: lot?.place ?? bound?.storage_location ?? "",
      site: lot?.warehouse ?? bound?.warehouse ?? "",
    });
  }
  // Позиции, которые остались только в этих КБ: выданный заказ показывает, что выдано, а не «Позиций нет».
  for (const [key, shelved] of shelf) {
    const { line: first } = shelved[0];
    const held = [...new Map(shelved.flatMap(({ line }) => (line.lot ? [[line.lot.id, line.lot] as const] : []))).values()];
    const need = sumBy(shelved, ({ line }) => num(line.requirement)); const taken = sumBy(shelved, ({ line }) => lineTaken(line)); const left = sumBy(shelved, lineLeft);
    const done = shelved.every(({ request }) => requestDone(request));
    rows.push({
      item: { key, article: first.article, name: first.name, unit: first.unit, need: String(need), taken: String(taken), waiting: "0", take: "0",
        group: "picked", note: "", match: "", kbs: [], line_ids: [], picked_ids: [],
        lots: held.map((lot) => ({ lot_id: lot.id, grn: lot.grn, package: lot.package, free: "0", place: lot.storage_location, warehouse: lot.warehouse })) },
      waiting: [], picked: [], shelved, need, taken, left, kbs: kbsOf(shelved), action: "", takeable: false, reason: "",
      state: done ? "выдано" : left > 0 ? "ждёт" : "взято", why: "", tone: done ? "success" : "info", order: done ? 3 : 2, note: "", check: "", rest: "",
      place: held[0]?.storage_location ?? "", site: held[0]?.warehouse ?? "",
    });
  }
  return rows.sort((a, b) => a.order - b.order || byPlace(a.place, b.place) || a.item.name.localeCompare(b.item.name, "ru"));
}

/* КБ столбцами с цветом состояния (владелец 10.12.2026: «все КБ видеть … вместо текстового — цветное»). Ячейка позиции
   в КБ — сколько этой КБ нужно, фон — состояние позиции ДЛЯ ЭТОЙ КБ:
   нет — ждёт, и ни взятого, ни партий на складе (в т.ч. отмечено «нет на складе»);
   не полностью — ждёт, взято или найдено меньше нужного (подсказка: «не хватает N»), на складе только похожая партия
     (проверить), или выдана часть («выдано N из M»: выдача частями, остаток ещё не выдан);
   лежит на складе — ничего больше не нужно искать: точно хватает, «Взять» возьмёт всё, но ещё не взято (контур, не заливка);
   набрано — всё взято (партия или «есть, не заведено»), не выдано. Оба — синие (#1379): хватает; словом и контуром видно,
     что из этого уже в руках (обход 26.12: «можно выдать» стояло рядом с «Нечего выдавать»);
   выдано — заявка закрыта (или закрыт её остаток), или каждая строка позиции в КБ выдана целиком.
   Открытые КБ — по ответу «найдено» (`items[].kbs`: нужно / взято / ждёт / возьмёт «Взять»); КБ, которых сервер набора
   уже не читает («Готов к выдаче», выданные), — по строкам их заявки с тем же ключом позиции. */
export type KbState = "none" | "part" | "stock" | "ready" | "issued";
export const KB_STATES: readonly KbState[] = ["none", "part", "stock", "ready", "issued"];
/** Слова легенды и подсказок: цвет никогда не единственный сигнал. */
export const KB_STATE_WORDS: Record<KbState, string> = { none: "нет", part: "не полностью", stock: "лежит на складе", ready: "набрано", issued: "выдано" };
const KB_STATE_TITLES: Record<KbState, string> = { none: "нет на складе", part: "есть не полностью", stock: "лежит на складе", ready: "набрано", issued: "выдано" };

export interface KbCell {
  state: KbState;
  need: number;
  /** «КБ2: нужно 6928 шт — нет на складе» — подсказка и aria-label ячейки. */
  text: string;
}

/** Имя КБ в шапке столбца и на чипе — одно: «КБ7»; довыдача той же КБ — «КБ7 довыд.». */
export const kbColumnLabel = (request: FulfillmentRequest) => `${kbName(request)}${request.kind === "extra" ? " довыд." : ""}`;

/** КБ набрана полностью — то, что чип КБ помечает «✓»: заявка не закрыта и ни одна позиция не ждёт (и не «нет на
    складе»). Одно правило на чип и на шапку столбца. */
export function kbPickedFull(request: FulfillmentRequest) {
  const { waiting, absent } = positionStats(request.lines ?? []);
  return !CLOSED_STATUSES.includes(request.status) && waiting + absent === 0;
}

/** Шапка столбца КБ — тем же состоянием, что чип: класс, подсказка и имя кнопки из одного места. «✓» — как у чипа;
    подсвечены только «набран полностью» (синим) и «выдано» (зелёным), выданная частями — обычного цвета. */
export function kbHeadState(request: FulfillmentRequest, state: KbState) {
  const full = kbPickedFull(request);
  const done = state === "issued" || (state === "ready" && full) ? state : undefined;
  return { done, mark: full,
    title: done === "ready" ? "набран полностью" : KB_STATE_WORDS[state],
    aria: done === "ready" ? " — набран полностью" : done === "issued" ? " — выдано" : "" };
}

/** Заявка выдана вся: закрыта или закрыт её остаток («Закрыть остаток»). */
const requestDone = (request: FulfillmentRequest) => CLOSED_STATUSES.includes(request.status) || Boolean(request.remainder_closed);
const lineIssued = (line: FulfillmentLine) => num(line.issued) >= num(line.requirement) && num(line.requirement) > 0;
const issuedOf = (lines: FulfillmentLine[]) => lines.reduce((sum, line) => sum + Math.min(num(line.issued), num(line.requirement)), 0);

/** Состояние позиции строки в одной КБ; null — позиции в этой КБ нет. */
export function kbCell(row: KitRow, request: FulfillmentRequest): KbCell | null {
  const unit = row.item.unit;
  const label = kbColumnLabel(request);
  const say = (state: KbState, need: number, detail = "") =>
    ({ state, need, text: `${label}: нужно ${qty(need)} ${unit} — ${KB_STATE_TITLES[state]}${detail ? ` (${detail})` : ""}` });
  const kb = row.item.kbs.find((entry) => entry.request_id === request.id);
  const own = (pairs: Pair[]) => pairs.filter((pair) => pair.request.id === request.id).map(({ line }) => line);
  const key = positionKey(row.item);
  const lines = kb ? [...own(row.waiting), ...own(row.picked)] : (request.lines ?? []).filter((line) => positionKey(line) === key);
  if (!kb && !lines.length) return null;
  const need = kb ? num(kb.need) : lines.reduce((sum, line) => sum + num(line.requirement), 0);
  // Выдано — только целиком: выдача частями («Выдана частично») — жёлтый «выдано N из M», пока остаток не выдан.
  if (requestDone(request) || (lines.length > 0 && lines.every(lineIssued))) return say("issued", need);
  const issued = issuedOf(lines);
  const given = issued > 0 ? `выдано ${qty(issued)} из ${qty(need)}` : "";
  if (kb) {
    const waiting = num(kb.waiting); const taken = num(kb.taken); const take = num(kb.take);
    if (waiting <= 0) {
      if (given) return say("part", need, given);
      return say("ready", need, lines.some(isOffBook) ? "есть, не заведено" : `взято ${qty(taken)}`);
    }
    if (take >= waiting) return say(given ? "part" : "stock", need, [given, taken > 0 ? `взято ${qty(taken)}` : "", `«Взять» возьмёт ${qty(take)}`].filter(Boolean).join(", "));
    const short = `не хватает ${qty(waiting - take)} ${unit}`;
    if (taken + take > 0) return say("part", need, [given || (taken > 0 ? `взято ${qty(taken)}` : ""), take > 0 ? `на складе ещё ${qty(take)}` : "", short].filter(Boolean).join(", "));
    if (row.action === "unit") return say("part", need, "на складе партия в другой единице — исправьте единицу");
    if (row.action === "pick") return say("part", need, ["на складе похожая партия — проверьте", lines.some((line) => absentMark(line)) ? "отмечено «нет на складе»" : ""].filter(Boolean).join(", "));
    // Партия есть, но вся в резерве: «нет на складе» было бы неправдой.
    if (row.reason || row.item.group === "similar") return { state: "none", need, text: `${label}: нужно ${qty(need)} ${unit} — свободного нет` };
    return say("none", need, lines.some((line) => absentMark(line)) ? "отмечено" : "");
  }
  if (given) return say("part", need, given);
  const done = lines.filter((line) => closedLine(line));
  if (done.length === lines.length) return say("ready", need);
  return say(done.length ? "part" : "none", need);
}

/** Цвет чипа КБ — по худшей позиции: есть «нет» — красный; иначе есть «не полностью» — жёлтый; чего-то ещё не взяли, но
    на складе хватает — синий контур; всё набрано — синий; всё выдано (или заявка закрыта) — зелёный. Без ответа
    «найдено» — по строкам заявки. */
export function kbChipState(request: FulfillmentRequest, rows: KitRow[]): KbState {
  return chipOf(request, rows.flatMap((row) => { const cell = kbCell(row, request); return cell ? [cell.state] : []; }));
}

function chipOf(request: FulfillmentRequest, states: KbState[]): KbState {
  const lines = request.lines ?? [];
  if (requestDone(request) || (lines.length > 0 && lines.every(lineIssued))) return "issued";
  if (!states.length) {
    if (issuedOf(lines) > 0) return "part";
    const open = lines.filter((line) => !closedLine(line));
    return !open.length ? "ready" : open.length < lines.length ? "part" : "none";
  }
  if (states.includes("none")) return "none";
  if (states.includes("part")) return "part";
  if (states.includes("stock")) return "stock";
  return states.every((state) => state === "issued") ? "issued" : "ready";
}

/** Ячейки КБ каждой строки и чипы КБ одним проходом: скан и поиск в поле перерисовывают таблицу на каждую букву, а
    КБ × строк (30 × 200) пересчитывается только с новыми данными. */
export function kbGrid(rows: KitRow[], requests: FulfillmentRequest[]) {
  const cells = new Map(rows.map((row) => [row.item.key, requests.map((request) => kbCell(row, request))]));
  const chips = new Map(requests.map((request, index) => [request.id,
    chipOf(request, [...cells.values()].flatMap((row) => { const cell = row[index]; return cell ? [cell.state] : []; }))]));
  return { cells, chips };
}

/** Строка легенды цветов — рядом с таблицей и чипами. */
export function KbLegend() {
  return <ul className="kb-legend" aria-label="Цвета КБ">
    {KB_STATES.map((state) => <li key={state}><i className="kb-dot" data-kb={state} aria-hidden="true" />{KB_STATE_WORDS[state]}</li>)}
  </ul>;
}

/** «в резерв: 24 м · 200 шт» — что резервируют отмеченные строки, по единицам (метры и штуки не складываются). */
export function takeTotals(rows: KitRow[]) {
  const sums = new Map<string, number>();
  for (const row of rows) sums.set(row.item.unit, (sums.get(row.item.unit) ?? 0) + num(row.item.take));
  return [...sums.entries()].map(([unit, sum]) => `${qty(sum)} ${unit}`.trim()).join(" · ");
}

/** Партия строки, чей ГРН — отсканированный код (регистр, пробелы и русская раскладка сканера не важны; «ГРН/пакет» — тоже). */
const scannedLot = (code: string, row: KitRow): FulfillmentFoundLot | undefined => {
  const raw = code.trim().toLocaleUpperCase("ru").replace(/\s+/g, "");
  const wanted = new Set([raw, latinKeys(raw)]);
  return row.item.lots.find((lot) => {
    const grn = lot.grn.toLocaleUpperCase("ru");
    return wanted.has(grn) || (lot.package ? wanted.has(`${grn}/${lot.package}`.toLocaleUpperCase("ru")) : false);
  });
};

/** Найденные партии позиции как кандидаты «Несколько ГРН» (отмечены «найдено для строки» с причиной совпадения). */
const asCandidates = (lots: FulfillmentFoundLot[]) => lots.map((lot) => ({
  lot_id: lot.lot_id, match: lot.match ?? "", kind: String(lot.match).startsWith("exact") ? "exact" : "fuzzy",
  by: /^\w+-name/.test(String(lot.match)) || lot.match === "exact-name_article" ? "name" : "article",
}) as unknown as FulfillmentCandidate);

/** «На месте» строки: сколько свободно во всех партиях, из которых возьмёт «Взять»; у похожих — в первой, чей ГРН в
    строке (разные артикулы не складываются). null — сказать нечего. */
export function onShelf(row: KitRow): number | null {
  const lots = row.item.lots;
  if (!lots.length || row.item.group === "picked") return null;
  return row.takeable ? sumBy(lots, (lot) => num(lot.free)) : num(lots[0].free);
}

/** Партии строки по одной — подсказка «Места», «ГРН» и «На месте»: где какая лежит, сколько в ней и сколько возьмут. */
const lotsTitle = (row: KitRow) => (row.item.group === "picked" ? "" : row.item.lots.map((lot) =>
  `${lot.grn}${lot.package ? ` · ${lot.package}` : ""} — ${[lot.place || "без места", lot.warehouse].filter(Boolean).join(" · ")}: ${qty(lot.free)}${num(lot.take) > 0 ? `, возьмёт ${qty(lot.take)}` : ""}`).join("\n"));

/** Сколько полос скана видно сразу. */
const NOTES_SHOWN = 3;

/** Шаг заказа в строке кнопок окна набора: «Передать к выдаче…», «Выдать…», «Выдать на N шт…». */
export interface KitStep { id: string; label: string; run: () => void; disabled?: boolean; title?: string; describedBy?: string }

/** Строка кнопок окна (критика 22.12, K4): справа внизу всегда ОДНА главная — следующий возможный шаг этого заказа: что-то
    отмечено — «Взять отмеченные», иначе «Передать к выдаче» или «Выдать»; выключенная «Взять отмеченные (0)» главное место
    у возможного шага не занимает (обход 26.12, M-2). Остальные шаги рядом, обычные.
    `note` — что отмечено или почему выдать пока нечего. */
export function KitFoot({ take, steps, note, busy, onCancel }: { take?: KitStep; steps: KitStep[]; note?: ReactNode; busy: boolean; onCancel?: () => void }) {
  const next = steps.find((step) => !step.disabled);
  const main = take && !take.disabled ? take : next ?? take;
  const button = (step: KitStep, primary: boolean) => <button key={step.id} type="button" className={primary ? "primary" : "secondary"}
    disabled={busy || step.disabled} title={step.title} aria-describedby={step.describedBy} onClick={step.run}>{step.label}</button>;
  return <div className="kit-foot">
    <span className="kit-sum">{note}</span>
    {onCancel && <button type="button" className="secondary" data-window-close="" onClick={onCancel}>Отмена</button>}
    {steps.filter((step) => step !== main).map((step) => button(step, false))}
    {take && take !== main && button(take, false)}
    {main && button(main, true)}
  </div>;
}

/** Ширина, на которую вся таблица набора ложится без прокрутки вбок: столбцы без КБ + столбец на каждую КБ + поля окна. */
const FULL_TABLE = 1580; const KB_COLUMN = 53; const WINDOW_PADDING = 40; const WINDOW_SHARE = 0.96;
/** Таблица целиком не входит в окно — порядок столбцов «узко» (см. начало файла). */
export function useNarrowKit(kbs: number) {
  const query = `(max-width: ${Math.ceil((FULL_TABLE + KB_COLUMN * kbs + WINDOW_PADDING) / WINDOW_SHARE)}px)`;
  return useMedia(query);
}

/** Столько КБ на ноутбуке 1366 помещаются со всеми столбцами — без прокрутки вбок (`.is-few`). */
const FEW_KB = 3;
/** Ширина «Набрано» по самому длинному артикулу (столбец закреплён, поэтому шириной, а не «сколько выйдет»); предел — в CSS. */
const MONO_CHAR = 7.1; const SUB_MARK = 56;
const pickedFit = (rows: KitRow[], narrow: boolean) => Math.ceil(Math.max(0, ...rows.map(({ item }) => {
  const [first = "", ...more] = item.picked_articles ?? [];
  return (first.length + (more.length ? 3 : 0)) * MONO_CHAR + (item.substitute ? SUB_MARK : 0);
})) + (narrow ? 14 : 26));

type Run = (operation: () => Promise<{ message: string } | unknown>) => void;

/** Полосы ответа на сканы — одни у таблицы «Весь заказ» и у вкладки КБ: что ставится, что встало («отменить»), что не встало. */
function KitScanNotes({ session, busy, closedScan }: { session: KitSession; busy: boolean; /** Скан в заказе, где всё выдано. */ closedScan: string }) {
  const sending = codesOf(session);
  const pending = isPending(session);
  const locked = busy || pending;
  return <>
    {closedScan && <div className="kit-note-line is-err" role="alert"><span>{closedScan}: в резерв не встала — все КБ этого заказа выданы. Закройте окно и сканируйте на доске.</span></div>}
    {pending && <div className="kit-note-line is-wait" role="status">{session.undoing ? "Отменяю" : "Ставлю в резерв"}: {sending[0]}{sending.length > 1 ? ` · в очереди ещё ${sending.length - 1}` : ""}</div>}
    {session.notes.slice(0, NOTES_SHOWN).map((note) => <div key={note.id} className={`kit-note-line is-${note.tone}`} role={note.tone === "ok" || note.tone === "info" ? "status" : "alert"}>
      <span>{note.text}{note.tone === "ask" && ". Поставить в резерв заказу, который её ждёт?"}</span>
      {note.tone === "ask" && <button type="button" className="secondary small" disabled={locked} onClick={() => void giveElsewhere(session, note)}>Поставить другому заказу</button>}
      {note.scan?.scan_id && <button type="button" className="link-button" disabled={locked} onClick={() => void undoScan(session, note)}>отменить</button>}
      <button type="button" className="kit-note-x" aria-label="Убрать сообщение" title="Убрать сообщение" onClick={() => { leaveButton(); dropNotes(session, (old) => old.id === note.id); }}>×</button></div>)}
    {session.notes.length > NOTES_SHOWN && <div className="kit-note-more">и ещё {session.notes.length - NOTES_SHOWN} — уберите верхние сообщения, чтобы прочитать</div>}
  </>;
}

/** Скан, когда таблицы «Весь заказ» на экране нет: вкладка КБ и «Загружаю…» (обход 26.12, M-1). Очередь и ответы — те же, что у
    таблицы (`kitScan`, на окно): коробка встаёт в резерв этого заказа, ответ виден здесь и остаётся при переходе на вкладку. */
export function KitScanStrip({ project, requests, busy, initialScan, reload, onDirty }: {
  project: string; requests: FulfillmentRequest[]; busy: boolean; /** Скан с доски, открывший окно. */ initialScan?: FulfillmentScanResult; reload?: () => void | Promise<void>; onDirty?: (dirty: boolean) => void;
}) {
  const root = useRef<HTMLDivElement>(null);
  const session = useKitSession(project, root, initialScan);
  const [closedScan, setClosedScan] = useState("");
  const closed = requests.length > 0 && requests.every((request) => CLOSED_STATUSES.includes(request.status));
  const pending = isPending(session);
  // Строк набора здесь нет: искать и подсвечивать нечего, похожую позицию подскажет вкладка «Весь заказ».
  session.live = { busy, rows: [], requests, reload, onDirty, finds: () => false, search: () => {}, focusRow: () => {}, alike: () => undefined };
  useEffect(() => { onDirty?.(pending); }, [pending]);  // eslint-disable-line react-hooks/exhaustive-deps
  const leaving = useRef(session);
  leaving.current = session;
  useEffect(() => () => { if (!(isPending(leaving.current) && leaving.current.win?.isConnected)) onDirty?.(false); }, []);  // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => { if (!busy) void pump(session); }, [busy, session]);
  useScanAnywhere((code) => { if (closed) setClosedScan(code); else accept(session, code, false); }, true, root);
  // Ответ скана с доски покажет таблица, как только загрузится: мелькать им дважды незачем.
  const onlyInitial = Boolean(initialScan) && !pending && session.notes.length === 1 && session.notes[0].scan === initialScan;
  return <div ref={root} className="kit-scan-strip">{!onlyInitial && <KitScanNotes session={session} busy={busy} closedScan={closed ? closedScan : ""} />}</div>;
}

export function KitTable({ project, requests, found, lots, busy, canEdit, run, reload, onCancel, initialScan, initialItem, onKb, steps = [], why, onDirty }: {
  project: string;
  requests: FulfillmentRequest[];
  found: FulfillmentFound;
  lots: FulfillmentLot[];
  busy: boolean;
  canEdit: boolean;
  /** Через `mutate` страницы: одна блокировка, баннер с ответом, перечитка; 409 — перечитка и причина. */
  run: Run;
  reload?: () => void | Promise<void>;
  /** «Отмена» слева от главной кнопки: закрывает окно (отметки не сохраняются — их нечего сохранять). */
  onCancel?: () => void;
  /** Заголовок столбца КБ открывает её вкладку (карточку заявки). */
  onKb?: (requestId: string) => void;
  /** Следующие шаги заказа для строки кнопок (передать, выдать): считает окно проекта. */
  steps?: KitStep[];
  /** Почему выдать пока нечего — словами в строке кнопок. */
  why?: ReactNode;
  /** Отсканированные коробки ещё ставятся в резерв: закрыть окно — потерять те, что в очереди (окно спросит). */
  onDirty?: (dirty: boolean) => void;
  /** Скан с доски, который открыл это окно: строка ответа с «отменить» — здесь, а не под окном. */
  initialScan?: FulfillmentScanResult;
  /** Позиция (`positionKey`), на которой открыли окно: строка выделена, таблица один раз прокручена к ней. */
  initialItem?: string;
}) {
  // Заявки страница отдаёт новым массивом на каждой отрисовке: строки и отметки пересчитываются только с новыми данными
  // (ответ «найдено» или версии заявок), иначе любая отрисовка снимала бы отметки кладовщика.
  const stamp = requests.map((request) => `${request.id}:${request.version}`).join(",");
  // eslint-disable-next-line react-hooks/exhaustive-deps
  const rows = useMemo(() => kitRows(found, requests), [found, stamp]);
  // eslint-disable-next-line react-hooks/exhaustive-deps
  const grid = useMemo(() => kbGrid(rows, requests), [rows, stamp]);
  const many = requests.length > 1;
  // Найденное целиком отмечено сразу; «не хватает» — нет: взять часть человек решает сам. Что человек поставил или снял,
  // помнится по позиции: новый ответ склада меняет только строки, которых он не трогал.
  // Галочки, сканы и их очередь — у окна (`kitScan`): вкладка КБ и обратно их не теряет.
  const root = useRef<HTMLDivElement>(null);
  const session = useKitSession(project, root, initialScan);
  const [query, setQuery] = useState("");
  // Коды, которые ещё не поставлены: первый у сервера, остальные ждут его ответа. Пока сервер ставит коробку, действия окна
  // ждут (версии заявок меняются); скан, пришедший во время действия, — тоже.
  const sending = codesOf(session);
  const pending = isPending(session);
  const locked = busy || pending;
  const [picker, setPicker] = useState<{ kind: "lot" | "bulk"; key: string } | null>(null);
  const canPrintLot = useCanPrintLot();
  // «Сколько есть?» у позиции.
  const [offBookAt, setOffBookAt] = useState<{ key: string; anchor: HTMLElement } | null>(null);
  // Строку перечитали (кнопка-якорь ушла из документа): окошко к мёртвому узлу не держим — иначе оно вернётся в угол экрана.
  useLayoutEffect(() => { if (offBookAt && !offBookAt.anchor.isConnected) setOffBookAt(null); });
  const [fixing, setFixing] = useState<{ pair: Pair; unit?: string } | null>(null);
  // Строка, чья раскладка по КБ видна под таблицей: последняя взятая или та, где кладовщик сейчас (фокус, щелчок).
  const [focusKey, setFocusKey] = useState<string | null>(null);
  const pointed = useRef(initialItem);
  useEffect(() => {
    const row = pointed.current && rows.find((item) => positionKey(item.item) === pointed.current);
    if (!row) return;
    pointed.current = undefined;
    setFocusKey(row.item.key);
    document.querySelector<HTMLElement>(`[data-kit-item="${CSS.escape(row.item.key)}"]`)?.scrollIntoView?.({ block: "center" });
  }, [rows]);
  // Блоки под строкой («Выбрать…», «Несколько ГРН…») ложатся в ВИДИМУЮ ширину рамки таблицы, а не в её прокручиваемую:
  // иначе «Доступно» и кнопки уезжают за край окна, когда КБ-столбцов много.
  const wrap = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const box = wrap.current;
    if (!box) return;
    const sync = () => box.style.setProperty("--kit-detail-width", `${box.clientWidth}px`);
    sync();
    if (typeof ResizeObserver === "undefined") { window.addEventListener("resize", sync); return () => window.removeEventListener("resize", sync); }
    const observer = new ResizeObserver(sync);
    observer.observe(box);
    return () => observer.disconnect();
  }, []);
  // Выбор партии открылся под строкой: на ноутбуке он уходил под низ рамки — строка встаёт к шапке таблицы.
  useEffect(() => {
    if (picker) document.querySelector<HTMLElement>(`[data-kit-item="${CSS.escape(picker.key)}"]`)?.scrollIntoView?.({ block: "start" });
  }, [picker]);
  // Esc при открытом выборе партии закрывает выбор, а не окно с ним — где бы ни стоял фокус; слой над окном (меню «⋯»,
  // «Сколько есть?») закрывается раньше. Слушает окно браузера: `data-esc-layer` на блоке выключил бы ловушку Tab окна.
  useEffect(() => {
    if (!picker) return;
    const onEscape = (event: KeyboardEvent) => {
      if (event.key !== "Escape" || event.isComposing || layerOver(root.current)) return;
      event.preventDefault(); event.stopImmediatePropagation();
      setPicker(null);
      document.querySelector<HTMLElement>(`[data-kit-item="${CSS.escape(picker.key)}"] .board-menu-btn`)?.focus({ preventScroll: true });
    };
    window.addEventListener("keydown", onEscape, true);
    return () => window.removeEventListener("keydown", onEscape, true);
  }, [picker]);

  const matching = (words: string) => rows.filter((row) => matchesWords([row.place, row.site, row.item.name, row.item.article, ...(row.item.picked_articles ?? []), row.state, row.note,
    ...row.kbs, ...row.item.lots.map((lot) => lot.grn)], words));
  const shown = matching(query);
  const takeable = rows.filter((row) => row.takeable);
  const marked = takeable.filter((row) => isOn(session, row));
  session.live = { busy, rows, requests, reload, onDirty, focusRow: setFocusKey,
    finds: (words) => matching(words).length > 0, search: (words) => setQuery((typed) => typed || words),
    alike: (code) => rows.find((row) => row.action === "pick" && scannedLot(code, row)) };
  useLayoutEffect(() => noticeGone(session, rows), [session, rows]);
  useEffect(() => { onDirty?.(pending); }, [pending]);  // eslint-disable-line react-hooks/exhaustive-deps
  // Ушли на вкладку КБ, а коробка ещё ставится: «есть незаконченное» снимет очередь (`pump`), не уход таблицы.
  const leaving = useRef(session);
  leaving.current = session;
  useEffect(() => () => { if (!(isPending(leaving.current) && leaving.current.win?.isConnected)) onDirty?.(false); }, []);  // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => { if (!busy) void pump(session); }, [busy, session]);
  // Всё выдано: набирать нечего — ни поля скана, ни «Отмены», ни выключенных шагов; закрывает окно «×».
  const closed = requests.length > 0 && requests.every((request) => CLOSED_STATUSES.includes(request.status));
  const narrow = useNarrowKit(requests.length);
  // «Набрано» — столбец владельца (17.12) — остаётся всегда; пока по заказу ничего не взято, он по ширине заголовка.
  const nothingPicked = rows.every((row) => !(row.item.picked_articles ?? []).length);
  const pickedWidth = pickedFit(rows, narrow);
  const allOn = takeable.length > 0 && marked.length === takeable.length;

  const asItem = (row: KitRow, lotId?: string, only = false): FulfillmentTakeItem => ({
    article: row.item.article, name: row.item.name, unit: row.item.unit,
    ...(lotId ? { lot_id: lotId, only_lot: only } : {}),
  });
  /** «Взять» строки (действие строки — в её ячейке) и «Взять отмеченные»: один вызов `take-items`, всё или ничего.
      Ключ повтора — один на нажатие: ответ потерян (связь, срок) — тот же запрос с тем же ключом ещё раз, сервер отдаёт
      первый результат и не пишет ничего. Любая ошибка — страница перечитывает заявки (`mutate`), таблица — правда. */
  function send(items: FulfillmentTakeItem[], focus: string) {
    setFocusKey(focus);
    leaveButton();
    // Ответ прежнего скана уходит: «отменить» его после «Взять» сервер всё равно не даст (версия заявки уже другая).
    dropNotes(session, (note) => note.tone === "ok" || note.tone === "info");
    const key = newKey();
    const versions = versionsOf(requests);
    run(async () => {
      try {
        return await fulfillmentApi.takeItems(project, items, versions, key);
      } catch (reason) {
        if (!(reason instanceof UnknownResultError)) throw reason;
        return fulfillmentApi.takeItems(project, items, versions, key);
      }
    });
  }
  function takeOne(row: KitRow) { send([asItem(row)], row.item.key); }
  function take() { if (marked.length) send(marked.map((row) => asItem(row)), marked[0].item.key); }

  /** Ввод в поле и Enter руками: код без пробелов с цифрой — как скан (сервер ответил «не этикетка ГРН» — ввод остаётся
      поиском), слова — поиск. */
  function submit(event: FormEvent) {
    event.preventDefault();
    const code = query.trim();
    if (code && scanLike(code)) scanned(code, true);
  }
  // Код сканера ловится во всём окне, где бы ни стоял фокус; полки и ячейки («10A12») сканер тоже читает — это поиск.
  useScanAnywhere((code) => scanned(code, false), canEdit, root);
  function scanned(code: string, typed: boolean) {
    setQuery("");
    if (closed) setClosedScan(code); else accept(session, code, typed);
  }
  const [closedScan, setClosedScan] = useState("");

  /** Позиция для «Несколько ГРН» и «Есть, не заведено»: что ещё ждёт каждая КБ. */
  const bulkOf = (row: KitRow): BulkPosition => ({
    article: row.item.article, name: row.item.name, unit: row.item.unit,
    kbs: row.item.kbs.filter((kb) => num(kb.waiting) > 0).flatMap((kb) => {
      const request = requests.find((item) => item.id === kb.request_id);
      return request ? [{ request, label: kb.kb || kbName(request), remaining: num(kb.waiting) }] : [];
    }),
  });
  const popAt = (key: string) => {
    const anchor = document.querySelector<HTMLElement>(`[data-kit-item="${CSS.escape(key)}"] .board-menu-btn`);
    if (anchor) setOffBookAt({ key, anchor });
  };
  /** «Нет на складе» / снять отметку по ждущим строкам позиции во всех КБ: одна команда сервера, всё или ничего. */
  const markAbsent = (row: KitRow, on: boolean) =>
    run(() => fulfillmentApi.absentItems(project, [asItem(row)], on, versionsOf(requests)));
  const kbLabel = (request: FulfillmentRequest) => (many ? `${kbName(request)} · ` : "");

  function menu(row: KitRow) {
    if (!canEdit) return [];
    const items: Array<{ label: string; run: () => void; disabled?: boolean }> = [];
    const open = row.waiting.length > 0;
    if (open) {
      items.push({ label: row.takeable ? "Другой ГРН…" : "Выбрать ГРН…", run: () => setPicker({ kind: "lot", key: row.item.key }) });
      if (many) items.push({ label: "Несколько ГРН…", run: () => setPicker({ kind: "bulk", key: row.item.key }) });
      items.push({ label: "Есть, не заведено…", run: () => popAt(row.item.key) });
      const unmarked = row.waiting.filter(({ line }) => !absentMark(line));
      const markedAbsent = row.waiting.filter(({ line }) => absentMark(line));
      if (unmarked.length) items.push({ label: "Нет на складе", run: () => markAbsent(row, true) });
      if (markedAbsent.length) items.push({ label: "Снять отметку «нет на складе»", run: () => markAbsent(row, false) });
    }
    // Взятое снимается по КБ и ГРН прямо отсюда — та же команда, что на вкладке КБ.
    for (const { request, line } of row.picked) {
      // С полки выдачи и у выданной КБ резерв не снять — сервер откажет: сначала «Вернуть в комплектацию» на вкладке КБ.
      if (Number(line.issued) > 0 || isShelved(request)) continue;
      if (line.lot) items.push({ label: `Снять резерв: ${kbLabel(request)}${line.lot.grn} · ${qty(line.reserved)} ${line.unit}`.trim(),
        run: () => run(() => fulfillmentApi.unbind(request.id, line.id, request.version)) });
      else if (isOffBook(line)) items.push({ label: `Снять «есть, не заведено»: ${kbLabel(request)}${qty(line.requirement)} ${line.unit}`.trim(),
        run: () => run(() => bulkApi.offBook(request.id, line.id, request.version, false)) });
    }
    for (const pair of row.waiting) {
      if (canCorrectUnit(pair.line)) items.push({ label: `Исправить единицу${many ? `: ${kbName(pair.request)}` : ""}…`, run: () => setFixing({ pair }) });
    }
    // Этикетка привязанной партии — последней в меню, по одной на партию; и у выданной позиции: это бумага, не склад.
    if (canPrintLot) {
      for (const lot of new Map([...row.picked, ...row.shelved].flatMap(({ line }) => (line.lot ? [[line.lot.id, line.lot] as const] : []))).values()) {
        // Пока идёт другое действие окна, нажатие пропало бы молча — пункт выключен.
        items.push({ label: `Печать ГРН ${lot.grn}${lot.package ? ` · ${lot.package}` : ""}`, disabled: locked,
          run: () => { focusScan(document.activeElement); run(() => printOneLabel(lot.id, lot.grn)); } });
      }
    }
    return items;
  }

  const cols = (narrow ? 12 : 14) + requests.length;
  const edge = (index: number) => `${index === 0 ? " is-first" : ""}${index === requests.length - 1 ? " is-last" : ""}`;
  const kbHeads = requests.map((request, index) => {
    const head = kbHeadState(request, grid.chips.get(request.id) ?? "none");
    const label = kbColumnLabel(request);
    // У довыдачи «✓» — второй строкой: столбец «КБ2 довыд.» от него не шире.
    const name = !head.mark ? label : request.kind === "extra" ? <>{label}<br />✓</> : `${label}\u00a0✓`;
    return <th key={request.id} className={`kit-kb${edge(index)}`} data-done={head.done} data-mark={head.mark || undefined} title={`${label}: ${head.title}`}>
      {onKb ? <button type="button" className="kit-kb-head" onClick={() => onKb(request.id)} aria-label={`Открыть ${label}${head.aria}`}>{name}</button>
        : name}</th>;
  });
  const lookalikes = rows.filter((row) => row.action === "pick").length;
  const otherUnits = rows.filter((row) => row.action === "unit").length;
  const waitingRows = rows.filter((row) => row.item.group !== "picked").length;
  // «Не найдено» — только когда так у всех: у взятой частично или занятой партия есть, просто её больше не хватает.
  const noneFound = rows.every((row) => row.item.group === "picked" || (row.item.group === "absent" && !row.reason && num(row.item.taken) === 0));
  return <div ref={root} className={`kit-table${narrow ? " is-narrow" : ""}${nothingPicked ? " is-unpicked" : ""}${requests.length <= FEW_KB ? " is-few" : ""}`}
    style={nothingPicked ? undefined : { "--kit-picked-fit": `${pickedWidth}px` } as CSSProperties}>
    <div className="kit-scan-row">{!closed && <form className="kit-scan" onSubmit={submit}>
      <input data-kit-scan="" type="search" value={query} autoFocus autoComplete="off" aria-label="Скан ГРН или поиск по набору"
        placeholder="Скан ГРН — коробка встанет в резерв; слова — поиск" title="Скан ловится во всём окне — в поле щёлкать не нужно. Слова ищут по позиции, артикулу, месту и ГРН"
        onChange={(event) => setQuery(event.target.value)} />
    </form>}<KbLegend /></div>
    <KitScanNotes session={session} busy={busy} closedScan={closed ? closedScan : ""} />
    <div className="table-wrap" ref={wrap}><table className="grid kit-grid">
      <thead><tr>
        <th className="chk">{canEdit && !closed && <label className="kit-hit"><input type="checkbox" aria-label="Отметить все найденные" checked={allOn} disabled={!takeable.length}
          onChange={(event) => choose(session, takeable.map((row) => row.item.key), event.target.checked)} /></label>}</th>
        <th className="kit-place">Место</th><th className="kit-picked">Набрано</th><th className="kit-name">Позиция</th>
        {narrow
          ? <><th className="num">Осталось</th><th>ГРН</th>{kbHeads}<th className="num">Нужно</th><th className="num">Взято</th><th className="num">На месте</th><th className="kit-art">Артикул КД</th></>
          : <><th className="kit-art">Артикул КД</th>{kbHeads}<th className="num">Нужно</th><th className="num">Взято</th><th className="num">Осталось</th><th className="kit-unit">Ед.</th>
            <th>ГРН</th><th className="num">На месте</th><th className="kit-note">Примечание</th></>}
        <th className="kit-take">Берём</th><th className="kit-act" aria-label="Действия" />
      </tr></thead>
      <tbody>
        {shown.map((row) => {
          const key = row.item.key;
          const lot = row.item.lots[0];
          const on = isOn(session, row);
          const free = onShelf(row);
          // Партия в другой единице: «18» под «Осталось 0,05 кг» читалось бы как 18 кг.
          const lotUnit = lot && lots.find((entry) => entry.id === lot.lot_id)?.unit;
          const otherUnit = lotUnit && unitConflict(lotUnit, row.item.unit) ? lotUnit : "";
          const where = lotsTitle(row);
          const rest = row.action === "unit" && otherUnit ? `партия в ${otherUnit}, нужно в ${row.item.unit}` : row.rest;
          const note = [row.check, rest].filter(Boolean).join(" · ");
          const items = menu(row);
          const unit = row.item.unit;
          const anchor = row.waiting[0] ?? row.picked[0];
          const inline = narrow ? <span className="kit-unit-inline"> {unit}</span> : null;
          const partly = row.taken > 0 && row.left > 0;
          const artCell = <td className="mono kit-art" data-label="Артикул КД">{row.item.article || "—"}</td>;
          const kbCells = requests.map((request, index) => {
            const cell = grid.cells.get(key)?.[index] ?? null;
            return cell ? <td key={request.id} className={`num kit-kb${edge(index)}`} data-kb={cell.state} title={cell.text} aria-label={cell.text}>{qty(cell.need)}</td>
              : <td key={request.id} className={`kit-kb is-out${edge(index)}`} title={`${kbColumnLabel(request)}: позиции нет`} aria-label={`${kbColumnLabel(request)}: позиции нет`} />;
          });
          const needCell = <td className="num kit-need" data-label="Нужно">{qty(row.need)}{inline}</td>;
          // Часть позиции взята — словом: «набрано N из M поз.» в шапке считает позиции каждой КБ, а строка здесь — на весь заказ.
          const gotCell = <td className="num kit-got" data-label="Взято">{row.taken > 0 ? qty(row.taken) : "—"}{partly && <span className="kit-partly">частично</span>}</td>;
          const leftCell = <td className="num kit-left" data-label="Осталось">{row.left > 0 ? <>{qty(row.left)}{inline}</> : "—"}</td>;
          const grnCell = <td className="mono kit-grn" data-label="ГРН" title={where || undefined}>{lot
            ? `${lot.grn}${lot.package ? ` · ${lot.package}` : ""}${row.item.lots.length > 1 ? ` +${row.item.lots.length - 1}` : ""}` : "—"}</td>;
          const freeCell = <td className="num kit-free" data-label="На месте" title={where || undefined}>{free === null ? "—" : otherUnit ? formatQty(free, otherUnit) : qty(free)}</td>;
          const label = `${row.item.name}${many ? ` (${row.kbs.join(", ")})` : ""}`;
          return <FragmentRow key={key}>
            <tr data-kit-item={key} className={`kit-row is-${row.item.group}${on ? " is-on" : ""}${focusKey === key ? " is-focus" : ""}`}
              // Фокус с клавиатуры (Tab) тоже выбирает строку; щелчок мышью — по `onClick`, после нажатия, а не на mousedown.
              onClick={() => setFocusKey(key)} onFocus={(event) => { if (keyboardFocus(event.target)) setFocusKey(key); }}>
              <td className="chk">{canEdit && row.takeable && <label className="kit-hit"><input type="checkbox" aria-label={`Взять: ${label}`}
                checked={on} onChange={(event) => choose(session, [key], event.target.checked)} /></label>}</td>
              <td className="loc kit-place" data-label="Место" title={where || (row.site ? `Площадка ${row.site}` : undefined)}>{row.place ? `${row.place}${row.site ? ` · ${row.site}` : ""}` : "—"}</td>
              <PickedCell item={row.item} unread={row.shelved.length > 0 && row.taken > 0} />
              <td className="kit-name" title={row.item.name}><span className="kit-name-in">{row.item.name}</span></td>
              {narrow ? <>{leftCell}{grnCell}{kbCells}{needCell}{gotCell}{freeCell}{artCell}</>
                : <>{artCell}{kbCells}{needCell}{gotCell}{leftCell}<td className="kit-unit">{unit}</td>{grnCell}{freeCell}</>}
              {/* Телефон: столбцов КБ нет — раскладка по КБ строкой цветных меток в карточке позиции. */}
              <td className="kit-kb-marks" data-label="По КБ">{requests.map((request, index) => {
                const cell = grid.cells.get(key)?.[index];
                return cell ? <span key={request.id} className="kit-kb-mark" data-kb={cell.state} title={cell.text} aria-label={cell.text}>
                  {kbColumnLabel(request)} <b>{qty(cell.need)}</b></span> : null;
              })}</td>
              {!narrow && <td className="kit-note" data-label="Примечание" title={note || undefined}>{row.check && <b>{row.check}</b>}{row.check && rest ? " · " : ""}{rest}</td>}
              {/* «Берём» (владелец 17.12: «исправь кнопки»): кнопка строки одной ширины, слева у «⋯»; взять со склада
                  («Взять», «Выбрать…») — основная, «есть, не заведено» — исключение, пунктиром; без действия — пусто. */}
              <td className={`kit-take${(canEdit && row.action) || (narrow && note) ? "" : " is-empty"}`}>{!canEdit || !row.action ? null
                : row.action === "take" ? <button type="button" className="secondary small kit-take-one is-main" disabled={locked} aria-label={`Взять ${qty(row.item.take)} ${unit}: ${label}`}
                  onClick={(event) => { event.stopPropagation(); takeOne(row); }}>Взять {qty(row.item.take)}</button>
                // Позиция, где нужен выбор, — «Выбрать…» в той же ячейке, где у найденной «Взять» (действие строки — в её ячейке).
                : row.action === "pick" ? <button type="button" className="secondary small kit-take-one is-main" disabled={locked}
                  onClick={(event) => { event.stopPropagation(); setPicker(picker?.key === key ? null : { kind: "lot", key }); }} aria-expanded={picker?.key === key}
                  aria-label={`Выбрать партию: ${label}`}>Выбрать…</button>
                // Партия в другой единице: выбирать нечего (её «Выбрать» выключена), пока потребность не в единице партии.
                : row.action === "unit" ? <button type="button" className="secondary small kit-take-one is-main" disabled={locked} aria-label={`Исправить единицу: ${label}`}
                  onClick={(event) => { event.stopPropagation(); setFixing({ pair: row.waiting.find((pair) => canCorrectUnit(pair.line))!, unit: otherUnit }); }}>Исправить единицу…</button>
                // На складе позиции не нашлось (или свободного больше нет), а она лежит в цеху: «есть, не заведено» — в ячейке
                // строки, а не только в меню «…» (владелец 11.12: «почему я тут не могу сделать есть, не заведено?»).
                : <button type="button" className="secondary small kit-take-one kit-offbook-one" disabled={locked}
                  onClick={(event) => { event.stopPropagation(); setOffBookAt(offBookAt?.key === key ? null : { key, anchor: event.currentTarget }); }}
                  aria-expanded={offBookAt?.key === key} aria-label={`Есть, не заведено: ${label}`}>Есть, не заведено…</button>
                }{narrow && note && <span className="kit-take-note" title={note}>{row.check && <b><span aria-hidden="true">⚠ </span>{row.check}</b>}{rest && <span>{rest}</span>}</span>}</td>
              <ActCell>
                <CardMenu items={items} label={row.item.name} />
                {offBookAt?.key === key && offBookAt.anchor.isConnected && (() => {
                  const bulk = bulkOf(row);
                  return <OffBookQtyPopover anchor={offBookAt.anchor} name={row.item.name} unit={unit} max={num(row.item.waiting)}
                    scope={bulk.kbs.length > 1 ? `по ${bulk.kbs.length} КБ` : undefined} busy={locked} onCancel={() => setOffBookAt(null)}
                    onConfirm={(quantity) => { setOffBookAt(null); setFocusKey(key); run(() => bindPosition(project, bulk, [], true, quantity)); }} />;
                })()}
              </ActCell>
            </tr>
            {picker?.key === key && anchor && <tr className="detail"><td colSpan={cols}><div className="kit-detail">
              {picker.kind === "lot"
                ? <LotPicker line={anchor.line} lots={lots} busy={locked} suggested={row.item.group === "picked" ? [] : row.item.lots}
                  reason={row.action === "pick" ? row.note : ""}
                  onPick={(lotId) => { setPicker(null); send([asItem(row, lotId, true)], key); }} />
                : <BulkLotsPanel project={project} position={bulkOf(row)} versionKey={stamp} suggested={asCandidates(row.item.lots)}
                  busy={locked} run={(operation) => { setFocusKey(key); run(operation); }} onClose={() => setPicker(null)} />}
            </div></td></tr>}
          </FragmentRow>;
        })}
        {!shown.length && <tr><td colSpan={cols} className="empty">{rows.length ? "По запросу ничего нет — сотрите слова." : "Позиций нет."}</td></tr>}
      </tbody>
    </table></div>
    <KitFoot busy={locked} steps={closed ? steps.filter((step) => !step.disabled) : steps} onCancel={closed ? undefined : onCancel}
      take={canEdit && takeable.length > 0 ? { id: "take", label: `Взять отмеченные (${marked.length})`, run: take, disabled: !marked.length } : undefined}
      note={<>{canEdit && takeable.length > 0 && <span>Отмечено <b>{marked.length}</b> из {waitingRows}{marked.length > 0 && <> · в резерв: <b>{takeTotals(marked)}</b></>}</span>}
        {canEdit && !takeable.length && waitingRows > 0 && <span>{[lookalikes ? `Проверьте похожие партии: ${lookalikes} поз.` : "", otherUnits ? `Исправьте единицу: ${otherUnits} поз.` : ""].filter(Boolean).join(" · ")
          || (noneFound ? `Со склада взять нечего: не найдено ${waitingRows} поз.` : `Со склада больше взять нечего: ждут ${waitingRows} поз.`)}</span>}
        {why}</>} />
    {fixing && <CorrectUnitWindow request={fixing.pair.request} line={fixing.pair.line} project={projectOf(fixing.pair.request)} lotUnit={fixing.unit} close={() => setFixing(null)}
      done={(message) => run(async () => ({ message }))} />}
  </div>;
}

/** «Набрано» (владелец 17.12.2026): артикул партии, которую взяли, — из базы, а не из КД; партий с разными артикулами
    несколько — первый и «+N», как в «ГРН» (полностью — в подсказке); не артикул КД — метка «замена». Ничего не взято —
    пусто. */
export function pickedText(item: Pick<FulfillmentFoundItem, "article" | "picked_articles" | "substitute" | "picked_relation">) {
  const articles = item.picked_articles ?? [];
  if (!articles.length) return "";
  const list = articles.join(", ");
  const kd = item.article || "—";
  // Метка «замена» — только у настоящей замены (сервер, 17.12 после выпуска); уточнение и «не сравнить» — в подсказке.
  if (item.substitute) return `Замена: в КД ${kd}, набрано ${list}`;
  if (item.picked_relation === "refined") return `Уточнение артикула: в КД ${kd}, набрано ${list}`;
  if (item.picked_relation === "unsure") return `Набрано: ${list} · в КД ${kd} — сравнить не удалось`;
  return `Набрано: ${list}`;
}

/** `unread` — взято (и выдано), но артикул партии сервер для этих КБ не прислал: прочерк, а не пусто («ничего не взято»). */
function PickedCell({ item, unread }: { item: FulfillmentFoundItem; unread: boolean }) {
  const articles = item.picked_articles ?? [];
  const title = pickedText(item) || (unread ? "Артикул взятой партии для выданных КБ сервер не прислал" : "");
  return <td className={`mono kit-picked${item.substitute ? " is-sub" : ""}`} data-label="Набрано" title={title || undefined}>
    {articles.length > 0 && <span className="kit-picked-in">{item.substitute && <span className="kit-sub">замена</span>}
      <span className="kit-picked-art">{articles[0]}</span>{articles.length > 1 && <span className="kit-picked-more"> +{articles.length - 1}</span>}</span>}{!articles.length && unread && "—"}</td>;
}

/** Меню «⋯» строки поверх таблицы (снимок владельца 22.12: пункты закрывали кнопки «Берём» строк ниже). Ячейки «⋯» и
    «Берём» закреплены с одним z-index, поэтому нижние строки рисовались поверх меню — ячейка с открытым меню помечается
    `data-menu-open` и поднимается. Сам список — `position: fixed` у кнопки: рамка таблицы с прокруткой его не режет; не
    входит вниз — открывается вверх. Кнопку прокрутили за рамку — список скрыт вместе с ней (фокус остаётся). */
function ActCell({ children }: { children: React.ReactNode }) {
  const cell = useRef<HTMLTableCellElement>(null);
  useEffect(() => {
    const td = cell.current;
    if (!td) return;
    const place = () => {
      const list = td.querySelector<HTMLElement>(".board-menu-list");
      td.toggleAttribute("data-menu-open", Boolean(list));
      const button = td.querySelector(".board-menu-btn");
      if (!list || !button) return;
      const at = button.getBoundingClientRect();
      const { offsetWidth: width, offsetHeight: height } = list;
      const below = at.bottom + 4;
      const above = at.top - 4 - height;
      const top = below + height <= window.innerHeight - 8 ? below : above >= 8 ? above : Math.max(8, window.innerHeight - 8 - height);
      list.style.top = `${top}px`;
      list.style.left = `${Math.max(8, Math.min(at.right - width, window.innerWidth - width - 8))}px`;
      const frame = td.closest(".table-wrap")?.getBoundingClientRect();
      const head = td.closest("table")?.tHead?.getBoundingClientRect();
      // Без рамки с высотой (телефон прокручивает окно, а не таблицу) прятать нечего.
      list.style.clipPath = frame && frame.height > 0 && (at.bottom <= (head?.bottom ?? frame.top) || at.top >= frame.bottom) ? "inset(50%)" : "";
    };
    const observer = new MutationObserver(place);
    observer.observe(td, { childList: true, subtree: true });
    const moved = () => { if (td.hasAttribute("data-menu-open")) place(); };
    window.addEventListener("resize", moved);
    window.addEventListener("scroll", moved, true);
    return () => { observer.disconnect(); window.removeEventListener("resize", moved); window.removeEventListener("scroll", moved, true); };
  }, []);
  return <td ref={cell} className="kit-act">{children}</td>;
}

/** Подходит ли экран под медиазапрос; где его не понимают (тесты) — нет. */
export function useMedia(query: string) {
  const read = () => typeof window.matchMedia === "function" && window.matchMedia(query).matches;
  const [matches, setMatches] = useState(read);
  useEffect(() => {
    setMatches(read());
    if (typeof window.matchMedia !== "function") return;
    const list = window.matchMedia(query);
    const change = () => setMatches(list.matches);
    list.addEventListener?.("change", change);
    return () => list.removeEventListener?.("change", change);
  }, [query]);  // eslint-disable-line react-hooks/exhaustive-deps
  return matches;
}

function FragmentRow({ children }: { children: React.ReactNode }) {
  return <>{children}</>;
}
