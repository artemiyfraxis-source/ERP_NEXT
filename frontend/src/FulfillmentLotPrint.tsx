import { useState, useSyncExternalStore, useRef, type KeyboardEvent } from "react";
import { ApiError, failureText } from "./api";
import { COPIES_MAX, labelsApi, printResultText, type PrintResult } from "./LabelPrint";
import { useCanAct } from "./rights";
import { SCAN_PAUSE_MS } from "./PageWindow";

/* «Печать ГРН» при наборе (владелец 24.12.2026): та же печать этикетки партии, что на «Складе» (маршрут, шаблон, принтер,
   запись в журнале — всё серверное), не выходя из набора. Партию не выбирает и набор не меняет. Сканер, набрав код и Enter
   (или Tab, Enter, пробел) в поле или на кнопке, ничего не печатает. */

/** Столько знаков подряд поле «этикеток» не вмещает и руками не набирают: это скан. */
const SCAN_MIN = 3;
/** Ключ повтора годен столько: дальше нажатие — новая печать, а не ответ старой. */
const RETRY_KEPT_MS = 120_000;
/** Сколько ответ печати виден в строке, открытой заново. */
const NOTE_KEPT_MS = 60_000;

const countOf = (text: string) => (/^\d{1,2}$/.test(text.trim()) && Number(text) >= 1 && Number(text) <= COPIES_MAX ? Number(text) : null);

type Note = { text: string; failed: boolean };
type LotState = { copies: string; busy: boolean; note: Note | null; at: number;
  /** Ключ повтора живёт до ответа сервера: ответ потерялся — повторное нажатие получит то же задание, а не второе. */
  retry: { count: number; key: string; at: number } | null };

/* Состояние печати — по партии, а не по строке: поиск прячет строку и возвращает её, а запрос всё ещё идёт. */
const EMPTY: LotState = { copies: "1", busy: false, note: null, at: 0, retry: null };
const lots = new Map<string, LotState>();
const listeners = new Set<() => void>();
const subscribe = (listener: () => void) => { listeners.add(listener); return () => { listeners.delete(listener); }; };
const stateOf = (lotId: string) => lots.get(lotId) ?? EMPTY;
function patch(lotId: string, change: Partial<LotState>) {
  lots.set(lotId, { ...stateOf(lotId), ...change });
  listeners.forEach((listener) => listener());
}
/** Только для тестов: следующий тест начинает с пустой памяти печати. */
export const forgetLotPrints = () => lots.clear();

/** Один запрос на партию за раз; null — уже идёт. */
async function sendLot(lotId: string, count: number): Promise<Note | null> {
  if (stateOf(lotId).busy) return null;
  const kept = stateOf(lotId).retry;
  const retry = kept?.count === count && Date.now() - kept.at < RETRY_KEPT_MS ? kept : { count, key: crypto.randomUUID(), at: Date.now() };
  patch(lotId, { busy: true, note: null, retry });
  const answer = (note: Note, served: boolean) => {
    patch(lotId, { busy: false, note, at: Date.now(), ...(served ? { retry: null } : {}) });
    return note;
  };
  try {
    const result: PrintResult = await labelsApi.printLot(lotId, count, retry.key);
    const sent = result.status === "queued" || result.status === "printed";
    // «Отправлено», а не «напечатано»: задание в очереди, бумага — дело принтера; что ответил сервер — тут же.
    return answer(sent ? { text: [`отправлено на печать: ${result.copies}`, result.reason].filter(Boolean).join(" · "), failed: false }
      : { text: printResultText(result), failed: true }, true);
  } catch (reason) {
    // отказ — ответ: задания нет; ответа нет или 5xx (502/504 прокси: сервер мог успеть) — тот же ключ уйдёт ещё раз
    return answer({ text: failureText(reason, "Этикетка не напечатана"), failed: true }, reason instanceof ApiError && reason.status < 500);
  }
}

/** Фокус туда, где ждут скан: поле набора этого окна; в окне без него — само окно (Enter сканера ничего не нажмёт). */
export function focusScan(from: Element | null) {
  const win = from?.closest("[data-page-window]");
  const field = win?.querySelector<HTMLInputElement>("[data-kit-scan]");
  if (field) { field.focus({ preventScroll: true }); field.select(); return field; }
  const box = win?.querySelector<HTMLElement>('[role="dialog"]');
  if (box) box.focus({ preventScroll: true });
  else (from as HTMLElement | null)?.blur?.();
  return null;
}

