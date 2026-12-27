import { useEffect, useRef, type KeyboardEvent, type RefObject } from "react";
import { SCAN_PAUSE_MS, SCAN_TAIL_MS } from "./PageWindow";
import { SCAN_MAX_LENGTH, ScanReader } from "./scanKeys";

/* Скан, пришедший не в то поле: фокус и сам код уходят в поле набора окна (`data-kit-scan`). */

/** Короче — не скан: случайная буква с Enter в поле набора не уходит; столько знаков не набирают и в «этикеток». */
export const SCAN_MIN = 3;

/** Счёт набранного подряд — один на поле, кнопку и меню. `read` отвечает на нажатие: `end` — Enter или Tab и что перед
    ними набрано; `first` — знак открыл набор; `pending` — набранное, ещё не завершённое. */
export function useScanBurst() {
  const typed = useRef({ text: "", last: 0 });
  return {
    pending: () => typed.current.text.trim(),
    read(event: KeyboardEvent): { end?: string; first?: boolean } | null {
      if (event.ctrlKey || event.metaKey || event.altKey) return null;
      const burst = typed.current;
      const now = Date.now();
      if (now - burst.last > SCAN_PAUSE_MS) burst.text = "";
      if (event.key === "Enter" || event.key === "Tab") {
        const end = burst.text.trim();
        burst.text = "";
        return { end };
      }
      if (event.key.length !== 1) {
        if (event.key !== "Shift" && event.key !== "CapsLock") burst.text = "";
        return null;
      }
      if (event.key === " " && !burst.text) return null;  // пробел сам по себе нажимает кнопку, как всегда
      const first = !burst.text;
      burst.text += event.key;
      burst.last = now;
      return { first };
    },
  };
}

/** У сканера бывает два конца (Enter и Tab): второй не уводит фокус из поля набора и ничего не нажимает. Только самое
    следующее нажатие: знак нового скана снимает перехват. */
