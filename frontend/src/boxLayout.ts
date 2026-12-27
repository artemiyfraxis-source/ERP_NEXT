import type { Shipment } from "./api";
import { parseDecimal } from "./decimalInput";
import { round2 } from "./intakeStages";
import { checkQuantity, isQuantityError } from "./shipQuantity";

/* Раскладка по местам — одна у упаковки и у перевыпуска PL/DN. Штуки в месте — только целые (владелец 17.12.2026: печаталось
   «5,5 шт»); то же правило держит сервер (`check_boxes`), обоих сверяет таблица `__fixtures__/boxPieces.json`. */

export interface BoxDraft { kind: string; dims: string; net: string; gross: string; seal: string; q: Record<string, string> }
export interface PackItem { index: string; name?: string; qty: number; unit: string }
type Stored = Pick<Shipment["boxes"][number], "items">;

/** Столько мест принимает сервер в одной отправке. */
export const MAX_BOXES = 30;
export const blankBox = (): BoxDraft => ({ kind: "Короб", dims: "", net: "", gross: "", seal: "", q: {} });
export const fmt = (value: number) => String(round2(value)).replace(".", ",");
const WEIGHT = /^\d+([.,]\d+)?$/;
const amount = (text: string | undefined) => parseDecimal(text) ?? 0;
const isPieces = (unit: string) => isQuantityError(checkQuantity("0,5", { unit }));

/** Одно место — в нём всё упакованное, пока человек сам не вписал другое: сменили количество КБ — место идёт следом. */
export function filled(boxes: BoxDraft[], items: PackItem[]): BoxDraft[] {
  return boxes.length !== 1 ? boxes : [{ ...boxes[0], q: Object.fromEntries(items.map((item) => [item.index, boxes[0].q[item.index] ?? fmt(item.qty)])) }];
}

/** Правка полей места. Меняют не показанное, а набранное: у единственного места невписанное количество так и идёт за КБ. */
export const changeBox = (boxes: BoxDraft[], at: number, patch: Partial<BoxDraft>): BoxDraft[] =>
  boxes.map((box, position) => position === at ? { ...box, ...patch, q: { ...box.q, ...patch.q } } : box);

/** Поровну: целые штуки — остаток по одной в первые места; дробные — по сотым. У старой записи с дробным остатком дробь — в первом. */
export function spread(boxes: BoxDraft[], items: PackItem[]): BoxDraft[] {
  const count = boxes.length;
  return boxes.map((box, at) => ({ ...box, q: Object.fromEntries(items.map(({ index, qty, unit }) => {
    const pieces = isPieces(unit), step = pieces || Number.isInteger(qty) ? 1 : 0.01;
    const steps = pieces ? Math.floor(qty) : Math.round(qty / step);
    const share = Math.floor(steps / count) + (at < steps % count ? 1 : 0);
    return [index, fmt(share * step + (pieces && at === 0 ? qty - steps : 0))];
  })) }));
}

/** Новое место получает то, что ещё не разложено. */
export function addBox(boxes: BoxDraft[], items: PackItem[]): BoxDraft[] {
  const rest = items.map((item) => [item.index, round2(item.qty - boxes.reduce((sum, box) => sum + amount(box.q[item.index]), 0))] as const);
  return [...boxes, { ...blankBox(), kind: boxes[boxes.length - 1]?.kind ?? "Короб", q: Object.fromEntries(rest.filter(([, left]) => left > 0).map(([index, left]) => [index, fmt(left)])) }];
}

/** Убранное место не теряет штуки: они переходят в последнее из оставшихся. */
export function removeBox(boxes: BoxDraft[], at: number, items: PackItem[]): BoxDraft[] {
  const next = boxes.filter((_, position) => position !== at);
  if (next.length === 1) return [{ ...next[0], q: {} }];
  const last = next[next.length - 1], gone = boxes[at];
  const q = { ...last.q };
  for (const item of items) if (amount(gone.q[item.index]) > 0) q[item.index] = fmt(amount(q[item.index]) + amount(gone.q[item.index]));
  return [...next.slice(0, -1), { ...last, q }];
}

/** Отказы под полями количества: по месту — КБ → слова. `stored` — места, которые у отправки уже записаны: дробь, записанная до
 *  правила, не держит сохранение, пока её не меняли. Набрано дробно — дробь допустима у одного места. */
export function quantityProblems(boxes: Array<Pick<BoxDraft, "q">>, items: PackItem[], stored: Stored[] = []): Array<Record<string, string>> {
  const problems: Array<Record<string, string>> = boxes.map(() => ({}));
  for (const item of items) {
    const kept = stored.flatMap((box) => box.items.filter((held) => held.item_index === item.index).map((held) => round2(Number(held.quantity))));
    let odd = !Number.isInteger(item.qty);
    boxes.forEach((box, at) => {
      const text = box.q[item.index];
      if (!text?.trim()) return;
      const number = checkQuantity(text, { allowZero: true });
      if (isQuantityError(number)) { problems[at][item.index] = number.error; return; }
      const whole = checkQuantity(text, { unit: item.unit, allowZero: true });
      if (!isQuantityError(whole)) return;
      const known = kept.indexOf(round2(number.value));
      if (known >= 0) kept.splice(known, 1); else if (odd) odd = false; else problems[at][item.index] = whole.error;
    });
  }
  return problems;
}