/** Скан, набранный не в то поле, уходит в поле набора и обрабатывается как обычный. */
function passScan(from: Element, code: string) {
  const field = focusScan(from);
  if (!field) return;
  Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")!.set!.call(field, code);
  field.dispatchEvent(new Event("input", { bubbles: true }));
  window.setTimeout(() => field.form?.requestSubmit());  // после того как поле приняло значение
}

/** Печать одной этикетки из меню «⋯» строки: ответ — в общей строке окна. */
export async function printOneLabel(lotId: string, grn: string): Promise<{ message: string }> {
  const note = await sendLot(lotId, 1);
  if (!note) return { message: `${grn}: печать уже идёт` };
  if (note.failed) throw new Error(`${grn}: ${note.text}`);
  return { message: `${grn}: ${note.text}` };
}

/** Право то же, что у маршрута печати: «Склад — правка» или «Комплектация — правка». */
export function useCanPrintLot() {
  const warehouse = useCanAct("warehouse");
  const fulfillment = useCanAct("fulfillment");
  return warehouse || fulfillment;
}

export function LotPrintKey({ lotId, grn }: { lotId: string; grn: string }) {
  const allowed = useCanPrintLot();
  useState(() => {
    const kept = lots.get(lotId);
    if (kept && !kept.busy && kept.note && Date.now() - kept.at > NOTE_KEPT_MS) lots.set(lotId, { ...EMPTY, retry: kept.retry });
  });
  const { copies, busy, note: done } = useSyncExternalStore(subscribe, () => stateOf(lotId));
  const burst = useRef({ text: "", last: 0, before: "" });
  if (!allowed) return null;

  function print() {
    const count = countOf(copies);
    if (count === null) { patch(lotId, { note: { text: `Этикеток — от 1 до ${COPIES_MAX}`, failed: true }, at: Date.now() }); return; }
    void sendLot(lotId, count);
  }

  /** Enter здесь не делает ничего. Скан (знаки подряд и Enter или Tab) не печатает: число остаётся прежним, код уходит в
      поле набора; пробел внутри него кнопку не нажимает. */
  function guardKey(event: KeyboardEvent) {
    if (event.ctrlKey || event.metaKey || event.altKey) return;
    const typed = burst.current;
    const now = Date.now();
    if (now - typed.last > SCAN_PAUSE_MS) typed.text = "";
    if (event.key === "Enter" || event.key === "Tab") {
      const code = typed.text.trim();
      typed.text = "";
      if (event.key === "Enter" || code.length >= SCAN_MIN) event.preventDefault();
      if (code.length < SCAN_MIN) return;
      patch(lotId, { copies: typed.before, note: null });
      passScan(event.currentTarget, code);
    } else if (event.key.length === 1) {
      if (!typed.text) typed.before = stateOf(lotId).copies;
      typed.text += event.key;
      typed.last = now;
      if (event.key === " " && event.currentTarget.tagName === "BUTTON" && typed.text.trim()) event.preventDefault();
    } else if (event.key !== "Shift" && event.key !== "CapsLock") typed.text = "";
  }

  // Ответ — под всей ячейкой, а не только под полем с кнопкой: иначе он в четыре строки.
  return <><span className="lot-print">
    <input className="lot-print-copies" type="text" name="copies" inputMode="numeric" maxLength={2} autoComplete="off" spellCheck={false} value={copies}
      aria-label={`Этикеток ${grn}`} title={`Сколько этикеток, 1–${COPIES_MAX}`} aria-invalid={countOf(copies) === null}
      onFocus={(event) => event.target.select()} onChange={(event) => patch(lotId, { copies: event.target.value, note: null })}
      onKeyDown={guardKey} />
    <button type="button" className="secondary small lot-print-key" disabled={busy} aria-label={`Печать ГРН ${grn}`} title="Печать ГРН"
      onKeyDown={guardKey} onKeyUp={(event) => { if (event.key === " " && burst.current.text.trim()) event.preventDefault(); }}
      // Фокус после нажатия уходит в поле набора: следующий скан не в кнопку и не в пустоту.
      onClick={(event) => { print(); focusScan(event.currentTarget); }}>
      <svg viewBox="0 0 16 16" width="14" height="14" aria-hidden="true" focusable="false">
        <path d="M4 2h8v3H4zM2 6h12a1 1 0 0 1 1 1v5h-3v2H4v-2H1V7a1 1 0 0 1 1-1zm3 5v2h6v-2z" fill="currentColor" />
      </svg>
      <span className="lot-print-word">{busy ? "Печать…" : "Печать ГРН"}</span>
    </button>
  </span>
    {done && <span className={done.failed ? "lot-print-note is-failed" : "lot-print-note"} role={done.failed ? "alert" : "status"}>{done.text}</span>}
  </>;
}
