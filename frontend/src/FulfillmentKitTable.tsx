import { useEffect, useLayoutEffect, useMemo, useRef, useState, type FormEvent, type ReactNode } from "react";
import { ApiError, failureText, fulfillmentApi, UnknownResultError, type FulfillmentCandidate, type FulfillmentFound, type FulfillmentFoundItem, type FulfillmentFoundLot, type FulfillmentLine, type FulfillmentLot, type FulfillmentRequest, type FulfillmentScanResult, type FulfillmentTakeItem } from "./api";
import { matchesWords } from "./DataTable";
import { absentMark, bindPosition, bulkApi, BulkLotsPanel, isOffBook, OffBookQtyPopover, type BulkPosition } from "./FulfillmentBulkLots";
import { latinKeys, notAGrn, qty, scanLike, versionsOf } from "./FulfillmentPick";
import { matchLabelText } from "./stockCandidates";
import { CorrectUnitWindow, canCorrectUnit } from "./FulfillmentUnitFix";
import { CardMenu } from "./IntakeBoardView";
import type { Tone } from "./statusTone";
import { CLOSED_STATUSES, kbName } from "./fulfillmentBoardModel";
import { closedLine, LotPicker, projectOf } from "./FulfillmentPage";
import { positionKey, positionStats } from "./fulfillmentShared";
import { printOneLabel, useCanPrintLot } from "./FulfillmentLotPrint";
import { focusScan } from "./scanHandoff";
import "./fulfillmentBoard.css";

/* Набор проекта одной таблицей (обход склада 09.12.2026, макет 02-nabor-proekta): строки по местам хранения — как идти
   по складу; скан ГРН в единственное поле отмечает строку; одна кнопка «Взять отмеченные (N)» в закреплённой строке.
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
  /** Порядок обхода: 0 — найдено/похоже (по месту), 1 — ждёт, 2 — набрано. */
  order: number;
}

/** Фокус пришёл с клавиатуры (`:focus-visible`); там, где селектор не понимают, — нет. */
const keyboardFocus = (element: Element) => { try { return element.matches(":focus-visible"); } catch { return false; } };
const byPlace = (a: string, b: string) => (a ? 0 : 1) - (b ? 0 : 1) || a.localeCompare(b, "ru", { numeric: true });
const num = (value: string | number | null | undefined) => Number(value) || 0;
/** Ключ повтора одного нажатия «Взять». */
const newKey = () => (typeof crypto !== "undefined" && typeof crypto.randomUUID === "function"
  ? crypto.randomUUID() : `take-${Date.now()}-${Math.random().toString(36).slice(2)}`);

