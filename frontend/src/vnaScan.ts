import { useEffect, useRef, useState, type KeyboardEvent as ReactKeyboardEvent, type RefObject } from "react";
import { latinKeys } from "./FulfillmentPick";
import { SCAN_MAX_LENGTH, SCAN_MIN_LENGTH, SCAN_PAUSE_MS, ScanReader } from "./scanKeys";

/* Сканер штрихкода «в клавиатуру» на экране стенда ВАЦ: работает везде на странице, без выбора поля. Как узнаётся скан — `scanKeys`.

   `useVnaScan` слушает, только пока не стоит курсор в поле ввода (input, textarea, select, contenteditable) и пока сверху нет другого
   окна, кроме окна стенда (`windowRef`): так он не крадёт клавиши у форм и `PageWindow`. Он ничего не отменяет (`preventDefault` не
   вызывается): обычные клавиши работают как всегда. */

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

/** Поле, которое заполняют словами (причина повтора): скан — не ответ. Код узнаётся по темпу; в поле возвращается то, что было до него, а
 *  Enter, Tab и пробел в его конце ничего не нажимают и фокус не уводят. `fromScanner` ставят первым в onKeyDown поля или его формы: true —
 *  клавиша сканера, больше с ней ничего не делают. `refused` — скан был, с тех пор руками ничего не ввели (`answered` — ввели не клавишами:
 *  выбрали готовое). */
export function useHandTyped(value: string, onValue: (text: string) => void) {
  const [keys] = useState(() => new ScanReader());
  const before = useRef("");
  const [refused, setRefused] = useState(false);
  const fromScanner = (event: ReactKeyboardEvent): boolean => {
    const key = keys.read(event.nativeEvent);
    if (!key) return false;
    if (key.end && (key.scanned || key.sinceEnd <= SCAN_PAUSE_MS)) {
      if (key.scanned) keys.take(event.nativeEvent);   // срок — от первого конца: повторные Enter его не продлевают
      event.preventDefault();
      return true;
    }
    if (!key.sign) return false;
    if (key.code.length === 1) before.current = value;
    if (key.code.length < SCAN_MIN_LENGTH) { setRefused(false); return false; }
    if (key.code.length === SCAN_MIN_LENGTH) { setRefused(true); onValue(before.current); }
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
    const keys = new ScanReader();
    const onKey = (event: KeyboardEvent) => {
      const key = keys.read(event);
      if (!key?.end || key.sign || !key.scanned || key.code.length > SCAN_MAX_LENGTH) return;   // пробел бывает и внутри кода
      if (typing(event.target) || covered(windowRef?.current ?? null)) return;
      const text = scanText(key.code);
      if (text) handler.current(text, key.code.trim());
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [enabled, windowRef]);
}