export interface BoxesState {
  quantities: Array<Record<string, string>>;
  /** Отказ веса под полем (не число) и вопрос: брутто меньше нетто — предупреждение, упаковать можно. */
  weights: Array<{ net: string; gross: string; low: boolean }>;
  laid: Array<PackItem & { got: number }>;
  empty: number[];
  /** Поля с отказом: «КБ7 в месте 2», «брутто, место 1». */
  wrong: string[];
  ok: boolean;
  /** Брутто отправки: сумма — только когда вес внесён у всех мест (так же считает сервер), иначе — у каких его нет. */
  gross: { sum: number; missing: number[] };
}

/** Что у отправки уже есть: её места и сколько штук каждой КБ в ней набрано. */
export interface Held { boxes: Stored[]; picked: Record<string, number> }
const EMPTY: Held = { boxes: [], picked: {} };
/** Места как у сервера: своя раскладка, иначе всё набранное — одним местом. */
export function heldBy(shipment: Pick<Shipment, "boxes" | "lines"> | null): Held {
  const picked: Record<string, number> = {};
  for (const line of shipment?.lines ?? []) { const quantity = Number(line.picked); if (quantity > 0) picked[line.item_index] = round2((picked[line.item_index] ?? 0) + quantity); }
  const items = Object.entries(picked).map(([item_index, quantity]) => ({ item_index, quantity: String(quantity) }));
  return { picked, boxes: shipment?.boxes.length ? shipment.boxes : items.length ? [{ items }] : [] };
}

/** Всё о раскладке разом. `held` — отправка, в которую добавляют: новые места нумеруются следом, как на печати, а дробь судится по
 *  всей отправке — её местам, набранному в ней и добавленному, которое сервер уже положил одним местом. */
export function boxesState(boxes: BoxDraft[], items: PackItem[], stored: Stored[] = [], held: Held = EMPTY): BoxesState {
  const first = held.boxes.length;
  const added: Stored = { items: items.map((item) => ({ item_index: item.index, quantity: String(round2(item.qty)) })) };
  const quantities = !first ? quantityProblems(boxes, items, stored) : quantityProblems(
    [...held.boxes.map((box) => ({ q: Object.fromEntries(box.items.map((item) => [item.item_index, String(item.quantity)])) })), ...boxes],
    items.map((item) => ({ ...item, qty: round2(item.qty + (held.picked[item.index] ?? 0)) })), [...held.boxes, added]).slice(first);
  const place = (at: number) => first + at + 1;
  const bad = (text: string) => text.trim() && !WEIGHT.test(text.trim()) ? "число в кг, например 12,5" : "";
  const weights = boxes.map((box) => {
    const net = bad(box.net), gross = bad(box.gross);
    return { net, gross, low: !net && !gross && Boolean(box.net.trim() && box.gross.trim()) && amount(box.gross) < amount(box.net) };
  });
  const laid = items.map((item) => ({ ...item, got: round2(boxes.reduce((sum, box) => sum + amount(box.q[item.index]), 0)) }));
  const empty = items.length ? boxes.flatMap((box, at) => items.every((item) => !(amount(box.q[item.index]) > 0)) ? [place(at)] : []) : [];
  const wrong = boxes.flatMap((_, at) => [...Object.keys(quantities[at]).map((index) => `${index} в месте ${place(at)}`),
    ...(weights[at].net ? [`нетто, место ${place(at)}`] : []), ...(weights[at].gross ? [`брутто, место ${place(at)}`] : [])]);
  const missing = boxes.flatMap((box, at) => box.gross.trim() ? [] : [place(at)]);
  return { quantities, weights, laid, empty, wrong, ok: items.length > 0 && !wrong.length && !empty.length && laid.every((item) => Math.abs(item.got - item.qty) < 0.005),
    gross: { sum: round2(boxes.reduce((sum, box) => sum + amount(box.gross), 0)), missing } };
}

/** Тело запроса мест: число — из набранного («1 000» — тысяча), пустое и ноль — «в этом месте её нет». */
export const boxesBody = (boxes: BoxDraft[], items: PackItem[]) => boxes.map((box) => ({
  kind: box.kind, dims: box.dims.trim(), net: box.net.trim(), gross: box.gross.trim(), seal: box.seal.trim(),
  items: items.map((item) => ({ item_index: item.index, quantity: String(amount(box.q[item.index])) })).filter((item) => Number(item.quantity) > 0),
}));