/** Строки таблицы «Весь заказ» — позиции из ответа «найдено» (`items`) и их строки в заявках. */
export function kitRows(found: FulfillmentFound, requests: FulfillmentRequest[]): KitRow[] {
  const byLine = new Map<string, Pair>();
  for (const request of requests) for (const line of request.lines ?? []) byLine.set(line.id, { request, line });
  const pairs = (ids: string[] | undefined) => (ids ?? []).flatMap((id) => byLine.get(id) ?? []);
  const rows: KitRow[] = [];
  for (const item of found.items ?? []) {
    const waiting = pairs(item.line_ids);
    const picked = pairs(item.picked_ids);
    if (!waiting.length && !picked.length) continue;
    const lot = item.lots[0];
    // «Ждёт поставки» — только после отметки «нет на складе»: здесь партию просто не нашли, и никто её не заказывал.
    let state = "не найдено на складе"; let why = ""; let tone: Tone = "neutral"; let order = 1;
    if (item.group === "found") { state = "найдено"; why = matchLabelText(item.match); tone = "success"; order = 0; }
    else if (item.group === "short") { state = item.note || "не хватает"; tone = "warning"; order = 0; }
    else if (item.group === "similar") {
      const note = item.note || "похожий артикул";
      const own = /^(не хватает|другая единица)/.test(note);
      state = own ? note : "похоже — проверьте"; why = own ? "" : note; tone = "warning"; order = 0;
    }
    else if (item.group === "picked") { state = picked.every(({ line }) => isOffBook(line)) ? "есть, не заведено" : "взято"; tone = "info"; order = 2; }
    else if (waiting.length && waiting.every(({ line }) => absentMark(line))) { state = "нет на складе"; tone = "danger"; }
    // Часть взята, точных партий больше нет: сервер называет КБ и сколько им не хватает.
    else if (/^не хватает/.test(item.note)) { state = item.note; tone = "warning"; }
    const bound = picked.find(({ line }) => line.lot)?.line.lot;
    // Примечание строки — только то, что кладовщику надо сделать или знать сверх цвета КБ.
    // Не хватает (часть найдена или взята, партий на всё нет) — сколько, коротко; по КБ — в подсказках жёлтых ячеек.
    const missing = item.kbs.reduce((sum, kb) => sum + Math.max(num(kb.waiting) - num(kb.take), 0), 0);
    const short = missing > 0 && (item.group === "short" || num(item.taken) > 0) ? `не хватает ${qty(missing)} ${item.unit}` : "";
    let check = "";
    const facts: string[] = [];
    if (item.group === "similar") {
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
    rows.push({
      item, waiting, picked, state, why, tone, order, note, check, rest,
      place: lot?.place ?? bound?.storage_location ?? "",
      site: lot?.warehouse ?? bound?.warehouse ?? "",
      takeable: (item.group === "found" || item.group === "short") && num(item.take) > 0,
    });
  }
  return rows.sort((a, b) => a.order - b.order || byPlace(a.place, b.place) || a.item.name.localeCompare(b.item.name, "ru"));
}

/* КБ столбцами с цветом состояния (владелец 10.12.2026: «все КБ видеть … вместо текстового — цветное»). Ячейка позиции
   в КБ — сколько этой КБ нужно, фон — состояние позиции ДЛЯ ЭТОЙ КБ:
   нет — ждёт, и ни взятого, ни партий на складе (в т.ч. отмечено «нет на складе»);
   не полностью — ждёт, взято или найдено меньше нужного (подсказка: «не хватает N»), на складе только похожая партия
     (проверить), или выдана часть («выдано N из M»: выдача частями, остаток ещё не выдан);
   можно выдать — всё взято (партия или «есть, не заведено») или на складе точно хватает («Взять» возьмёт всё), не выдано;
   выдано — заявка закрыта (или закрыт её остаток), или каждая строка позиции в КБ выдана целиком.
   Открытые КБ — по ответу «найдено» (`items[].kbs`: нужно / взято / ждёт / возьмёт «Взять»); КБ, которых сервер набора
   уже не читает («Готов к выдаче», выданные), — по строкам их заявки с тем же ключом позиции. */
export type KbState = "none" | "part" | "ready" | "issued";
export const KB_STATES: readonly KbState[] = ["none", "part", "ready", "issued"];
/** Слова легенды и подсказок: цвет никогда не единственный сигнал. */
export const KB_STATE_WORDS: Record<KbState, string> = { none: "нет", part: "не полностью", ready: "можно выдать", issued: "выдано" };
const KB_STATE_TITLES: Record<KbState, string> = { none: "нет на складе", part: "есть не полностью", ready: "можно выдать", issued: "выдано" };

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
    title: done === "ready" ? `набран полностью · ${KB_STATE_WORDS[state]}` : KB_STATE_WORDS[state],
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
    if (take >= waiting) return say(given ? "part" : "ready", need, [given, `на складе есть, «Взять» возьмёт ${qty(take)}`].filter(Boolean).join(", "));
    const short = `не хватает ${qty(waiting - take)} ${unit}`;
    if (taken + take > 0) return say("part", need, [given || (taken > 0 ? `взято ${qty(taken)}` : ""), take > 0 ? `на складе ещё ${qty(take)}` : "", short].filter(Boolean).join(", "));
    if (row.item.group === "similar") return say("part", need, ["на складе похожая партия — проверьте", lines.some((line) => absentMark(line)) ? "отмечено «нет на складе»" : ""].filter(Boolean).join(", "));
    return say("none", need, lines.some((line) => absentMark(line)) ? "отмечено" : "");
  }
  if (given) return say("part", need, given);
  const done = lines.filter((line) => closedLine(line));
  if (done.length === lines.length) return say("ready", need);
  return say(done.length ? "part" : "none", need);
}

