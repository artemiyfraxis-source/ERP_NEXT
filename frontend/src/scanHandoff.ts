import { useRef, type KeyboardEvent } from "react";
import { SCAN_PAUSE_MS, SCAN_TAIL_MS } from "./PageWindow";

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
  const field = focusScan(from);
  if (!field) return;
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
