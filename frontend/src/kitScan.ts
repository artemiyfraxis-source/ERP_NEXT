import { useLayoutEffect, useReducer, useState } from "react";
import { ApiError, failureText, fulfillmentApi, type FulfillmentRequest, type FulfillmentScanResult } from "./api";
import { latinKeys, notAGrn } from "./FulfillmentPick";
import { positionKey } from "./fulfillmentShared";
import { leaveButton } from "./scanHandoff";
import type { KitRow } from "./FulfillmentKitTable";

/* Сканы и галочки окна «Набор» — на ОКНО, а не на таблицу (проверка 27.12.2026): уход на вкладку КБ снимает таблицу с
   экрана, но коробка, которую сервер ставит в резерв, и очередь за ней те же. Вернулись — новая таблица видит ту же
   очередь и те же ответы, а новый скан ждёт прежнего. Окно закрыли — ответ в пути ничего больше не отправляет. */

/** Полоса над таблицей: `ok` — встала в резерв («отменить») · `err` — не встала и почему · `ask` — этому заказу не нужна ·
    `info` — уже в резерве, скан повторный · `gone` — партия строки пропала, галочка снята. */
export interface ScanNote { id: number; tone: "ok" | "err" | "ask" | "info" | "gone"; text: string; code: string; scan?: FulfillmentScanResult }
let noteId = 0;
const noteOf = (tone: ScanNote["tone"], text: string, code: string, scan?: FulfillmentScanResult): ScanNote => ({ id: noteId += 1, tone, text, code, scan });

/** Новая полоса сверху. «Встала в резерв» — одна, последняя, и убирает её только следующая такая же: отказ на повторный
    скан той же коробки «отменить» не отнимает. Непоставленная коробка остаётся, пока её не поставили, не отсканировали
    снова или не закрыли «×». */
const withNote = (list: ScanNote[], note: ScanNote) => [note, ...list.filter((old) => (old.tone === "ok" ? note.tone !== "ok"
  : old.code !== note.code && !(old.tone === "info" && note.tone === "ok")))];

/** Код без разницы в раскладке, регистре и пробелах. */
const sameCode = (code: string) => latinKeys(code.replace(/\s+/g, ""));

/** Что значит отказ на скан. `nobody` — коробка здесь никому не нужна: только на него есть вопрос о другом заказе ·
    `picked` — позиция уже набрана или в партии нечего брать: так отвечает и повторный скан поставленной коробки · `label` —
    не этикетка ГРН · `other` — карантин, удержание, чужое давальческое, резерв другой КБ, другая единица и всё незнакомое:
    слова сервера, без вопроса и без «уже в резерве». */
type Refusal = "nobody" | "picked" | "label" | "other";
/** Код причины с сервера (полоса F06) → что он значит. Остальные коды — `not_issuable`, `held_by_other_kb`, `unit_mismatch`,
    `lot_empty`, … — и любой новый: `other`, что бы ни говорил текст. */
const REFUSAL_BY_REASON: Record<string, Refusal> = { no_waiting_position: "nobody", already_picked: "picked", no_free_stock: "picked", not_a_grn: "label" };
/** Код — `reason` рядом с `detail`; прежний сервер его не присылает — тогда решает текст. */
function refusalOf(reason: unknown, text: string): Refusal {
  const code = reason instanceof ApiError ? (reason.body as { reason?: unknown } | null | undefined)?.reason : undefined;
  if (typeof code === "string" && code) return Object.hasOwn(REFUSAL_BY_REASON, code) ? REFUSAL_BY_REASON[code] : "other";
  if (notAGrn(text)) return "label";
  if (!(reason instanceof ApiError && reason.status === 422)) return "other";
  if (/нет ждущей позиции/i.test(text)) return "nobody";
  return /уже набрана|нет доступного остатка/i.test(text) ? "picked" : "other";
}

