import { useEffect, useRef, useState, type KeyboardEvent as ReactKeyboardEvent, type RefObject } from "react";
import { latinKeys } from "./FulfillmentPick";

/* Сканер штрихкода «в клавиатуру» на экране стенда ВАЦ: работает везде на странице, без выбора поля.

   Скан — быстрая очередь клавиш, оканчивающаяся Enter: каждая следующая клавиша приходит не позже SCAN_MAX_GAP_MS после
   предыдущей, символов не меньше SCAN_MIN_LENGTH. Человек печатает медленнее (≥ 80–100 мс между клавишами), а одиночный
   Enter — не скан. Хук слушает, только пока не стоит курсор в поле ввода (input, textarea, select, contenteditable) и
   пока сверху нет другого окна, кроме окна стенда (`windowRef`): так он не крадёт клавиши у форм и `PageWindow`. Он
   ничего не отменяет (`preventDefault` не вызывается): обычные клавиши работают как всегда. */

/** Самый большой промежуток между клавишами одного скана, мс (сканеры шлют 5–30 мс; человек — от 80). */
export const SCAN_MAX_GAP_MS = 50;
/** Меньше символов — не скан (случайные клавиши, «Enter»). */
export const SCAN_MIN_LENGTH = 4;
/** Длиннее — не скан (залипшая клавиша, вставка). */
export const SCAN_MAX_LENGTH = 128;

/* Этикетка, набранная сканером при русской раскладке, приходит русскими буквами по тем же клавишам: «FRX.831K.KB2.3» →
   «АКЧю831ЛюЛИ2ю3». Переводим обратно (та же таблица, что у скана склада), только если текст похож на такой набор:
   есть русские буквы и нет ни латинских букв, ни точки (настоящая русская этикетка «СИ.042» точку и латиницу сохраняет). */
const HAS_CYRILLIC = /[А-ЯЁа-яё]/;
const HAS_LATIN_OR_DOT = /[A-Za-z.]/;

/** Текст скана как его набрал сканер, исправленный на латинскую раскладку, когда он набран в русской. */
export function scanText(raw: string): string {
  const text = raw.trim();
  if (HAS_CYRILLIC.test(text) && !HAS_LATIN_OR_DOT.test(text)) return latinKeys(text);
  return text;
}

/** Сканер шлёт Shift перед заглавной буквой: это не конец и не разрыв скана. */
const MODIFIERS = new Set(["Shift", "CapsLock", "AltGraph", "Control", "Alt", "Meta"]);

function typing(target: EventTarget | null): boolean {
  const element = target instanceof HTMLElement ? target : null;
  const active = document.activeElement instanceof HTMLElement ? document.activeElement : null;
  return [element, active].some((node) =>
    node !== null && (node.isContentEditable || ["INPUT", "TEXTAREA", "SELECT"].includes(node.tagName)));
}

/** Другое окно поверх стенда: страничное окно, которое не содержит окно стенда, или любое другое диалоговое. */
function covered(root: HTMLElement | null): boolean {
  const windows = Array.from(document.querySelectorAll<HTMLElement>("[data-page-window]")).filter((node) => !node.hidden);
  const top = windows[windows.length - 1];
  if (top && !(root && top.contains(root))) return true;
  return document.querySelector("[role=dialog]:not(.page-window), [role=menu], [role=listbox]") !== null;
}

/** Enter радиосканера отстаёт от кода: в пределах этой паузы (мс) он ещё конец скана (как у вопроса в `PageWindow`). */
export const SCAN_END_MS = 1000;

/** Поле, которое заполняют словами (причина повтора): скан — не ответ. Код узнаётся по темпу, тем же правилом, что скан этикетки; в поле
 *  возвращается то, что было до него, а Enter, Tab и пробел в его конце ничего не нажимают и фокус не уводят. `fromScanner` ставят первым в
 *  onKeyDown поля или его формы: true — клавиша сканера, больше с ней ничего не делают. `refused` — скан был, с тех пор руками ничего не
 *  ввели (`answered` — ввели не клавишами: выбрали готовое). Время берём у самой клавиши: занятая страница отдаёт набранное пачкой. */
export function useHandTyped(value: string, onValue: (text: string) => void) {
  const burst = useRef({ keys: 0, last: Number.NEGATIVE_INFINITY, before: "", scan: false });
  const [refused, setRefused] = useState(false);
  const fromScanner = (event: ReactKeyboardEvent): boolean => {
    if (event.ctrlKey || event.metaKey || event.altKey || event.nativeEvent.isComposing) return false;
    const now = burst.current, pause = event.timeStamp - now.last, ends = event.key === "Enter" || event.key === "Tab" || event.key === " ";
    if (MODIFIERS.has(event.key)) { if (pause <= SCAN_MAX_GAP_MS) now.last = event.timeStamp; return false; }   // Shift перед буквой — в том же темпе
    if (now.scan && ends && pause <= SCAN_END_MS) { event.preventDefault(); return true; }
    if (pause > SCAN_MAX_GAP_MS) burst.current = { keys: 0, last: now.last, before: value, scan: false };
    burst.current.last = event.timeStamp;
    if (event.key.length !== 1) return false;
    burst.current.keys += 1;
    if (burst.current.keys < SCAN_MIN_LENGTH) { setRefused(false); return false; }
    if (!burst.current.scan) { burst.current.scan = true; setRefused(true); onValue(burst.current.before); }
    event.preventDefault();
    return true;
  };
  return { fromScanner, refused, answered: () => setRefused(false) };
}

export interface VnaScanOptions {
  /** Принимает скан: `text` — исправленный на латинскую раскладку, `raw` — как набрал сканер. */
  onScan: (text: string, raw: string) => void;
  enabled?: boolean;
  /** Корень окна стенда: окно, внутри которого он лежит, не считается «другим». */
  windowRef?: RefObject<HTMLElement | null>;
}

export function useVnaScan({ onScan, enabled = true, windowRef }: VnaScanOptions) {
  const handler = useRef(onScan);
  handler.current = onScan;
  useEffect(() => {
    if (!enabled) return;
    let buffer = "";
    let last = 0;
    const onKey = (event: KeyboardEvent) => {
      if (event.ctrlKey || event.metaKey || event.altKey || event.isComposing || MODIFIERS.has(event.key)) return;
      const now = Date.now();
      if (now - last > SCAN_MAX_GAP_MS) buffer = "";
      last = now;
      if (event.key === "Enter") {
        const raw = buffer;
        buffer = "";
        if (raw.length < SCAN_MIN_LENGTH || raw.length > SCAN_MAX_LENGTH || typing(event.target) || covered(windowRef?.current ?? null)) return;
        const text = scanText(raw);
        if (text) handler.current(text, raw.trim());
        return;
      }
      if (event.key.length === 1) buffer += event.key;
      else buffer = "";
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [enabled, windowRef]);
}