function swallowTail() {
  const stop = (event: globalThis.KeyboardEvent) => {
    off();
    if (event.key !== "Enter" && event.key !== "Tab") return;
    event.preventDefault();
    event.stopImmediatePropagation();
  };
  const off = () => window.removeEventListener("keydown", stop, true);
  window.addEventListener("keydown", stop, true);
  window.setTimeout(off, SCAN_TAIL_MS);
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
export function passScan(from: Element, code: string) {
  swallowTail();
  // Меню карточки на самой странице (доска): окна нет — код уходит в поле скана страницы; открытое окно держит скан своим.
  const field = focusScan(from) ?? (document.querySelector("[data-page-window]:not([hidden])") ? null : document.querySelector<HTMLInputElement>("[data-scan-field]"));
  if (!field) return;
  field.focus({ preventScroll: true });
  Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")!.set!.call(field, code);
  field.dispatchEvent(new Event("input", { bubbles: true }));
  window.setTimeout(() => field.form?.requestSubmit());  // после того как поле приняло значение
}

/** Меню «⋯» и скан (24.12.2026): Enter сканера нажимал пункт в фокусе — «Снять резерв», «Нет на складе». Знаки подряд и
    следом Enter или Tab — скан: меню закрывается, ничего не нажимается, код (от `SCAN_MIN` знаков) уходит в поле набора
    окна. Обработчики — на обёртку меню: нажатия кнопки «⋯» и пунктов (и в портале) проходят через неё. */
export function useMenuScanGuard(close: () => void, trigger: { current: HTMLElement | null }) {
  const burst = useScanBurst();
  return {
    onKeyDownCapture: (event: KeyboardEvent) => {
      const read = burst.read(event);
      if (!read) return;
      if (read.end === undefined) { if (event.key === " ") event.preventDefault(); return; }
      if (!read.end) return;  // без набора перед ней — нажатие человека
      event.preventDefault();
      event.stopPropagation();
      close();
      if (!trigger.current) return;
      if (read.end.length >= SCAN_MIN) passScan(trigger.current, read.end);
      else trigger.current.focus();
    },
    onKeyUpCapture: (event: KeyboardEvent) => { if (event.key === " " && burst.pending()) event.preventDefault(); },
  };
}

/** Поле, которое само ждёт скан: набранное в него печатается как всегда, но код берётся из очереди клавиш сканера, а не из
    поля — слова поиска, стоявшие там раньше, к коду не приклеиваются. */
const SCAN_FIELD = "[data-kit-scan], [data-scan-field]";
/** Где печатают руками: клавиши — этого поля. Галочка, кнопка-`input` и список `select` полем не считаются: скан после щелчка
    по ним — скан. */
const TYPED_FIELD = "input:not([type=checkbox], [type=radio], [type=button], [type=submit], [type=reset], [type=file], [type=range]), "
  + "textarea, [contenteditable]:not([contenteditable=false])";

/** Сверху другое окно (не то, где лежит `root`), всплывашка, меню или список: клавиши — их. */
export function layerOver(root: Element | null): boolean {
  const windows = Array.from(document.querySelectorAll<HTMLElement>("[data-page-window]")).filter((node) => !node.hidden);
  const top = windows[windows.length - 1];
  if (top && !(root && top.contains(root))) return true;
  return document.querySelector("[role=dialog]:not(.page-window), [role=menu], [role=listbox]") !== null;
}

/** Скан ловится везде в окне (или на странице), где бы ни стоял фокус: после «Взять», после щелчка по галочке, мимо поля.
    Очередь клавиш в темпе сканера и следом Enter или Tab (`ScanReader`) уходит в `onScan`, а сами клавиши конца — и второй
    конец следом — ничего не нажимают и фокус не уводят. Поле, где печатают руками, окно поверх, меню и всплывашка держат
    свои клавиши сами. `windowRef` — узел внутри окна, которое слушает; без него слушает страница, пока окон нет. */
export function useScanAnywhere(onScan: (code: string) => void, enabled: boolean, windowRef?: RefObject<Element | null>) {
  const handler = useRef(onScan);
  handler.current = onScan;
  useEffect(() => {
    if (!enabled) return;
    const keys = new ScanReader();
    const onKey = (event: globalThis.KeyboardEvent) => {
      const field = event.target instanceof Element ? event.target.closest(TYPED_FIELD) : null;
      const own = Boolean(field?.matches(SCAN_FIELD));
      if ((field && !own) || layerOver(windowRef?.current ?? null)) { keys.forget(); return; }
      const key = keys.read(event);
      if (!key) return;
      // Пробел и «/» внутри кода не нажимают кнопку в фокусе и не открывают поиск браузера; в своём поле — печатаются.
      // Список под фокусом ищет строку по букве — первый же знак скана сменил бы выбор: буквы до него не доходят, стрелки — да.
      const list = event.target instanceof HTMLSelectElement && event.key !== " ";
      if (key.sign) { if (!own && (list || key.code.length > 1)) event.preventDefault(); return; }
      if (!key.end || !(key.scanned || key.sinceEnd <= SCAN_TAIL_MS)) return;
      event.preventDefault(); event.stopImmediatePropagation();
      if (!key.scanned) return;
      keys.take(event);
      const code = key.code.trim();
      if (code && code.length <= SCAN_MAX_LENGTH) handler.current(code);
    };
    window.addEventListener("keydown", onKey, true);  // раньше кнопок и сторожей под фокусом: скан принимает кто-то один
    return () => window.removeEventListener("keydown", onKey, true);
  }, [enabled, windowRef]);
}

/** После нажатия кнопки, которая записывает: фокус с неё уходит — Enter сканера её не повторит. На планшете — просто с
    кнопки (поле открыло бы экранную клавиатуру поверх таблицы), иначе — в поле набора окна. */
export function leaveButton() {
  const active = document.activeElement;
  if (!(active instanceof HTMLElement) || active === document.body) return;
  const coarse = typeof window.matchMedia === "function" && window.matchMedia("(pointer: coarse)").matches;
  if (coarse) active.blur(); else focusScan(active);
}