/** Отказ уже говорит, как взять партию: правило `other_colour` рядом с кодом; ответ без правила — по названной кнопке. */
function saysWhatToDo(reason: unknown, text: string): boolean {
  const rule = reason instanceof ApiError ? (reason.body as { rule?: unknown } | null | undefined)?.rule : undefined;
  return typeof rule === "string" && rule ? rule === "other_colour" : text.includes("«Выбрать…»");
}

/** Что сейчас на экране: таблица отдаёт это сессии на каждой отрисовке. */
export interface KitLive {
  busy: boolean;
  rows: KitRow[];
  requests: FulfillmentRequest[];
  reload?: () => void | Promise<void>;
  onDirty?: (dirty: boolean) => void;
  /** Есть ли строки по этим словам. */
  finds: (words: string) => boolean;
  search: (words: string) => void;
  focusRow: (key: string) => void;
  /** Похожая строка («Выбрать…»), которой сервер предложил эту партию. */
  alike: (code: string) => KitRow | undefined;
}

export interface KitSession {
  project: string;
  win: Element | null;
  mounted: boolean;
  live: KitLive | null;
  changed: () => void;
  /** Галочки, которые поставил или снял человек (и снятые вместе с пропавшей партией). */
  choice: ReadonlyMap<string, boolean>;
  notes: ScanNote[];
  /** `typed` — код набран в поле руками, а не прочитан сканером. */
  queue: Array<{ code: string; typed: boolean }>;
  /** Код, который сейчас у сервера. */
  sending: string | null;
  undoing: boolean;
  /** Поставленное в резерв из этого окна и не отменённое. */
  placed: Map<string, FulfillmentScanResult>;
  /** Строки, которые человек видел последними: с ними сравнивается новый ответ склада. */
  seen: KitRow[] | null;
}

const newSession = (project: string, initial?: FulfillmentScanResult): KitSession => {
  const session: KitSession = { project, win: null, mounted: false, live: null, changed: () => {}, choice: new Map(), notes: [], queue: [], sending: null, undoing: false, placed: new Map(), seen: null };
  if (initial) { session.notes = [noteOf("ok", initial.message, initial.grn, initial)]; remember(session, initial.grn, initial); }
  return session;
};
const sessions = new WeakMap<Element, KitSession>();

/** Сессия окна: первая таблица окна её заводит, следующие берут готовую. */
export function useKitSession(project: string, root: { current: Element | null }, initial?: FulfillmentScanResult) {
  const [session, setSession] = useState(() => newSession(project, initial));
  const [, redraw] = useReducer((count: number) => count + 1, 0);
  useLayoutEffect(() => {
    const win = root.current?.closest("[data-page-window]") ?? null;
    const kept = win ? sessions.get(win) : undefined;
    const own = kept?.project === project ? kept : session;
    own.win = win;
    own.mounted = true;
    own.changed = redraw;
    if (win) sessions.set(win, own);
    if (own !== session) setSession(own);
    return () => { own.mounted = false; own.changed = () => {}; };
  }, []);  // eslint-disable-line react-hooks/exhaustive-deps
  return session;
}

/** Окно ещё открыто — пусть таблицы сейчас и нет на экране (вкладка КБ). */
const isOpen = (session: KitSession) => (session.win ? session.win.isConnected : session.mounted);
export const codesOf = (session: KitSession) => [...(session.sending === null ? [] : [session.sending]), ...session.queue.map((item) => item.code)];
export const isPending = (session: KitSession) => session.sending !== null || session.queue.length > 0;

function tell(session: KitSession, note: ScanNote) { session.notes = withNote(session.notes, note); session.changed(); }
export function dropNotes(session: KitSession, drop: (note: ScanNote) => boolean) {
  session.notes = session.notes.filter((note) => !drop(note));
  session.changed();
}
export function choose(session: KitSession, keys: string[], on: boolean) {
  session.choice = new Map([...session.choice, ...keys.map((key) => [key, on] as const)]);
  session.changed();
}
export const isOn = (session: KitSession, row: KitRow) => row.takeable && (session.choice.get(row.item.key) ?? row.item.group === "found");