/** Цвет чипа КБ — по худшей позиции: есть «нет» — красный; иначе есть «не полностью» — жёлтый; всё можно выдать —
    синий; всё выдано (или заявка закрыта) — зелёный. Без ответа «найдено» — по строкам заявки. */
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

/** Шаг заказа в строке кнопок окна набора: «Передать к выдаче…», «Выдать…», «Выдать на N шт…». */
export interface KitStep { id: string; label: string; run: () => void; disabled?: boolean; title?: string; describedBy?: string }

/** Строка кнопок окна (критика 22.12, K4): справа внизу всегда ОДНА главная — следующий шаг этого заказа: пока есть что
    взять — «Взять отмеченные», всё взято — «Передать к выдаче», передано — «Выдать». Остальные шаги рядом, обычные.
    `note` — что отмечено или почему выдать пока нечего. */
export function KitFoot({ take, steps, note, busy, onCancel }: { take?: KitStep; steps: KitStep[]; note?: ReactNode; busy: boolean; onCancel?: () => void }) {
  const main = take ?? steps.find((step) => !step.disabled);
  const button = (step: KitStep, primary: boolean) => <button key={step.id} type="button" className={primary ? "primary" : "secondary"}
    disabled={busy || step.disabled} title={step.title} aria-describedby={step.describedBy} onClick={step.run}>{step.label}</button>;
  return <div className="kit-foot">
    <span className="kit-sum">{note}</span>
    {onCancel && <button type="button" className="secondary" data-window-close="" onClick={onCancel}>Отмена</button>}
    {steps.filter((step) => step !== main).map((step) => button(step, false))}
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

type Run = (operation: () => Promise<{ message: string } | unknown>) => void;

export function KitTable({ project, requests, found, lots, busy, canEdit, run, reload, onCancel, initialScan, onKb, steps = [], why, onDirty }: {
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
  /** Отсканированные коробки отмечены, но ещё не взяты: закрыть окно — потерять их (окно спросит). */
  onDirty?: (dirty: boolean) => void;
  /** Скан с доски, который открыл это окно: строка ответа с «отменить» — здесь, а не под окном. */
  initialScan?: FulfillmentScanResult;
}) {
  // Заявки страница отдаёт новым массивом на каждой отрисовке: строки и отметки пересчитываются только с новыми данными
  // (ответ «найдено» или версии заявок), иначе любая отрисовка снимала бы отметки кладовщика.
  const stamp = requests.map((request) => `${request.id}:${request.version}`).join(",");
  // eslint-disable-next-line react-hooks/exhaustive-deps
  const rows = useMemo(() => kitRows(found, requests), [found, stamp]);
  // eslint-disable-next-line react-hooks/exhaustive-deps
  const grid = useMemo(() => kbGrid(rows, requests), [rows, stamp]);
  const many = requests.length > 1;
  // Найденное целиком отмечено сразу; «не хватает» — нет: взять часть человек решает сам.
  const defaults = useMemo(() => new Set(rows.filter((row) => row.takeable && row.item.group === "found").map((row) => row.item.key)), [rows]);
  // Скан коробки закрепляет её партию за строкой (строка → партия): «Взять» берёт сначала её.
  const noPins = useMemo(() => new Map<string, FulfillmentFoundLot>(), [defaults]);
  const [picked, setPicked] = useState<{ base: Set<string>; ids: Set<string>; pins: Map<string, FulfillmentFoundLot> }>(
    () => ({ base: defaults, ids: defaults, pins: noPins }));
  const fresh = picked.base === defaults;
  const checked = fresh ? picked.ids : defaults;
  const pins = fresh ? picked.pins : noPins;
  const setChecked = (next: Set<string> | ((current: Set<string>) => Set<string>), pin?: Map<string, FulfillmentFoundLot>) => setPicked((current) => {
    const same = current.base === defaults;
    const ids = same ? current.ids : defaults;
    return { base: defaults, ids: typeof next === "function" ? next(ids) : next, pins: pin ?? (same ? current.pins : noPins) };
  });
  const [query, setQuery] = useState("");
  const [scanNote, setScanNote] = useState<{ text: string; tone: "ok" | "err"; scan?: FulfillmentScanResult } | null>(
    () => initialScan ? { tone: "ok", text: initialScan.message, scan: initialScan } : null);
  const [picker, setPicker] = useState<{ kind: "lot" | "bulk"; key: string } | null>(null);
  const canPrintLot = useCanPrintLot();
  // «Сколько есть?» у позиции.
  const [offBookAt, setOffBookAt] = useState<{ key: string; anchor: HTMLElement } | null>(null);
  // Строку перечитали (кнопка-якорь ушла из документа): окошко к мёртвому узлу не держим — иначе оно вернётся в угол экрана.
  useLayoutEffect(() => { if (offBookAt && !offBookAt.anchor.isConnected) setOffBookAt(null); });
  const [fixing, setFixing] = useState<Pair | null>(null);
  // Строка, чья раскладка по КБ видна под таблицей: последняя взятая или та, где кладовщик сейчас (фокус, щелчок).
  const [focusKey, setFocusKey] = useState<string | null>(null);
  const field = useRef<HTMLInputElement>(null);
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
  const scanning = useRef(false);
  const queue = useRef<string[]>([]);

  const shown = rows.filter((row) => matchesWords([row.place, row.site, row.item.name, row.item.article, ...(row.item.picked_articles ?? []), row.state, row.note,
    ...row.item.kbs.map((kb) => kb.kb), ...row.item.lots.map((lot) => lot.grn)], query));
  const takeable = rows.filter((row) => row.takeable);
  const marked = takeable.filter((row) => checked.has(row.item.key));
  const pinned = pins.size > 0;
  useEffect(() => { onDirty?.(pinned); }, [pinned]);  // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => () => onDirty?.(false), []);  // eslint-disable-line react-hooks/exhaustive-deps
  const narrow = useNarrowKit(requests.length);
  // «Набрано» — столбец владельца (17.12) — остаётся всегда; пока по заказу ничего не взято, он по ширине заголовка.
  const nothingPicked = rows.every((row) => !(row.item.picked_articles ?? []).length);
  const allOn = takeable.length > 0 && marked.length === takeable.length;
  const toggle = (key: string) => setChecked((current) => { const next = new Set(current); if (next.has(key)) next.delete(key); else next.add(key); return next; });

  const asItem = (row: KitRow, lotId?: string, only = false): FulfillmentTakeItem => ({
    article: row.item.article, name: row.item.name, unit: row.item.unit,
    ...(lotId ? { lot_id: lotId, only_lot: only } : {}),
  });
  /** «Взять» строки (действие строки — в её ячейке) и «Взять отмеченные»: один вызов `take-items`, всё или ничего.
      Ключ повтора — один на нажатие: ответ потерян (связь, срок) — тот же запрос с тем же ключом ещё раз, сервер отдаёт
      первый результат и не пишет ничего. Любая ошибка — страница перечитывает заявки (`mutate`), таблица — правда. */
  function send(items: FulfillmentTakeItem[], focus: string) {
    setFocusKey(focus);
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
  function takeOne(row: KitRow) { const pin = pins.get(row.item.key); send([asItem(row, pin?.lot_id)], row.item.key); }
  function take() { if (marked.length) send(marked.map((row) => asItem(row, pins.get(row.item.key)?.lot_id)), marked[0].item.key); }

  /** Скан или ввод в единственное поле. ГРН строки с точными партиями (в любой раскладке) ставит её галочку и закрепляет
      за ней отсканированную партию. Любой другой код без пробелов с цифрой — на сервер, как скан с доски: партия встаёт в
      резерв там, где её ждут (КБ по порядку, как «Взять»; ответ называет проект, есть «отменить»); сервер ответил «не
      этикетка ГРН» — ввод остаётся поиском. Слова — поиск. */
  async function submit(event: FormEvent) {
    event.preventDefault();
    const code = query.trim();
    if (!code) return;
    const hits = takeable.flatMap((row) => { const lot = scannedLot(code, row); return lot ? [{ row, lot }] : []; });
    if (hits.length) {
      const nextPins = new Map(pins);
      for (const { row, lot } of hits) nextPins.set(row.item.key, lot);
      setChecked((current) => new Set([...current, ...hits.map(({ row }) => row.item.key)]), nextPins);
      setFocusKey(hits[0].row.item.key);
      setScanNote({ tone: "ok", text: `Отмечено: ${hits.map(({ row, lot }) => `${row.item.name} — ${lot.grn}`).join(", ")}` });
      setQuery("");
      return;
    }
    if (!scanLike(code)) return;
    setQuery("");
    // Как поле «Скан ГРН» доски: коды уходят по одному, каждый после ответа на предыдущий — два быстрых скана не идут
    // параллельно и ответ одного (в т.ч. 409) не затирается ответом другого.
    if (scanning.current) { queue.current.push(code); return; }
    await serverScan(code);
  }
  async function serverScan(code: string) {
    scanning.current = true;
    try {
      const result = await fulfillmentApi.scanGrnAny(code);
      const elsewhere = result.project && result.project !== project ? `Проект ${result.project}: ` : "";
      setScanNote({ tone: "ok", text: `${elsewhere}${result.message}`, scan: result });
      await reload?.();
    } catch (reason) {
      const text = failureText(reason, "Не удалось поставить ГРН в резерв");
      if (notAGrn(text)) { setQuery(code); setScanNote(null); return; }
      setScanNote({ tone: "err", text });
      if (reason instanceof ApiError && reason.status === 409) await reload?.();
    } finally {
      scanning.current = false;
      const next = queue.current.shift();
      if (next) await serverScan(next);
      else field.current?.focus();
    }
  }
  async function undoScan() {
    const scan = scanNote?.scan;
    if (!scan?.scan_id) return;
    try {
      await fulfillmentApi.undoScan(scan.project || project, scan.scan_id, scan.versions);
      setScanNote(null);
      await reload?.();
    } catch (reason) {
      // 409 — скан уже не отменить целиком: «отменить» уходит, данные перечитываются, причина остаётся.
      setScanNote({ tone: "err", text: failureText(reason, "Не удалось отменить") });
      if (reason instanceof ApiError && reason.status === 409) await reload?.();
    }
  }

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
      if (Number(line.issued) > 0) continue;
      if (line.lot) items.push({ label: `Снять резерв: ${kbLabel(request)}${line.lot.grn} · ${qty(line.reserved)} ${line.unit}`.trim(),
        run: () => run(() => fulfillmentApi.unbind(request.id, line.id, request.version)) });
      else if (isOffBook(line)) items.push({ label: `Снять «есть, не заведено»: ${kbLabel(request)}${qty(line.requirement)} ${line.unit}`.trim(),
        run: () => run(() => bulkApi.offBook(request.id, line.id, request.version, false)) });
    }
    for (const pair of row.waiting) {
      if (canCorrectUnit(pair.line)) items.push({ label: `Исправить единицу${many ? `: ${kbName(pair.request)}` : ""}…`, run: () => setFixing(pair) });
    }
    // Этикетка привязанной партии — последней в меню, по одной на партию; и у выданной позиции: это бумага, не склад.
    if (canPrintLot) {
      for (const lot of new Map(row.picked.flatMap(({ line }) => (line.lot ? [[line.lot.id, line.lot] as const] : []))).values()) {
        // Пока идёт другое действие окна, нажатие пропало бы молча — пункт выключен.
        items.push({ label: `Печать ГРН ${lot.grn}${lot.package ? ` · ${lot.package}` : ""}`, disabled: busy,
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
  const lookalikes = rows.filter((row) => row.item.group === "similar").length;
  const waitingRows = rows.filter((row) => row.item.group !== "picked").length;
  return <div className={`kit-table${narrow ? " is-narrow" : ""}${nothingPicked ? " is-unpicked" : ""}`}>
    <div className="kit-scan-row"><form className="kit-scan" onSubmit={(event) => void submit(event)}>
      <input ref={field} data-kit-scan="" type="search" value={query} autoFocus autoComplete="off" aria-label="Скан ГРН или поиск по набору"
        placeholder="Сканируйте ГРН с коробки — строка отметится сама; или ищите позицию, артикул, место"
        onChange={(event) => { setQuery(event.target.value); setScanNote(null); }} />
    </form><KbLegend /></div>
    {scanNote && <div className={scanNote.tone === "ok" ? "fb-scan-res" : "fb-scan-err"} role={scanNote.tone === "ok" ? "status" : "alert"}>
      <span>{scanNote.text}</span>
      {scanNote.scan?.scan_id && <button type="button" className="link-button" disabled={busy} onClick={() => void undoScan()}>отменить</button>}</div>}
    <div className="table-wrap" ref={wrap}><table className="grid kit-grid">
      <thead><tr>
        <th className="chk">{canEdit && <label className="kit-hit"><input type="checkbox" aria-label="Отметить все найденные" checked={allOn} disabled={!takeable.length}
          onChange={(event) => setChecked(event.target.checked ? new Set(takeable.map((row) => row.item.key)) : new Set())} /></label>}</th>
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
          const pin = pins.get(key);
          const items = menu(row);
          const unit = row.item.unit;
          const anchor = row.waiting[0] ?? row.picked[0];
          const inline = narrow ? <span className="kit-unit-inline"> {unit}</span> : null;
          const partly = num(row.item.taken) > 0 && num(row.item.waiting) > 0;
          const artCell = <td className="mono kit-art" data-label="Артикул КД">{row.item.article || "—"}</td>;
          const kbCells = requests.map((request, index) => {
            const cell = grid.cells.get(key)?.[index] ?? null;
            return cell ? <td key={request.id} className={`num kit-kb${edge(index)}`} data-kb={cell.state} title={cell.text} aria-label={cell.text}>{qty(cell.need)}</td>
              : <td key={request.id} className={`kit-kb is-out${edge(index)}`} title={`${kbColumnLabel(request)}: позиции нет`} aria-label={`${kbColumnLabel(request)}: позиции нет`} />;
          });
          const needCell = <td className="num kit-need" data-label="Нужно">{qty(row.item.need)}{inline}</td>;
          // Часть позиции взята — словом: «набрано N из M поз.» в шапке считает позиции каждой КБ, а строка здесь — на весь заказ.
          const gotCell = <td className="num kit-got" data-label="Взято">{num(row.item.taken) > 0 ? qty(row.item.taken) : "—"}{partly && <span className="kit-partly">частично</span>}</td>;
          const leftCell = <td className="num kit-left" data-label="Осталось">{num(row.item.waiting) > 0 ? <>{qty(row.item.waiting)}{inline}</> : "—"}</td>;
          const grnCell = <td className="mono kit-grn" data-label="ГРН">{pin ? <span title="Партия со скана — её возьмут первой">{pin.grn} · скан</span>
            : lot ? `${lot.grn}${lot.package ? ` · ${lot.package}` : ""}${row.item.lots.length > 1 ? ` +${row.item.lots.length - 1}` : ""}` : "—"}</td>;
          const freeCell = <td className="num kit-free" data-label="На месте">{lot && row.item.group !== "picked" ? qty(lot.free) : "—"}</td>;
          const label = `${row.item.name}${many ? ` (${row.item.kbs.map((kb) => kb.kb).join(", ")})` : ""}`;
          return <FragmentRow key={key}>
            <tr data-kit-item={key} className={`kit-row is-${row.item.group}${checked.has(key) ? " is-on" : ""}${focusKey === key ? " is-focus" : ""}`}
              // Фокус с клавиатуры (Tab) тоже выбирает строку; щелчок мышью — по `onClick`, после нажатия, а не на mousedown.
              onClick={() => setFocusKey(key)} onFocus={(event) => { if (keyboardFocus(event.target)) setFocusKey(key); }}>
              <td className="chk">{canEdit && row.takeable && <label className="kit-hit"><input type="checkbox" aria-label={`Взять: ${label}`}
                checked={checked.has(key)} disabled={busy} onChange={() => toggle(key)} /></label>}</td>
              <td className="loc kit-place" data-label="Место" title={row.site ? `Площадка ${row.site}` : undefined}>{row.place ? `${row.place}${row.site ? ` · ${row.site}` : ""}` : "—"}</td>
              <PickedCell item={row.item} />
              <td className="kit-name" title={row.item.name}>{row.item.name}</td>
              {narrow ? <>{leftCell}{grnCell}{kbCells}{needCell}{gotCell}{freeCell}{artCell}</>
                : <>{artCell}{kbCells}{needCell}{gotCell}{leftCell}<td className="kit-unit">{unit}</td>{grnCell}{freeCell}</>}
              {/* Телефон: столбцов КБ нет — раскладка по КБ строкой цветных меток в карточке позиции. */}
              <td className="kit-kb-marks" data-label="По КБ">{requests.map((request, index) => {
                const cell = grid.cells.get(key)?.[index];
                return cell ? <span key={request.id} className="kit-kb-mark" data-kb={cell.state} title={cell.text} aria-label={cell.text}>
                  {kbColumnLabel(request)} <b>{qty(cell.need)}</b></span> : null;
              })}</td>
              {!narrow && <td className="kit-note" data-label="Примечание" title={row.note || undefined}>{row.check && <b>{row.check}</b>}{row.check && row.rest ? " · " : ""}{row.rest}</td>}
              {/* «Берём» (владелец 17.12: «исправь кнопки»): кнопка строки одной ширины, слева у «⋯»; взять со склада
                  («Взять», «Выбрать…») — основная, «есть, не заведено» — исключение, пунктиром; без действия — пусто. */}
              <td className={`kit-take${(canEdit && (row.takeable || row.waiting.length > 0)) || (narrow && row.note) ? "" : " is-empty"}`}>{canEdit && row.takeable
                ? <button type="button" className="secondary small kit-take-one is-main" disabled={busy} aria-label={`Взять ${qty(row.item.take)} ${unit}: ${label}`}
                  onClick={(event) => { event.stopPropagation(); takeOne(row); }}>Взять {qty(row.item.take)}</button>
                // Позиция, где нужен выбор, — «Выбрать…» в той же ячейке, где у найденной «Взять» (действие строки — в её ячейке).
                : canEdit && row.item.group === "similar" && anchor ? <button type="button" className="secondary small kit-take-one is-main" disabled={busy}
                  onClick={(event) => { event.stopPropagation(); setPicker(picker?.key === key ? null : { kind: "lot", key }); }} aria-expanded={picker?.key === key}
                  aria-label={`Выбрать партию: ${label}`}>Выбрать…</button>
                // На складе позиции не нашлось, а она лежит в цеху: отметка «есть, не заведено» — в ячейке строки, а не только
                // в меню «…» (владелец 11.12: «почему я тут не могу сделать есть, не заведено?»).
                : canEdit && row.waiting.length > 0 ? <button type="button" className="secondary small kit-take-one kit-offbook-one" disabled={busy}
                  onClick={(event) => { event.stopPropagation(); setOffBookAt(offBookAt?.key === key ? null : { key, anchor: event.currentTarget }); }}
                  aria-expanded={offBookAt?.key === key} aria-label={`Есть, не заведено: ${label}`}>Есть, не заведено…</button>
                : null}{narrow && row.note && <span className="kit-take-note">{row.check && <b><span aria-hidden="true">⚠ </span>{row.check}</b>}{row.rest && <span>{row.rest}</span>}</span>}</td>
              <ActCell>
                <CardMenu items={items} label={row.item.name} />
                {offBookAt?.key === key && offBookAt.anchor.isConnected && (() => {
                  const bulk = bulkOf(row);
                  return <OffBookQtyPopover anchor={offBookAt.anchor} name={row.item.name} unit={unit} max={num(row.item.waiting)}
                    scope={bulk.kbs.length > 1 ? `по ${bulk.kbs.length} КБ` : undefined} busy={busy} onCancel={() => setOffBookAt(null)}
                    onConfirm={(quantity) => { setOffBookAt(null); setFocusKey(key); run(() => bindPosition(project, bulk, [], true, quantity)); }} />;
                })()}
              </ActCell>
            </tr>
            {picker?.key === key && anchor && <tr className="detail"><td colSpan={cols}><div className="kit-detail">
              {picker.kind === "lot"
                ? <LotPicker line={anchor.line} lots={lots} busy={busy} suggested={row.item.group === "picked" ? [] : row.item.lots}
                  reason={row.item.group === "similar" ? row.note : ""}
                  onPick={(lotId) => { setPicker(null); send([asItem(row, lotId, true)], key); }} />
                : <BulkLotsPanel project={project} position={bulkOf(row)} versionKey={stamp} suggested={asCandidates(row.item.lots)}
                  busy={busy} run={(operation) => { setFocusKey(key); run(operation); }} onClose={() => setPicker(null)} />}
            </div></td></tr>}
          </FragmentRow>;
        })}
        {!shown.length && <tr><td colSpan={cols} className="empty">{rows.length ? "По запросу ничего нет — сотрите слова." : "Позиций нет."}</td></tr>}
      </tbody>
    </table></div>
    <KitFoot busy={busy} steps={steps} onCancel={onCancel}
      take={canEdit && takeable.length > 0 ? { id: "take", label: `Взять отмеченные (${marked.length})`, run: take, disabled: !marked.length } : undefined}
      note={<>{canEdit && takeable.length > 0 && <span>Отмечено <b>{marked.length}</b> из {waitingRows}{marked.length > 0 && <> · в резерв: <b>{takeTotals(marked)}</b></>}</span>}
        {canEdit && !takeable.length && waitingRows > 0 && <span>{lookalikes ? `Проверьте похожие партии: ${lookalikes} поз.` : `Со склада взять нечего: не найдено ${waitingRows} поз.`}</span>}
        {why}</>} />
    {fixing && <CorrectUnitWindow request={fixing.request} line={fixing.line} project={projectOf(fixing.request)} close={() => setFixing(null)}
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

function PickedCell({ item }: { item: FulfillmentFoundItem }) {
  const articles = item.picked_articles ?? [];
  const title = pickedText(item);
  return <td className={`mono kit-picked${item.substitute ? " is-sub" : ""}`} data-label="Набрано" title={title || undefined}>
    {articles.length > 0 && <span className="kit-picked-in">{item.substitute && <span className="kit-sub">замена</span>}
      <span className="kit-picked-art">{articles[0]}</span>{articles.length > 1 && <span className="kit-picked-more"> +{articles.length - 1}</span>}</span>}</td>;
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