/** Новый ответ склада: у отмеченной строки пропала партия (не мы её взяли) — галочка снимается и об этом сказано; вернётся
    партия — отметит её человек, а не таблица. */
export function noticeGone(session: KitSession, rows: KitRow[]) {
  const before = session.seen;
  session.seen = rows;
  if (!before || before === rows) return;
  const now = new Map(rows.map((row) => [row.item.key, row]));
  const gone = before.filter((row) => {
    const next = now.get(row.item.key);
    return isOn(session, row) && next && !next.takeable && next.waiting.length > 0 && next.taken <= row.taken;
  });
  if (!gone.length) return;
  choose(session, gone.map((row) => row.item.key), false);
  tell(session, noteOf("gone", `Галочка снята, свободной партии больше нет: ${gone.map((row) => `«${row.item.name}»${row.item.lots[0] ? ` (была ${row.item.lots[0].grn})` : ""}`).join(", ")}`, `gone-${noteId}`));
}

function remember(session: KitSession, code: string, result: FulfillmentScanResult) {
  for (const key of [code, result.grn]) if (key) session.placed.set(sameCode(key), result);
}
/** Коробка, поставленная из этого окна и всё ещё в резерве; у этого заказа — по строкам заявок: резерв могли снять в «⋯». */
function stillPlaced(session: KitSession, code: string) {
  const result = session.placed.get(sameCode(code));
  if (!result) return undefined;
  // Пустой проект — ручная заявка без проекта: тоже не этот заказ, её строк на экране нет.
  if (result.project !== session.project) return result;
  const requests = session.live?.requests ?? [];
  // Заявки на экране ещё не перечитаны после этого скана (второй код шёл в очереди следом) — верим самому скану.
  const stale = requests.some((request) => (result.versions?.[request.id] ?? 0) > request.version);
  return stale || requests.some((request) => request.lines?.some((line) => line.lot?.id === result.lot_id)) ? result : undefined;
}
const whereOf = (result: FulfillmentScanResult) => (result.project ? `${result.project} ${result.kb}`.trim() : ["заявка без проекта", result.kb].filter(Boolean).join(", "));
const already = (code: string, result: FulfillmentScanResult) =>
  noteOf("info", `${result.grn || code} уже в резерве: ${whereOf(result)}. Повторный скан ничего не изменил.`, code);

function placedOk(session: KitSession, code: string, result: FulfillmentScanResult) {
  remember(session, code, result);
  const elsewhere = result.project === session.project ? "" : result.project ? `Проект ${result.project}: ` : "Заявка без проекта: ";
  tell(session, noteOf("ok", `${elsewhere}${result.message}`, code, result));
  const wanted = positionKey({ article: result.article, name: result.name ?? "", unit: result.unit });
  const row = elsewhere ? undefined : session.live?.rows.find((item) => positionKey(item.item) === wanted);
  if (row) session.live?.focusRow(row.item.key);
}
/** Отказ сервера ничего не записал; без ответа и при 409 таблица перечитывается — на экране то, что на самом деле. */
const rereadAfter = async (session: KitSession, reason: unknown) => { if (!(reason instanceof ApiError) || reason.status === 409) await session.live?.reload?.(); };

async function scanHere(session: KitSession, code: string, typed: boolean) {
  try {
    // Как скан с доски: партия действует сама по себе, версии заявок не сверяются — только проект этот.
    const result = await fulfillmentApi.scanGrn(session.project, code);
    placedOk(session, code, { ...result, project: session.project });
    await session.live?.reload?.();
  } catch (reason) {
    const text = failureText(reason, "Не удалось поставить ГРН в резерв");
    const refusal = refusalOf(reason, text);
    // Не этикетка ГРН — это поиск, если набрано руками или что-то найдётся (сканер прочёл полку). Чужая наклейка без
    // совпадений — слова сервера: пустая таблица не объяснила бы, что отсканировали не то.
    if (refusal === "label" && (typed || session.live?.finds(code))) { session.live?.search(code); return; }
    const placed = refusal === "nobody" || refusal === "picked" ? stillPlaced(session, code) : undefined;
    if (placed) { tell(session, already(code, placed)); return; }
    const alike = session.live?.alike(code);
    if (alike) session.live?.focusRow(alike.item.key);
    // Другой цвет: отказ сам называет цвета и «Выбрать…» — второй такой совет в той же полосе не нужен.
    const said = alike && !saysWhatToDo(reason, text) ? `${text}. В этом заказе она похожа на «${alike.item.name}» — проверьте и возьмите через «Выбрать…» в строке` : text;
    // «Подберите вручную» — совет не к вопросу «отдать другому заказу?».
    if (refusal === "nobody") tell(session, noteOf("ask", said.replace(/\s*—\s*подбер\S+ (позицию )?вручную\.?/, ""), code));
    else tell(session, noteOf("err", said.includes(code) ? said : `${code}: ${said}`, code));
    await rereadAfter(session, reason);
  }
}

/** Одно дело за раз: пока оно идёт, коды ждут. */
async function working(session: KitSession, code: string, act: () => Promise<void>) {
  session.sending = code;
  session.changed();
  try { await act(); } finally { session.sending = null; session.undoing = false; session.changed(); }
}
/** Коды уходят по одному, каждый после ответа на предыдущий и после действия окна: два быстрых скана не идут
    параллельно, и скан во время «Взять» не пропадает, а ждёт. */
export async function pump(session: KitSession) {
  while (session.sending === null && !session.live?.busy && session.queue.length && isOpen(session)) {
    const next = session.queue.shift()!;
    await working(session, next.code, () => scanHere(session, next.code, next.typed));
  }
  // Таблицы на экране нет, а окно открыто: «есть незаконченное» снимает очередь, а не таблица.
  if (!session.mounted && isOpen(session) && !isPending(session)) session.live?.onDirty?.(false);
}
export function accept(session: KitSession, code: string, typed: boolean) {
  session.queue.push({ code, typed });
  session.changed();
  void pump(session);
}
/** Действие из полосы — с тем же замком, что у сканов. */
async function fromNote(session: KitSession, code: string, act: () => Promise<void>) {
  if (session.sending !== null || session.live?.busy) return;
  leaveButton();
  await working(session, code, act);
  await pump(session);
}
/** «Поставить другому заказу»: человек ответил на вопрос — сервер ищет, кто ждёт эту коробку, и называет его. */
export const giveElsewhere = (session: KitSession, note: ScanNote) => fromNote(session, note.code, async () => {
  const placed = stillPlaced(session, note.code);
  if (placed) { tell(session, already(note.code, placed)); return; }
  try {
    placedOk(session, note.code, await fulfillmentApi.scanGrnAny(note.code));
    await session.live?.reload?.();
  } catch (reason) {
    const text = failureText(reason, "Не удалось поставить ГРН в резерв");
    tell(session, noteOf("err", text.includes(note.code) ? text : `${note.code}: ${text}`, note.code));
    await rereadAfter(session, reason);
  }
});
export const undoScan = (session: KitSession, note: ScanNote) => fromNote(session, note.code, async () => {
  const scan = note.scan;
  if (!scan?.scan_id) return;
  session.undoing = true;
  session.changed();
  try {
    await fulfillmentApi.undoScan(scan.project || session.project, scan.scan_id, scan.versions);
    for (const [key, result] of session.placed) if (result.scan_id === scan.scan_id) session.placed.delete(key);
    dropNotes(session, (old) => old.id === note.id || (old.tone === "info" && old.code === note.code));
    await session.live?.reload?.();
  } catch (reason) {
    // 409 — скан уже не отменить целиком: «отменить» уходит, данные перечитываются, причина остаётся.
    dropNotes(session, (old) => old.id === note.id);
    tell(session, noteOf("err", failureText(reason, "Не удалось отменить"), note.code));
    await rereadAfter(session, reason);
  }
});
